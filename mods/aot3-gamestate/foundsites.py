"""AOT3 found sites: reads what the plugins found in a game version they were not made for.

After a game update AOT3 Hook looks for the places the mods use in the new AOT3.exe (sitefind.h and foundsites.h there) and writes the
result into the data folder: found-sites-<PE time stamp>-<table id>.txt. This module reads it, it never searches itself. A result counts
only when it is whole (it ends with a hash of itself) and was made for exactly this exe: the headers of the running game, and the size
and write time of the file. On the known game version there is no such file and nothing here is used.

A file is no proof, and nothing in the running game would tell a wrong address of a global from a right one. So whoever uses one asks
`proved` first: it goes to the functions that name the address (the "proof" lines), checks in the memory of the game that they really are
those functions (found_proofs.py has their size and hash) and reads the address out of their code. It must be the one of the result.

The same file sits in AOT3 Game State and AOT3 Voice (two downloads), a test compares them. Standard library only, nothing is written.
"""
import glob
import os
import struct

import found_proofs

HEAD_BYTES = 0x1000
FILETIME_EPOCH = 116444736000000000
FNV_BASIS, FNV_PRIME, MASK = 0xCBF29CE484222325, 0x100000001B3, 0xFFFFFFFFFFFFFFFF
MAX_FILE = 64 * 1024
NEED = 2                     # functions that must say where an address is


def fnv(data, h=FNV_BASIS):
    for b in data:
        h = ((h ^ b) * FNV_PRIME) & MASK
    return h


def stamp_of(head):
    """The PE time stamp in the first bytes of an exe, or None."""
    if not head or len(head) < 0x40 or head[:2] != b"MZ":
        return None
    nt = struct.unpack_from("<I", head, 0x3C)[0]
    if not 0x40 <= nt <= 0x400 or head[nt:nt + 4] != b"PE\0\0" or len(head) < nt + 12:
        return None
    return struct.unpack_from("<I", head, nt + 8)[0]


def identity(head, exe_path):
    """(PE time stamp, the "exe ..." line a result for this exe holds), or None. head: the first 4096 bytes of the exe in memory."""
    try:
        if stamp_of(head) is None:
            return None
        nt = struct.unpack_from("<I", head, 0x3C)[0]
        nsec, opt = struct.unpack_from("<H", head, nt + 6)[0], struct.unpack_from("<H", head, nt + 20)[0]
        table = nt + 24 + opt
        if nsec > 96 or table + nsec * 40 > HEAD_BYTES or len(head) < table + nsec * 40:
            return None
        h = FNV_BASIS
        for i in range(nsec):
            h = fnv(head[table + i * 40:table + i * 40 + 16], h)
        stamp, entry, image = (struct.unpack_from("<I", head, nt + o)[0] for o in (8, 40, 80))
        st = os.stat(exe_path)
    except (OSError, struct.error, TypeError):
        return None
    return stamp, "exe stamp=%08x entry=%x image=%x sections=%016x size=%d mtime=%d" % (
        stamp, entry, image, h, st.st_size, st.st_mtime_ns // 100 + FILETIME_EPOCH)


class Found:
    """One result: features {name: (on, why)}, addrs {name: rva}, sites {name: (rva, length, kind, bytes)}, proofs {name: {rva of a function in
    the known build: its rva now}}. rva 0 means not found."""

    def __init__(self):
        self.path, self.mtime, self.table = None, None, None
        self.found = self.known = 0
        self.why = ""
        self.features, self.addrs, self.sites, self.proofs = {}, {}, {}, {}

    def on(self, feature):
        return bool(self.features.get(feature, (False, ""))[0])

    def proved(self, read, name):
        """(rva, "") when the code of the running game says the address `name` is where this result has it, else (None, why).
        read(rva, n) gives bytes of the exe in memory."""
        want, same = self.addrs.get(name) or 0, 0
        if not want:
            return None, "%s was not found in this game version" % name
        for old, (size, known, left_out, off, is_rva, tail) in found_proofs.PROOFS.get(name, {}).items():
            at = self.proofs.get(name, {}).get(old)
            code = read(at, size) if at else None
            if not code or len(code) != size:
                continue
            plain = bytearray(code)
            for o, n in left_out:
                plain[o:o + n] = bytes(n)
            if fnv(plain) != known:
                continue                          # changed by another mod after the search, or not that function
            v = struct.unpack_from("<I", code, off)[0]
            if (v if is_rva else (at + off + 4 + tail + v) & 0xFFFFFFFF) != want:
                return None, "the code of the game does not say that %s is where the result has it" % name
            same += 1
        if same < NEED:
            return None, "only %d of the %d functions needed say where %s is" % (same, NEED, name)
        return want, ""

    def changed(self):
        """True when the file was written again after it was read (the plugins looked once more and found more)."""
        try:
            return os.stat(self.path).st_mtime_ns != self.mtime
        except (OSError, TypeError):
            return False


def parse(data, exe_line, table_id=None):
    """The Found in the bytes of a result file, or None when it is not whole, or not for this exe or (when given) this table."""
    if len(data) > MAX_FILE or not data.endswith(b"\n"):
        return None
    last = data.rfind(b"\n", 0, len(data) - 1) + 1
    if data[last:] != b"end %016x\n" % fnv(data[:last]):
        return None
    try:
        lines = data[:last].decode("ascii").split("\n")
    except UnicodeDecodeError:
        return None
    if len(lines) < 4 or lines[0] != "AOT3 found sites 1" or not lines[1].startswith("table ") or lines[2] != exe_line:
        return None
    out = Found()
    try:
        out.table = int(lines[1][6:], 16)
        if table_id is not None and out.table != table_id:
            return None
        for line in lines[3:]:
            w = line.split(" ")
            if w[0] == "result":
                d = dict(x.split("=") for x in w[1:])
                out.found, out.known = int(d["found"]), int(d["units"])
            elif w[0] == "why":
                out.why = line[4:]
            elif w[0] == "feature":
                out.features[w[1]] = (w[2] == "on", " ".join(w[3:]))
            elif w[0] == "addr":
                out.addrs[w[1]] = int(w[2], 16)
            elif w[0] == "proof":
                out.proofs.setdefault(w[1], {})[int(w[2], 16)] = int(w[3], 16)
            elif w[0] == "site":
                rva, n = int(w[2], 16), int(w[3])
                raw = bytes.fromhex(w[5]) if rva else b""
                if rva and len(raw) != n:
                    return None
                out.sites[w[1]] = (rva, n, w[4], raw)
    except (ValueError, IndexError, KeyError):
        return None
    return out if out.features else None


def left_for(folder, head):
    """True when a result file for an exe with this time stamp is there at all (load says None: damaged, or for another copy or table)."""
    stamp = stamp_of(head)
    return stamp is not None and bool(glob.glob(os.path.join(glob.escape(folder), "found-sites-%08x-*.txt" % stamp)))


def load(folder, head, exe_path, table_id=None):
    """The Found for the running game, or None. table_id None: a result of any mod version (the newest) will do."""
    who = identity(head, exe_path)
    if who is None:
        return None
    stamp, line = who
    tail = "%016x" % table_id if table_id is not None else "*"
    rows = []
    for path in glob.glob(os.path.join(glob.escape(folder), "found-sites-%08x-%s.txt" % (stamp, tail))):
        try:
            mtime = os.stat(path).st_mtime_ns
            with open(path, "rb") as f:
                got = parse(f.read(MAX_FILE + 1), line, table_id)
        except OSError:
            continue
        if got is not None:
            got.path, got.mtime = path, mtime
            rows.append((mtime, path, got))
    return max(rows, key=lambda r: r[:2])[2] if rows else None
