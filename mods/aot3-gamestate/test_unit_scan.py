"""Tests for the unit pool scan (aot_mem.find_vt_instances) and when Game State runs it again (aot3_gamestate.rescan). Why: live rounds L20 and L22.
No game: a fake process memory for the logic, and a child Python process with private memory for the real ReadProcessMemory."""
import os
import re
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

import aot3_gamestate as ag  # noqa: E402  (puts the helpers folder on sys.path)
import aot_mem  # noqa: E402
import memscan as ms  # noqa: E402

VT = 0x7FF612345678

_saved_resident = []


def setUpModule():
    """The fake processes of these tests have no working set: the scans read everything, as the resident filter does on a PC where
    Windows cannot answer (the filter itself is tested in ResidentScanTests with a fake answer)."""
    _saved_resident.append(aot_mem.RESIDENT_ONLY)
    aot_mem.RESIDENT_ONLY = False


def tearDownModule():
    aot_mem.RESIDENT_ONLY = _saved_resident.pop()


class FakeMemory:
    """A process with a few regions. read_into copies like ReadProcessMemory: a range that touches an unreadable page fails whole."""

    def __init__(self, regions, bad=()):
        self.regions, self.bad = regions, list(bad)    # regions: {base: bytearray}, bad: [(start, end)]
        self.reads = 0

    def listing(self, h, lo=0, hi=0x7FFFFFFFFFFF):
        out = []
        for b, m in sorted(self.regions.items()):
            base, end = max(b, lo), min(b + len(m), hi)
            if end > base:
                out.append((base, end - base))
        return out

    def read_into(self, h, addr, ptr, size):
        self.reads += 1
        if any(addr < e and addr + size > s for s, e in self.bad):
            return 0
        for b, m in self.regions.items():
            if b <= addr and addr + size <= b + len(m):
                import ctypes
                ctypes.memmove(ptr, bytes(m[addr - b: addr - b + size]), size)
                return size
        return 0

    def plant(self, addr, value=VT):
        for b, m in self.regions.items():
            if b <= addr < b + len(m):
                m[addr - b: addr - b + 8] = int(value).to_bytes(8, "little")
                return
        raise KeyError(addr)

    def patched(self):
        return mock.patch.multiple(ms, regions=self.listing, read_into=self.read_into)


class ScanLogicTests(unittest.TestCase):
    def test_finds_every_aligned_copy_across_regions_in_address_order(self):
        mem = FakeMemory({0x10000: bytearray(0x8000), 0x400000: bytearray(0x4000)})
        want = [0x10008, 0x11000, 0x17FF8, 0x400000, 0x403FF8]
        for a in reversed(want):
            mem.plant(a)
        with mem.patched():
            self.assertEqual(aot_mem.find_vt_instances(None, VT), want)

    def test_a_chunk_that_cannot_be_read_whole_is_read_again_in_pieces(self):
        """The old scan fell back to 1 MB pieces. A hole in the middle must cost only the pieces that touch it."""
        mb = 2**20
        mem = FakeMemory({0x10000000: bytearray(4 * mb)}, bad=[(0x10000000 + 2 * mb + 4096, 0x10000000 + 2 * mb + 8192)])
        mem.plant(0x10000000 + 8)                  # piece 0
        mem.plant(0x10000000 + 3 * mb + 16)        # piece 3
        mem.plant(0x10000000 + 2 * mb + 64)        # piece 2, which holds the hole: lost, as before
        with mem.patched():
            self.assertEqual(aot_mem.find_vt_instances(None, VT), [0x10000000 + 8, 0x10000000 + 3 * mb + 16])

    def test_a_failing_worker_raises_instead_of_returning_half_a_scan(self):
        mem = FakeMemory({0x10000: bytearray(0x4000)})
        with mem.patched(), mock.patch.object(ms, "read_into", side_effect=OSError("handle closed")):
            with self.assertRaises(OSError):
                aot_mem.find_vt_instances(None, VT)


CHILD = r'''
import os, sys, time
import numpy as np
keep = []
for i in range(int(sys.argv[1])):
    a = np.frombuffer(os.urandom(2**20), np.uint8)
    b = np.tile(a, int(sys.argv[2]))
    keep.append(b)
for block, i in ((keep[1], 1000), (keep[-1], 2000)):
    block.view(np.uint64)[i] = 0x7FF612345678
    print(block.ctypes.data + i * 8, flush=True)
time.sleep(120)
'''


# ReadProcessMemory of another process
@aot3_testguard.here
class RealProcessTests(unittest.TestCase):
    """A child process holds 8 blocks of 32 MB with two copies of the number."""

    @classmethod
    def setUpClass(cls):
        cls.proc = subprocess.Popen([sys.executable, "-c", CHILD, "8", "32"], stdout=subprocess.PIPE,
                                    creationflags=0x08000000)    # no console window
        cls.planted = {int(cls.proc.stdout.readline()) for _ in range(2)}
        cls.h = ms.k32.OpenProcess(0x0410, False, cls.proc.pid)

    @classmethod
    def tearDownClass(cls):
        ms.k32.CloseHandle(cls.h)
        cls.proc.kill()
        cls.proc.wait()

    def test_the_scan_finds_the_planted_copies(self):
        found = aot_mem.find_vt_instances(self.h, VT)     # the two planted ones, plus whatever else holds the number in that process
        self.assertLessEqual(self.planted, set(found))

    def test_regions_with_bounds_list_the_same_memory_as_the_whole_walk(self):
        whole = ms.regions(self.h)
        base, size = max(whole, key=lambda r: r[1])
        lo, hi = base + 5 * 2**20, base + 9 * 2**20
        self.assertEqual(ms.regions(self.h, lo, hi), [(lo, hi - lo)])
        self.assertEqual(ms.regions(self.h, 0, 0x1000), [])

    def test_read_into_reads_a_real_range_and_fails_on_an_unmapped_one(self):
        buf = np.empty(4096, np.uint8)
        reg = ms.regions(self.h)[0]
        self.assertEqual(ms.read_into(self.h, reg[0], buf.ctypes.data, 4096), 4096)
        self.assertEqual(bytes(buf), ms.read(self.h, reg[0], 4096))
        self.assertEqual(ms.read_into(self.h, 0x10, buf.ctypes.data, 4096), 0)
        # read ahead: the same bytes without another call, a piece nobody can read stays unread, an empty list ends it
        at = reg[0]
        pieces = [(at + 0x900, 64), (at, 0x600), (0x10, 8), (0x40, 8)]
        single = [ms.read(self.h, a, n) for a, n in pieces]
        ms.read_ahead(self.h, pieces)
        with mock.patch.object(ms, "k32") as asked:
            asked.ReadProcessMemory.return_value = 0
            self.assertEqual([ms.read(self.h, a, n) for a, n in pieces[:2]] + [ms.read(self.h, at + 0x10, 32)], single[:2] + [single[1][0x10:0x30]])
            self.assertIsNone(ms.read(self.h, at + 0x900, 4096))      # more than was read ahead: asked again
        self.assertEqual([ms.read(self.h, a, n) for a, n in pieces[2:]], [None, None])
        ms.read_ahead(self.h, ())
        self.assertEqual(ms.read(self.h, at, 0x600), single[1])


class RescanScheduleTests(unittest.TestCase):
    """A scan that found a different pool is checked again soon, a quiet one waits the usual 90 s."""

    def setUp(self):
        self.saved = dict(ag.units)
        self.addr_patch = mock.patch.multiple(ag.aot_mem, _exe_base=lambda h: 0x140000000, check_full_unit=lambda h, a, vt: True)
        self.addr_patch.start()
        self.pers = mock.patch.multiple(ag, restore_names=lambda a: 0, persist_names=lambda: False, log=lambda *a: None)
        self.pers.start()

    def tearDown(self):
        self.pers.stop()
        self.addr_patch.stop()
        ag.units.clear()
        ag.units.update(self.saved)

    def scan(self, found, before):
        ag.units.update(addrs=list(before), whole_due=None, refresh_due=0.0)
        with mock.patch.object(ag.aot_mem, "find_vt_instances", return_value=list(found)):
            ag.rescan(object(), 5)

    def whole_in(self):
        """Seconds until the whole scan that this scan asked for (None: no whole scan is due)."""
        due = ag.units["whole_due"]
        return None if due is None else due - time.time()

    def test_an_unchanged_pool_asks_for_no_whole_scan_at_all_only_a_near_look_later(self):
        """13 Dec 2026: the whole scan every 90 s (8.6 GB read, 2.8 GB more resident memory in the game) is gone. A quiet pool is looked at
        near where it stands every UNIT_REFRESH_S, a whole scan comes only with a loss, a loading card, a new pool or a stale one."""
        self.scan([0x1000, 0x2000], before=[0x1000, 0x2000])
        self.assertIsNone(ag.units["whole_due"])
        self.assertAlmostEqual(ag.units["refresh_due"] - time.time(), ag.UNIT_REFRESH_S, delta=0.5)
        self.assertFalse(hasattr(ag, "UNIT_RESCAN_S"))

    def test_a_request_for_a_whole_scan_that_came_in_while_a_scan_read_is_not_forgotten(self):
        ag.units.update(addrs=[0x1000, 0x2000], whole_due=None)
        t_now = time.time()

        def scan(*args, **kwargs):
            ag.units["whole_due"] = time.time()       # a loading card was seen while this scan was reading
            return [0x1000, 0x2000]

        with mock.patch.object(ag.aot_mem, "find_vt_instances", side_effect=scan):
            ag.rescan(object(), 5)
        self.assertIsNotNone(ag.units["whole_due"])
        self.assertGreaterEqual(ag.units["whole_due"], t_now)

    def test_an_empty_whole_scan_keeps_a_pool_published_while_it_was_reading(self):
        for mode in ("full", "quick"):
            with self.subTest(mode=mode):
                pool = [0x2000, 0x2600]
                ag.units.update(addrs=[], whole_due=None)

                def scan(*args, **kwargs):
                    with ag.lock:
                        ag.units.update(addrs=pool, whole_due=123.0)
                    return []

                with mock.patch.object(ag.aot_mem, "find_vt_instances", side_effect=scan):
                    self.assertFalse(ag.rescan(object(), 5, mode))
                self.assertEqual(ag.units["addrs"], pool)
                self.assertEqual(ag.units["whole_due"], 123.0)

    def test_a_whole_scan_that_read_the_old_place_does_not_replace_a_pool_another_scan_published(self):
        """The L23b race, the other half: a whole scan that started before the new pool was born and still sees the old pool (valid, the old
        place is readable) used to overwrite the new pool a near pass had published, so the new units were lost until the next scan."""
        old, new = [0x1000, 0x1600], [0x5000, 0x5600, 0x5C00]
        for mode in ("full", "quick"):
            with self.subTest(mode=mode):
                ag.units.update(addrs=list(old), whole_due=None)

                def scan(*args, **kwargs):
                    with ag.lock:
                        ag.units.update(addrs=list(new))      # a near pass found the new pool while this one was reading
                    return list(old)

                with mock.patch.object(ag.aot_mem, "find_vt_instances", side_effect=scan):
                    self.assertTrue(ag.rescan(object(), 5, mode))
                self.assertTrue(set(new) <= set(ag.units["addrs"]), "the new pool is still there")

    def test_the_memory_loop_rescans_on_the_confirm_time_not_90_seconds(self):
        self.scan([0x1000], before=[])
        ag.units["busy"] = False
        self.assertAlmostEqual(self.whole_in(), ag.UNIT_CONFIRM_S, delta=0.5)


class HintedScanTests(unittest.TestCase):
    """The scan reads where the pool stood last time first (hints), may stop when a whole pool is found (enough) and may read only the
    neighbourhood (near). Hints only change the order: a scan that runs to the end finds the same copies."""

    def setUp(self):
        mb = 2**20
        self.mb = mb
        # 6 chunks of 1 MB in three regions: A (2 MB), B (2 MB, the same size), C (1 MB), far apart
        self.mem = FakeMemory({0x10000000: bytearray(2 * mb), 0x50000000: bytearray(2 * mb), 0x90000000: bytearray(mb)})
        self.chunk = mock.patch.object(aot_mem, "SCAN_CHUNK", mb)
        self.chunk.start()
        self.patch = self.mem.patched()
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.chunk.stop()

    def read_order(self):
        order = []
        real = self.mem.read_into

        def spy(h, addr, ptr, size):
            order.append(addr)
            return real(h, addr, ptr, size)
        return order, mock.patch.object(ms, "read_into", spy)

    def test_the_chunk_with_the_hint_is_read_first_then_the_same_size_region_then_by_distance(self):
        mb = self.mb
        regs = self.mem.listing(None)
        jobs, skipped = aot_mem.plan_scan(regs, hints=[0x50000000 + mb + 16], hint_sizes=[2 * mb])
        self.assertEqual(skipped, 0)
        self.assertEqual(jobs[0], (0x50000000 + mb, mb), "the chunk that holds the hint")
        self.assertEqual(jobs[1], (0x50000000, mb), "its neighbour in the same region (same size class, distance 0 bytes)")
        self.assertEqual({jobs[2][0] & 0xF0000000, jobs[3][0] & 0xF0000000}, {0x10000000}, "the other region of the same size before C")
        self.assertEqual(jobs[-1], (0x90000000, mb))

    def test_enough_ends_the_scan_early_and_the_hinted_chunks_are_read_first(self):
        self.mem.plant(0x90000000 + 0x80)
        self.mem.plant(0x50000000 + self.mb + 0x40)
        self.mem.plant(0x10000000 + 0x40)       # a stale copy, not in the wanted set
        order, spy = self.read_order()
        stats = {}
        with spy:
            found = aot_mem.find_vt_instances(None, VT, workers=1, hints=[0x90000000 + 0x80, 0x50000000 + self.mb + 0x40],
                                              enough=lambda f: {0x90000000 + 0x80, 0x50000000 + self.mb + 0x40} <= set(f), stats=stats)
        self.assertEqual(sorted(order[:2]), [0x50000000 + self.mb, 0x90000000], "both hinted chunks before anything else")
        self.assertEqual(len(order), 2, "stopped after the two chunks that held the pool")
        self.assertEqual(found, [0x50000000 + self.mb + 0x40, 0x90000000 + 0x80])
        self.assertTrue(stats["early"])
        self.assertEqual((stats["chunks"], stats["planned_chunks"]), (2, 5))
        self.assertEqual(stats["bytes"], 2 * self.mb)


class FakeWorld:
    """What the memory loop sees: the unit pool as a dict address -> is the player, the identity answer per address and a process
    memory (FakeMemory) whose chunk reads take `read_s` each, so a whole scan takes a while and a near scan almost nothing."""

    def __init__(self, read_s=0.04):
        mb = 2**20
        self.units, self.names, self.read_s = {}, {}, read_s
        self.mem = FakeMemory({0x20000000: bytearray(4 * mb), 0x60000000: bytearray(4 * mb), 0x80000000: bytearray(4 * mb)})
        self.lock = threading.Lock()

    def read_into(self, h, addr, ptr, size):
        time.sleep(self.read_s)
        return self.mem.read_into(h, addr, ptr, size)

    def spawn(self, addrs, names):
        with self.lock:
            for i, a in enumerate(addrs):
                self.mem.plant(a)
                self.units[a] = (i == 0)
            self.names.update(names)

    def kill(self):
        with self.lock:
            for a in list(self.units):
                for b, m in self.mem.regions.items():
                    if b <= a < b + len(m):
                        m[a - b: a - b + 8] = bytes(8)
            self.units.clear()

    ticks = 0

    def unit_record(self, h, addr, size):
        """The whole record of a unit. Everybody here lives, so it is different at every look, also for somebody who stands still."""
        with self.lock:
            if addr not in self.units:
                return None
            self.ticks += 1
            return (b"%012d" % self.ticks * (size // 12 + 1))[:size]

    moving = False          # True: every unit walks, so the pool never looks the same twice (a live pool). False: a pool that stands still

    def check(self, h, addr, vt):
        with self.lock:
            if addr not in self.units:
                return None
            import numpy as _np
            return _np.array([1000.0 + addr % 0x1000 + (time.time() * 7.0 if self.moving else 0.0), 0.0, 2000.0]), (1.0, 0.0), self.units[addr]


class FakeReader:
    """The game's identity answer: names only for units whose actor exists (the old pool keeps "empty slot")."""

    def __init__(self, world):
        self.world = world
        self.status = {"level": True, "units": 0, "identified": 0, "rejected": {}, "unknown_ids": []}

    def read(self, units_in):
        out = {a: {"name": self.world.names[a], "cast": None, "kind": "person", "label": "x", "player": False}
               for a, _p, _me in units_in if a in self.world.names}
        self.status.update(units=len(units_in), identified=len(out), rejected={"empty slot": len(units_in) - len(out)} if len(out) < len(units_in) else {})
        return out


class LoopCase(unittest.TestCase):
    """The memory loop in a thread over a fake process: a pool dies (a load), a new one is born near where the old one stood while a whole
    scan is in flight. Before this change the names waited for the next whole scan after the births, now the near scan of the next pass
    finds it, and the reload clock and the scan lines say where the time went."""

    SCAN_S = 0.04

    def setUp(self):
        self.world = FakeWorld(self.SCAN_S)
        self.lines = []
        self.saved_units, self.saved_S = dict(ag.units), dict(ag.S)
        ag.units.clear()
        ag.units.update(addrs=[], vt=None, pid=None, whole_due=None, refresh_due=0.0, hint=[], hint_n=0, hint_sizes=[])
        self.stop = False
        ag.reload_clock.__init__()
        ag.scan_log.update(empty=0, at=0.0)
        rep = type("Rep", (), {"build": "ok", "retry": False, "live": None})()

        def fake_pid():
            if self.stop:
                raise SystemExit
            return 4242

        def fake_start(h, p, first=True):
            ag.game_ids.update(reader=FakeReader(self.world), by_unit={})
            return True, None, rep

        self.patches = [
            mock.patch.object(ag, "game_pid", fake_pid),
            mock.patch.object(ag.ms, "open_game", lambda: object()),
            mock.patch.object(ag, "start_game", fake_start),
            mock.patch.object(ag.aot_mem, "_exe_base", lambda h: VT - ag.aot_mem.FULL_UNIT_VT_RVA),
            mock.patch.object(ag.aot_mem, "check_full_unit", self.world.check),
            mock.patch.multiple(ms, regions=self.world.mem.listing, read_into=self.world.read_into),
            mock.patch.object(ag.ms, "read", lambda h, a, n: self.world.unit_record(h, a, n)),
            mock.patch.object(aot_mem, "SCAN_CHUNK", 2**20),
            mock.patch.object(ag, "log", lambda m: self.lines.append((time.time(), m))),
            mock.patch.object(ag.talk, "game_gone", lambda: None),
        ]
        for p in self.patches:
            p.start()
        self.thread = threading.Thread(target=ag.memory_loop, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.stop = True
        ag.units_wake.set()
        self.thread.join(5)
        for p in reversed(self.patches):
            p.stop()
        with ag.lock:
            ag.S.clear()
            ag.S.update(self.saved_S)
        ag.units.clear()
        ag.units.update(self.saved_units)
        ag.game_ids.update(reader=None, by_unit={})

    def wait(self, cond, limit=8.0):
        t = time.time()
        while time.time() - t < limit:
            if cond():
                return time.time() - t
            time.sleep(0.01)
        self.fail("timed out")

    def named_count(self):
        with ag.lock:
            return sum(1 for c in ag.S["characters"] if c.get("name"))

    def pool(self, base):
        return [base + 0x600 * i for i in range(4)]


class MemoryLoopReloadTests(LoopCase):
    """A pool dies (a load) and a new one is born near where the old one stood: the near pass finds it, the clock and the lines say how long."""

    def test_every_scan_that_found_units_is_timed_and_the_reload_line_splits_scan_from_waiting(self):
        old = self.pool(0x60001000)
        self.world.spawn(old, {a: "Soldier" for a in old[1:]})
        self.wait(lambda: self.named_count() == 3)
        self.world.kill()
        self.wait(lambda: not ag.units["addrs"])
        ag.reload_clock.screen(time.time(), "unknown")
        new = self.pool(0x60080000)
        self.world.spawn(new, {a: "New" for a in new[1:]})
        self.wait(lambda: self.named_count() == 3, 4.0)
        ag.reload_clock.screen(time.time(), "gameplay")
        time.sleep(0.3)
        text = "\n".join(m for _, m in self.lines)
        scans = [m for _, m in self.lines if m.startswith("unit scan")]
        self.assertTrue(scans, text)
        self.assertRegex(scans[-1], r"unit scan \w+: start \d\d:\d\d:\d\d\.\d{3} end \d\d:\d\d:\d\d\.\d{3}, \d+ ms \(region listing [\d.?]+ ms, (?:fresh|cached)\), 4 units \(was \d+\), \d+ regions, \d+ of \d+ chunks, [\d.]+ MB read")
        done = [m for _, m in self.lines if m.startswith("names back")]
        self.assertTrue(any("units found at" in m and "first names at" in m and "ms from the units to the names" in m for m in done), text)


class NoPlayerRecoveryTests(LoopCase):
    """L62 (19 Dec 2026): after repeated hub reloads the pool Game State held was alive and its units were named, but the player unit of the
    new level lived somewhere else, so "player" stayed empty for minutes. No loss trigger fires for a pool that is whole, the near look adds
    only units within 32 MB, and the stale watch is blind without a player. The no player watch asks for a whole scan."""

    def setUp(self):
        self.saved_steps = ag.no_player.steps
        ag.no_player.steps = (0.3, 0.3)
        ag.no_player.reset()
        super().setUp()

    def tearDown(self):
        super().tearDown()
        ag.no_player.steps = self.saved_steps
        ag.no_player.reset()

    def plant_player(self, addr, name=None):
        with self.world.lock:
            self.world.mem.plant(addr)
            self.world.units[addr] = True
            if name:
                self.world.names[addr] = name

    def settle(self):
        """The pool is found (the whole scans that follow are the watch's own, or none)."""
        self.wait(lambda: len(ag.units["addrs"]) == 3, 6.0)
        time.sleep(0.3)

    def player_now(self):
        with ag.lock:
            return dict(ag.S["player"])

    def test_a_live_pool_without_the_player_finds_it_far_away_by_a_whole_scan(self):
        pool = self.pool(0x60001000)[:3]
        with self.world.lock:
            for a in pool:
                self.world.mem.plant(a)
                self.world.units[a] = False          # alive and named, but none of them is the player
                self.world.names[a] = "Soldier"
        self.settle()
        self.assertEqual(self.player_now(), {})
        far = 0x80001000                             # 512 MB away: no near look reaches it
        self.plant_player(far)
        self.wait(lambda: far in ag.units["addrs"], 6.0)
        self.wait(lambda: self.player_now().get("pos"), 3.0)
        self.assertTrue(any("has no player" in m for _, m in self.lines), "\n".join(m for _, m in self.lines))


class NoPlayerWatchTests(unittest.TestCase):
    def test_a_missing_player_asks_at_every_step_and_a_found_player_resets_it(self):
        w = ag.StaleWatch((6.0, 20.0))
        self.assertFalse(w.update("no player", 100.0))
        self.assertFalse(w.update("no player", 105.0))
        self.assertTrue(w.update("no player", 106.0))
        self.assertFalse(w.update("no player", 125.0))
        self.assertTrue(w.update("no player", 126.0))
        self.assertFalse(w.update(None, 127.0))      # the player is back
        self.assertFalse(w.update("no player", 128.0))
        self.assertTrue(w.update("no player", 134.0))


class WiderHintsTests(unittest.TestCase):
    """Live round L23: the near scan (32 MB) found the pool in 1 of 6 loads, the pool came back 0, 0, 43.7, 473 and 510 MB away. Older spots,
    a wider window, a capped scan, a listing kept between passes."""

    def setUp(self):
        mb = 2**20
        self.mb = mb
        self.mem = FakeMemory({0x10000000: bytearray(8 * mb), 0x50000000: bytearray(8 * mb), 0x90000000: bytearray(8 * mb)})
        self.patch = self.mem.patched()
        self.patch.start()
        self.chunk = mock.patch.object(aot_mem, "SCAN_CHUNK", mb)
        self.chunk.start()

    def tearDown(self):
        self.chunk.stop()
        self.patch.stop()

    def test_extra_hints_have_their_own_smaller_reach(self):
        mb = self.mb
        regs = self.mem.listing(None)
        jobs, skipped = aot_mem.plan_scan(regs, hints=[0x50000000 + 4 * mb], near=2 * mb, extra_hints=[0x90000000 + 6 * mb], extra_near=mb)
        starts = sorted(a for a, _ in jobs)
        self.assertIn(0x50000000 + 4 * mb, starts)
        self.assertIn(0x90000000 + 6 * mb, starts)
        self.assertNotIn(0x90000000, starts, "beyond the reach of the extra spot")
        self.assertNotIn(0x10000000, starts)
        self.assertLessEqual(len(starts), 9)
        self.assertGreater(skipped, 10)

    def test_a_near_scan_finds_a_pool_that_came_back_to_an_older_spot(self):
        self.mem.plant(0x90000000 + 6 * self.mb + 0x40)
        found = aot_mem.find_vt_instances(None, VT, hints=[0x50000000], near=2 * self.mb, extra_hints=[0x90000000 + 6 * self.mb],
                                          extra_near=self.mb)
        self.assertEqual(found, [0x90000000 + 6 * self.mb + 0x40])

    def test_a_capped_plan_ends_after_the_cap_nearest_chunks_first(self):
        mb = self.mb
        jobs, skipped = aot_mem.plan_scan(self.mem.listing(None), hints=[0x90000000 + 3 * mb], cap_bytes=5 * mb)
        self.assertEqual(len(jobs), 5)
        self.assertEqual(jobs[0], (0x90000000 + 3 * mb, mb))
        self.assertEqual(skipped, 24 - 5)
        self.assertTrue(all(0x90000000 <= a < 0xA0000000 for a, _ in jobs), "the same region (tier 1) and nearest first")

    def test_the_region_listing_is_kept_between_passes_when_asked_and_a_whole_scan_lists_anew(self):
        calls = []
        real = self.mem.listing

        def counting(h, lo=0, hi=0x7FFFFFFFFFFF):
            calls.append((lo, hi))
            return real(h, lo, hi)
        cache = {}
        with mock.patch.object(ms, "regions", counting):
            s1, s2, s3 = {}, {}, {}
            aot_mem.find_vt_instances(None, VT, hints=[0x50000000], cap_bytes=3 * self.mb, cache=cache, cache_age=5.0, stats=s1)
            aot_mem.find_vt_instances(None, VT, hints=[0x50000000], cap_bytes=3 * self.mb, cache=cache, cache_age=5.0, stats=s2)
            self.assertEqual((s1["listing"], s2["listing"]), ("fresh", "cached"))
            self.assertEqual(len(calls), 1)
            aot_mem.find_vt_instances(None, VT, cache=cache, cache_age=0.0, stats=s3)       # a whole scan: age 0 means list anew
            self.assertEqual((s3["listing"], len(calls)), ("fresh", 2))
            cache["full"] = (cache["full"][0] - 10.0, cache["full"][1])                       # an old listing is not used
            s4 = {}
            aot_mem.find_vt_instances(None, VT, cache=cache, cache_age=5.0, stats=s4)
            self.assertEqual((s4["listing"], len(calls)), ("fresh", 3))

    def test_the_near_listing_is_kept_only_for_the_same_windows(self):
        calls = []
        real = self.mem.listing

        def counting(h, lo=0, hi=0x7FFFFFFFFFFF):
            calls.append(lo)
            return real(h, lo, hi)
        cache = {}
        with mock.patch.object(ms, "regions", counting):
            for hint, n in ((0x50000000, 1), (0x50000000, 1), (0x90000000, 2)):
                aot_mem.find_vt_instances(None, VT, hints=[hint], near=self.mb, cache=cache, cache_age=5.0)
                self.assertEqual(len(calls), n)


class SpotBase(unittest.TestCase):
    """A fake world and the helpers (pool, born, die) for the tests of Game State's rescan."""

    def setUp(self):
        self.world = FakeWorld(0.0)
        self.lines = []
        self.saved = dict(ag.units)
        ag.units.clear()
        ag.units.update(addrs=[], vt=None, pid=None, whole_due=None, refresh_due=0.0, hint=[], hint_n=0, hint_sizes=[], spots=[])
        ag.scan_cache.clear()
        ag.perf["scans"].clear()
        ag.reload_clock.__init__()
        ag.scan_log.update(empty=0, at=0.0, capped=0)
        self.patches = [
            mock.patch.object(ag.aot_mem, "_exe_base", lambda h: VT - ag.aot_mem.FULL_UNIT_VT_RVA),
            mock.patch.object(ag.aot_mem, "check_full_unit", self.world.check),
            mock.patch.multiple(ms, regions=self.world.mem.listing, read_into=self.world.read_into),
            mock.patch.object(aot_mem, "SCAN_CHUNK", 2**20),
            mock.patch.object(ag, "log", lambda m: self.lines.append(m)),
            mock.patch.object(ag, "restore_names", lambda a: 0),
            mock.patch.object(ag, "persist_names", lambda: False),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        ag.units.clear()
        ag.units.update(self.saved)
        ag.scan_cache.clear()

    def pool(self, base, n=4):
        return [base + 0x600 * i for i in range(n)]

    def born(self, base, n=4):
        self.world.spawn(self.pool(base, n), {})
        return self.pool(base, n)

    def die(self):
        self.world.kill()
        ag.units.update(addrs=[])


class SpotAndRescanTests(SpotBase):
    """The spots of the last four pools, the capped and near modes of Game State's rescan, and the mark of the units found."""

    def test_the_last_four_spots_are_kept_newest_first_and_the_same_place_moves_to_the_front(self):
        spots = []
        for base in (0x20000000, 0x60000000, 0x80000000):
            spots = ag.remember_spot(spots, self.pool(base))
        self.assertEqual([min(x) for x in spots], [0x80000000, 0x60000000, 0x20000000])
        spots = ag.remember_spot(spots, self.pool(0x20000000 + 0x1000))          # the first place again: it moves to the front, no copy
        self.assertEqual([min(x) for x in spots], [0x20001000, 0x80000000, 0x60000000])
        for base in (0x30000000, 0x40000000, 0x50000000):
            spots = ag.remember_spot(spots, self.pool(base))
        self.assertEqual([min(x) for x in spots], [0x50000000, 0x40000000, 0x30000000, 0x20001000])
        self.assertEqual(len(spots), ag.POOL_SPOTS)

    def test_a_pool_that_returns_to_an_older_spot_is_found_by_the_near_pass(self):
        first = self.born(0x20001000)
        ag.rescan(object(), 7, "full")
        self.die()
        second = self.born(0x80003000)         # far away: the spot of the first pool is only remembered
        ag.rescan(object(), 7, "full")
        self.assertEqual(len(ag.units["spots"]), 2)
        self.die()
        third = self.born(0x20001000)          # back to the first spot, 1.5 GB from the newest
        self.assertTrue(ag.rescan(object(), 7, "near"))
        self.assertEqual(sorted(ag.units["addrs"]), sorted(third))

    def test_a_capped_pass_takes_a_pool_in_its_reach_and_counts_the_misses_for_the_log(self):
        pool = self.born(0x60001000)
        ag.rescan(object(), 7, "full")
        self.die()
        self.assertFalse(ag.rescan(object(), 7, "cap"))
        self.assertFalse(ag.rescan(object(), 7, "cap"))
        self.assertEqual(ag.scan_log["capped"], 2)
        self.assertEqual(ag.units["addrs"], [])
        moved = self.born(0x80002000)
        self.assertTrue(ag.rescan(object(), 7, "cap"))
        self.assertEqual(sorted(ag.units["addrs"]), sorted(moved))
        line = [l for l in self.lines if l.startswith("unit scan cap")][-1]
        self.assertIn("2 capped passes without a pool", line)
        self.assertIn("the whole scan follows in 4 s", line)
        self.assertAlmostEqual(ag.units["whole_due"] - time.time(), ag.UNIT_CONFIRM_S, delta=0.5)

    def test_a_cached_listing_is_dropped_when_a_read_of_it_fails(self):
        self.born(0x60001000)
        ag.rescan(object(), 7, "full")
        self.die()
        ag.rescan(object(), 7, "cap")
        self.assertIn("full", ag.scan_cache)
        self.world.mem.bad.append((0x60000000, 0x60000000 + 4096))
        ag.rescan(object(), 7, "cap")
        self.assertEqual(ag.scan_cache, {})

    def test_only_a_scan_that_brings_a_different_pool_marks_the_units_found(self):
        """L23: a 90 s or confirm scan re-reading the old pool during a load was marked as the units found: 30642 ms from the units to the names."""
        self.born(0x60001000)
        ag.reload_clock.arm(100.0, "player gone")
        ag.rescan(object(), 7, "full")              # nothing was known before: this is the pool
        self.assertIn("units", ag.reload_clock.t)
        ag.reload_clock.t.pop("units")
        ag.rescan(object(), 7, "full")              # the same pool again (a confirm or the 90 s scan)
        self.assertNotIn("units", ag.reload_clock.t)
        self.die()
        ag.units.update(addrs=[0x60001000])          # the old addresses are still on the list while the load runs
        self.born(0x60001000 + 0x40000)
        ag.rescan(object(), 7, "full")
        self.assertIn("units", ag.reload_clock.t)


class LoadScheduleTests(LoopCase):
    """No back off while a load is going on (L23: a 2 s wait after each empty whole scan), and capped passes between the whole ones."""

    def test_while_a_load_runs_the_empty_pool_is_scanned_without_long_waits_even_after_a_long_stretch(self):
        old = self.pool(0x60001000)
        self.world.spawn(old, {a: "Soldier" for a in old[1:]})
        self.wait(lambda: self.named_count() == 3)
        starts = []
        real = ag.start_scan

        def spy(h, pid, mode):
            ok = real(h, pid, mode)
            if ok:
                starts.append((time.time(), mode))
            return ok
        with mock.patch.object(ag, "start_scan", spy):
            self.world.kill()
            self.wait(lambda: not ag.units["addrs"])
            ag.units["empty_since"] = time.time() - 30.0     # the load has lasted 30 s: the old table asked a 2 s pause here
            time.sleep(2.5)
        modes = [m for _, m in starts]
        self.assertIn("cap", modes)
        self.assertGreaterEqual(len(starts), 4, starts)
        gaps = [b[0] - a[0] for a, b in zip(starts, starts[1:])]
        self.assertLess(max(gaps), 1.2, gaps)

    def test_the_second_pool_of_a_game_process_forgets_nothing_the_first_spot_stays(self):
        old = self.pool(0x60001000)
        self.world.spawn(old, {a: "Soldier" for a in old[1:]})
        self.wait(lambda: self.named_count() == 3)
        self.world.kill()
        self.wait(lambda: not ag.units["addrs"])
        self.world.spawn(self.pool(0x80002000), {})
        self.wait(lambda: len(ag.units["addrs"]) == 4)
        self.assertEqual(len(ag.units["spots"]), 2)
        self.assertEqual(min(ag.units["spots"][0]), 0x80002000)


# ---------------------------------------------------------------- no whole scan on a timer, resident reads, priority (13 Dec 2026)
# A player with only Game State, Hotkeys and Events saw a performance hit. The whole game memory scan every 90 s read 8.6 GB (150 to 270
# percent of a core, 2.8 GB more resident memory in the game), the load bursts used 6 threads (up to 711 percent). Now a quiet pool is looked
# at near where it stands, a whole scan runs only for a loss, a loading card, a new pool or a stale one, with 2 threads at below normal
# priority, and only resident pages are read.
class ScheduleLoopTests(LoopCase):
    """The memory loop over a fake process, with the times shortened."""

    def setUp(self):
        super().setUp()
        ag.perf["scans"].clear()
        ag.stale.reset()
        self.extra = [mock.patch.object(ag, "UNIT_REFRESH_S", 0.15), mock.patch.object(ag, "UNIT_REFRESH_AGAIN_S", 0.1),
                      mock.patch.object(ag, "UNIT_CONFIRM_S", 0.1), mock.patch.object(ag, "NEAR_LIST_AGE_S", 0.0)]
        for p in self.extra:
            p.start()
        self.world.moving = True

    def tearDown(self):
        for p in reversed(self.extra):
            p.stop()
        super().tearDown()

    def whole_scans(self):
        c = ag.perf["scans"]
        return c["full"] + c["quick"]

    def settle(self, base=0x60001000):
        """A pool is found and its confirming whole scan has run: from here only the quiet schedule applies."""
        old = self.pool(base)
        self.world.spawn(old, {a: "Soldier %d" % i for i, a in enumerate(old[1:], 1)})
        self.wait(lambda: self.named_count() == 3)
        self.wait(lambda: self.whole_scans() >= 1 and not ag.units.get("busy") and ag.units["whole_due"] is None, 5.0)
        return old

    def test_a_unit_that_was_added_to_the_pool_is_found_by_the_near_look(self):
        old = self.settle()
        before = self.whole_scans()
        extra = [old[-1] + 0x600, old[-1] + 0xC00]
        self.world.spawn(extra, {a: "New soldier" for a in extra})
        self.world.units[extra[0]] = False
        self.world.units[extra[1]] = False
        self.wait(lambda: len(ag.units["addrs"]) == 6, 4.0)
        self.assertEqual(self.whole_scans(), before, "found by the near look, no whole scan")
        self.assertEqual(sorted(ag.units["addrs"]), sorted(old + extra))
        self.wait(lambda: self.named_count() == 5, 3.0)
        self.assertTrue(any("unit refresh near: 2 units added" in m for _, m in self.lines), [m for _, m in self.lines][-6:])

    def test_a_unit_that_leaves_is_dropped_and_costs_no_whole_scan(self):
        """A soldier dies or despawns: in a battle that happens all the time. The old loop started a whole scan (8.6 GB) for each one,
        and another to confirm it."""
        old = self.settle()
        before, refresh = self.whole_scans(), ag.perf["scans"]["refresh"]
        with self.world.lock:
            del self.world.units[old[1]]
        self.wait(lambda: len(ag.units["addrs"]) == 3, 3.0)
        self.wait(lambda: ag.perf["scans"]["refresh"] > refresh, 3.0)       # the near look comes soon after
        self.assertEqual(self.whole_scans(), before)
        self.assertNotIn(old[1], ag.units["addrs"])

    def test_half_of_the_pool_gone_asks_for_a_whole_scan_at_once(self):
        old = self.settle()
        before = self.whole_scans()
        with self.world.lock:
            for a in old[1:3]:
                del self.world.units[a]
        self.wait(lambda: self.whole_scans() > before, 3.0)

    def test_a_pool_that_does_not_move_for_the_stale_time_gets_one_whole_scan_then_waits_longer(self):
        self.settle()
        self.world.moving = False
        with mock.patch.object(ag, "stale", ag.StaleWatch(steps=(0.4, 0.8))):
            before = self.whole_scans()
            self.wait(lambda: self.whole_scans() > before, 3.0)
            first = self.whole_scans()
            time.sleep(0.5)       # the second step is 0.8 s: not yet
            self.assertEqual(self.whole_scans(), first)
            self.wait(lambda: self.whole_scans() > first, 3.0)
        self.assertTrue(any("did not change for 0 s" in m or "did not change for 1 s" in m for _, m in self.lines), [m for _, m in self.lines][-8:])


class StaleWatchTests(unittest.TestCase):
    def test_nothing_happens_until_the_first_step_and_a_change_starts_over(self):
        w = ag.StaleWatch(steps=(120.0, 300.0))
        self.assertFalse(w.update("a", 0.0))
        self.assertFalse(w.update("a", 119.0))
        self.assertTrue(w.update("a", 120.0))
        self.assertFalse(w.update("a", 130.0), "the same state is not asked about again at once")
        self.assertFalse(w.update("b", 140.0))          # something moved
        self.assertFalse(w.update("b", 259.0))
        self.assertTrue(w.update("b", 260.0), "back to the first step")

    def test_each_scan_for_the_same_still_state_waits_longer_up_to_the_last_step(self):
        w = ag.StaleWatch(steps=(10.0, 20.0, 40.0))
        t, fired = 0.0, []
        w.update("s", t)
        while t < 200.0:
            t += 1.0
            if w.update("s", t):
                fired.append(t)
        self.assertEqual(fired, [10.0, 30.0, 70.0, 110.0, 150.0, 190.0])

    def test_the_signature_changes_with_any_unit_that_moves_or_turns(self):
        me = (np.array([1.0, 2.0, 3.0]), (1.0, 0.0), True)
        a = [(0x10, (np.array([5.0, 5.0, 5.0]), (0.0, 1.0), False))]
        sig = ag.pool_signature(0x20, me, a)
        self.assertEqual(sig, ag.pool_signature(0x20, me, [(0x10, (np.array([5.0, 5.0, 5.0]), (0.0, 1.0), False))]))
        self.assertNotEqual(sig, ag.pool_signature(0x20, me, [(0x10, (np.array([5.0, 5.0, 5.5]), (0.0, 1.0), False))]))
        self.assertNotEqual(sig, ag.pool_signature(0x20, me, [(0x10, (np.array([5.0, 5.0, 5.0]), (1.0, 0.0), False))]))
        self.assertIsNone(ag.pool_signature(None, None, a))


class RefreshUnitsTests(SpotBase):
    """refresh_units on the fake world of SpotAndRescanTests."""

    def test_it_adds_the_units_near_the_pool_and_keeps_the_ones_it_has(self):
        pool = self.born(0x60001000, 3)
        ag.rescan(object(), 7, "full")
        before = list(ag.units["addrs"])
        self.assertEqual(sorted(before), sorted(pool))
        extra = self.pool(0x60001000, 5)[3:]
        self.world.spawn(extra, {})
        self.assertTrue(ag.refresh_units(object(), 7))
        self.assertEqual(sorted(ag.units["addrs"]), sorted(before + extra))
        self.assertEqual(ag.units["hint_n"], 5)
        self.assertEqual(ag.perf["scans"]["refresh"], 1)
        self.assertAlmostEqual(ag.units["refresh_due"] - time.time(), ag.UNIT_REFRESH_AGAIN_S, delta=0.5)

    def test_nothing_new_nothing_changes_and_the_next_look_is_a_full_period_away(self):
        self.born(0x60001000)
        ag.rescan(object(), 7, "full")
        before = list(ag.units["addrs"])
        self.assertFalse(ag.refresh_units(object(), 7))
        self.assertEqual(ag.units["addrs"], before)
        self.assertAlmostEqual(ag.units["refresh_due"] - time.time(), ag.UNIT_REFRESH_S, delta=0.5)


class ScanCostCapTests(SpotBase):
    def test_every_scan_is_counted_for_the_status(self):
        self.born(0x60001000)
        ag.rescan(object(), 7, "full")
        ag.rescan(object(), 7, "full")
        self.assertEqual(ag.perf["scans"]["full"], 2)
        last = ag.perf["last_scan"]
        self.assertEqual(last["mode"], "full")
        self.assertGreater(ag.perf["scan_mb"], 0.0)
        self.assertIn("mb", last)


class ResidentScanTests(unittest.TestCase):
    """Reading only the pages that are in the game's working set (memscan.resident_runs): a read of any other page would page it back in."""

    PAGE = 4096

    def setUp(self):
        aot_mem._resident_state["broken"] = False
        self.reads = []
        self.mem = FakeMemory({0x10000: bytearray(0x10000)})
        real = self.mem.read_into

        def logged(h, addr, ptr, size):
            self.reads.append((addr, size))
            return real(h, addr, ptr, size)

        self.patch = mock.patch.multiple(ms, regions=self.mem.listing, read_into=logged)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(lambda: aot_mem._resident_state.update(broken=False))
        for a in (0x10008, 0x13008, 0x15010):
            self.mem.plant(a)

    def runs(self, h, addr, size):
        # pages 0 to 2 and 4 to 5 of the 16 pages are resident, page 3 and 6 to 15 are not
        return [(0, 3 * self.PAGE), (4 * self.PAGE, 2 * self.PAGE)]

    def test_a_page_that_is_not_resident_is_not_read_and_its_bytes_are_counted(self):
        stats = {}
        with mock.patch.object(ms, "resident_runs", self.runs):
            found = aot_mem.find_vt_instances(None, VT, stats=stats, resident=True)
        self.assertEqual(found, [0x10008, 0x15010], "the copy on the page that is not resident is not read")
        self.assertEqual(self.reads, [(0x10000, 3 * self.PAGE), (0x14000, 2 * self.PAGE)])
        self.assertEqual(stats["bytes"], 5 * self.PAGE)
        self.assertEqual(stats["skipped_bytes"], 0x10000 - 5 * self.PAGE)
        self.assertGreaterEqual(stats["ws_ms"], 0.0)

    def test_the_module_switch_decides_when_the_caller_does_not(self):
        with mock.patch.object(ms, "resident_runs", self.runs), mock.patch.object(aot_mem, "RESIDENT_ONLY", False):
            self.assertEqual(len(aot_mem.find_vt_instances(None, VT)), 3)
        with mock.patch.object(ms, "resident_runs", self.runs), mock.patch.object(aot_mem, "RESIDENT_ONLY", True):
            self.assertEqual(len(aot_mem.find_vt_instances(None, VT)), 2)

    def test_when_windows_cannot_say_the_scan_reads_everything_and_stops_asking(self):
        asked = []

        def cannot(h, addr, size):
            asked.append(addr)
            return None

        with mock.patch.object(ms, "resident_runs", cannot):
            self.assertEqual(len(aot_mem.find_vt_instances(None, VT, resident=True)), 3)
            first = len(asked)
            self.assertEqual(len(aot_mem.find_vt_instances(None, VT, resident=True)), 3)
        self.assertEqual(first, 1)
        self.assertEqual(len(asked), 1, "asked again after it failed once")
        self.assertTrue(aot_mem._resident_state["broken"])

    def test_the_camera_scan_reads_only_the_runs_too(self):
        import aot_cam
        reads = []

        def read(addr, size):
            reads.append((addr, size))
            return bytes(size)

        stats = {}
        aot_cam.scan(read, [(0x10000, 0x10000)], (0.0, 0.0, 100000.0), runs=lambda a, n: [(0, 0x2000), (0x8000, 0x1000)], stats=stats)
        self.assertEqual(reads, [(0x10000, 0x2000), (0x18000, 0x1000)])
        self.assertEqual((stats["bytes"], stats["skipped_bytes"]), (0x3000, 0x10000 - 0x3000))
        reads.clear()
        aot_cam.scan(read, [(0x10000, 0x10000)], (0.0, 0.0, 100000.0), runs=lambda a, n: None)
        self.assertEqual(reads, [(0x10000, 0x10000)])


# Windows working set
@aot3_testguard.here
class RealWorkingSetTests(unittest.TestCase):
    """memscan.resident_runs against Windows itself: memory of this process that was never touched is not resident."""

    def test_untouched_pages_are_not_resident_and_touched_ones_are(self):
        import ctypes
        import ctypes.wintypes as wt
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.VirtualAlloc.restype = ctypes.c_void_p
        k.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD]
        k.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD]
        k.GetCurrentProcess.restype = wt.HANDLE
        size = 8 * 2**20
        base = k.VirtualAlloc(None, size, 0x3000, 0x04)     # MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE
        self.assertTrue(base)
        self.addCleanup(k.VirtualFree, base, 0, 0x8000)
        ctypes.memset(base, 1, 2 * 2**20)                   # the first quarter is touched
        runs = ms.resident_runs(k.GetCurrentProcess(), base, size)
        self.assertIsNotNone(runs)
        resident = sum(n for _, n in runs)
        self.assertGreaterEqual(resident, 2 * 2**20)
        self.assertLess(resident, 3 * 2**20, "pages that nobody touched are not in the working set")
        self.assertEqual(runs[0][0], 0)
        # a range that starts inside a page: the runs are cut to the range
        mid = ms.resident_runs(k.GetCurrentProcess(), base + 100, 1000)
        self.assertEqual(mid, [(0, 1000)])

    def test_a_bad_handle_gives_none_so_the_caller_reads_everything(self):
        self.assertIsNone(ms.resident_runs(object(), 0x10000, 4096))
        self.assertIsNone(ms.resident_runs(ctypes_null_handle(), 0x10000, 4096))


def ctypes_null_handle():
    import ctypes
    return ctypes.c_void_p(0)


# Windows thread priority
@aot3_testguard.here
class ThreadPriorityTests(unittest.TestCase):
    def run_in_thread(self, fn):
        out = []
        t = threading.Thread(target=lambda: out.append(fn()))
        t.start()
        t.join(10)
        return out[0]

    def test_a_thread_can_be_put_below_normal_and_back(self):
        def work():
            before = ms.set_thread_priority(ms.THREAD_BELOW_NORMAL)
            now = ms.set_thread_priority(ms.THREAD_BELOW_NORMAL)
            ms.set_thread_priority(before)
            return before, now, ms.set_thread_priority(before)

        before, now, back = self.run_in_thread(work)
        self.assertEqual((before, now, back), (0, -1, 0))

    def test_the_scan_threads_keep_the_level_of_the_other_threads_since_gs_busy_stall(self):
        """A scan thread below the others held the GIL while a busy PC kept it off the CPU, and /state stalled 2 to 4 s (test_state_publish.py)."""
        self.assertEqual(aot_mem.SCAN_THREAD_LEVEL, 0)

    def test_the_scan_can_run_below_normal_and_gives_the_callers_thread_back_as_it_was(self):
        mem = FakeMemory({0x10000: bytearray(0x4000)})
        mem.plant(0x10010)
        seen = []
        real = ms.set_thread_priority

        def spy(level):
            seen.append((threading.current_thread().name, level))
            return real(level)

        def work():
            with mock.patch.multiple(ms, regions=mem.listing, read_into=mem.read_into), mock.patch.object(ms, "set_thread_priority", spy), \
                    mock.patch.object(aot_mem, "RESIDENT_ONLY", False), mock.patch.object(aot_mem, "SCAN_THREAD_LEVEL", ms.THREAD_BELOW_NORMAL):
                found = aot_mem.find_vt_instances(None, VT, workers=2)
            return found, real(0)

        found, level_after = self.run_in_thread(work)
        self.assertEqual(found, [0x10010])
        self.assertEqual(level_after, 0, "the thread that called the scan is not left at below normal")
        self.assertIn(-1, [lvl for _, lvl in seen])


class HelperTests(unittest.TestCase):
    def test_wait_schedule_backs_off_while_the_pool_stays_empty(self):
        self.assertEqual(ag._wait_for(ag.UNIT_NEAR_PASS_S, 1.0), 0.2)
        self.assertEqual(ag._wait_for(ag.UNIT_NEAR_PASS_S, 100.0), 0.2)
        self.assertEqual(ag._wait_for(ag.UNIT_NEAR_PASS_S, 600.0), 0.5)
        self.assertEqual(ag._wait_for(ag.UNIT_EMPTY_SCAN_S, 3.0), 0.5)
        self.assertEqual(ag._wait_for(ag.UNIT_EMPTY_SCAN_S, 30.0), 2.0)
        self.assertEqual(ag._wait_for(ag.UNIT_EMPTY_SCAN_S, 6000.0), 30.0)

    def test_reload_clock_reports_each_step_once_and_only_after_the_player_was_gone(self):
        c = ag.ReloadClock()
        self.assertIsNone(c.named(5.0, 3, 4), "not armed: no line")
        c.arm(100.0, "player gone")
        c.arm(101.0, "again")               # a second arm does not move the start
        c.screen(103.0, "gameplay")          # a stale gameplay reading from before the load is not the level loaded
        c.screen(105.0, "unknown")
        c.mark("level", 106.0)
        c.screen(107.0, "gameplay")
        c.screen(108.0, "gameplay")
        c.mark("units", 108.5, scan_ms=900, mode="quick")
        self.assertIsNone(c.named(109.0, 0, 4), "no names yet")
        line = c.named(109.2, 3, 4)
        for part in ("player gone", "gameplay screen at 7.00 s", "level table at 6.00 s", "units found at 8.50 s", "first names at 9.20 s",
                     "700 ms from the units to the names", "last scan 900 ms (quick)", "+2.20 s from the gameplay screen", "3 of 4 units"):
            self.assertIn(part, line)
        self.assertIsNone(c.named(110.0, 3, 4), "off until the next load")
        c.arm(200.0, "player gone")
        self.assertEqual(c.t, {"lost": 200.0})


class GamePidTests(unittest.TestCase):
    """memscan.game_pid runs tasklist (about half a second). The memory loop asks for the game every 0.3 s pass, so a running game
    must be answered from its process handle, and tasklist only asked again once that process has ended."""

    def setUp(self):
        self.addCleanup(self.forget)
        self.forget()

    def forget(self):
        if not hasattr(ag, "_pid_watch"):
            return
        with ag._pid_lock:
            if ag._pid_watch["h"]:
                ag._pid_k32().CloseHandle(ag._pid_watch["h"])
            ag._pid_watch.update(pid=None, h=None)

    @aot3_testguard.here
    def test_a_running_game_is_not_looked_up_again(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], creationflags=0x08000000)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        lookup = mock.Mock(return_value=child.pid)
        with mock.patch.object(ag.ms, "game_pid", lookup):
            self.assertEqual([ag.game_pid() for _ in range(5)], [child.pid] * 5)
            self.assertEqual(lookup.call_count, 1)
            child.kill()
            child.wait()
            lookup.side_effect = SystemExit("AOT3.exe not running")
            self.assertIsNone(ag.game_pid())
            self.assertEqual(lookup.call_count, 2, "an ended game is looked up again")
            self.assertIsNone(ag.game_pid())
            self.assertEqual(lookup.call_count, 3, "no game: every call looks")


class TitleBackOffTests(unittest.TestCase):
    """The screen kind and the empty scan clock (L31: a title screen cost 70 percent of a core). No loop thread: note_screen_kind alone."""

    def setUp(self):
        for p in (mock.patch.dict(ag.units, {}), mock.patch.dict(ag.screen_last, {})):
            p.start()
            self.addCleanup(p.stop)

    def test_a_loading_card_or_the_hud_ends_the_title_back_off_at_once(self):
        """The title screen backs off to 30 s between scans. A level that loads (the card, the HUD) must not wait for that: with no pool the
        empty stretch starts over and the next scan is due now."""
        for kind in ("card", "story_card", "gameplay"):
            with self.subTest(kind):
                with mock.patch.dict(ag.screen_last, {"kind": "title", "load_t": None}):
                    ag.units.update(addrs=[], empty_since=time.time() - 600.0, empty_scan_end=time.time())
                    ag.units_wake.clear()
                    ag.note_screen_kind(kind, time.time())
                    self.assertLess(time.time() - ag.units["empty_since"], 1.0, "the stretch restarts")
                    self.assertEqual(ag.units["empty_scan_end"], 0.0, "the next scan is due now")
                    self.assertEqual(ag._wait_for(ag.UNIT_EMPTY_SCAN_S, time.time() - ag.units["empty_since"]), 0.5)
                    self.assertTrue(ag.units_wake.is_set(), "the loop does not finish its sleep first")

    def test_title_and_dialogue_readings_and_a_repeated_kind_keep_the_back_off(self):
        stamp = time.time() - 600.0
        for prev, kind in (("unknown", "title"), ("title", "dialogue"), ("title", "unknown"), ("title", "menu"), ("gameplay", "gameplay")):
            with self.subTest((prev, kind)):
                with mock.patch.dict(ag.screen_last, {"kind": prev, "load_t": None}):
                    ag.units.update(addrs=[], empty_since=stamp, empty_scan_end=123.0)
                    ag.note_screen_kind(kind, time.time())
                    self.assertEqual((ag.units["empty_since"], ag.units["empty_scan_end"]), (stamp, 123.0))

    def test_a_card_with_a_known_pool_leaves_the_empty_clock_alone(self):
        with mock.patch.dict(ag.screen_last, {"kind": "unknown", "load_t": None}):
            ag.units.update(addrs=[0x1000], whole_due=None, whole_end=0.0, empty_since=None, empty_scan_end=5.0)
            self.assertTrue(ag.note_screen_kind("card", time.time()))
            self.assertEqual(ag.units["empty_scan_end"], 5.0)
            self.assertIsNone(ag.units["empty_since"])


# ---------------------------------------------------------------- later loads name people as fast as the first (L34, 15 Dec 2026)
# The first load of a game process named people 4.7 s after Next, the later ones 15 to 25 s: a scan that started before the pool was born found
# nothing (9 to 14 s on a busy PC) and the next one started after a 5 s pause, a whole scan over the old level ran 11 s while the card showed, and
# a quick scan only stopped early on a pool as big as the last one (65 units after 72: never) so each one read all 5.7 GB.
class CancelAndFirstHitTests(unittest.TestCase):
    """aot_mem.find_vt_instances: a scan can be dropped from outside, and says how far into its plan the first copy lay."""

    def setUp(self):
        mb = 2**20
        self.mem = FakeMemory({0x10000000: bytearray(4 * mb), 0x50000000: bytearray(4 * mb)})
        self.chunk = mock.patch.object(aot_mem, "SCAN_CHUNK", mb)
        self.chunk.start()
        self.patch = self.mem.patched()
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.chunk.stop()

    def test_the_stats_say_how_far_into_the_plan_the_first_copy_lay(self):
        self.mem.plant(0x10000000 + 2 * 2**20 + 0x40)       # the third chunk of the plan (address order, no hints)
        self.mem.plant(0x50000000 + 0x40)
        stats = {}
        found = aot_mem.find_vt_instances(object(), VT, workers=1, stats=stats)
        self.assertEqual(len(found), 2)
        self.assertEqual(stats["first_hit_chunks"], 3)
        self.assertEqual(stats["first_hit_mb"], 3.0)
        self.assertEqual(stats["hit_region_sizes"], [4 * 2**20])


class EarlyQuickScanTests(SpotBase):
    """A quick scan ends early on a pool that is not the size of the last one, and on the first pool of a game process."""

    def test_the_first_pool_of_a_game_process_ends_a_quick_scan_early_and_the_whole_scan_follows(self):
        pool = self.born(0x60001000, 10)                       # nothing is known yet: no hints, no pool size
        self.assertEqual(ag.units["hint"], [])
        self.assertTrue(ag.rescan(object(), 7, "quick"))
        self.assertEqual(sorted(ag.units["addrs"]), sorted(pool))
        line = [l for l in self.lines if l.startswith("unit scan quick")][-1]
        self.assertIn("stopped early", line)
        chunks = re.search(r"(\d+) of (\d+) chunks", line)
        self.assertLess(int(chunks.group(1)), int(chunks.group(2)), line)
        self.assertAlmostEqual(ag.units["whole_due"] - time.time(), ag.UNIT_CONFIRM_S, delta=0.5)

    def test_a_pool_too_small_for_an_early_stop_is_still_found_by_the_whole_sweep(self):
        pool = self.born(0x60001000, 4)                        # fewer units than UNIT_EARLY_MIN_UNITS and nothing known: no early stop
        self.assertTrue(ag.rescan(object(), 7, "quick"))
        self.assertEqual(sorted(ag.units["addrs"]), sorted(pool))
        self.assertNotIn("stopped early", [l for l in self.lines if l.startswith("unit scan quick")][-1])

    def test_units_without_the_player_do_not_end_the_scan(self):
        pool = self.pool(0x60001000, 10)
        for a in pool:
            self.world.mem.plant(a)
            self.world.units[a] = False                        # ten copies, none of them the player (stale copies of an old level, say)
        ag.rescan(object(), 7, "quick")
        line = [l for l in self.lines if l.startswith("unit scan quick")][-1]
        self.assertNotIn("stopped early", line)

    def test_near_and_capped_passes_keep_the_strict_rule_and_take_no_partial_pool(self):
        self.born(0x60001000, 12)
        ag.rescan(object(), 7, "full")
        self.die()
        self.world.spawn(self.pool(0x60001000, 8), {})         # 8 of the 12 units are there: enough for a quick scan, not for a near pass
        self.assertFalse(ag.rescan(object(), 7, "near"))
        self.assertFalse(ag.rescan(object(), 7, "cap"))
        self.assertEqual(ag.units["addrs"], [])

    def test_the_scan_line_tells_where_the_first_copy_lay_and_how_many_copies_were_no_units(self):
        self.born(0x60001000, 10)
        stray = 0x20002000
        self.world.mem.plant(stray)                            # a copy of the vtable that is no unit (freed memory, a unit not filled in yet)
        ag.rescan(object(), 7, "full")
        line = [l for l in self.lines if l.startswith("unit scan full")][-1]
        self.assertRegex(line, r"first copy after \d+ chunks \([\d.]+ MB\), 11 vtable copies of which 10 valid units, region sizes of the copies \[4\] MB")


class SlowScanLoopCase(LoopCase):
    """The memory loop over a fake process in which the first whole scan is a slow one that finds nothing (it read the pool's place before the
    pool was born). Every later scan is the real one."""

    def setUp(self):
        super().setUp()
        self.slow_started = threading.Event()
        self.slow_hold_s = 6.0
        self.slow_left_after = None
        real = ag.aot_mem.find_vt_instances
        state = {"slow_done": False}

        def wrapper(h, vt, **kw):
            if kw.get("near") is not None or kw.get("cap_bytes") is not None or state["slow_done"] or not self.armed:
                return real(h, vt, **kw)
            state["slow_done"] = True
            self.slow_started.set()
            cancel, t0 = kw.get("cancel"), time.time()
            while time.time() - t0 < self.slow_hold_s and not self.release.is_set() and not (cancel is not None and cancel.is_set()):
                time.sleep(0.01)
            self.slow_left_after = time.time() - t0
            (kw.get("stats") or {}).update(chunks=0, planned_chunks=12, bytes=0, cancelled=bool(cancel is not None and cancel.is_set()))
            return []

        self.armed = False
        self.release = threading.Event()        # set by tearDown: a slow scan still holding ends now, it must not reach into the next test
        self.wrap = mock.patch.object(ag.aot_mem, "find_vt_instances", wrapper)
        self.wrap.start()
        self.hud_patches = [mock.patch.object(aot_mem, "CAP_BYTES", 2**20)]     # a capped pass reads one chunk: it does not reach the far pool
        for p in self.hud_patches:
            p.start()
        ag.perf["scans_cancelled"] = 0

    def tearDown(self):
        self.release.set()
        t0 = time.time()
        while ag.units.get("busy") and time.time() - t0 < 3.0:
            time.sleep(0.01)
        for p in self.hud_patches:
            p.stop()
        self.wrap.stop()
        super().tearDown()

    def settle_old_pool(self):
        old = self.pool(0x60001000)
        self.world.spawn(old, {a: "Soldier %d" % i for i, a in enumerate(old[1:], 1)})
        self.wait(lambda: self.named_count() == 3)
        self.wait(lambda: not ag.units.get("busy"), 5.0)


class HudRestartTests(SlowScanLoopCase):
    def test_the_hud_drops_the_scan_in_flight_and_names_come_within_a_second(self):
        """L34: a scan in flight over the birth found nothing, the next one waited out its pause. The HUD ends the first at once and starts a
        fresh whole one: names come about one scan after the HUD, not after the pause (UNIT_WHOLE_EVERY_S, 5 s) and a second scan."""
        self.settle_old_pool()
        self.armed = True                                     # from now on the first whole scan is the slow one
        ag.units["whole_end"] = 0.0                           # no whole scan ended just now: the empty passes start one at once
        self.world.kill()
        self.wait(lambda: not ag.units["addrs"])
        self.assertTrue(self.slow_started.wait(3.0), "the empty passes start a whole scan")
        far = self.pool(0x80002000)                           # born far from the old pool, after the slow scan "read" there
        self.world.spawn(far, {a: "New %d" % i for i, a in enumerate(far[1:], 1)})
        time.sleep(0.4)
        self.assertEqual(self.named_count(), 0, "the slow scan and the capped passes do not see the far pool")
        with mock.patch.dict(ag.screen_last, {"kind": "card"}):
            ag.note_screen_kind("gameplay", time.time())      # the HUD of the new level is up
        t = time.time()
        waited = self.wait(lambda: self.named_count() == 3, 3.0)
        print("fake load: names %.0f ms after the HUD, the slow scan was dropped after %.0f ms" % (waited * 1000, self.slow_left_after * 1000))
        self.assertLess(waited, 1.5)
        self.assertLess(self.slow_left_after, 1.5, "the scan in flight was dropped, not waited for (it would hold 6 s)")
        self.assertEqual(sorted(ag.units["addrs"]), sorted(far))
        self.assertEqual(ag.perf["scans_cancelled"], 1)
        self.assertTrue(any("dropped: the HUD of a level shows" in m for _, m in self.lines))
        self.assertTrue(any("cancelled after" in m for _, m in self.lines))
        self.assertFalse(ag.units.get("scan_now"), "the request is answered once the pool is found")

    def test_scan_now_starts_a_quick_scan_at_once_not_a_capped_pass(self):
        self.settle_old_pool()
        starts, ready = [], []
        real_start = ag.start_scan

        def spy(h, pid, mode):
            if not ready:
                return False                      # hold every scan back until the test has set the stage
            ok = real_start(h, pid, mode)
            if ok:
                starts.append(mode)
            return ok

        with mock.patch.object(ag, "start_scan", spy):
            self.world.kill()
            self.wait(lambda: not ag.units["addrs"])
            ag.units.update(whole_end=time.time() + 60.0, scan_now=True)     # a whole scan just ended: the schedule would run capped passes now
            ready.append(1)
            self.wait(lambda: bool(starts), 3.0)
        self.assertEqual(starts[0], "quick")


class HudNoteTests(unittest.TestCase):
    """note_screen_kind and cancel_scan alone (no loop thread): when the HUD drops a scan and when it does not."""

    def setUp(self):
        for p in (mock.patch.object(ag, "log", lambda m: None), mock.patch.dict(ag.screen_last, {"kind": "unknown", "load_t": None})):
            p.start()
            self.addCleanup(p.stop)

    def test_the_hud_restarts_the_search_once_per_gap(self):
        ev = threading.Event()
        now = time.time()
        base = {"addrs": [], "busy": True, "cancel": ev, "scan_mode": "quick", "scan_start": now, "empty_since": now, "hud_restart_t": 0.0}
        with mock.patch.dict(ag.units, base):
            ag.note_screen_kind("gameplay", now)
            self.assertTrue(ev.is_set())
            self.assertTrue(ag.units["scan_now"])
            ev2 = threading.Event()
            ag.units.update(cancel=ev2, scan_now=False)
            ag.note_screen_kind("unknown", now + 2.0)
            ag.note_screen_kind("gameplay", now + 5.0)         # the HUD flickers: inside the gap, no second restart
            self.assertFalse(ev2.is_set())
            self.assertFalse(ag.units["scan_now"])
            ag.note_screen_kind("unknown", now + 8.0)
            ag.note_screen_kind("gameplay", now + 8.0 + ag.UNIT_HUD_RESTART_GAP_S)   # the next level
            self.assertTrue(ev2.is_set())

    def test_a_near_look_is_never_dropped(self):
        ev = threading.Event()
        now = time.time()
        with mock.patch.dict(ag.units, {"addrs": [], "busy": True, "cancel": ev, "scan_mode": "refresh", "scan_start": now, "empty_since": now}):
            self.assertFalse(ag.cancel_scan("test"))
        self.assertFalse(ev.is_set())


class PoolDiedTests(SlowScanLoopCase):
    def test_a_scan_that_reads_when_the_pool_dies_is_dropped(self):
        """L34: the whole scan a loading card asked for ran 11 s over the old level while the load went on."""
        self.settle_old_pool()
        self.armed = True
        ag.units.update(whole_due=time.time(), quick=False)    # the card asked for a whole scan of the pool that is still there
        self.assertTrue(self.slow_started.wait(3.0))
        t = time.time()
        self.world.kill()                                      # the load starts: every unit is gone
        self.wait(lambda: not ag.units.get("busy"), 3.0)
        self.assertLess(time.time() - t, 1.5)
        self.assertLess(self.slow_left_after, 3.0)
        self.assertEqual(ag.perf["scans_cancelled"], 1)
        self.assertTrue(any("dropped: the unit pool is gone" in m for _, m in self.lines))
