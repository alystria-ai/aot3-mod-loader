"""Project Liberio mode: AOT3 Mod Loader as the game's XAudio2_9.dll instead of dinput8.dll.

Project Liberio (the free launcher for the fan made Liberio Editions, on GitHub, not on Nexus) looks into the game folder before it
starts an edition. Up to 1.2.9 it refuses to start, and since 1.2.10 it starts the game without any mod loader, on purpose, when it
finds one of these:

  - a file named dinput8.dll, dinput.dll, d3d9, d3d10, d3d11, d3d12, dxgi, ddraw, dsound, winmm, version, wininet, winhttp,
    xinput1_3, xinput1_4, xinput9_1_0, msacm32, msvfw32, binkw64 or vorbisfile (.dll) whose company is not Microsoft,
  - an .asi file directly in the game folder, in scripts or in plugins.

It only looks at file names (and the company text of the DLL), it does not look at what the file does. AOT3.exe also imports
XAudio2_9.dll, which is not in that list, so the same Mod Loader file works under that name too (src\\xaudio2_entry.h). This tool
moves the loader to that name and the .asi files of scripts and plugins into plugins\\asi, which Mod Loader loads as well and
Liberio does not look into. Nothing is deleted or overwritten. Everything it moves is written to aot3mods\\liberio-mode.json,
so "off" puts the files back.

    python liberio_mode.py on          switch Liberio mode on (what "Liberio Mode ON.bat" runs)
    python liberio_mode.py off         back to dinput8.dll
    python liberio_mode.py check       what Liberio would complain about, and what "on" would do. Changes nothing.

Mods that must stay as they are (a root .asi such as First Person or Enhanced Sliders, a ReShade dxgi.dll) are named in the
answer. With one of them there Liberio leaves Mod Loader out too, and this tool leaves them alone. Python standard library only. Every text here is
read by players, so it has no dashes or semicolons.
"""
import ctypes
import json
import os
import shutil
import struct
import sys

try:
    import othermods
except ImportError:                     # run from another folder
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import othermods

tr, N_ = othermods.tr, othermods.N_      # the texts of this tool are translated like the window's (English when there is no table)

# the names that Project Liberio 1.2.7 to 2.0.1 checks (Liberio.Core.dll, class ModLoaders), in its order
PROXY_NAMES = ("dinput8.dll", "dinput.dll", "d3d9.dll", "d3d10.dll", "d3d11.dll", "d3d12.dll", "dxgi.dll", "ddraw.dll", "dsound.dll",
               "winmm.dll", "version.dll", "wininet.dll", "winhttp.dll", "xinput1_3.dll", "xinput1_4.dll", "xinput9_1_0.dll",
               "msacm32.dll", "msvfw32.dll", "binkw64.dll", "vorbisfile.dll")
ASI_FOLDERS = ("", "scripts", "plugins")        # "" is the game folder itself
ENTRY = "XAudio2_9.dll"
LOADER = "dinput8.dll"
STATE = ("aot3mods", "liberio-mode.json")
PARK = ("aot3mods", "liberio-mode")
ASI_HOME = ("plugins", "asi")
SPARE = ("aot3mods", "mods", "aot3-modloader", "dinput8.dll")


# ---------------------------------------------------------------- what Liberio sees
def company_name(path):
    """The CompanyName of a file's version resource ("" when it has none). Liberio skips files whose company says Microsoft."""
    try:
        v = ctypes.WinDLL("version", use_last_error=True)
        v.GetFileVersionInfoSizeW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
        v.GetFileVersionInfoSizeW.restype = ctypes.c_uint32
        v.GetFileVersionInfoW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        v.VerQueryValueW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32)]
        size = v.GetFileVersionInfoSizeW(path, None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not v.GetFileVersionInfoW(path, 0, size, buf):
            return ""
        ptr, n = ctypes.c_void_p(), ctypes.c_uint32()
        if not v.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(ptr), ctypes.byref(n)) or n.value < 4:
            return ""
        lang, page = struct.unpack("<HH", ctypes.string_at(ptr.value, 4))
        if not v.VerQueryValueW(buf, "\\StringFileInfo\\%04x%04x\\CompanyName" % (lang, page), ctypes.byref(ptr), ctypes.byref(n)) or not n.value:
            return ""
        return ctypes.wstring_at(ptr.value)
    except (OSError, AttributeError, ValueError):
        return ""


def liberio_sees(game, company=company_name):
    """What Project Liberio (1.2.7 to 2.0.1) would list as "Another mod loader": [{"rel", "kind", "ours"}], kind proxy or asi."""
    found = []
    for name in PROXY_NAMES:
        path = os.path.join(game, name)
        if os.path.isfile(path) and "microsoft" not in company(path).lower():
            found.append({"rel": name, "kind": "proxy", "ours": is_ours(path)})
    for folder in ASI_FOLDERS:
        base = os.path.join(game, folder) if folder else game
        try:
            names = sorted(os.listdir(base), key=str.lower)
        except OSError:
            continue
        for n in names:
            if n.lower().endswith(".asi") and os.path.isfile(os.path.join(base, n)):
                found.append({"rel": folder + "\\" + n if folder else n, "kind": "asi", "ours": False})
    return found


def is_ours(path):
    return othermods.is_our_loader(othermods.read_head(path))


# ---------------------------------------------------------------- the plan
def plan(game, company=company_name):
    """What "on" would do. Returns {"state", "steps", "blockers", "lines"}.

    state: no-game, no-loader (no copy of Mod Loader to use), xaudio-foreign (another file is called XAudio2_9.dll),
           unreadable, on (already like this, nothing to move), ready (steps follow).
    steps: [{"op": "copy" or "move", "src", "dest", "why"}] in the order they run.
    blockers: the files that still make Liberio leave Mod Loader out after the steps, why this tool does not move them, what to do."""
    out = {"state": "ready", "steps": [], "blockers": [], "lines": []}
    if not game or not os.path.isfile(os.path.join(game, "AOT3.exe")):
        out.update(state="no-game", lines=[tr("AOT3.exe was not found here, so this is not the game folder.")])
        return out
    live = os.path.join(game, LOADER)
    entry = os.path.join(game, ENTRY)
    spare = os.path.join(game, *SPARE)
    live_ours = os.path.isfile(live) and is_ours(live)
    live_there = os.path.lexists(live)
    if live_there and os.path.isfile(live) and othermods.read_head(live) is None:
        out.update(state="unreadable", lines=[tr("The dinput8.dll in the game folder could not be read, so nothing was changed. Close the game and try again.")])
        return out
    entry_ours = os.path.isfile(entry) and is_ours(entry)
    if os.path.lexists(entry) and not entry_ours:
        out.update(state="xaudio-foreign", lines=[tr("The game folder already has a file called XAudio2_9.dll that is not AOT3 Mod Loader. "
                                                  "Nothing was changed. Move that file away first.")])
        return out
    source = live if live_ours else spare if is_ours(spare) else None
    if not entry_ours and source is None:
        out.update(state="no-loader", lines=[tr("No copy of AOT3 Mod Loader was found to use (dinput8.dll of the game folder or "
                                             "aot3mods\\mods\\aot3-modloader\\dinput8.dll). Extract the Mod Loader download into the "
                                             "game folder again, then run this again.")])
        return out
    if not entry_ours:
        out["steps"].append({"op": "copy", "src": source, "dest": entry, "why": tr("AOT3 Mod Loader becomes the game's XAudio2_9.dll")})
    # the dinput8.dll of the game folder
    if live_there:
        if live_ours:
            out["steps"].append({"op": "move", "src": live, "dest": othermods.unique(os.path.join(game, *PARK, LOADER)),
                                 "why": tr("AOT3 Mod Loader's own dinput8.dll leaves the game folder")})
        else:
            mod = othermods.identify(live, game)
            if mod and mod.get("where"):
                dest = os.path.join(game, *mod["where"])
            elif mod:
                dest = os.path.join(game, *othermods.PARKED, mod["name"], LOADER)
            else:
                dest = os.path.join(game, "plugins", "dinput8", "Other mod %s" % othermods.sha8(othermods.read_head(live) or b""), LOADER)
            if os.path.lexists(dest):
                dest = othermods.unique(os.path.join(game, *othermods.PARKED, (mod or {}).get("name", "Other mod"), LOADER))
            out["steps"].append({"op": "move", "src": live, "dest": dest, "why": tr("%s moves out of the game folder, where Mod Loader runs it")
                                 % (mod["name"] if mod else tr("another mod's dinput8.dll"))})
    # other mods' files Liberio looks at
    for item in liberio_sees(game, company):
        rel = item["rel"]
        if rel.lower() == LOADER or item["ours"]:
            continue
        if item["kind"] == "proxy":
            out["blockers"].append(tr("%s is in the game folder. Another mod needs it there, so it was not moved. While it is there, "
                                   "Liberio starts the game without Mod Loader. Move this file out of the game folder while you play the "
                                   "Liberio Edition, and put it back afterwards.") % rel)
            continue
        folder = rel.rsplit("\\", 1)[0] if "\\" in rel else ""
        if not folder:
            out["blockers"].append(tr("%s is an .asi file in the game folder itself. Its mod needs it there (it looks for its files next to "
                                   "itself), so it was not moved. While it is there, Liberio starts the game without Mod Loader. Move this "
                                   "file out of the game folder while you play the Liberio Edition, and put it back afterwards.") % rel)
            continue
        src = os.path.join(game, rel)
        dest = othermods.unique(os.path.join(game, *ASI_HOME, os.path.basename(rel)))
        out["steps"].append({"op": "move", "src": src, "dest": dest, "why": tr("%s goes to plugins\\asi, which Mod Loader loads and Liberio does not look into") % rel})
    if not out["steps"] and entry_ours:
        out["state"] = "on"
    return out


def describe(p, game):
    lines = list(p["lines"])
    for s in p["steps"]:
        verb = tr("Copy") if s["op"] == "copy" else tr("Move")
        lines.append(tr("%s %s to %s (%s).") % (verb, os.path.relpath(s["src"], game), os.path.relpath(s["dest"], game), s["why"]))
    lines += p["blockers"]
    return lines


# ---------------------------------------------------------------- doing it
def read_state(game):
    try:
        with open(os.path.join(game, *STATE), "r", encoding="utf-8") as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(game, doc):
    path = os.path.join(game, *STATE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1)
    os.replace(tmp, path)


def switch_on(game, apply=True, company=company_name):
    """Do the plan (or only describe it). Returns the plan plus "done" and "error". A failure undoes every step before it, so the game
    folder is never left without a loader."""
    p = plan(game, company)
    p["done"] = p["state"] == "on" and not p["blockers"]
    p["error"] = ""
    if p["state"] not in ("ready", "on"):
        p["lines"] = describe(p, game)
        return p
    if not apply:
        p["lines"] = describe(p, game)
        return p
    moved = []
    created = []
    tmp = None
    try:
        for s in p["steps"]:
            if s["op"] != "copy":
                continue
            tmp = othermods.unique(s["dest"] + ".new")
            with open(s["src"], "rb") as fi, open(tmp, "xb") as fo:
                created.append(tmp)
                shutil.copyfileobj(fi, fo)
            if othermods.file_hash(tmp) != othermods.file_hash(s["src"]) or not is_ours(tmp):
                raise OSError(5, tr("the copy of Mod Loader is not whole"), tmp)
        for s in p["steps"]:
            if s["op"] == "move":
                othermods.move_no_overwrite(s["src"], s["dest"])
                moved.append((s["src"], s["dest"]))
        for s in p["steps"]:
            if s["op"] == "copy":
                os.rename(tmp, s["dest"])          # never replaces a file that appeared meanwhile
                created = [c for c in created if c != tmp]
                tmp = None
        doc = read_state(game)
        doc.update(version=1, on=True, moves=doc.get("moves", []) + [[a, b] for a, b in moved])
        doc["moves"] = [[os.path.relpath(a, game), os.path.relpath(b, game)] if os.path.isabs(a) else [a, b] for a, b in doc["moves"]]
        write_state(game, doc)
        p["done"] = not p["blockers"]
        p["state"] = "on"
    except OSError as e:
        for src, dest in reversed(moved):
            try:
                os.rename(dest, src)
            except OSError:
                p["lines"].append(tr("The file %s stays in %s.") % (os.path.basename(src), os.path.relpath(dest, game)))
        p["error"] = tr("A file could not be moved or copied (%s). Close the game and try again. Everything was put back.") % (e.strerror or e)
        p["state"] = "ready"
    finally:
        for c in created:
            try:
                os.remove(c)                      # only our own new copy of Mod Loader
            except OSError:
                pass
    p["lines"] = describe(p, game) + ([tr("Liberio mode is on.")] if p["state"] == "on" else []) + ([p["error"]] if p["error"] else [])
    return p


def switch_off(game, apply=True):
    """Back to dinput8.dll: Mod Loader's dinput8.dll returns, XAudio2_9.dll (ours) is parked, the .asi files go back."""
    out = {"state": "ready", "steps": [], "blockers": [], "lines": [], "done": False, "error": ""}
    if not game or not os.path.isfile(os.path.join(game, "AOT3.exe")):
        out.update(state="no-game", lines=[tr("AOT3.exe was not found here, so this is not the game folder.")])
        return out
    entry = os.path.join(game, ENTRY)
    live = os.path.join(game, LOADER)
    if not (os.path.isfile(entry) and is_ours(entry)):
        out.update(state="off", done=True, lines=[tr("Liberio mode is not on (no AOT3 Mod Loader as XAudio2_9.dll). Nothing to do.")])
        return out
    park_loader = os.path.join(game, *PARK, LOADER)
    spare = os.path.join(game, *SPARE)
    if not os.path.lexists(live):
        if is_ours(park_loader):
            out["steps"].append({"op": "move", "src": park_loader, "dest": live, "why": tr("AOT3 Mod Loader is the game's dinput8.dll again")})
        else:
            source = spare if is_ours(spare) else entry
            out["steps"].append({"op": "copy", "src": source, "dest": live, "why": tr("AOT3 Mod Loader is the game's dinput8.dll again")})
    out["steps"].append({"op": "move", "src": entry, "dest": othermods.unique(os.path.join(game, *PARK, ENTRY)),
                         "why": tr("XAudio2_9.dll (the second entry) leaves the game folder")})
    doc = read_state(game)
    for src_rel, dest_rel in reversed(doc.get("moves", [])):
        src, dest = os.path.join(game, src_rel), os.path.join(game, dest_rel)
        if src_rel.lower().endswith(".asi") and os.path.isfile(dest) and not os.path.lexists(src):
            out["steps"].append({"op": "move", "src": dest, "dest": src, "why": tr("the .asi file goes back where it was")})
    if not apply:
        out["lines"] = describe(out, game)
        return out
    moved, tmp = [], None
    try:
        for s in out["steps"]:
            if s["op"] == "copy":
                tmp = othermods.unique(s["dest"] + ".new")
                with open(s["src"], "rb") as fi, open(tmp, "xb") as fo:
                    shutil.copyfileobj(fi, fo)
                if not is_ours(tmp):
                    raise OSError(5, tr("the copy of Mod Loader is not whole"), tmp)
        for s in out["steps"]:
            if s["op"] == "move":
                othermods.move_no_overwrite(s["src"], s["dest"])
                moved.append((s["src"], s["dest"]))
        for s in out["steps"]:
            if s["op"] == "copy":
                os.rename(tmp, s["dest"])
                tmp = None
        doc.update(on=False, moves=[])
        write_state(game, doc)
        out.update(state="off", done=True)
    except OSError as e:
        for src, dest in reversed(moved):
            try:
                os.rename(dest, src)
            except OSError:
                pass
        out["error"] = tr("A file could not be moved or copied (%s). Close the game and try again. Everything was put back.") % (e.strerror or e)
    finally:
        if tmp and os.path.isfile(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    out["lines"] = describe(out, game) + ([tr("Liberio mode is off. AOT3 Mod Loader is the game's dinput8.dll again.")] if out["done"] else []) + \
        ([out["error"]] if out["error"] else [])
    return out


def game_folder_from_here():
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.dirname(os.path.dirname(os.path.dirname(here)))


def main(argv):
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    args = [a for a in argv if not a.startswith("--")]
    cmd = args[0].lower() if args else "check"
    game = os.path.abspath(args[1]) if len(args) > 1 else game_folder_from_here()
    if cmd == "on":
        result = switch_on(game)
        ok = result["done"] or result["state"] == "on"
    elif cmd == "off":
        result = switch_off(game)
        ok = result["done"]
    elif cmd == "check":
        seen = liberio_sees(game)
        print(tr("Project Liberio would list as another mod loader: %s") % (", ".join(i["rel"] for i in seen) if seen else tr("nothing")))
        result = switch_on(game, apply=False)
        ok = True
    else:
        print(tr("Use: liberio_mode.py on | off | check [game folder]"))
        return 2
    for ln in result["lines"]:
        print(ln)
    if cmd == "on" and result["state"] == "on" and result["blockers"]:
        print(tr("Liberio will still start the game without Mod Loader because of the files above."))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
