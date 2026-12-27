"""Offline tests for liberio_mode.py: what Project Liberio 1.2.7 sees in a game folder, and the switch to the XAudio2_9.dll entry.

Uses stand-in files in a temp folder. Never touches the real game folder, never loads a DLL and never starts a game.
    python -I test_liberio_mode.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aot3_testguard import here  # noqa: E402  first, it keeps the tests off the live data folder
import json
import tempfile
try:    # the temp folders of this process are deleted when it ends (mods/aot3_tempclean.py)
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import aot3_tempclean
    aot3_tempclean.track_mkdtemp()
except ImportError:
    pass
finally:
    sys.path.pop(0)
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import liberio_mode as lm  # noqa: E402
import othermods as om  # noqa: E402

LOADER = b"MZ" + b"\0" * 64 + b"AOT3 Mod Loader v1 loaded" + b"\0DirectInput8Create\0AOT3Loader_Version\0"
STUB = b"MZ" + b"\0" * 64 + b"DirectInput8Create\0"
TITAN_DLL = STUB + b"Aot3TitanTag\0TitanShift.ini"
TITAN_ASI = b"MZ" + b"\0" * 64 + b"Aot3TitanTag\0TitanShift.ini"
SLIDERS_ASI = b"MZ" + b"\0" * 64 + om.wide("aot3mod.ini")


def nobody(path):
    """The company check without Windows: every file is from somebody who is not Microsoft."""
    return "Some Author"


def microsoft_for(*names):
    return lambda path: "Microsoft Corporation" if os.path.basename(path).lower() in names else "Some Author"


class Game:
    def __init__(self, test):
        self.tmp = tempfile.TemporaryDirectory()
        test.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.put("AOT3.exe", b"MZ")

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def put(self, rel, data=b"x"):
        p = self.path(*rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def get(self, rel):
        with open(self.path(*rel.split("/")), "rb") as f:
            return f.read()

    def exists(self, rel):
        return os.path.exists(self.path(*rel.split("/")))

    def files(self):
        out = []
        for root, _dirs, names in os.walk(self.dir):
            out += [os.path.relpath(os.path.join(root, n), self.dir).replace("\\", "/") for n in names]
        return sorted(out)


class WhatLiberioSeesTests(unittest.TestCase):
    def test_the_twenty_names_and_nothing_else(self):
        self.assertEqual(len(lm.PROXY_NAMES), 20)
        g = Game(self)
        for name in lm.PROXY_NAMES:
            g.put(name)
        g.put("xaudio2_9.dll")                 # not in Liberio's list
        g.put("steam_api64.dll")
        seen = [i["rel"] for i in lm.liberio_sees(g.dir, nobody)]
        self.assertEqual(sorted(seen), sorted(lm.PROXY_NAMES))

    def test_a_microsoft_file_is_not_a_conflict(self):
        g = Game(self)
        g.put("version.dll")
        g.put("dxgi.dll")
        seen = [i["rel"] for i in lm.liberio_sees(g.dir, microsoft_for("version.dll"))]
        self.assertEqual(seen, ["dxgi.dll"])

    def test_asi_files_count_in_three_folders_and_only_directly_in_them(self):
        g = Game(self)
        g.put("a.asi")
        g.put("scripts/b.asi")
        g.put("plugins/c.asi")
        g.put("plugins/asi/d.asi")             # one level down: Liberio does not look
        g.put("plugins/dinput8/e/f.asi")
        g.put("other/g.asi")
        g.put("plugins/h.dll")
        seen = sorted(i["rel"] for i in lm.liberio_sees(g.dir, nobody))
        self.assertEqual(seen, ["a.asi", "plugins\\c.asi", "scripts\\b.asi"])


class SwitchOnTests(unittest.TestCase):
    def game(self, loader=True, spare=False):
        g = Game(self)
        if loader:
            g.put("dinput8.dll", LOADER)
        if spare:
            g.put("aot3mods/mods/aot3-modloader/dinput8.dll", LOADER)
        return g

    @here
    def test_on_then_liberio_sees_nothing_and_off_puts_everything_back(self):
        g = self.game()
        g.put("plugins/TitanShift.asi", TITAN_ASI)
        g.put("scripts/No-Intro.asi", b"MZ no intro")
        g.put("plugins/aot3_hook.dll", b"MZ hook")
        g.put("TitanShift/data.ini", b"x")
        before = g.files()
        r = lm.switch_on(g.dir, company=nobody)
        self.assertEqual(r["error"], "")
        self.assertTrue(r["done"], r["lines"])
        self.assertEqual(g.get("XAudio2_9.dll"), LOADER)
        self.assertFalse(g.exists("dinput8.dll"))
        self.assertTrue(g.exists("plugins/asi/TitanShift.asi"))
        self.assertTrue(g.exists("plugins/asi/No-Intro.asi"))
        self.assertTrue(g.exists("plugins/aot3_hook.dll"), "plugins that are not .asi stay")
        self.assertTrue(g.exists("TitanShift/data.ini"))
        self.assertEqual(lm.liberio_sees(g.dir, nobody), [])
        state = json.loads(g.get("aot3mods/liberio-mode.json"))
        self.assertTrue(state["on"])
        self.assertEqual(len(state["moves"]), 3)
        # nothing was deleted: the loader's own dinput8.dll is parked
        self.assertEqual(g.get("aot3mods/liberio-mode/dinput8.dll"), LOADER)

        r2 = lm.switch_off(g.dir)
        self.assertTrue(r2["done"], r2["lines"])
        self.assertEqual(r2["error"], "")
        self.assertEqual(g.get("dinput8.dll"), LOADER)
        self.assertFalse(g.exists("XAudio2_9.dll"))
        self.assertTrue(g.exists("plugins/TitanShift.asi"))
        self.assertTrue(g.exists("scripts/No-Intro.asi"))
        self.assertFalse(g.exists("plugins/asi/TitanShift.asi"))
        self.assertFalse(json.loads(g.get("aot3mods/liberio-mode.json"))["on"])
        after = [f for f in g.files() if not f.startswith("aot3mods/liberio-mode")]
        self.assertEqual(after, before)
        self.assertTrue(g.exists("aot3mods/liberio-mode/XAudio2_9.dll"), "the second entry is parked, not deleted")

    def test_check_only_describes(self):
        g = self.game()
        g.put("plugins/x.asi", b"MZ")
        files = g.files()
        r = lm.switch_on(g.dir, apply=False, company=nobody)
        self.assertEqual(r["state"], "ready")
        self.assertTrue(any("XAudio2_9.dll" in ln for ln in r["lines"]))
        self.assertEqual(g.files(), files)

    def test_the_spare_copy_is_used_when_the_game_folder_has_no_loader_of_ours(self):
        g = self.game(loader=False, spare=True)
        r = lm.switch_on(g.dir, company=nobody)
        self.assertTrue(r["done"], r["lines"])
        self.assertEqual(g.get("XAudio2_9.dll"), LOADER)
        self.assertTrue(g.exists("aot3mods/mods/aot3-modloader/dinput8.dll"))

    def test_a_foreign_xaudio2_9_dll_is_never_touched(self):
        g = self.game()
        g.put("XAudio2_9.dll", b"MZ somebody else")
        files = g.files()
        r = lm.switch_on(g.dir, company=nobody)
        self.assertEqual(r["state"], "xaudio-foreign")
        self.assertEqual(g.files(), files)

    def test_another_proxy_dll_stays_and_is_named(self):
        g = self.game()
        g.put("dxgi.dll", b"MZ reshade")
        r = lm.switch_on(g.dir, company=nobody)
        self.assertTrue(g.exists("dxgi.dll"))
        self.assertTrue(any("dxgi.dll" in b and "without Mod Loader" in b and "Move this file out" in b for b in r["blockers"]))
        self.assertFalse(r["done"])

    def test_another_mods_dinput8_goes_where_mod_loader_runs_it(self):
        g = Game(self)
        g.put("dinput8.dll", TITAN_DLL)
        g.put("aot3mods/mods/aot3-modloader/dinput8.dll", LOADER)
        r = lm.switch_on(g.dir, company=nobody)
        self.assertTrue(r["done"], r["lines"])
        self.assertEqual(g.get("XAudio2_9.dll"), LOADER)
        self.assertEqual(g.get("plugins/TitanShift.asi"), TITAN_DLL)
        self.assertFalse(g.exists("dinput8.dll"))

    def test_a_failure_in_the_middle_puts_everything_back(self):
        g = self.game()
        g.put("plugins/a.asi", b"MZ a")
        g.put("plugins/b.asi", b"MZ b")
        files = g.files()
        real = om.move_no_overwrite
        calls = []

        def flaky(src, dest):
            calls.append(src)
            if len(calls) == 2:
                raise OSError(5, "locked", dest)
            return real(src, dest)
        om.move_no_overwrite = flaky
        try:
            r = lm.switch_on(g.dir, company=nobody)
        finally:
            om.move_no_overwrite = real
        self.assertTrue(r["error"])
        self.assertEqual(g.files(), files, "the folder is exactly as before, and no .new file is left")
        self.assertFalse(g.exists("XAudio2_9.dll"))
        self.assertEqual(g.get("dinput8.dll"), LOADER)

    def test_an_unreadable_dinput8_is_left_alone(self):
        g = self.game()
        orig = om.read_head
        om.read_head = lambda path, limit=om.READ_LIMIT: None
        try:
            r = lm.plan(g.dir, nobody)
        finally:
            om.read_head = orig
        self.assertIn(r["state"], ("unreadable", "no-loader"))

    def test_off_when_it_was_never_on(self):
        g = self.game()
        files = g.files()
        r = lm.switch_off(g.dir)
        self.assertTrue(r["done"])
        self.assertEqual(g.files(), files)

    def test_a_second_on_after_an_update_brings_a_new_dinput8_out_of_the_way_again(self):
        # the player extracted the Mod Loader download over the game folder, which brings dinput8.dll back
        g = self.game()
        lm.switch_on(g.dir, company=nobody)
        g.put("dinput8.dll", LOADER)
        self.assertTrue(lm.liberio_sees(g.dir, nobody))
        r = lm.switch_on(g.dir, company=nobody)
        self.assertTrue(r["done"], r["lines"])
        self.assertFalse(g.exists("dinput8.dll"))
        self.assertTrue(g.exists("aot3mods/liberio-mode/dinput8 (2).dll"))
        self.assertEqual(lm.liberio_sees(g.dir, nobody), [])

    def test_the_cli_prints_and_returns(self):
        g = self.game()
        self.assertEqual(lm.main(["check", g.dir]), 0)
        self.assertTrue(g.exists("dinput8.dll"))
        self.assertEqual(lm.main(["on", g.dir]) in (0, 1), True)
