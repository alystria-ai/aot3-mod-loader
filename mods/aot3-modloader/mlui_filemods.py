"""File mods: the Mods tab's "File mods" section and its data.

A file mod is a folder aot3mods\\files\\<Mod name>\\ that mirrors the game folder (aot3mods\\files\\Anime Names\\asset\\archive\\data4.arc
stands for <game>\\asset\\archive\\data4.arc). dinput8.dll makes the game read those files instead of its own while it runs, the game
files stay as they are. aot3mods\\files\\filemods.txt holds the order and the switches ("Name : 1" on, "Name : 0" off, a later line
wins). The rules are the loader's (src\\filemods.h), this file plans the same way so the tab shows what the next game start does:
which files each mod replaces or adds, which archive entries it changes, and who wins a conflict. aot3_filemods.status.json beside
AOT3.exe says what the last game start served.
"""
import json
import mmap
import os
import struct

from modloader_strings import tr

MAGIC = 0x9186A482
VIRTUAL_PREFIX = "~ml_"
ORDER_NAME = "filemods.txt"
STATUS_NAME = "aot3_filemods.status.json"
ORDER_HEAD = ["# File mods of the Mod Loader, in load order. A mod lower in the list wins when two mods change the same file or entry.",
              "# Name : 1 is on, Name : 0 is off. The Mods tab of the Mod Loader window writes this file. A change counts from the next game start."]


# ------------------------------------------------------------------ names and paths (filemods.h)
def norm_rel(rel):
    s = (rel or "").replace("/", "\\").lower()
    while s.startswith(".\\"):
        s = s[2:]
    return s.lstrip("\\")


def servable(rel):
    if len(rel) < 7 or not rel.startswith("asset\\"):
        return False
    return all(p not in ("", ".", "..") for p in rel.split("\\"))


def dir_of(rel):
    return rel.rsplit("\\", 1)[0] if "\\" in rel else ""


def leaf_of(rel):
    return rel.rsplit("\\", 1)[-1]


def sanitize(s):
    out = ""
    for ch in s or "":
        c = ch.lower()
        out += c if (("a" <= c <= "z") or ("0" <= c <= "9") or c in "-_") else "_"
        if len(out) >= 40:
            break
    return out or "mod"


def virtual_arc_name(position, mod, label):
    base = label.rsplit(".", 1)[0] if "." in label else label
    return "%s%03d_%s_%s.arc" % (VIRTUAL_PREFIX, position, sanitize(mod), sanitize(base))


def hash_path(path):
    """The 64 bit name hash of an archive entry, FNV-1a of a path such as ./asset/bulk/x.bin with . and / read as _."""
    h = 0xCBF29CE484222325
    for ch in path.encode("ascii"):
        c = ch
        if c in (0x2E, 0x2F):
            c = 0x5F
        elif 0x41 <= c <= 0x5A:
            c += 32
        h ^= (c if c < 0x80 else (c - 0x100) & 0xFFFFFFFFFFFFFFFF)
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


# ------------------------------------------------------------------ filemods.txt
def parse_order(text):
    """[[name, on]] in file order. A later line about the same mod changes its switch, its place stays."""
    out = []
    for line in (text or "").splitlines():
        line = line.split("#", 1)[0].strip().lstrip("﻿").strip()
        if not line:
            continue
        on = True
        if line.startswith("-"):
            on, line = False, line[1:].strip()
        if ":" in line:
            name, v = line.rsplit(":", 1)
            if v.strip() in ("0", "1"):
                on, line = on and v.strip() == "1", name.strip()
        if not line:
            continue
        for o in out:
            if o[0].lower() == line.lower():
                o[1] = on
                break
        else:
            out.append([line, on])
    return out


def resolve_order(folders, lines):
    """[{"name", "on", "listed"}]: the folders filemods.txt names in its order, then the others in name order, on."""
    folders = sorted(folders, key=str.lower)
    used, out = set(), []
    for name, on in lines:
        for f in folders:
            if f not in used and f.lower() == name.lower():
                used.add(f)
                out.append({"name": f, "on": on, "listed": True})
                break
    out += [{"name": f, "on": True, "listed": False} for f in folders if f not in used]
    return out


def read_text(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read()
    except (OSError, UnicodeDecodeError, TypeError):
        return ""


def write_order(path, mods):
    """mods: [(name, on)] in load order. Comment lines at the top of the old file stay."""
    old = read_text(path).splitlines()
    head = [l for l in old if l.strip().startswith("#")] or ORDER_HEAD
    lines = head + ["%s : %d" % (n, 1 if on else 0) for n, on in mods]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)


# ------------------------------------------------------------------ archives
def arc_table(path):
    """[(hash, flag, pad, size, off)] of an archive file, or None when it is not one."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            h = f.read(0x20)
            if len(h) < 0x20:
                return None
            magic, ver, _hs, esz, count, toff = struct.unpack_from("<IIQIIQ", h)
            if magic != MAGIC or ver != 1 or esz != 0x20 or count > 1000000 or toff < 0x20 or toff + count * 0x20 > size:
                return None
            f.seek(toff)
            t = f.read(count * 0x20)
    except OSError:
        return None
    out = []
    for i in range(count):
        e = struct.unpack_from("<QIIQQ", t, i * 0x20)
        if e[4] > size or e[3] > size - e[4]:
            return None
        out.append(e)
    return out


def has_magic(path):
    try:
        with open(path, "rb") as f:
            b = f.read(4)
        return len(b) == 4 and struct.unpack("<I", b)[0] == MAGIC
    except OSError:
        return False


_diff_cache = {}


def _stamp(path):
    try:
        st = os.stat(path)
        return (path.lower(), st.st_size, st.st_mtime_ns)
    except OSError:
        return (path.lower(), None, None)


def diff_entries(stock_path, mod_path):
    """Hashes of the entries of a mod's copy of a game archive that differ from the game's (new, another size, other bytes), in the
    copy's order, or None when either file is not an archive. Kept in memory while neither file changes."""
    key = (_stamp(stock_path), _stamp(mod_path))
    if key in _diff_cache:
        return _diff_cache[key]
    st, mt = arc_table(stock_path), arc_table(mod_path)
    if st is None or mt is None:
        return None
    by = {e[0]: e for e in st}
    out = []
    with open(stock_path, "rb") as fs, open(mod_path, "rb") as fm_:
        ms = mmap.mmap(fs.fileno(), 0, access=mmap.ACCESS_READ) if os.path.getsize(stock_path) else None
        mm = mmap.mmap(fm_.fileno(), 0, access=mmap.ACCESS_READ) if os.path.getsize(mod_path) else None
        try:
            for e in mt:
                s = by.get(e[0])
                if s is None or s[3] != e[3] or ms[s[4]:s[4] + s[3]] != mm[e[4]:e[4] + e[3]]:
                    out.append(e[0])
        finally:
            for m in (ms, mm):
                if m is not None:
                    m.close()
    _diff_cache[key] = out
    return out


def entry_lines(ini_text):
    """[(hash, file)] of filemod.ini [ArcEntries]: 0x<16 hex> or a path such as ./asset/bulk/x.bin, then the file."""
    out, cur = [], ""
    for ln in (ini_text or "").splitlines():
        for ch in (";", "#"):
            if ch in ln:
                ln = ln.split(ch, 1)[0]
        ln = ln.strip().lstrip("﻿").strip()
        if not ln:
            continue
        if ln.startswith("["):
            cur = ln[1:ln.index("]")].strip().lower() if "]" in ln else ""
            continue
        if cur != "arcentries" or "=" not in ln:
            continue
        k, v = (x.strip() for x in ln.split("=", 1))
        if not k or not v:
            continue
        if k[:2].lower() == "0x":
            try:
                h = int(k[2:], 16)
            except ValueError:
                continue
        else:
            try:
                h = hash_path(k.replace("\\", "/"))
            except UnicodeEncodeError:
                continue
        out.append((h, v))
    return out


# ------------------------------------------------------------------ paths of the feature
def files_dir(paths):
    return paths.in_game("aot3mods", "files")


def order_path(paths):
    d = files_dir(paths)
    return os.path.join(d, ORDER_NAME) if d else None


def status_path(paths):
    return paths.in_game(STATUS_NAME)


def read_status(paths):
    p = status_path(paths)
    try:
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def mod_folders(paths):
    d = files_dir(paths)
    try:
        return [n for n in os.listdir(d) if not n.startswith(".") and os.path.isdir(os.path.join(d, n))]
    except (OSError, TypeError):
        return []


def mod_files(folder):
    """Relative paths (backslashes, as on disk) of every file in a mod folder."""
    out = []
    for root, dirs, names in os.walk(folder):
        dirs.sort()
        for n in sorted(names):
            out.append(os.path.relpath(os.path.join(root, n), folder).replace("/", "\\"))
    return out


# ------------------------------------------------------------------ the plan (filemods.h MakePlan, filemods_win.h PrepareInner)
def plan(paths):
    """What the next game start does. {"mods": [...], "overrides": [...], "archives": [...], "conflicts": [...]} in the same shape
    as aot3_filemods.status.json (without served)."""
    game = paths.game
    fdir = files_dir(paths)
    order = resolve_order(mod_folders(paths), parse_order(read_text(order_path(paths)))) if fdir else []
    mods, on_names, files, arcs = [], [], [], []
    for pos, m in enumerate(order):
        folder = os.path.join(fdir, m["name"])
        rels = [r for r in mod_files(folder) if servable(norm_rel(r))]
        entries = entry_lines(read_text(os.path.join(folder, "filemod.ini")))
        info = {"name": m["name"], "on": m["on"], "listed": m["listed"], "position": pos + 1, "files": len(rels),
                "entry_lines": len(entries), "state": "on", "note": "", "folder": folder}
        if not m["on"]:
            info.update(state="off", note=tr("switched off in filemods.txt"))
            mods.append(info)
            continue
        if not rels and not entries:
            info.update(state="empty", note=tr("no file under an asset folder and no [ArcEntries], nothing to serve"))
            mods.append(info)
            continue
        idx = len(on_names)
        on_names.append(m["name"])
        for r in rels:
            rel = norm_rel(r)
            full = os.path.join(folder, r)
            in_game = os.path.isfile(os.path.join(game, rel))
            magic = dir_of(rel) == "asset\\archive" and has_magic(full)
            f = {"mod": idx, "rel": rel, "full": full, "in_game": in_game, "magic": magic}
            if in_game and magic:
                changed = diff_entries(os.path.join(game, rel), full)
                if changed is not None:
                    arcs.append({"mod": idx, "label": leaf_of(r), "full": full, "hashes": changed, "source": rel})
                    files.append(f)
                    continue
                f["magic"] = False
            elif magic:
                t = arc_table(full)
                if t is not None:
                    arcs.append({"mod": idx, "label": leaf_of(r), "full": full, "hashes": [e[0] for e in t], "source": rel})
            files.append(f)
        if entries:
            if all(os.path.isfile(os.path.join(folder, fn.replace("/", "\\"))) and ".." not in fn for _, fn in entries):
                arcs.append({"mod": idx, "label": "filemod.ini", "full": "", "hashes": [h for h, _ in entries],
                             "source": "filemod.ini [ArcEntries]"})
            else:
                info.update(state="failed", note=tr("an [ArcEntries] file is missing"))
        # what the mod brings, whether or not it wins a conflict
        info["provides"] = [{"path": f["rel"], "kind": "replace" if f["in_game"] else "new", "entries": 0} for f in files
                            if f["mod"] == idx and not (f["magic"] and dir_of(f["rel"]) == "asset\\archive")]
        info["provides"] += [{"path": a["source"], "kind": "archive", "entries": len(set(a["hashes"]))} for a in arcs
                             if a["mod"] == idx and a["hashes"]]
        mods.append(info)
    return dict(make_plan(on_names, files, arcs), mods=mods)


def make_plan(mods, files, arcs):
    redirects, by_rel = {}, {}
    for f in files:
        rel = f["rel"]
        if (f["magic"] and dir_of(rel) == "asset\\archive") or not servable(rel):
            continue
        who = by_rel.setdefault(rel, [])
        if f["mod"] not in who:
            who.append(f["mod"])
        old = redirects.get(rel)
        if old is None or old["mod"] <= f["mod"]:
            redirects[rel] = {"path": rel, "mod": f["mod"], "kind": "replace" if f["in_game"] else "new", "source": rel, "entries": 0,
                              "target": f["full"]}
    conflicts = []
    for rel in sorted(by_rel):
        who = sorted(by_rel[rel])
        if len(who) > 1:
            conflicts.append({"kind": "file", "what": rel, "count": 1, "first": "", "mods": who, "winner": who[-1]})
    archives, by_hash, pos = [], {}, 1
    for a in sorted(arcs, key=lambda a: (a["mod"], a["label"].lower())):
        if not a["hashes"]:
            continue
        name = virtual_arc_name(pos, mods[a["mod"]], a["label"])
        pos += 1
        seen = []
        for h in a["hashes"]:
            if h not in seen:
                seen.append(h)
                by_hash.setdefault(h, []).append((a["mod"], a["label"]))
        rel = "asset\\archive\\" + name.lower()
        redirects[rel] = {"path": rel, "mod": a["mod"], "kind": "archive", "source": a["source"], "entries": len(seen), "target": a["full"]}
        archives.append(name)
    groups, keys = {}, []
    for h in sorted(by_hash):
        ws = by_hash[h]
        ms = []
        for m, _ in ws:
            if m not in ms:
                ms.append(m)
        if len(ms) < 2:
            continue
        key = "|".join("%d:%s" % (m, l.lower()) for m, l in ws)
        labels = ""
        for _, l in ws:
            if l not in labels:
                labels += (", " if labels else "") + l
        if key not in groups:
            groups[key] = {"kind": "entries", "what": labels, "count": 0, "first": "0x%016x" % h, "mods": ms, "winner": ms[-1]}
            keys.append(key)
        groups[key]["count"] += 1
    conflicts += [groups[k] for k in keys]
    name = (lambda i: mods[i] if 0 <= i < len(mods) else "?")
    overrides = []
    for rel in sorted(redirects):
        r = dict(redirects[rel])
        r["mod"] = name(r["mod"])
        overrides.append(r)
    for c in conflicts:
        c["mods"] = [name(i) for i in c["mods"]]
        c["winner"] = name(c["winner"])
    return {"overrides": overrides, "archives": archives, "conflicts": conflicts}


# ------------------------------------------------------------------ rows for the Mods tab
def _cap(s):
    return s[:1].upper() + s[1:]


def about_mod(folder):
    """{"name", "version", "author", "description"} from filemod.ini [FileMod] (each optional)."""
    out, cur = {}, ""
    for ln in read_text(os.path.join(folder, "filemod.ini")).splitlines():
        ln = ln.strip().lstrip("\ufeff").strip()
        if ln.startswith(";") or ln.startswith("#") or not ln:
            continue
        if ln.startswith("["):
            cur = ln[1:ln.index("]")].strip().lower() if "]" in ln else ""
            continue
        if cur == "filemod" and "=" in ln:
            k, v = (x.strip() for x in ln.split("=", 1))
            if k.lower() in ("name", "version", "author", "description") and v:
                out[k.lower()] = v[:300]
    return out


def _plural(n, one, many=None):
    return "%d %s" % (n, one if n == 1 else (many or one + "s"))


def rows(paths):
    """One dict per file mod for a card: name, on, position, state, chip text and tone, desc, wins, loses, served, folder."""
    if not paths.game:
        return []
    p = plan(paths)
    status = read_status(paths) or {}
    served = {o.get("path"): bool(o.get("served")) for o in status.get("overrides", []) if isinstance(o, dict)}
    last = {m.get("name", "").lower(): m for m in status.get("mods", []) if isinstance(m, dict)}
    out = []
    for m in p["mods"]:
        mine = [o for o in p["overrides"] if o["mod"] == m["name"]]
        brings = m.get("provides", [])
        replace = sum(1 for o in brings if o["kind"] == "replace")
        new = sum(1 for o in brings if o["kind"] == "new")
        entries = sum(o["entries"] for o in brings if o["kind"] == "archive")
        bits = []
        if replace:
            bits.append(tr("replaces 1 game file") if replace == 1 else tr("replaces %d game files") % replace)
        if new:
            bits.append(tr("adds 1 file") if new == 1 else tr("adds %d files") % new)
        if entries:
            bits.append(tr("changes 1 archive entry") if entries == 1 else tr("changes %d archive entries") % entries)
        wins, loses = [], []
        for c in p["conflicts"]:
            if m["name"] not in c["mods"]:
                continue
            what = (c["what"] if c["kind"] == "file" else tr("1 archive entry of %s") % c["what"] if c["count"] == 1 else
                    tr("%d archive entries of %s") % (c["count"], c["what"]))
            others = [x for x in c["mods"] if x != m["name"]]
            if c["winner"] == m["name"]:
                wins.append(tr("wins over %s on %s") % (", ".join(others), what))
            else:
                loses.append(tr("%s wins on %s") % (c["winner"], what))
        if m["state"] == "off":
            chip, tone = tr("Off"), "muted"
        elif m["state"] == "empty":
            chip, tone = tr("Nothing to serve"), "warn"
        elif m["state"] == "failed":
            chip, tone = tr("Problem"), "bad"
        elif loses:
            chip, tone = tr("On, partly overridden"), "warn"
        else:
            chip, tone = tr("On"), "ok"
        if m["state"] == "on" and not bits:
            desc = tr("The same as the game's own files, nothing changes.")
        elif m["state"] == "on":
            desc = _cap(", ".join(bits) + ".")
        else:
            desc = _cap(m["note"]) + "."
        n_served = sum(1 for o in mine if served.get(o["path"]))
        was = last.get(m["name"].lower())
        if was is None:
            ran = tr("Not used by a game start yet.")
        elif not was.get("on"):
            ran = tr("It was off at the last game start.")
        else:
            ran = (tr("At the last game start the game read %d of its 1 file.") % n_served if len(mine) == 1 else
                   tr("At the last game start the game read %d of its %d files.") % (n_served, len(mine))) if mine else ""
        about = about_mod(m["folder"])
        out.append({"name": m["name"], "on": m["on"], "position": m["position"], "state": m["state"], "chip": chip, "tone": tone,
                    "desc": desc, "wins": wins, "loses": loses, "ran": ran, "folder": m["folder"], "files": m["files"],
                    "overrides": mine, "provides": brings, "note": m["note"], "sentence": " ".join(_cap(x) + "." for x in loses + wins),
                    "version": about.get("version", ""), "author": about.get("author", ""), "about": about.get("description", "")})
    return out


def summary(paths):
    """(on, total, conflicts) for the section head."""
    p = plan(paths)
    return sum(1 for m in p["mods"] if m["state"] == "on"), len(p["mods"]), len(p["conflicts"])


def _current(paths):
    return [(m["name"], m["on"]) for m in resolve_order(mod_folders(paths), parse_order(read_text(order_path(paths))))]


def set_enabled(paths, name, on):
    """Switch a file mod on or off in filemods.txt (from the next game start). Every mod is written, in the current order."""
    mods = [(n, (on if n.lower() == name.lower() else o)) for n, o in _current(paths)]
    write_order(order_path(paths), mods)


def move(paths, name, step):
    """Move a file mod up (step -1, loads earlier, loses conflicts) or down (+1, wins them)."""
    mods = _current(paths)
    names = [n.lower() for n, _ in mods]
    if name.lower() not in names:
        return False
    i = names.index(name.lower())
    j = i + step
    if j < 0 or j >= len(mods):
        return False
    mods[i], mods[j] = mods[j], mods[i]
    write_order(order_path(paths), mods)
    return True
