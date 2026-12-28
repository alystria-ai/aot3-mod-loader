"""The game camera of the full AOT3 game, read only.

Why: the demo camera record (20000, 20000, 0) stays empty in town, and the player's own facing (unit +0x80) only follows the
walking direction, not the camera. The place the player actually looks is the camera.

What was found (full game, sha256 7025ed92..., Trost wall and town): a 32 byte aligned pair of float rows (x, y, z, 1.0), the
eye and then the target of the camera, in centimetres. The target is the player's focus point, about 1 m above the feet and
about 1 m ahead of the player, so it sits within 2.5 m of the player unit's position. On the Trost wall the z of a unit position
carries +100000 that the camera rows do not have, indoors at Corps HQ (live round indoor-camera) unit and camera
share one frame with no offset at all, so a target is near the player in either frame (`UNIT_Z_OFFSETS`). Mouse look swings the eye round the target (about 0.04 degrees a
count in town, clamped to about 20 degrees there), so the horizontal direction eye to target is the view direction. It is
in the same frame as the unit facing: yaw = atan2(dx, dz), 90 degrees is +x.

How it is found: there is no static pointer, so each game process is scanned for pairs that fit (`scan`, about 50 s for the
9 GB of writable memory, one background thread). The game keeps about 200 copies of that pair (a per frame render view record).
`CameraTracker` keeps their addresses, reads them every pass and decides which copies are live (see below). When fewer than
`MIN_CANDS` copies still fit (a load, a new scene) it asks for a new scan, at most once every `RESCAN_S` seconds. It also asks for one
when copies still fit but none has been live for `LOST_S` seconds of play: a second save load near the same spot leaves the old
copies readable and in place, and the direction then stood still for good.

What the camera does in town (checked live): the yaw only changes with the mouse and is clamped to about 20 degrees round the
start heading. Walking moves the camera with the player but never turns it, and the player character turns to face the
walking direction. So the camera alone is not "where the player faces" there, see aim.py in the Game State mod.
"""
import bisect
import math
import struct
import time

import numpy as np

UNIT_Z_OFFSET = 100000.0      # cm: unit positions on the Trost wall carry this on z, camera rows do not
UNIT_Z_OFFSETS = (UNIT_Z_OFFSET, 0.0)   # every unit z minus camera z seen: Trost wall and town +100000, Corps HQ indoors 0
NEAR_CM = 250.0               # the target is within this of the player (horizontal and vertical)
FAST_NEAR_CM = 2500.0         # ... for the camera of the game itself once it proved itself: the player position beside it is up to 0.3 s old, metres at speed
EYE_MIN_CM, EYE_MAX_CM = 120.0, 1500.0   # eye to target distance
RESCAN_S = 20.0
RESCAN_MAX_S = 300.0   # after scans that found nothing the next one waits twice as long each time, up to this (a cutscene or a menu level)
CHUNK = 64 * 2 ** 20
BLOCK = 256 * 2 ** 10  # one read of the scan (memscan.BLOCK)


def yaw_deg(eye, target):
    """Horizontal view direction in the unit facing frame (atan2(x, z), degrees), or None when it points straight up or down."""
    dx, dz = target[0] - eye[0], target[2] - eye[2]
    if math.hypot(dx, dz) < 1.0:
        return None
    return math.degrees(math.atan2(dx, dz))


def pair_ok(eye, target, player_cm, near=NEAR_CM):
    """True when two (x, y, z, w) rows fit the camera: w is 1, the target is near the player and the eye is 1.2 to 15 m from it.
    player_cm is the unit position in cm as the unit pool has it (z with or without its offset, see UNIT_Z_OFFSETS)."""
    if eye[3] != 1.0 or target[3] != 1.0:
        return False
    vals = list(eye[:3]) + list(target[:3])
    if not all(math.isfinite(v) and abs(v) < 1e6 for v in vals):
        return False
    px, py = player_cm[0], player_cm[1]
    if abs(target[0] - px) > near or abs(target[1] - py) > near:
        return False
    if not any(abs(target[2] - (player_cm[2] - off)) <= near for off in UNIT_Z_OFFSETS):
        return False
    d = math.dist(eye[:3], target[:3])
    return EYE_MIN_CM <= d <= EYE_MAX_CM and math.hypot(target[0] - eye[0], target[2] - eye[2]) > 30.0


def find_in_buffer(buf, base, player_cm):
    """Addresses (of the eye row) of every fitting pair in a buffer read at `base` (16 byte aligned)."""
    n = (len(buf) // 16) * 16
    if n < 32:
        return []
    f = np.frombuffer(buf[:n], np.float32).reshape(-1, 4)
    out = []
    with np.errstate(all="ignore"):
        t = f[:, 3] == 1.0
        if t.any():                      # nearly every row falls here, pair_ok looks at the few that are left
            for axis in (0, 1):
                t &= f[:, axis] >= player_cm[axis] - NEAR_CM - 1.0
                t &= f[:, axis] <= player_cm[axis] + NEAR_CM + 1.0
    for i in np.flatnonzero(t):
        if i == 0:
            continue
        e = f[i - 1]
        if pair_ok(tuple(float(v) for v in e), tuple(float(v) for v in f[i]), player_cm):
            out.append(base + int(i - 1) * 16)
    return out


REST_EVERY_S = 0.005    # a scan that rests works at least this long before each sleep


def scan(read, regions, player_cm, limit=400, stop=None, runs=None, stats=None, rest=0.0):
    """read(addr, size) -> bytes or None, regions [(base, size)]. Returns up to `limit` eye row addresses.
    player_cm is a position or a function returning the position now (the scan takes about a minute, the player may walk);
    it may return None, then that chunk is skipped. stop() returning True ends the scan early.
    runs(addr, size) -> [(offset, length)] of the pages of the chunk that are resident, or None when that is not known: only those
    runs are read (a read of a page that is not resident pages it back into the game). A camera record is written every frame, so
    it is always resident. stats (a dict) gets "bytes" read and "skipped_bytes" left out for that reason.
    rest: sleep this many times as long as the work took, for a scan beside a game that is played.
    A game's memory is resident in tens of thousands of short runs, so runs are put together until a block is full and filtered at once:
    the filter costs the same for 4 KB as for 100."""
    found, me = [], None
    block, used, offs, addrs = np.empty(BLOCK + 16, np.uint8), 0, [], []

    def look():
        """The pairs in the block. Two rows of different runs are no pair."""
        for at in find_in_buffer(block[:used], 0, me) if used else ():
            k = bisect.bisect_right(offs, at) - 1
            if k + 1 == len(offs) or at + 32 <= offs[k + 1]:
                found.append(addrs[k] + at - offs[k])
        offs.clear()
        addrs.clear()
        return 0
    worked = time.perf_counter()
    for base, size in regions:
        for p in range(0, size, CHUNK):
            if stop is not None and stop():
                return found
            took = time.perf_counter() - worked
            if rest and took >= REST_EVERY_S:       # most regions are a few KB, a sleep for each would take far too long
                time.sleep(took * rest)
                worked = time.perf_counter()
            now = player_cm() if callable(player_cm) else player_cm
            if now is None:
                continue
            me = now
            n = min(CHUNK, size - p)
            pieces = [(0, n)]
            if runs is not None:
                resident = runs(base + p, n)
                if resident is not None:
                    if stats is not None:
                        stats["skipped_bytes"] = stats.get("skipped_bytes", 0) + n - sum(ln for _, ln in resident)
                    pieces = resident
            for off, ln in pieces:
                for at in range(off, off + ln, BLOCK):
                    lead = 16 if at > off else 0        # the last row of the block before, a pair may lie across the edge
                    data = read(base + p + at - lead, min(BLOCK, off + ln - at) + lead)
                    if data is None:
                        continue
                    if stats is not None:
                        stats["bytes"] = stats.get("bytes", 0) + len(data) - lead
                    if used + len(data) > len(block):
                        used = look()
                        if len(found) >= limit:
                            return found
                    offs.append(used)
                    addrs.append(base + p + at - lead)
                    block[used:used + len(data)] = np.frombuffer(data, np.uint8)
                    used += len(data)
    look()
    return found


def read_pair(read, addr):
    """((eye), (target)) rows at addr, or None."""
    b = read(addr, 32)
    if not b or len(b) < 32:
        return None
    return struct.unpack_from("<4f", b, 0), struct.unpack_from("<4f", b, 16)


def circ_mean(angles):
    """Mean of angles in degrees on the circle."""
    s = sum(math.sin(math.radians(a)) for a in angles)
    c = sum(math.cos(math.radians(a)) for a in angles)
    return math.degrees(math.atan2(s, c))


def ang_diff(a, b):
    """Signed difference a - b in degrees, wrapped to -180..180."""
    return (a - b + 180.0) % 360.0 - 180.0


# One scan finds about 200 fitting pairs. About 120 are copies of one render view record that all show the camera
# (the game keeps one per frame in flight and per pass), a few are other views (a light, 1.5 to 1.8 m from its target, that
# moves all the time) and the rest are freed buffers that keep an old picture. The copies cannot be told apart by their bytes,
# so the tracker groups them by yaw and watches them:
#   - a turn of the camera changes dozens of copies at once (70 of 198 in the test), a group with LIVE_MIN or more copies that
#     changed in the last LIVE_S seconds is the camera, the one with the most such copies wins. The moving light has fewer.
#   - when nothing is changing the camera is the group the last answer was in, and at the first look the biggest group.
# Indoors at Corps HQ (15 Dec 2026) a scan right after a mouse look found 211 freed copies at the old yaw and only 142 live ones, so
# "the biggest group" was wrong until the camera moved again. The live copies sit in a record whose other bytes change every frame
# even while the camera rests (88 of 142 changed within 1.2 s, 0 of 211 freed ones did), so the tracker reads CTX bytes on each side
# of the pair (one read, as before) and counts a change anywhere in that window as live. And the first read after a scan gives no
# answer (every copy is at first sight, nothing is known about which are live), so a stale first guess never looks like a turn.
CTX = 0x100
LIVE_S = 2.5
LIVE_MIN = 6            # live copies of one yaw group that make it the camera (the light views have at most 4)
GROUP_DEG = 2.0
DROP_AFTER = 4          # a cached address that fails this many reads in a row is forgotten
LOST_S = 10.0           # seconds of play without one live group: the copies are left over from an older level (live ones change every frame, at rest too)
VIEW_STEP_S = 1.0       # one read counts at most this much towards LOST_S (a pause, a menu or a slow PC between two reads is not silence)
MIN_CANDS = 2           # fewer valid copies than this and a new scan is wanted


class CameraTracker:
    """Keeps the camera pair copies found by `scan`, reads them and answers with the camera view (see the module doc).
    No game access of its own: `read(addr, size)` and `player_cm` come from the caller, so it is testable with fake memory."""

    def __init__(self):
        self.cands = {}          # addr -> {"val": (eye, target), "changed": time, "bad": failed reads in a row}
        self.scanned_at = None   # when the last scan ended (None: never)
        self.last_yaw = None     # the yaw of the last answer
        self.misses = 0          # scans in a row that did not bring MIN_CANDS copies
        self.silent_s = 0.0      # seconds of play since a group of copies was last live
        self.lost_scans = 0      # scans in a row that were asked for because no copy was live
        self.viewed_at = None    # when view() last counted

    def lost(self):
        """True when copies still fit but none has been live for LOST_S seconds of play: they belong to a level that is gone."""
        return len(self.cands) >= MIN_CANDS and self.silent_s >= LOST_S

    def level_gone(self):
        """The player was gone (a load, the title): the copies may be old ones now, so a lost camera is looked for soon again."""
        self.silent_s, self.lost_scans, self.viewed_at = 0.0, 0, None

    def scan_starts(self):
        """Call right before a scan. The copies of a lost camera are forgotten, the scan finds the ones that are still right again."""
        if self.lost():
            self.cands, self.last_yaw = {}, None
            self.lost_scans += 1
        self.silent_s, self.viewed_at = 0.0, None

    def add(self, addrs, now):
        for a in addrs:
            self.cands.setdefault(a, {"val": None, "ctx": None, "changed": None, "bad": 0})
        self.scanned_at = now
        self.misses = 0 if len(self.cands) >= MIN_CANDS else self.misses + 1

    def gap_s(self, min_gap_s=RESCAN_S):
        """Seconds the next scan waits after the last one. A scan that found no camera is not repeated every 20 s for ever (every scan
        reads the whole game): each miss in a row doubles the wait, up to RESCAN_MAX_S. A scan that finds the camera starts over. Scans for a lost camera
        that bring no live copy wait longer each time in the same way."""
        return min(RESCAN_MAX_S, min_gap_s * (2 ** min(max(self.misses - 1, self.lost_scans - 1, 0), 10)))

    def need_scan(self, now, min_gap_s=RESCAN_S):
        if self.scanned_at is not None and now - self.scanned_at < self.gap_s(min_gap_s):
            return False
        return len(self.cands) < MIN_CANDS or self.lost()

    def view(self, read, player_cm, now, playing=True):
        """{"yaw_deg", "pitch_deg", "dist_m", "copies", "live"} for the camera now, or None when no cached copy fits, every copy is
        seen for the first time (the first read after a scan) or the camera is lost (see `lost`: a direction of an older level would be
        a wrong one). `playing` False (a menu, a pause, a cutscene) stops the clock of `lost`: the copies rest there."""
        step = min(max(now - self.viewed_at, 0.0), VIEW_STEP_S) if self.viewed_at is not None else 0.0
        self.viewed_at = now
        valid = []
        known = False
        seen = {}                # pair -> its yaw, None when it does not fit: most of the 200 copies hold the same few pairs
        for a in list(self.cands):
            c = self.cands[a]
            wide = read(a - CTX, 2 * CTX) if a >= CTX else None
            if wide and wide == c["ctx"]:
                p = c["val"]
            elif wide and len(wide) == 2 * CTX:
                p = struct.unpack_from("<4f", wide, CTX), struct.unpack_from("<4f", wide, CTX + 16)
            else:
                wide = None                # the window crosses into memory that cannot be read: the pair alone
                p = read_pair(read, a)
            if p and p not in seen:
                seen[p] = yaw_deg(p[0], p[1]) if pair_ok(p[0], p[1], player_cm) else None
            if not p or seen[p] is None:
                c["bad"] += 1
                if c["bad"] >= DROP_AFTER:
                    del self.cands[a]
                continue
            c["bad"] = 0
            if c["val"] is None:
                c["changed"] = None       # first sight: not a change, the age of the copy is unknown
            else:
                known = True
                if p != c["val"] or (wide is not None and c.get("ctx") is not None and wide != c["ctx"]):
                    c["changed"] = now
            c["val"], c["ctx"] = p, wide
            valid.append(c)
        if not valid or not known:
            return None
        groups = []
        for c in valid:
            y = seen[c["val"]]
            for g in groups:
                if abs(ang_diff(y, g["yaw"])) <= GROUP_DEG:
                    g["items"].append((y, c))
                    break
            else:
                groups.append({"yaw": y, "items": [(y, c)]})
        for g in groups:
            g["live"] = sum(1 for _, c in g["items"] if c["changed"] is not None and now - c["changed"] <= LIVE_S)
        moving = [g for g in groups if g["live"] >= LIVE_MIN]
        if moving:
            self.silent_s, self.lost_scans = 0.0, 0
        elif playing:
            self.silent_s += step
        if self.lost():
            return None
        if moving:
            best = max(moving, key=lambda g: g["live"])
        else:
            same = [g for g in groups if self.last_yaw is not None and abs(ang_diff(g["yaw"], self.last_yaw)) <= GROUP_DEG
                    and len(g["items"]) >= LIVE_MIN]
            best = max(same, key=lambda g: len(g["items"])) if same else max(groups, key=lambda g: len(g["items"]))
        yaw = circ_mean([y for y, _ in best["items"]])
        self.last_yaw = yaw
        eye, tgt = best["items"][0][1]["val"]
        dx, dy, dz = tgt[0] - eye[0], tgt[1] - eye[1], tgt[2] - eye[2]
        return {"yaw_deg": round(yaw, 1), "pitch_deg": round(math.degrees(math.atan2(dy, math.hypot(dx, dz))), 1),
                "dist_m": round(math.dist(eye[:3], tgt[:3]) / 100, 2),
                "copies": len(best["items"]), "live": best["live"] >= LIVE_MIN}


def check_pair(read, addr, player_cm, near=NEAR_CM):
    """The camera view at a cached address as {"yaw_deg", "pitch_deg", "dist_m"}, or None when it no longer fits."""
    p = read_pair(read, addr)
    if not p or not pair_ok(p[0], p[1], player_cm, near):
        return None
    eye, tgt = p
    y = yaw_deg(eye, tgt)
    if y is None:
        return None
    dx, dy, dz = tgt[0] - eye[0], tgt[1] - eye[1], tgt[2] - eye[2]
    return {"yaw_deg": round(y, 1), "pitch_deg": round(math.degrees(math.atan2(dy, math.hypot(dx, dz))), 1),
            "dist_m": round(math.dist(eye[:3], tgt[:3]) / 100, 2)}
