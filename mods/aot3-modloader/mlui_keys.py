"""The Keys tab's data and the window's own key.

The key that shows and hides the window is an action of AOT3 Hotkeys (hotkeys.json beside this file, default Ctrl+F10), so a
player rebinds it on the Hotkeys page like every other key, and it works with a controller button too. While AOT3 Hotkeys is
not running, the window watches the [GUI] ToggleKey of ModLoader-settings.ini itself, only while the game or the window is in
front.
"""
import json
import os
import urllib.request

from modloader_strings import tr


def N_(text):
    """Marks an English text that is shown later through tr, so test_texts finds it."""
    return text


HOTKEYS_PORT = 8802
MOD_ID = "modloader"

# the keys inside the window (they only work while the window has the focus)
WINDOW_KEYS = [
    (N_("Ctrl+1 to Ctrl+8"), N_("Switch to a tab: Overview, Mods, Log, Settings, Keys, Game data, Watches, Export")),
    ("Ctrl+F", N_("Search the current tab")),
    ("F5", N_("Refresh the current tab")),
    ("Ctrl+L", N_("Clear the log view")),
    ("Ctrl+P", N_("Pause or resume the log view")),
    ("Ctrl+R", N_("Restart every mod part (hot reload)")),
    ("F1", N_("How to add a mod")),
    ("Ctrl+S", N_("Save the settings")),
    ("Esc", N_("Close the help, or hide the window")),
    (N_("Your show key"), N_("Hide the window, the same key that shows it (Ctrl+F10 unless you changed it on the Hotkeys page)")),
]

VK = {"F%d" % i: 0x6F + i for i in range(1, 25)}
VK.update({chr(c): c for c in range(ord("A"), ord("Z") + 1)})
VK.update({str(d): 0x30 + d for d in range(10)})
VK.update({"Insert": 0x2D, "Delete": 0x2E, "Home": 0x24, "End": 0x23, "PageUp": 0x21, "PageDown": 0x22, "Pause": 0x13,
           "ScrollLock": 0x91})
MODS_VK = {"Ctrl": 0x11, "Alt": 0x12, "Shift": 0x10}


def parse_binding(text):
    """("Ctrl", "Shift") and the virtual key of the main key for "Ctrl+Shift+F10", or None when it cannot be read."""
    parts = [p.strip() for p in (text or "").split("+") if p.strip()]
    if not parts:
        return None
    mods, key = parts[:-1], parts[-1]
    norm = {m.lower(): m for m in MODS_VK}
    out = []
    for m in mods:
        if m.lower() not in norm:
            return None
        out.append(norm[m.lower()])
    k = next((v for name, v in VK.items() if name.lower() == key.lower()), None)
    if k is None:
        return None
    return tuple(out), k


TK_KEYSYM = {"Insert": "Insert", "Delete": "Delete", "Home": "Home", "End": "End", "PageUp": "Prior", "PageDown": "Next",
             "Pause": "Pause", "ScrollLock": "Scroll_Lock"}


def tk_sequence(text):
    """The Tk event sequence for a binding such as "Ctrl+F10" ("<Control-Key-F10>"), or None when it cannot be read or is a bare
    letter or digit (that would take the key away from the text boxes of the window)."""
    b = parse_binding(text)
    if not b:
        return None
    mods, vk = b
    name = next((n for n, v in VK.items() if v == vk), None)
    if name is None:
        return None
    if len(name) == 1 and not ({"Ctrl", "Alt"} & set(mods)):
        return None
    sym = TK_KEYSYM.get(name, name.lower() if len(name) == 1 and "Shift" not in mods else name)
    parts = [{"Ctrl": "Control", "Alt": "Alt", "Shift": "Shift"}[m] for m in ("Ctrl", "Alt", "Shift") if m in mods]
    return "<%s>" % "-".join(parts + ["Key", sym])


def declaration(port=8805):
    """What hotkeys.json beside this file holds (the test checks the file is the same)."""
    return {
        "mod": MOD_ID,
        "title": "Mod Loader",
        "description": "The Mod Loader window: console, mods, live view, watches, dumpers and settings.",
        "actions": [
            {"id": "toggle", "label": "Show or hide the Mod Loader window", "help": "Like the UE4SS GUI key. The window opens beside "
             "the game and the same key hides it again.", "default": "Ctrl+F10", "kind": "press", "url": "http://127.0.0.1:%d/key/toggle" % port},
            {"id": "restart_all", "label": "Restart every mod part", "help": "Hot reload: every helper program of the mods quits "
             "and starts again.", "default": "", "kind": "press", "url": "http://127.0.0.1:%d/key/restart_all" % port},
            {"id": "dump_units", "label": "Dump the units near you", "help": "Writes the units Game State sees into the dumps "
             "folder.", "default": "", "kind": "press", "url": "http://127.0.0.1:%d/key/dump_units" % port},
        ],
    }


LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # local services only, never through a proxy of Windows


def fetch_actions(port=HOTKEYS_PORT, timeout=1.5):
    """([row], None) with one row per action of every mod from AOT3 Hotkeys, or (None, reason)."""
    try:
        with LOCAL.open("http://127.0.0.1:%d/actions" % port, timeout=timeout) as r:
            doc = json.loads(r.read())
    except OSError:
        return None, tr("AOT3 Hotkeys is not running")
    except ValueError:
        return None, tr("AOT3 Hotkeys gave an answer that is not JSON")
    return rows_from_actions(doc), None


def rows_from_actions(doc):
    rows = []
    for m in (doc.get("mods") if isinstance(doc, dict) else None) or []:
        for a in m.get("actions") or []:
            # AOT3 Hotkeys gives "key" and "pad" as {"binding", "default", "source", "note"}
            k = a.get("key") if isinstance(a.get("key"), dict) else {"binding": a.get("key") or ""}
            p = a.get("pad") if isinstance(a.get("pad"), dict) else {"binding": a.get("pad") or ""}
            rows.append({"mod": m.get("mod"), "mod_title": m.get("title") or m.get("mod"), "id": a.get("id"),
                         "label": a.get("label"), "kind": a.get("kind"), "key": k.get("binding") or "", "pad": p.get("binding") or "",
                         "source": k.get("source") or p.get("source") or "", "note": k.get("note") or p.get("note") or ""})
    return rows


def rows_from_files(mods_dir):
    """The declared defaults from every mods\\<mod>\\hotkeys.json, for when AOT3 Hotkeys is not running."""
    rows = []
    try:
        folders = sorted(os.listdir(mods_dir))
    except OSError:
        return rows
    for folder in folders:
        path = os.path.join(mods_dir, folder, "hotkeys.json")
        try:
            with open(path, encoding="utf-8-sig") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict):
            continue
        for a in doc.get("actions") or []:
            if isinstance(a, dict):
                rows.append({"mod": doc.get("mod"), "mod_title": doc.get("title") or doc.get("mod"), "id": a.get("id"),
                             "label": a.get("label"), "kind": a.get("kind"), "key": a.get("default") or "",
                             "pad": a.get("pad") or "", "source": "default", "note": ""})
    return rows


def toggle_binding(rows, fallback):
    """The key that shows the window now: the Hotkeys binding of modloader/toggle when known, else the settings fallback."""
    for r in rows or []:
        if r.get("mod") == MOD_ID and r.get("id") == "toggle":
            return r.get("key") or ""
    return fallback


def open_hotkeys_page(port=HOTKEYS_PORT):
    req = urllib.request.Request("http://127.0.0.1:%d/open" % port, data=b"{}", method="POST",
                                 headers={"Content-Type": "application/json"})
    with LOCAL.open(req, timeout=3) as r:
        return r.status
