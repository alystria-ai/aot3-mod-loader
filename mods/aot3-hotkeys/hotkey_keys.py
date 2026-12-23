"""AOT3 Hotkeys: key and button names, parsing, canonical text and the refusal rules.

No Windows calls in here, so everything can be tested anywhere.

Keyboard text: modifiers in the order Ctrl, Alt, Shift, then one key, joined with "+", for example "F6" or
"Ctrl+Alt+Shift+F9". Parsing ignores case and accepts a few aliases ("Control", "Escape", "Return", "PgUp").
Controller text: one to four buttons joined with "+", in a fixed order, for example "Back+A".

Every refusal is a plain sentence (BindingError.message) that can be shown to the player as it is.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))

MOD_ORDER = ("Win", "Ctrl", "Alt", "Shift")
# generic virtual keys (they cover the left and the right key) for the modifiers
MOD_VKS = {"Shift": (0x10,), "Ctrl": (0x11,), "Alt": (0x12,), "Win": (0x5B, 0x5C)}

# canonical name -> virtual key code (the keys a player may choose, and the mouse buttons so they can be refused)
KEYS = {}
for _i in range(26):
    KEYS[chr(65 + _i)] = 0x41 + _i
for _i in range(10):
    KEYS[str(_i)] = 0x30 + _i
for _i in range(1, 25):
    KEYS["F%d" % _i] = 0x70 + _i - 1
for _i in range(10):
    KEYS["Num%d" % _i] = 0x60 + _i
KEYS.update({
    "NumMultiply": 0x6A, "NumAdd": 0x6B, "NumSubtract": 0x6D, "NumDecimal": 0x6E, "NumDivide": 0x6F,
    "Left": 0x25, "Up": 0x26, "Right": 0x27, "Down": 0x28,
    "Home": 0x24, "End": 0x23, "PageUp": 0x21, "PageDown": 0x22, "Insert": 0x2D, "Delete": 0x2E,
    "Backspace": 0x08, "Tab": 0x09, "Enter": 0x0D, "Esc": 0x1B, "Space": 0x20, "Pause": 0x13,
    "CapsLock": 0x14, "NumLock": 0x90, "ScrollLock": 0x91, "PrintScreen": 0x2C,
    "Semicolon": 0xBA, "Equals": 0xBB, "Comma": 0xBC, "Minus": 0xBD, "Period": 0xBE, "Slash": 0xBF,
    "Backtick": 0xC0, "LeftBracket": 0xDB, "Backslash": 0xDC, "RightBracket": 0xDD, "Quote": 0xDE,
})
MOUSE = {"Mouse1": 0x01, "Mouse2": 0x02, "Mouse3": 0x04, "Mouse4": 0x05, "Mouse5": 0x06}
VK_TO_KEY = {v: k for k, v in KEYS.items()}

_ALIASES = {
    "escape": "Esc", "return": "Enter", "spacebar": "Space", "bksp": "Backspace", "del": "Delete", "ins": "Insert",
    "pgup": "PageUp", "pgdn": "PageDown", "pagedn": "PageDown", "caps": "CapsLock", "capslk": "CapsLock",
    "prtsc": "PrintScreen", "prtscn": "PrintScreen", "printscr": "PrintScreen", "scroll": "ScrollLock",
    "grave": "Backtick", "tilde": "Backtick", "lmb": "Mouse1", "rmb": "Mouse2", "mmb": "Mouse3",
    "leftmouse": "Mouse1", "rightmouse": "Mouse2", "middlemouse": "Mouse3",
    ";": "Semicolon", "=": "Equals", ",": "Comma", "-": "Minus", ".": "Period", "/": "Slash", "`": "Backtick",
    "[": "LeftBracket", "\\": "Backslash", "]": "RightBracket", "'": "Quote",
}
_MOD_LOOKUP = {"ctrl": "Ctrl", "control": "Ctrl", "ctl": "Ctrl", "strg": "Ctrl", "alt": "Alt", "option": "Alt", "shift": "Shift",
               "win": "Win", "windows": "Win", "super": "Win", "meta": "Win", "cmd": "Win"}
_KEY_LOOKUP = {k.lower(): k for k in KEYS}
_KEY_LOOKUP.update({k.lower(): k for k in MOUSE})
_KEY_LOOKUP.update(_ALIASES)

# controller buttons in their canonical order, with the bit each has in XInput's wButtons
PAD_ORDER = ("Back", "Start", "LB", "RB", "LT", "RT", "L3", "R3", "A", "B", "X", "Y",
             "DpadUp", "DpadDown", "DpadLeft", "DpadRight")
PAD_BITS = {"DpadUp": 0x0001, "DpadDown": 0x0002, "DpadLeft": 0x0004, "DpadRight": 0x0008, "Start": 0x0010, "Back": 0x0020,
            "L3": 0x0040, "R3": 0x0080, "LB": 0x0100, "RB": 0x0200, "A": 0x1000, "B": 0x2000, "X": 0x4000, "Y": 0x8000}
PAD_MAX = 4
_PAD_ALIASES = {"view": "Back", "select": "Back", "menu": "Start", "lb": "LB", "l1": "LB", "leftbumper": "LB",
                "leftshoulder": "LB", "rb": "RB", "r1": "RB", "rightbumper": "RB", "rightshoulder": "RB",
                "lt": "LT", "l2": "LT", "lefttrigger": "LT", "rt": "RT", "r2": "RT", "righttrigger": "RT",
                "l3": "L3", "lstick": "L3", "leftstick": "L3", "r3": "R3", "rstick": "R3", "rightstick": "R3",
                "dpadup": "DpadUp", "dpadu": "DpadUp", "dpaddown": "DpadDown", "dpadd": "DpadDown",
                "dpadleft": "DpadLeft", "dpadl": "DpadLeft", "dpadright": "DpadRight", "dpadr": "DpadRight"}
_PAD_LOOKUP = {b.lower(): b for b in PAD_ORDER}
_PAD_LOOKUP.update(_PAD_ALIASES)


class BindingError(ValueError):
    """The text is not a binding, or the binding is not allowed. .message is a sentence for the player."""

    def __init__(self, message, reason="bad_text", **extra):
        super().__init__(message)
        self.message, self.reason, self.extra = message, reason, extra


# ---------------------------------------------------------------- parsing and canonical text
def parse_key(text):
    """"shift + f5" -> (("Shift",), "F5"). The tuple of modifiers is in canonical order. Raises BindingError."""
    if not isinstance(text, str) or not text.strip():
        raise BindingError("There is no key in that.")
    mods, key = [], None
    for raw in text.split("+"):
        part = raw.strip()
        if not part:
            raise BindingError("\"%s\" is not a key or a combination such as Ctrl+F6." % text.strip()[:40])
        low = part.lower()
        mod = _MOD_LOOKUP.get(low)
        if mod:
            if mod in mods:
                raise BindingError("%s is named twice." % mod)
            mods.append(mod)
            continue
        name = _KEY_LOOKUP.get(low)
        if not name:
            raise BindingError("I do not know a key called \"%s\"." % part[:30])
        if key:
            raise BindingError("A combination has one key and any of Ctrl, Alt and Shift. \"%s\" has two keys." % text.strip()[:40])
        key = name
    if not key:
        mod = mods[0] if mods else "That"
        raise BindingError("%s on its own cannot be a key. Add a key to it, for example %s+F6." % (mod, mod))
    return tuple(m for m in MOD_ORDER if m in mods), key


def format_key(mods, key):
    return "+".join(list(mods) + [key])


def canon_key(text):
    return format_key(*parse_key(text))


def parse_pad(text):
    """"back + a" -> ("Back", "A") in canonical order. Raises BindingError."""
    if not isinstance(text, str) or not text.strip():
        raise BindingError("There is no controller button in that.")
    out = []
    for raw in text.split("+"):
        part = raw.strip()
        if not part:
            raise BindingError("\"%s\" is not a button or a combination such as Back+A." % text.strip()[:40])
        low = "".join(ch for ch in part.lower() if ch not in " -_")
        name = _PAD_LOOKUP.get(low)
        if not name:
            raise BindingError("I do not know a controller button called \"%s\". Use A, B, X, Y, LB, RB, LT, RT, L3, R3, Back, Start "
                               "and DpadUp, DpadDown, DpadLeft or DpadRight." % part[:30])
        if name in out:
            raise BindingError("%s is named twice." % name)
        out.append(name)
    if len(out) > PAD_MAX:
        raise BindingError("A controller combination can have at most %d buttons." % PAD_MAX)
    return tuple(b for b in PAD_ORDER if b in out)


def format_pad(buttons):
    return "+".join(b for b in PAD_ORDER if b in buttons)


def canon_pad(text):
    return format_pad(parse_pad(text))


# ---------------------------------------------------------------- the rules
# What the player's own keys must never be. Windows, Steam and the overlay own these whatever the game does.
RESERVED = {
    (frozenset(["Alt"]), "F4"): "Alt+F4 closes the window in Windows.",
    (frozenset(["Alt"]), "Tab"): "Alt+Tab switches windows in Windows.",
    (frozenset(["Alt"]), "Esc"): "Alt+Esc switches windows in Windows.",
    (frozenset(["Alt"]), "Space"): "Alt+Space opens the window menu in Windows.",
    (frozenset(["Ctrl"]), "Esc"): "Ctrl+Esc opens the Start menu in Windows.",
    (frozenset(["Ctrl", "Shift"]), "Esc"): "Ctrl+Shift+Esc opens the Task Manager in Windows.",
    (frozenset(["Ctrl", "Alt"]), "Delete"): "Ctrl+Alt+Del belongs to Windows and no program can read it.",
    (frozenset(["Shift"]), "Tab"): "Shift+Tab opens the Steam overlay.",
}
RESERVED_KEYS = {"F12": "F12 is the Steam screenshot key."}

# used only when game_keys.json cannot be read, so a missing file never lets the game's own keys through
FALLBACK_RULES = {
    "keys": dict([(k, "is used by the game") for k in "WASDEQRF"] + [(k, "is used by the game") for k in
                  ("Space", "Tab", "Esc", "Enter", "Up", "Down", "Left", "Right")] + [(str(i), "is used by the game") for i in range(10)] +
                 [(m, "is a mouse button, and the game uses the mouse") for m in MOUSE]),
    "modifiers": {"Shift": "In the game Shift is vertical maneuvering, so your character does that while you hold it.",
                  "Ctrl": "In the game Ctrl dismounts, so your character does that while you hold it."},
    "pad_single": {b: "is used by the game" for b in ("A", "B", "X", "Y", "LB", "RB", "LT", "RT", "Start")},
}


def load_rules(path=None):
    """(rules dict, problem text or None). The file is game_keys.json beside this module."""
    path = path or os.path.join(HERE, "game_keys.json")
    try:
        with open(path, encoding="utf-8-sig") as f:
            doc = json.load(f)
        if not isinstance(doc, dict):
            raise ValueError("not an object")
        rules = {"keys": {}, "modifiers": {}, "pad_single": {}}
        for sect in rules:
            part = doc.get(sect, {})
            if not isinstance(part, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in part.items()):
                raise ValueError("%s must be a list of name and reason" % sect)
            rules[sect] = dict(part)
        for k in rules["keys"]:
            if k not in KEYS and k not in MOUSE:
                raise ValueError("unknown key name %r in keys" % k)
        for b in rules["pad_single"]:
            if b not in PAD_BITS and b not in ("LT", "RT"):
                raise ValueError("unknown button name %r in pad_single" % b)
        return rules, None
    except (OSError, ValueError) as exc:
        return {k: dict(v) for k, v in FALLBACK_RULES.items()}, "game_keys.json could not be used (%s), so a short built in list is used." % exc


def check_key(mods, key, rules):
    """Raises BindingError when the key is not allowed, else returns a list of warning sentences (maybe empty)."""
    if "Win" in mods:
        raise BindingError("Combinations with the Windows key belong to Windows. Use Ctrl, Alt or Shift instead.", "windows")
    if key in MOUSE:
        raise BindingError("Mouse buttons are used by the game, so they cannot be a hotkey.", "game_key", key=key)
    why = RESERVED.get((frozenset(mods), key)) or RESERVED_KEYS.get(key)
    if why:
        raise BindingError(why + " Pick another key.", "windows", key=key)
    why = rules["keys"].get(key)
    if why:
        raise BindingError("%s %s. Pick another key." % (key, why.strip().rstrip(".")), "game_key", key=key)
    return [rules["modifiers"][m] for m in mods if m in rules["modifiers"]]


def check_pad(buttons, rules):
    if len(buttons) == 1 and buttons[0] in rules["pad_single"]:
        b = buttons[0]
        raise BindingError("%s %s, so it cannot be used on its own. Hold Back with it, for example Back+%s." % (
            b, rules["pad_single"][b].strip().rstrip("."), b), "game_key", key=b)
    return []
