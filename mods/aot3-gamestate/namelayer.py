"""AOT3 Game State: the character names as the game will show them when a file mod renames people (15 Dec 2026).

name_ids.json holds the stock first name text table of the game (data1 table 141, English, name id = record position). A file mod of
the Mod Loader (the Anime Names mod, a translation) can replace that table: the loader serves aot3mods\\files\\<Mod>\\asset\\archive\\*.arc
over the game's own archives and the game then shows the new names, while Game State went on with the stock ones. This module reads the
table through the same layering the loader and the game use and hands back the labels the game really has:

  1. every game archive asset\\archive\\*.arc that holds the entry, in name order (the game mounts them so, a later one wins)
  2. then the file mods that are switched on, in the order of aot3mods\\files\\filemods.txt (a later one wins): their asset\\archive\\*.arc
     and the stored entry files of filemod.ini [ArcEntries], in the order the loader mounts them (the file name, lower case). A mod's
     copy of a game archive only counts when its entry differs from the game's own copy of that entry (the loader mounts the changed
     entries only, so a mod that carries an unchanged copy never undoes an earlier mod).

The entry is the English first name table, found by the name hash of data1.arc entry 141. It is read as bytes from the archives and
decrypted here: AES-256 in CBC mode with the game's own archive key, IV and tail table, all of which are read from the game's exe at the
places the Mod Loader's own tests know (and checked: the key starts with the bytes the game's does, the decrypted table starts with the
first name id). Nothing is written, the game and its archives are only read, nothing of the key is kept or logged. Any step that does not
fit (another build, a damaged archive, a table of another layout) gives None and Game State keeps the stock names.

Pure code over file paths: no game process, no screen, nothing from the network.
"""
import os
import struct

MAGIC = 0x9186A482
NAME_ENTRY_HASH = 0x603E2C4DB197AE12     # data1.arc entry 141, the English first name table (build_name_ids.py checks it)
FIRST_STRING_ID = 0x9D5170               # string id of record 0 of that table
STOCK_ARC = "data1.arc"
KEY_OFS, IV_OFS, TAIL_OFS = 0x3F2B7B4, 0x362EA60, 0x362E710   # file offsets in the exe of the build the Mod Loader's tests use (sha 3882b93a)
KEY_START = bytes.fromhex("67ab42c1")    # the first bytes of the archive key as found in the game's exe, a guard against another build
TAIL_BYTES = 304                         # 19 rows of 16
MAX_ENTRY = 4 * 2**20                    # a name table is some kilobytes: anything larger is not one


# ---------------------------------------------------------------- AES-256 decryption, no dependency (the mod runtime has no crypto library)
def _tables():
    sbox = [0] * 256
    p = q = 1
    while True:
        p = (p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)) & 0xFF      # p times 3 in GF(2^8)
        q ^= (q << 1) & 0xFF                                                 # q divided by 3
        q ^= (q << 2) & 0xFF
        q ^= (q << 4) & 0xFF
        if q & 0x80:
            q ^= 0x09
        x = q
        for n in (1, 2, 3, 4):
            x ^= ((q << n) | (q >> (8 - n))) & 0xFF
        sbox[p] = (x ^ 0x63) & 0xFF
        if p == 1:
            break
    sbox[0] = 0x63
    inv = [0] * 256
    for i, v in enumerate(sbox):
        inv[v] = i
    return sbox, inv


def _xtime(a):
    return ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else a << 1


def _mul(a, b):
    r = 0
    while b:
        if b & 1:
            r ^= a
        a = _xtime(a)
        b >>= 1
    return r


SBOX, INV_SBOX = _tables()
MUL = {n: [_mul(a, n) for a in range(256)] for n in (9, 11, 13, 14)}


def expand_key(key):
    """The 15 round keys (16 bytes each, as lists) of an AES-256 key."""
    if len(key) != 32:
        raise ValueError("AES-256 needs a 32 byte key")
    w = [list(key[i:i + 4]) for i in range(0, 32, 4)]
    rcon = 1
    for i in range(8, 60):
        t = list(w[i - 1])
        if i % 8 == 0:
            t = t[1:] + t[:1]
            t = [SBOX[b] for b in t]
            t[0] ^= rcon
            rcon = _xtime(rcon)
        elif i % 8 == 4:
            t = [SBOX[b] for b in t]
        w.append([a ^ b for a, b in zip(w[i - 8], t)])
    return [sum(w[4 * r:4 * r + 4], []) for r in range(15)]


def decrypt_block(block, rks):
    s = [b ^ k for b, k in zip(block, rks[14])]
    for rnd in range(13, -1, -1):
        # inverse shift rows (row r moves right by r) then inverse sub bytes
        t = [0] * 16
        for r in range(4):
            for c in range(4):
                t[r + 4 * ((c + r) % 4)] = INV_SBOX[s[r + 4 * c]]
        s = [a ^ k for a, k in zip(t, rks[rnd])]
        if rnd:
            m9, m11, m13, m14 = MUL[9], MUL[11], MUL[13], MUL[14]
            out = []
            for c in range(4):
                a0, a1, a2, a3 = s[4 * c:4 * c + 4]
                out += [m14[a0] ^ m11[a1] ^ m13[a2] ^ m9[a3], m9[a0] ^ m14[a1] ^ m11[a2] ^ m13[a3],
                        m13[a0] ^ m9[a1] ^ m14[a2] ^ m11[a3], m11[a0] ^ m13[a1] ^ m9[a2] ^ m14[a3]]
            s = out
    return bytes(s)


def cbc_decrypt(data, key, iv):
    """AES-256-CBC of whole 16 byte blocks (the trailing partial block, if any, is not touched)."""
    rks = expand_key(key)
    out, prev = bytearray(), bytes(iv)
    for i in range(0, len(data) // 16 * 16, 16):
        c = data[i:i + 16]
        out += bytes(a ^ b for a, b in zip(decrypt_block(c, rks), prev))
        prev = c
    return bytes(out)


def decrypt_entry(raw, crypto):
    """The plain bytes of a stored archive entry. crypto is (key, iv, tail). A last partial block is XORed with the tail table (row
    chosen by the first byte of the block before it, mod 19) and the previous cipher block, the way the game stores it."""
    key, iv, tail = crypto
    n = len(raw) // 16 * 16
    out = bytearray(cbc_decrypt(raw, key, iv))
    last = bytes(raw[n - 16:n]) if n else bytes(iv)
    prev = last[0]
    for j, ch in enumerate(raw[n:]):
        out.append(ch ^ tail[(prev % 19) * 16 + j] ^ last[j])
        prev = ch
    return bytes(out)


def read_crypto(exe_path):
    """(key, iv, tail) from the game's exe file, or None when the exe is not the build these places are known for."""
    try:
        with open(exe_path, "rb") as f:
            f.seek(KEY_OFS)
            raw = f.read(32)
            f.seek(IV_OFS)
            iv = f.read(16)
            f.seek(TAIL_OFS)
            tail = f.read(TAIL_BYTES)
    except (OSError, TypeError):
        return None
    if len(raw) != 32 or len(iv) != 16 or len(tail) != TAIL_BYTES:
        return None
    key = b"".join(raw[i:i + 4][::-1] for i in range(0, 32, 4))
    return (key, iv, tail) if key[:4] == KEY_START else None


# ---------------------------------------------------------------- archives
def arc_table(path):
    """{hash: (size, offset)} of an archive file, or None when it is not one."""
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
    out = {}
    for i in range(count):
        e = struct.unpack_from("<QIIQQ", t, i * 0x20)
        if e[4] > size or e[3] > size - e[4]:
            return None
        out[e[0]] = (e[3], e[4])
    return out


def entry_bytes(path, entry):
    """The stored bytes of one table entry ((size, offset) of arc_table), or None."""
    if not entry or entry[0] > MAX_ENTRY:
        return None
    try:
        with open(path, "rb") as f:
            f.seek(entry[1])
            data = f.read(entry[0])
        return data if len(data) == entry[0] else None
    except OSError:
        return None


def _arcs_in(folder):
    """The archive files (magic checked) of a folder, in the order the game and the loader mount them: lower case name order."""
    try:
        names = sorted(os.listdir(folder), key=str.lower)
    except OSError:
        return []
    out = []
    for n in names:
        p = os.path.join(folder, n)
        if os.path.isfile(p) and arc_table(p) is not None:
            out.append((n, p))
    return out


# ---------------------------------------------------------------- the file mod order (mlui_filemods.py parse_order and resolve_order)
def _read_text(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return ""


def parse_order(text):
    """[[name, on]] in file order: "Name : 1", "Name : 0", "-Name". A later line about the same mod changes its switch only."""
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


def mod_order(files_dir):
    """[(folder name, folder path)] of the file mods that are on, in load order: the ones filemods.txt names, then the others by name."""
    try:
        folders = sorted((n for n in os.listdir(files_dir) if not n.startswith(".") and os.path.isdir(os.path.join(files_dir, n))), key=str.lower)
    except OSError:
        return []
    lines = parse_order(_read_text(os.path.join(files_dir, "filemods.txt")))
    used, out = set(), []
    for name, on in lines:
        for f in folders:
            if f not in used and f.lower() == name.lower():
                used.add(f)
                if on:
                    out.append(f)
                break
    out += [f for f in folders if f not in used]
    return [(f, os.path.join(files_dir, f)) for f in out]


def fnv_path(path):
    """The entry hash of an archive path such as ./asset/bulk/x.bin (FNV-1a 64, . and / read as _, lower case)."""
    h = 0xCBF29CE484222325
    for c in path.encode("ascii"):
        if c in (0x2E, 0x2F):
            c = 0x5F
        elif 0x41 <= c <= 0x5A:
            c += 32
        h = ((h ^ c) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def arc_entry_lines(ini_text):
    """[(hash, file)] of filemod.ini [ArcEntries]: 0x<16 hex> or an archive path, then the stored entry file."""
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
        try:
            h = int(k[2:], 16) if k[:2].lower() == "0x" else fnv_path(k.replace("\\", "/"))
        except (ValueError, UnicodeEncodeError):
            continue
        out.append((h, v))
    return out


# ---------------------------------------------------------------- which copy of the table wins
def layers(game_dir, entry_hash=NAME_ENTRY_HASH):
    """The copies of the entry in mount order, the winner last: [{"source", "mod", "path", "raw"}]. "source" is "game" for the archives
    of the game folder and "mod" for a file mod's archive or stored entry; "raw" is the stored (still encrypted) bytes. A mod's copy of
    a game archive that holds the entry unchanged is no layer."""
    arc_dir = os.path.join(game_dir, "asset", "archive")
    found, stock_raw = [], {}
    for name, path in _arcs_in(arc_dir):
        entry = arc_table(path).get(entry_hash)
        raw = entry_bytes(path, entry) if entry else None
        if raw is not None:
            stock_raw[name.lower()] = raw
            found.append({"source": "game", "mod": None, "path": path, "name": name, "raw": raw})
    files_dir = os.path.join(game_dir, "aot3mods", "files")
    for mod, folder in mod_order(files_dir):
        items = []
        for name, path in _arcs_in(os.path.join(folder, "asset", "archive")):
            entry = arc_table(path).get(entry_hash)
            raw = entry_bytes(path, entry) if entry else None
            if raw is None or stock_raw.get(name.lower()) == raw:
                continue            # not in this archive, or the unchanged copy of the game's own entry
            items.append((name.lower(), {"source": "mod", "mod": mod, "path": path, "name": name, "raw": raw}))
        for h, fn in arc_entry_lines(_read_text(os.path.join(folder, "filemod.ini"))):
            if h != entry_hash or ".." in fn:
                continue
            p = os.path.join(folder, fn.replace("/", os.sep))
            try:
                with open(p, "rb") as f:
                    raw = f.read(MAX_ENTRY + 1)
            except OSError:
                continue
            if 0 < len(raw) <= MAX_ENTRY:
                items.append(("filemod.ini", {"source": "mod", "mod": mod, "path": p, "name": "filemod.ini", "raw": raw}))
        found += [it for _, it in sorted(items, key=lambda x: x[0])]
    return found


def clean_label(text):
    """One record of the table as a label: one line, no control characters, or None for an empty or unreadable record
    (the same rule as build_name_ids.py)."""
    t = " ".join(str(text).split())
    if not t or any(ord(c) < 32 or ord(c) == 0xFFFD for c in t):
        return None
    return t


def parse_names(plain):
    """The records of a decrypted name table as a list of raw texts (index = name id), or None when it is not the first name table.
    Layout: 12 byte header (u32 record count, u32 size of the strings, u32 0), then count records of 20 bytes (u32 flag, u32 string id,
    u32 offset of the string counted from the offset field, two u32 0), then the NUL ended UTF-8 strings."""
    if not isinstance(plain, (bytes, bytearray)) or len(plain) < 32:
        return None
    count = struct.unpack_from("<I", plain, 0)[0]
    if not 1 <= count <= 5000 or 12 + 20 * count > len(plain):
        return None
    rows = []
    for i in range(count):
        pos = 12 + 20 * i
        sid, rel = struct.unpack_from("<II", plain, pos + 4)
        if i == 0 and sid != FIRST_STRING_ID:
            return None
        start = pos + 8 + rel
        if start >= len(plain):
            rows.append("")
            continue
        end = plain.find(b"\x00", start)
        rows.append(plain[start:end if end >= 0 else len(plain)].decode("utf-8", "replace"))
    return rows


def read_names(game_dir, exe_path, entry_hash=NAME_ENTRY_HASH, crypto=None):
    """What the game will show as names: {"labels": {name id: text}, "source": "game" or "mod: <name> (<file>)", "records": n, "layers": n},
    or None when nothing can be read (no archive, no key, not the build, an unreadable entry). "source" says which copy won."""
    try:
        crypto = crypto or read_crypto(exe_path)
        if crypto is None:
            return None
        found = layers(game_dir, entry_hash)
        if not found:
            return None
        win = found[-1]
        rows = parse_names(decrypt_entry(win["raw"], crypto))
        if rows is None:
            return None
        labels = {}
        for i, text in enumerate(rows):
            t = clean_label(text)
            if t is not None:
                labels[i] = t
        src = "game" if win["source"] == "game" else "mod: %s (%s)" % (win["mod"], win["name"])
        return {"labels": labels, "source": src, "records": len(rows), "layers": len(found)}
    except Exception:
        return None
