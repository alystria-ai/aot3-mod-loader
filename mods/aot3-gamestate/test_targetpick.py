"""Tests for who F6 talks to (targetpick.py and the camera_leads flag of aim.py), with synthetic unit lists.
No game. The people are made up: two neighbours who stand side by side, a generic soldier slightly nearer than a cast member, the
player's own unit in the list, and an aim that jitters. Fixes for the player reports on 0.1.11 (target stuck on the first of two
people, "Say to Toni Albrecht" for a cadet that was probably Krista) and for the finding of live round L31 (a soldier at 1.1 m beat
Pixis at 1.0 m beside him).
"""
import math
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
sys.path.insert(0, HERE)

import aot3_gamestate as ag  # noqa: E402
import aim  # noqa: E402
import targetpick as tp  # noqa: E402


def person(unit, dist, body, camera=None, **kw):
    """One character as Game State lists it, with the two bearings and the identity fields that matter here."""
    c = {"unit": unit, "name": kw.pop("name", unit), "dist_m": dist, "bearing_facing_deg": body,
         "bearing_camera_deg": body if camera is None else camera, "bearing_deg": body}
    c.update(kw)
    return c


def cast(unit, dist, body, camera=None, **kw):
    return person(unit, dist, body, camera, cast=unit, game_kind="cast", id_source="game", **kw)


def generic(unit, dist, body, camera=None, **kw):
    return person(unit, dist, body, camera, game_kind="generic", id_source="game", **kw)


def pick(chars, aim_info=None, keeper=None, now=10.0, **kw):
    snap = {"characters": chars}
    if aim_info is not None:
        snap["aim"] = aim_info
    return ag.pick_target(snap, now=now, keeper=keeper, **kw)


class IsNamedTests(unittest.TestCase):
    def test_who_counts_as_named(self):
        self.assertTrue(tp.is_named(cast("Pixis", 1, 0)))
        self.assertTrue(tp.is_named(person("a", 1, 0, game_kind="named", name="Thomas")))
        self.assertTrue(tp.is_named(person("a", 1, 0, id_source="manual", name="Historia")))
        self.assertFalse(tp.is_named(person("a", 1, 0, id_source="manual", name=None)))
        self.assertFalse(tp.is_named(generic("a", 1, 0)))
        self.assertFalse(tp.is_named(person("a", 1, 0, game_kind="titan")))
        self.assertFalse(tp.is_named(person("a", 1, 0)))           # a test person or an older Game State: nothing known


class CameraLeadsTests(unittest.TestCase):

    def test_a_load_that_moves_body_and_camera_in_one_pass_does_not_lead(self):
        a = aim.AimTracker()
        a.update(1.0, 90.0, 87.0)
        a.update(30.0, -120.0, 175.0)              # after an area change both readings jump together
        self.assertFalse(a.camera_leads())
        a.update(31.0, -120.0, 175.0)
        self.assertFalse(a.camera_leads())


class TwoNeighboursTests(unittest.TestCase):
    """A player's report: two people stand next to each other, the pick stays on the first although the player looks at the other."""

    def world(self, tracker, now, facing, cam_yaw):
        """The player at the origin, A at 1 m left and B at 1 m right, both 3 m ahead (z is ahead, x to the right)."""
        import numpy as np
        fx, fz = math.sin(math.radians(facing)), math.cos(math.radians(facing))
        me = (np.array([0.0, 0.0, 0.0]), (fx, fz), True)
        others = [(0xA, (np.array([-100.0, 0.0, 300.0]), (0.0, -1.0), False)),
                  (0xB, (np.array([100.0, 0.0, 300.0]), (0.0, -1.0), False))]
        names = {0xA: "Annie", 0xB: "Bertl"}
        _, chars, a = ag.compute_world(me, others, {"yaw_deg": cam_yaw}, tracker, now, lambda addr: names[addr])
        for c in chars:
            c["unit"] = c["name"]            # the test reads names, the world passes the address
        return {"characters": chars, "aim": a}

    YAW_A = math.degrees(math.atan2(-1.0, 3.0))      # the direction from the player to A
    YAW_B = math.degrees(math.atan2(1.0, 3.0))

    def test_a_camera_that_looks_at_nobody_falls_back_to_the_body(self):
        tr = aim.AimTracker()
        self.world(tr, 1.0, self.YAW_A, self.YAW_A)
        snap = self.world(tr, 3.0, self.YAW_A, 150.0)               # the mouse looks away from both
        self.assertTrue(snap["aim"]["camera_leads"])
        t = ag.pick_target(snap, now=3.0)
        self.assertEqual((t["name"], t["via"]), ("Annie", "body"))


class HoldTests(unittest.TestCase):
    """Two equal people and an aim that jitters between them must not flip the pick, a real turn must switch it."""

    def test_the_hold_ends_after_a_pause(self):
        keeper = tp.Keeper()
        pick([person("L", 3.0, 0.0), person("R", 3.0, 8.0)], keeper=keeper, now=10.0)         # L
        close = [person("L", 3.0, 6.0), person("R", 3.0, 2.5)]                                # R scores better by 0.11, inside the margin
        self.assertEqual(pick(close, keeper=keeper, now=10.5)["unit"], "L")                   # held
        self.assertEqual(pick(close, keeper=keeper, now=10.5 + tp.HOLD_S + 0.1)["unit"], "R")  # a later press is scored fresh

    def test_a_clock_that_went_back_forgets_the_hold(self):
        keeper = tp.Keeper()
        keeper.remember("L", 100.0)
        self.assertIsNone(keeper.incumbent(50.0))

    def test_the_hold_is_renewed_while_the_incumbent_keeps_winning(self):
        keeper = tp.Keeper()
        for i in range(10):
            pick([person("L", 3.0, 0.0), person("R", 3.0, 8.0)], keeper=keeper, now=10.0 + i * 0.3)
        t = pick([person("L", 3.0, 4.0), person("R", 3.0, 0.0)], keeper=keeper, now=10.0 + 9 * 0.3 + 0.5)
        self.assertEqual((t["unit"], t.get("held")), ("L", True))


class NamedPreferenceTests(unittest.TestCase):

    def test_dark_report_a_generic_cadet_next_to_krista(self):
        t = pick([generic("cadet", 2.0, 2.0), cast("Historia", 2.4, 12.0)])
        self.assertEqual(t["unit"], "Historia")

    def test_apart_m_is_the_ground_distance(self):
        a, b = person("a", 3.0, -10.0), person("b", 3.0, 10.0)
        self.assertAlmostEqual(tp._apart_m(a, b, tp._body), 2 * 3.0 * math.sin(math.radians(10.0)), places=6)
        self.assertAlmostEqual(tp._apart_m(person("a", 2.0, 5.0), person("b", 3.0, 5.0), tp._body), 1.0, places=6)


class PlayerUnitTests(unittest.TestCase):

    def test_the_player_game_kind_never_wins(self):
        t = pick([person("me", 0.2, 0.0, game_kind="player"), cast("Pixis", 5.0, 20.0)])
        self.assertEqual(t["unit"], "Pixis")


class UnchangedRulesTests(unittest.TestCase):
    """The order of the cones, the range and the fallback flags stay as they were."""

    def test_a_widened_and_a_closest_pick_still_carry_the_fallback_flag(self):
        t = pick([person("Side", 3.0, 70.0)])
        self.assertEqual((t["pick"], t["fallback"], t["cone_deg"]), ("widened", True, 90.0))
        t = pick([person("Behind", 3.0, 170.0)])
        self.assertEqual((t["pick"], t["fallback"], t["cone_deg"]), ("closest", True, 180.0))
