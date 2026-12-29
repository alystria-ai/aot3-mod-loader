"""Tests for AOT3 Hotkeys (hotkey_keys.py, hotkey_input.py, aot3_hotkeys.py, hotkeys_page.html).
Everything runs on a temp data folder and random free ports, with a fake keyboard, a fake pad, a fake window
focus and tiny fake mod servers. No key is read from the real keyboard (the real readers are only checked for
not crashing), no key is sent anywhere, no game, no visible window. One test opens the real page in a headless
Edge or Chrome (started hidden, stopped at the end) and is skipped when none is installed.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aot3_testguard import here  # noqa: E402  first, it keeps the tests off the live data folder
import aot3_testhttp as testhttp  # noqa: E402
import html
import http.client
import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import aot3_hotkeys as H
import hotkey_keys as K

HERE = os.path.dirname(os.path.abspath(__file__))
VK = K.KEYS
SHIFT, CTRL, ALT, WIN = 0x10, 0x11, 0x12, 0x5B


def rd(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def jl(path):
    return json.loads(rd(path))


def wait_until(fn, secs=5.0, step=0.01):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return fn()


# ---------------------------------------------------------------- fakes
class FakeKeys:
    def __init__(self):
        self.down, self.calls = set(), 0

    def is_down(self, vk):
        self.calls += 1
        return vk in self.down

    def press(self, *names):
        for n in names:
            self.down.add(VK[n] if isinstance(n, str) and n in VK else n)

    def release(self, *names):
        for n in names:
            self.down.discard(VK[n] if isinstance(n, str) and n in VK else n)


class FakePad:
    def __init__(self):
        self.held, self.calls = frozenset(), 0

    def buttons(self):
        self.calls += 1
        return self.held

    def status(self):
        return {"available": True, "connected": 1, "library": "fake", "message": "1 controller connected."}


class FakeFocus:
    def __init__(self, value="game"):
        self.value = value

    def state(self):
        return self.value


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


class Recorder:
    """Stands in for the dispatcher in engine tests."""

    def __init__(self):
        self.events = []

    def send(self, rule, event, held_ms=None):
        self.events.append((rule.mod, rule.action, event, None if held_ms is None else int(round(held_ms))))

    def names(self):
        return [(a, e) for _, a, e, _ in self.events]


def R(action, text, device="key", kind="press", mod="demo", url="http://127.0.0.1:9/x"):
    return H.Rule(mod, action, kind, device, text, url, action)


class FakeModHandler(testhttp.JsonHandler):
    def do_POST(self):
        body = json.loads(self.raw() or b"{}")
        srv = self.server
        srv.events.append((self.path, body, self.headers.get("Content-Type")))
        if srv.mode == "redirect":
            return self.reply(302, b"", {"Location": srv.address + "/elsewhere"})
        self.reply(500 if srv.mode == "error" else 200, {})


class FakeMod(testhttp.Server):
    def __init__(self, mode="ok"):
        super().__init__(FakeModHandler)
        self.events, self.mode = [], mode

    def url(self, path="/key"):
        return "http://127.0.0.1:%d%s" % (self.port, path)


def decl(mod="demo", actions=None, **extra):
    if actions is None:
        actions = [{"id": "talk", "label": "Talk", "kind": "press", "default": "F6", "url": "http://127.0.0.1:9/talk"}]
    d = {"mod": mod, "title": mod.title(), "actions": actions}
    d.update(extra)
    return d


def act(aid, default="", pad="", kind="press", url="http://127.0.0.1:9/x", label=None):
    return {"id": aid, "label": label or aid.title(), "kind": kind, "default": default, "pad": pad, "url": url}


# ---------------------------------------------------------------- key names
class ParseTests(unittest.TestCase):
    def test_combinations_come_out_in_the_fixed_order(self):
        self.assertEqual(K.canon_key("shift+ctrl+alt+f9"), "Ctrl+Alt+Shift+F9")
        self.assertEqual(K.canon_key("Control + J"), "Ctrl+J")
        self.assertEqual(K.canon_key("f9+alt"), "Alt+F9")
        self.assertEqual(K.parse_key("Shift+F5"), (("Shift",), "F5"))
        self.assertEqual(K.canon_key("Ctrl+-"), "Ctrl+Minus")

    def test_pad_buttons(self):
        self.assertEqual(K.canon_pad("back + a"), "Back+A")
        self.assertEqual(K.canon_pad("A+Back"), "Back+A")
        self.assertEqual(K.canon_pad("View+Menu"), "Back+Start")
        self.assertEqual(K.canon_pad("L3"), "L3")
        self.assertEqual(K.canon_pad("d-pad up"), "DpadUp")
        self.assertEqual(K.canon_pad("lb+rb+a+x"), "LB+RB+A+X")
        for text, part in [("", "no controller"), ("Z", "do not know"), ("A+A", "named twice"), ("A+B+X+Y+LB", "at most 4"), ("A++B", "not a button")]:
            with self.assertRaises(K.BindingError, msg=text) as cm:
                K.parse_pad(text)
            self.assertIn(part, cm.exception.message)


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.rules, problem = K.load_rules()
        self.assertIsNone(problem)

    def refused(self, text, reason, part=""):
        mods, key = K.parse_key(text)
        with self.assertRaises(K.BindingError, msg=text) as cm:
            K.check_key(mods, key, self.rules)
        self.assertEqual(cm.exception.reason, reason, text)
        self.assertIn(part, cm.exception.message)
        return cm.exception.message

    def test_pad_single_buttons_the_game_uses_need_back_held(self):
        for b in ("A", "B", "X", "Y", "LB", "RB", "LT", "RT", "Start"):
            with self.assertRaises(K.BindingError, msg=b) as cm:
                K.check_pad((b,), self.rules)
            self.assertIn("Hold Back with it", cm.exception.message)
        for d in ("DpadUp", "DpadDown", "DpadLeft", "DpadRight"):
            self.assertEqual(K.check_pad((d,), self.rules), [], d)      # the game uses the D-pad only in fights, so it is free alone
        for combo in (("Back", "A"), ("Back", "LB"), ("LB", "RB"), ("Back",), ("L3",), ("R3",)):
            self.assertEqual(K.check_pad(combo, self.rules), [])

    def test_a_missing_or_broken_rules_file_falls_back_to_a_safe_list(self):
        tmp = tempfile.mkdtemp()
        try:
            rules, problem = K.load_rules(os.path.join(tmp, "missing.json"))
            self.assertIn("could not be used", problem)
            self.assertIn("E", rules["keys"])
            self.assertIn("Space", rules["keys"])
            bad = os.path.join(tmp, "bad.json")
            with open(bad, "w") as f:
                f.write('{"keys": {"Nope": "x"}}')
            rules, problem = K.load_rules(bad)
            self.assertIn("unknown key name", problem)
            self.assertIn("W", rules["keys"])
            with open(bad, "w") as f:
                f.write("{")
            self.assertIsNotNone(K.load_rules(bad)[1])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- the engine
class EngineTests(unittest.TestCase):
    def setUp(self):
        self.keys, self.pad, self.focus, self.clock, self.rec = FakeKeys(), FakePad(), FakeFocus("game"), Clock(), Recorder()
        self.engine = H.Engine(self.keys, self.pad, self.focus, self.rec, clock=self.clock, capture_grace_s=0.0)

    def go(self, *rules):
        self.engine.set_rules(list(rules))
        self.engine.tick()   # the first look only learns what is held

    def tick(self, advance=0.03):
        self.clock.advance(advance)
        return self.engine.tick()

    def test_a_tap_fires_once_on_the_press_and_never_sends_up(self):
        self.go(R("type", "F6"))
        self.keys.press("F6")
        self.tick()
        self.tick()
        self.tick()
        self.assertEqual(self.rec.names(), [("type", "down")])
        self.keys.release("F6")
        self.tick()
        self.keys.press("F6")
        self.tick()
        self.assertEqual(self.rec.names(), [("type", "down"), ("type", "down")])

    def test_a_key_and_the_same_key_with_shift_never_fire_together(self):
        shift = sorted(K.MOD_VKS["Shift"])[0]
        for first, second in (("F6", shift), (shift, "F6")):          # which of the two is let go first
            with self.subTest(released_first=first):
                self.rec.events.clear()
                self.keys.release("F6", shift)
                self.go(R("type", "F6"), R("group", "Shift+F6"))
                self.keys.press(shift)
                self.tick()
                self.keys.press("F6")
                self.tick()
                self.tick()
                self.keys.release(first)
                self.tick()
                self.tick()
                self.keys.release(second)
                self.tick()
                self.assertEqual(self.rec.names(), [("group", "down")])
                self.keys.press("F6")
                self.tick()
                self.assertEqual(self.rec.names(), [("group", "down"), ("type", "down")])

    def test_changing_the_binding_of_a_held_action_ends_the_hold(self):
        self.go(R("voice", "F7", kind="hold"))
        self.keys.press("F7")
        self.tick()
        self.engine.set_rules([R("voice", "F8", kind="hold")])
        self.assertEqual(self.rec.names(), [("voice", "down"), ("voice", "up")])

    def test_pad_chords_wait_for_the_bigger_combination(self):
        self.go(R("single", "Back", "pad"), R("combo", "Back+A", "pad"))
        self.pad.held = frozenset(["Back"])
        self.tick(0.02)
        self.assertEqual(self.rec.events, [])          # might still become Back+A
        self.pad.held = frozenset(["Back", "A"])
        self.tick(0.02)
        self.assertEqual(self.rec.names(), [("combo", "down")])
        self.pad.held = frozenset(["Back"])              # A let go first: the leftover Back must not fire
        self.tick(0.2)
        self.assertEqual(self.rec.names(), [("combo", "down")])
        self.pad.held = frozenset()
        self.tick()
        self.pad.held = frozenset(["Back"])
        self.tick(0.02)
        self.assertEqual(len(self.rec.events), 1)
        self.tick(0.1)                                    # Back alone and steady: now it is the single one
        self.assertEqual(self.rec.names(), [("combo", "down"), ("single", "down")])

    @here
    def test_xinput_missing_is_reported_and_keys_still_work(self):
        import hotkey_input as I
        pad = I.XInputReader(dll_names=("aot3_no_such_xinput_dll",))
        self.assertFalse(pad.available)
        self.assertEqual(pad.buttons(), frozenset())
        st = pad.status()
        self.assertFalse(st["available"])
        self.assertIn("Keyboard hotkeys still work", st["message"])
        eng = H.Engine(self.keys, pad, self.focus, self.rec, clock=self.clock)
        eng.set_rules([R("type", "F6"), R("p", "Back+A", "pad")])
        eng.tick()
        self.keys.press("F6")
        self.clock.advance(0.03)
        eng.tick()
        self.assertEqual(self.rec.names(), [("type", "down")])

    def test_the_real_readers_do_not_crash_and_send_nothing(self):
        import hotkey_input as I
        keys, pad, focus = I.KeyboardReader(), I.XInputReader(), I.FocusReader()
        self.assertIn(keys.is_down(0x07), (True, False))   # an unassigned code
        self.assertIsInstance(pad.buttons(), frozenset)
        self.assertIn("available", pad.status())
        self.assertIn(focus.state(), (None, "game", "overlay", "page"))


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.keys, self.pad, self.focus, self.rec = FakeKeys(), FakePad(), FakeFocus("page"), Recorder()
        self.engine = H.Engine(self.keys, self.pad, self.focus, self.rec, poll_s=0.002, idle_s=0.002, capture_grace_s=0.0,
                               pad_settle_s=0.0, pad_stable_s=0.15)
        self.engine.start()
        self.addCleanup(self.engine.stop)

    def run_capture(self, device="any", timeout=3.0, mod="demo", action="talk"):
        out = {}
        t = threading.Thread(target=lambda: out.update(self.engine.run_capture(mod, action, device, timeout)), daemon=True)
        t.start()
        self.assertTrue(wait_until(lambda: self.engine.capture is not None))
        return out, t

    def finish(self, t):
        t.join(5)
        self.assertFalse(t.is_alive())

    def test_modifiers_make_a_combination_in_the_fixed_order(self):
        out, t = self.run_capture()
        self.keys.press(SHIFT)
        time.sleep(0.03)
        self.assertIsNone(self.engine.capture.result)    # a modifier alone is not an answer
        self.keys.press(ALT, CTRL)
        time.sleep(0.01)
        self.keys.press("F9")
        self.finish(t)
        self.assertEqual((out["mods"], out["key"]), (("Ctrl", "Alt", "Shift"), "F9"))

    def test_a_wait_ends_a_hold_that_is_running(self):
        self.focus.value = "game"
        self.engine.set_rules([R("voice", "F7", kind="hold")])
        time.sleep(0.03)
        self.keys.press("F7")
        self.assertTrue(wait_until(lambda: self.rec.events))
        out, t = self.run_capture(timeout=0.3)
        self.finish(t)
        self.assertEqual(self.rec.names(), [("voice", "down"), ("voice", "up")])

    def test_a_pad_chord_that_stays_held_is_taken_too(self):
        out, t = self.run_capture("pad")
        self.pad.held = frozenset(["LB", "RB"])
        self.finish(t)
        self.assertEqual(out["buttons"], ("LB", "RB"))


# ---------------------------------------------------------------- delivery
class DispatcherTests(unittest.TestCase):
    def setUp(self):
        self.mods = []
        self.logs = []
        self.d = H.Dispatcher(self.logs.append, timeout=1.0, idle_s=0.2)

    def tearDown(self):
        for m in self.mods:
            m.stop()

    def mod(self, mode="ok"):
        m = FakeMod(mode)
        self.mods.append(m)
        return m

    def test_a_mod_that_is_down_or_errors_is_recorded_not_raised(self):
        m = self.mod("error")
        self.d.send(R("a", "F6", url=m.url()), "down")
        self.d.send(R("b", "F7", url="http://127.0.0.1:9/x"), "down")   # nothing listens on port 9
        self.assertTrue(self.d.wait_idle(10))
        self.assertFalse(self.d.last[("demo", "a")]["ok"])
        self.assertIn("HTTP 500", self.d.last[("demo", "a")]["message"])
        self.assertIn("did not answer", self.d.last[("demo", "b")]["message"])
        self.assertEqual(len(self.logs), 2)

    def test_redirects_are_not_followed_and_only_127_0_0_1_is_called(self):
        m = self.mod("redirect")
        self.d.send(R("a", "F6", url=m.url()), "down")
        self.assertTrue(self.d.wait_idle())
        self.assertEqual(len(m.events), 1)
        self.assertFalse(self.d.last[("demo", "a")]["ok"])
        self.d.send(R("b", "F7", url="http://example.com/x"), "down")
        self.d.send(R("c", "F8", url="http://localhost:9/x"), "down")
        self.assertTrue(self.d.wait_idle())
        self.assertEqual(self.d.last[("demo", "b")]["message"], "The address is not allowed.")
        self.assertEqual(self.d.last[("demo", "c")]["message"], "The address is not allowed.")

    def test_a_worker_ends_when_idle_and_starts_again(self):
        m = self.mod()
        rule = R("a", "F6", url=m.url())
        self.d.send(rule, "down")
        self.assertTrue(self.d.wait_idle())
        self.assertTrue(wait_until(lambda: not self.d.queues, 3))
        self.d.send(rule, "down")
        self.assertTrue(self.d.wait_idle())
        self.assertEqual(len(m.events), 2)


# ---------------------------------------------------------------- the app
class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aot3 hotkeys test ")
        self.mods_dir = os.path.join(self.tmp, "mods")
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.mods_dir)
        self.keys, self.pad, self.focus = FakeKeys(), FakePad(), FakeFocus("game")
        self.servers, self.apps, self.http = [], [], []
        self.opened = []

    def tearDown(self):
        for s in self.http:
            s.shutdown()
            s.server_close()
        for a in self.apps:
            a.stop()
        for s in self.servers:
            s.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def declare(self, mod="demo", doc=None, where="sibling", name="hotkeys.json"):
        doc = doc if doc is not None else decl(mod)
        if where == "sibling":
            d = os.path.join(self.mods_dir, "aot3-" + mod)
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, "hotkeys.json")
        else:
            d = os.path.join(self.data, "hotkeys")
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(doc if isinstance(doc, str) else json.dumps(doc))
        return path

    def make_app(self, run_engine=False, **opts):
        engine_options = dict(poll_s=0.002, idle_s=0.002, capture_grace_s=0.0, pad_settle_s=0.0, pad_stable_s=0.15)
        engine_options.update(opts.pop("engine_options", {}))
        app = H.App(data=self.data, here=HERE, port=0, roots=[("sibling", self.mods_dir), ("data", os.path.join(self.data, "hotkeys"))],
                    keys=self.keys, pad=self.pad, focus=self.focus, scan_interval=0, run_engine=run_engine, engine_options=engine_options,
                    opener=self.opened.append, **opts)
        self.apps.append(app)
        app.start()
        return app

    def serve(self, app):
        srv = H.make_server(app, 0)
        threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
        self.http.append(srv)
        app.sync(force=True)
        return srv.server_address[1]

    def fake_mod(self, mode="ok"):
        m = FakeMod(mode)
        self.servers.append(m)
        return m

    def store(self):
        return jl(os.path.join(self.data, "hotkeys.json"))

    def listing(self, app, mod="demo"):
        return {a["id"]: a for m in app.listing()["mods"] if m["mod"] == mod for a in m["actions"]}


class DeclarationTests(Env):
    def test_bad_files_are_listed_as_problems_and_not_loaded(self):
        self.declare("broken", "{ not json")
        self.declare("nourl", decl("nourl", [{"id": "a", "label": "A", "kind": "press"}]))
        self.declare("badkind", decl("badkind", [dict(act("a", "F6"), kind="tap")]))
        self.declare("local", decl("local", [act("a", "F6", url="http://localhost:9/x")]))
        self.declare("outside", decl("outside", [act("a", "F6", url="http://example.com/x")]))
        self.declare("twice", decl("twice", [act("a", "F6"), act("a", "F7")]))
        self.declare("badid", decl("badid", [act("a b", "F6")]))
        self.declare("empty", decl("empty", []))
        self.declare("BadMod", decl("BadMod"))
        self.declare("good")
        app = self.make_app()
        lst = app.listing()
        self.assertEqual([m["mod"] for m in lst["mods"]], ["good"])
        text = json.dumps(lst["problems"])
        self.assertEqual(len(lst["problems"]), 9)
        for part in ["cannot be read as JSON", "\\\"url\\\" must be an http://127.0.0.1", "\\\"kind\\\" must be", "listed twice", "\\\"id\\\" must be", "\\\"actions\\\" must be", "\\\"mod\\\" must be"]:
            self.assertIn(part, text)

    def test_our_own_port_is_not_a_valid_url(self):
        app = self.make_app()
        port = self.serve(app)
        self.declare("loop", decl("loop", [act("a", "F6", url="http://127.0.0.1:%d/x" % port)]))
        self.assertEqual(app.listing()["mods"], [])
        self.assertIn("url", json.dumps(app.listing()["problems"]))

    def test_the_same_mod_twice_loads_the_first_only(self):
        self.declare("same")
        self.declare("same", decl("same", [act("x", "F9")]), where="data", name="same.json")
        app = self.make_app()
        lst = app.listing()
        self.assertEqual(len(lst["mods"]), 1)
        self.assertEqual(list(self.listing(app, "same")), ["talk"])
        self.assertIn("already declared", json.dumps(lst["problems"]))


class BindingTests(Env):
    def setUp(self):
        super().setUp()
        self.declare("alpha", decl("alpha", [act("talk", "F6", pad="Back+X", label="Talk"), act("voice", "F7", kind="hold", label="Voice")]))
        self.declare("beta", decl("beta", [act("menu", "F8", label="Menu"), act("open", "", label="Open")]))
        self.app = self.make_app()

    def refused(self, mod, action, device, text, reason=None):
        with self.assertRaises(H.ApiError) as cm:
            self.app.bind(mod, action, device, text)
        self.assertEqual((cm.exception.status, cm.exception.code), (400, "refused"))
        if reason:
            self.assertEqual(cm.exception.extra["reason"], reason)
        return cm.exception

    def test_a_combination_is_saved_in_its_canonical_form_per_mod_and_action(self):
        out = self.app.bind("beta", "open", "key", "shift+ctrl+alt+f9")
        self.assertEqual((out["binding"], out["device"]), ("Ctrl+Alt+Shift+F9", "key"))
        self.assertEqual(len(out["warnings"]), 3)
        self.assertEqual(self.store(), {"version": 1, "bindings": {"beta": {"open": {"key": "Ctrl+Alt+Shift+F9"}}}})
        self.assertEqual(self.listing(self.app, "beta")["open"]["key"]["source"], "you")
        self.app.bind("beta", "open", "pad", "a + back")
        self.assertEqual(self.store()["bindings"]["beta"]["open"], {"key": "Ctrl+Alt+Shift+F9", "pad": "Back+A"})
        self.assertEqual([f for f in os.listdir(self.data) if f.endswith(".tmp")], [])

    def test_the_games_keys_windows_keys_and_nonsense_are_refused_with_a_sentence(self):
        self.assertIn("W moves your character forward", self.refused("beta", "open", "key", "w", "game_key").message)
        self.refused("beta", "open", "key", "Space", "game_key")
        self.refused("beta", "open", "key", "Mouse1", "game_key")
        self.refused("beta", "open", "key", "7", "game_key")
        self.refused("beta", "open", "key", "Alt+F4", "windows")
        self.refused("beta", "open", "key", "Ctrl+Alt+Del", "windows")
        self.refused("beta", "open", "key", "Alt+Tab", "windows")
        self.refused("beta", "open", "key", "Win+A", "windows")
        self.assertIn("on its own", self.refused("beta", "open", "key", "Shift", "bad_text").message)
        self.assertIn("do not know", self.refused("beta", "open", "key", "Banana", "bad_text").message)
        self.assertIn("Hold Back with it", self.refused("beta", "open", "pad", "A", "game_key").message)
        self.assertIn("do not know a controller button", self.refused("beta", "open", "pad", "Banana", "bad_text").message)
        self.assertFalse(os.path.exists(os.path.join(self.data, "hotkeys.json")))

    def test_defaults_say_when_a_default_key_is_taken_by_another_action(self):
        self.app.clear("alpha", "talk", "key")
        self.app.bind("beta", "open", "key", "F6")
        out = self.app.defaults("alpha", "talk")
        key = self.listing(self.app, "alpha")["talk"]["key"]
        self.assertEqual((key["binding"], key["conflict_with"]), ("", {"mod": "beta", "action": "open"}))
        for said in (key["note"], out["message"]):
            self.assertIn("F6 is also used for Open (Beta)", said)
        with mock.patch("hotkeys_strings.language", return_value="ja"): self.assertIn("F6 は「Open」", self.listing(self.app, "alpha")["talk"]["key"]["note"])

    def test_a_players_choice_beats_another_actions_default(self):
        self.app.clear("beta", "menu", "key")
        self.app.bind("beta", "open", "key", "F8")
        self.assertEqual(self.listing(self.app, "beta")["open"]["key"]["binding"], "F8")
        self.app.defaults("beta", "menu")
        menu = self.listing(self.app, "beta")["menu"]["key"]
        self.assertTrue(menu["binding"] == "" and "F8 is also used" in menu["note"], menu)

    def test_a_hand_edited_store_with_a_bad_value_is_ignored_for_that_value(self):
        os.makedirs(self.data, exist_ok=True)
        with open(os.path.join(self.data, "hotkeys.json"), "w") as f:
            json.dump({"version": 1, "bindings": {"alpha": {"talk": {"key": "E", "pad": "Back+Y"}, "voice": {"key": "Foo"}, "zzz": 5}, "beta": "x", "gone": {"a": {"key": "F9"}}}}, f)
        self.app.sync(force=True)
        a = self.listing(self.app, "alpha")
        self.assertEqual((a["talk"]["key"]["binding"], a["talk"]["pad"]["binding"]), ("", "Back+Y"))
        self.assertIn("E is kept free", a["talk"]["key"]["note"])
        self.assertEqual(a["voice"]["key"]["binding"], "")
        self.assertIn("do not know", a["voice"]["key"]["note"])

    def test_the_store_is_written_atomically(self):
        self.app.bind("beta", "open", "key", "F9")
        before = rd(os.path.join(self.data, "hotkeys.json"))
        real = os.replace
        calls = []

        def boom(src, dst):
            calls.append(src)
            raise OSError("disk full")
        with mock.patch.object(H.os, "replace", boom):
            with self.assertRaises(OSError):
                self.app.bind("beta", "open", "key", "F10")
        self.assertEqual(rd(os.path.join(self.data, "hotkeys.json")), before)
        self.assertEqual(len(calls), 1)
        self.assertEqual([f for f in os.listdir(self.data) if f.endswith(".tmp")], [])   # the temporary file is removed
        self.assertEqual(real, os.replace)
        self.app.bind("beta", "open", "key", "F10")
        self.assertEqual(self.store()["bindings"]["beta"]["open"]["key"], "F10")

    def test_a_store_that_is_not_json_is_kept_under_another_name_and_the_defaults_show(self):
        os.makedirs(self.data, exist_ok=True)
        path = os.path.join(self.data, "hotkeys.json")
        with open(path, "w") as f:
            f.write("{ nope")
        self.app.sync(force=True)
        self.assertEqual(self.listing(self.app, "alpha")["talk"]["key"]["binding"], "F6")
        bad = [f for f in os.listdir(self.data) if f.startswith("hotkeys.json.bad-")]
        self.assertEqual(len(bad), 1)
        self.assertEqual(rd(os.path.join(self.data, bad[0])), "{ nope")
        self.app.bind("beta", "open", "key", "F9")     # and saving works again
        self.assertEqual(self.store()["bindings"]["beta"]["open"]["key"], "F9")


class FlowTests(Env):
    """The engine thread, the fake keyboard and a fake mod server working together through the app."""

    def test_the_pad_reaches_the_mod_too(self):
        m = self.fake_mod()
        self.declare("demo", decl("demo", [act("type", "", pad="Back+X", url=m.url("/t"))]))
        self.make_app(run_engine=True)
        time.sleep(0.05)
        self.pad.held = frozenset(["Back", "X"])
        self.assertTrue(wait_until(lambda: m.events))
        self.assertEqual((m.events[0][1]["source"], m.events[0][1]["binding"]), ("controller", "Back+X"))

    def test_capture_does_not_save_a_binding_for_a_removed_action(self):
        self.declare("demo", decl("demo", [act("a", "F6"), act("b", "F7")]))
        app = self.make_app()

        def capture_key(*args):
            self.declare("demo", decl("demo", [act("b", "F7")]))
            return {"status": "done", "device": "key", "mods": (), "key": "F10"}

        with mock.patch.object(app.engine, "run_capture", side_effect=capture_key):
            with self.assertRaises(H.ApiError) as error:
                app.capture("demo", "a", "key", 3)
        self.assertEqual(error.exception.status, 404)
        self.assertFalse(os.path.exists(app.store_file))

    def test_capture_of_a_pad_chord_and_cancel_and_timeout_and_busy(self):
        self.declare("demo", decl("demo", [act("a", "F6")]))
        app = self.make_app(run_engine=True)
        self.focus.value = "page"
        res = {}
        t = threading.Thread(target=lambda: res.update(app.capture("demo", "a", "pad", 3)), daemon=True)
        t.start()
        self.assertTrue(wait_until(lambda: app.engine.capture is not None))
        with self.assertRaises(H.ApiError) as cm:
            app.capture("demo", "a", "pad", 1)
        self.assertEqual((cm.exception.status, cm.exception.code), (409, "busy"))
        self.pad.held = frozenset(["Back", "RB"])
        time.sleep(0.03)
        self.pad.held = frozenset()
        t.join(5)
        self.assertEqual(res["binding"], "Back+RB")
        self.assertEqual(self.store()["bindings"]["demo"]["a"]["pad"], "Back+RB")

        res2 = {}
        t = threading.Thread(target=lambda: res2.update(app.capture("demo", "a", "key", 3)), daemon=True)
        t.start()
        self.assertTrue(wait_until(lambda: app.engine.capture is not None))
        self.keys.press("Esc")
        t.join(5)
        self.keys.release("Esc")
        self.assertEqual((res2["cancelled"], res2["message"]), (True, "Cancelled. Nothing changed."))
        self.assertNotIn("key", self.store()["bindings"]["demo"]["a"])

        with self.assertRaises(H.ApiError) as cm:
            app.capture("demo", "a", "key", 0.3)
        self.assertEqual((cm.exception.status, cm.exception.code), (408, "timeout"))
        self.assertIn("No key or button was pressed in 0.3 seconds. Press Change and try again.", cm.exception.message)
        self.focus.value = None
        with self.assertRaises(H.ApiError) as cm:
            app.capture("demo", "a", "key", 0.3)
        self.assertIn("neither this page nor the game was in front", cm.exception.message)


# ---------------------------------------------------------------- http
class HttpTests(Env):
    def setUp(self):
        super().setUp()
        self.declare("demo", decl("demo", [dict(act("talk", "F6", pad="Back+X", label="Talk by text"), label_i18n={"ja": "文字で話す"}),
                                           dict(act("again", label="Say it again"), help="Once more.", help_i18n={"ja": "もう一度"}), act("voice", "F7", kind="hold", label="Talk by voice")]))
        self.app = self.make_app()
        self.port = self.serve(self.app)

    def req(self, method, path, body=None, token=True, headers=None, raw=None):
        h = {"X-Hotkeys-Token": self.app.token} if token else {}
        if method == "POST":
            h["Content-Type"] = "application/json"
            body = {} if body is None and raw is None else body
        return testhttp.request(self.port, method, path, body, {**h, **(headers or {})}, raw)

    def test_health_and_actions_need_no_token(self):
        st, d, r = self.req("GET", "/health", token=False)
        self.assertEqual((st, d["service"], d["actions"], d["mods"]), (200, "aot3-hotkeys", 3, 1))
        self.assertEqual(d["version"], jl(os.path.join(HERE, "release.json"))["version"])   # the dev tree answers with its release.json
        self.assertEqual(r.getheader("Cache-Control"), "no-store")
        st, d, _ = self.req("GET", "/actions", token=False)
        self.assertEqual(st, 200)
        self.assertEqual([a["id"] for a in d["mods"][0]["actions"]], ["talk", "again", "voice"])
        self.assertEqual(d["pad"]["connected"], 1)
        st, d, _ = self.req("GET", "/actions?mod=demo", token=False)
        self.assertEqual(len(d["mods"]), 1)
        self.assertEqual(self.req("GET", "/actions?mod=zzz", token=False)[0], 404)
        st, d, _ = self.req("GET", "/binding?mod=demo&action=talk", token=False)
        self.assertEqual(d["action"]["key"]["binding"], "F6")
        st, d, _ = self.req("GET", "/rules", token=False)
        self.assertIn({"key": "W", "reason": "W moves your character forward in the game."}, d["keys"])
        self.assertIn("rev", self.req("GET", "/rev", token=False)[1])

    def test_every_post_but_open_needs_the_token(self):
        for path in ("/bind?mod=demo&action=talk&device=key", "/capture?mod=demo&action=talk&timeout=1", "/capture/cancel", "/clear?mod=demo&action=talk",
                     "/defaults"):
            st, d, _ = self.req("POST", path, {"binding": "F9"}, token=False)
            self.assertEqual((st, d["error"]), (401, "unauthorized"), path)
            st, d, _ = self.req("POST", path, {"binding": "F9"}, token=False, headers={"X-Hotkeys-Token": "wrong"})
            self.assertEqual(st, 401, path)
        self.assertFalse(os.path.exists(os.path.join(self.data, "hotkeys.json")))
        self.assertEqual(self.app.engine.capture, None)

    def test_post_checks_type_size_and_json(self):
        st, d, _ = self.req("POST", "/clear?mod=demo&action=talk", headers={"Content-Type": "text/plain"})
        self.assertEqual(st, 415)
        st, d, _ = self.req("POST", "/clear?mod=demo&action=talk", raw=b"x" * 200000)
        self.assertEqual((st, d["error"]), (413, "too_big"))
        st, d, _ = self.req("POST", "/bind?mod=demo&action=talk&device=key", raw=b"{ nope")
        self.assertEqual((st, d["error"]), (400, "bad_json"))
        st, d, _ = self.req("POST", "/bind?mod=demo&action=talk&device=key", {"nothing": 1})
        self.assertEqual((st, d["error"]), (400, "bad_body"))
        self.assertEqual(self.req("PUT", "/clear")[0], 405)
        self.assertEqual(self.req("DELETE", "/clear")[0], 405)
        self.assertEqual(self.req("GET", "/nothing", token=False)[0], 404)

    def test_a_refused_body_that_never_comes_is_answered_in_time(self):
        # a client declares a 200 byte body on PUT and DELETE (405) and never sends it: each drain waits 0.5 s at most
        for method in ("PUT", "DELETE"):
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            c.putrequest(method, "/clear", skip_host=True)
            c.putheader("Host", "127.0.0.1:%d" % self.port)
            c.putheader("Content-Length", "200")
            c.endheaders()
            started = time.monotonic()
            r = c.getresponse()
            r.read()
            elapsed = time.monotonic() - started
            c.close()
            self.assertEqual(r.status, 405, method)
            self.assertLess(elapsed, 1.0, method)

    def test_capture_over_http_times_out_without_a_key_and_cancel_is_ok(self):
        self.focus.value = "page"
        st, d, _ = self.req("POST", "/capture?mod=demo&action=talk&timeout=0.3")
        self.assertEqual((st, d["error"]), (408, "timeout"))      # the engine thread is not running in this test
        self.assertEqual(self.req("POST", "/capture?mod=demo&action=talk&timeout=abc")[0], 400)
        self.assertEqual(self.req("POST", "/capture?mod=demo&action=nope")[0], 404)
        self.assertEqual(self.req("POST", "/capture?mod=demo&action=talk&device=mouse")[0], 400)
        st, d, _ = self.req("POST", "/capture/cancel")
        self.assertEqual((st, d["cancelled"]), (200, False))

    def test_the_page_needs_the_token_and_gets_a_nonce_and_a_csp(self):
        st, body, r = self.req("GET", "/", token=False)
        self.assertEqual(st, 403)
        st, body, r = self.req("GET", "/?t=wrong", token=False)
        self.assertEqual(st, 403)
        st, body, r = self.req("GET", "/?t=" + self.app.token, token=False)
        self.assertEqual(st, 200)
        text = body.decode()
        csp = r.getheader("Content-Security-Policy")
        nonce = re.search(r"script-src 'nonce-([^']+)'", csp).group(1)
        self.assertEqual(text.count('nonce="%s"' % nonce), 2)
        self.assertIn(self.app.token, text)
        self.assertNotIn("__TOKEN__", text)
        self.assertNotIn("__NONCE__", text)
        self.assertIn("<title>AOT3 Hotkeys</title>", text)
        self.assertIn("default-src 'none'", csp)
        self.assertEqual(r.getheader("X-Frame-Options"), "DENY")

    def test_summary_is_plain_text_and_open_needs_no_token_but_only_opens_the_page(self):
        st, body, r = self.req("GET", "/summary", token=False)
        self.assertEqual(st, 200)
        self.assertTrue(r.getheader("Content-Type").startswith("text/plain"))
        text = body.decode()
        self.assertIn("3 actions from 1 mod", text)
        self.assertIn("Talk by text (Demo): keyboard F6, controller Back+X", text)
        self.assertIn("Talk by voice (Demo): keyboard F7\nMore keys (none set)\nSay it again (Demo): no key set", text)     # what has no preset stands last
        with mock.patch("hotkeys_strings.language", return_value="ja"):
            self.assertIn("アクション3件、MOD 1件", self.app.summary_text())
            self.assertIn("文字で話す (Demo)", self.app.summary_text())
            again = self.app.listing()["mods"][0]["actions"][1]
            self.assertEqual((again["more"], again["help"]), (True, "もう一度"))
        self.app.bind("demo", "again", "key", "F10")
        self.assertIn("\nMore keys\nSay it again (Demo): keyboard F10", self.app.summary_text())
        self.assertNotIn(self.app.token, text)             # the summary never gives the session token away
        st, d, _ = self.req("POST", "/open", token=False)
        self.assertEqual((st, d["ok"]), (200, True))
        self.assertEqual(self.opened, ["http://127.0.0.1:%d/?t=%s" % (self.port, self.app.token)])
        st, d, _ = self.req("POST", "/open", token=False, headers={"Origin": "http://evil.example"})
        self.assertEqual(st, 403)
        self.assertEqual(len(self.opened), 1)


# ---------------------------------------------------------------- what ships
class ShippedTests(unittest.TestCase):
    def setUp(self):
        self.rules, _ = K.load_rules()

    def _installed(self, names):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        mods = os.path.join(tmp, "mods")
        for n in names:
            src = os.path.join(os.path.dirname(HERE), n, "hotkeys.json")
            if not os.path.exists(src):
                self.skipTest("%s is not beside this mod" % n)
            os.makedirs(os.path.join(mods, n))
            shutil.copy(src, os.path.join(mods, n, "hotkeys.json"))
        app = H.App(data=os.path.join(tmp, "d"), here=HERE, port=0, roots=[("sibling", mods)], keys=FakeKeys(), pad=FakePad(), focus=FakeFocus(),
                    scan_interval=0, run_engine=False)
        app.start()
        self.addCleanup(app.stop)
        return app.listing()

    def test_f9_works_with_only_the_loader_and_menu_creation(self):
        lst = self._installed(["aot3-modloader", "aot3-settings"])
        self.assertEqual(lst["problems"], [])
        found = [(m["mod"], a["label"], a["key"]["binding"], a["pad"]["binding"], a["key"]["note"], a["pad"]["note"])
                 for m in lst["mods"] for a in m["actions"] if a["key"]["binding"] == "F9"]
        self.assertEqual(found, [("aot3-settings", "In game menu", "F9", "DpadLeft", "", "")])

    def test_no_personal_paths_or_secrets_ship(self):
        for n in os.listdir(HERE):
            if n.endswith((".py", ".md", ".json", ".html")):
                text = rd(os.path.join(HERE, n))
                self.assertNotRegex(text, r"(?i)[a-z]:[\\/]+users[\\/]+\w", n)


# ---------------------------------------------------------------- the real page in a headless browser
def find_browser():
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"):
        if os.path.exists(p):
            return p
    return None


PAGE_SCRIPT = r"""
<script nonce="__NONCE__">
(async function () {
  var out = {}, sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
  async function until(f, ms) { var t = Date.now(); while (Date.now() - t < (ms || 60000)) { try { var v = f(); if (v) return v; } catch (e) {} await sleep(40); } return null; }
  function q(s) { return document.querySelector(s); }
  function cell(a, d) { return q('.act[data-action="' + a + '"] .dev[data-dev="' + d + '"]'); }
  function chip(a, d) { var c = cell(a, d); return Array.prototype.map.call(c.querySelectorAll("kbd"), function (k) { return k.textContent; }).join("+"); }
  try {
    var ready = await until(function () { return q('.act[data-action="voice"]'); });
    out.rendered = !!ready;
    out.mod_title = q(".card h2").textContent;
    out.labels = Array.prototype.map.call(document.querySelectorAll(".act .name"), function (e) { return e.textContent; });
    out.badges = Array.prototype.map.call(document.querySelectorAll(".act .badge"), function (e) { return e.textContent; });
    out.talk_key = chip("talk", "key");
    out.talk_pad = chip("talk", "pad");
    out.rules_listed = !!(await until(function () { return document.querySelectorAll("#ruleslist li").length > 5; }));
    out.ctrl_text = q("#ctrl").textContent;
    // 1. Change, then the game key E is pressed: refused with a sentence, nothing changes
    cell("voice", "key").querySelector('[data-act="change"]').click();
    out.waiting_text = (await until(function () { var w = cell("voice", "key").querySelector(".wait"); return w && w.textContent; })) || "";
    out.other_buttons_disabled = q('.act[data-action="talk"] [data-act="change"]').disabled;
    out.refusal = await until(function () { var e = cell("voice", "key").querySelector('[data-role="err"]'); return e && e.textContent; });
    out.voice_after_refusal = chip("voice", "key");
    // 2. Change again, F10 is pressed: saved and shown
    cell("voice", "key").querySelector('[data-act="change"]').click();
    await until(function () { return chip("voice", "key") === "F10"; });
    out.voice_after_f10 = chip("voice", "key");
    out.source_text = cell("voice", "key").querySelector(".src").textContent;
    // 3. Change, then Cancel
    cell("voice", "key").querySelector('[data-act="change"]').click();
    await until(function () { return cell("voice", "key").querySelector('[data-act="cancel"]'); });
    cell("voice", "key").querySelector('[data-act="cancel"]').click();
    await until(function () { return cell("voice", "key").querySelector('[data-act="change"]'); });
    out.after_cancel = chip("voice", "key");
    // 4. Clear
    cell("talk", "key").querySelector('[data-act="clear"]').click();
    await until(function () { return !chip("talk", "key"); });
    out.talk_cleared = cell("talk", "key").querySelector(".none").textContent;
    // 5. Default for one action, with the inline question
    q('.act[data-action="talk"] [data-act="default"]').click();
    await sleep(60);
    out.default_question = q('.act[data-action="talk"] .inline-confirm').textContent;
    q('[data-act="default-yes"]').click();
    await until(function () { return chip("talk", "key") === "F6"; });
    out.talk_back = chip("talk", "key");
    // 6. Restore defaults for the whole mod
    q('[data-act="mod-defaults"]').click();
    await sleep(60);
    q('[data-act="mod-defaults-yes"]').click();
    await until(function () { return chip("voice", "key") === "F7"; });
    out.voice_back = chip("voice", "key");
    q("#themebtn").click();
    out.theme = document.documentElement.getAttribute("data-theme");
    out.done = true;
  } catch (e) { out.error = String(e && e.stack || e); }
  var pre = document.createElement("pre"); pre.id = "selftest"; pre.textContent = JSON.stringify(out); document.body.appendChild(pre);
})();
</script>
"""


@here
class BrowserTests(Env):
    def test_page_renders_and_rebinds_in_a_headless_browser(self):
        exe = find_browser()
        if not exe:
            self.skipTest("no Edge or Chrome found")
        self.declare("demo", decl("demo", [act("talk", "F6", pad="Back+X", label="Talk by text"),
                                           act("voice", "F7", kind="hold", label="Talk by voice")]))
        app = self.make_app(run_engine=True, engine_options={"capture_grace_s": 0.05})
        self.focus.value = "page"
        port = self.serve(app)
        app.page_inject = PAGE_SCRIPT
        stop = threading.Event()
        plan = [["E"], ["F10"]]   # what the "player" presses at the first and the second wait

        def player():
            n = 0
            while not stop.is_set() and n < len(plan):
                cap = app.engine.capture
                if cap is not None and cap.action == "voice":
                    time.sleep(0.3)
                    if app.engine.capture is cap:
                        self.keys.press(*plan[n])
                        time.sleep(0.1)
                        self.keys.release(*plan[n])
                        n += 1
                        wait_until(lambda: app.engine.capture is None, 5)
                time.sleep(0.02)
        threading.Thread(target=player, daemon=True).start()
        profile = tempfile.mkdtemp(prefix="aot3 browser profile ")
        try:
            url = "http://127.0.0.1:%d/?t=%s" % (port, app.token)
            cmd = [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                   "--user-data-dir=" + profile, "--virtual-time-budget=900000", "--dump-dom", url]
            proc = subprocess.run(cmd, capture_output=True, timeout=150, creationflags=0x08000000)
            dom = proc.stdout.decode("utf-8", "replace")
        finally:
            stop.set()
            shutil.rmtree(profile, ignore_errors=True)
        m = re.search(r'<pre id="selftest">(.*?)</pre>', dom, re.S)
        self.assertIsNotNone(m, "the self test did not finish: " + dom[-600:])
        r = json.loads(html.unescape(m.group(1)))
        self.assertNotIn("error", r)
        self.assertTrue(r["rendered"])
        self.assertEqual(r["mod_title"], "Demo")
        self.assertEqual(r["labels"], ["Talk by text", "Talk by voice"])
        self.assertEqual(r["badges"], ["Tap", "Hold"])
        self.assertEqual((r["talk_key"], r["talk_pad"]), ("F6", "Back+X"))
        self.assertTrue(r["rules_listed"])
        self.assertIn("Press the key or combination now. Esc cancels.", r["waiting_text"])
        self.assertTrue(r["other_buttons_disabled"])
        self.assertIn("E is kept free for the game", r["refusal"])
        self.assertEqual(r["voice_after_refusal"], "F7")
        self.assertEqual(r["voice_after_f10"], "F10")
        self.assertEqual(r["source_text"], "your choice")
        self.assertEqual(r["after_cancel"], "F10")
        self.assertEqual(r["talk_cleared"], "Cleared")
        self.assertIn("Put the default back?", r["default_question"])
        self.assertEqual(r["talk_back"], "F6")
        self.assertEqual(r["voice_back"], "F7")
        self.assertEqual(r["theme"], "light")
        self.assertEqual(self.store()["bindings"], {})
