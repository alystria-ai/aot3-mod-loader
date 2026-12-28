"""Tests for where the player looks: the camera pair in game memory (aot_cam.py), the aim rule (aim.py) and the target Game State
picks from it (9 Dec 2026, Trost wall).
No game: the memory buffers are real bytes recorded from the running game (fixtures\\camera_l10.json, 0x100 bytes around three
copies of the camera pair, with the player's unit position), and the characters are the real wall layout of that round.
"""
import json
import math
import os
import struct
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import aot3_testguard  # noqa: E402  first, it keeps the tests off the live data folder
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

import aot3_gamestate as ag  # noqa: E402  (puts the helpers folder on sys.path)
import aot3_gamestate_dev as gsdev  # noqa: E402  the developers' test control, not in any download
import aim  # noqa: E402
import aot_cam  # noqa: E402

def recorded(name):
    """The memory recorded in the running game, by the name of the scene. Game data: it stays on this PC, so the tests that need it are marked."""
    with open(os.path.join(HERE, "fixtures", name), encoding="utf-8") as f:
        return {e["name"]: e for e in json.load(f)}


BASE = 0x5CA8FAC400     # where the test places the recorded buffers (16 byte aligned, like the real one)

# The wall in round L10 relative to the player (metres east, metres south-ish: dx along +x, dz along +z), from Game State.
ARMIN = (2.36, -0.61)
PIXIS = (1.19, 1.57)
MIKASA = (2.27, -2.87)


def world_yaw(rel):
    return math.degrees(math.atan2(rel[0], rel[1]))


def buf_of(entry, i):
    return bytes.fromhex(entry["buffers"][i]["hex"])


class Memory:
    """A fake game memory: addr -> bytes, read(addr, size) like ReadProcessMemory."""

    def __init__(self):
        self.cells = {}

    def put(self, addr, data):
        for i in range(0, len(data), 16):
            self.cells[addr + i] = data[i:i + 16]

    def read(self, addr, size):
        out = b""
        for a in range(addr, addr + size, 16):
            if a not in self.cells:
                return None
            out += self.cells[a]
        return out[:size]


@aot3_testguard.here
class CameraPairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenes = recorded("camera_l10.json")

    def test_finds_the_recorded_pair_and_its_yaw(self):
        for name, yaw in (("walked_right_cam87", 87.0), ("look250_cam77", 76.9)):
            e = self.scenes[name]
            hits = aot_cam.find_in_buffer(buf_of(e, 0), BASE, e["player_cm"])
            self.assertEqual(hits, [BASE + 0x80], name)
            mem = Memory()
            mem.put(BASE, buf_of(e, 0))
            view = aot_cam.check_pair(mem.read, BASE + 0x80, e["player_cm"])
            self.assertAlmostEqual(view["yaw_deg"], yaw, delta=0.1, msg=name)
            self.assertAlmostEqual(view["pitch_deg"], -6.0, delta=0.1)
            self.assertAlmostEqual(view["dist_m"], 3.71, delta=0.01)

    def _mem(self, name, i=0):
        mem = Memory()
        mem.put(BASE, buf_of(self.scenes[name], i))
        return mem

    def test_another_view_that_fits_the_rule_has_another_yaw(self):
        # buffer 1 is a second view record (1.5 to 1.8 m from its target) that also follows the player: it fits the pair
        # rule but looks the other way, the tracker has to prefer the camera by the size of the group
        e = self.scenes["look250_cam77"]
        self.assertEqual(aot_cam.find_in_buffer(buf_of(e, 1), BASE, e["player_cm"]), [BASE + 0x80])
        mem = self._mem("look250_cam77", 1)
        other = aot_cam.check_pair(mem.read, BASE + 0x80, e["player_cm"])
        self.assertGreater(abs(aot_cam.ang_diff(other["yaw_deg"], 76.9)), 90.0)
        self.assertLess(other["dist_m"], 2.0)       # the camera is 3.71 m behind its target

    def test_the_games_own_camera_stays_at_flight_speed_once_it_proved_itself(self):
        """The player position is up to 0.3 s old: at 30 m a second the camera looks at a place 9 m from it."""
        mem, way = Memory(), {"good": False, "bad_s": 0.0, "at": None}
        me = (150000.0, 10800.0, 551000.0)
        reader = mock.Mock(chain=mock.Mock(read=mem.read))
        with mock.patch.dict(ag.unit_list, reader=reader), mock.patch.object(ag.unitlist, "camera_address", lambda *a: BASE):
            for now, metres, seen in ((1.0, 9.0, False), (1.3, 0.0, True), (1.6, 9.0, True), (1.9, 40.0, False)):
                x = me[0] + metres * 100
                mem.put(BASE, struct.pack("<8f", x - 370.0, 10950.0, 451000.0, 1.0, x, 10900.0, 451000.0, 1.0))
                self.assertEqual(ag.own_camera(way, me, now, True)[0] is not None, seen, metres)

    def test_scan_walks_regions_and_follows_a_moving_player(self):
        e = self.scenes["walked_right_cam87"]
        mem = self._mem("walked_right_cam87")
        regions = [(BASE - 0x1000, 0x1000), (BASE, 0x100)]
        calls = []

        def reader(addr, size):
            calls.append(addr)
            if addr == BASE - 0x1000:
                return None       # an unreadable region is skipped
            return mem.read(addr, size)
        hits = aot_cam.scan(reader, regions, lambda: e["player_cm"])
        self.assertEqual(hits, [BASE + 0x80])
        self.assertEqual(aot_cam.scan(reader, regions, lambda: None), [])
        self.assertEqual(aot_cam.scan(reader, regions, e["player_cm"], stop=lambda: True), [])
        # a pair that lies across the edge of two reads of the scan is found, and found once
        start = BASE + 0x90 - aot_cam.BLOCK
        whole = bytes(aot_cam.BLOCK - 0x90) + buf_of(e, 0) + bytes(aot_cam.BLOCK)
        hits = aot_cam.scan(lambda addr, n: whole[addr - start:addr - start + n], [(start, len(whole))], e["player_cm"])
        self.assertEqual(hits, [BASE + 0x80])


def pair_bytes(eye, target):
    return struct.pack("<4f", *eye, 1.0) + struct.pack("<4f", *target, 1.0)


class TrackerTests(unittest.TestCase):
    """The pair copies as the game has them: 20 copies of the camera (a turn updates 8 of them, the other 12 are freed buffers that
    keep an old picture) and 3 copies of a light view that moves all the time."""
    PLAYER = (22500.0, 19025.0, 113000.0)
    CAM = [0x10000 + i * 0x40 for i in range(20)]
    LIVE = CAM[:8]
    STALE = CAM[8:]
    LIGHT = [0x40000 + i * 0x40 for i in range(3)]

    def pair(self, yaw, dist=370.0):
        r = math.radians(yaw)
        tgt = (22600.0, 19130.0, 13000.0)
        return pair_bytes((tgt[0] - math.sin(r) * dist, 19168.0, tgt[2] - math.cos(r) * dist), tgt)

    def setUp(self):
        self.mem = Memory()
        self.t = aot_cam.CameraTracker()
        self.t.add(self.CAM + self.LIGHT, 0.0)
        self.light_yaw = -150.0

    def put(self, live_yaw, stale_yaw, tick=0):
        for a in self.LIVE:
            self.mem.put(a, self.pair(live_yaw))
        for a in self.STALE:
            self.mem.put(a, self.pair(stale_yaw))
        for a in self.LIGHT:           # the light view never rests
            self.mem.put(a, self.pair(self.light_yaw + tick * 1.7, dist=160.0))

    def view(self, now):
        return self.t.view(self.mem.read, self.PLAYER, now)

    def test_the_light_alone_never_becomes_the_camera(self):
        self.put(87.0, 87.0)
        self.view(1.0)
        for i in range(2, 8):
            self.put(87.0, 87.0, tick=i)
            v = self.view(1.0 + i * 0.3)
            self.assertAlmostEqual(v["yaw_deg"], 87.0, delta=0.1)

    def test_a_copy_that_stops_fitting_is_dropped_and_a_scan_is_wanted(self):
        self.put(87.0, 87.0)
        far = (30000.0, 19025.0, 113000.0)
        for i in range(aot_cam.DROP_AFTER):
            self.assertIsNone(self.t.view(self.mem.read, far, 1.0 + i))
        self.assertEqual(self.t.cands, {})
        self.assertFalse(self.t.need_scan(5.0))       # a scan ended 5 s ago: not again yet
        self.assertTrue(self.t.need_scan(100.0))

    def still(self, start, seconds, **kw):
        """The game goes on for `seconds` but no copy changes any more: reads every 0.3 s, returns (time, last view)."""
        now, v = start, None
        while now < start + seconds:
            now += 0.3
            v = self.t.view(self.mem.read, self.PLAYER, now, **kw)
        return now, v

    def test_scans_that_bring_no_live_copy_wait_longer_each_time_until_a_load(self):
        self.put(87.0, 87.0)
        now, gaps = 30.0, []
        for _ in range(7):
            now, _v = self.still(now, aot_cam.LOST_S + 1.0)
            self.assertTrue(self.t.lost())
            self.t.scan_starts()
            self.t.add(self.CAM, now)
            gaps.append(self.t.gap_s())
        self.assertEqual(gaps, [20.0, 40.0, 80.0, 160.0, 300.0, 300.0, 300.0])
        self.t.level_gone()
        self.assertEqual(self.t.gap_s(), aot_cam.RESCAN_S)

    def test_a_scan_that_finds_nothing_is_repeated_less_and_less_often_until_it_finds_the_camera(self):
        """A cutscene or a menu level has no camera pair near the player: the scan (the whole game, up to a minute) was repeated every 20 s
        for ever. Each miss in a row doubles the wait, up to RESCAN_MAX_S, and a scan that finds the camera starts over."""
        t = aot_cam.CameraTracker()
        gaps, now = [], 0.0
        for _ in range(8):
            t.add([], now)                  # a scan that ended at `now` and found nothing
            gaps.append(t.gap_s())
            self.assertFalse(t.need_scan(now + t.gap_s() - 0.1))
            self.assertTrue(t.need_scan(now + t.gap_s() + 0.1))
            now += t.gap_s() + 0.2
        self.assertEqual(gaps, [20.0, 40.0, 80.0, 160.0, 300.0, 300.0, 300.0, 300.0])
        t.add([0x100, 0x140, 0x180], now)       # found
        self.assertEqual(t.gap_s(), aot_cam.RESCAN_S)
        self.assertEqual(t.misses, 0)

    def test_the_first_scan_of_a_process_is_not_delayed(self):
        self.assertTrue(aot_cam.CameraTracker().need_scan(0.0))

    def test_the_player_walking_away_drops_the_stale_copies_only(self):
        self.put(87.0, 87.0)
        self.view(1.0)
        walked = (22500.0, 19025.0, 113400.0)         # 4 m: the camera followed (live copies moved), freed copies did not
        for a in self.LIVE:
            self.mem.put(a, pair_bytes((22230.0, 19168.0, 13344.0), (22600.0, 19130.0, 13400.0)))
        v = None
        for i in range(aot_cam.DROP_AFTER):
            v = self.t.view(self.mem.read, walked, 2.0 + i * 0.3)
        self.assertEqual(len(self.t.cands), 8)
        self.assertEqual(v["copies"], 8)

    def test_a_turn_through_north_is_one_group(self):
        for i, a in enumerate(self.CAM):
            self.mem.put(a, self.pair(359.0 if i % 2 else 1.0))
        self.view(0.7)
        v = self.view(1.0)
        self.assertLess(abs(aot_cam.ang_diff(v["yaw_deg"], 0.0)), 0.2)
        self.assertEqual(v["copies"], 20)


@aot3_testguard.here
class IndoorCameraTests(unittest.TestCase):
    """Corps HQ indoors, SAVE No. 2 (live round indoor-camera). Real bytes from the running game
    (fixtures\\camera_indoor_hq.json): copies of the camera pair at rest and after a mouse look of 300 counts, and copies read twice
    0.4 s apart after a look and a fresh scan, live ones and freed ones that keep the old picture. Live round L32 found 0 copies
    here in 6 scans: the unit z has no +100000 offset indoors, so the old rule looked 1000 m away."""

    def _alive(self, with_context):
        e = recorded("camera_indoor_hq.json")["hq_after_look_live_vs_stale"]
        live = [b for b in e["buffers"] if b["role"] == "live"]
        stale = [b for b in e["buffers"] if b["role"] == "stale"]
        self.assertTrue(len(live) >= 2 and len(stale) >= 2)
        places = []       # (eye address, buffer): every live buffer at 3 places, every freed one at 5, so the freed ones outnumber
        for i, b in enumerate(live * 3 + stale * 5):
            places.append((0x100000 + i * 0x1000 + 0x100, b))
        mem = Memory()
        t = aot_cam.CameraTracker()
        t.add([a for a, _ in places], 0.0)
        views = []
        for k, now in ((0, 1.0), (1, 1.3)):
            for a, b in places:
                data = bytes.fromhex(b["hex_reads"][k])
                if with_context:
                    mem.put(a - 0x100, data)
                else:
                    mem.put(a, data[0x100:0x120])          # the pair alone, as a read of 32 bytes sees it
            views.append(t.view(mem.read, e["player_cm"], now))
        return e, live, stale, views

    def test_live_copies_beat_a_freed_majority_with_the_camera_at_rest(self):
        e, live, stale, (first, second) = self._alive(True)
        self.assertIsNone(first)                     # the first read after a scan only learns the copies
        self.assertAlmostEqual(second["yaw_deg"], live[0]["yaw"], delta=aot_cam.GROUP_DEG)
        self.assertTrue(second["live"])
        self.assertEqual(second["copies"], len(live) * 3)
        self.assertGreater(abs(aot_cam.ang_diff(live[0]["yaw"], stale[0]["yaw"])), 10.0)


class AimTests(unittest.TestCase):

    def test_the_camera_first_seen_after_the_player_turned_does_not_override_him(self):
        a = aim.AimTracker()
        a.update(0.0, 90.0, None)
        a.update(5.0, 20.0, None)            # the camera scan was still running
        self.assertEqual(a.update(60.0, 20.0, 87.0), (20.0, "player"))

    def test_a_lost_camera_forgets_its_turns_and_a_wrap_is_one_turn(self):
        a = aim.AimTracker()
        a.update(0.0, 10.0, 10.0)
        a.update(1.0, 10.0, 20.0)
        a.update(2.0, 10.0, None)
        self.assertIsNone(a.camera_turned)
        a.update(3.0, 359.0, None)           # 11 degrees through north
        self.assertEqual(a.facing, 359.0)
        a.reset()
        self.assertEqual(a.update(4.0, 5.0, None), (5.0, "player"))


def unit(addr, rel, face=(0.0, 1.0)):
    """A character in the shape memory_loop passes: (addr, (pos_cm, (fx, fz), False)), the player at the origin."""
    return (addr, (np.array([rel[0] * 100.0, 0.0, rel[1] * 100.0]), face, False))


class WorldTests(unittest.TestCase):
    """The wall of round L10 with the three people of the brief. The player stands at the origin."""
    NAMES = {0x10: "Armin Arlert", 0x20: "Mikasa Ackerman", 0x30: "Dot Pixis"}

    def world(self, facing, camera_yaw, tracker=None, now=1.0):
        fx, fz = math.sin(math.radians(facing)), math.cos(math.radians(facing))
        me = (np.array([0.0, 0.0, 0.0]), (fx, fz), True)
        others = [unit(0x10, ARMIN), unit(0x20, MIKASA), unit(0x30, PIXIS)]
        cam = {"yaw_deg": camera_yaw} if camera_yaw is not None else None
        tracker = tracker or aim.AimTracker()
        player, chars, a = ag.compute_world(me, others, cam, tracker, now, lambda addr: self.NAMES[addr])
        return player, chars, a, tracker

    def target(self, chars, **kw):
        t = ag.pick_target({"characters": chars}, **kw)
        return t["name"] if t else None

    def test_the_two_bearings_are_both_kept(self):
        player, chars, a, _ = self.world(world_yaw(PIXIS), 87.0, now=1.0)
        pixis = [c for c in chars if c["name"] == "Dot Pixis"][0]
        # first sight, no turn yet: the camera is the aim, the character's own facing is kept separately
        self.assertEqual(a["source"], "camera")
        self.assertAlmostEqual(pixis["bearing_deg"], ag.bearing_of(87.0, *PIXIS), delta=0.1)
        self.assertAlmostEqual(pixis["bearing_facing_deg"], 0.0, delta=0.1)
        self.assertEqual(player["camera_yaw_deg"], 87.0)
        self.assertEqual(a["camera_yaw_deg"], 87.0)

    def test_the_lone_character_pool_is_sorted_nearest_first(self):
        _, chars, _, _ = self.world(90.0, 87.0)
        self.assertEqual([c["name"] for c in chars], ["Dot Pixis", "Armin Arlert", "Mikasa Ackerman"])


def person(name, dist, bearing):
    return {"name": name, "unit": "0x" + name.encode().hex(), "dist_m": dist, "bearing_deg": bearing}


@aot3_testguard.here
class PickOrderTests(unittest.TestCase):
    """10 Dec 2026: F6 still talks when nobody is faced. Faced person first, then wider cones (60, 90 degrees), then simply the
    closest person within talk range, and only nobody within range gives nobody."""

    def pick(self, *people, **kw):
        t = ag.pick_target({"characters": list(people)}, **kw)
        return t

    def test_inside_a_wide_cone_the_angle_and_distance_score_decides(self):
        t = self.pick(person("Far", 7.5, 40.0), person("Wide", 1.0, 58.0))
        self.assertEqual(t["name"], "Wide")           # 58/60 + 1/8 = 1.09 against 40/60 + 7.5/8 = 1.60


class RescanTests(unittest.TestCase):
    """The unit rescan (25 s and more) ran inside the 0.3 s memory loop and froze the player and every bearing.
    It runs on its own thread now, after the first scan."""

    def test_the_async_rescan_clears_busy_when_it_works_and_when_it_fails(self):
        ag.units.update(busy=True, whole_due=0.0)
        with mock.patch.object(ag, "rescan") as rs:
            ag.rescan_async(object(), 1)
        rs.assert_called_once()
        self.assertFalse(ag.units["busy"])
        ag.units.update(busy=True, whole_due=0.0)
        with mock.patch.object(ag, "rescan", side_effect=OSError("gone")), mock.patch.object(ag, "log"):
            ag.rescan_async(object(), 1)
        self.assertFalse(ag.units["busy"])
        self.assertIsNone(ag.units["whole_due"])           # a failure does not retry every pass, the loss and load triggers ask again
        self.assertGreater(ag.units["refresh_due"], time.time())
        ag.units.update(busy=False, whole_due=None, refresh_due=0.0)
