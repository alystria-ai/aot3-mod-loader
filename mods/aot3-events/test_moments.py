"""Tests for the moment events of AOT3 Events (gap row 11, 18 Dec 2026): moment_started and moment_ended for a gift, a meal and a camp.
The snapshots are fake and carry the screen kind the way AOT3 Game State would tell it. UNCONFIRMED against the game, see agent-reports\\gap-game.md.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
import unittest

import aot3_events as ae
import events_policy as pol
from test_events import Run, mk


def moment_snap(kind, **kw):
    """A gameplay snapshot turned into a moment screen: Game State says screen menu, kind gift, dining or camping."""
    snap = mk("menu", **kw)
    snap["screen"]["kind"] = kind
    snap["screen"]["menu"] = kind
    return snap


class SlowMotionTests(unittest.TestCase):
    def service(self):
        """A service whose game runs. ask(speed, seconds) is one round with Game State answering that speed after that many seconds."""
        t, urls = [1000.0], []
        svc = ae.Service("http://gs", "no-folder", "no-folder", clock=lambda: t[0], sync_hooks=True, log=lambda m: None)
        svc.policy.feed(mk(), 990.0)
        svc.policy.feed(mk(), 995.0)
        self.assertTrue(svc.policy.running)

        def ask(speed, seconds=0.0):
            def fetch(url, timeout):
                urls.append(url.split("/speed?")[1])
                t[0] += seconds
                if speed == "gone":
                    raise OSError("not there")
                return {"time_scale": speed, "slow": speed is not None and speed < 0.95, "lowest": speed, "time": t[0]}
            svc.fetch = fetch
            return svc.speed_step()
        return svc, ask, urls, lambda: [(e["type"][12:], e["data"].get("factor", e["data"].get("length_s"))) for e in svc.bus.events]

    def test_nobody_wants_it_nothing_is_asked(self):
        svc, ask, urls, got = self.service()
        self.assertIsNone(ask(0.2))
        svc.want_speed({"calm_started"}, 25)
        self.assertIsNone(ask(0.2))
        svc.want_speed({"slow_motion_started"}, 25)
        self.assertEqual(ask(0.2), 0.0)
        self.assertEqual((urls, got()), (["slow=0&wait=20.0"], [("started", 0.2)]))
        svc.clock = lambda: 1e6                     # the caller is gone: the slow motion that runs is closed
        self.assertIsNone(ask(0.2))
        self.assertEqual([k for k, _ in got()], ["started", "ended"])

    def test_steps_and_short_gaps_are_one_slow_motion(self):
        svc, ask, urls, got = self.service()
        svc.want_speed(set(), 25)
        for speed, seconds in ((0.0011, 3), (1.0, 3), (0.2, 0.1), (1.0, 2), (1.0, 0.25)):
            ask(speed, seconds)
        self.assertEqual(got(), [("started", 0.0011), ("ended", 5.1)])
        self.assertEqual(svc.bus.events[-1]["data"]["lowest"], 0.0011)
        self.assertEqual(urls[1:3], ["slow=1&wait=20.0", "slow=0&wait=0.25"])

    def test_every_start_has_an_end(self):
        """Also when Game State goes away, a menu opens (no speed) or the flood cap holds starts back."""
        svc, ask, _, got = self.service()
        svc.want_speed(set(), 25)
        ask(0.5)
        self.assertEqual(ask("gone"), ae.SPEED_RETRY_S)
        for _ in range(40):
            for speed, seconds in ((0.5, 0.1), (None, 0.1), (None, 0.25)):
                ask(speed, seconds)
        kinds = [k for k, _ in got()]
        self.assertEqual(kinds, ["started", "ended"] * (len(kinds) // 2))
        self.assertEqual(len(kinds), 2 * pol.TUNING["flood_cap"])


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
