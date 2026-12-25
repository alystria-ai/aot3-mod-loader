"""Small external memory scanner for AOT3 (read only, never writes game memory).

python memscan.py regions                 summary of writable private memory
python memscan.py snap NAME               dump writable private memory to scan\\NAME.bin + .idx.npy
python memscan.py first A B MINDELTA MAXDELTA
        candidates = aligned float32 that changed between snapshots A and B by
        MINDELTA <= |delta| <= MAXDELTA and |value| < 1e5 -> scan\\cand.npy
python memscan.py refine A B MODE [ARG]   filter cand.npy, MODE: same EPS | changed MIN | inc | dec
python memscan.py show [N] [SNAP]         print candidates with values (from SNAP or live)
python memscan.py near ADDR [SNAP]        dump 16 floats around ADDR (live)
"""
import bisect
import ctypes
import ctypes.wintypes as wt
import os
import sys
import threading

import numpy as np

# Where snapshots go. Only the command line tools above write there, Game State only reads live memory. Nothing is
# created at import: a shipped copy must load on any PC (a fixed E: path stopped Game State on PCs without that drive).
# AOT3_SCAN_DIR wins, else the scan folder beside the dev prototype folder, else %LOCALAPPDATA%\AOT3Mods\scan.
_DEV_SCAN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scan")


SCAN = os.environ.get("AOT3_SCAN_DIR") or (_DEV_SCAN if os.path.isdir(_DEV_SCAN) else
                                           os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "AOT3Mods", "scan"))


def scan_dir():
    """The snapshot folder, made when a tool first writes there."""
    os.makedirs(SCAN, exist_ok=True)
    return SCAN

k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_ulonglong), ("AllocationBase", ctypes.c_ulonglong),
                ("AllocationProtect", wt.DWORD), ("PartitionId", wt.WORD), ("RegionSize", ctypes.c_ulonglong),
                ("State", wt.DWORD), ("Protect", wt.DWORD), ("Type", wt.DWORD)]


k32.OpenProcess.restype = wt.HANDLE
k32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t]
k32.VirtualQueryEx.restype = ctypes.c_size_t
k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]


def game_pid():
    import subprocess
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq AOT3.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                         encoding="ascii", errors="replace").stdout     # its "no such task" line comes in the DOS code page of the player's language
    for line in out.splitlines():
        parts = line.strip('"').split('","')
        if len(parts) > 1 and parts[0].lower() in ("aot3.exe", "aot3_demo.exe"):
            return int(parts[1])
    raise SystemExit("AOT3.exe not running")


def open_game():
    h = k32.OpenProcess(0x0410, False, game_pid())
    if not h:
        raise SystemExit("OpenProcess failed")
    return h


def regions(h, lo=0, hi=0x7FFFFFFFFFFF):
    """(base, size) of every committed private PAGE_READWRITE region (no guard pages, no images, no mapped files), in address order.
    lo and hi limit the walk to that address range (a region that crosses an edge is cut there), so listing a small window costs a
    few queries instead of one for every region of a 10 GB process."""
    addr = lo
    mbi = MBI()
    out = []
    while addr < hi:
        if not k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            break
        # committed, private, PAGE_READWRITE, not guard
        if mbi.State == 0x1000 and mbi.Type == 0x20000 and mbi.Protect == 0x04:
            base, end = max(mbi.BaseAddress, lo), min(mbi.BaseAddress + mbi.RegionSize, hi)
            if end > base:
                out.append((base, end - base))
        addr = mbi.BaseAddress + mbi.RegionSize
    return out


_ahead = threading.local()
AHEAD_GAP = 0x2000            # pieces that lie closer than this are read with one call (units lie 0x600 apart, actors 0xCE0, most camera copies less)
AHEAD_MAX = 2 * 2**20         # ... and one call never reads more than this


def read(h, addr, size):
    blocks = getattr(_ahead, "blocks", None)
    if blocks:
        i = bisect.bisect_right(_ahead.starts, addr) - 1
        if i >= 0 and addr + size <= blocks[i][1]:
            lo, _, buf = blocks[i]
            return buf[addr - lo:addr - lo + size]
    buf = (ctypes.c_char * size)()
    got = ctypes.c_size_t(0)
    if not k32.ReadProcessMemory(h, addr, buf, size, ctypes.byref(got)):
        return None
    return buf[:got.value]


def read_ahead(h, pieces, keep=False):
    """Reads the (addr, size) pieces that this thread is about to read one by one with as few calls as possible: read() then answers from the
    copies, for this thread only and until the next read_ahead. An empty list forgets them. keep: the ones there are stay. A group that
    cannot be read in one go is left to read()."""
    if not keep or not hasattr(_ahead, "blocks"):
        _ahead.blocks = []
    groups = []
    for lo, hi in sorted((a, a + n) for a, n in pieces):
        if groups and lo - groups[-1][1] <= AHEAD_GAP and hi - groups[-1][0] <= AHEAD_MAX:
            groups[-1][1], groups[-1][2] = max(hi, groups[-1][1]), groups[-1][2] + 1
        else:
            groups.append([lo, hi, 1])
    got = ctypes.c_size_t(0)
    for lo, hi, n in groups:
        if n < 2:
            continue
        buf = (ctypes.c_char * (hi - lo))()
        try:
            if k32.ReadProcessMemory(h, lo, buf, hi - lo, ctypes.byref(got)) and got.value == hi - lo:
                _ahead.blocks.append((lo, hi, buf))
        except ctypes.ArgumentError:         # not a process handle
            break
    _ahead.blocks.sort(key=lambda b: b[0])
    _ahead.starts = [b[0] for b in _ahead.blocks]


def read_into(h, addr, ptr, size):
    """Read up to `size` bytes at `addr` straight into the buffer at address `ptr` (a numpy array's ctypes.data), no new buffer and no
    copy. Returns the byte count that was read, 0 when the read failed (also a partly readable range, like read())."""
    got = ctypes.c_size_t(0)
    if not k32.ReadProcessMemory(h, ctypes.c_void_p(addr), ctypes.c_void_p(ptr), size, ctypes.byref(got)):
        return 0
    return got.value


BLOCK = 256 * 2**10           # one read of a scan over the whole game: it stays in the processor's cache


def block_reader(h):
    """read(addr, size) for a scan, size up to BLOCK and a little: always the same buffer, so what it returned is gone with the next call."""
    buf = np.empty(BLOCK + PAGE, np.uint8)
    at, room = buf.ctypes.data, len(buf)

    def read_block(addr, size):
        n = read_into(h, addr, at, min(size, room))
        return buf[:n] if n else None
    return read_block


PAGE = 4096
_psapi = ctypes.WinDLL("psapi", use_last_error=True)
_psapi.QueryWorkingSetEx.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD]
_psapi.QueryWorkingSetEx.restype = wt.BOOL


def resident_runs(h, addr, size):
    """Which pages of [addr, addr + size) are in the working set of the process right now, as runs [(offset, length)] in bytes from
    addr (page aligned, adjacent pages joined, the last run cut at size). Reading a page that is not resident makes Windows bring it
    back into the game's working set, so a scan that skips those leaves the game's memory as it was. Measured 13 ms per GB of address
    space (12 Dec 2026, one call per chunk). None when Windows could not say (no access, a bad range): the caller then reads the whole
    range as before. addr is rounded down to a page."""
    start = addr - addr % PAGE
    n = (addr + size - start + PAGE - 1) // PAGE
    if n <= 0:
        return []
    arr = np.zeros((n, 2), np.uint64)
    arr[:, 0] = np.uint64(start) + np.arange(n, dtype=np.uint64) * np.uint64(PAGE)
    try:
        if not _psapi.QueryWorkingSetEx(h, arr.ctypes.data, arr.nbytes):
            return None
    except (ctypes.ArgumentError, OSError):     # not a process handle
        return None
    valid = np.concatenate(([False], (arr[:, 1] & np.uint64(1)) != 0, [False]))
    edges = np.flatnonzero(valid[1:] != valid[:-1])
    runs = []
    for first, end in zip(edges[0::2], edges[1::2]):
        lo, hi = max(int(first) * PAGE + start, addr), min(int(end) * PAGE + start, addr + size)
        if hi > lo:
            runs.append((lo - addr, hi - lo))
    return runs


THREAD_BELOW_NORMAL = -1
k32.GetCurrentThread.restype = wt.HANDLE
k32.GetThreadPriority.argtypes = [wt.HANDLE]
k32.GetThreadPriority.restype = ctypes.c_int
k32.SetThreadPriority.argtypes = [wt.HANDLE, ctypes.c_int]
k32.SetThreadPriority.restype = wt.BOOL


def set_thread_priority(level):
    """Set the priority of the calling thread (THREAD_BELOW_NORMAL is -1, normal 0). Returns the level it had before, or None when
    Windows refused. Scan threads run below normal, so the game's own threads win when the CPU is short."""
    h = k32.GetCurrentThread()
    old = k32.GetThreadPriority(h)
    if old == 0x7FFFFFFF:        # THREAD_PRIORITY_ERROR_RETURN
        return None
    return old if k32.SetThreadPriority(h, int(level)) else None


def cmd_regions():
    h = open_game()
    r = regions(h)
    total = sum(s for _, s in r)
    big = sorted(r, key=lambda x: -x[1])[:5]
    print(f"regions {len(r)} total {total / 2**20:.0f} MiB, largest", [(hex(b), s >> 20) for b, s in big])


def cmd_snap(name):
    h = open_game()
    idx = []
    off = 0
    with open(os.path.join(scan_dir(),name + ".bin"), "wb") as f:
        CH = 64 * 2**20
        for base, size in regions(h):
            start = off
            ok = True
            for p in range(0, size, CH):
                n = min(CH, size - p)
                data = read(h, base + p, n)
                if data is None or len(data) != n:
                    data = b"\x00" * n  # keep layout, unreadable chunk reads as zeros
                f.write(data)
                off += n
            idx.append((base, size, start))
    np.save(os.path.join(scan_dir(),name + ".idx.npy"), np.array(idx, dtype=np.uint64))
    print(f"snap {name}: {len(idx)} regions {off / 2**20:.0f} MiB")


def load_idx(name):
    return {int(b): (int(s), int(o)) for b, s, o in np.load(os.path.join(scan_dir(),name + ".idx.npy"))}


def region_floats(name, mm, base, size, off):
    return np.frombuffer(mm, dtype=np.float32, count=size // 4, offset=off)


def cmd_first(a, b, lo, hi):
    lo, hi = float(lo), float(hi)
    ia, ib = load_idx(a), load_idx(b)
    ma = np.memmap(os.path.join(scan_dir(),a + ".bin"), dtype=np.uint8, mode="r")
    mb = np.memmap(os.path.join(scan_dir(),b + ".bin"), dtype=np.uint8, mode="r")
    cands = []
    for base, (size, oa) in ia.items():
        if base not in ib or ib[base][0] != size:
            continue
        ob = ib[base][1]
        CH = 16 * 2**20
        for p in range(0, size, CH):
            n = min(CH, size - p) // 4
            fa = np.frombuffer(ma, dtype=np.float32, count=n, offset=oa + p)
            fb = np.frombuffer(mb, dtype=np.float32, count=n, offset=ob + p)
            with np.errstate(all="ignore"):
                d = np.abs(fb - fa)
                m = (d >= lo) & (d <= hi) & (np.abs(fa) < 1e5) & (np.abs(fb) < 1e5) & np.isfinite(fa) & np.isfinite(fb)
            hits = np.nonzero(m)[0]
            if hits.size:
                cands.append(np.uint64(base + p) + hits.astype(np.uint64) * np.uint64(4))
    c = np.concatenate(cands) if cands else np.zeros(0, np.uint64)
    np.save(os.path.join(scan_dir(),"cand.npy"), c)
    print("candidates", c.size)


def cmd_first4(a, b):
    """Positions stored as (x, y, z, 1.0), 16 byte aligned: w == 1 in both snapshots,
    horizontal move (x, z) > 0.2, |dy| < half the horizontal move, |values| < 1e7."""
    ia, ib = load_idx(a), load_idx(b)
    ma = np.memmap(os.path.join(scan_dir(),a + ".bin"), dtype=np.uint8, mode="r")
    mb = np.memmap(os.path.join(scan_dir(),b + ".bin"), dtype=np.uint8, mode="r")
    cands = []
    for base, (size, oa) in ia.items():
        if base not in ib or ib[base][0] != size or base % 16:
            continue
        ob = ib[base][1]
        CH = 16 * 2**20
        for p in range(0, size - size % 16, CH):
            n = min(CH, size - p) // 16
            va = np.frombuffer(ma, dtype=np.float32, count=n * 4, offset=oa + p).reshape(n, 4)
            vb = np.frombuffer(mb, dtype=np.float32, count=n * 4, offset=ob + p).reshape(n, 4)
            with np.errstate(all="ignore"):
                hm = np.hypot(vb[:, 0] - va[:, 0], vb[:, 2] - va[:, 2])
                m = (va[:, 3] == 1.0) & (vb[:, 3] == 1.0) & (hm > 0.2) & (np.abs(vb[:, 1] - va[:, 1]) < 0.5 * hm)
                m &= np.all(np.abs(va[:, :3]) < 1e7, axis=1) & np.all(np.isfinite(va), axis=1) & np.all(np.isfinite(vb), axis=1)
            hits = np.nonzero(m)[0]
            if hits.size:
                cands.append(np.uint64(base + p) + hits.astype(np.uint64) * np.uint64(16))
    c = np.concatenate(cands) if cands else np.zeros(0, np.uint64)
    np.save(os.path.join(scan_dir(),"cand.npy"), c)
    print("candidates", c.size)


def values_at(name, addrs):
    idx = np.load(os.path.join(scan_dir(),name + ".idx.npy"))
    mm = np.memmap(os.path.join(scan_dir(),name + ".bin"), dtype=np.uint8, mode="r")
    bases, sizes, offs = idx[:, 0], idx[:, 1], idx[:, 2]
    order = np.argsort(bases)
    bases, sizes, offs = bases[order], sizes[order], offs[order]
    pos = np.searchsorted(bases, addrs, side="right") - 1
    out = np.full(addrs.size, np.nan, dtype=np.float32)
    ok = pos >= 0
    ok[ok] &= addrs[ok] < bases[pos[ok]] + sizes[pos[ok]]
    fo = offs[pos[ok]] + (addrs[ok] - bases[pos[ok]])
    raw = np.empty(fo.size * 4, dtype=np.uint8)
    for k in range(4):
        raw[k::4] = mm[(fo + np.uint64(k)).astype(np.int64)]
    out[ok] = raw.view(np.float32)
    return out


def cmd_refine(a, b, mode, arg=None):
    c = np.load(os.path.join(scan_dir(),"cand.npy"))
    va, vb = values_at(a, c), values_at(b, c)
    with np.errstate(all="ignore"):
        d = vb - va
        if mode == "same":
            m = np.abs(d) <= float(arg or 0.001)
        elif mode == "changed":
            m = np.abs(d) >= float(arg or 0.5)
        elif mode == "inc":
            m = d > float(arg or 0.0)
        elif mode == "dec":
            m = d < -float(arg or 0.0)
        else:
            raise SystemExit("bad mode")
    m &= np.isfinite(va) & np.isfinite(vb)
    c = c[m]
    np.save(os.path.join(scan_dir(),"cand.npy"), c)
    print("candidates", c.size)


def cmd_show(n=40, snap=None):
    c = np.load(os.path.join(scan_dir(),"cand.npy"))[: int(n)]
    if snap:
        v = values_at(snap, c)
        for a, x in zip(c, v):
            print(hex(int(a)), x)
        return
    h = open_game()
    for a in c:
        data = read(h, int(a), 4)
        print(hex(int(a)), np.frombuffer(data, np.float32)[0] if data else None)


def cmd_near(addr):
    h = open_game()
    a = int(addr, 16) & ~0x3
    data = read(h, a - 32, 64)
    f = np.frombuffer(data, np.float32)
    for i, x in enumerate(f):
        print(hex(a - 32 + i * 4), f"{x:.4f}")


if __name__ == "__main__":
    c, args = sys.argv[1], sys.argv[2:]
    {"regions": cmd_regions, "snap": cmd_snap, "first": cmd_first, "first4": cmd_first4, "refine": cmd_refine, "show": cmd_show, "near": cmd_near}[c](*args)
