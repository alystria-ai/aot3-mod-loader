"""Tests for the moment events of AOT3 Events (gap row 11, 18 Dec 2026): moment_started and moment_ended for a gift, a meal and a camp.
The snapshots are fake and carry the screen kind the way AOT3 Game State would tell it. UNCONFIRMED against the game, see agent-reports\\gap-game.md.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
import unittest

import events_policy as pol
from test_events import Run, mk


def moment_snap(kind, **kw):
    """A gameplay snapshot turned into a moment screen: Game State says screen menu, kind gift, dining or camping."""
    snap = mk("menu", **kw)
    snap["screen"]["kind"] = kind
    snap["screen"]["menu"] = kind
    return snap


class MomentEventTests(unittest.TestCase):
    def test_each_moment_starts_and_ends(self):
        for kind in ("gift", "dining", "camping"):
            r = Run().boot(mk(location="Corps Headquarters"))
            r.hold(mk(location="Corps Headquarters"), 3)       # the area is confirmed after a moment on the gameplay screen
            r.hold(moment_snap(kind, location="Corps Headquarters"), 4)
            started = r.of("moment_started")
            self.assertEqual(len(started), 1, kind)
            self.assertEqual(started[0]["data"]["moment"], kind)
            self.assertEqual(r.of("moment_ended"), [])
            r.hold(mk(location="Corps Headquarters"), 4)
            ended = r.of("moment_ended")
            self.assertEqual(len(ended), 1, kind)
            self.assertEqual(ended[0]["data"]["moment"], kind)
            self.assertGreater(ended[0]["data"]["duration_s"], 2.0)
            self.assertEqual(ended[0]["data"]["area"], "Corps Headquarters")

    def test_one_moment_changing_into_another_ends_the_first(self):
        r = Run().boot()
        r.hold(moment_snap("dining"), 4)
        r.hold(moment_snap("camping"), 4)
        self.assertEqual([e["data"]["moment"] for e in r.of("moment_ended")], ["dining"])
        self.assertEqual([e["data"]["moment"] for e in r.of("moment_started")], ["dining", "camping"])

    def test_the_game_stopping_forgets_a_moment(self):
        r = Run().boot()
        r.hold(moment_snap("gift"), 4)
        r.hold(mk(game=False), 5)
        self.assertEqual(r.types().count("game_stopped"), 1)
        self.assertEqual(r.of("moment_ended"), [])
        self.assertFalse(r.p.view(r.now)["moment"]["active"])

    def test_the_event_types_and_the_setting(self):
        self.assertIn("moment_started", pol.EVENT_TYPES)
        self.assertIn("moment_ended", pol.EVENT_TYPES)
        self.assertTrue(pol.make_config({})["moment_events"])
        self.assertFalse(pol.make_config({"moment_events": False})["moment_events"])
        self.assertTrue(pol.make_config({"moment_events": "no"})["moment_events"])      # a wrong type falls back to the default
