"""ModLoader-settings.ini, the settings file of the Mod Loader (like UE4SS-settings.ini), and the Settings tab's data.

The file sits beside AOT3.exe and dinput8.dll. The download does not ship it, so an update never overwrites a player's choices.
The Settings tab writes it (Save), and a missing key means its default. Five keys are read by dinput8.dll itself at game start
(marked native below), the rest by this window. The Hooks group is stored in aot3hook.ini, the file AOT3 Hook reads.

Writing keeps everything a person wrote: comments, unknown keys and their order. A changed value replaces only the value on
its line (an inline comment after it stays), a key that is not in the file yet is added at the end of its section.
"""
import os
import re

from modloader_strings import tr

MAIN, HOOK = "main", "hook"
TABS = ("Overview", "Mods", "Log", "Settings", "Game data", "Watches", "Export", "Keys")
# the names the tabs had before 1.0.1, still read from an older ModLoader-settings.ini and ui_state.json
TAB_ALIASES = {"console": "Log", "live view": "Game data", "dumpers": "Export", "keybinds": "Keys"}


def tab_name(text):
    """The tab a saved name stands for (an older name counts), or None."""
    t = (text or "").strip()
    for name in TABS:
        if name.lower() == t.lower():
            return name
    return TAB_ALIASES.get(t.lower())


class Setting:
    def __init__(self, key, kind, default, help, lo=None, hi=None, choices=None, native=False, file=MAIN, section=None,
                 file_key=None, old_key=None, label=None, aliases=None):
        self.key, self.kind, self.default, self.help = key, kind, default, help
        self.lo, self.hi, self.choices, self.native = lo, hi, choices, native
        self.file, self.section, self.file_key, self.old_key = file, section, file_key or key, old_key
        self.aliases = aliases or {}
        self.label = label or re.sub(r"(?<=[a-z])(?=[A-Z])", " ", key)


class Group:
    def __init__(self, name, title, help, settings, file=MAIN):
        self.name, self.title, self.help, self.settings, self.file = name, title, help, settings, file
        for s in settings:
            s.section = s.section or name
            s.file = file


GROUPS = [
    Group("General", "General", "The loader as a whole.", [
        Setting("EnablePlugins", "bool", True, "Load the plugins and .asi mods. Off loads none of them, the game and DirectInput still work. "
                "The game's launch option --disable-modloader does the same for one start.", native=True, old_key="enabled"),
        Setting("AutoRestartChangedParts", "bool", False, "Restart a mod part by itself when one of its .py files changes, the way "
                "UE4SS reloads Lua mods. Meant for mod authors.", label="Auto restart changed parts"),
    ]),
    Group("Plugins", "Plugins", "How dinput8.dll loads the plugins folder. Read at game start.", [
        Setting("DelayMs", "int", 3000, "How long after the game starts the ordinary plugins load, in milliseconds. Early plugins "
                "(those that export AOT3Plugin_EarlyLoad) and other mods' dinput8.dll always load before the game runs.",
                lo=0, hi=60000, native=True, old_key="delay_ms", label="Delay (ms)"),
        Setting("LoadAsi", "bool", True, "Load .asi mods from the game folder, scripts and plugins.", native=True, old_key="asi",
                label="Load .asi mods"),
    ]),
    Group("Console", "Log", "The Log tab.", [
        Setting("MaxLines", "int", 5000, "Lines the Log tab keeps. Older lines leave the window, never the log files.", lo=500, hi=100000),
        Setting("HistoryKB", "int", 64, "How much of each log the Log tab reads when the window opens, in KB.", lo=4, hi=4096,
                label="History (KB)"),
        Setting("ShowDebug", "bool", False, "Show debug lines as well."),
        Setting("FollowOutput", "bool", True, "Scroll down to new lines as they come."),
    ]),
    Group("GUI", "Window", "This window, like the UE4SS GUI.", [
        Setting("OpenAtStart", "bool", False, "Show this window when the game starts: it waits until the game window exists and opens "
                "beside it. It never takes the focus.", label="Open at game start"),
        Setting("ToggleKey", "key", "F3", "The key that shows and hides this window. While AOT3 Hotkeys runs, change it on the "
                "Hotkeys page instead, this one is the fallback.", label="Show and hide key"),
        Setting("FontScale", "float", 1.0, "Text size, 1 is normal.", lo=0.75, hi=2.0),
        Setting("AlwaysOnTop", "bool", False, "Keep this window above other windows."),
        Setting("StartTab", "choice", "Overview", "The tab the window opens on.", choices=list(TABS), aliases=TAB_ALIASES),
        Setting("Theme", "choice", "dark", "Dark or light.", choices=["dark", "light"]),
    ]),
    Group("LiveView", "Game data", "The Game data tab, what AOT3 Game State reads.", [
        Setting("RefreshMs", "int", 500, "How often the Game data tab asks Game State, in milliseconds.", lo=100, hi=10000,
                label="Refresh (ms)"),
        Setting("ItemsPerGroup", "int", 200, "Longer lists are split into groups of this many, like LiveViewObjectsPerGroup.",
                lo=10, hi=5000),
        Setting("ShowAddresses", "bool", True, "Show the memory address of each unit."),
    ]),
    Group("Watches", "Watches", "The Watches tab.", [
        Setting("IntervalMs", "int", 250, "How often watches are read, in milliseconds.", lo=50, hi=10000, label="Interval (ms)"),
        Setting("SaveWatches", "bool", True, "Keep the watches for the next start of the window."),
    ]),
    Group("Dumpers", "Export", "The Export tab, which saves game data to files.", [
        Setting("Format", "choice", "both", "Tables are written as JSON, CSV or both.", choices=["json", "csv", "both"]),
        Setting("Folder", "text", "", "Where dumps go. Empty means the dumps folder in aot3mods."),
    ]),
    Group("Hooks", "Hooks", "AOT3 Hook, stored in aot3hook.ini beside AOT3.exe. Read at game start.", [
        Setting("BackgroundPlay", "bool", True, "The game keeps running when it is not the window in front. Off brings back the "
                "game's own pause on focus loss.", native=True, section="hook", file_key="background"),
    ], file=HOOK),
    Group("Debug", "Debug", "Tools for mod authors.", [
        Setting("AllowMemoryReads", "bool", True, "Raw address watches and memory dumps read the game's memory."),
        Setting("VerboseLog", "bool", False, "The window writes more lines to its own log, modloader_ui.log."),
    ]),
    Group("CrashDump", "Crash dumps", "What dinput8.dll does when the game crashes. Read at game start.", [
        Setting("EnableDumping", "bool", True, "Write a crash dump to aot3mods\\crashdumps when the game crashes. It helps a mod "
                "author find the cause.", native=True),
        Setting("FullMemoryDump", "bool", False, "Write all of the game's memory (several GB) instead of a small dump. Small is "
                "enough for a stack trace.", native=True),
        Setting("KeepDumps", "int", 5, "This window deletes older crash dumps beyond this many.", lo=1, hi=100),
    ]),
    Group("FileMods", "File mods", "Mods in aot3mods\\files that change game files while the game runs. Read at game start.", [
        Setting("Enable", "bool", True, "Let the game read the files of the file mods that are on, in place of its own. "
                "Off, the game reads only its own files.", native=True, label="Use file mods"),
    ]),
]
# Hooks keeps its own section name in aot3hook.ini
for _g in GROUPS:
    for _s in _g.settings:
        if _g.file == HOOK:
            _s.section = "hook"

BY_KEY = {(g.name, s.key): s for g in GROUPS for s in g.settings}


# ------------------------------------------------------------------ the ini file
_SECTION = re.compile(r"^\s*\[([^\]]+)\]\s*(?:[;#].*)?$")
_KEYLINE = re.compile(r"^(\s*)([^=;#\[\s][^=]*?)\s*=\s*(.*)$")


def _split_value(raw):
    """(value, inline comment with its leading space) of the text after '='. A ; or # starts a comment after a space."""
    m = re.search(r"\s[;#]", raw)
    if not m:
        return raw.strip(), ""
    return raw[:m.start()].strip(), raw[m.start():]


class IniDoc:
    """An ini file as lines, so writing it back keeps comments and order. Section and key names ignore case."""

    def __init__(self, text=""):
        self.lines = text.splitlines()

    @classmethod
    def load(cls, path):
        try:
            with open(path, encoding="utf-8-sig") as f:
                return cls(f.read())
        except (OSError, UnicodeDecodeError):
            return cls("")

    def _find(self, section, key):
        """(section start line or None, key line or None, section end line)."""
        sec, at, cur = None, None, None
        end = len(self.lines)
        for i, line in enumerate(self.lines):
            m = _SECTION.match(line)
            if m:
                if sec is not None and cur == section.lower():
                    end = i
                    break
                cur = m.group(1).strip().lower()
                if cur == section.lower() and sec is None:
                    sec = i
                continue
            if sec is not None and cur == section.lower() and at is None:
                k = _KEYLINE.match(line)
                if k and k.group(2).strip().lower() == key.lower():
                    at = i
        if sec is None:
            end = len(self.lines)
        return sec, at, end

    def get(self, section, key):
        sec, at, _ = self._find(section, key)
        if at is None:
            return None
        return _split_value(_KEYLINE.match(self.lines[at]).group(3))[0]

    def set(self, section, key, value, comment_lines=()):
        sec, at, end = self._find(section, key)
        if at is not None:
            m = _KEYLINE.match(self.lines[at])
            _, inline = _split_value(m.group(3))
            self.lines[at] = "%s%s = %s%s" % (m.group(1), m.group(2).strip(), value, inline)
            return
        new = ["; " + c for c in comment_lines] + ["%s = %s" % (key, value)]
        if sec is None:
            if self.lines and self.lines[-1].strip():
                self.lines.append("")
            self.lines += ["[%s]" % section] + new
            return
        stop = end
        while stop > sec + 1 and not self.lines[stop - 1].strip():      # keep the blank line before the next section
            stop -= 1
        self.lines[stop:stop] = new

    def text(self):
        return "\n".join(self.lines) + "\n"


def wrap(text, width=110):
    out, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > width:
            out.append(line)
            line = word
        else:
            line = (line + " " + word).strip()
    return out + ([line] if line else [])


def fmt(setting, value):
    if setting.kind == "bool":
        return "1" if value else "0"
    if setting.kind == "float":
        return ("%.2f" % float(value)).rstrip("0").rstrip(".")
    return str(value)


def parse(setting, raw):
    """(value, None) or (None, a sentence saying what is wrong) for a text from the file or from the tab."""
    text = "" if raw is None else str(raw).strip()
    k = setting.kind
    if k == "bool":
        low = text.lower()
        if low in ("1", "true", "yes", "on"):
            return True, None
        if low in ("0", "false", "no", "off"):
            return False, None
        return None, tr("%s takes 1 or 0.") % tr(setting.label)
    if k in ("int", "float"):
        try:
            v = int(text) if k == "int" else float(text)
        except ValueError:
            m = re.match(r"^-?\d+", text) if k == "int" else None
            if not m:
                return None, tr("%s takes a number.") % tr(setting.label)
            v = int(m.group(0))
        if setting.lo is not None and v < setting.lo or setting.hi is not None and v > setting.hi:
            return None, tr("%s takes a number from %s to %s.") % (tr(setting.label), fmt(setting, setting.lo), fmt(setting, setting.hi))
        return v, None
    if k == "choice":
        for c in setting.choices:
            if c.lower() == text.lower():
                return c, None
        if text.lower() in setting.aliases:
            return setting.aliases[text.lower()], None
        return None, tr("%s takes one of %s.") % (tr(setting.label), ", ".join(tr(c) for c in setting.choices))
    if k == "key":
        if not re.match(r"^((Ctrl|Alt|Shift)\+)*[A-Za-z0-9]+$", text):
            return None, tr("%s takes a key such as F3.") % tr(setting.label)
        return text, None
    return text, None


def file_for(paths, setting):
    return paths.hook_ini if setting.file == HOOK else paths.settings_ini


def load(paths):
    """{(group, key): value} and {(group, key): where it came from ("ModLoader-settings.ini", "aot3hook.ini",
    "plugins\\aot3_modloader.ini" or "default")}. A value the file holds that does not parse counts as the default."""
    docs = {MAIN: IniDoc.load(paths.settings_ini) if paths.game else IniDoc(),
            HOOK: IniDoc.load(paths.hook_ini) if paths.game else IniDoc()}
    old = IniDoc.load(paths.old_ini) if paths.game else IniDoc()
    values, sources = {}, {}
    for g in GROUPS:
        for s in g.settings:
            raw = docs[s.file].get(s.section, s.file_key)
            src = "aot3hook.ini" if s.file == HOOK else "ModLoader-settings.ini"
            if raw is None and s.old_key:
                raw, src = old.get("loader", s.old_key), "plugins\\aot3_modloader.ini"
            if s.key == "ToggleKey" and raw == "Ctrl+F10":
                raw = None                       # the default up to 1.0.47, written by every save
            v, err = parse(s, raw) if raw is not None else (None, "missing")
            values[(g.name, s.key)] = s.default if err else v
            sources[(g.name, s.key)] = "default" if err else src
    return values, sources


def defaults():
    return {(g.name, s.key): s.default for g in GROUPS for s in g.settings}


HEADER = ["Mod Loader settings for Attack on Titan 3, like UE4SS-settings.ini.",
          "The Settings tab of the Mod Loader window (F3) writes this file. A missing key means its default.",
          "Keys marked [native] are read by dinput8.dll at game start, the rest by the window."]


def save(paths, values):
    """Write every value to its file. Returns the files written. Raises ValueError for a value that does not parse."""
    if not paths.game:
        raise ValueError(tr("No game folder was found, so there is nowhere to save the settings."))
    docs = {}
    for (gname, key), value in values.items():
        s = BY_KEY[(gname, key)]
        v, err = parse(s, fmt(s, value) if s.kind in ("bool", "float") else value)
        if err:
            raise ValueError(err)
    for f, path in ((MAIN, paths.settings_ini), (HOOK, paths.hook_ini)):
        exists = os.path.isfile(path)
        doc = IniDoc.load(path)
        if f == MAIN and not exists:
            doc.lines = ["; " + h for h in HEADER]
        docs[f] = (doc, path, exists)
    for g in GROUPS:
        doc, path, exists = docs[g.file]
        for s in g.settings:
            value = values.get((g.name, s.key), s.default)
            comment = [] if g.file == HOOK else wrap(("[native] " if s.native else "") + s.help + " Default %s." % fmt(s, s.default))
            if g.file == HOOK and not exists and doc.get(s.section, s.file_key) is None and value == s.default:
                continue                     # no aot3hook.ini just to hold a default
            if doc.get(s.section, s.file_key) is None and g.file == MAIN and not any(
                    _SECTION.match(l) and _SECTION.match(l).group(1).strip().lower() == s.section.lower() for l in doc.lines):
                if doc.lines and doc.lines[-1].strip():
                    doc.lines.append("")
                doc.lines.append("[%s]" % s.section)
                doc.lines += ["; " + c for c in wrap(g.help)]
            doc.set(s.section, s.file_key, fmt(s, value), comment)
    written = []
    for f, (doc, path, exists) in docs.items():
        if f == HOOK and not doc.lines:
            continue
        tmp = path + ".part"
        with open(tmp, "w", encoding="utf-8", newline="\r\n") as fh:
            fh.write(doc.text())
        os.replace(tmp, path)
        written.append(path)
    return written


def changed(values, saved):
    return {k for k in values if values[k] != saved.get(k)}
