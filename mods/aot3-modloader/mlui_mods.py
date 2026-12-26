"""The Mods tab's data: the plugins dinput8.dll loads and the mod parts the supervisor runs.

Plugins: aot3_modloader.status.json of the last game start (what loaded, what failed and why), the plugin files on disk now,
and plugins\\load_order.txt (order and `-name` to switch one off). The order rules are the loader's own (src\\loader_rules.h),
so the tab shows the order the next game start will use. A change counts from the next game start, like a C++ mod in UE4SS.

Other mods' dinput8.dll files (kind dinput8-proxy) also get a way to run: off, late (a normal plugin) or early (before the game and
chained into DirectInput8Create). The rules are the loader's (src\\loader_rules.h): the player's choice in plugins\\outside_mods.ini,
else the mod's own manifest <name>.aot3.ini, else the default of the place. A change counts from the next game start.

Parts: the supervisor's part table for the installed mods, mods.txt (on or off from the next start), supervisor.json (which
part runs with which process id, which were stopped by request) and each part's /health. Restart, stop and start go to the
running supervisor through supervisor.control.
"""
import ctypes
import json
import os
import re
import struct
import sys

from mlui_paths import HERE
from modloader_strings import tr

try:
    import othermods          # the Nexus mods that Mod Loader knows by their bytes (names, overlaps, files moved into place)
except ImportError:           # a copy of the Mod Loader files without it still works
    othermods = None


def N_(text):
    """Marks an English text that is shown later through tr, so test_texts finds it."""
    return text


LAUNCHER = os.path.join(os.path.dirname(HERE), "aot3-launcher")
if LAUNCHER not in sys.path:
    sys.path.append(LAUNCHER)

KIND_TEXT = {"plugin": N_("plugin"), "early": N_("early plugin"), "dinput8-proxy": N_("other mod's dinput8.dll"),
             "loader-copy": N_("loader copy"), "old-hook": N_("old AOT3 Hook"), "not-a-dll": N_("not a DLL")}
WIN_ERRORS = {126: N_("A DLL it needs is missing."), 127: N_("A function it needs is missing from a DLL (an old Windows or runtime)."),
              193: N_("It is not a 64 bit DLL."), 1114: N_("Its own start code refused to load (DllMain returned FALSE or crashed)."),
              5: N_("Windows refused access to the file."), 2: N_("The file is gone.")}


# ------------------------------------------------------------------ PE export names (the loader's PeExportNames, in Python)
def pe_exports(data):
    """The export names of an x64 DLL from its file bytes, or None when it is not a PE32+ x64 file."""
    def u16(o):
        return struct.unpack_from("<H", data, o)[0] if o + 2 <= len(data) else None

    def u32(o):
        return struct.unpack_from("<I", data, o)[0] if o + 4 <= len(data) else None
    if u16(0) != 0x5A4D:
        return None
    pe = u32(0x3C)
    if pe is None or u32(pe) != 0x00004550:
        return None
    machine, nsec, opt_size = u16(pe + 4), u16(pe + 6), u16(pe + 20)
    opt = pe + 24
    if u16(opt) != 0x20B or machine != 0x8664:
        return None
    ndirs, exp_rva = u32(opt + 108), u32(opt + 112)
    if not ndirs or not exp_rva:
        return []
    sec = opt + opt_size

    def off(rva):
        for i in range(nsec or 0):
            s = sec + i * 40
            vsize, va, raw_size, raw_ptr = u32(s + 8), u32(s + 12), u32(s + 16), u32(s + 20)
            if None in (vsize, va, raw_size, raw_ptr):
                return None
            if va <= rva < va + max(vsize, raw_size):
                o = raw_ptr + rva - va
                return o if o < len(data) else None
        return None
    eo = off(exp_rva)
    if eo is None:
        return []
    count, names_rva = u32(eo + 24), u32(eo + 32)
    no = off(names_rva) if names_rva else None
    if count is None or no is None or count > 65536:
        return []
    out = []
    for i in range(count):
        nr = u32(no + i * 4)
        so = off(nr) if nr else None
        if so is None:
            continue
        end = data.find(b"\0", so, so + 256)
        out.append(data[so:end if end >= 0 else so + 256].decode("ascii", "replace"))
    return out


def file_exports(path, cap=64 * 1024 * 1024):
    try:
        if os.path.getsize(path) > cap:
            return None
        with open(path, "rb") as f:
            return pe_exports(f.read())
    except OSError:
        return None


def classify(path):
    """The loader's kind for a file, from its bytes (as loader_rules.h Classify)."""
    try:
        with open(path, "rb") as f:
            data = f.read(64 * 1024 * 1024 + 1)
    except OSError:
        return "not-a-dll"
    names = pe_exports(data) if len(data) <= 64 * 1024 * 1024 else None
    if names is None:
        return "not-a-dll"
    di = "DirectInput8Create" in names
    if di and b"AOT3 Mod Loader v" in data:
        return "loader-copy"
    if di and b"AOT3 Hook v" in data:
        return "old-hook"
    if di:
        return "dinput8-proxy"
    if "AOT3Plugin_EarlyLoad" in names:
        return "early"
    return "plugin"


def windows_error(code):
    if not code:
        return ""
    text = tr(WIN_ERRORS.get(code))
    if text:
        return tr("%s (Windows error %d)") % (text, code)
    try:
        buf = ctypes.create_unicode_buffer(512)
        n = ctypes.windll.kernel32.FormatMessageW(0x1000 | 0x200, None, code, 0, buf, 512, None)
        if n:
            return tr("%s (Windows error %d)") % (buf.value.strip().rstrip("."), code)
    except Exception:            # noqa: BLE001  not on Windows
        pass
    return tr("Windows error %d") % code


# ------------------------------------------------------------------ load_order.txt and the loader's order
class Rule:
    def __init__(self, name, off):
        self.name, self.off = name, off

    def matches(self, rel):
        want, have = self.name.lower(), rel.lower()
        if "\\" in want:
            return want == have
        return want == have.rsplit("\\", 1)[-1]


def parse_order(text):
    rules = []
    for line in (text or "").splitlines():
        line = line.split("#", 1)[0].strip().lstrip("﻿").strip()
        if not line:
            continue
        off = line.startswith("-")
        name = line[1:].strip() if off else line
        if name:
            rules.append(Rule(name.replace("/", "\\"), off))
    return rules


def candidates(game, asi=True):
    """The plugin files the loader would list, as groups of relative paths: plugins\\*.dll, plugins\\dinput8\\*.dll with one folder
    level below it, then .asi in the game folder, scripts\\, plugins\\ and plugins\\asi\\."""
    def listing(sub, ext):
        folder = os.path.join(game, sub) if sub else game
        try:
            names = [n for n in os.listdir(folder) if n.lower().endswith(ext) and os.path.isfile(os.path.join(folder, n))]
        except OSError:
            return []
        return [(sub + "\\" + n) if sub else n for n in names]

    def below(sub, ext):
        out = []
        try:
            kids = [n for n in os.listdir(os.path.join(game, sub)) if os.path.isdir(os.path.join(game, sub, n))]
        except OSError:
            return out
        for k in kids:
            out += listing(sub + "\\" + k, ext)
        return out
    groups = [listing("plugins", ".dll"), listing("plugins\\dinput8", ".dll") + below("plugins\\dinput8", ".dll")]
    if asi:
        groups += [listing("", ".asi"), listing("scripts", ".asi"), listing("plugins", ".asi"), listing("plugins\\asi", ".asi")]
    return groups


def order(groups, rules):
    """[(rel, off)] in load order: each group sorted without case, then the files load_order.txt names move to the front."""
    rest = []
    for g in groups:
        rest += [[r, False] for r in sorted(g, key=str.lower)]
    front = []
    for rule in rules:
        i = 0
        while i < len(rest):
            if rule.matches(rest[i][0]):
                if rule.off:
                    rest[i][1] = True
                else:
                    front.append(rest.pop(i))
                    continue
            i += 1
    return [(r, off) for r, off in front + rest]


def read_text(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read()
    except (OSError, UnicodeDecodeError, TypeError):
        return ""


ORDER_HEAD = ["# Load order of the Mod Loader. Listed files load first, in this order. A line -name.dll switches that file off.",
              "# The Mods tab of the Mod Loader window writes this file. A change counts from the next game start."]


def write_order(path, ordered, off):
    """Write load_order.txt: comment lines of the old file stay at the top, then every file in `ordered` (bare names when the
    name is unique, else the path), then a -name line for each file in `off`."""
    old = read_text(path).splitlines()
    head = [l for l in old if l.strip().startswith("#")] or ORDER_HEAD
    base = [r.rsplit("\\", 1)[-1].lower() for r in ordered + list(off)]

    def name(rel):
        b = rel.rsplit("\\", 1)[-1]
        return b if base.count(b.lower()) == 1 else rel
    lines = head + [name(r) for r in ordered if r not in off] + ["-" + name(r) for r in off]
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)


# ------------------------------------------------------------------ other mods' dinput8.dll: how they run
OUTSIDE_HEAD = ["; How other mods' dinput8.dll files run. The Mods tab of the Mod Loader window writes this file.",
                "; early = before the game and chained into DirectInput8Create, late = like a normal plugin after the game started.",
                "; A change counts from the next game start. A name is a path from the game folder or a bare file name."]


def ini_section(text, section):
    """[(key, value)] of one ini section, the loader's reading (";" and "#" start a comment, names without case, "/" in a key
    is a backslash)."""
    out, cur, want = [], "", section.lower()
    for ln in (text or "").splitlines():
        for ch in (";", "#"):
            if ch in ln:
                ln = ln.split(ch, 1)[0]
        ln = ln.strip().lstrip("﻿").strip()
        if not ln:
            continue
        if ln.startswith("["):
            cur = ln[1:ln.index("]")].strip().lower() if "]" in ln else ""
            continue
        if cur != want or "=" not in ln:
            continue
        k, v = ln.split("=", 1)
        k = k.strip().replace("/", "\\")
        if k:
            out.append((k, v.strip()))
    return out


def parse_mode(text):
    t = (text or "").strip().lower()
    if t in ("early", "elevated", "1"):
        return "early"
    if t in ("late", "normal", "0"):
        return "late"
    if t in ("off", "no", "disabled"):
        return "off"
    return ""


def parse_modes(text):
    """[(name, mode)] from [LoadMode] of outside_mods.ini."""
    return [(k, parse_mode(v)) for k, v in ini_section(text, "LoadMode") if parse_mode(v)]


def mode_from_rules(rules, rel):
    mode = ""
    for name, m in rules:
        if Rule(name, False).matches(rel):
            mode = m
    return mode


def manifest_rel(rel):
    slash = max(rel.rfind("\\"), rel.rfind("/"))
    dot = rel.rfind(".")
    return (rel + ".aot3.ini") if dot < 0 or dot < slash else rel[:dot] + ".aot3.ini"


def mode_from_manifest(text):
    for k, v in ini_section(text, "AOT3Mod"):
        if k.lower() == "load":
            return parse_mode(v)
    return ""


def in_dinput8_folder(rel):
    return rel.lower().startswith("plugins\\dinput8\\")


def resolve_mode(rel, off_by_order, from_player, from_manifest):
    """(mode, source, chain) exactly as the loader decides: load_order.txt off, the player, the manifest, the default of the
    place (late in plugins\\dinput8\\, early without the chain everywhere else)."""
    if off_by_order:
        return "off", "load_order.txt", False
    if from_player:
        return from_player, "outside_mods.ini", from_player == "early"
    if from_manifest:
        return from_manifest, "manifest", from_manifest == "early"
    return ("late" if in_dinput8_folder(rel) else "early"), "default", False


def runs_text(mode, source, chain):
    if mode == "off":
        return tr("Off, it is not loaded")
    if mode == "late":
        return tr("Late, like a normal plugin (its start code runs after the game started)")
    if chain:
        return tr("Early, before the game, and DirectInput8Create is chained through it")
    return tr("Early, before the game, as it always ran. DirectInput is not routed through it")


def set_outside_mode(paths, rel, mode):
    """Write the player's choice into plugins\\outside_mods.ini: early, late, or "" to go back to the default. The name written is
    the path from the game folder, so two files called dinput8.dll stay apart. A file that load_order.txt switched off is
    switched on again (a choice of early or late means the player wants it)."""
    if mode not in ("early", "late", ""):
        raise ValueError("mode must be early, late or empty")
    path = paths.outside_ini
    old = read_text(path).splitlines()
    lines, in_sec, done = [], False, False

    def same(line):
        k = line.split("=", 1)[0].strip().replace("/", "\\").lower()
        return "=" in line and k == rel.lower()
    for ln in old:
        st = ln.strip()
        if st.startswith("["):
            if in_sec and not done and mode:
                lines.append("%s = %s" % (rel, mode))
                done = True
            in_sec = st.lower().startswith("[loadmode]")
            lines.append(ln)
            continue
        if in_sec and same(st.split(";", 1)[0]):
            if mode and not done:
                lines.append("%s = %s" % (rel, mode))
                done = True
            continue
        lines.append(ln)
    if not done and mode:
        if not any(l.strip().lower().startswith("[loadmode]") for l in lines):
            if not lines:
                lines += OUTSIDE_HEAD
            lines.append("[LoadMode]")
        lines.append("%s = %s" % (rel, mode))
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)
    if mode:
        rules = parse_order(read_text(paths.load_order))
        if any(r.off and r.matches(rel) for r in rules):
            set_plugin_enabled(paths, rel, True)


# ------------------------------------------------------------------ plugin rows
def read_status(paths):
    try:
        with open(paths.status_json, encoding="utf-8") as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def plugin_rows(paths, asi=True):
    """One dict per plugin file: rel, name, kind, state (loaded, failed, skipped, off, pending, new), enabled (from
    load_order.txt now), error, reason, note, init, position. A file that is in the status but gone from disk is "gone"."""
    if not paths.game:
        return []
    status = read_status(paths) or {}
    last = {p.get("file", "").lower(): p for p in status.get("plugins", []) if isinstance(p, dict)}
    rules = parse_order(read_text(paths.load_order))
    player = parse_modes(read_text(paths.outside_ini))
    rows = []
    for i, (rel, off) in enumerate(order(candidates(paths.game, asi), rules)):
        p = last.pop(rel.lower(), None)
        full = os.path.join(paths.game, rel)
        kind = p.get("kind") if p else classify(full)
        state = p.get("state", "pending") if p else "new"
        if state == "pending" and status.get("phase") == "done":
            state = "pending"
        err = int(p.get("error") or 0) if p else 0
        row = {"rel": rel, "name": rel.rsplit("\\", 1)[-1], "kind": kind, "kind_text": tr(KIND_TEXT.get(kind, kind)),
               "state": state, "enabled": not off, "error": err, "reason": windows_error(err) if state == "failed" else "",
               "note": (p or {}).get("note", "") or ("not loaded yet, it is new since the last game start" if not p else ""),
               "init": bool((p or {}).get("init")), "position": i + 1, "path": full,
               "outside": kind == "dinput8-proxy", "mode": "", "mode_source": "", "chain": False, "runs": "", "ran": "",
               "crashed": bool((p or {}).get("crashed")), "effect": (p or {}).get("effect", "") or "", "overlap": [], "moved": ""}
        if row["outside"]:
            mode, source, chain = resolve_mode(rel, off, mode_from_rules(player, rel), mode_from_manifest(read_text(os.path.join(
                paths.game, manifest_rel(rel)))))
            row.update(mode=mode, mode_source=source, chain=chain, runs=runs_text(mode, source, chain))
            if p and p.get("mode"):
                row["ran"] = runs_text(p["mode"], p.get("mode_source", ""), bool(p.get("chained")))
        rows.append(row)
    for key, p in last.items():
        if p.get("state") != "loaded":
            continue                     # it was never in the game, so nothing is missing
        rows.append({"rel": p.get("file"), "name": p.get("file", "").rsplit("\\", 1)[-1], "kind": p.get("kind"),
                     "kind_text": tr(KIND_TEXT.get(p.get("kind"), p.get("kind"))), "state": "gone", "enabled": False, "error": 0,
                     "reason": "", "note": "loaded at the last game start, the file is gone now", "init": False, "position": None,
                     "path": os.path.join(paths.game, p.get("file", "")), "outside": False, "mode": "", "mode_source": "",
                     "chain": False, "runs": "", "ran": "", "crashed": False, "effect": "", "overlap": [], "moved": ""})
    add_known_notes(paths, rows)
    return rows


def add_known_notes(paths, rows):
    """What othermods.py can add to a row: "older" (the mod only knows an older game version), "overlap" (the names of
    the mods that change the same part of the game, so the player is told to keep one) and "moved" (Mod Loader moved the file here from a folder where nothing loads it)."""
    for r in rows:
        r.setdefault("overlap", [])
        r.setdefault("moved", "")
        r.setdefault("older", False)
        r.setdefault("wrong_fix", False)
        r.setdefault("self_off", "")
    if othermods is None or not paths.game:
        return
    try:
        off = {r["rel"].lower() for r in rows if r.get("rel") and not r["enabled"]}
        over = othermods.overlaps(paths.game, off)
        for r in rows:
            if not r.get("path") or r["state"] == "gone" or r["kind"] in ("loader-copy", "old-hook", "not-a-dll"):
                continue
            mod = othermods.identify(r["path"])
            r["overlap"] = over[mod["id"]] if mod and mod["id"] in over and r["enabled"] else []
            r["moved"] = othermods.moved_line(paths.game, r["rel"])
            r["older"] = othermods.made_for_older(r["path"], paths.game)
            r["wrong_fix"] = othermods.wrong_fix(r["path"], paths.game)
            r["self_off"] = othermods.titan_shift_off(r["path"], paths.game)
    except Exception:       # the notes are a help, never a reason for the tab to fail
        pass


def set_plugin_enabled(paths, rel, on):
    """Switch a plugin on or off in load_order.txt (from the next game start)."""
    rules = parse_order(read_text(paths.load_order))
    pos = [r for r in rules if not r.off]
    rows = order(candidates(paths.game), rules)
    listed = [r for r, _ in rows if any(p.matches(r) for p in pos)]
    off = [r for r, o in rows if o and r.lower() != rel.lower()]
    if not on:
        off.append(rel)
    write_order(paths.load_order, listed, off)


def move_plugin(paths, rel, step):
    """Move a plugin up (step -1) or down (+1) in the load order. Writes the whole order into load_order.txt."""
    rows = [r for r in plugin_rows(paths) if r["position"]]
    rels = [r["rel"] for r in rows]
    if rel not in rels:
        return False
    i = rels.index(rel)
    j = i + step
    if j < 0 or j >= len(rels):
        return False
    rels[i], rels[j] = rels[j], rels[i]
    write_order(paths.load_order, rels, [r["rel"] for r in rows if not r["enabled"]])
    return True


# ------------------------------------------------------------------ mod folders and parts
def mod_folders(paths):
    """{folder: {"name", "version", "requires"}} for every folder in the mods folder with a release.json."""
    out = {}
    try:
        names = sorted(os.listdir(paths.mods))
    except OSError:
        return out
    for n in names:
        path = os.path.join(paths.mods, n, "release.json")
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8-sig") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            doc = {}
        out[n] = {"name": doc.get("name") or n, "version": str(doc.get("version") or ""), "requires": doc.get("requires") or []}
    return out


def supervisor_state(paths):
    try:
        with open(os.path.join(paths.logs, "supervisor.json"), encoding="utf-8") as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def part_table(paths):
    """The supervisor's part table for the installed mods {name: part}, or {} when the supervisor cannot be imported."""
    try:
        import aot3_supervisor as sup
    except Exception:              # noqa: BLE001  a damaged launcher folder must not stop the window
        return {}
    old = sup.MODS
    try:
        sup.MODS = paths.mods
        return sup.parts(py=sys.executable)
    except Exception:              # noqa: BLE001
        return {}
    finally:
        sup.MODS = old


def part_rows(paths, health=None, table=None):
    """One dict per part: name, mod folder, mod name, port, optional, enabled (mods.txt), pid, status (up, down, off, stopped,
    starting), script. health is {port: bool} from the window's health checker (None means unknown)."""
    import supervisor_control as ctl
    table = part_table(paths) if table is None else table
    mods_txt = ctl.read_mods_txt(paths.mods)
    sup = supervisor_state(paths)
    children = sup.get("children") or {}
    stopped = set(sup.get("stopped") or [])
    off_now = set(sup.get("off") or [])
    folders = mod_folders(paths)
    rows = []
    for name, p in table.items():
        folder = os.path.basename(p.get("cwd", ""))
        enabled = mods_txt.get(name, True)
        up = (health or {}).get(p["port"])
        if name in stopped:
            status = "stopped"
        elif name in off_now:
            status = "off"
        elif up:
            status = "up"
        elif not sup.get("pid"):
            status = "not running"
        elif name in children:
            status = "starting" if up is None else "down"
        else:
            status = "down"
        rows.append({"name": name, "folder": folder, "mod": folders.get(folder, {}).get("name", folder),
                     "version": folders.get(folder, {}).get("version", ""), "port": p["port"], "optional": bool(p.get("optional")),
                     "enabled": enabled, "pid": children.get(name), "status": status, "script": (p.get("cmd") or ["", ""])[1],
                     "cwd": p.get("cwd", ""), "log": os.path.join(paths.logs, name + ".log")})
    return rows


def set_part_enabled(paths, name, on):
    import supervisor_control as ctl
    return ctl.write_mods_txt(paths.mods, {name: on})


def set_parts_enabled(paths, names, on):
    """Several parts on or off in mods.txt at once (a mod with more than one part)."""
    import supervisor_control as ctl
    return ctl.write_mods_txt(paths.mods, {n: on for n in names})


def ask(paths, action, name):
    """restart, stop or start a part (or * for all) through the running supervisor."""
    import supervisor_control as ctl
    os.makedirs(paths.logs, exist_ok=True)
    return ctl.request(paths.logs, action, name)


def changed_scripts(rows, since):
    """{part: newest mtime} for parts whose folder has a .py file newer than since[part] (for AutoRestartChangedParts)."""
    out = {}
    for r in rows:
        newest = 0.0
        try:
            for n in os.listdir(r["cwd"]):
                if n.endswith(".py"):
                    newest = max(newest, os.path.getmtime(os.path.join(r["cwd"], n)))
        except OSError:
            continue
        out[r["name"]] = newest
    return out


# ------------------------------------------------------------------ a new mod (UE4SS: New Mod)
_MOD_NAME = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,39}$")

PART_TEMPLATE = '''"""{title}: a helper program the Mod Loader starts with the game (see parts.json beside this file).

It answers GET /health on its port, which is how the supervisor knows it is up. Put your own code in work().
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = {port}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            body = json.dumps({{"ok": True, "service": "{name}"}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)

    def log_message(self, *args):
        pass


def work():
    while True:
        print("{name} is running", flush=True)      # lines go to the part's log, the Log tab shows them
        time.sleep(60)


if __name__ == "__main__":
    threading.Thread(target=work, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
'''


def free_port(paths, table=None, start=8900):
    import supervisor_control  # noqa: F401  makes sure the launcher folder is importable
    import aot3_supervisor as sup
    taken = set(sup.KNOWN_PORTS) | {p["port"] for p in (part_table(paths) if table is None else table).values()}
    port = start
    while port in taken:
        port += 1
    return port


def create_mod(paths, name, port=None):
    """A new mod folder with one part: parts.json, <name>.py that answers /health, a README. Returns the folder."""
    if not _MOD_NAME.match(name or ""):
        raise ValueError(tr("A mod name is 2 to 40 lower case letters, digits, - and _, starting with a letter or digit."))
    folder = os.path.join(paths.mods, name)
    if os.path.exists(folder):
        raise ValueError(tr("There is already a folder called %s.") % name)
    port = port or free_port(paths)
    script = name.replace("-", "_") + ".py"
    os.makedirs(folder)
    with open(os.path.join(folder, "parts.json"), "w", encoding="utf-8") as f:
        json.dump({"format": 1, "parts": [{"name": name, "script": script, "port": port}]}, f, indent=1)
    with open(os.path.join(folder, script), "w", encoding="utf-8") as f:
        f.write(PART_TEMPLATE.format(name=name, title=name, port=port))
    with open(os.path.join(folder, "README.md"), "w", encoding="utf-8") as f:
        f.write("# %s\n\nA mod for Attack on Titan 3 made with the Mod Loader. Its helper program %s starts with the game "
                "and answers on port %d.\n" % (name, script, port))
    return folder
