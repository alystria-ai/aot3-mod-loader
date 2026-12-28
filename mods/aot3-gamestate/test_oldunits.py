"""Tests for oldunits.py and its use in the memory loop: the units a finished level leaves in memory never hide the new level (live round L69,
22 Dec 2026: up to 2 min 42 s without a player after a load from the title, then everybody twice).
The memory loop runs in a thread over the fake game of test_unit_scan.py. Its times are shortened: one second of the title here is
about a minute and a half of the real one.
"""
import os
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
sys.path.insert(0, HERE)

import aot3_gamestate as ag  # noqa: E402
import oldunits  # noqa: E402
import test_unit_scan as base  # noqa: E402

setUpModule, tearDownModule = base.setUpModule, base.tearDownModule


class Mem:
    def __init__(self, **recs):
        self.recs = {int(k[1:]): v for k, v in recs.items()}

    def __call__(self, a, n):
        r = self.recs.get(a)
        return (r * n)[:n] if r else None


class OldUnitsTests(unittest.TestCase):
    def setUp(self):
        self.o = oldunits.OldUnits()
        self.m = Mem(a1=b"one.", a2=b"two.")

    def test_in_a_level_nothing_is_copied_and_nothing_is_old(self):
        for kind in ("gameplay", "menu", "options", "cutscene", "unknown", "dialogue"):
            self.o.screen(kind)
            self.o.put_aside(self.m, [1, 2], 10.0)
        self.assertEqual((self.o.copies, self.o.shown, self.o.away), ({}, False, None))
        self.assertFalse(self.o.is_old(self.m, 1))

    def test_what_did_not_change_since_the_title_is_old_and_what_changed_comes_back(self):
        self.o.screen("title")
        self.o.put_aside(self.m, [1, 2], 10.0)
        self.assertFalse(self.o.is_old(self.m, 1), "on the title the old units are the pool")
        for kind in ("options", "menu", "title", "loading", "card"):
            self.o.screen(kind)
            self.assertFalse(self.o.shown)
        self.o.screen("gameplay")
        self.assertTrue(self.o.shown)
        self.assertTrue(self.o.is_old(self.m, 1) and self.o.is_old(self.m, 2))
        self.assertEqual(self.o.changed(self.m, 20.0), [])
        self.m.recs[2] = b"new."
        self.assertEqual(self.o.changed(self.m, 21.0), [], "one change alone is no life")
        self.assertTrue(self.o.is_old(self.m, 2))
        self.m.recs[2] = b"next"
        self.assertEqual(self.o.changed(self.m, 22.0), [2])
        self.assertEqual([a for a in (1, 2) if self.o.is_old(self.m, a)], [1])
        del self.m.recs[1]                                  # given back to Windows: neither old nor back
        self.assertEqual((self.o.changed(self.m, 23.0), self.o.is_old(self.m, 1), sorted(self.o.copies)), ([2], False, [2]))

    def look(self, t, tick=True, **recs):
        """One look with the player (unit 9) while the game runs (tick) or stands still."""
        self.m.recs.update({int(k[1:]): v for k, v in recs.items()})
        if tick:
            self.m.recs[9] = b"p%03d" % t
        back, self.o.back = list(self.o.changed(self.m, float(t), player=9)), []
        return back

    def left_out(self):
        return [a for a in (1, 2) if self.o.is_old(self.m, a)]

    def in_level(self):
        self.o.screen("card")
        self.o.put_aside(self.m, [1, 2], 10.0)
        self.o.screen("gameplay")
        self.look(20)

    def test_one_write_into_dead_memory_brings_nobody_back(self):
        """A Scout of the level before was listed beside the living one."""
        self.in_level()
        self.assertEqual((self.look(21, a1=b"wri."), self.left_out()), ([], [1, 2]))
        self.assertEqual((self.look(22), self.look(23, a1=b"wr2."), self.left_out()), ([], [], [1, 2]))

    def test_who_comes_back_by_two_writes_and_then_rests_is_left_out_again(self):
        """The memory of the level before is written to several times right after a fast travel."""
        self.in_level()
        self.assertEqual((self.look(21, a1=b"wr1."), self.look(22, a1=b"wr2."), self.left_out()), ([], [1], [2]))
        for t in (23, 24):
            self.look(t)
            self.assertEqual(self.left_out(), [2], t)
        self.look(25)
        self.assertEqual(self.left_out(), [1, 2])

    def test_a_dead_unit_written_to_before_the_first_look_is_left_out_too(self):
        self.o.screen("card")
        self.o.put_aside(self.m, [1, 2], 10.0)
        self.o.screen("gameplay")
        self.m.recs[1] = b"wri."
        self.assertEqual(self.left_out(), [2], "in doubt it stays")
        for t in range(20, 25):
            self.look(t)
        self.assertEqual(self.left_out(), [1, 2])

    def test_nobody_is_left_out_while_the_game_stands_still(self):
        self.in_level()
        for t in range(21, 25):
            self.look(t, a1=b"l%03d" % t)
        for t in range(25, 60):
            self.look(t, tick=False)                       # a menu or the talk pause
        self.assertEqual(self.left_out(), [2])
        for t in range(60, 100):                            # and it goes on
            self.look(t, a1=b"l%03d" % t)
        self.assertEqual(self.left_out(), [2])

    def test_who_leaves_in_the_middle_of_a_level_is_left_out(self):
        """A Scout walked out of the door, the record stayed in the list. No load, no copy."""
        self.o.screen("gameplay")
        def look(t, *alive, tick=True):
            for a in alive:
                self.m.recs[a] = b"l%03d" % t
            if tick:
                self.m.recs[9] = b"p%03d" % t
            return list(self.o.changed(self.m, float(t), 0.0, 9, [1, 2]))
        for t in range(10, 20):
            self.assertEqual(look(t, 1, 2), [])
        for t in range(20, 25):
            look(t, 2)
        self.assertEqual(self.left_out(), [1])

    def test_a_whole_crowd_never_dies_in_one_look(self):
        crowd = list(range(20, 40))
        self.m.recs.update({a: b"same" for a in crowd})
        self.o.screen("gameplay")
        for t in range(10, 40):                             # only the player moves: the game holds everybody else
            self.m.recs[9] = b"p%03d" % t
            self.o.changed(self.m, float(t), 0.0, 9, crowd)
        self.assertEqual([a for a in crowd if self.o.is_old(self.m, a)], [])

    def test_the_dead_stay_known_in_the_next_load_and_the_living_are_copied_anew(self):
        self.in_level()
        for t in range(21, 25):
            self.look(t, a1=b"l%03d" % t)
        self.o.screen("card")
        self.assertEqual(sorted(self.o.copies), [2])
        self.o.put_aside(self.m, [1], 30.0)
        self.o.screen("gameplay")
        self.assertEqual(self.left_out(), [1, 2])

    def test_a_new_unit_at_the_same_place_during_the_load_is_not_old_even_when_it_stands_still(self):
        self.o.screen("title")
        self.o.put_aside(self.m, [1, 2], 10.0)
        self.o.screen("loading")
        self.o.put_aside(self.m, [1, 2], 10.3)
        self.m.recs[1] = b"new."
        for t in (10.6, 10.9, 30.0):
            self.o.put_aside(self.m, [1, 2], t)
        self.o.screen("gameplay")
        self.assertEqual((self.o.is_old(self.m, 1), self.o.is_old(self.m, 2)), (False, True))

    def test_a_level_that_is_taken_down_in_a_load_is_copied_until_it_rests(self):
        self.o.screen("card")                               # from the pause menu: the units still move when the load begins
        for i in range(10):
            self.m.recs[1] = b"%03d." % i
            self.o.put_aside(self.m, [1], 10.0 + i * 0.3)
        self.o.screen("gameplay")
        self.assertTrue(self.o.is_old(self.m, 1))
        self.o.screen("card")
        self.o.put_aside(self.m, [1], 20.0)
        self.m.recs[1] = b"new."                            # it rested for longer than STEADY_S
        self.o.put_aside(self.m, [1], 20.3)
        self.o.screen("gameplay")
        self.assertFalse(self.o.is_old(self.m, 1))

    def test_the_title_reads_the_units_only_now_and_then(self):
        reads = []
        self.o.screen("title")
        for i in range(100):
            self.o.put_aside(lambda a, n: reads.append(a) or b"x" * n, [1, 2], 10.0 + i * 0.3)
        self.assertLessEqual(len(reads), 2 * 7)             # 30 s, two units


class World(base.FakeWorld):
    """Units with a whole record. A living one changes on every read, one that is left behind (or stands still) never does."""

    def __init__(self, read_s=0.0):
        super().__init__(read_s)
        self.recs, self.ticking, self.tick, self.generation = {}, set(), 0, 0

    def level(self, addrs, names=None, moving=True, player=True):
        """A level with a player at the first address and people at the others."""
        self.generation += 1
        self.spawn(addrs, names if names is not None else {a: "G%d P%d" % (self.generation, i) for i, a in enumerate(addrs) if i})
        with self.lock:
            for a in addrs:
                self.units[a] = player and a == addrs[0]
                self.recs[a] = b"%04d%012x" % (self.generation, a)
                (self.ticking.add if moving else self.ticking.discard)(a)

    def leave(self):
        """Back to the title: the player is gone, everybody else stays readable and rests."""
        with self.lock:
            for a in [a for a, p in self.units.items() if p]:
                for b, m in self.mem.regions.items():
                    if b <= a < b + len(m):
                        m[a - b: a - b + 8] = bytes(8)
                del self.units[a]
            self.ticking.clear()
            self.names.clear()                              # nobody of them has an actor any more

    def read(self, h, a, n):
        with self.lock:
            if a not in self.units:
                return None
            self.tick += 1
            rec = self.recs.get(a, b"-") + b"%d" % self.units[a] + (b"%08d" % self.tick if a in self.ticking else b"")
            return (rec * (n // len(rec) + 1))[:n]


World.unit_record = World.read


class LevelCase(base.LoopCase):
    STEPS = (0.07, 0.22, 0.66, 2.0, 60.0)       # NO_PLAYER_STEPS_S, a title of a second uses up the first three
    OLD, FAR = 0x60001000, 0x80002000

    def setUp(self):
        self.more = [mock.patch.object(base, "FakeWorld", lambda read_s: World(0.0)), mock.patch.object(oldunits, "STEADY_S", 0.4),
                     mock.patch.object(oldunits, "TITLE_COPY_S", 0.3), mock.patch.object(ag.no_player, "steps", self.STEPS),
                     mock.patch.object(ag, "UNIT_HUD_RESTART_GAP_S", 0.0), mock.patch.object(ag, "OLD_LOOK_S", 0.1),
                     mock.patch.object(ag.ms, "read", lambda h, a, n: self.world.read(h, a, n))]
        for p in self.more:
            p.start()
        ag.no_player.reset()
        ag.old_units.reset()
        ag.screen_last.update(kind=None, load_t=None)
        super().setUp()

    def tearDown(self):
        t = time.time()
        while ag.units.get("busy") and time.time() - t < 3.0:
            time.sleep(0.01)
        super().tearDown()
        for p in reversed(self.more):
            p.stop()
        ag.no_player.reset()
        ag.old_units.reset()
        ag.screen_last.update(kind=None, load_t=None)

    def show(self, *kinds, hold=0.0):
        for k in kinds:
            ag.note_screen_kind(k, time.time())
            time.sleep(hold)

    def names(self):
        with ag.lock:
            return sorted(c["name"] for c in ag.S["characters"] if c.get("name")) if ag.S.get("player") else None

    def scans(self):
        return sum(n for m, n in ag.perf["scans"].items() if m in ("full", "quick", "cap"))

    def text(self):
        return "\n".join(m for _, m in self.lines)

    def first_level(self, **kw):
        old = self.pool(self.OLD)
        self.show("gameplay")
        self.world.level(old, **kw)
        self.wait(lambda: self.names() and len(self.names()) == 3)
        self.wait(lambda: not ag.units.get("busy"))
        return old

    def to_title(self, seconds=1.1):
        self.world.leave()
        self.show("loading")
        self.wait(lambda: not ag.S["player"])
        self.show("title")
        self.wait(lambda: ag.units["addrs"] and all(a in self.world.units for a in ag.units["addrs"]))   # the lost player asks for one scan, as before
        time.sleep(0.35)
        self.wait(lambda: not ag.units.get("busy"))
        ag.units["whole_due"] = None                         # the confirm scan of the level before is not what is counted here
        before = self.scans()
        time.sleep(seconds)
        return self.scans() - before

    def load(self, addrs, **kw):
        """Next, the cards, the new level, its HUD. Returns the seconds from the HUD to all names."""
        self.show("loading", "card", hold=0.35)
        self.world.level(addrs, **kw)
        time.sleep(0.5)
        self.show("gameplay")
        want = sorted(self.world.names.values())
        took = self.wait(lambda: self.names() == want, 4.0)
        time.sleep(0.4)
        self.assertEqual(self.names(), want, "nobody goes away again")
        with ag.lock:
            self.assertEqual(len(ag.S["characters"]), len(addrs) - 1, "nobody is there twice\n" + self.text())
        return took


class LoadTests(LevelCase):
    def test_a_long_title_with_old_units_then_a_level_somewhere_else(self):
        self.first_level()
        self.assertEqual(self.to_title(), 0, "no whole scan runs on the title\n" + self.text())
        self.assertEqual(len(ag.units["addrs"]), 3, "the old units stay the pool, so nothing searches")
        self.assertLess(self.load(self.pool(self.FAR)), 1.5)
        self.assertIn("a level shows and none of the 3 units known is the player", self.text())
        self.assertIn("3 units of the level before left out", self.text())
        ag.units.update(whole_due=0.0, quick=False)          # and a later whole scan does not bring them back
        self.wait(lambda: ag.units["whole_due"] is None and not ag.units.get("busy"))
        self.assertEqual(sorted(ag.units["addrs"]), self.pool(self.FAR))

    def test_a_new_level_at_the_same_addresses(self):
        old = self.first_level()
        self.to_title()
        self.assertLess(self.load(old), 1.5)
        self.assertEqual(sorted(ag.units["addrs"]), old)

    def test_people_who_stand_still(self):
        old = self.first_level(moving=False)
        self.to_title()
        self.assertLess(self.load(self.pool(self.FAR), moving=False), 1.5)
        self.assertLess(0, len(old))

    def test_people_who_stand_still_at_the_same_addresses(self):
        old = self.first_level(moving=False)
        self.to_title()
        self.assertLess(self.load(old, moving=False), 1.5)

    def test_the_same_save_twice(self):
        self.first_level()
        for at in (self.FAR, self.OLD, self.OLD):
            self.to_title(0.5)
            self.assertLess(self.load(self.pool(at)), 1.5, hex(at))

    def test_a_load_from_the_pause_menu(self):
        self.first_level()
        self.show("menu", "card")
        self.world.leave()
        self.assertLess(self.load(self.pool(self.FAR)), 1.5)

    def test_a_player_found_before_the_level_shows_leaves_only_the_old_people_behind(self):
        self.first_level()
        self.to_title(0.4)
        self.show("loading", "card", hold=0.35)
        self.world.level(self.pool(self.FAR))
        ag.units.update(whole_due=0.0, quick=False)          # a scan sees both levels while the card still shows
        self.wait(lambda: len(ag.units["addrs"]) == 7 or len(ag.S["characters"]) == 3)
        self.show("gameplay")
        self.wait(lambda: sorted(ag.units["addrs"]) == self.pool(self.FAR), 3.0)
        self.assertEqual(len(self.names()), 3)

    def test_a_short_load_that_keeps_its_units_brings_them_back_at_once(self):
        """A fast travel in the hub: the units live on, only the player is away for a moment."""
        old = self.first_level()
        with self.world.lock:
            self.world.units[old[0]] = False
        self.show("loading", hold=0.4)
        self.show("gameplay", hold=0.4)
        self.assertIsNone(self.names())
        with self.world.lock:
            self.world.units[old[0]] = True
        self.wait(lambda: self.names() and len(self.names()) == 3, 1.5)
        self.assertEqual(sorted(ag.units["addrs"]), old)

    def test_somebody_put_aside_by_mistake_comes_back_without_a_scan(self):
        old = self.first_level()
        self.show("loading")
        with self.world.lock:
            self.world.units[old[0]] = False
            self.world.ticking.clear()                       # the game holds everybody still
        time.sleep(0.4)
        with self.world.lock:
            self.world.units[old[0]] = True
        self.show("gameplay")
        self.wait(lambda: ag.S["player"])
        time.sleep(0.4)
        self.wait(lambda: not ag.units.get("busy"))
        ag.units["whole_due"] = None
        n = self.scans()
        self.world.ticking.update(old)                       # and lets go
        self.wait(lambda: self.names() and len(self.names()) == 3, 1.5)
        self.assertEqual(self.scans(), n)

    def test_the_refresh_and_the_scans_never_put_a_dead_unit_back(self):
        """They asked with the time left out, and a dead unit that was written to once came back for good."""
        old = self.first_level()
        dead = old[1]
        self.world.ticking.discard(dead)
        with self.world.lock:
            self.world.units[old[0]] = False
        self.show("loading", hold=0.4)
        with self.world.lock:
            self.world.units[old[0]] = True
        self.show("gameplay")
        self.wait(lambda: self.names() and dead not in ag.units["addrs"])
        with self.world.lock:
            self.world.recs[dead] += b"!"                    # one write into the memory that was given back
        time.sleep(0.3)
        vt = ag.aot_mem._exe_base(1) + ag.aot_mem.FULL_UNIT_VT_RVA
        with mock.patch.object(ag.aot_mem, "find_vt_instances", lambda *a, **k: list(old)):
            for _ in range(3):
                ag.refresh_units(1, 4242)
                time.sleep(0.15)
        self.assertNotIn(dead, ag.units["addrs"])

    def test_the_dead_leave_the_list_without_any_scan(self):
        """Marked as dead, but only the first pass of a level and a whole scan took them out."""
        old = self.first_level()
        self.wait(lambda: not ag.units.get("busy"))
        with mock.patch.object(oldunits, "STILL_S", 0.4), mock.patch.object(ag, "rescan", lambda *a, **k: False):
            time.sleep(0.3)
            self.world.ticking.discard(old[1])
            self.wait(lambda: old[1] not in ag.units["addrs"] and len(self.names()) == 2, 3.0)
            self.world.ticking.add(old[1])                   # and somebody new at the same place comes in without one
            self.wait(lambda: old[1] in ag.units["addrs"] and len(self.names()) == 3, 3.0)

    def test_a_moment_without_the_player_empties_nothing_and_a_load_does_at_once(self):
        old = self.first_level()
        everybody = self.names()
        self.world.units[old[0]] = False
        time.sleep(0.8)
        self.assertEqual(self.names(), everybody)
        self.show("loading")
        self.wait(lambda: not ag.S["player"], 1.0)
        self.world.units[old[0]] = True
        self.show("gameplay")
        self.wait(self.names, 3.0)
        with mock.patch.object(ag, "PLAYER_HOLD_S", 0.5):
            self.world.units[old[0]] = False
            self.wait(lambda: not ag.S["player"] and not ag.S["characters"], 2.0)      # gone for longer: nobody is made up

    def test_in_a_strike_the_player_is_the_one_unit_at_the_place_of_the_players_entry(self):
        """With the first strike at a Titan the game takes the sign away for up to a minute: no player, no people, no Titans, no talk."""
        old = self.first_level()
        everybody = self.names()
        self.world.player_at = tuple(self.world.check(1, old[0], 0)[0])
        with mock.patch.object(ag, "PLAYER_HOLD_S", 0.0):
            self.world.units[old[0]] = False
            time.sleep(0.8)
            self.assertEqual(self.names(), everybody)
            for nobody in (None, (5000.0, 0.0, 5000.0)):              # no entry, or nobody stands there: no guess
                self.world.player_at = nobody
                self.wait(lambda: not ag.S["player"], 2.0)
                self.world.player_at = tuple(self.world.check(1, old[0], 0)[0])
                self.wait(lambda: self.names() == everybody, 2.0)
            both = [(old[0], self.world.check(1, old[0], 0))] * 2
            self.assertIsNone(ag.player_by_place(both), "two at one place")
            ag.old_units.screen("title")
            self.assertIsNone(ag.player_by_place(both[:1]), "the title")
            ag.old_units.screen("gameplay")
            self.assertIsNone(ag.player_by_place(both[:1]), "a level shows, the units of the one before are not sorted out yet")

    def test_another_game_process_forgets_the_copies(self):
        self.first_level()
        self.to_title(0.4)
        self.assertTrue(ag.old_units.copies)
        with mock.patch.object(ag, "game_pid", lambda: 4343):
            self.wait(lambda: not ag.old_units.copies and ag.old_units.away is None, 3.0)
