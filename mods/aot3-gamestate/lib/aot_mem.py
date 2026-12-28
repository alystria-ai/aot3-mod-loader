"""Read player and camera from AOT3 memory (read only).

Camera record found on the demo (6 Dec 2026), 16 byte rows:
  +0x00  (int 2, 20000.0, 20000.0, 0.0)  flag then near/far style constants
  +0x10  eye    (x, y, z, 1.0)       camera position, world units are centimetres
  +0x20  target (x, y, z, 1.0)       look target = player feet position
Found by signature scan once per game process, cached in state\\offsets.json
as {"pid": ..., "camera": "0x..."}; a pointer path replaces the scan when found.

python aot_mem.py            find the camera and print player state
"""
import bisect
import json
import math
import os
import struct
import sys
import time

import numpy as np

import memscan as ms

HERE = os.path.dirname(os.path.abspath(__file__))
OFFSETS = os.path.join(HERE, "state", "offsets.json")
# row 0 is (int flag, 20000.0, 20000.0, 0.0): the first dword is a small integer (2 on the demo), match the rest
SIG = np.array([20000.0, 20000.0, 0.0], np.float32).tobytes()


def plausible(v):
    return v[3] == 1.0 and all(abs(x) < 1e7 for x in v[:3]) and any(abs(x) > 1 for x in v[:3])


def check_camera(h, addr):
    b = ms.read(h, addr, 0x30)
    if not b or b[4:16] != SIG:
        return None
    eye = np.frombuffer(b, np.float32, 4, 16)
    tgt = np.frombuffer(b, np.float32, 4, 32)
    if not (plausible(eye) and plausible(tgt)):
        return None
    d = math.dist(eye[:3], tgt[:3])
    if not (50 < d < 3000):  # camera 0.5 to 30 m from the player
        return None
    return eye, tgt


def find_camera(h):
    """Scan writable private memory for the camera signature."""
    found = []
    for base, size in ms.regions(h):
        for p in range(0, size, 64 * 2**20):
            n = min(64 * 2**20, size - p)
            data = ms.read(h, base + p, n)
            pieces = [(base + p, data)] if data else [
                (base + q, ms.read(h, base + q, min(2**20, base + p + n - (base + q))))
                for q in range(p, p + n, 2**20)]  # a chunk with an unreadable page fails whole
            for at, buf in pieces:
                if not buf:
                    continue
                i = buf.find(SIG)
                while i != -1:
                    if (at + i) % 16 == 4 and check_camera(h, at + i - 4):
                        found.append(at + i - 4)
                    i = buf.find(SIG, i + 1)
    return found


def get_camera_addr(h, pid):
    try:
        cfg = json.load(open(OFFSETS))
    except Exception:
        cfg = {}
    if cfg.get("pid") == pid and cfg.get("camera"):
        a = int(cfg["camera"], 16)
        if check_camera(h, a):
            return a
    cands = find_camera(h)
    if not cands:
        return None
    cfg.update({"pid": pid, "camera": hex(cands[0]), "all": [hex(c) for c in cands[:8]]})
    os.makedirs(os.path.dirname(OFFSETS), exist_ok=True)
    json.dump(cfg, open(OFFSETS, "w"), indent=1)
    return cands[0]


_h = {"pid": None, "h": None}


# ---------------- full game (7 Dec 2026) ----------------
# The demo camera record stays empty in town areas, and the unit class moved. The demo unit
# vtable 0x3ca90f8 ports (re/vtport.py) to 0x3cbea98 in the full exe (sha256 7025ed92...).
# Units sit in one pool, stride 0x600: position vec4 (cm) at +0x70, facing (x, 0, z) at +0x80,
# int at +0x3c0 is 1 for the player only. On the Trost wall there were 11 (player last). The game takes it away with the first strike at a Titan
# and gives it back up to a minute later: who is the player then is said by the actor table (aot3_gamestate.player_by_place).
# Positions carry a +100000 cm offset on z compared with other copies; all units share it.
FULL_UNIT_VT_RVA = 0x3CBEA98


def is_full_game(h):
    import ctypes
    buf = ctypes.create_unicode_buffer(260)
    import ptrscan
    base, _ = ptrscan.exe_module(h)
    ctypes.WinDLL("psapi").GetModuleBaseNameW(h, ctypes.c_void_p(base), buf, 260)
    return buf.value.lower() == "aot3.exe"


_UNIT_PLACE = struct.Struct("<7f")          # x, y, z, 1.0 and the way the unit faces


def check_full_unit(h, addr, vt):
    """((x, y, z) in cm, (facing x, facing z), True for the player) of the unit at addr, or None. Plain floats: every unit is read three times a
    second, and numpy numbers made the work on them several times slower."""
    b = ms.read(h, addr, 0x3d0)
    if not b or struct.unpack_from("<Q", b, 0)[0] != vt:
        return None
    x, y, z, one, fx, _, fz = _UNIT_PLACE.unpack_from(b, 0x70)
    if not plausible((x, y, z, one)):
        return None
    return (x, y, z), (fx, fz), struct.unpack_from("<i", b, 0x3c0)[0] == 1


def full_units(h, pid):
    vt = _exe_base(h) + FULL_UNIT_VT_RVA
    try:
        cfg = json.load(open(OFFSETS))
    except Exception:
        cfg = {}
    if cfg.get("pid") == pid and cfg.get("full_units"):
        addrs = [int(a, 16) for a in cfg["full_units"]]
        if addrs and all(check_full_unit(h, a, vt) for a in addrs):
            return addrs, vt
    addrs = [a for a in find_vt_instances(h, vt) if check_full_unit(h, a, vt)]
    cfg = dict(cfg, pid=pid, full_units=[hex(a) for a in addrs])
    os.makedirs(os.path.dirname(OFFSETS), exist_ok=True)
    json.dump(cfg, open(OFFSETS, "w"), indent=1)
    return addrs, vt


SCAN_CHUNK = 16 * 2**20   # one read of the scan. Smaller than before (64 MB) so each worker's buffer stays cache friendly
SCAN_WORKERS = 2          # threads of one scan (a read and the compare both let go of the GIL). Unit pool scans are rare, so this is
#                           a short burst instead of one core for twice as long. Two and not three: live round of 13 Dec 2026 saw
#                           116 to 216 percent of a core (peaks to 711) during loads with 3 to 6 threads while the game itself loads
RESIDENT_ONLY = True      # a scan reads only the pages that are in the game's working set (memscan.resident_runs). A page that is not
#                           resident would be paged back in by the read: the first scan of 8.6 GB took the game from 7.6 to 10.4 GB
#                           resident (13 Dec 2026). A unit pool is written every frame, so it is resident, and a page the game never
#                           touched holds no vtable. Switches itself off for the process when Windows cannot answer
# The scan workers keep the priority of the other threads: a scan thread below them holds the GIL while Windows keeps it off the CPU on a
# busy PC, and every other thread of the part (the HTTP answer of /state too) waits for it, 2 to 4 s per stall in the load test
REST_MIN_S, REST_MAX_S = 0.005, 0.1    # a scan that rests sleeps at least and at most this long at once
NEAR_BYTES = 64 * 2**20   # a "near" scan reads this far from the last pool's addresses (each way). 32 MB caught 1 load in 6
NEAR_EXTRA_BYTES = 16 * 2**20   # ... and this far from the spots older pools stood at (one chunk, a pool that comes back to the same place)
CAP_BYTES = 1536 * 2**20  # a capped scan reads at most this much of its plan (nearest chunks first): L23 found every far pool in the first 1.1 GB


def _chunk_distance(at, n, hints):
    """Bytes between the chunk [at, at + n) and the nearest hint address, 0 when a hint lies inside it. hints is sorted.
    None when there are no hints."""
    if not hints:
        return None
    i = bisect.bisect_left(hints, at)
    best = None
    if i < len(hints):
        best = max(0, hints[i] - (at + n) + 1)       # hints[i] >= at: inside the chunk, or after its end
    if i > 0:
        below = at - hints[i - 1]
        best = below if best is None else min(best, below)
    return best


def plan_scan(regs, hints=(), hint_sizes=(), near=None, extra_hints=(), extra_near=None, cap_bytes=None):
    """The (address, size) read jobs of a scan, in the order the workers should take them, and the count of chunks left out.
    Without hints that is plain address order. With hints (addresses where the unit pool stood last time) the chunk holding a hint
    comes first, then chunks of a region of the same size as a region that held one (the allocator tends to hand out the same size
    class again), then the rest by distance from the nearest hint (extra_hints, the spots of older pools, count for that order too).
    near: only chunks within that many bytes of a hint are read, and within extra_near of an extra hint. cap_bytes: the plan ends
    after that many bytes (the nearest chunks, in plan order). Only the order and the size of the plan change, never what a chunk holds."""
    main, extra, sizes = sorted(set(hints)), sorted(set(extra_hints)), set(hint_sizes)
    both = sorted(set(hints) | set(extra_hints))
    ranked, skipped = [], 0
    for base, size in regs:
        for p in range(0, size, SCAN_CHUNK):
            at, n = base + p, min(SCAN_CHUNK, size - p)
            d = _chunk_distance(at, n, both)
            if near is not None:
                dm, de = _chunk_distance(at, n, main), _chunk_distance(at, n, extra)
                if not ((dm is not None and dm <= near) or (extra_near is not None and de is not None and de <= extra_near)):
                    skipped += 1
                    continue
            d = d or 0
            tier = 0 if both and d == 0 else (1 if size in sizes else 2)
            ranked.append((tier, d, at, n))
    ranked.sort()
    if cap_bytes is not None:
        total, keep = 0, []
        for r in ranked:
            if total >= cap_bytes:
                break
            keep.append(r)
            total += r[3]
        skipped += len(ranked) - len(keep)
        ranked = keep
    return [(at, n) for _, _, at, n in ranked], skipped


def _near_regions(h, windows):
    """The scan regions inside the windows [(address, radius)], listed without walking the whole address space."""
    out, seen = [], set()
    spans = []
    for a, r in sorted(set(windows)):
        lo, hi = max(0, a - r), a + r + 8
        if spans and lo <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], hi)
        else:
            spans.append([lo, hi])
    for lo, hi in spans:
        for base, size in ms.regions(h, lo, hi):
            if base not in seen:
                seen.add(base)
                out.append((base, size))
    return out


_resident_state = {"broken": False}    # set when Windows could not tell which pages are resident: scans read everything from then on


def resident_runs_or_none(h, addr, size):
    """memscan.resident_runs when resident only reading is on (RESIDENT_ONLY) and Windows has answered so far, else None (read it all).
    The camera scan of Game State (aot_cam.scan, runs=) uses it. A first answer of None switches the filter off for this process."""
    if not RESIDENT_ONLY or _resident_state["broken"]:
        return None
    runs = ms.resident_runs(h, addr, size)
    if runs is None:
        _resident_state["broken"] = True
    return runs


def _scan_chunks(h, vt, jobs, found, lock, stop=None, enough=None, tally=None, resident=False, cancel=None, prog=None, rest=0.0):
    """One worker of find_vt_instances: take (address, size) jobs, read each into one reused buffer and note every 8 byte aligned
    copy of vt. A range that cannot be read whole is read again in 1 MB pieces, as before. stop is an Event: when set the worker
    leaves its queue. cancel is another Event of the caller: when set the scan is dropped (no job is started any more, what was found
    is not a result). prog (a dict) counts the chunks and bytes done by every worker together and notes where the first copy was
    found (chunk count and bytes read at that moment), the live round reads it from the log to see how far into the plan a pool lay.
    enough(found so far, sorted) is asked after each chunk with new hits and sets stop when it says True.
    resident: read only the runs of pages that are in the working set of the process (memscan.resident_runs), the rest of the chunk
    is not touched at all. rest: after each chunk sleep this many times as long as the chunk took. tally gets the bytes read, the bytes left unread for that reason, the time asking Windows and the jobs done."""
    buf = np.empty(SCAN_CHUNK, np.uint8)
    ptr = buf.ctypes.data
    want = np.uint64(vt)
    nbytes = done = failed = skipped = 0
    ws_s = owed = 0.0
    while not ((stop is not None and stop.is_set()) or (cancel is not None and cancel.is_set())):
        before_bytes, t_job = nbytes, time.perf_counter()
        try:
            at, size = jobs.pop()
        except IndexError:
            break
        mine = []
        pieces = [(at, size)]
        runs = None
        if resident and not _resident_state["broken"]:
            t_ws = time.perf_counter()
            runs = ms.resident_runs(h, at, size)
            ws_s += time.perf_counter() - t_ws
            if runs is None:
                _resident_state["broken"] = True
        if runs is not None:
            skipped += size - sum(n for _, n in runs)
            # short runs are read one behind the other and looked through at once, one look costs more than reading a page
            used, places = 0, []
            for off, n in runs:
                n = ms.read_into(h, at + off, ptr + used, n)
                nbytes += n
                failed += not n
                if n and not (at + off) % 8:
                    places.append((used, at + off))
                    used += n - n % 8
            for i in np.flatnonzero(buf[:used].view(np.uint64) == want):
                k = bisect.bisect_right(places, (int(i) * 8, 1 << 64)) - 1
                mine.append(places[k][1] + int(i) * 8 - places[k][0])
            pieces, got = [], None
        else:
            got = ms.read_into(h, at, ptr, size)
            if not got:
                pieces = [(at + q, min(2**20, size - q)) for q in range(0, size, 2**20)]
                got = None
        for pat, psize in pieces:
            n = got if got is not None else ms.read_into(h, pat, ptr, psize)
            nbytes += n
            if not n:
                failed += 1
            if pat % 8:
                continue
            n -= n % 8
            if n <= 0:
                continue
            hits = np.flatnonzero(buf[:n].view(np.uint64) == want)
            if hits.size:
                mine += [pat + int(i) * 8 for i in hits]
        done += 1
        if mine or prog is not None:
            with lock:
                if prog is not None:
                    prog["chunks"] = prog.get("chunks", 0) + 1
                    prog["bytes"] = prog.get("bytes", 0) + (nbytes - before_bytes)
                    if mine and prog.get("first_chunks") is None:
                        prog["first_chunks"], prog["first_bytes"] = prog["chunks"], prog["bytes"]
                if mine:
                    found += mine
                    if enough is not None and stop is not None and enough(sorted(found)):
                        stop.set()
        owed += rest * (time.perf_counter() - t_job)
        if owed >= REST_MIN_S:          # most regions are a few KB, a sleep for each would take far longer than what is owed
            time.sleep(min(owed, REST_MAX_S))
            owed = 0.0
    if tally is not None:
        with lock:
            tally["bytes"] = tally.get("bytes", 0) + nbytes
            tally["chunks"] = tally.get("chunks", 0) + done
            tally["failed"] = tally.get("failed", 0) + failed
            tally["skipped_bytes"] = tally.get("skipped_bytes", 0) + skipped
            tally["ws_s"] = tally.get("ws_s", 0.0) + ws_s


def find_vt_instances(h, vt, workers=None, hints=(), hint_sizes=(), near=None, enough=None, stats=None,
                      extra_hints=(), extra_near=None, cap_bytes=None, cache=None, cache_age=0.0, resident=None, cancel=None, rest=0.0):
    """Every 8 byte aligned copy of the 64 bit value vt in the process's private writable memory, in address order. The unit pool
    scan of Game State (a unit starts with its vtable). Several threads share the work: this is the wait after a level load,
    names only come back once the scan has seen the new units.
    hints: addresses where the pool stood last time. They only change the ORDER of the reads (chunk with a hint first), a scan that
    runs to the end finds the same copies with or without them. hint_sizes: sizes of the regions that held those addresses.
    near: read only chunks within that many bytes of a hint (a partial scan, needs hints, lists regions of those windows only).
    extra_hints, extra_near: more spots with their own, smaller reach. cap_bytes: read only that much of the plan (nearest first).
    enough(found, sorted): called under the scan's lock after a chunk with new hits, True ends the scan early and returns what was
    found so far. A near or capped scan that is not "enough" has NOT seen the whole process: callers must not take it as a result.
    cache (a dict) and cache_age: a region listing younger than cache_age seconds from an earlier call with the same cache is reused
    (listing a 9800 region process takes 230 to 520 ms, a window 40 ms). The listing is always stored for the next call. stats (a dict)
    is filled with: regions, chunks, bytes, list_ms, listing ("fresh" or "cached"), scan_ms, early, capped, failed_reads (a read of a
    region of the listing failed: a reused listing is probably out of date), hit_region_sizes, skipped_chunks, skipped_bytes (not read
    because the pages were not resident) and ws_ms (the time spent asking Windows which pages are resident).
    resident: True reads only resident pages, False reads everything, None follows RESIDENT_ONLY.
    cancel: an Event of the caller. When it is set the workers take no further chunk (a read in progress ends first) and the call returns
    what was found so far with stats["cancelled"] True: such a scan is NOT a result, the caller drops it (a load made it useless).
    rest: every worker sleeps this many times as long as each chunk took, for a scan that nobody waits for beside a game that is played.
    stats also has first_hit_chunks and first_hit_mb: how many chunks of the plan, and how many MB, the scan had done when the first copy
    was found (None when it found none)."""
    import threading
    t0 = time.perf_counter()
    now = time.monotonic()
    listing = "fresh"
    if near is not None:
        windows = [(a, near) for a in hints] + ([(a, extra_near) for a in extra_hints] if extra_near is not None else [])
        key = ("near", tuple(sorted(set(windows))))
        hit = cache.get(key[0]) if cache is not None else None
        if windows and hit and hit[1] == key and cache_age > 0 and now - hit[0] <= cache_age:
            regs, listing = hit[2], "cached"
        else:
            regs = _near_regions(h, windows) if windows else []
            if cache is not None:
                cache[key[0]] = (now, key, regs)
    else:
        hit = cache.get("full") if cache is not None else None
        if hit and cache_age > 0 and now - hit[0] <= cache_age:
            regs, listing = hit[1], "cached"
        else:
            regs = ms.regions(h)
            if cache is not None:
                cache["full"] = (now, regs)
    t1 = time.perf_counter()
    jobs, skipped = plan_scan(regs, hints, hint_sizes, near, extra_hints, extra_near, cap_bytes)
    total = len(jobs)
    jobs.reverse()          # workers pop from the end, so the first planned job is taken first
    found, lock, errors, tally = [], threading.Lock(), [], {}
    stop = threading.Event()
    prog = {}

    only_resident = RESIDENT_ONLY if resident is None else bool(resident)

    def work():
        try:
            _scan_chunks(h, vt, jobs, found, lock, stop, enough, tally, only_resident, cancel, prog, rest)
        except Exception as exc:    # a half scan must not pass as a whole one
            errors.append(exc)
            stop.set()

    n = max(1, min(workers or SCAN_WORKERS, len(jobs)))
    threads = [threading.Thread(target=work, daemon=True) for _ in range(n - 1)]
    for t in threads:
        t.start()
    work()
    for t in threads:
        t.join()
    if errors:
        raise errors[0]
    found = sorted(found)
    if stats is not None:
        sizes = sorted({size for base, size in regs for f in found if base <= f < base + size})
        stats.update(regions=len(regs), chunks=tally.get("chunks", 0), planned_chunks=total, skipped_chunks=skipped,
                     bytes=tally.get("bytes", 0), list_ms=round((t1 - t0) * 1000, 1), listing=listing,
                     scan_ms=round((time.perf_counter() - t1) * 1000, 1), failed_reads=tally.get("failed", 0),
                     early=bool(stop.is_set() and tally.get("chunks", 0) < total),
                     cancelled=bool(cancel is not None and cancel.is_set() and tally.get("chunks", 0) < total),
                     capped=bool(cap_bytes is not None and skipped and near is None), hit_region_sizes=sizes,
                     first_hit_chunks=prog.get("first_chunks"),
                     first_hit_mb=None if prog.get("first_bytes") is None else round(prog["first_bytes"] / 2**20, 1),
                     skipped_bytes=tally.get("skipped_bytes", 0), ws_ms=round(tally.get("ws_s", 0.0) * 1000, 1))
    return found


def read_full(h, pid):
    """Player and other characters from the unit pool: (player dict, list of others)."""
    addrs, vt = full_units(h, pid)
    me, others = None, []
    for a in addrs:
        r = check_full_unit(h, a, vt)
        if r:
            (me := r) if r[2] else others.append((a, r))
    if not me:
        return {}, []
    pos, (fx, fz), _ = me
    player = {"pos": [round(float(x) / 100, 2) for x in pos], "facing_deg": round(math.degrees(math.atan2(fx, fz)), 1)}
    out = []
    for a, (p, _f, _) in others:
        d = [a - b for a, b in zip(p, pos)]
        lx, lz = d[0], d[2]
        bearing = math.degrees(math.atan2(fx * lz - fz * lx, fx * lx + fz * lz))  # positive = right (right is +z when facing +x)
        out.append({"unit": hex(a), "pos": [round(float(v) / 100, 2) for v in p],
                    "dist_m": round(float(np.hypot(lx, lz)) / 100, 1), "height_m": round(float(d[1]) / 100, 1),
                    "bearing_deg": round(bearing, 1)})
    out.sort(key=lambda c: c["dist_m"])
    return player, out


def read_player(cfg=None):
    pid = ms.game_pid()
    if _h["pid"] != pid:
        _h["pid"], _h["h"] = pid, ms.open_game()
    h = _h["h"]
    if _h.get("full") is None:
        _h["full"] = is_full_game(h)
    if _h["full"]:
        return read_full(h, pid)[0]
    a = get_camera_addr(h, pid)
    if not a:
        return {}
    r = check_camera(h, a)
    if not r:
        return {}
    eye, tgt = r
    yaw = math.degrees(math.atan2(tgt[0] - eye[0], tgt[2] - eye[2]))  # look direction on the ground plane
    return {"pos": [round(float(x) / 100, 2) for x in tgt[:3]],      # metres
            "cam": [round(float(x) / 100, 2) for x in eye[:3]],
            "facing_deg": round(yaw, 1)}


# ---------------- units (player, companions) ----------------
# Demo build: unit objects have vtable exe+0x3ca90f8, kind int at +0x28 (4 = human character,
# 1 = other), world position vec4 (cm) at +0x70 and facing (x, z) floats at +0x80.
# In Trial Battle the two kind 4 units are the player and Levi. Found 6 Dec 2026 from heap
# copies of the player's exact position (re/copies.py, re/class_instances.py).
UNIT_VT_RVA = 0x3CA90F8
UNIT_KIND_HUMAN = 4


def _exe_base(h):
    import ptrscan
    return ptrscan.exe_module(h)[0]


def check_unit(h, addr, vt):
    b = ms.read(h, addr, 0x90)
    if not b or struct.unpack_from("<Q", b, 0)[0] != vt or struct.unpack_from("<i", b, 0x28)[0] != UNIT_KIND_HUMAN:
        return None
    pos = np.frombuffer(b, np.float32, 4, 0x70)
    if pos[3] != 1.0 or not plausible(pos):
        return None
    fx, fz = struct.unpack_from("<2f", b, 0x80)
    return pos[:3].astype(float), (fx, fz)


def find_units(h, vt):
    found = []
    for base, size in ms.regions(h):
        for p in range(0, size, 64 * 2**20):
            n = min(64 * 2**20, size - p)
            data = ms.read(h, base + p, n)
            pieces = [(base + p, data)] if data else [
                (base + q, ms.read(h, base + q, min(2**20, base + p + n - (base + q))))
                for q in range(p, p + n, 2**20)]
            for at, buf in pieces:
                if not buf or at % 8:
                    continue
                q = np.frombuffer(buf[: len(buf) - len(buf) % 8], np.uint64)
                for i in np.nonzero(q == np.uint64(vt))[0]:
                    a = at + int(i) * 8
                    if check_unit(h, a, vt):
                        found.append(a)
    return found


def get_unit_addrs(h, pid):
    vt = _exe_base(h) + UNIT_VT_RVA
    try:
        cfg = json.load(open(OFFSETS))
    except Exception:
        cfg = {}
    if cfg.get("pid") == pid and cfg.get("units"):
        addrs = [int(a, 16) for a in cfg["units"]]
        if addrs and all(check_unit(h, a, vt) for a in addrs):
            return addrs, vt
    addrs = find_units(h, vt)
    cfg = dict(cfg, pid=pid, units=[hex(a) for a in addrs])
    os.makedirs(os.path.dirname(OFFSETS), exist_ok=True)
    json.dump(cfg, open(OFFSETS, "w"), indent=1)
    return addrs, vt


def read_companions(player=None, names=("Levi",)):
    """Other human units with distance (m) and bearing (degrees, positive = right of the camera view)."""
    pid = ms.game_pid()
    if _h["pid"] != pid:
        _h["pid"], _h["h"] = pid, ms.open_game()
    h = _h["h"]
    if _h.get("full") is None:
        _h["full"] = is_full_game(h)
    if _h["full"]:
        return read_full(h, pid)[1]  # unnamed for now, nearest first
    player = player or read_player()
    if not player:
        return []
    addrs, vt = get_unit_addrs(h, pid)
    me, eye = np.array(player["pos"]) * 100, np.array(player["cam"]) * 100
    out = []
    for a in addrs:
        r = check_unit(h, a, vt)
        if not r:
            continue
        pos, facing = r
        if np.linalg.norm(pos - me) < 50:  # this is the player
            continue
        fx, fz = me[0] - eye[0], me[2] - eye[2]
        lx, lz = pos[0] - eye[0], pos[2] - eye[2]
        bearing = math.degrees(math.atan2(fx * lz - fz * lx, fx * lx + fz * lz))
        name = names[len(out)] if len(out) < len(names) else "ally %d" % (len(out) + 1)
        out.append({"name": name, "pos": [round(float(v) / 100, 2) for v in pos],
                    "dist_m": round(float(np.linalg.norm((pos - me)[[0, 2]])) / 100, 1),
                    "height_m": round(float(pos[1] - me[1]) / 100, 1), "bearing_deg": round(bearing, 1)})
    return out


if __name__ == "__main__":
    import time
    t = time.time()
    print(read_player(), f"{time.time() - t:.1f}s")
    t = time.time()
    print(read_player(), f"{time.time() - t:.3f}s (cached)")
    t = time.time()
    print(read_companions(), f"{time.time() - t:.1f}s")
    t = time.time()
    print(read_companions(), f"{time.time() - t:.3f}s (cached)")
