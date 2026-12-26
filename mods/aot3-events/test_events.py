"""Tests for AOT3 Events (events_policy.py and aot3_events.py).
Everything runs on a fake clock, fake Game State snapshots, temp folders and random free ports. The long poll,
the webhooks and the service process use tiny real HTTP servers made here. No game, no Game State, no key.
The replay test uses fixtures\\trost_town.json when it is there (it is not part of the release zip).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aot3_testguard import here  # noqa: E402  first, it keeps the tests off the live data folder
import aot3_testhttp as testhttp  # noqa: E402
import json
import socket
import subprocess
import tempfile
import threading
import time
import unittest

import aot3_events as ae
import events_policy as pol

HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------- helpers
STAGES = {"Corps Headquarters": 30, "Training Area": 31, "South Wall Maria Territory": 40}
_MISSION_IDS, _STAGE_IDS = {}, {}


def mission_id_of(task):
    """A fixed mission id for a task text, so a test can say "this task" and get the same id every time."""
    return _MISSION_IDS.setdefault(task, 2000 + len(_MISSION_IDS))


def stage_id_of(name):
    return STAGES.get(name) or _STAGE_IDS.setdefault(name, 100 + len(_STAGE_IDS))


def mk(stype="gameplay", game=True, objective=None, location=None, line=None, gas=None, chars=None, player=True,
       distance=None, mission_id=None, stage_id=None):
    """A Game State /state snapshot. chars: list of (name or None, dist_m) or (name, dist_m, unit).
    objective is the task text of a mission (the mission id is made from it), location the name of a stage (the stage id is
    made from it), or pass mission_id and stage_id (a stage with no name) yourself."""
    scr = {"screen": stype}
    for k, v in (("objective", objective), ("location", location), ("last_line", line),
                 ("gas", gas), ("distance_m", distance)):
        if v is not None:
            scr[k] = v
    out = []
    for i, c in enumerate(chars or []):
        name, d = c[0], c[1]
        unit = c[2] if len(c) > 2 else ("u_%s" % name if name else "u%d" % i)
        out.append({"unit": unit, "name": name, "dist_m": d, "bearing_deg": 0.0, "dy_m": 0.0})
    snap = {"version": "0.1.0", "game": game, "screen": scr, "lines": [],
            "player": {"pos": [0, 0, 0], "facing_deg": 0.0} if player else {}, "characters": out,
            "build": {"supported": True, "label": "test build"}}
    if objective is not None:
        snap["mission_id"] = mission_id_of(objective) if mission_id is None else mission_id
        snap["mission"] = {"id": snap["mission_id"], "task": objective}
    elif mission_id is not None:
        snap["mission_id"] = mission_id
    if location is not None:
        snap["stage_id"] = stage_id_of(location) if stage_id is None else stage_id
        snap["location"] = location
    elif stage_id is not None:
        snap["stage_id"] = stage_id
        snap["location"] = None
    return snap


def crowd(n, d=20.0):
    return [(None, d + i, "c%d" % i) for i in range(n)]


def titans():
    """Two units the game named as titans, a direct sign of a battle."""
    return [("Titan", 30.0, "t1"), ("Titan", 35.0, "t2")]


class Run:
    """A policy on a fake clock that remembers every event."""

    def __init__(self, config=None, tuning=None, t0=1000.0):
        self.p = pol.Policy(config, tuning)
        self.now = t0
        self.events = []

    def feed(self, snap, alive=None):
        ev = self.p.feed(snap, self.now, alive)
        self.events += ev
        return ev

    def hold(self, snap, seconds, step=0.5, alive=None):
        end = self.now + seconds
        while self.now < end - 1e-9:
            self.now += step
            self.feed(snap, alive)

    def boot(self, snap=None):
        snap = snap or mk()
        self.feed(snap)
        self.hold(snap, 2.5)
        assert self.types()[:1] == ["game_started"], self.types()
        return self

    def types(self):
        return [e["type"] for e in self.events]

    def of(self, typ):
        return [e for e in self.events if e["type"] == typ]

    def mark(self):
        return len(self.events)

    def since(self, m):
        return [e["type"] for e in self.events[m:]]


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def get(port, path, timeout=10):
    status, out, _ = testhttp.request(port, "GET", path, timeout=timeout)
    return status, out.decode() if isinstance(out, bytes) else out


# ---------------------------------------------------------------- policy: game, screen, text
class GameTests(unittest.TestCase):
    def test_an_answer_that_comes_back_resets_the_silence_clock(self):
        r = Run().boot()
        r.hold(None, 100)
        r.hold(mk(), 1.0)
        r.hold(None, 100)
        self.assertNotIn("game_stopped", r.types())

    def test_stop_ends_battle_and_calm_first_and_forgets_everything(self):
        r = Run().boot(mk(location="Trost District: Atop the Wall"))
        snap = mk(location="Trost District: Atop the Wall", gas=1.0, chars=titans())
        r.hold(snap, 40)  # a battle starts and titans keep it going
        self.assertIn("battle_started", r.types())
        m = r.mark()
        r.hold(mk(game=False), 5)
        self.assertEqual(r.since(m), ["battle_ended", "game_stopped"])
        self.assertEqual(r.of("battle_ended")[0]["data"]["reason"], "game_stopped")
        self.assertEqual(r.p.view()["area"], None)
        # the same area after a restart is announced again, with previous null
        r.hold(mk(location="Trost District: Atop the Wall"), 6)
        self.assertEqual(r.of("area_changed")[-1]["data"]["previous"], None)
        self.assertEqual(len(r.of("area_changed")), 2)


class AreaObjectiveTests(unittest.TestCase):
    AREA = "Trost District: Atop the Wall"

    def test_a_stage_that_flickers_for_half_a_second_is_dropped(self):
        r = Run().boot()
        r.hold(mk(location=self.AREA), 5)
        r.hold(mk(location="Wall Rose: Inner Gate"), 0.5)
        r.hold(mk(location=self.AREA), 5)
        self.assertEqual(len(r.of("area_changed")), 1)

    def test_a_stage_without_a_number_has_no_area(self):
        """As recorded in a real battle: a load, then no stage and no mission number, then the hub again."""
        r = Run().boot()
        hub = mk(location=self.AREA, objective="Talk with Commander Pixis")
        for snap, seconds, area in ((hub, 5, self.AREA), (mk(stype="loading_card"), 20, self.AREA), (mk(), 2, self.AREA), (mk(), 5, None),
                                    (mk(stype="pause_menu"), 5, None), (hub, 5, self.AREA)):
            r.hold(snap, seconds)
            self.assertEqual((r.p.view()["area"], r.p.view()["objective"]), (area, area and "Talk with Commander Pixis"))
        self.assertEqual(r.of("objective_changed"), [])

    def test_a_game_restart_forgets_the_task_and_the_next_first_reading_is_a_baseline_again(self):
        r = Run().boot()
        r.hold(mk(objective="Talk with Commander Pixis"), 5)
        r.hold(mk(game=False), 6)
        r.hold(mk(objective="Go after Zeke"), 8)
        self.assertEqual(r.of("objective_changed"), [])
        self.assertEqual(r.p.view()["objective"], "Go after Zeke")


# ---------------------------------------------------------------- policy: units
class UnitTests(unittest.TestCase):
    def test_unit_leaves_after_three_seconds_gone(self):
        r = Run().boot()
        r.hold(mk(chars=[("Mikasa", 5.0)]), 5)
        r.hold(mk(), 2.5)
        self.assertEqual(r.of("unit_left"), [])
        r.hold(mk(), 1.0)
        ev = r.of("unit_left")
        self.assertEqual([e["data"]["name"] for e in ev], ["Mikasa"])
        self.assertEqual(ev[0]["data"]["last_dist_m"], 5.0)

    def test_flicker_does_not_spam(self):
        r = Run().boot()
        r.hold(mk(chars=[("Armin", 5.0)]), 5)
        for _ in range(10):  # in and out every 2 s for 40 s
            r.hold(mk(), 2.0)
            r.hold(mk(chars=[("Armin", 5.0)]), 2.0)
        self.assertEqual(r.types().count("unit_left"), 0)
        self.assertEqual(r.types().count("unit_appeared"), 1)

    def test_only_named_units_count(self):
        r = Run().boot()
        r.hold(mk(chars=[(None, 5.0, "a"), ("Garrison soldier", 6.0, "b"), ("Survey Corps soldier", 7.0, "c"),
                         ("Titan", 8.0, "d"), ("", 9.0, "e"), ("cadet", 9.0, "f")]), 10)
        self.assertEqual(r.of("unit_appeared"), [])


# ---------------------------------------------------------------- policy: squad
class SquadTests(unittest.TestCase):
    PAIR = [("Mikasa", 5.0), ("Armin", 8.0)]

    def test_two_named_within_15_m_for_10_s(self):
        r = Run().boot()
        r.hold(mk(chars=self.PAIR), 9.0)
        self.assertEqual(r.of("squad_formed"), [])
        r.hold(mk(chars=self.PAIR), 1.5)
        ev = r.of("squad_formed")
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["data"]["members"], ["Armin", "Mikasa"])
        self.assertEqual(r.p.view()["squad"]["members"], ["Armin", "Mikasa"])
        r.hold(mk(chars=self.PAIR), 60)
        self.assertEqual(len(r.of("squad_formed")), 1)

    def test_a_short_loss_does_not_dissolve(self):
        r = Run().boot()
        r.hold(mk(chars=self.PAIR), 12)
        r.hold(mk(chars=[("Mikasa", 80.0), ("Armin", 90.0)]), 10)
        r.hold(mk(chars=self.PAIR), 10)
        self.assertIsNotNone(r.p.view()["squad"])
        self.assertEqual(len(r.of("squad_formed")), 1)


# ---------------------------------------------------------------- policy: calm
class CalmTests(unittest.TestCase):
    def quiet_start(self):
        r = Run().boot()
        r.hold(mk(), 19)
        self.assertEqual(r.of("calm_started"), [])
        return r

    def test_calm_after_20_quiet_seconds(self):
        r = self.quiet_start()
        r.hold(mk(), 2)
        ev = r.of("calm_started")
        self.assertEqual(len(ev), 1)
        self.assertGreaterEqual(ev[0]["data"]["quiet_s"], 20)
        self.assertTrue(r.p.view()["calm"]["active"])
        r.hold(mk(), 120)
        self.assertEqual(len(r.of("calm_started")), 1)

    def test_calm_seconds_setting(self):
        r = Run({"calm_seconds": 5}).boot()
        r.hold(mk(), 5.5)
        self.assertEqual(len(r.of("calm_started")), 1)

    def test_calm_data_has_area_objective_and_who_is_near(self):
        r = Run({"calm_seconds": 8}).boot()
        s = mk(location="Trost District: Atop the Wall", objective="Go after Zeke", chars=[("Mikasa", 4.0)])
        r.hold(s, 15)
        d = r.of("calm_started")[0]["data"]
        self.assertEqual((d["area"], d["objective"], d["near"]), ("Trost District: Atop the Wall", "Go after Zeke", ["Mikasa"]))

    def test_gas_drop_ends_calm(self):
        r = Run().boot()
        r.hold(mk(gas=0.9), 25)
        r.hold(mk(gas=0.6), 1.0)
        self.assertEqual(r.of("calm_ended")[0]["data"]["reason"], "gas_drop")

    def test_fast_unit_change_blocks_calm(self):
        r = Run().boot()
        r.hold(mk(), 25)
        r.hold(mk(chars=crowd(4)), 1.0)  # four units enter the 40 m ring at once
        self.assertEqual(r.of("calm_ended")[0]["data"]["reason"], "churn")


# ---------------------------------------------------------------- policy: battle
class BattleTests(unittest.TestCase):
    def test_crowd_plus_bars_is_a_low_confidence_battle_after_3_s(self):
        r = Run().boot()
        s = mk(gas=1.0, chars=crowd(6))
        r.hold(s, 2.5)
        self.assertEqual(r.of("battle_started"), [])
        r.hold(s, 2.0)
        ev = r.of("battle_started")
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["data"]["confidence"], "low")
        self.assertIn("crowd", ev[0]["data"]["signals"])
        v = r.p.view()["battle"]
        self.assertEqual((v["active"], v["confidence"]), (True, "low"))

    def test_a_gas_drop_alone_is_no_battle_and_there_is_no_hp_signal(self):
        """The game gives no player hp. A drop of the gas bar is one point plus one of context, under the start score of 3."""
        r = Run().boot()
        r.hold(mk(gas=0.9), 3)
        r.hold(mk(gas=0.5), 1.0)
        r.hold(mk(gas=0.5), 30)
        self.assertEqual(r.of("battle_started"), [])
        self.assertNotIn("hp_drop", r.p.view()["battle"]["signals"])
        self.assertFalse(hasattr(pol, "ObjectiveTracker") or hasattr(pol, "TextTracker"))

    def test_low_confidence_battle_is_upgraded_in_place(self):
        r = Run().boot()
        r.hold(mk(gas=1.0, chars=crowd(6)), 5)
        self.assertEqual(r.p.view()["battle"]["confidence"], "low")
        r.hold(mk(gas=1.0, chars=crowd(6) + titans()), 1.0)
        self.assertEqual(r.p.view()["battle"]["confidence"], "high")
        r.hold(mk(gas=1.0), 45)
        self.assertEqual(r.of("battle_ended")[0]["data"]["confidence"], "high")

    def test_a_hub_crowd_with_bars_is_no_battle(self):
        """A low confidence battle began after every hub load (crowd, churn and the gas bar in a town)."""
        for stage in (1, 30, 31):
            r = Run().boot()
            r.hold(mk(gas=1.0, chars=crowd(8), stage_id=stage), 120)
            self.assertEqual(r.of("battle_started"), [], stage)
            self.assertEqual(r.p.view()["battle"]["crowd_held"], "hub")

    def test_a_battle_ends_soon_after_the_way_back_to_a_hub(self):
        """It stayed on for 22 s in the hub. A battle that began in the hub itself keeps the usual end time."""
        for began, seconds, ended in ((None, 5, ["hub"]), (30, 5, []), (30, 30, ["quiet"])):
            r = Run(tuning={"churn_limit": 99}).boot()
            r.hold(mk(gas=1.0, chars=titans(), stage_id=began), 10)
            self.assertEqual(len(r.of("battle_started")), 1)
            r.hold(mk(gas=1.0, stage_id=30), seconds)
            self.assertEqual([e["data"]["reason"] for e in r.of("battle_ended")], ended)

    def test_after_the_crowd_was_gone_for_the_end_time_a_crowd_may_start_a_battle_again(self):
        r = Run(tuning={"churn_limit": 99}).boot()
        r.hold(mk(gas=1.0, chars=crowd(7)), 40)
        self.assertEqual(len(r.of("battle_ended")), 1)
        r.hold(mk(gas=1.0), 25)
        r.hold(mk(gas=1.0, chars=crowd(7)), 6)
        self.assertEqual(len(r.of("battle_started")), 2)

    def test_a_direct_sign_holds_a_battle(self):
        r = Run(tuning={"churn_limit": 99}).boot()
        r.hold(mk(gas=1.0, chars=titans()), 100)
        self.assertEqual(len(r.of("battle_started")), 1)
        self.assertEqual(r.of("battle_ended"), [])                 # named titans near: the battle goes on
        # new subtitle lines that talk about titans every 10 s do the same for a crowd
        r2 = Run(tuning={"churn_limit": 99}).boot()
        r2.hold(mk(gas=1.0, chars=crowd(6)), 6)
        self.assertEqual(len(r2.of("battle_started")), 1)
        lines = ["Hange: The Titans are close!", "Levi: Cut them down, now!", "Hange: Another titan, left!", "Levi: Keep moving, titans!"]
        for i in range(8):
            r2.hold(mk(gas=1.0, chars=crowd(6), line=lines[i % 4]), 5)
            r2.hold(mk(gas=1.0, chars=crowd(6)), 5)
        self.assertEqual(r2.of("battle_ended"), [])


class SafetyTests(unittest.TestCase):
    def test_make_config_clamps_and_ignores_junk(self):
        c = pol.make_config({"calm_seconds": 99999, "poll_hz": 50, "unit_debounce_s": "x", "battle_events": "yes",
                             "squad_radius_m": -3, "nonsense": 1, "webhooks": False})
        self.assertEqual((c["calm_seconds"], c["poll_hz"], c["unit_debounce_s"], c["battle_events"], c["squad_radius_m"]),
                         (300, 2.0, 3, True, 5))
        self.assertFalse(c["webhooks"])
        self.assertNotIn("nonsense", c)
        self.assertEqual(pol.make_config(None), pol.make_config({}))

    def test_odd_snapshots_do_not_crash(self):
        r = Run().boot()
        for snap in ({}, {"game": True}, {"game": True, "screen": "gameplay"}, {"game": True, "screen": None, "characters": None},
                     {"game": True, "player": {"pos": 1}, "characters": [{"name": "Mikasa"}, {"dist_m": "far"}, {}]},
                     {"game": True, "screen": {"screen": "gameplay", "player_hp": "high", "objective": 5, "location": ["x"]}}):
            r.hold(snap, 2)


# ---------------------------------------------------------------- the service
class FakeGS:
    def __init__(self):
        self.snap = mk(game=False)
        self.down = False
        self.calls = []

    def __call__(self, url, timeout=2.0):
        self.calls.append(url)
        if self.down:
            raise ConnectionRefusedError("[WinError 10061] nothing is listening")
        return json.loads(json.dumps(self.snap))


class ServiceCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aot3 events test ")
        self.data = os.path.join(self.tmp, "data")
        self.mods = os.path.join(self.tmp, "mods")
        os.makedirs(self.data)
        os.makedirs(self.mods)
        self.gs = FakeGS()
        self.clk = [5000.0]
        self.alive = [None]       # what the game process check says (None: cannot tell, the answer before L36)
        self.posts = []
        self.logs = []
        self.svc = self.make()

    def make(self, **kw):
        kw.setdefault("game_alive", lambda: self.alive[0])
        svc = ae.Service("http://127.0.0.1:1", self.data, self.mods, fetch=self.gs, post=self.fake_post,
                         clock=lambda: self.clk[0], sync_hooks=True, log=self.logs.append, **kw)
        return svc

    def fake_post(self, url, body, timeout):
        self.posts.append((url, json.loads(body), timeout))

    def tearDown(self):
        self.svc.stop()
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_for(self, seconds, snap=None):
        """tick the service for fake seconds, returns the delays it asked for"""
        if snap is not None:
            self.gs.snap = snap
        end, delays = self.clk[0] + seconds, []
        while self.clk[0] < end - 1e-9:
            d = self.svc.tick()
            delays.append(d)
            self.clk[0] += d
        return delays

    def write_sub(self, mod, obj):
        d = os.path.join(self.mods, mod)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "events.subscribe.json"), "w", encoding="utf-8") as f:
            json.dump(obj, f)


class PollingTests(ServiceCase):
    def test_a_change_speeds_it_up_again(self):
        self.run_for(100, mk())
        self.assertEqual(self.svc.delay(self.clk[0]), 2.0)
        self.run_for(3, mk(objective="Go after Zeke"))
        self.assertEqual(self.svc.delay(self.clk[0]), 0.5)

    def test_poll_hz_setting_and_reload(self):
        self.run_for(3, mk())
        with open(os.path.join(self.data, ae.STORE), "w") as f:
            json.dump({"poll_hz": 1, "calm_seconds": 7}, f)
        self.run_for(8, mk())  # the file is looked at every 5 s
        self.assertEqual(self.svc.cfg["calm_seconds"], 7)
        self.assertEqual(self.svc.policy.cfg["calm_seconds"], 7)
        self.assertEqual(self.svc.delay(self.clk[0]), 1.0)

    def test_a_broken_settings_file_gives_defaults_and_a_note(self):
        with open(os.path.join(self.data, ae.STORE), "w") as f:
            f.write("{not json")
        self.run_for(1, mk())
        self.assertEqual(self.svc.cfg, pol.make_config({}))
        self.assertIn("unreadable", self.svc.health()["settings_problem"])
        self.assertTrue(any("unreadable" in m for m in self.logs))


class GameStateDownTests(ServiceCase):
    def test_backs_off_reports_and_stays_quiet(self):
        self.gs.down = True
        d = self.run_for(120)
        self.assertEqual(d[:6], [2, 4, 8, 16, 30, 30])
        h = self.svc.health()
        self.assertFalse(h["gamestate"]["up"])
        self.assertIn("ConnectionRefusedError", h["gamestate"]["error"])
        self.assertEqual(h["gamestate"]["retry_in_s"], 30)
        n = self.svc.now_view()
        self.assertFalse(n["gamestate"]["up"])
        self.assertFalse(n["game"])
        self.assertEqual(self.svc.bus.last_id, 0)
        self.assertEqual(len([m for m in self.logs if "not reachable" in m]), 1)
        self.assertIn("NOT reachable", self.svc.status_text())

    def test_recovers_and_logs_it(self):
        self.gs.down = True
        self.run_for(20)
        self.gs.down = False
        d = self.run_for(5, mk())
        self.assertTrue(self.svc.health()["gamestate"]["up"])
        self.assertEqual(d[-1], 0.5)
        self.assertTrue(any("reachable again" in m for m in self.logs))

    def test_l36_game_state_silent_for_72_s_while_the_game_runs_sends_nothing(self):
        """The L36 case: 72 s without an answer from Game State, AOT3.exe runs. No game_stopped, no new game_started, and the retries come soon."""
        self.run_for(10, mk())
        before = self.svc.bus.last_id
        self.alive[0] = True
        self.gs.down = True
        delays = self.run_for(72)
        self.assertEqual(self.svc.bus.last_id, before)
        self.assertTrue(self.svc.policy.running)
        self.assertLessEqual(max(delays), ae.BACKOFF_ALIVE_MAX_S)
        h = self.svc.health()["gamestate"]
        self.assertTrue(h["slow"])
        self.assertIs(h["game_process"], True)
        self.assertFalse(h["up"])
        self.assertIn("slow", self.svc.status_text())
        self.assertTrue(any("is slow" in m for m in self.logs))
        self.gs.down = False
        self.run_for(10, mk())
        self.assertFalse(self.svc.health()["gamestate"]["slow"])
        self.assertNotIn("game_stopped", [e["type"] for e in self.svc.bus.get(0)[0]])
        self.assertEqual([e["type"] for e in self.svc.bus.get(0)[0]].count("game_started"), 1)


class WebhookTests(ServiceCase):
    def test_parse_subscription(self):
        ok, note = ae.parse_subscription({"mod": "a", "url": "http://127.0.0.1:9000/e", "types": ["calm_started"]})
        self.assertEqual((ok["types"], note), (["calm_started"], ""))
        ok, _ = ae.parse_subscription({"mod": "a", "url": "http://localhost:9000/e"})
        self.assertEqual(ok["types"], [])
        ok, note = ae.parse_subscription({"mod": "a", "url": "http://127.0.0.1:9000/", "types": ["calm_started", "nope"]})
        self.assertEqual(ok["types"], ["calm_started"])
        self.assertIn("nope", note)
        for bad in ({"mod": "a", "url": "http://example.com/e"}, {"mod": "a", "url": "https://127.0.0.1:9000/e"},
                    {"mod": "a", "url": "http://127.0.0.1/e"}, {"mod": "a", "url": "http://u:p@127.0.0.1:9/e"},
                    {"mod": "a", "url": "http://192.168.1.5:9000/e"}, {"mod": "a", "url": "http://127.0.0.1:99999/e"},
                    {"url": "http://127.0.0.1:9000/e"}, {"mod": "a"}, {"mod": "a", "url": "http://127.0.0.1:9/e", "types": "all"},
                    {"mod": "a", "url": "http://127.0.0.1:9/e", "types": ["nope"]}, [], "x"):
            self.assertIsNone(ae.parse_subscription(bad)[0], bad)

    def test_events_are_posted_and_filtered_by_type(self):
        self.write_sub("mod-a", {"mod": "mod-a", "url": "http://127.0.0.1:9101/in", "types": ["area_changed"]})
        self.write_sub("mod-b", {"mod": "mod-b", "url": "http://127.0.0.1:9102/in"})
        self.run_for(6, mk(location="Trost District: Atop the Wall", objective="Report to the wall"))
        self.run_for(10, mk(location="Trost District: Atop the Wall", objective="Go after Zeke"))
        a = [p for p in self.posts if p[0].endswith(":9101/in")]
        b = [p for p in self.posts if p[0].endswith(":9102/in")]
        self.assertEqual([p[1]["type"] for p in a], ["area_changed"])
        self.assertEqual([p[1]["type"] for p in b], ["game_started", "area_changed", "objective_changed"])
        ev = a[0][1]
        self.assertEqual(sorted(ev), ["data", "id", "t", "type"])
        self.assertEqual(a[0][2], 2.0)  # the timeout
        self.assertEqual(ev["id"], 2)

    def test_non_local_url_is_refused_and_reported(self):
        self.write_sub("mod-x", {"mod": "mod-x", "url": "http://example.com/in"})
        self.run_for(10, mk())
        self.assertEqual(self.posts, [])
        self.assertEqual(self.svc.health()["subscribers"], [])
        self.assertTrue(self.svc.health()["subscriber_problems"])

    def test_a_list_of_subscriptions_in_one_file(self):
        self.write_sub("mod-a", [{"mod": "a1", "url": "http://127.0.0.1:9101/x"}, {"mod": "a2", "url": "http://127.0.0.1:9102/x"}])
        self.run_for(4, mk())
        self.assertEqual(sorted(s["mod"] for s in self.svc.health()["subscribers"]), ["a1", "a2"])


class RealWebhookTests(unittest.TestCase):
    """Real HTTP: a receiver that answers, a receiver that hangs, and a closed port. Threaded delivery."""

    def sub(self, port, logs):
        s = ae.Subscribers(tempfile.gettempdir(), log=logs.append)
        s.subs[("m", "u")] = ae.Subscriber({"mod": "m", "url": "http://127.0.0.1:%d/in" % port, "types": []}, ae.http_post, logs.append, False)
        self.addCleanup(s.stop)
        return s

    def wait_for(self, cond, timeout=8.0):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.02)
        return False

    def test_closed_port_is_dropped_and_logged_once(self):
        port = free_port()
        logs = []
        s = self.sub(port, logs)
        sub = list(s.subs.values())[0]
        for i in range(2):  # a refused connect can take a second or two on Windows
            s.dispatch([{"id": i, "type": "calm_started", "t": 1.0, "data": {}}])
        self.assertTrue(self.wait_for(lambda: sub.dropped == 2, 20))
        self.assertEqual(len(logs), 1)


class HttpTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.srv = ae.make_server(self.svc, 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def fill(self):
        self.run_for(10, mk(location="Trost District: Atop the Wall", objective="Report to the wall", chars=[("Mikasa", 4.0)]))
        self.run_for(30, mk(location="Trost District: Atop the Wall", objective="Go after Zeke", chars=[("Mikasa", 4.0)]))

    def test_health_now_status(self):
        self.fill()
        code, h = get(self.port, "/health")
        self.assertEqual((code, h["ok"], h["version"], h["gamestate"]["up"]), (200, True, ae.VERSION, True))
        self.assertEqual(h["settings"]["calm_seconds"], 20)
        code, n = get(self.port, "/now")
        self.assertEqual(code, 200)
        self.assertEqual((n["area"], n["objective"], n["screen"], n["game"]),
                         ("Trost District: Atop the Wall", "Go after Zeke", "gameplay", True))
        self.assertEqual(sorted(n), ["area", "battle", "calm", "game", "gamestate", "last_event_id", "moment", "objective",
                                     "screen", "slow_motion", "squad", "time", "units"])
        self.assertEqual(n["units"], ["Mikasa"])
        self.assertEqual(n["battle"]["active"], False)
        self.assertEqual(n["last_event_id"], self.svc.bus.last_id)
        code, text = get(self.port, "/status")
        self.assertIn("Area: Trost District: Atop the Wall", text)
        self.assertEqual(get(self.port, "/nope")[0], 404)

    def test_events_since_types_limit(self):
        self.fill()
        code, out = get(self.port, "/events")
        self.assertEqual(code, 200)
        ids = [e["id"] for e in out["events"]]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(out["last_id"], ids[-1])
        self.assertTrue(out["gamestate_up"])
        _, out2 = get(self.port, "/events?since=%d" % ids[1])
        self.assertEqual([e["id"] for e in out2["events"]], ids[2:])
        _, out3 = get(self.port, "/events?types=area_changed,objective_changed")
        self.assertEqual({e["type"] for e in out3["events"]}, {"area_changed", "objective_changed"})
        _, out4 = get(self.port, "/events?limit=2")
        self.assertEqual(len(out4["events"]), 2)
        _, out5 = get(self.port, "/events?types=calm_started,bogus")
        self.assertEqual(out5["unknown_types"], ["bogus"])
        self.assertEqual({e["type"] for e in out5["events"]}, {"calm_started"})
        self.assertEqual(get(self.port, "/events?since=abc")[0], 400)
        self.assertEqual(get(self.port, "/events?wait=abc")[0], 400)

    def test_a_cursor_from_before_a_restart_starts_over(self):
        self.fill()
        _, out = get(self.port, "/events?since=9999")
        self.assertTrue(out["reset"])
        self.assertEqual(out["events"][0]["id"], 1)

    def test_long_poll_returns_as_soon_as_an_event_comes(self):
        self.fill()
        last = self.svc.bus.last_id
        threading.Timer(0.5, lambda: self.svc.bus.publish([{"type": "calm_started", "t": 1.0, "data": {"x": 1}}])).start()
        t0 = time.time()
        _, out = get(self.port, "/events?since=%d&wait=20" % last)
        dt = time.time() - t0
        self.assertEqual([e["type"] for e in out["events"]], ["calm_started"])
        self.assertGreaterEqual(dt, 0.4)
        self.assertLess(dt, 5.0)

    def test_stopping_the_service_wakes_waiting_clients(self):
        res = []
        t = threading.Thread(target=lambda: res.append(get(self.port, "/events?wait=20")))
        t.start()
        time.sleep(0.4)
        t0 = time.time()
        self.svc.stop()
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertLess(time.time() - t0, 3.0)


# ---------------------------------------------------------------- the real process
class ProcessTests(unittest.TestCase):
    def start(self, port, gs_port, tmp):
        args = [sys.executable, os.path.join(HERE, "aot3_events.py"), "--port", str(port), "--gamestate",
                "http://127.0.0.1:%d" % gs_port, "--data", tmp, "--mods-dir", tmp]
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW: nothing may flash on screen
        p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags, cwd=tmp)
        self.addCleanup(lambda: (p.kill(), p.wait(5), p.stdout.close(), p.stderr.close()))
        return p

    def test_starts_and_reports_game_state_down_cleanly(self):
        tmp = tempfile.mkdtemp(prefix="aot3 events proc ")
        port, gs_port = free_port(), free_port()
        self.start(port, gs_port, tmp)
        h = None
        end = time.time() + 15
        while time.time() < end:
            try:
                _, h = get(port, "/health", 2)
                if h["gamestate"]["error"]:
                    break
            except OSError:
                pass
            time.sleep(0.2)
        self.assertIsNotNone(h)
        self.assertTrue(h["ok"])
        self.assertFalse(h["gamestate"]["up"])
        self.assertTrue(h["gamestate"]["error"])
        self.assertEqual(h["last_event_id"], 0)
        _, n = get(port, "/now")
        self.assertFalse(n["game"])
        self.assertFalse(n["calm"]["active"])
        _, out = get(port, "/events?since=now&wait=0.2")
        self.assertEqual(out["events"], [])
        self.assertFalse(out["gamestate_up"])
        self.assertTrue(os.path.exists(os.path.join(tmp, "logs", "aot3-events.log")))

    def test_second_copy_on_the_same_port_exits_with_a_clear_message(self):
        tmp = tempfile.mkdtemp(prefix="aot3 events proc ")
        port = free_port()
        s = socket.socket()
        s.bind(("127.0.0.1", port))
        s.listen(1)
        self.addCleanup(s.close)
        p = self.start(port, free_port(), tmp)
        out, err = p.communicate(timeout=15)
        self.assertEqual(p.returncode, 1)
        self.assertIn("already running", err.decode())


# ---------------------------------------------------------------- replay fixture
@here
class ReplayTests(unittest.TestCase):
    FIX = os.path.join(HERE, "fixtures", "trost_town.json")

    @unittest.skipUnless(os.name == "nt" and os.path.exists(FIX), "fixture not in this install")
    def test_trost_town_session(self):
        ev = ae.replay(self.FIX)
        by = {}
        for e in ev:
            by.setdefault(e["type"], []).append(e)
        self.assertEqual([e["id"] for e in ev], list(range(1, len(ev) + 1)))
        self.assertEqual(len(by["game_started"]), 1)
        self.assertEqual(len(by["game_stopped"]), 1)
        self.assertEqual([(e["data"]["area"], e["data"]["stage_id"]) for e in by["area_changed"]], [(None, 20)])
        # the first task (Talk with Commander Pixis) is the baseline, only the later change is an event
        self.assertEqual([e["data"]["objective"] for e in by["objective_changed"]], ["Head to the Trost gate"])
        self.assertEqual(by["objective_changed"][0]["data"]["previous"], "Talk with Commander Pixis")
        self.assertEqual([e["data"]["name"] for e in by["unit_appeared"]], ["Mikasa", "Armin", "Pixis", "Sasha", "Rico"])
        self.assertEqual([e["data"]["name"] for e in by["unit_left"]], ["Sasha"])
        self.assertEqual(len(by["squad_formed"]), 1)
        self.assertEqual(sorted(by["squad_formed"][0]["data"]["members"]), ["Armin", "Mikasa", "Pixis", "Sasha"])
        self.assertEqual([e["data"]["reason"] for e in by["calm_ended"]], ["subtitle", "objective", "game_stopped"])
        self.assertEqual(len(by["calm_started"]), 3)
        self.assertNotIn("battle_started", by)
        # the pool emptying at 310 s (a scene unload) caused no unit_left events
        self.assertEqual(len(by["unit_left"]), 1)
        self.assertEqual(ev[-1]["type"], "game_stopped")


@here
class L2FalseBattleTests(unittest.TestCase):
    """The false battle of live round L2: the game's status menu with a crowd of soldiers around the player. The L2 Game State read
    the menu as gameplay (task "Abilities Equipment", bars 0.0 and 0.17), which started a battle that never ended. Game State reads the
    screen kind from memory now, so the fixture says menu for t 300 to 400 and nothing is read from it."""
    FIX = os.path.join(HERE, "fixtures", "l2_false_battle.json")

    def frames(self):
        with open(self.FIX, encoding="utf-8") as f:
            return json.load(f)["frames"]

    def run_frames(self, frames):
        p, ev = pol.Policy(), []
        for fr in frames:
            ev += p.feed(fr["snap"], fr["t"])
        return ev, p

    @unittest.skipUnless(os.name == "nt" and os.path.exists(FIX), "fixture not in this install")
    def test_with_the_menu_read_as_a_menu_there_is_no_battle_and_no_menu_title_task(self):
        frames = self.frames()
        self.assertTrue(any(fr["snap"]["screen"].get("screen") == "menu" for fr in frames))
        ev, p = self.run_frames(frames)
        types = [e["type"] for e in ev]
        self.assertNotIn("battle_started", types)
        self.assertEqual([e for e in ev if e["type"] == "objective_changed"], [])
        self.assertEqual(p.view()["objective"], "Talk with Commander Pixis")
        reasons = [e["data"]["reason"] for e in ev if e["type"] == "calm_ended"]
        self.assertEqual(reasons, ["screen:menu"])
        self.assertTrue(p.view()["calm"]["active"])
