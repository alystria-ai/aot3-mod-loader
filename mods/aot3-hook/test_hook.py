"""Tests for what AOT3 Hook does with the game's mouse, keyboard, cursor clip and focus (player report of 12 Dec 2026: the mouse
crossed into the second monitor with the Mod Loader installed). No game, no game folder, no real input.

Cause found: the fifth byte patch ("clip gate", rva 0x34E8A5B) made the game's own cursor clip function take its release path
every time, so the game never confined the mouse to its window and never centred it, even in front. It is gone. Besides that the
hook forced every DirectInput keyboard and mouse to the background level 0xA and hid every failure. The game's own level (0x6) now
passes through unless aot3hook.ini says input_background=1.

1. src\\test_input.cpp --rules: the pure rules of src\\inputrules.h.
2. The same program as a stand-in game: it loads the shipped aot3_hook.dll, hands it a fake IDirectInput8 the way AOT3 Mod Loader
   does and drives a fake keyboard and mouse through the hooked vtables. Not in front, so the real data is blanked and the injected
   key (Local\\AOT3KeyInject) still arrives. Checked in both modes, with working and failing fake devices. The two cursor imports
   (ClipCursor, SetCursorPos) must be hooked.
3. No byte patch touches the game's cursor clip function, and nothing in the hook or the loader asks for the foreground, the focus
   or the mouse capture.

Needs Visual Studio 2022 Community for 1 and 2 (skipped without it).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
import re
import shutil
import subprocess
import tempfile
import unittest
import struct
import uuid
import json
import concurrent.futures
import importlib.util
import random
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
SRC = os.path.join(HERE, "src")
DLL = os.path.join(HERE, "aot3_hook.dll")
LOADER_SRC = os.path.join(ROOT, "mods", "aot3-modloader", "src")
sys.path.insert(0, os.path.join(ROOT, "prototype", "re"))
try:
    import make_sites  # noqa: E402
except ImportError:
    raise unittest.SkipTest("the tool that makes the tables from the game exe is not here")

CLIP_FUNCTION = (0x34E8A40, 0x34E8B60)       # the game's cursor clip function and the one after it, from the full game exe


sys.path.insert(0, os.path.dirname(HERE))
from aot3_cppcache import NO_WINDOW, VCVARS, make, mapping_exists, needs_studio, python_host, read_log, run_hidden, scratch  # noqa: E402


def parse(out):
    """"a=1 b=2" lines become flat keys, "name x=1 y=2" lines become {name: {x: 1, y: 2}}."""
    res = {}
    for ln in out.splitlines():
        parts = ln.split(" ")
        if "=" in parts[0]:
            for p in parts:
                k, v = p.split("=", 1)
                res[k] = v
        else:
            res[parts[0]] = dict(p.split("=", 1) for p in parts[1:] if "=" in p)
    return res


@needs_studio
class InputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = scratch(cls)
        # the test build of the hook: the same source, but "in front" comes from the stand-in game (test_gamefront.h in the place of gamefront.h), so
        # the in front rules are tested without ever taking the real foreground. Never shipped.
        src = os.path.join(cls.tmp, "src")
        os.makedirs(src)
        for n in os.listdir(SRC):
            if n.endswith((".cpp", ".h")):
                shutil.copyfile(os.path.join(SRC, n), os.path.join(src, n))
        shutil.copyfile(os.path.join(SRC, "test_gamefront.h"), os.path.join(src, "gamefront.h"))
        cls.exe, cls.front_dll = make(cls.tmp, src, ("test_input.exe", "test_input.cpp", "", "user32.lib kernel32.lib"),
                                      ("aot3_hook_testfront.dll", "aot_bg_mod.cpp", "", "user32.lib kernel32.lib"))

    def test_the_cpp_rules_pass(self):
        out = run_hidden([self.exe, "--rules"])
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn(" 0 failed", out.stdout)

    def game(self, ini=None, fail=False, front=False, switch=False, dll_from=None, rc=0, clip=False):
        """Runs the stand-in game in a fresh folder. Returns (parsed output, log text). front: the game is in front from the start,
        switch: background frames, then in front (both need the test build of the hook, dll_from=self.front_dll)."""
        g = tempfile.mkdtemp(prefix="game ", dir=self.tmp)
        host = os.path.join(g, "game.exe")
        shutil.copy2(self.exe, host)
        dll = os.path.join(g, "aot3_hook.dll")
        shutil.copy2(dll_from or DLL, dll)
        if ini is not None:
            with open(os.path.join(g, "aot3hook.ini"), "w", encoding="ascii") as f:
                f.write(ini)
        env = dict(os.environ)
        for k, on in (("FAKE_FAIL", fail), ("FAKE_FRONT", front), ("FAKE_SWITCH", switch), ("FAKE_CLIP", clip)):
            env.pop(k, None)
            if on:
                env[k] = "1"
        p = run_hidden([host, dll], cwd=g, env=env)
        self.assertEqual(p.returncode, rc, p.stdout + p.stderr)
        log = read_log(g, "aot_bg_mod.log")
        return parse(p.stdout), log

    def need_free_mappings(self):
        if mapping_exists("Local\\AOT3KeyInject") or mapping_exists("Local\\AOT3Hook_KeyBlock"):
            self.skipTest("a game or a tool owns the AOT3 Hook mappings right now, not touching them")

    @unittest.skipUnless(os.path.exists(DLL), "aot3_hook.dll has not been built")
    def test_the_game_keeps_its_own_cooperative_level_and_the_cursor_imports_are_hooked(self):
        self.need_free_mappings()
        for fail in (False, True):
            r, log = self.game(fail=fail)
            self.assertEqual(r["clip_hooked"], "1")
            self.assertEqual(r["setpos_hooked"], "1")
            self.assertEqual(r["create_wrapped"], "1")
            self.assertEqual(r["foreground"], "0")
            self.assertEqual(r["kbd_coop"], "0x6", "the game's own level passes through")
            self.assertEqual(r["mouse_coop"], "0x6")
            self.assertEqual(r["kbd_coop_nowinkey"], "0x16")
            self.assertIn("keyboard and mouse keep the game's own cooperative level", log)
            self.assertIn("keyboard SetCooperativeLevel 0x6 left as the game set it", log)
            self.assertIn("mouse SetCooperativeLevel 0x6 left as the game set it", log)
            self.assertNotIn("forced to", log)
            self.assertIn("cursor imports hooked 2", log)

    @unittest.skipUnless(os.path.exists(DLL), "aot3_hook.dll has not been built")
    def test_background_clipcursor_calls_are_swallowed_and_never_reach_the_real_api(self):
        # Live round L27: the hook turned every background ClipCursor(rect) into a real ClipCursor(NULL) and freed the cursor clip
        # of the app in front. Now the game's calls are answered TRUE and nothing happens (the stand-in game owns no clip, so the
        # system clip must read the same before and after). Only the game's own leftover clip is ever freed, see ClipIsGameLeftover.
        self.need_free_mappings()
        r, log = self.game(clip=True)
        self.assertEqual(r["clip_calls"], {"a": "1", "b": "1", "c": "1", "unchanged": "1"})
        self.assertIn("blocked ClipCursor total 1", log)
        self.assertNotIn("freed the game's own leftover cursor clip", log)

    @unittest.skipUnless(os.path.exists(DLL), "aot3_hook.dll has not been built")
    def test_in_the_background_real_input_is_blanked_and_injected_input_still_arrives(self):
        self.need_free_mappings()
        for fail in (False, True):
            r, log = self.game(fail=fail)
            self.assertEqual(r["inject_block"], "1")
            ks = r["kbd_state"]
            self.assertEqual(ks["hr"], "0x00000000", "a failing device is answered ok while the game is not in front")
            self.assertEqual(ks["k01"], "0x00", "the real keys (0x55 from the fake device) never reach a game in the background")
            self.assertEqual(ks["k30"], "0x00")
            self.assertEqual(ks["k1e"], "0x80", "the injected key arrives")
            ms = r["mouse_state"]
            self.assertEqual(ms["hr"], "0x00000000")
            self.assertEqual(ms["k01"], "0x00")
            kd = r["kbd_data"]
            self.assertEqual(kd["hr"], "0x00000000")
            self.assertEqual(kd["n"], "1", "the real B key event is dropped, the injected key goes in")
            self.assertEqual(kd["first_ofs"], "0x1e")
            md = r["mouse_data"]
            self.assertEqual(md["n"], "0")

    @unittest.skipUnless(os.path.exists(DLL), "aot3_hook.dll has not been built")
    def test_each_vtable_calls_its_own_real_function(self):
        # audit of 12 Dec 2026: IDirectInput8A and IDirectInput8W have their own vtables and CreateDevice functions, and a wrapper
        # can give a device its own vtable. A single real pointer per slot sent calls through one vtable into the other's function.
        self.need_free_mappings()
        g = tempfile.mkdtemp(prefix="game ", dir=self.tmp)
        host = os.path.join(g, "game.exe")
        shutil.copy2(self.exe, host)
        dll = os.path.join(g, "aot3_hook.dll")
        shutil.copy2(DLL, dll)
        p = run_hidden([host, "--vtables", dll], cwd=g)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        r = parse(p.stdout)
        self.assertEqual(r["create_a"], "1", p.stdout)
        self.assertEqual(r["create_w"], "1", p.stdout)
        self.assertEqual(r["wrong_object"], "0", p.stdout)
        self.assertEqual(r["loop"], "0", "another mod's hook over ours and ours must not call each other forever: " + p.stdout)
        self.assertEqual(r["other_mod_hr"], "0x00000000", p.stdout)

    @unittest.skipUnless(os.path.exists(DLL), "aot3_hook.dll has not been built")
    def test_a_game_folder_outside_the_windows_code_page_gets_its_log_status_and_settings(self):
        # audit of 12 Dec 2026: the hook used ANSI paths, so a folder name like this one (Cyrillic, not in code page 1252) gave
        # no aot_bg_mod.log, no aot3_hook.status.json and the defaults instead of aot3hook.ini
        self.need_free_mappings()
        g = tempfile.mkdtemp(prefix="game Жизнь ", dir=self.tmp)
        host = os.path.join(g, "game.exe")
        shutil.copy2(self.exe, host)
        dll = os.path.join(g, "aot3_hook.dll")
        shutil.copy2(DLL, dll)
        with open(os.path.join(g, "aot3hook.ini"), "w", encoding="ascii") as f:
            f.write("[hook]\ninput_background=1\n")
        p = run_hidden([host, "aot3_hook.dll"], cwd=g)          # the stand-in takes ANSI arguments, the file sits beside it
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(os.path.exists(os.path.join(g, "aot_bg_mod.log")), os.listdir(g))
        self.assertTrue(os.path.exists(os.path.join(g, "aot3_hook.status.json")), os.listdir(g))
        self.assertEqual(parse(p.stdout)["kbd_coop"], "0xa", "aot3hook.ini input_background=1 was read")

    @unittest.skipUnless(os.path.exists(DLL), "aot3_hook.dll has not been built")
    def test_acquire_failing_in_the_background_is_answered_ok_but_never_in_the_forced_mode(self):
        self.need_free_mappings()
        r, log = self.game(fail=True)
        self.assertEqual(r["kbd_acquire"]["hr"], "0x00000000")
        self.assertEqual(r["mouse_acquire"]["hr"], "0x00000000")
        self.assertIn("Acquire failed with 0x80070005 while the game is in the background, answered ok", log)
        r, log = self.game(ini="[hook]\ninput_background=1\n", fail=True)
        self.assertEqual(r["kbd_acquire"]["hr"], "0x80070005")
        r, log = self.game(fail=False)
        self.assertEqual(r["kbd_acquire"]["hr"], "0x00000000")

    @unittest.skipUnless(os.path.exists(DLL), "aot3_hook.dll has not been built")
    def test_input_background_1_brings_the_old_forced_level_back(self):
        self.need_free_mappings()
        r, log = self.game(ini="[hook]\ninput_background=1\n")
        self.assertEqual(r["kbd_coop"], "0xa")
        self.assertEqual(r["mouse_coop"], "0xa")
        self.assertEqual(r["kbd_coop_nowinkey"], "0x1a")
        self.assertIn("input_background=1: keyboard and mouse are forced to the background level", log)
        self.assertIn("keyboard SetCooperativeLevel 0x6 forced to 0xa (input_background=1)", log)
        self.assertEqual(r["kbd_state"]["k1e"], "0x80")
        r, log = self.game(ini="[hook]\ninput_background=1\n", fail=True)
        self.assertEqual(r["kbd_state"]["hr"], "0x00000000")

    # ---------------------------------------------------------------- the game's own read loop (L24: background input was dead)
    # The game reads like this (AOT3.exe rva 0xBB3C90 mouse, 0xBB4B10 keyboard): Poll, and when that answers more than 1 it calls
    # Acquire and skips the frame. A foreground level device that is not in front answers Poll with DIERR_NOTACQUIRED.
    def assert_bg_loop(self, r):
        k, m = r["loop_kbd"], r["loop_mouse"]
        self.assertEqual(k["poll"], "0x00000001", "Poll of a game in the background is answered DI_NOEFFECT, so the game reads")
        self.assertEqual(k["reads"], "3", "the game read its keyboard every frame")
        self.assertEqual(k["injected"], "1", "the injected D key reaches the game's own read")
        self.assertEqual(k["real"], "0", "the real B key never reaches a game in the background")
        self.assertEqual(m["poll"], "0x00000001")
        self.assertEqual(m["reads"], "3")
        self.assertEqual(m["x0"], "250", "the injected mouse move reaches the game, and only it")
        self.assertEqual(m["b1"], "0x00")

    @unittest.skipUnless(os.path.exists(DLL), "aot3_hook.dll has not been built")
    def test_a_foreground_level_device_in_the_background_still_gets_the_injected_keys_and_mouse(self):
        self.need_free_mappings()
        for fail in (False, True):
            r, log = self.game(fail=fail)
            self.assertEqual(r["kbd_coop"], "0x6")
            self.assert_bg_loop(r)
            self.assertIn("Poll failed with 0x8007000c while the game is in the background, answered ok", log)

    @unittest.skipUnless(os.path.exists(DLL), "aot3_hook.dll has not been built")
    def test_the_forced_background_level_reads_in_the_background_without_any_answered_poll(self):
        self.need_free_mappings()
        r, log = self.game(ini="[hook]\ninput_background=1\n")
        self.assertEqual(r["kbd_coop"], "0xa")
        self.assert_bg_loop(r)
        self.assertNotIn("Poll failed", log)

    def test_in_front_everything_passes_through_untouched(self):
        self.need_free_mappings()
        r, log = self.game(front=True, dll_from=self.front_dll)
        self.assertEqual(r["foreground"], "1")
        self.assertEqual(r["kbd_coop"], "0x6")
        self.assertEqual(r["kbd_state"]["hr"], "0x8007000c", "a device not yet acquired: in front the game sees the real failure")
        self.assertEqual(r["kbd_acquire"]["hr"], "0x00000000")
        k, m = r["loop_kbd"], r["loop_mouse"]
        self.assertEqual(k["poll"], "0x00000001", "the real Poll answer")
        self.assertEqual(k["reads"], "3")
        self.assertEqual(k["real"], "3", "the real keys reach the game in front")
        self.assertEqual(m["reads"], "3")
        self.assertEqual(m["b1"], "0x55", "the real mouse buttons reach the game in front")
        self.assertEqual(m["x0"], str(0x55555555 + 250), "the real mouse move stands, a mod's move is added")
        self.assertNotIn("Poll failed", log)
        self.assertNotIn("Acquire failed", log)
        # a device that fails in front: the game sees every real failure and acquires again itself, exactly as unmodded
        r, log = self.game(front=True, fail=True, dll_from=self.front_dll)
        k, m = r["loop_kbd"], r["loop_mouse"]
        for d in (k, m):
            self.assertEqual(d["poll"], "0x8007000c")
            self.assertEqual(d["reads"], "0")
            self.assertEqual(d["acquires"], "3")
            self.assertEqual(d["acquire_hr"], "0x80070005")
        self.assertNotIn("answered ok", log)

    def test_back_in_front_the_game_gets_its_devices_back_the_stock_way(self):
        self.need_free_mappings()
        r, log = self.game(switch=True, dll_from=self.front_dll)
        self.assert_bg_loop(r)
        k, m = r["front_kbd"], r["front_mouse"]
        for d in (k, m):
            self.assertEqual(d["poll"], "0x8007000c", "the first frame in front sees the real not acquired answer")
            self.assertEqual(d["acquires"], "1", "so the game acquires its device again by itself")
            self.assertEqual(d["acquire_hr"], "0x00000000")
            self.assertEqual(d["reads"], "2", "and reads the real device from the next frame on")
        self.assertEqual(k["real"], "2")
        self.assertEqual(m["b1"], "0x55")

    @unittest.skipUnless(os.path.exists(DLL), "aot3_hook.dll has not been built")
    def test_the_shipped_hook_has_no_test_switch(self):
        with open(DLL, "rb") as f:
            self.assertNotIn(b"AOT3HookTest_SetFront", f.read())
        self.need_free_mappings()
        r, log = self.game(front=True, rc=3)
        self.assertEqual(r["front_unsupported"], "1")


class NoCursorPatchTests(unittest.TestCase):
    def test_no_byte_patch_touches_the_games_cursor_clip_function(self):
        for name, rva, n in make_sites.HOOK_PATCHES:
            self.assertFalse(CLIP_FUNCTION[0] <= rva < CLIP_FUNCTION[1], "%s at 0x%x is inside the cursor clip function" % (name, rva))
        self.assertNotIn("patch.clip_gate", [n for n, _, _ in make_sites.HOOK_PATCHES])
        self.assertEqual(len(make_sites.HOOK_PATCHES), 4)
        with open(os.path.join(SRC, "bytepatch.h"), encoding="utf-8") as f:
            code = "\n".join(l for l in f.read().splitlines() if not l.strip().startswith("//"))
        self.assertNotIn("0x34E8A5B", code)
        self.assertNotIn("clip_gate", code)

    def test_the_stock_clip_function_is_still_stock_after_every_patch_the_hook_makes(self):
        exe = os.path.join(ROOT, "fullgame", "AOT3.exe")
        if not os.path.exists(exe):
            self.skipTest("fullgame\\AOT3.exe is missing")
        e = make_sites.Exe(exe)
        stock = e.read(CLIP_FUNCTION[0], CLIP_FUNCTION[1] - CLIP_FUNCTION[0])
        # the gate of the function: cmp byte [rip+x], 0 then je to the release path. The immediate must be 0, as in the stock exe.
        self.assertEqual(stock[0x15:0x17], b"\x80\x3d")
        self.assertEqual(stock[0x1b], 0x00)
        self.assertEqual(stock[0x1f:0x21], b"\x0f\x84")

    def test_nothing_of_ours_asks_for_the_foreground_the_focus_or_the_mouse(self):
        words = re.compile(r"\b(SetForegroundWindow|SetFocus|SetActiveWindow|AttachThreadInput|BringWindowToTop|SwitchToThisWindow|"
                           r"SetCapture|SendInput|mouse_event|keybd_event|SetWindowPos|ShowCursor|LockSetForegroundWindow|"
                           r"SetCursorPos|ClipCursor)\b")
        allowed = {"aot_bg_mod.cpp": {"SetCursorPos", "ClipCursor"}}      # only the two import hooks, which act while the game is not in front
        folders = [(SRC, ".cpp"), (SRC, ".h"), (LOADER_SRC, ".cpp"), (LOADER_SRC, ".h")]
        for folder, ext in folders:
            for n in sorted(os.listdir(folder)):
                if not n.endswith(ext) or n.startswith("test_"):
                    continue
                with open(os.path.join(folder, n), encoding="utf-8", errors="replace") as f:
                    for no, line in enumerate(f, 1):
                        code = line.split("//", 1)[0]
                        for m in words.finditer(code):
                            self.assertIn(m.group(1), allowed.get(n, set()), "%s:%d uses %s" % (n, no, m.group(1)))


# ---------------------------------------------------------------- Keyblock
# Tests for the AOT3 Hook key block (v25), with no game and no DirectInput.
OVERLAY_DIR = os.path.join(os.path.dirname(HERE), "aot3-overlay")
sys.path.insert(0, OVERLAY_DIR)
import aot3_overlay as ov  # noqa: E402


@needs_studio
class KeyBlockHookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exe, = make(scratch(cls), SRC, ("test_keyblock.exe", "test_keyblock.cpp", "", "kernel32.lib"))

    def test_the_cpp_self_tests_pass(self):
        out = run_hidden([self.exe])
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("0 failed", out.stdout)

    def test_python_writes_and_cpp_reads_the_same_layout(self):
        name = "Local\\AOT3Hook_KeyBlock_test_%s" % uuid.uuid4().hex
        kb = ov.KeyBlock(name=name)
        try:
            kb.block()
            out = run_hidden([self.exe, "--read", name]).stdout.strip()
            self.assertRegex(out, r"^layout=1 active=1 heartbeat=\d{13} blocked=01,1c,9c,c8,d0$")
            kb.block((0xC8,))
            self.assertTrue(run_hidden([self.exe, "--read", name]).stdout.strip().endswith("blocked=c8"))
            kb.clear()
            out = run_hidden([self.exe, "--read", name]).stdout.strip()
            self.assertIn("active=0 heartbeat=0 blocked=", out)
            # a heartbeat three seconds old is stale for the hook
            kb.block()
            struct.pack_into("<q", kb.buf, 256, int(kb.clock() * 1000) - 3000)
            self.assertIn("active=0", run_hidden([self.exe, "--read", name]).stdout)
        finally:
            kb.close()

    def test_cpp_writes_and_python_reads_the_same_layout(self):
        name = "Local\\AOT3Hook_KeyBlock_test_%s" % uuid.uuid4().hex
        p = subprocess.Popen([self.exe, "--hold", name], creationflags=NO_WINDOW, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(p.stdout.readline().strip(), "ready")
            kb = ov.KeyBlock(name=name)
            state = kb.read()
            self.assertTrue(state["active"])
            self.assertEqual(state["mask"], [0x01, 0x1C])
            self.assertEqual(state["layout"], 1)
            kb.close()
        finally:
            p.stdin.write("\n")
            p.stdin.flush()
            p.wait(timeout=10)
            p.stdin.close()
            p.stdout.close()


@unittest.skipUnless(os.path.exists(DLL), "aot3_hook.dll has not been built")
class BuiltDllTests(unittest.TestCase):
    """Loads the built DLL in a copy of python.exe that sits in its own temp folder."""

    def test_the_dll_creates_the_mapping_and_follows_the_heartbeat(self):
        if mapping_exists(ov.KEYBLOCK_NAME):
            self.skipTest("a game or an overlay owns Local\\AOT3Hook_KeyBlock right now, not touching it")
        tmp = scratch(self)
        host = python_host(tmp, hookcopy_dll=DLL, child_py="""
import ctypes, sys
dll = ctypes.CDLL(sys.argv[1])
print('ready', dll.AOT3Hook_Version(), flush=True)
for line in sys.stdin:
    if line.strip() == 'check':
        print(dll.AOT3Hook_KeyBlockActive(), flush=True)
    else:
        break
""")
        p = subprocess.Popen([host, os.path.join(tmp, "child.py"), os.path.join(tmp, "hookcopy.dll")], cwd=tmp,
                             creationflags=NO_WINDOW, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        kb = None
        try:
            first = p.stdout.readline().split()
            self.assertEqual(first[0], "ready", first)
            self.assertEqual(int(first[1]), 30)
            kb = ov.KeyBlock()                          # opens the mapping the DLL created
            self.assertTrue(kb.available)

            def active():
                p.stdin.write("check\n")
                p.stdin.flush()
                return int(p.stdout.readline())
            self.assertEqual(active(), 0)              # nobody blocks yet
            kb.block()
            self.assertEqual(active(), 1)
            kb.clear()
            self.assertEqual(active(), 0)
            kb.block()
            struct.pack_into("<q", kb.buf, 256, int(kb.clock() * 1000) - 2500)
            self.assertEqual(active(), 0)              # a crashed overlay can never leave keys blocked
            kb.block()
            self.assertEqual(active(), 1)
        finally:
            if kb is not None:
                kb.close()
            try:
                p.stdin.write("quit\n")
                p.stdin.flush()
            except OSError:
                pass
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
            p.stdin.close()
            p.stdout.close()
        text = read_log(tmp, "aot_bg_mod.log")
        self.assertIn("AOT3 Hook v29 loaded", text)
        self.assertIn("key block ready", text)


# ---------------------------------------------------------------- Sites
# Tests for the patch spots of AOT3 Hook (src\siteguard.h, src\hook_sites.h, src\bytepatch.h), with no game and no game folder.
FULL_EXE = os.path.join(ROOT, "fullgame", "AOT3.exe")
NAMES = [p[0] for p in make_sites.HOOK_PATCHES]
# the bytes each patch writes (bytepatch.h)
REPL = {"patch.pause_state5": b"\xEB\x41", "patch.suspend_guard": b"\xEB\x3A", "patch.dispatch_activate": b"\x90\x90",
        "patch.flag_store": b"\xB0\x01"}


def parse_sites(out):
    res = {"patches": {}, "build": None, "why": ""}
    for ln in out.splitlines():
        if ln.startswith("build="):
            res["build"] = int(ln[6])
            res["why"] = ln[8:]
        elif ln.startswith("patch."):
            parts = ln.split(" ", 2)
            res["patches"][parts[0]] = (parts[1], parts[2] if len(parts) > 2 else "")
    return res


@needs_studio
class SyntheticTests(unittest.TestCase):
    def test_the_cpp_synthetic_tests_pass(self):
        r = run_hidden(make(scratch(self), SRC, ("test_sites.exe", "test_sites.cpp", "", "kernel32.lib")))
        self.assertEqual(r.returncode, 0, r.stdout[-2000:])
        self.assertIn(" 0 failed", r.stdout)


@unittest.skipUnless(os.path.exists(VCVARS) and os.path.exists(FULL_EXE), "Visual Studio or fullgame\\AOT3.exe is missing")
class CopyOfTheGameExeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = scratch(cls)
        cls.checker, = make(cls.tmp, SRC, ("test_sites.exe", "test_sites.cpp", "", "kernel32.lib"))
        cls.copy = os.path.join(cls.tmp, "AOT3.exe")
        shutil.copyfile(FULL_EXE, cls.copy)
        cls.exe = make_sites.Exe(FULL_EXE)

    def offset(self, rva):
        for name, va, vsize, rawptr, rawsize in self.exe.sections:
            if va <= rva < va + min(vsize, rawsize):
                return rawptr + rva - va
        raise ValueError(hex(rva))

    def poke_at(self, offset, data):
        with open(self.copy, "r+b") as f:
            f.seek(offset)
            old = f.read(len(data))
            f.seek(offset)
            f.write(data)
        return old

    def with_patch(self, patches):
        """patches: list of (rva, bytes). Runs the checker with them applied to the copy, then puts the old bytes back."""
        olds = [(self.offset(rva), self.poke_at(self.offset(rva), data)) for rva, data in patches]
        try:
            r = run_hidden([self.checker, "--exe", self.copy])
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return parse_sites(r.stdout)
        finally:
            for off, old in reversed(olds):
                self.poke_at(off, old)

    def verdicts(self, res):
        return {k: v[0] for k, v in res["patches"].items()}

    def test_the_stock_copy_gets_apply_for_all_four(self):
        res = self.with_patch([])
        self.assertEqual(res["build"], 1)
        self.assertEqual(self.verdicts(res), {n: "apply" for n in NAMES})

    def test_far_changes_like_infinite_gas_still_apply_all_four(self):
        res = self.with_patch([(0x1200000, bytes([0x90] * 6)), (0x1800010, b"\xEB\x05\x90\x90\x90\x90\x90"), (0x2200000, b"\x31\xC0\xC3")])
        self.assertEqual(res["build"], 1)
        self.assertEqual(self.verdicts(res), {n: "apply" for n in NAMES})

    def test_bytes_changed_inside_one_window_refuse_only_that_patch(self):
        for name, rva, n in make_sites.HOOK_PATCHES:
            start = rva - make_sites.HOOK_BEFORE
            for k in (0, 7, make_sites.HOOK_BEFORE - 1, make_sites.HOOK_BEFORE + n, make_sites.HOOK_LEN - 1):
                old = self.exe.read(start + k, 1)
                res = self.with_patch([(start + k, bytes([old[0] ^ 0x10]))])
                want = {x: "apply" for x in NAMES}
                want[name] = "site"
                self.assertEqual(self.verdicts(res), want, "%s byte %d" % (name, k))
                self.assertIn("byte %d is" % k, res["patches"][name][1])

    def test_already_patched_and_foreign_bytes_at_the_patch_itself(self):
        for name, rva, n in make_sites.HOOK_PATCHES:
            res = self.with_patch([(rva, REPL[name])])
            self.assertEqual(self.verdicts(res)[name], "already", name)
            old = self.exe.read(rva, 1)
            res = self.with_patch([(rva, bytes([old[0] ^ 0x44]))])
            self.assertEqual(self.verdicts(res)[name], "bytes", name)
            self.assertIn("patched bytes", res["patches"][name][1])

    def test_another_game_build_refuses_all(self):
        nt = struct.unpack_from("<I", self.exe.head, 0x3C)[0]
        old = self.poke_at(nt + 8, struct.pack("<I", self.exe.stamp + 3600))
        try:
            r = run_hidden([self.checker, "--exe", self.copy])
        finally:
            self.poke_at(nt + 8, old)
        res = parse_sites(r.stdout)
        self.assertEqual(res["build"], 0)
        self.assertIn("time stamp", res["why"])
        self.assertEqual(res["patches"], {})


class GeneratedFilesTests(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(FULL_EXE), "fullgame\\AOT3.exe is missing")
    def test_the_generated_table_holds_the_bytes_of_the_stock_exe(self):
        text = make_sites.hook_header(make_sites.Exe(FULL_EXE))
        with open(make_sites.HOOK_HEADER, encoding="utf-8", newline="") as f:
            self.assertEqual(f.read().replace("\r\n", "\n"), text, "run prototype\\re\\make_sites.py")

    def test_the_patch_list_and_the_table_agree(self):
        import re
        src = read_log(SRC, "bytepatch.h")
        rows = re.findall(r'\{ 0x([0-9A-Fa-f]+), (\d), \{([^}]*)\}, \{([^}]*)\}, "[^"]*", "(patch\.[a-z_0-9]+)" \}', src)
        self.assertEqual([(r[4], int(r[0], 16), int(r[1])) for r in rows], [(n, rva, ln) for n, rva, ln in make_sites.HOOK_PATCHES])

    def test_the_copy_of_siteguard_is_the_same_file(self):
        with open(os.path.join(SRC, "siteguard.h"), "rb") as a, open(os.path.join(ROOT, "mods", "aot3-ai-plugin", "src", "siteguard.h"), "rb") as b:
            self.assertEqual(a.read(), b.read())


@unittest.skipUnless(os.path.exists(DLL), "aot3_hook.dll has not been built")
class BuiltDllTestsSites(unittest.TestCase):
    def test_on_a_host_that_is_not_the_game_no_patch_is_applied_and_the_log_says_why(self):
        tmp = scratch(self)
        host = python_host(tmp, hookcopy_dll=DLL, child_py="""
import ctypes, sys
dll = ctypes.CDLL(sys.argv[1])
print(dll.AOT3Hook_Version(), flush=True)
""")
        r = run_hidden([host, os.path.join(tmp, "child.py"), os.path.join(tmp, "hookcopy.dll")], cwd=tmp)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        self.assertEqual(int(r.stdout.split()[0]), 30)
        text = read_log(tmp, "aot_bg_mod.log")
        self.assertIn("build check: AOT3.exe is another game build (PE time stamp", text)
        self.assertIn("all four background patches off", text)
        self.assertNotIn("patch applied", text)
        status = json.loads(read_log(tmp, "aot3_hook.status.json"))
        self.assertFalse(status["build_match"])
        self.assertEqual(len(status["patches"]), 4)
        self.assertTrue(all(p["state"] == "off, build differs" for p in status["patches"]))


# ---------------------------------------------------------------- Sitefind
# Tests for the search after a game update (src\sitefind.h, src\foundsites.h, src\find_table.h) and for AOT3 Hook on a game version it
# does not know. No game is started, exe files are only read.
sys.path.insert(0, os.path.join(ROOT, "prototype", "dev"))
import unknown_build_kit as kit  # noqa: E402
AI_SRC = kit.AI_SRC
WHY_NOT = kit.ready()
# where everything is in game version 1.02, as it was in the mods until 22 Dec 2026 (sha256 7025ed92, checked live in rounds L7 to L65)
OLD = {
    "lip.start": 0x2a62390, "lip.stop": 0x2a621e0, "lip.update": 0x2a63880, "lip.update.len": 0x2a638b7, "lip.update.time": 0x2a63937,
    "lip.update.step": 0x2a63994, "lip.update.weight": 0x2a63a2d, "lip.apply": 0x2a62ed0, "lip.facecall": 0x29979aa, "lip.vt.char": 0x3b20d88,
    "lip.vt.face": 0x3b20bd0, "lip.update.fade": 0x2a63a8c, "lip.update.fadew": 0x2a63ad7, "lip.faceupdate": 0x2a64bd0, "freeze.getdt": 0x3407fb0,
    "freeze.latch": 0x3371d50, "follow.teamup": 0x3395b00, "follow.splitup": 0x3395d80, "follow.nowarp.pos": 0x3b13080, "follow.nowarp.rot": 0x3b13040,
    "follow.people": 0x3356a50, "units.vtable": 0x3cbeb18, "save.root": 0x33cae10, "bonds.level.entry": 0x329a880, "bonds.level.slot": 0x329a8c0,
    "pause.setworld": 0x336a900, "pause.enter": 0x34f31d0, "pause.vtable": 0x3c9f500, "identity.actor": 0x3403480, "follow.menu": 0x326ef4b,
    "patch.pause_state5": 0x332fe8e - 15, "patch.suspend_guard": 0x33294e0 - 15, "patch.dispatch_activate": 0x05ff356 - 15, "patch.flag_store": 0x34e792d - 15,
    "save.root.ptr": 0x3f675d8, "people.ptr": 0x3f675a0, "subtitle.log.ptr": 0x3f9af18}
NEW = {n: r for n, _, r, _, _, _ in make_sites.ai_sites()}
NEW.update({n: r for n, _, r, _, _ in make_sites.gs_sites()})
NEW.update({n: r - make_sites.HOOK_BEFORE for n, r, _ in make_sites.HOOK_PATCHES})
NEW.update(make_sites.FIND_ADDRS)
TEXT_LO, TEXT_HI = 0x1000, 0x355EB74          # the code of version 1.02
STRICT = {"hook.patch.pause_state5", "hook.patch.suspend_guard", "hook.patch.dispatch_activate", "hook.patch.flag_store", "ai.lips", "ai.freeze",
          "ai.lips_under_freeze", "ai.follow", "gs.freeze"}
TMP = {}


class Result:
    """The result text as Python data, read without the mods' own reader."""

    def __init__(self, text):
        self.text, self.at, self.on, self.off, self.missing = text, {}, set(), {}, []
        for line in text.splitlines():
            w = line.split(" ", 3)
            if w[0] == "result":
                self.r = {k: int(v) for k, v in (x.split("=") for x in line.split()[1:])}
            elif w[0] in ("site", "addr"):
                self.at[w[1]] = int(w[2], 16)
            elif w[0] == "feature":
                if w[2] == "on":
                    self.on.add(w[1])
                else:
                    self.off[w[1]] = w[3]
            elif w[0] in ("missing", "contradiction"):
                self.missing.append(line)


def prepare():
    """Builds what the tests of another game version need, once. They are skipped without the two game files."""
    if WHY_NOT:
        raise unittest.SkipTest(WHY_NOT)
    if TMP:
        return
    TMP["dir"] = tempfile.mkdtemp(prefix="aot3 sitefind ")
    new = TMP["new"] = kit.finder(os.path.join(TMP["dir"], "new.exe"))
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        hook = pool.submit(kit.compile_cpp, SRC, "aot_bg_mod.cpp", os.path.join(TMP["dir"], "hook-new.dll"), None, True, ("gameexe.h",))
        TMP["tables"] = kit.other_tables(new)
        old = pool.submit(kit.finder, os.path.join(TMP["dir"], "old.exe"), TMP["tables"])
        hook_old = pool.submit(kit.compile_cpp, SRC, "aot_bg_mod.cpp", os.path.join(TMP["dir"], "hook-old.dll"), TMP["tables"], True, ("gameexe.h",))
        TMP["hook-new"], TMP["old"], TMP["hook-old"] = hook.result(), old.result(), hook_old.result()


class OtherVersionCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        prepare()


def tearDownModule():
    if "dir" in TMP:
        shutil.rmtree(TMP["dir"], ignore_errors=True)


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "path", [os.path.dirname(path)] + sys.path):       # what it imports is beside it
        spec.loader.exec_module(mod)
    return mod


def old_bytes(rva, n):
    """Code of version 1.02 (its .text section is at file offset 0x400)."""
    with open(kit.OLD_EXE, "rb") as f:
        f.seek(rva - 0x1000 + 0x400)
        return f.read(n)


def old_function(size, where):
    """The start of some function of version 1.02 with this size, from its function table."""
    pdata = next(s for s in make_sites.Exe(kit.OLD_EXE).sections if s[0].startswith(b".pdata"))
    with open(kit.OLD_EXE, "rb") as f:
        f.seek(pdata[3])
        rows = struct.iter_unpack("<III", f.read(pdata[2] // 12 * 12))
        return next(b for b, e, _ in rows if e - b == size and where(b))


def find(*changes, program="new", exe=None):
    return Result(kit.search(TMP[program], exe or kit.OLD_EXE, *changes))


def find_many(rows, exe=None):
    """Several searches beside each other (each holds a 70 MB image for a moment)."""
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        return list(pool.map(lambda c: find(*c, exe=exe), rows))


class BothDirections(OtherVersionCase):
    def check(self, res, want):
        self.assertEqual(res.off, {})
        self.assertEqual(res.missing, [])
        self.assertEqual((res.r["found"], res.r["conflicts"], res.r["disorder"], res.r["move"]), (res.r["units"], 0, 0, 1))
        self.assertEqual({n: hex(res.at[n]) for n in want}, {n: hex(r) for n, r in want.items()})
        self.assertEqual(set(res.at), set(want))

    def test_the_shipped_table_finds_every_place_in_the_other_build(self):
        self.check(find(), OLD)

    def test_the_shipped_table_finds_every_place_in_its_own_build(self):
        self.check(find(exe=kit.NEW_EXE), NEW)

    def test_a_table_made_from_the_old_build_alone_finds_every_place_in_the_new_one(self):
        self.check(find(program="old", exe=kit.NEW_EXE), NEW)

    def test_the_two_tables_do_not_know_each_others_build(self):
        with open(os.path.join(TMP["tables"], "exe_sites.py"), encoding="utf-8") as f:
            self.assertIn("BUILD_STAMP = 0x6b06aa53", f.read())

    def test_every_place_of_the_three_tables_is_searched_for(self):
        names = {n for n, *_ in make_sites.AI_SITES} | {n for n, *_ in make_sites.GS_SITES} | {n for n, *_ in make_sites.HOOK_PATCHES}
        self.assertEqual(names - set(find().at), set())

    def test_it_is_fast(self):
        ms = float(kit.run([TMP["new"], kit.OLD_EXE, "times=20"]).stdout.split()[0])
        self.assertLess(ms, 400)                            # about 6 ms on a quiet PC

    def test_another_load_address_changes_nothing(self):
        a, b = find(), find("base=7ff6aa000000")
        self.assertEqual((a.at, a.on), (b.at, b.on))
        self.assertEqual([x for x in a.text.splitlines() if x.startswith("site")], [x for x in b.text.splitlines() if x.startswith("site")])


class HostileExes(OtherVersionCase):
    def only_off(self, res, off):
        self.assertEqual(set(res.off), set(off), res.off)
        self.assertTrue(all(res.off.values()), res.off)
        self.never_wrong(res)

    def never_wrong(self, res):
        """The one rule that must hold whatever the exe looks like: an address that is given is the right one."""
        for n, r in res.at.items():
            self.assertIn(r, (0, OLD[n]), "%s given at 0x%x" % (n, r))

    def test_a_changed_function_loses_only_what_needs_it(self):
        # one byte far behind the 32 bytes of the old signature: the start of the function still looks the same, the function is not
        r = find("poke=%x:cc" % (OLD["lip.start"] + 90))
        self.only_off(r, ["ai.lips", "ai.lips_under_freeze"])
        self.assertIn("lip.start is changed or gone", r.off["ai.lips"])
        self.assertEqual(r.at["lip.start"], 0)
        self.only_off(find("poke=%x:cc" % (OLD["patch.flag_store"] + 200)), ["hook.patch.flag_store"])
        self.only_off(find("poke=%x:cc" % (OLD["bonds.level.slot"] + 60)), ["gs.bonds"])

    def test_a_function_called_by_ours_that_changed_switches_the_call_off(self):
        # StartLip itself is untouched, but what it calls is not what it was
        code = old_bytes(OLD["lip.start"], 110)
        at = next(i for i in range(105) if code[i] == 0xE8)
        callee = OLD["lip.start"] + at + 5 + int.from_bytes(code[at + 1:at + 5], "little", signed=True)
        r = find("poke=%x:cccc" % (callee + 9))
        self.assertIn("ai.lips", r.off)
        self.never_wrong(r)

    def test_a_moved_struct_offset_is_a_changed_function(self):
        # GetGameDt reads the stop mask at root+0x568. In a build where that member moved, the write of our pause bit must not happen
        at = old_bytes(OLD["freeze.getdt"], 100).index(b"\x68\x05\x00\x00")
        r = find("poke=%x:70" % (OLD["freeze.getdt"] + at))
        self.only_off(r, ["ai.freeze", "ai.lips_under_freeze", "gs.freeze"])

    def test_two_matches_are_as_bad_as_none(self):
        # another function of the same size becomes a twin of the save root accessor (its call leads elsewhere, like in a real twin)
        twin = old_function(37, lambda b: b > 0x1000000)
        r = find("poke=%x:%s" % (twin, old_bytes(OLD["save.root"], 37).hex()))
        self.assertIn("found more than once", r.off["gs.save"])
        self.assertEqual(r.at["save.root"], 0)
        self.assertTrue({"gs.save", "gs.bonds", "gs.identity"} <= set(r.off))
        self.assertIn("gs.pause", r.on)
        self.never_wrong(r)

    def test_code_that_contradicts_itself_switches_everything_strict_off(self):
        # one proof of the save root names an address 8 bytes further: a contradiction is never outvoted
        code = old_bytes(OLD["save.root"], 20)
        at = code.index(b"\x48\x8b\x15") + 3
        disp = int.from_bytes(code[at:at + 4], "little") + 8
        r = find("poke=%x:%s" % (OLD["save.root"] + at, disp.to_bytes(4, "little").hex()))
        self.assertEqual(r.r["conflicts"], 1)
        self.assertEqual(r.at["save.root.ptr"], 0)
        self.assertTrue(STRICT <= set(r.off), r.off)
        self.assertTrue({"gs.save", "gs.bonds", "gs.identity", "gs.pause", "voice.faces", "gs.units", "gs.camera", "gs.aim"} <= set(r.off))
        self.assertIn("does not agree where save.root.ptr is", r.off["gs.save"])
        self.assertIn("changed more than addresses", r.off["ai.lips"])
        self.assertIn("gs.subtitles", r.on)                                                # reading what is not touched by it goes on

    def test_a_struct_offset_nothing_proves_any_more_switches_its_feature_off(self):
        # version 1.04 with its own table, so the addresses below are the ones make_sites.py prints. Every function that proves one offset changes
        rows = (("ai.follow", [0x3248050]),                         # person record +0x60 and +0x65, the companion index
                ("ai.follow", [0x3274220]),                         # that this record comes from the people list
                ("ai.follow", [0x351d020]),                         # person record +0x54
                ("gs.subtitles", [0x33baa20, 0x2fc2520]),           # an entry of the subtitle log
                ("gs.units", [0x3131100]),                          # actor +0x46
                ("gs.camera", [0x3228820, 0x3239f00, 0x322b1f0]),   # actor +0x70
                ("gs.save", [0x333d8e0]),                           # save root +0x2f3ac, the mission
                ("gs.save", [0x1a1280]))                            # the save header
        for (what, functions), r in zip(rows, find_many([["poke=%x:cc" % f for f in fs] for _, fs in rows], exe=kit.NEW_EXE)):
            self.assertEqual(r.r["found"], r.r["units"] - len(functions), (what, functions))
            self.assertIn(what, r.off, functions)
            self.assertIn("proves the layout", r.off[what])
            self.assertEqual({n: v for n, v in r.at.items() if v}, {n: v for n, v in NEW.items() if r.at[n]})
        # one of several proofs is enough
        r = find("poke=%x:cc" % 0x33baa20, exe=kit.NEW_EXE)
        self.assertEqual(r.off, {})

    def test_a_function_out_of_its_place_is_not_trusted(self):
        # Stop is gone from where its callers go, and the only copy of it sits elsewhere
        n = 322
        there = old_function(n, lambda b: 0x200000 < b < 0x1000000)
        r = find("copy=%x:%x:%x" % (OLD["lip.stop"], n, there), "poke=%x:cccccccc" % (OLD["lip.stop"] + 20))
        self.assertTrue(STRICT <= set(r.off), r.off)
        self.assertGreater(r.r["conflicts"] + r.r["disorder"], 0)
        self.assertNotIn("ai.lips", r.on)

    def test_other_mods_patches(self):
        # far away code (Infinite ODM Gas like), our own background patches already in place, an inline hook on a function we call
        r = find("poke=1200000:909090909090", "poke=1800010:eb0590909090", "poke=2200000:31c0c3")
        self.only_off(r, [])
        r = find(*("poke=%x:%s" % (OLD[n] + 15, b) for n, b in (("patch.pause_state5", "eb"), ("patch.suspend_guard", "eb"),
                                                                 ("patch.dispatch_activate", "9090"), ("patch.flag_store", "b001"))))
        self.only_off(r, [])
        r = find("poke=%x:e900100000" % OLD["lip.start"])
        self.only_off(r, ["ai.lips", "ai.lips_under_freeze"])
        r = find("poke=%x:e900100000" % OLD["follow.teamup"])
        self.assertIn("ai.follow", r.off)
        self.assertIn("ai.lips", r.on)
        self.never_wrong(r)

    def test_encrypted_code(self):
        whole, half, tenth = find_many([["scramble=%x:%x" % (TEXT_LO, TEXT_HI)], ["scramble=%x:%x" % (0x1A00000, TEXT_HI)], ["scramble=%x:%x" % (0x3000000, 0x3300000)]])
        self.assertEqual((whole.on, whole.r["found"]), (set(), 0))
        for r in (half, tenth):                             # part of it readable: nothing strict, and nothing wrong
            self.assertEqual(r.on & STRICT, set())
            self.never_wrong(r)

    def test_another_program(self):
        for exe in (sys.executable, os.path.join(os.environ["SystemRoot"], "System32", "shell32.dll"),
                    os.path.join(os.environ["SystemRoot"], "System32", "ntoskrnl.exe")):
            if not os.path.exists(exe):
                continue
            r = find(exe=exe)
            self.assertEqual(r.on, set(), exe)
            self.assertLess(r.r["found"], 3, exe)                # a tiny function of the C runtime can be the same anywhere
            self.assertTrue(all(v == 0 for v in r.at.values()))
            self.assertEqual(len(r.off), r.r["features"])

    def test_a_function_table_out_of_order(self):
        r = find("order")
        self.assertEqual(r.on, set())
        self.assertIn("not in order", r.off["ai.lips"])

    def test_random_damage_never_gives_a_wrong_address(self):
        rnd = random.Random(20261222)
        rows = []
        for k in range(24):
            hits = 20 if k % 2 else 700                     # a few changed places, and an exe full of them
            rows.append(["poke=%x:%08x" % (rnd.randrange(TEXT_LO, TEXT_HI), rnd.getrandbits(32)) for _ in range(hits)])
        # and damage in the middle of what is looked for: one changed byte in each of five functions of the table at a time
        names = [n for n, r in OLD.items() if r < TEXT_HI]
        for _ in range(12):
            rows.append(["poke=%x:%02x" % (OLD[n] + rnd.randrange(0, 40), rnd.getrandbits(8)) for n in rnd.sample(names, 5)])
        for r in find_many(rows):
            self.never_wrong(r)
            for name in r.on & STRICT:
                self.assertEqual(r.r["move"], 1, name)


class TextForm(OtherVersionCase):
    def test_the_cpp_tests_of_the_text_form_pass(self):
        r = kit.run([TMP["new"], "--text"])
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn(" 0 failed", r.stdout)


CHILD = r"""
import ctypes, json, os, struct, sys, time
dll_path, plain, wait = sys.argv[1], sys.argv[2], float(sys.argv[3])
dll = ctypes.CDLL(dll_path)                                       # DllMain: what the hook does before the game runs
k = ctypes.WinDLL("kernel32")
k.GetModuleHandleW.restype = ctypes.c_void_p
base = k.GetModuleHandleW(os.path.basename(os.environ["AOT3_TEST_IMAGE"]))
if plain != "-":                                                  # the copy protection wrapper decrypts the code, then the game runs
    data = open(plain, "rb").read()
    old = ctypes.c_ulong()
    n = 0x355db74
    assert k.VirtualProtect(ctypes.c_void_p(base + 0x1000), ctypes.c_size_t(n), 0x40, ctypes.byref(old))
    ctypes.memmove(base + 0x1000, data[0x400:0x400 + n], n)
dll.AOT3Plugin_Init(1)
time.sleep(wait)
rvas = [int(x, 16) for x in sys.argv[4:]]
print(json.dumps([ctypes.string_at(base + r, 2).hex() for r in rvas]), flush=True)
"""


class HookInAnotherGameVersion(OtherVersionCase):
    """The hook DLL with a mapped exe in the place of the game. The log and the status file go beside python.exe's copy, so into the temp folder."""

    def setUp(self):
        self.dir = scratch(self)
        self.data = os.path.join(self.dir, "data")
        python_host(self.dir, child_py=CHILD)

    def start(self, dll, image, rvas, plain="-", wait=0.1):
        for n in ("aot_bg_mod.log", "aot3_hook.status.json"):
            if os.path.exists(os.path.join(self.dir, n)):
                os.remove(os.path.join(self.dir, n))
        r = kit.run([os.path.join(self.dir, "python.exe"), os.path.join(self.dir, "child.py"), TMP[dll], plain, str(wait)] + ["%x" % x for x in rvas],
                    cwd=self.dir, env=dict(os.environ, AOT3_TEST_IMAGE=image, AOT3_DATA=self.data, PYTHONHOME=os.path.dirname(sys.executable)))
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        log = read_log(self.dir, "aot_bg_mod.log")
        status = json.loads(read_log(self.dir, "aot3_hook.status.json"))
        return json.loads(r.stdout), log, status

    def files(self):
        return sorted(os.listdir(self.data)) if os.path.isdir(self.data) else []

    PATCHED = ["eb41", "eb3a", "9090", "b001"]

    def rvas(self, table):
        return [table[n] + 15 for n, _, _ in make_sites.HOOK_PATCHES]

    def both(self, dll, image, table, known):
        got, log, status = self.start(dll, image, self.rvas(table))
        self.assertEqual(got, self.PATCHED, log)
        self.assertEqual([int(p["rva"], 16) for p in status["patches"]], self.rvas(table))
        self.assertEqual([p["state"] for p in status["patches"]], ["on"] * 4)
        self.assertEqual((status["build_match"], status["adapted"]), (True, True))
        self.assertIn("searched this game version in", log)
        self.assertIn("a mod update may still come", log)
        self.assertEqual(len(self.files()), 1)
        self.assertRegex(self.files()[0], r"^found-sites-%08x-[0-9a-f]{16}\.txt$" % known)
        # Game State and AOT3 Voice read the same file with their own reader
        for mod in ("aot3-gamestate", "aot3-voice"):
            reader = load_module(os.path.join(ROOT, "mods", mod, "foundsites.py"), "reader_of_" + mod.replace("-", "_"))
            with open(image, "rb") as f:
                head = f.read(4096)
            res = reader.load(self.data, head, image)
            self.assertIsNotNone(res)
            self.assertEqual((res.found, {n: a[0] for n, a in res.sites.items()}), (res.known, {n: r for n, r in table.items() if not n.endswith(".ptr")}))
            self.assertTrue(all(on for on, _ in res.features.values()))
            self.assertEqual(res.addrs["save.root.ptr"], table["save.root.ptr"])
        self.game_state_reads_it(dll, image, table)
        # the second start searches again and leaves the file as it is
        path = os.path.join(self.data, self.files()[0])
        os.utime(path, (1e9, 1e9))
        got, log, status = self.start(dll, image, self.rvas(table))
        self.assertEqual(got, self.PATCHED)
        self.assertIn("searched this game version in", log)
        self.assertEqual((os.path.getmtime(path), len(self.files())), (1e9, 1))
        return log

    def game_state_reads_it(self, dll, image, table):
        """The check of Game State with the table of the same build as the hook's, on the image at another base like in the running game."""
        sys.path.insert(0, os.path.join(ROOT, "mods", "aot3-gamestate"))
        try:
            import exeguard
        finally:
            sys.path.pop(0)
        sites = load_module(os.path.join(TMP["tables"], "exe_sites.py") if dll == "hook-old" else make_sites.GS_MODULE, "sites_of_" + dll.replace("-", "_"))
        proofs = load_module(os.path.join(TMP["tables"], "found_proofs.py") if dll == "hook-old" else make_sites.PROOF_MODULES[0], "proofs_of_" + dll.replace("-", "_"))
        self.assertEqual(proofs.TABLE_ID, sites.FIND_TABLE_ID)
        img, base = exeguard.ImageFile(image), 0x7FF600000000

        def read(addr, n):
            data = img.read(addr - base, n)
            if data and addr - base in (table["units.vtable"], table["pause.vtable"]):
                data = b"".join(struct.pack("<Q", v[0] - img.hdr.image_base + base) for v in struct.iter_unpack("<Q", data))
            return data
        look = lambda: exeguard.check_other_build(lambda rva, n: read(base + rva, n), base, image, self.data, "PE time stamp")
        path = os.path.join(self.data, self.files()[0])
        with open(path, "rb") as f:
            good = f.read()
        with mock.patch.object(exeguard, "exe_sites", sites), mock.patch.object(exeguard, "found_proofs", proofs), \
                mock.patch.object(exeguard.foundsites, "found_proofs", proofs):
            self.assertEqual(exeguard.check_memory(read, base).build, "differs")
            rep = look()
            # whole, for this exe and this table, and one address in it is a lie: the code of the game says so
            for name, off in (("save.root.ptr", exeguard.ADDR_NEEDS["save.root.ptr"]), ("units.vtable", exeguard.ADDR_NEEDS["units.vtable"]),
                              ("subtitle.log.ptr", ())):
                self.tamper(path, good, name, table[name], table[name] + 8)
                bad = look()
                self.assertEqual(set(bad.features_off()), set(off), name)
                self.assertEqual(bad.build, "differs" if len(off) == len(exeguard.FEATURE_BITS) else "adapted", name)
                self.assertIn(name, bad.why + " ".join(bad.doubt.values()))
                if bad.build == "adapted":
                    self.assertIsNone(bad.addr(name, 1), name)
        with open(path, "wb") as f:
            f.write(good)
        self.assertEqual((rep.build, rep.enabled, rep.bad), ("adapted", exeguard.ALL_BITS, []))
        self.assertEqual((rep.addr("save.root.ptr", 1), rep.addr("units.vtable", 1), rep.addr("subtitle.log.ptr", 1)),
                         (table["save.root.ptr"], table["units.vtable"], table["subtitle.log.ptr"]))

    def tamper(self, path, good, name, old, new):
        """The result file with another address for one name, and the hash at its end made again."""
        body = good[:good.rindex(b"end ")]
        for a, b in ((b"addr %s 0x%x " % (name.encode(), old), b"addr %s 0x%x " % (name.encode(), new)), (b"site %s 0x%x " % (name.encode(), old), b"site %s 0x%x " % (name.encode(), new))):
            body = body.replace(a, b)
        self.assertNotEqual(body, good[:len(body)])
        h = 0xCBF29CE484222325
        for x in body:
            h = ((h ^ x) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
        with open(path, "wb") as f:
            f.write(body + b"end %016x\n" % h)

    def test_no_address_is_taken_from_the_file(self):
        self.start("hook-new", kit.OLD_EXE, self.rvas(OLD))
        path = os.path.join(self.data, self.files()[0])
        with open(path, "rb") as f:
            good = f.read()
        for name in ("save.root.ptr", "patch.flag_store"):
            self.tamper(path, good, name, OLD[name], OLD[name] + 8)
            got, log, status = self.start("hook-new", kit.OLD_EXE, self.rvas(OLD))
            self.assertEqual((got, [int(p["rva"], 16) for p in status["patches"]]), (self.PATCHED, self.rvas(OLD)), log)
            with open(path, "rb") as f:                     # and the file is right again
                self.assertEqual(f.read(), good)

    def test_a_folder_that_cannot_be_written_costs_the_plugin_nothing(self):
        with open(self.data, "wb") as f:                    # a file where the folder should be
            f.write(b"x")
        got, log, status = self.start("hook-new", kit.OLD_EXE, self.rvas(OLD))
        self.assertEqual((got, status["adapted"]), (self.PATCHED, True))
        self.assertIn("could not be written to the data folder", log)

    def test_both_directions(self):
        self.both("hook-new", kit.OLD_EXE, OLD, 0x6b06aa53)
        shutil.rmtree(self.data)
        self.both("hook-old", kit.NEW_EXE, NEW, 0x6b220f44)

    def test_the_known_build_does_none_of_this(self):
        got, log, status = self.start("hook-new", kit.NEW_EXE, self.rvas(NEW))
        self.assertEqual(got, self.PATCHED)
        self.assertEqual((status["build_match"], status["adapted"], status["functions_known"]), (True, False, 0))
        self.assertIn("AOT3.exe is the game build the patch spots were taken from", log)
        self.assertNotIn("search", log)
        self.assertEqual(self.files(), [])

    def test_a_broken_or_foreign_result_file_is_not_used(self):
        self.start("hook-new", kit.OLD_EXE, self.rvas(OLD))
        path = os.path.join(self.data, self.files()[0])
        with open(path, "rb") as f:
            good = f.read()
        for bad in (b"", good[:-30], good.replace(b"site patch.flag_store 0x34e791e", b"site patch.flag_store 0x34e791f"), good.replace(b"size=6", b"size=7")):
            with open(path, "wb") as f:
                f.write(bad)
            got, log, _ = self.start("hook-new", kit.OLD_EXE, self.rvas(OLD))
            self.assertEqual(got, self.PATCHED)
            self.assertIn("searched this game version", log)
            with open(path, "rb") as f:                     # and it is whole again
                self.assertEqual(f.read(), good)

    def test_code_that_is_encrypted_until_the_game_runs(self):
        image = os.path.join(self.dir, "AOT3.exe")
        with open(kit.OLD_EXE, "rb") as f:
            raw = bytearray(f.read())
        n = 0x355db74
        raw[0x400:0x400 + n] = bytes(x ^ 0x5A for x in raw[0x400:0x400 + n])
        with open(image, "wb") as f:
            f.write(raw)
        del raw
        got, log, status = self.start("hook-new", image, self.rvas(OLD), plain=kit.OLD_EXE, wait=1.5)
        self.assertEqual(got, self.PATCHED, log)
        self.assertIn("one more look follows when the game runs", log)
        self.assertTrue(status["adapted"])
        self.assertEqual(len(self.files()), 1)
        # next start: a file is there, the code is still encrypted when the hook loads, so nothing may be written there yet
        got, log, status = self.start("hook-new", image, self.rvas(OLD), plain=kit.OLD_EXE, wait=1.5)
        self.assertEqual(got, self.PATCHED, log)
        self.assertIn("one more look follows when the game runs", log)
        self.assertEqual(log.count("patch applied"), 4)
        # and code that never becomes readable stays untouched
        got, log, status = self.start("hook-new", image, self.rvas(OLD), wait=0.5)
        self.assertNotIn("patch applied", log)
        self.assertFalse(status["adapted"])


class GeneratedFiles(OtherVersionCase):
    def test_the_tables_are_up_to_date(self):
        made = make_sites.find_inputs(make_sites.Exe(kit.NEW_EXE))
        states = [make_sites.find_header_state(p) for p in make_sites.FIND_HEADERS + make_sites.PROOF_MODULES]
        self.assertEqual(len(states), 4)
        self.assertEqual(set(states), {states[0]})
        self.assertEqual(states[0][0], made, "run prototype\\re\\make_sites.py")
        with open(make_sites.GS_MODULE, encoding="utf-8") as f:
            self.assertIn("FIND_TABLE_ID = 0x%016x" % states[0][1], f.read())

    def test_the_ai_plugin_has_the_same_files(self):
        for n in ("sitefind.h", "foundsites.h", "find_table.h", "siteguard.h", "gameexe.h"):
            with open(os.path.join(SRC, n), "rb") as a, open(os.path.join(AI_SRC, n), "rb") as b:
                self.assertEqual(a.read(), b.read(), n)
