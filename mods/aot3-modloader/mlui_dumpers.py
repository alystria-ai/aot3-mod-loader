"""The Export tab (the dumpers): write what the game and the mods know to files, like UE4SS's object dumper and header generators.

Every dumper writes into the dumps folder (aot3mods\\dumps, or [Dumpers] Folder) with a name and a time stamp, for example
units_2026-12-10_14-03-22.csv, and returns the paths it wrote. Nothing reads or writes the game's own files.
"""
import csv
import io
import json
import os
import re
import time
import zipfile

from mlui_live import show
from modloader_strings import tr


def N_(text):
    """Marks an English text that is shown later through tr, so test_texts finds it."""
    return text

DUMPERS = [
    # key, title, what it writes, needs (state, game, memory or nothing)
    ("units", N_("Units near you"), N_("Every unit Game State sees: name, address, position, distance, facing, bearing. The UE4SS "
     "object dump for this engine."), "state"),
    ("state", N_("Whole live state"), N_("The full Game State answer as JSON, every field the Game data tab shows."), "state"),
    ("missions", N_("Mission table"), N_("The story missions Game State knows: id, task, quest title, chapter, story stage."), ""),
    ("bonds", N_("Bond points"), N_("The game's own friendship points and levels per character."), "state"),
    ("plugins", N_("Plugins and their exports"), N_("Every plugin file, its kind, whether it loaded and the functions it exports."), "game"),
    ("hotkeys", N_("Hotkeys of every mod"), N_("Every action AOT3 Hotkeys knows with its key and controller button."), ""),
    ("header", N_("Plugin header (C and C++)"), N_("aot3_modloader_api.h: the plugin functions the loader calls, the loader's own "
     "exports and the known game offsets of this build. The SDK for a native plugin."), ""),
    ("memory", N_("Memory region"), N_("Raw bytes of the running game at an address, as .bin and a hex listing. Read only."), "memory"),
    ("bundle", N_("Support bundle"), N_("One zip with the loader's log and status, every part's log, the settings and load order. "
     "Attach it to a bug report."), ""),
]


def stamp(now=None):
    return time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(now))


def _target(folder, base, ext, now=None):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "%s_%s.%s" % (base, stamp(now), ext))
    i = 2
    while os.path.exists(path):
        path = os.path.join(folder, "%s_%s_%d.%s" % (base, stamp(now), i, ext))
        i += 1
    return path


def _write_json(path, doc):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1, ensure_ascii=False)
    return path


def _write_csv(path, header, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f)
        out.writerow(header)
        for r in rows:
            out.writerow(["" if v is None else v for v in r])
    return path


def _table(folder, base, header, rows, doc, fmt, now=None):
    out = []
    if fmt in ("json", "both"):
        out.append(_write_json(_target(folder, base, "json", now), doc))
    if fmt in ("csv", "both"):
        out.append(_write_csv(_target(folder, base, "csv", now), header, rows))
    return out


def dump_units(state, folder, fmt="both", now=None):
    chars = state.get("characters") or []
    header = ["unit", "name", "person", "dist_m", "dy_m", "bearing_deg", "x", "y", "z", "facing_deg"]
    rows = []
    for c in chars:
        pos = c.get("pos") or [None, None, None]
        rows.append([c.get("unit"), c.get("name"), c.get("person"), c.get("dist_m"), c.get("dy_m"), c.get("bearing_deg"),
                     pos[0], pos[1], pos[2], c.get("facing_deg")])
    doc = {"written": stamp(now), "player": state.get("player"), "mission_id": state.get("mission_id"), "units": chars}
    return _table(folder, "units", header, rows, doc, fmt, now)


def dump_state(state, folder, now=None):
    return [_write_json(_target(folder, "state", "json", now), state)]


def dump_bonds(state, folder, fmt="both", now=None):
    bonds = state.get("game_bonds") or {}
    rows = [[name, b.get("points"), b.get("level")] for name, b in bonds.items() if isinstance(b, dict)]
    return _table(folder, "bonds", ["character", "points", "level"], rows, {"written": stamp(now), "game_bonds": bonds}, fmt, now)


def dump_missions(gamestate_dir, folder, fmt="both", now=None):
    """From the mission tables that ship with AOT3 Game State (mission_text.json, mission_stages.json)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("aot3_savestate_for_dump", os.path.join(gamestate_dir, "savestate.py"))
    if spec is None or not os.path.isfile(os.path.join(gamestate_dir, "savestate.py")):
        raise ValueError(tr("AOT3 Game State is not installed, so there is no mission table."))
    ss = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ss)
    text = ss.load_mission_text(os.path.join(gamestate_dir, "mission_text.json"))
    table = ss.load_table(os.path.join(gamestate_dir, "mission_stages.json")) if hasattr(ss, "load_table") else None
    missions = text.get("missions") or {}
    rows, doc_rows = [], []
    for mid in sorted(missions, key=lambda k: int(k) if str(k).isdigit() else 0):
        row = missions[mid]
        if not str(mid).isdigit() or not isinstance(row, list) or len(row) != 2:
            continue
        qrow = missions.get(str(row[1]))
        quest = qrow[0] if isinstance(qrow, list) and qrow else None
        chapter = next((c.get("name") for c in text.get("chapters") or [] if c.get("from", 0) <= int(mid) <= c.get("to", -1)), None)
        try:
            stage = ss.stage_for_mission(int(mid), table)
        except Exception:          # noqa: BLE001  an older Game State
            stage = None
        brief = (text.get("briefs") or {}).get(str(row[1]))
        rows.append([int(mid), row[0], row[1], quest, chapter, stage, brief])
        doc_rows.append({"id": int(mid), "task": row[0], "quest_id": row[1], "quest": quest, "chapter": chapter, "stage": stage,
                         "brief": brief})
    if not rows:
        raise ValueError(tr("The mission tables of AOT3 Game State were not found."))
    return _table(folder, "missions", ["id", "task", "quest id", "quest", "chapter", "stage", "brief"], rows,
                  {"written": stamp(now), "missions": doc_rows}, fmt, now)


def dump_hotkeys(actions, folder, fmt="both", now=None):
    rows = [[a.get("mod"), a.get("mod_title"), a.get("id"), a.get("label"), a.get("kind"), a.get("key"), a.get("pad"),
             a.get("source")] for a in actions]
    return _table(folder, "hotkeys", ["mod", "mod title", "action", "label", "kind", "key", "controller", "source"], rows,
                  {"written": stamp(now), "actions": actions}, fmt, now)


def dump_plugins(rows, exports_of, folder, now=None):
    lines = ["Plugins of the Mod Loader, written %s" % stamp(now), ""]
    for r in rows:
        lines.append("%s  (%s, %s%s)" % (r["rel"], r["kind_text"], r["state"], ", switched off" if not r["enabled"] else ""))
        if r.get("reason"):
            lines.append("  " + r["reason"])
        names = exports_of(r["path"]) if r.get("path") else None
        if names:
            for n in sorted(names):
                lines.append("  export " + n)
        elif names == []:
            lines.append("  no exports")
        lines.append("")
    path = _target(folder, "plugins", "txt", now)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return [path]


def known_offsets(gamestate_dir):
    """[(name, value, comment)] of the save root offsets AOT3 Game State reads (savestate.py), for the header."""
    out = []
    try:
        with open(os.path.join(gamestate_dir, "savestate.py"), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return out
    for m in re.finditer(r"^([A-Z][A-Z0-9_]+)\s*=\s*(0x[0-9A-Fa-f]+)\b[^\n]*$", text, re.M):
        out.append((m.group(1), int(m.group(2), 16)))
    return out


HEADER_TEXT = """// aot3_modloader_api.h, written by the Mod Loader window ({when}).
// The plugin contract of the Mod Loader for Attack on Titan 3 (dinput8.dll). Everything is optional: a plain DLL in plugins\\
// with only DllMain works. See the Mod Loader readme, "For mod authors".
#pragma once
#include <windows.h>

#ifdef __cplusplus
extern "C" {{
#endif

// ---- functions your plugin may export, the loader calls them
// Called once on the loader's worker thread, outside the loader lock, after [Plugins] DelayMs.
__declspec(dllexport) void __cdecl AOT3Plugin_Init(int loaderVersion);
// Export it to be loaded inside the loader's DllMain, before the game runs (only for code that must patch the game first).
__declspec(dllexport) int __cdecl AOT3Plugin_EarlyLoad(void);
// Every IDirectInput8 the game creates, also the ones created before your plugin loaded.
__declspec(dllexport) void __cdecl AOT3Plugin_DirectInputCreated(void* directInput8, const GUID* riid);

// ---- exports of the loader, look them up with GetProcAddress(GetModuleHandleW(L"dinput8.dll"), ...)
typedef int (__cdecl* PFN_AOT3Loader_Version)(void);                         // {version}
typedef const wchar_t* (__cdecl* PFN_AOT3Loader_GameDir)(void);              // the game folder with a trailing backslash
typedef int (__cdecl* PFN_AOT3Loader_PluginState)(const wchar_t* name);      // 1 loaded, 0 not yet, -1 failed or skipped, -2 unknown

#ifdef __cplusplus
}}
#endif

// ---- known offsets of AOT3.exe, checked on the build with sha256 3882b93a... (Steam, version 1.04 of 22 Dec 2026). Other builds differ.
// The save root: void* root = *(void**)((char*)GetModuleHandleW(NULL) + AOT3_ROOT_PTR_RVA)
{offsets}
"""


def write_header(gamestate_dir, folder, version=1, now=None):
    offs = known_offsets(gamestate_dir)
    lines = []
    for name, value in offs:
        lines.append("#define AOT3_%-22s 0x%X" % (name, value))
    text = HEADER_TEXT.format(when=stamp(now), version=version, offsets="\n".join(lines) or "// (AOT3 Game State is not installed)")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "aot3_modloader_api.h")
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(text)
    return [path]


def hexdump(data, base=0):
    out = []
    for i in range(0, len(data), 16):
        chunk = data[i:i + 16]
        hx = " ".join("%02x" % b for b in chunk)
        tx = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        out.append("%016x  %-47s  %s" % (base + i, hx, tx))
    return "\n".join(out)


MAX_MEMORY = 16 * 1024 * 1024


def dump_memory(mem, addr, length, folder, label="", now=None):
    if length <= 0 or length > MAX_MEMORY:
        raise ValueError(tr("A memory dump is 1 byte to 16 MB."))
    data = mem.read(addr, length)
    base = _target(folder, "memory_%x" % addr, "bin", now)
    with open(base, "wb") as f:
        f.write(data)
    txt = base[:-4] + ".txt"
    with open(txt, "w", encoding="utf-8") as f:
        f.write("%s, %d bytes at 0x%x\n\n" % (label or "memory", length, addr))
        f.write(hexdump(data[:65536], addr))
        if length > 65536:
            f.write("\n... the listing shows the first 64 KB, the .bin file holds all of it\n")
    return [base, txt]


def support_bundle(paths, folder, now=None):
    """A zip of the logs and settings a mod author needs to look at a problem. No save data, no game files."""
    path = _target(folder, "support", "zip", now)
    picks = []
    if paths.game:
        for rel in ("aot3_modloader.log", "aot3_modloader.log.old", "aot3_modloader.status.json", "aot_bg_mod.log", "aot3_ai.log",
                    "ModLoader-settings.ini", "aot3hook.ini", os.path.join("plugins", "load_order.txt"),
                    os.path.join("plugins", "aot3_launcher.log"), os.path.join("plugins", "aot3_modloader.ini")):
            picks.append((os.path.join(paths.game, rel), "game/" + rel.replace("\\", "/")))
    try:
        for n in sorted(os.listdir(paths.logs)):
            if n.endswith((".log", ".json")):
                picks.append((os.path.join(paths.logs, n), "logs/" + n))
    except OSError:
        pass
    picks.append((os.path.join(paths.mods, "mods.txt"), "mods/mods.txt"))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        listing = io.StringIO()
        for src, arc in picks:
            if os.path.isfile(src) and os.path.getsize(src) <= 8 * 1024 * 1024:
                z.write(src, arc)
                listing.write("%s\n" % arc)
        z.writestr("README.txt", "Support bundle of the Mod Loader, written %s.\nFiles:\n%s" % (stamp(now), listing.getvalue()))
    return [path]


def recent(folder, limit=12):
    try:
        names = [n for n in os.listdir(folder) if os.path.isfile(os.path.join(folder, n))]
    except OSError:
        return []
    names.sort(key=lambda n: os.path.getmtime(os.path.join(folder, n)), reverse=True)
    return [(n, os.path.getsize(os.path.join(folder, n)), os.path.getmtime(os.path.join(folder, n))) for n in names[:limit]]


def prune_crashdumps(folder, keep):
    """Delete the oldest crash_*.dmp beyond keep. Returns the names deleted."""
    try:
        names = sorted((n for n in os.listdir(folder) if n.startswith("crash_") and n.endswith(".dmp")),
                       key=lambda n: os.path.getmtime(os.path.join(folder, n)), reverse=True)
    except OSError:
        return []
    gone = []
    for n in names[keep:]:
        try:
            os.remove(os.path.join(folder, n))
            gone.append(n)
        except OSError:
            pass
    return gone


def size_text(n):
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "bytes" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return str(n)


__all__ = ["DUMPERS", "dump_units", "dump_state", "dump_bonds", "dump_missions", "dump_hotkeys", "dump_plugins", "write_header",
           "dump_memory", "support_bundle", "recent", "prune_crashdumps", "hexdump", "size_text", "show"]
