"""Offline tests for othermods.py: telling other mods' DLLs apart by their bytes, and the Mod Loader repair.

Uses stand-in files in a temp folder. Never touches the real game folder and never loads a DLL. The check on real Nexus
downloads reads bytes only and is skipped when the downloads folder is absent.
    python -I test_othermods.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aot3_testguard import here  # noqa: E402  first, it keeps the tests off the live data folder
import glob
import tempfile
try:    # the temp folders of this process are deleted when it ends (mods/aot3_tempclean.py)
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import aot3_tempclean
    aot3_tempclean.track_mkdtemp()
except ImportError:
    pass
finally:
    sys.path.pop(0)
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import othermods as om  # noqa: E402

LOADER = b"MZ" + b"\0" * 64 + b"AOT3 Mod Loader v1.0.10" + b"\0DirectInput8Create\0AOT3Loader_Version\0"
STUB = b"MZ" + b"\0" * 64 + b"DirectInput8Create\0"


def fake(*parts):
    return STUB + b"".join(parts)


TITAN = fake(b"Aot3TitanTag\0TitanShift.ini")
SLIDERS = fake(om.wide("aot3mod.ini"))
STUTTER = fake(om.wide("AoT3Loader"), om.wide("AoT3Physics.asi"))
UNKNOWN = fake(b"some other mod")
OLD_HOOK = fake(b"AOT3 Hook v22")


class Game:
    def __init__(self, test):
        self.tmp = tempfile.TemporaryDirectory()
        test.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.put("AOT3.exe", b"MZ")

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def put(self, rel, data):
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


class IdentifyTests(unittest.TestCase):
    def ident(self, data, name="x.dll", game=None):
        g = Game(self)
        p = g.put(name, data)
        return om.identify(p, game)

    def test_marker_pair_needs_both(self):
        self.assertIsNone(self.ident(fake(om.wide("AoT3Loader"))))

    def test_table_is_sound(self):
        ids = [e["id"] for e in om.KNOWN]
        self.assertEqual(len(ids), len(set(ids)))
        for e in om.KNOWN + (om.THAIMOD,):
            self.assertIn(e["works"], ("yes", "no", "unknown"))
            if e["where"] is None:
                self.assertEqual(e["works"], "no")


class RepairTests(unittest.TestCase):
    def game(self, live=None, spare=LOADER):
        g = Game(self)
        if live is not None:
            g.put("dinput8.dll", live)
        if spare is not None:
            g.put("aot3mods/mods/aot3-modloader/dinput8.dll", spare)
        return g

    def test_not_a_game_folder(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.assertEqual(om.repair(tmp.name)["state"], "no-game")

    def test_stutter_1_0_exactly_goes_to_plugins_where_mod_loader_runs_its_patch(self):
        # only the file Mod Loader knows by sha256 (a stand in is pinned here) is moved to plugins\\dinput8.dll, any other version is parked
        import hashlib
        entry = [e for e in om.KNOWN if e["id"] == "stutter-reduction"][0]
        saved = entry["pinned"]
        try:
            entry["pinned"] = (hashlib.sha256(STUTTER).hexdigest(),)
            om._CACHE.clear()
            g = self.game(STUTTER)
            r = om.repair(g.dir)
            self.assertTrue(r["done"], r)
            self.assertEqual(g.get("plugins/dinput8.dll"), STUTTER)
            self.assertEqual(g.get("dinput8.dll"), LOADER)
            self.assertTrue(r["mod"]["patches"])
            self.assertIn("runs its patch", r["mod"]["say"])
        finally:
            entry["pinned"] = saved
            om._CACHE.clear()
        other = om.identify(self.game(STUTTER).path("dinput8.dll"))
        self.assertEqual((other["works"], other["where"], other["patches"]), ("no", None, False))
        self.assertIn("versions 1.0 and 1.1", other["say"])

    @here
    def test_the_real_file_of_nexus_17_is_the_pinned_one(self):
        rel = os.path.join("downloads", "nexus-17-2026-12-11", "x", "dinput8.dll")
        found = [p for p in (os.path.join(HERE, "..", "..", rel), os.path.join(os.environ.get("AOT3_DEV", ""), rel)) if os.path.isfile(p)]
        if not found:
            self.skipTest("the Stutter Reduction download is not here (developer machine only)")
        import hashlib
        with open(found[0], "rb") as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(), om.STUTTER_PINNED[0])
        self.assertTrue(om.identify(found[0])["patches"])

    def test_reshade_named_dinput8_becomes_dxgi_beside_its_settings(self):
        reshade = fake(b"ReShadeVersion\0crosire's ReShade version")
        g = self.game(reshade)
        om.repair(g.dir)
        self.assertEqual((g.get("dxgi.dll"), g.get("dinput8.dll"), loaded(g)), (reshade, LOADER, []))

    def test_old_hook_and_another_loader_are_parked(self):
        for data, name in ((OLD_HOOK, "old AOT3 Hook"), (fake(b"AoT3ModLoader_crash.txt foreign dinput8 proxy (early, unchained)"), "AoT3SE")):
            g = self.game(data)
            om.repair(g.dir)
            self.assertEqual((g.get(f"aot3mods/other-dinput8/{name}/dinput8.dll"), g.get("dinput8.dll")), (data, LOADER))

    def test_missing_dinput8_is_restored(self):
        g = self.game(None)
        r = om.repair(g.dir)
        self.assertTrue(r["done"])
        self.assertEqual(g.get("dinput8.dll"), LOADER)

    def test_spare_that_is_not_our_loader_is_refused(self):
        g = self.game(TITAN, spare=UNKNOWN)
        self.assertEqual(om.repair(g.dir)["state"], "no-loader-copy")
        self.assertEqual(g.get("dinput8.dll"), TITAN)

    def test_existing_target_is_never_overwritten(self):
        # another version already in place: it stays, and the new copy is parked where nothing loads it (a TitanShift (2).asi
        # in plugins would load the mod twice)
        g = self.game(TITAN)
        g.put("plugins/TitanShift.asi", b"older copy")
        r = om.repair(g.dir)
        self.assertTrue(r["done"], r)
        self.assertEqual(g.get("plugins/TitanShift.asi"), b"older copy")
        self.assertFalse(g.exists("plugins/TitanShift (2).asi"))
        self.assertEqual(g.get("aot3mods/other-dinput8/Titan Shift/dinput8.dll"), TITAN)
        self.assertEqual(loaded(g), ["plugins/TitanShift.asi"])

    def test_main_returns_codes(self):
        g = self.game(TITAN)
        self.assertEqual(om.main(["--check", g.dir]), 0)
        self.assertEqual(g.get("dinput8.dll"), TITAN)
        self.assertEqual(om.main([g.dir]), 0)
        self.assertEqual(g.get("dinput8.dll"), LOADER)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.assertEqual(om.main([tmp.name]), 1)


def loaded(g):
    """The files of the test folder that Mod Loader would load, as relative paths."""
    return sorted(os.path.relpath(p, g.dir).replace(os.sep, "/") for p in om.loaded_files(g.dir))


class RepairSafetyTests(unittest.TestCase):
    """The review fixes: no mod loads twice, nothing is overwritten, a failure leaves the folder as it was."""

    def game(self, live=None, spare=LOADER):
        return RepairTests.game(self, live, spare)

    def no_temp_left(self, g):
        self.assertEqual([n for n in os.listdir(g.dir) if "repair-new" in n], [])

    def test_same_mod_already_loaded_elsewhere_is_parked(self):
        g = self.game(UNKNOWN)
        g.put("plugins/dinput8/My mod/dinput8.dll", UNKNOWN)
        r = om.repair(g.dir)
        self.assertTrue(r["done"], r)
        self.assertEqual(loaded(g), ["plugins/dinput8/My mod/dinput8.dll"])
        parked = [d for d in os.listdir(g.path("aot3mods", "other-dinput8")) if d.startswith("Other mod ")]
        self.assertEqual(len(parked), 1)
        self.assertEqual(g.get("dinput8.dll"), LOADER)

    def test_second_install_of_a_known_mod_never_loads_twice(self):
        for data, place in ((TITAN, "plugins/TitanShift.asi"), (SLIDERS, "enhanced_sliders.asi")):
            g = self.game(data)
            om.repair(g.dir)
            g.put("dinput8.dll", data)          # the player extracts the same mod over the game again
            r = om.repair(g.dir)
            self.assertTrue(r["done"], r)
            self.assertEqual(loaded(g), [place])
            self.assertEqual(g.get("dinput8.dll"), LOADER)

    def test_unknown_mod_installed_twice_loads_once(self):
        g = self.game(UNKNOWN)
        om.repair(g.dir)
        g.put("dinput8.dll", UNKNOWN)
        om.repair(g.dir)
        self.assertEqual(len(loaded(g)), 1)

    def test_thaimod_twice_keeps_one_in_plugins(self):
        g = self.game(b"MZ" + b"\0" * 200 + b"DirectInput8Create\0")
        g.put("asset/archive/z_thai.arc", b"x")
        g.put("plugins/dinput8.dll", b"MZ older thai DirectInput8Create")
        r = om.repair(g.dir)
        self.assertTrue(r["done"], r)
        self.assertEqual(g.get("plugins/dinput8.dll"), b"MZ older thai DirectInput8Create")
        self.assertEqual(loaded(g), ["plugins/dinput8.dll"])

    def test_unreadable_dinput8_is_left_alone(self):
        g = self.game(None)
        os.makedirs(g.path("dinput8.dll"))      # there, but not a file that can be read
        r = om.repair(g.dir)
        self.assertEqual(r["state"], "unreadable")
        self.assertFalse(r["done"])
        self.assertTrue(os.path.isdir(g.path("dinput8.dll")))
        self.assertEqual(om.main([g.dir]), 1)

    def test_failed_final_step_undoes_the_move(self):
        g = self.game(TITAN)
        real = os.rename
        live = g.path("dinput8.dll")

        def rename(a, b):
            if os.path.normcase(b) == os.path.normcase(live) and "repair-new" in a:
                raise PermissionError(13, "Access is denied")
            return real(a, b)
        om.os.rename = rename
        self.addCleanup(setattr, om.os, "rename", real)
        r = om.repair(g.dir)
        om.os.rename = real
        self.assertFalse(r["done"])
        self.assertTrue(r["error"])
        self.assertEqual(g.get("dinput8.dll"), TITAN)
        self.assertFalse(g.exists("plugins/TitanShift.asi"))
        self.no_temp_left(g)

    def test_move_never_overwrites(self):
        g = Game(self)
        a = g.put("a.dll", b"a")
        b = g.put("b.dll", b"b")
        with self.assertRaises(FileExistsError):
            om.move_no_overwrite(a, b)
        self.assertEqual(g.get("a.dll"), b"a")
        self.assertEqual(g.get("b.dll"), b"b")


def plug(*parts):
    """A stand-in plugin DLL: not a proxy (no DirectInput8Create), so only its text tells it apart."""
    return b"MZ" + b"\0" * 64 + b"".join(parts)


STREAMING = plug(b"StreamingBudget.dll\0AOT3Plugin_EarlyLoad\0AOT3Plugin_Init\0")
THUNDER = plug(b"aot3_linux_port.ini\0AOT3Plugin_EarlyLoad\0")


class OverlapTests(unittest.TestCase):
    def test_vram_pool_fix_is_told_by_its_two_files(self):
        g = Game(self)
        g.put("plugins/StreamingBudget.dll", STREAMING)
        g.put("XINPUT1_4.dll", b"MZ")                          # Cloak Toggle standalone is also an xinput1_4.dll: one file is not enough
        self.assertEqual(om.overlaps(g.dir), {})
        g.put("AOT3VRAMFix.exe", b"MZ")
        self.assertEqual(om.overlaps(g.dir)["streaming-budget"], ["VRAM Pool Fix"])


class TidyTests(unittest.TestCase):
    LATER = 4102444800.0       # far in the future: every file is older than the 30 second quiet time

    def game(self):
        g = Game(self)
        return g

    def test_a_mod_copied_in_with_its_zip_folder_is_moved_into_place(self):
        g = self.game()
        g.put("Thunder-Spear-v2/plugins/aot3_linux_port.dll", THUNDER)
        g.put("Thunder-Spear-v2/plugins/aot3_linux_port.ini", b"[x]")
        g.put("Thunder-Spear-v2/README-Windows.txt", b"read me")
        r = om.tidy(g.dir, now=self.LATER)
        self.assertEqual(r["moved"], 2)
        self.assertEqual(g.get("plugins/aot3_linux_port.dll"), THUNDER)
        self.assertEqual(g.get("plugins/aot3_linux_port.ini"), b"[x]")
        self.assertFalse(g.exists("Thunder-Spear-v2/plugins/aot3_linux_port.dll"))
        self.assertTrue(g.exists("Thunder-Spear-v2/README-Windows.txt"))          # only the mod's files move, the folder stays
        self.assertIn("Thunder-Spear-v2", " ".join(r["lines"]))

    def test_a_folder_inside_a_folder_is_found(self):
        g = self.game()
        g.put("Mod/Mod/plugins/StreamingBudget.dll", STREAMING)
        om.tidy(g.dir, now=self.LATER)
        self.assertEqual(g.get("plugins/StreamingBudget.dll"), STREAMING)

    def test_nothing_is_overwritten(self):
        g = self.game()
        g.put("plugins/StreamingBudget.dll", b"MZ the one that is there")
        g.put("Mod/plugins/StreamingBudget.dll", STREAMING)
        g.put("Mod/plugins/other.ini", b"[y]")
        r = om.tidy(g.dir, now=self.LATER)
        self.assertEqual(g.get("plugins/StreamingBudget.dll"), b"MZ the one that is there")
        self.assertTrue(g.exists("Mod/plugins/StreamingBudget.dll"))           # stays where it was
        self.assertEqual(g.get("plugins/other.ini"), b"[y]")
        self.assertIn("is already there", " ".join(r["lines"]))

    def test_asset_folder_becomes_a_file_mod(self):
        g = self.game()
        g.put("Opening Mod/asset/mr/PM99_99.webm", b"movie")
        r = om.tidy(g.dir, now=self.LATER)
        self.assertEqual(g.get("aot3mods/files/Opening Mod/asset/mr/PM99_99.webm"), b"movie")
        self.assertFalse(g.exists("Opening Mod/asset"))
        self.assertIn("switch it on and off", " ".join(r["lines"]))

    def test_an_asi_with_its_settings_goes_next_to_the_game(self):
        g = self.game()
        g.put("First Person Mod/AoT3FirstPerson.asi", b"MZ asi")
        g.put("First Person Mod/AoT3FirstPerson.ini", b"[k]")
        g.put("First Person Mod/readme.txt", b"hi")
        om.tidy(g.dir, now=self.LATER)
        self.assertEqual(g.get("AoT3FirstPerson.asi"), b"MZ asi")
        self.assertEqual(g.get("AoT3FirstPerson.ini"), b"[k]")
        self.assertTrue(g.exists("First Person Mod/readme.txt"))

    def test_a_zip_folder_inside_plugins_is_moved_and_the_data_of_a_plugin_stays(self):
        g = self.game()
        g.put("plugins/TitanShiftFix/plugins/TitanShift_UpdateFix Nexus.asi", FIX)
        g.put("plugins/Titan/TitanShift.asi", TITAN)
        for own in ("plugins/dinput8/THAI/dinput8.dll", "plugins/Unknown/helper.dll", "plugins/Unknown/data.ini"):
            g.put(own, b"MZ own")
        om.tidy(g.dir, now=self.LATER)
        for name in ("plugins/TitanShift_UpdateFix Nexus.asi", "plugins/TitanShift.asi", "plugins/dinput8/THAI/dinput8.dll", "plugins/Unknown/helper.dll", "plugins/Unknown/data.ini"):
            self.assertTrue(g.exists(name), name)
        self.assertIn("titan-shift-fix", om.present(g.dir))
        g = self.game()
        g.put("plugins/asi/TitanShift.asi", TITAN)       # Mod Loader loads this folder, and Liberio Mode puts .asi files there
        om.tidy(g.dir, now=self.LATER)
        self.assertTrue(g.exists("plugins/asi/TitanShift.asi"))

    def test_a_journal_lets_the_player_undo_and_names_where_a_file_came_from(self):
        g = self.game()
        g.put("Mod/plugins/StreamingBudget.dll", STREAMING)
        om.tidy(g.dir, now=self.LATER)
        rel = os.path.join("plugins", "StreamingBudget.dll")
        self.assertEqual(om.moved_from(g.dir, rel), os.path.join("Mod", "plugins"))
        self.assertIn("moved this mod here from", om.moved_line(g.dir, rel))
        self.assertEqual(om.moved_line(g.dir, os.path.join("plugins", "Other.dll")), "")
        out = om.undo(g.dir)
        self.assertEqual(out["moved"], 1)
        self.assertTrue(g.exists("Mod/plugins/StreamingBudget.dll"))
        self.assertFalse(g.exists("plugins/StreamingBudget.dll"))
        self.assertEqual(om.undo(g.dir)["lines"], ["Nothing to undo."])


class ModsTabTests(unittest.TestCase):
    """What the Mods tab says about a row (mlui_view, no window)."""

    def row(self, **extra):
        r = {"rel": "plugins\\x.dll", "name": "x.dll", "kind": "plugin", "state": "loaded", "enabled": True, "error": 0, "reason": "",
             "note": "", "crashed": False, "effect": "", "path": None, "outside": False, "overlap": [], "moved": ""}
        r.update(extra)
        return r

    def test_a_moved_file_says_so_until_it_has_loaded(self):
        import mlui_view
        line = "Mod Loader moved this mod here from Mod\\plugins. It loads from the next game start."
        chip, tone, text = mlui_view.plugin_status(self.row(state="new", moved=line))
        self.assertEqual(chip, "New")
        self.assertIn("moved this mod here", text)

    def test_rows_get_their_notes(self):
        import mlui_mods

        class P:
            pass
        g = Game(self)
        a = g.put("plugins/StreamingBudget.dll", STREAMING)
        b = g.put("plugins/aot3_linux_port.dll", THUNDER)
        rows = [self.row(rel=os.path.join("plugins", "StreamingBudget.dll"), path=a, kind="early"),
                self.row(rel=os.path.join("plugins", "aot3_linux_port.dll"), path=b, kind="early")]
        paths = P()
        paths.game = g.dir
        mlui_mods.add_known_notes(paths, rows)
        self.assertEqual(rows[0]["overlap"], ["Thunder Spear"])
        self.assertEqual(rows[1]["overlap"], ["StreamingBudget"])
        rows[1]["enabled"] = False
        mlui_mods.add_known_notes(paths, rows)
        self.assertEqual(rows[0]["overlap"], [])


def exe(stamp):
    """The first bytes of a Windows program with this link time stamp."""
    return b"MZ" + b"\0" * 58 + (64).to_bytes(4, "little") + b"PE\0\0" + b"\x64\x86\x01\0" + stamp.to_bytes(4, "little") + b"\0" * 64


OLD, NEW = (s.to_bytes(4, "little") for s in om.GAME_STAMPS[-2:])
FIX = fake(b"C:\\TitanShift_UpdateFix.pdb\0TitanShift.asi\0", OLD, NEW)


class OlderGameTests(unittest.TestCase):
    """A mod that only knows an older version of the game gets one plain line."""

    def game(self, stamp=om.GAME_STAMPS[-1]):
        g = Game(self)
        g.put("AOT3.exe", exe(stamp))
        return g

    def test_a_game_newer_than_this_mod_loader(self):
        g = self.game(0x6B999999)
        self.assertTrue(om.made_for_older(g.put("plugins/a.dll", STREAMING + NEW), g.dir))
        self.assertFalse(om.made_for_older(g.put("plugins/b.dll", STREAMING + NEW + (0x6B999999).to_bytes(4, "little")), g.dir))

    def test_no_game_or_no_file_says_nothing(self):
        g = Game(self)
        self.assertFalse(om.made_for_older(g.put("plugins/a.dll", STREAMING + OLD), g.dir))
        self.assertFalse(om.made_for_older(self.game().path("gone.dll"), g.dir))
        self.assertFalse(om.made_for_older(g.path("plugins", "a.dll"), None))

    def test_the_fix_for_the_other_edition_is_the_wrong_file(self):
        import mlui_mods
        import mlui_view

        class P:
            pass
        paths, g = P(), self.game()
        paths.game = g.dir
        titan = g.put("plugins/TitanShift.asi", TITAN + OLD)
        github = g.put("plugins/TitanShift_UpdateFix.asi", FIX + om.FIX_FOR_OTHER_EDITION)
        self.assertFalse(om.wrong_fix(github, g.dir))              # another edition of Titan Shift: nobody knows, no line
        keep, om.TITAN_SHIFT_NEXUS = om.TITAN_SHIFT_NEXUS, (om.file_hash(titan),)
        self.addCleanup(setattr, om, "TITAN_SHIFT_NEXUS", keep)
        self.assertTrue(om.wrong_fix(github, g.dir))
        self.assertFalse(om.wrong_fix(titan, g.dir))
        self.assertFalse(om.wrong_fix(g.put("plugins/Fix Nexus.asi", FIX), g.dir))
        row = ModsTabTests.row(self, rel=os.path.join("plugins", "TitanShift_UpdateFix.asi"), path=github)
        mlui_mods.add_known_notes(paths, [row])
        chip, tone, text = mlui_view.plugin_status(row)
        self.assertEqual((chip, tone), ("Wrong file", "bad"))
        self.assertIn("TitanShift Universal Fix Nexus", text)

    def test_a_titan_shift_that_switched_itself_off_says_what_to_do(self):
        import mlui_view
        off = b"12:00:01 Titan Shift 1.1.4\n12:00:01 this is not the game version the mod was made for (build 1 / 2, made for 3 / 4). The mod stays off, the game runs as always.\n"
        for log, fix, later, part in ((None, False, 0, ""), (off, False, 0, "Get the file TitanShift Universal Fix Nexus"), (off, True, 60, "directly in the plugins folder"),
                                      (off, True, -60, ""), (off + b"12:00:27 keys F10 / F11\n", True, 60, "")):
            g = self.game()
            titan = g.put("plugins/TitanShift.asi", TITAN + OLD)
            if fix:
                g.put("plugins/TitanShift_UpdateFix Nexus.asi", FIX)
            if log:
                path = g.put("TitanShift/TitanShift.log", log)
                os.utime(path, (time.time() + later,) * 2)
            line = om.titan_shift_off(titan, g.dir)
            self.assertEqual(bool(line), bool(part), (log, fix, later))
            self.assertIn(part, line)
        chip, tone, text = mlui_view.plugin_status(ModsTabTests.row(self, self_off="Do this.", older=True))
        self.assertEqual((chip, tone, text), ("Loaded, no effect", "warn", "Do this."))

    @here
    def test_the_real_fix_files(self):
        root = os.path.join(real_new_downloads(), "requirers-2026-12-23")
        titan = glob.glob(os.path.join(root, "24-188", "x", "**", "*.asi"), recursive=True)
        if not titan:
            self.skipTest("the files are not here")
        for folder, want in (("123-471", True), ("123-474", False)):
            g = self.game()
            for p in titan + glob.glob(os.path.join(root, folder, "x", "**", "*.asi"), recursive=True):
                with open(p, "rb") as f:
                    last = g.put("plugins/" + os.path.basename(p), f.read())
            self.assertIs(om.wrong_fix(last, g.dir), want, folder)

    def test_the_row_says_it(self):
        import mlui_mods
        import mlui_view

        class P:
            pass
        paths, g = P(), self.game()
        paths.game = g.dir
        row = ModsTabTests.row(self, rel=os.path.join("plugins", "StreamingBudget.dll"), kind="early",
                               path=g.put("plugins/StreamingBudget.dll", STREAMING + OLD))
        mlui_mods.add_known_notes(paths, [row])
        chip, tone, text = mlui_view.plugin_status(row)
        self.assertEqual((chip, tone), ("For an older game version", "warn"))
        self.assertIn("Look for an update", text)
        both = mlui_view.plugin_status(dict(row, overlap=["Thunder Spear"]))[2]
        self.assertIn("Look for an update", both)
        self.assertIn("Thunder Spear", both)


def real_downloads():
    root = os.path.join(HERE, "..", "..", "downloads", "nexus-compat-2026-12-14")
    return os.path.abspath(root)


def real_new_downloads():
    return os.path.abspath(os.path.join(HERE, "..", "..", "downloads"))


@here
@unittest.skipUnless(os.path.isdir(real_downloads()), "Nexus downloads not present")
class RealFilesTests(unittest.TestCase):
    """Reads the real mods' files as bytes. Nothing is loaded or run."""

    def find(self, pattern):
        hits = glob.glob(os.path.join(real_downloads(), pattern), recursive=True)
        if not hits:
            self.skipTest("no file for " + pattern)
        return hits[0]

    def check(self, pattern, mod_id):
        found = om.identify(self.find(pattern))
        self.assertIsNotNone(found, pattern)
        self.assertEqual(found["id"], mod_id)

    def test_titan_shift_both_files(self):
        self.check("24/**/TitanShift.asi", "titan-shift")
        for p in glob.glob(os.path.join(real_downloads(), "24", "**", "dinput8.dll"), recursive=True):
            self.assertEqual(om.identify(p)["id"], "titan-shift")
