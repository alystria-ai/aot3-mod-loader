"""Tests for the talk pause (talkpause.py) and its routes in AOT3 Game State.
No game: a fake game holds the pause menu state, takes Esc taps and answers what a picture would show. A fake clock drives the
watchdog and the time cap. The HTTP part runs Game State's handler on a random local port with the game side faked.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aot3_testguard import here  # noqa: E402  first, it keeps the tests off the live data folder
import aot3_testhttp as testhttp  # noqa: E402
import threading
import unittest
import unittest.mock
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import talkpause as tp  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeGame:
    """The pause menu opens and closes on Esc like the real one. opens_after: looks needed before the menu shows."""

    def __init__(self, screen="gameplay", hook=True, build=True, opens=True):
        self.menu = False
        self.page = False          # the player opened a page of the pause menu (Options)
        self.screen, self.hook, self.build, self.opens = screen, hook, build, opens
        self.taps = 0
        self.block = []            # every keyblock call, True or False

    def tap(self):
        if not self.hook:
            return False
        self.taps += 1
        if self.page:
            self.page = False      # Esc on a page goes back to the top level
            return True
        if self.opens or self.menu:
            self.menu = not self.menu
        return True

    def look(self):
        return "pause" if self.menu and not self.page else "other"

    def keyblock(self, on):
        self.block.append(on)

    def ready(self):
        if not self.build:
            return False, "unknown game build"
        if not self.hook:
            return False, "AOT3 Hook is not loaded"
        return True, ""

    def screen_now(self):
        return ("pause_menu" if self.menu else self.screen), 0.5


def make(game, clock=None):
    clock = clock or Clock()
    logs = []
    p = tp.TalkPause(game.tap, game.look, game.keyblock, game.ready, game.screen_now, clock=clock, sleep=clock.sleep,
                     log=logs.append)
    return p, clock, logs


class PauseTests(unittest.TestCase):
    def test_pause_opens_the_menu_with_one_esc_and_blocks_the_keys(self):
        g = FakeGame()
        p, _, _ = make(g)
        r = p.pause("talk")
        self.assertEqual(r, {"ok": True, "paused": True, "method": "menu"})
        self.assertTrue(g.menu)
        self.assertEqual(g.taps, 1)
        self.assertTrue(g.block and g.block[0] is True)
        self.assertTrue(p.status()["paused"])

    def test_resume_closes_the_menu_and_frees_the_keys(self):
        g = FakeGame()
        p, _, _ = make(g)
        p.pause()
        r = p.resume("talk ended")
        self.assertTrue(r["ok"] and r["was_paused"])
        self.assertFalse(g.menu)
        self.assertEqual(g.taps, 2)
        self.assertIs(g.block[-1], False)
        self.assertFalse(p.status()["paused"])

    def test_resume_presses_nothing_when_the_player_closed_the_menu(self):
        g = FakeGame()
        p, _, _ = make(g)
        p.pause()
        g.menu = False          # the player closed it (mouse, or a key the block did not cover)
        r = p.resume()
        self.assertEqual(g.taps, 1)
        self.assertFalse(g.menu)          # pressing Esc here would have opened the menu again
        self.assertIn("nothing pressed", r["note"])

    def test_resume_without_a_pause_does_nothing(self):
        g = FakeGame()
        p, _, _ = make(g)
        r = p.resume()
        self.assertFalse(r["was_paused"])
        self.assertEqual(g.taps, 0)
        self.assertEqual(g.block, [])

    def test_refused_when_the_player_has_the_menu_open_already(self):
        g = FakeGame()
        g.menu = True
        g.screen_now = lambda: ("gameplay", 0.5)     # Game State has not seen it yet
        p, _, _ = make(g)
        r = p.pause()
        self.assertFalse(r["ok"])
        self.assertEqual(g.taps, 0)
        self.assertTrue(g.menu)

    def test_a_screen_that_cannot_be_read_presses_nothing(self):
        # live 8 Dec: the screen kind read failed while another read ran, so a failed read must press nothing
        g = FakeGame()
        p, _, _ = make(g)

        def broken():
            raise OSError("Another RecognizeAsync operation is already running!")
        p.look = broken
        r = p.pause()
        self.assertFalse(r["ok"])
        self.assertEqual(g.taps, 0)
        p.look = g.look
        p.pause()
        p.look = broken
        r = p.resume()
        self.assertFalse(r["ok"])
        self.assertIn("nothing pressed", r["reason"])
        self.assertEqual(g.taps, 1)
        self.assertFalse(p.paused)


class WatchdogTests(unittest.TestCase):
    def test_no_beat_for_2_seconds_resumes(self):
        g = FakeGame()
        p, clock, _ = make(g)
        p.pause()
        clock.t += 1.9
        self.assertIsNone(p.tick())
        clock.t += 0.2
        r = p.tick()
        self.assertIn("watchdog", r["why"])
        self.assertFalse(g.menu)
        self.assertFalse(p.paused)
        self.assertEqual(p.status()["counts"]["watchdog"], 1)

    def test_the_time_cap_ends_even_a_beating_pause(self):
        g = FakeGame()
        p, clock, _ = make(g)
        p.pause()
        out = None
        while out is None and clock.t < 1000 + tp.MAX_S + 10:
            clock.t += 0.5
            p.beat()
            out = p.tick()
        self.assertIn("time cap", out["why"])
        self.assertFalse(g.menu)

    def test_the_game_ending_forgets_the_pause_without_a_key(self):
        g = FakeGame()
        p, _, _ = make(g)
        p.pause()
        p.game_gone()
        self.assertFalse(p.paused)
        self.assertEqual(g.taps, 1)
        self.assertIs(g.block[-1], False)


class FakeFreeze:
    def __init__(self, works=True):
        self.works, self.on, self.beats, self.calls = works, False, 0, []

    def try_on(self):
        self.calls.append("try")
        if not self.works:
            return False, "the AOT3 AI plugin pause block is not there"
        self.on = True
        return True, ""

    def beat(self):
        self.beats += 1

    def off(self):
        self.calls.append("off")
        self.on = False


class FreezeTests(unittest.TestCase):
    def make(self, game, freeze):
        clock = Clock()
        p = tp.TalkPause(game.tap, game.look, game.keyblock, game.ready, game.screen_now, clock=clock, sleep=clock.sleep,
                         log=lambda m: None, freeze=freeze)
        return p, clock

    def test_the_freeze_is_tried_first_and_needs_no_esc_or_key_block(self):
        g, fz = FakeGame(), FakeFreeze()
        p, clock = self.make(g, fz)
        r = p.pause("talk")
        self.assertEqual(r, {"ok": True, "paused": True, "method": "freeze"})
        self.assertEqual((g.taps, g.block, g.menu), (0, [], False))
        self.assertTrue(fz.on)
        clock.t += 0.25
        p.beat()
        p.tick()
        self.assertEqual(fz.beats, 1)
        self.assertEqual(g.block, [])                 # no key block for a freeze
        self.assertEqual(p.status()["method"], "freeze")
        r = p.resume("talk ended")
        self.assertEqual(r["method"], "freeze")
        self.assertFalse(fz.on)
        self.assertEqual(g.taps, 0)
        self.assertEqual(p.counts["freeze"], 1)

    def make_gated(self, game, freeze, freeze_ok, menu_ok):
        clock = Clock()
        logs = []
        p = tp.TalkPause(game.tap, game.look, game.keyblock, game.ready, game.screen_now, clock=clock, sleep=clock.sleep,
                         log=logs.append, freeze=freeze, freeze_ok=freeze_ok, menu_ok=menu_ok)
        return p, logs

    def test_a_patched_exe_that_differs_at_the_freeze_spots_skips_only_the_freeze(self):
        g, fz = FakeGame(), FakeFreeze()
        p, logs = self.make_gated(g, fz, lambda: (False, "the exe differs at a spot the freeze needs (freeze.latch: byte 3)"),
                                  lambda: (True, ""))
        r = p.pause("talk")
        self.assertEqual(r["method"], "menu")
        self.assertEqual(fz.calls, [])                 # the plugin was never asked
        self.assertEqual(p.counts["freeze_fallback"], 1)
        self.assertTrue(any("freeze.latch" in m for m in logs))
        p.resume("done")
        self.assertFalse(g.menu)

    def test_a_patched_exe_that_differs_at_the_menu_spots_skips_only_the_menu(self):
        g, fz = FakeGame(), FakeFreeze()
        p, _ = self.make_gated(g, fz, lambda: (True, ""), lambda: (False, "the exe differs at a spot the pause menu needs"))
        self.assertEqual(p.pause("talk")["method"], "freeze")          # the freeze still works
        p.resume("done")
        g2, fz2 = FakeGame(), FakeFreeze(works=False)
        p2, _ = self.make_gated(g2, fz2, lambda: (True, ""), lambda: (False, "the exe differs at a spot the pause menu needs"))
        r = p2.pause("talk")                                           # no freeze, and no menu either: refused, no Esc pressed
        self.assertFalse(r["ok"])
        self.assertIn("pause menu needs", r["reason"])
        self.assertEqual((g2.taps, g2.block), (0, []))

    def test_the_freeze_obeys_the_same_refusals_and_watchdog(self):
        g, fz = FakeGame(screen="title"), FakeFreeze()
        p, clock = self.make(g, fz)
        self.assertFalse(p.pause("talk")["ok"])
        self.assertEqual(fz.calls, [])               # not in gameplay: the freeze is never asked
        g.screen = "gameplay"
        self.assertTrue(p.pause("talk")["ok"])
        clock.t += tp.LEASE_S + 0.1
        r = p.tick()
        self.assertIn("watchdog", r["why"])
        self.assertFalse(fz.on)
        self.assertTrue(p.pause("talk")["ok"])
        p.game_gone()
        self.assertFalse(fz.on)
        self.assertFalse(p.paused)

    def test_freeze_pause_adapter_with_a_fake_plugin(self):
        clock = Clock()

        class Block:
            available = True

            def __init__(self, state):
                self.state, self.wanted = state, None

            def want(self, on):
                self.wanted = on

            def beat(self):
                pass

            def read(self):
                return {"state": self.state}
        ok = tp.FreezePause(block=Block(1), clock=clock, sleep=clock.sleep)
        self.assertEqual(ok.try_on(), (True, ""))
        unknown = tp.FreezePause(block=Block(-1), clock=clock, sleep=clock.sleep)
        ok_, why = unknown.try_on()
        self.assertFalse(ok_)
        # state -1 is the plugin's patch spot check saying no: another game build OR a spot the freeze needs differs (patched exe)
        self.assertEqual(why, "the AOT3 AI plugin does not accept this exe: another game build, or a patch spot the freeze needs "
                              "differs (see aot3_ai.log)")
        self.assertNotIn("unknown game build", why)
        self.assertFalse(unknown.block.wanted)
        silent = Block(0)
        self.assertEqual(tp.FreezePause(block=silent, clock=clock, sleep=clock.sleep).try_on(), (False, "the plugin did not answer"))
        self.assertFalse(silent.wanted)
        gone = tp.FreezePause(clock=clock, sleep=clock.sleep, exists=lambda: False)
        self.assertFalse(gone.try_on()[0])
        self.assertTrue(tp.PREFER_FREEZE, "the freeze is the default since its live proof (round L12)")

    def test_freeze_wanted_follows_the_default_and_the_environment(self):
        self.assertTrue(tp.freeze_wanted(None, prefer=True))
        self.assertFalse(tp.freeze_wanted(None, prefer=False))
        self.assertTrue(tp.freeze_wanted("1", prefer=False), "=1 forces it on")
        self.assertFalse(tp.freeze_wanted("0", prefer=True), "=0 turns it off, the pause menu is used")
        self.assertTrue(tp.freeze_wanted("", prefer=True), "an empty value changes nothing")
        self.assertEqual(tp.freeze_wanted(None), tp.PREFER_FREEZE)


class KeyBlockTests(unittest.TestCase):
    """The real mapping layout, on a mapping of a private name (the hook's name is never touched by the tests)."""

    @here
    def test_block_and_release_follow_the_hook_layout(self):
        import mmap
        import struct
        name = "Local\\AOT3TalkPauseTest%d" % os.getpid()
        keep = mmap.mmap(-1, tp.KEYBLOCK_SIZE, tagname=name)
        hi = tp.HookInput()
        hi._kb = mmap.mmap(-1, tp.KEYBLOCK_SIZE, tagname=name)
        hi.keyblock(True)
        self.assertEqual([i for i in range(256) if keep[i]], sorted(tp.BLOCK_KEYS))
        self.assertEqual(struct.unpack_from("<i", keep, 264)[0], 1)
        self.assertGreater(struct.unpack_from("<q", keep, 256)[0], 1.7e12)
        hi.keyblock(False)
        self.assertEqual(struct.unpack_from("<q", keep, 256)[0], 0)
        self.assertEqual(bytes(keep[0:256]), bytes(256))

    @here
    def test_release_leaves_another_tools_block_alone(self):
        import mmap
        import struct
        name = "Local\\AOT3TalkPauseTest2%d" % os.getpid()
        keep = mmap.mmap(-1, tp.KEYBLOCK_SIZE, tagname=name)
        keep[0x39] = 1                                     # someone hides Space too
        struct.pack_into("<q", keep, 256, 123)
        hi = tp.HookInput()
        hi._kb = mmap.mmap(-1, tp.KEYBLOCK_SIZE, tagname=name)
        hi.keyblock(False)
        self.assertEqual(keep[0x39], 1)
        self.assertEqual(struct.unpack_from("<q", keep, 256)[0], 123)

    def test_no_hook_means_no_tap(self):
        hi = tp.HookInput(sleep=lambda s: None)
        with unittest.mock.patch.object(tp, "mapping_exists", return_value=False):
            self.assertFalse(hi.tap_esc())
            self.assertFalse(hi.hook_loaded())


@here
class RouteTests(unittest.TestCase):
    """POST /pause, /pause/beat, /resume and GET /pause of Game State, with the game side faked."""

    @classmethod
    def setUpClass(cls):
        import aot3_gamestate as ag
        cls.ag = ag
        cls.game = FakeGame()
        cls.orig = ag.talk
        ag.talk, _, _ = make(cls.game)
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), ag.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.ag.talk = cls.orig

    def req(self, method, path, body=None, headers=None):
        return testhttp.request(self.srv.server_address[1], method, path, (body or {}) if method == "POST" else None, headers)[:2]

    def test_pause_beat_resume_and_status(self):
        code, r = self.req("POST", "/pause", {"owner": "talk"})
        self.assertEqual((code, r["paused"]), (200, True))
        self.assertTrue(self.req("GET", "/pause")[1]["paused"])
        self.assertTrue(self.req("GET", "/state")[1]["talk_paused"])
        self.assertTrue(self.req("POST", "/pause/beat", {})[1]["paused"])
        code, r = self.req("POST", "/resume", {"why": "test"})
        self.assertTrue(r["was_paused"])
        self.assertFalse(self.game.menu)
        self.assertFalse(self.req("GET", "/state")[1]["talk_paused"])

    def test_a_web_page_may_not_pause_the_game(self):
        code, r = self.req("POST", "/pause", {}, {"Origin": "http://example.com"})
        self.assertEqual(code, 403)
        code, r = self.req("POST", "/resume", {}, {"Origin": "null"})
        self.assertEqual(code, 403)
