"""Tests for the dev fake controller (aot3_dev_pad.py and its hooks in aot3_hotkeys.py).

Fake keyboard, fake real pad, fake window focus and a fake mod that receives the events. Nothing real is read or sent.
"""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
import aot3_testguard  # noqa: E402,F401  keeps the tests off the live data folder, keep it first
import aot3_testhttp as testhttp  # noqa: E402
import os
import sys
import warnings

DEV_DIR = os.path.dirname(os.path.abspath(__file__))
HERE = os.path.dirname(DEV_DIR)          # the mod folder: aot3_hotkeys.py, test_hotkeys.py
sys.path.insert(0, HERE)
sys.path.insert(0, DEV_DIR)
import aot3_dev_pad as D  # noqa: E402
import aot3_hotkeys as H  # noqa: E402
import aot3_hotkeys_dev as X  # noqa: E402  the glue between the service and the fake pad
import test_hotkeys as T  # noqa: E402  (its fakes and its Env: a temp data folder, a fake mod, a real http server)

warnings.simplefilter("ignore", ResourceWarning)
FAST = dict(poll_s=0.002, idle_s=0.002, capture_grace_s=0.0, pad_settle_s=0.0, pad_stable_s=0.15)


class DevEnv(T.Env):
    def make_dev_app(self, dev=True):
        app = H.App(data=self.data, here=HERE, port=0, roots=[("sibling", self.mods_dir), ("data", os.path.join(self.data, "hotkeys"))],
                    keys=self.keys, pad=self.pad, focus=self.focus, scan_interval=0, run_engine=True, engine_options=dict(FAST),
                    opener=self.opened.append, extensions=[X] if dev else [])
        self.apps.append(app)
        app.start()
        return app

    def setUp(self):
        super().setUp()
        self.mod = self.fake_mod()
        url = "http://127.0.0.1:%d/key/" % self.mod.server_address[1]
        self.declare("talk", T.decl("talk", [
            T.act("type", "F6", pad="Back+X", url=url + "type", label="Talk by text"),
            T.act("voice", "F7", pad="Back+RB", kind="hold", url=url + "voice", label="Talk by voice"),
            T.act("quick", "F9", pad="Back+LB", url=url + "quick", label="Quick menu"),
            T.act("solo", "F8", pad="L3", url=url + "solo", label="Solo")]))
        self.focus.value = None          # no window of ours is in front: nothing would normally be read

    def paths(self):
        return [(p, b["event"]) for p, b, _ in self.mod.events]


class DevPadTests(DevEnv):
    def test_a_hold_action_sends_down_then_up_with_the_held_time(self):
        app = self.make_dev_app()
        out = app.dev_pad({"buttons": ["back", "rb"], "ms": 400})
        self.assertEqual(self.paths(), [("/key/voice", "down"), ("/key/voice", "up")])
        held = self.mod.events[1][1]["held_ms"]
        self.assertGreaterEqual(held, 300)
        self.assertLessEqual(held, 900)
        self.assertEqual(out["fired"], ["talk/voice"])
        self.assertTrue(out["delivery"]["talk/voice"]["ok"])

    def test_a_single_button_chord_and_an_alias_work(self):
        app = self.make_dev_app()
        app.dev_pad({"buttons": ["LStick"], "ms": 120})       # LStick is L3
        self.assertEqual(self.paths(), [("/key/solo", "down")])

    def test_bad_requests_say_what_is_wrong(self):
        app = self.make_dev_app()
        for body, code in (({}, "bad_body"), ({"buttons": []}, "bad_body"), ({"buttons": "Back"}, "bad_body"), ({"buttons": [1]}, "bad_body"),
                           ({"buttons": ["Banana"]}, "bad_button"), ({"buttons": ["A", "A"]}, "bad_button"),
                           ({"buttons": ["A", "B", "X", "Y", "LB"]}, "bad_button"), ({"buttons": ["A"], "ms": "slow"}, "bad_ms"),
                           ({"buttons": ["A"], "ms": 5}, "bad_ms"), ({"buttons": ["A"], "ms": 99999}, "bad_ms"),
                           ({"buttons": ["A"], "focus": "desktop"}, "bad_focus"), (None, "bad_body")):
            with self.assertRaises(H.ApiError) as cm:
                app.dev_pad(body)
            self.assertEqual(cm.exception.code, code, body)
        self.assertEqual(self.mod.events, [])


class DevHttpTests(DevEnv):
    def setUp(self):
        super().setUp()
        self.app = self.make_dev_app()
        self.port = self.serve(self.app)

    def req(self, method, path, body=None, token=True, headers=None):
        token = {"X-Hotkeys-Token": self.app.token} if token else {}
        return testhttp.request(self.port, method, path, (body or {}) if method == "POST" else None, {**token, **(headers or {})})[:2]

    def test_health_says_dev_and_the_call_works_over_http(self):
        self.assertTrue(self.req("GET", "/health", token=False)[1]["dev"])
        st, out = self.req("POST", "/dev/pad", {"buttons": ["BACK", "X"], "ms": 300})
        self.assertEqual(st, 200, out)
        self.assertEqual(out["fired"], ["talk/type"])
        self.assertEqual(self.paths(), [("/key/type", "down")])

    def test_it_needs_the_session_token_like_every_post(self):
        st, out = self.req("POST", "/dev/pad", {"buttons": ["Back", "X"]}, token=False)
        self.assertEqual(st, 401)
        self.assertEqual(self.mod.events, [])

    def test_no_web_page_can_use_it_not_even_our_own_page(self):
        for origin in ("https://evil.example", "http://127.0.0.1:%d" % self.port):
            st, out = self.req("POST", "/dev/pad", {"buttons": ["Back", "X"]}, headers={"Origin": origin})
            self.assertEqual(st, 403, origin)
        st, _ = self.req("POST", "/dev/pad", {"buttons": ["Back", "X"]}, headers={"Host": "evil.example"})
        self.assertEqual(st, 403)
        self.assertEqual(self.mod.events, [])

    def test_a_bad_body_is_400_over_http(self):
        st, out = self.req("POST", "/dev/pad", {"buttons": ["Banana"]})
        self.assertEqual((st, out["error"]), (400, "bad_button"))

    def test_an_unknown_dev_path_is_404(self):
        self.assertEqual(self.req("POST", "/dev/other", {})[0], 404)


class WithoutDevTests(DevEnv):
    def test_install_switches_on_by_argument_and_takes_it_out_of_the_list(self):
        saved = list(H.EXTENSIONS)
        try:
            del H.EXTENSIONS[:]
            argv = ["aot3_hotkeys.py", "--dev", "--port", "1"]
            self.assertTrue(X.install(H, argv))
            self.assertEqual(argv, ["aot3_hotkeys.py", "--port", "1"])
            self.assertEqual(H.EXTENSIONS, [X])
            del H.EXTENSIONS[:]
            self.assertFalse(X.install(H, ["aot3_hotkeys.py"]))
            self.assertEqual(H.EXTENSIONS, [])
        finally:
            H.EXTENSIONS[:] = saved
