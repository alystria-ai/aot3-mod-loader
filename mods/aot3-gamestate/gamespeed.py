"""AOT3 Game State: the speed of the game world, 1.0 normal, lower in slow motion (a finisher, a part break, Focus Mode). Read only.

The game works the value out again every frame and its own GetWorldTimeScale (site speed.getscale of exe_sites.py) returns it:
    n = [root + 0x16628], entry = [root + 0x16638] + n * 16 - 16, counts while byte entry + 9 is not 0
    world = [[[[entry] + 0x10]] + 0x50], the speed is the float at world + 0x3e38
The site holds this whole way, so a game version that changed it switches the speed off. See analysis\\world-time-scale-aot3.md.

While the world stands still the value stays as it was, so then there is no speed (None): another state than the level itself on top of
the state stack (the pause menu, a dialogue, the title), or one of the game's stop flags (a load, a suspended game, bit 1: the talk pause
of AOT3 AI Companions). Flag 4 does not count, the code of the slow effects sets it.
"""
import math
import struct
import time

import memstate

HEAD_BYTES = memstate.STACK_COUNT_OFF + 8 - memstate.MASK_OFF     # the stop flags and the number of states, one read
STOP_FLAGS = 0x0F
LEVEL_BYTES = 0x18           # the number of levels and, 0x10 further, their list
WORLD_OFF, SCALE_OFF = 0x50, 0x3E38
SCALE_MAX = 10.0             # more than this is not a speed
SLOW_BELOW = 0.95            # slower than this is slow motion
FAST_S = 1.0                 # the way to the value is walked again this often, in between one small read says that nothing is slow
SAMPLE_S = 0.05              # wait_for looks this often (the shortest slow motion lasts about 0.1 s) ...
IDLE_S = 0.25                # ... and this often while there is no speed
WAIT_MAX_S = 25.0


def is_slow(scale):
    return scale is not None and scale < SLOW_BELOW


class SpeedReader:
    """Reads the speed through `read(addr, size) -> bytes or None`, with `base` the exe base address."""

    def __init__(self, read, base, clock=time.monotonic):
        self.mem, self.base, self.clock = read, base, clock
        self.at, self.walked = None, 0.0       # where the value was found last, and when

    def _q(self, addr):
        b = self.mem(addr, 8)
        p = struct.unpack("<Q", b)[0] if b and len(b) == 8 else 0
        return p if memstate._plausible_ptr(p) else None

    def _scale(self, addr):
        b = self.mem(addr, 4)
        v = struct.unpack("<f", b)[0] if b and len(b) == 4 else math.nan
        return float("%.4g" % v) if 0.0 <= v <= SCALE_MAX else None

    def read(self):
        """The speed now, or None when the world stands still or the value cannot be read. Eight small reads."""
        self.at, self.walked = None, self.clock()
        root = self._q(self.base + memstate.ROOT_PTR_RVA) if memstate.ROOT_PTR_RVA else None
        head = self.mem(root + memstate.MASK_OFF, HEAD_BYTES) if root else None
        level = self.mem(root + memstate.SCENES_OFF, LEVEL_BYTES) if root else None
        if not head or len(head) != HEAD_BYTES or not level or len(level) != LEVEL_BYTES:
            return None
        n, levels = struct.unpack_from("<Q", level)[0], struct.unpack_from("<Q", level, 0x10)[0]
        if struct.unpack_from("<I", head)[0] & STOP_FLAGS or struct.unpack_from("<Q", head, HEAD_BYTES - 8)[0] != 1:
            return None
        if not 0 < n <= memstate.STACK_MAX or not memstate._plausible_ptr(levels):
            return None
        entry = self.mem(levels + n * 16 - 16, 16)
        if not entry or len(entry) != 16 or not entry[9]:
            return None
        p = struct.unpack_from("<Q", entry)[0]
        for off in (0x10, 0, WORLD_OFF):
            p = self._q(p + off) if p else None
        if not p:
            return None
        self.at = p + SCALE_OFF
        return self._scale(self.at)

    def look(self):
        """read() for a caller that asks many times a second: one read of 4 bytes while nothing is slow. Whatever is not plain speed is
        read the whole way before it counts, the place may be one of a level that is gone."""
        if self.at and 0 <= self.clock() - self.walked < FAST_S:
            v = self._scale(self.at)
            if v is not None and not is_slow(v):
                return v
        return self.read()


def wait_for(reader_now, slow, wait_s, clock=time.monotonic, sleep=time.sleep):
    """Looks until the game is in slow motion (slow False: the caller knows it as normal) or out of it (slow True), wait_s at most. Returns
    (speed, lowest speed seen). reader_now: () -> the SpeedReader of the running game, or None. Nothing is read while nobody calls this."""
    end, low = clock() + min(max(0.0, wait_s), WAIT_MAX_S), None
    while True:
        r = reader_now()
        v = r.look() if r else None
        if v is not None:
            low = v if low is None else min(low, v)
        left = end - clock()
        if is_slow(v) != slow or left <= 0:
            return v, low
        sleep(min(left, SAMPLE_S if v is not None else IDLE_S))
