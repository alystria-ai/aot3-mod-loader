"""Pointer path finder: static exe data -> ... -> target address.

python ptrscan.py TARGET_HEX [SNAP=h] [MAXOFF_HEX=0x1000] [DEPTH=4]

Level 0 is the target. At each level, find every 8-byte aligned qword whose value V
satisfies node - MAXOFF <= V <= node for some node of the previous level (so node = V + off).
Sources come from the heap snapshot (scan\\SNAP.bin) and from the live exe image's
writable sections. A chain ends when a source lies in the exe image: that is a static
root "exe+RVA" -> +off -> +off ... -> target.
"""
import ctypes
import ctypes.wintypes as wt
import os
import sys

import numpy as np

import memscan as ms

SCAN = ms.SCAN
psapi = ctypes.WinDLL("psapi")


def exe_module(h):
    mods = (ctypes.c_void_p * 1024)()
    need = wt.DWORD()
    psapi.EnumProcessModulesEx(h, mods, ctypes.sizeof(mods), ctypes.byref(need), 3)
    base = mods[0]
    class MI(ctypes.Structure):
        _fields_ = [("base", ctypes.c_void_p), ("size", wt.DWORD), ("entry", ctypes.c_void_p)]
    mi = MI()
    psapi.GetModuleInformation(h, ctypes.c_void_p(base), ctypes.byref(mi), ctypes.sizeof(mi))
    return int(mi.base), int(mi.size)


def exe_writable(h, base):
    """(addr, bytes) for each writable section of the exe image, read live."""
    hdr = ms.read(h, base, 0x1000)
    pe = int.from_bytes(hdr[0x3C:0x40], "little")
    nsec = int.from_bytes(hdr[pe + 6:pe + 8], "little")
    optsz = int.from_bytes(hdr[pe + 20:pe + 22], "little")
    sec = pe + 24 + optsz
    out = []
    for i in range(nsec):
        s = hdr[sec + i * 40: sec + i * 40 + 40]
        name = s[:8].rstrip(b"\0").decode(errors="ignore")
        vsize = int.from_bytes(s[8:12], "little")
        rva = int.from_bytes(s[12:16], "little")
        ch = int.from_bytes(s[36:40], "little")
        if ch & 0x80000000:  # IMAGE_SCN_MEM_WRITE
            data = b""
            for p in range(0, vsize, 1 << 20):
                part = ms.read(h, base + rva + p, min(1 << 20, vsize - p))
                data += part if part else b"\0" * min(1 << 20, vsize - p)
            out.append((base + rva, data, name))
    return out


def find_sources(nodes, maxoff, chunks):
    """chunks: iterable of (addr, uint64 array). Returns list of (src_addr, node, off)."""
    nodes = np.unique(np.array(nodes, dtype=np.uint64))
    lo, hi = nodes.min() - np.uint64(maxoff), nodes.max()
    res = []
    for addr, q in chunks:
        m = (q >= lo) & (q <= hi)
        idx = np.nonzero(m)[0]
        if not idx.size:
            continue
        v = q[idx]
        # node = smallest node >= v, need node - v <= maxoff
        pos = np.searchsorted(nodes, v, side="left")
        ok = pos < nodes.size
        idx, v, pos = idx[ok], v[ok], pos[ok]
        nd = nodes[pos]
        good = (nd - v) <= np.uint64(maxoff)
        for i, val, n in zip(idx[good], v[good], nd[good]):
            res.append((int(addr) + int(i) * 8, int(n), int(n - val)))
    return res


def snap_chunks(snap):
    idx = np.load(os.path.join(SCAN, snap + ".idx.npy"))
    mm = np.memmap(os.path.join(SCAN, snap + ".bin"), dtype=np.uint8, mode="r")
    CH = 32 * 2**20
    for base, size, off in idx:
        base, size, off = int(base), int(size), int(off)
        for p in range(0, size - size % 8, CH):
            n = min(CH, size - p) // 8
            yield base + p, np.frombuffer(mm, dtype=np.uint64, count=n, offset=off + p)


def main():
    target = int(sys.argv[1], 16)
    snap = sys.argv[2] if len(sys.argv) > 2 else "h"
    maxoff = int(sys.argv[3], 16) if len(sys.argv) > 3 else 0x1000
    depth = int(sys.argv[4]) if len(sys.argv) > 4 else 4
    h = ms.open_game()
    base, size = exe_module(h)
    print(f"exe base {base:#x} size {size:#x}")
    secs = exe_writable(h, base)
    exe_chunks = [(a, np.frombuffer(d[: len(d) - len(d) % 8], np.uint64)) for a, d, _ in secs]
    print("exe writable sections", [(n, hex(a - base), len(d)) for a, d, n in secs])
    parent = {target: None}  # node -> (child node, off)
    level = [target]
    roots = []
    for lv in range(1, depth + 1):
        found = find_sources(level, maxoff, exe_chunks)
        for src, node, off in found:
            roots.append((src, node, off))
        if roots:
            print(f"static roots at level {lv}: {len(roots)}")
            break
        heap = find_sources(level, maxoff, snap_chunks(snap))
        nxt = []
        for src, node, off in heap:
            if src not in parent:
                parent[src] = (node, off)
                nxt.append(src)
        print(f"level {lv}: {len(nxt)} heap pointers")
        if not nxt or len(nxt) > 200000:
            break
        level = nxt
    for src, node, off in roots[:30]:
        chain = [f"exe+{src - base:#x}", f"+{off:#x}"]
        n = node
        while parent.get(n):
            n2, o2 = parent[n]
            # n holds a pointer to (n2 - o2); deref then add o2
            chain.append(f"+{o2:#x}")
            n = n2
        print(" -> ".join(chain), "=>", hex(target))


if __name__ == "__main__":
    main()
