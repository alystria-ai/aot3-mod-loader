"""Tests for the file mods of AOT3 Mod Loader, with no game.

1. src\\test_filemods.cpp: the rules of src\\filemods.h (paths, filemods.txt, archives, the diff, the plan, conflicts).
2. A stand-in game: src\\test_filegame.cpp built as AOT3.exe in a throwaway folder, with the built loader as dinput8.dll beside it.
   Like the game it imports DirectInput8Create, so Windows loads the loader before main, and it reads files only through its own
   imports (CreateFileW, CreateFileA overlapped, FindFirstFileW, FindFirstFileExW, FindNextFileW, GetFileAttributesW, MFCreateFile).
   Its "mount" command lists asset\\archive and mounts archives like AOT3.exe (a later archive's entry wins). The folder has small
   made up game files and mods in aot3mods\\files: whole files, a copy of a game archive, a new archive, [ArcEntries], a mod that is
   off. The tests read through the stand-in and check what the game sees, the status file and the log, and that no game file
   changed.
3. The window's plan (mlui_filemods.py) gives the same overrides, archives and conflicts as the loader's status file.
4. Real files, offline (skipped when they are missing): a copy of the real data4.arc and data1.arc, Anime Names 2.0 from
   downloads\\nexus-16-anime-names-2.0 as a file mod. The entries the stand-in game mounts are decrypted with the key, IV and tail
   from fullgame\\AOT3.exe and must say "Camera Tilt (ODM)" and "Jaeger" with the mod on, "VME" and "Yeager" with it off.

Nothing here starts the game or touches the game folder.
Needs Visual Studio 2022 Community (the stand-in parts are skipped without it).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
import hashlib
import json
import shutil
import struct
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mlui_filemods as fmods  # noqa: E402
from mlui_paths import Paths  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(HERE))
SRC = os.path.join(HERE, "src")
LOADER = os.path.join(HERE, "dinput8.dll")
REAL_GAME = r"E:\SteamLibrary\steamapps\common\AOT3"
REAL_EXE = os.path.join(ROOT, "fullgame", "AOT3.exe")
ANIME = os.path.join(ROOT, "downloads", "nexus-16-anime-names-2.0", "extracted")


sys.path.insert(0, os.path.dirname(HERE))
from aot3_cppcache import NO_WINDOW, make, needs_studio, read_log, run_hidden, scratch  # noqa: E402


def run_hidden(args, **kw):
    return subprocess.run(args, creationflags=NO_WINDOW, capture_output=True, text=True, timeout=300, **kw)


def make_arc(entries):
    """An archive in the game's layout: entries [(hash, bytes)]."""
    count = len(entries)
    data_start = (0x20 + count * 0x20 + 0x1F) & ~0x1F
    head = bytearray(struct.pack("<IIQIIQ", fmods.MAGIC, 1, 0x20, 0x20, count, 0x20))
    body, cur = bytearray(), data_start
    for h, data in entries:
        head += struct.pack("<QIIQQ", h, 0xFFFFFFFF, 0, len(data), cur)
        body += data + bytes((-len(data)) % 32)
        cur += len(data) + (-len(data)) % 32
    head += bytes(data_start - len(head))
    return bytes(head + body)


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def fnv(data):
    h = 0xCBF29CE484222325
    for b in data:
        h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return "%016x" % h


def tree_hashes(folder):
    out = {}
    for root, _dirs, names in os.walk(folder):
        for n in names:
            p = os.path.join(root, n)
            out[os.path.relpath(p, folder)] = sha(p)
    return out


STOCK_DATA0 = [(0x100, b"stock zero a"), (0x101, b"stock zero b")]
STOCK_DATA4 = [(0x401, b"stock four one"), (0x402, b"stock four two"), (0x403, b"stock four three")]


@needs_studio
@unittest.skipUnless(os.path.exists(LOADER), "dinput8.dll (the loader) has not been built")
class FileModTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = scratch(cls)
        cls.rules, cls.fake = make(cls.tmp, SRC, ("test_filemods.exe", "test_filemods.cpp", "", ""),
                                   ("test_filegame.exe", "test_filegame.cpp", "", "dinput8.lib mfplat.lib mfuuid.lib kernel32.lib"))

    # ---------------------------------------------------------------- helpers
    def put(self, g, rel, data):
        p = os.path.join(g, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        return p

    def game(self, mods=True):
        """A stand-in game folder with made up game files and, when mods is True, five file mods."""
        g = tempfile.mkdtemp(prefix="game ", dir=self.tmp)
        shutil.copy2(self.fake, os.path.join(g, "AOT3.exe"))
        shutil.copy2(LOADER, os.path.join(g, "dinput8.dll"))
        self.put(g, "asset\\archive\\data0.arc", make_arc(STOCK_DATA0))
        self.put(g, "asset\\archive\\data4.arc", make_arc(STOCK_DATA4))
        self.put(g, "asset\\fdata\\release\\root.rdb", "stock rdb")
        self.put(g, "asset\\fdata\\release\\enUS\\0xd4e2f726.fdata", "stock english text, long enough")
        self.put(g, "asset\\fdata\\release\\root.SLE_Texture.enUS.lang", "stock lang")
        self.put(g, "asset\\mr\\PM99_99.webm", "stock opening movie bytes")
        self.put(g, "steam_appid.txt", "2916700")
        if not mods:
            return g
        f = "aot3mods\\files\\"
        # Mod A: replaces the English text file and the lang index, changes entry 0x402 of data4.arc
        self.put(g, f + "Mod A\\asset\\fdata\\release\\enUS\\0xd4e2f726.fdata", "mod A english")
        self.put(g, f + "Mod A\\asset\\fdata\\release\\root.SLE_Texture.enUS.lang", "mod A lang")
        self.put(g, f + "Mod A\\asset\\archive\\data4.arc", make_arc([(0x401, b"stock four one"), (0x402, b"A four two"),
                                                                     (0x403, b"stock four three")]))
        self.put(g, f + "Mod A\\README.txt", "not served")
        # Mod B: replaces the same text file, changes 0x402 and 0x403 of data4.arc, adds an opening movie
        self.put(g, f + "Mod B\\asset\\fdata\\release\\enUS\\0xd4e2f726.fdata", "mod B english, a different size")
        self.put(g, f + "Mod B\\asset\\archive\\data4.arc", make_arc([(0x401, b"stock four one"), (0x402, b"B four two"),
                                                                     (0x403, b"B four three")]))
        self.put(g, f + "Mod B\\asset\\mr\\PM99_99.webm", "mod B opening")
        # Mod C: a new archive (overrides 0x100 of data0 and adds 0x999) and a new loose file
        self.put(g, f + "Mod C\\asset\\archive\\z_Extra.arc", make_arc([(0x100, b"C zero a"), (0x999, b"C new entry")]))
        self.put(g, f + "Mod C\\asset\\fdata\\release\\0xFFE00001.fdata", "mod C new fdata")
        # Mod D: off in filemods.txt
        self.put(g, f + "Mod D\\asset\\fdata\\release\\root.rdb", "mod D rdb, must never show")
        # Mod E: one entry through filemod.ini [ArcEntries], by path and its hash
        self.put(g, f + "Mod E\\entries\\title.bin", b"E title entry")
        self.put(g, f + "Mod E\\filemod.ini", "[FileMod]\nName = Mod E\n[ArcEntries]\n./asset/bulk/text_data/ENG/TitleMenuText.bin = entries\\title.bin\n")
        self.order(g, "Mod A : 1\nMod B : 1\nMod C : 1\nMod D : 0\nMod E : 1\n")
        return g

    def order(self, g, text):
        self.put(g, "aot3mods\\files\\filemods.txt", text)

    def run_game(self, g, *cmds):
        p = run_hidden([os.path.join(g, "AOT3.exe")] + list(cmds), cwd=g)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = [json.loads(l) for l in p.stdout.splitlines() if l.strip()]
        self.assertTrue(out and out[0]["cmd"] == "start" and out[0]["loader"], p.stdout)
        try:
            log = read_log(g, "aot3_modloader.log")
        except OSError:
            log = ""
        try:
            status = json.loads(read_log(g, "aot3_filemods.status.json"))
        except OSError:
            status = None
        return out[1:], log, status

    def one(self, out, cmd):
        return [o for o in out if o["cmd"] == cmd]

    # ---------------------------------------------------------------- 1. the rules
    def test_the_cpp_rule_tests_pass(self):
        out = run_hidden([self.rules])
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn(" 0 failed", out.stdout)

    # ---------------------------------------------------------------- 2. the stand-in game
    def test_whole_files_the_later_mod_wins_and_missing_overrides_fall_back(self):
        g = self.game()
        before = tree_hashes(os.path.join(g, "asset"))
        out, log, status = self.run_game(
            g, "read:asset\\fdata\\release\\enUS\\0xd4e2f726.fdata", "reada:asset/fdata/release/enUS/0xd4e2f726.fdata",
            "read:" + os.path.join(g, "asset", "fdata", "release", "root.SLE_Texture.enUS.lang"),
            "read:.\\asset\\fdata\\release\\root.rdb", "read:asset\\fdata\\release\\0xffe00001.fdata", "read:asset\\archive\\data4.arc",
            "read:asset\\fdata\\release\\nothing.fdata", "attr:asset\\fdata\\release\\0xffe00001.fdata")
        r = self.one(out, "read")
        self.assertEqual(r[0]["head"], "mod B english, a different size")         # B is later than A
        self.assertEqual(self.one(out, "reada")[0]["head"], "mod B english, a different size")
        self.assertEqual(r[1]["head"], "mod A lang")                               # only A has it, an absolute path
        self.assertEqual(r[2]["head"], "stock rdb")                                # D is off
        self.assertEqual(r[3]["head"], "mod C new fdata")                          # a file the game does not have
        with open(os.path.join(g, "asset", "archive", "data4.arc"), "rb") as f:
            self.assertEqual(r[4]["fnv"], fnv(f.read()))                           # data4.arc is the game's own, never served whole
        self.assertFalse(r[5]["ok"])                                               # no mod and no game file: the game's error
        self.assertEqual(r[5]["error"], 2)
        self.assertTrue(self.one(out, "attr")[0]["ok"])
        self.assertEqual(before, tree_hashes(os.path.join(g, "asset")), "a game file changed")
        self.assertIn("file mods: the game reads asset\\fdata\\release\\enus\\0xd4e2f726.fdata from Mod B (in place of its own file)", log)
        self.assertIn("file mods: the game reads asset\\fdata\\release\\0xffe00001.fdata from Mod C (a file the game does not have)", log)
        self.assertEqual(log.count("the game reads asset\\fdata\\release\\enus\\0xd4e2f726.fdata"), 1)    # once, on first use
        self.assertTrue(status["active"])
        self.assertEqual(set(status["hooked"]) >= {"CreateFileW", "CreateFileA", "FindFirstFileW", "FindNextFileW", "FindClose",
                                                    "GetFileAttributesW", "MFCreateFile"}, True, status["hooked"])
        served = {o["path"]: o["served"] for o in status["overrides"]}
        self.assertTrue(served["asset\\fdata\\release\\enus\\0xd4e2f726.fdata"])
        self.assertFalse(served["asset\\mr\\pm99_99.webm"])

    def test_the_load_order_decides_and_a_switch_takes_a_mod_out(self):
        g = self.game()
        self.order(g, "Mod B : 1\nMod A : 1\nMod C : 1\nMod D : 1\nMod E : 1\n")
        out, log, status = self.run_game(g, "read:asset\\fdata\\release\\enUS\\0xd4e2f726.fdata", "read:asset\\fdata\\release\\root.rdb")
        self.assertEqual(out[0]["head"], "mod A english")
        self.assertEqual(out[1]["head"], "mod D rdb, must never show")
        c = [c for c in status["conflicts"] if c["kind"] == "file"]
        self.assertEqual(c[0]["winner"], "Mod A")
        self.assertEqual(c[0]["mods"], ["Mod B", "Mod A"])
        self.assertIn("conflict on asset\\fdata\\release\\enus\\0xd4e2f726.fdata between Mod B, Mod A, Mod A wins", log)
        self.order(g, "Mod B : 1\nMod A : 0\nMod C : 1\nMod D : 0\nMod E : 1\n")
        out, log, status = self.run_game(g, "read:asset\\fdata\\release\\enUS\\0xd4e2f726.fdata", "read:asset\\fdata\\release\\root.rdb",
                                         "read:asset\\fdata\\release\\root.SLE_Texture.enUS.lang")
        self.assertEqual(out[0]["head"], "mod B english, a different size")
        self.assertEqual(out[1]["head"], "stock rdb")
        self.assertEqual(out[2]["head"], "stock lang")                             # only A had it, A is off
        self.assertFalse([c for c in status["conflicts"] if c["kind"] == "file"])
        self.assertEqual({m["name"]: m["state"] for m in status["mods"]}["Mod A"], "off")

    def test_archives_mount_after_the_games_in_load_order_in_every_name_order(self):
        g = self.game()
        title = "%016x" % fmods.hash_path("./asset/bulk/text_data/ENG/TitleMenuText.bin")
        want = ",".join(["100", "101", "401", "402", "403", "999", title])
        out, log, status = self.run_game(g, *["mount:%s:%s" % (m, want) for m in ("nocase", "case", "upper", "none")])
        for m in out:
            e = m["entries"]
            text = {k: bytes.fromhex(v["hex"]).decode() if v else None for k, v in e.items()}
            self.assertEqual(text["%016x" % 0x100], "C zero a", m["order"])
            self.assertEqual(text["%016x" % 0x101], "stock zero b", m["order"])
            self.assertEqual(text["%016x" % 0x401], "stock four one", m["order"])
            self.assertEqual(text["%016x" % 0x402], "B four two", m["order"])          # A and B, B is later
            self.assertEqual(text["%016x" % 0x403], "B four three", m["order"])
            self.assertEqual(text["%016x" % 0x999], "C new entry", m["order"])
            self.assertEqual(text[title], "E title entry", m["order"])
            self.assertEqual(m["mounted"][:2], ["data0.arc", "data4.arc"], m["order"])
            self.assertEqual(m["mounted"][2:], status["archives"], m["order"])
        self.assertEqual(status["archives"], ["~ml_001_mod_a_data4.arc", "~ml_002_mod_b_data4.arc", "~ml_003_mod_c_z_extra.arc",
                                              "~ml_004_mod_e_filemod.arc"])
        arcs = {o["path"]: o for o in status["overrides"] if o["kind"] == "archive"}
        self.assertEqual(arcs["asset\\archive\\~ml_001_mod_a_data4.arc"]["entries"], 1)      # only the entry A changed
        self.assertEqual(arcs["asset\\archive\\~ml_002_mod_b_data4.arc"]["entries"], 2)
        self.assertEqual(arcs["asset\\archive\\~ml_003_mod_c_z_extra.arc"]["entries"], 2)
        ent = [c for c in status["conflicts"] if c["kind"] == "entries"]
        self.assertEqual(len(ent), 1)
        self.assertEqual((ent[0]["count"], ent[0]["what"], ent[0]["winner"], ent[0]["mods"]), (1, "data4.arc", "Mod B", ["Mod A", "Mod B"]))
        self.assertIn("file mods: the game mounts ~ml_002_mod_b_data4.arc, 2 entries from Mod B (asset\\archive\\data4.arc)", log)
        self.assertRegex(log, r"differs from the game's in 1 of 3 entries, patch archive mod_a_[0-9a-f]{8}__data4_arc\.arc made")
        # the patch archives live in aot3mods\cache, nothing new in asset\archive
        self.assertEqual(sorted(os.listdir(os.path.join(g, "asset", "archive"))), ["data0.arc", "data4.arc"])
        cached = os.listdir(os.path.join(g, "aot3mods", "cache", "filemods"))
        self.assertEqual(len([n for n in cached if n.startswith("mod_a_") and n.endswith("__data4_arc.arc")]), 1, cached)
        # B later than A no more: A wins 0x402
        self.order(g, "Mod B : 1\nMod A : 1\nMod C : 1\nMod E : 1\n")
        out, log, status = self.run_game(g, "mount:nocase:402,403")
        e = out[0]["entries"]
        self.assertEqual(bytes.fromhex(e["%016x" % 0x402]["hex"]).decode(), "A four two")
        self.assertEqual(bytes.fromhex(e["%016x" % 0x403]["hex"]).decode(), "B four three")
        self.assertNotRegex(log.split("AOT3 Mod Loader v1 loaded")[-1], r"patch archive mod_a_[0-9a-f]{8}__data4_arc\.arc made")   # cache kept

    def test_listing_and_stat_show_the_mods_sizes_and_the_extra_names(self):
        g = self.game()
        out, log, status = self.run_game(g, "list:asset\\archive\\*", "listex:asset\\archive\\*.arc", "list:asset\\archive\\*.fdata",
                                         "list:asset\\fdata\\release\\*", "stat:asset\\fdata\\release\\enUS\\0xd4e2f726.fdata",
                                         "stat:asset\\archive\\~ml_003_mod_c_z_extra.arc", "stat:asset\\fdata\\release\\0xffe00001.fdata",
                                         "list:asset\\mr\\*", "list:asset\\nothing\\*")
        names = [i[0] for i in out[0]["items"]]
        self.assertEqual(names[:2], ["data0.arc", "data4.arc"])
        self.assertEqual(names[2:], status["archives"])
        self.assertEqual([i[0] for i in out[1]["items"]], names)
        self.assertFalse(out[2]["ok"])
        self.assertEqual(out[2]["error"], 2)
        rel = {i[0]: i[1] for i in out[3]["items"]}
        self.assertEqual(rel["root.SLE_Texture.enUS.lang"], len("mod A lang"))
        self.assertEqual(rel["0xFFE00001.fdata"], len("mod C new fdata"))
        self.assertEqual(rel["root.rdb"], len("stock rdb"))
        self.assertEqual(out[4]["size"], len("mod B english, a different size"))
        self.assertEqual(out[4]["name"], "0xd4e2f726.fdata")
        with open(os.path.join(g, "aot3mods", "files", "Mod C", "asset", "archive", "z_Extra.arc"), "rb") as f:
            self.assertEqual(out[5]["size"], len(f.read()))
        self.assertEqual(out[5]["name"], "~ml_003_mod_c_z_extra.arc")
        self.assertTrue(out[6]["ok"])
        self.assertEqual({i[0]: i[1] for i in out[7]["items"]}["PM99_99.webm"], len("mod B opening"))
        self.assertFalse(out[8]["ok"])
        self.assertEqual(out[8]["error"], 3)                                       # a missing folder stays the game's error

    def test_two_mods_whose_names_read_alike_keep_their_own_patch_archives(self):
        # audit of 12 Dec 2026: the cache file of a patch archive was named from the mod name with every character outside a to z,
        # 0 to 9, - and _ made "_". "Mod A" and "Mod_A" (or two Cyrillic names of the same length) then wrote one file: the first
        # mod's entries were lost and the file was made again on every start
        g = self.game(mods=False)
        f = "aot3mods\\files\\"
        self.put(g, f + "Mod A\\asset\\archive\\data4.arc", make_arc([(0x401, b"stock four one"), (0x402, b"A four two"),
                                                                     (0x403, b"stock four three")]))
        self.put(g, f + "Mod_A\\asset\\archive\\data4.arc", make_arc([(0x401, b"stock four one"), (0x402, b"stock four two"),
                                                                     (0x403, b"U four three")]))
        self.order(g, "Mod A : 1\nMod_A : 1\n")
        for start in (1, 2):
            out, log, status = self.run_game(g, "mount:nocase:402,403")
            e = out[0]["entries"]
            self.assertEqual(bytes.fromhex(e["%016x" % 0x402]["hex"]).decode(), "A four two", start)
            self.assertEqual(bytes.fromhex(e["%016x" % 0x403]["hex"]).decode(), "U four three", start)
            targets = [o["target"] for o in status["overrides"] if o["kind"] == "archive"]
            self.assertEqual(len(set(targets)), 2, targets)
        self.assertNotIn("patch archive", log.split("AOT3 Mod Loader v1 loaded")[-1], "the second start reuses both cache files")

    def test_writes_are_never_redirected(self):
        g = self.game()
        mod_file = os.path.join(g, "aot3mods", "files", "Mod A", "asset", "fdata", "release", "root.SLE_Texture.enUS.lang")
        before = sha(mod_file)
        out, log, status = self.run_game(g, "write:asset\\fdata\\release\\root.SLE_Texture.enUS.lang")
        self.assertTrue(out[0]["ok"])
        self.assertEqual(sha(mod_file), before)
        with open(os.path.join(g, "asset", "fdata", "release", "root.SLE_Texture.enUS.lang"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "written by the game")

    def test_switched_off_by_setting_or_command_line_and_no_folder(self):
        g = self.game()
        with open(os.path.join(g, "ModLoader-settings.ini"), "w", encoding="ascii") as f:
            f.write("[FileMods]\nEnable = 0\n")
        out, log, status = self.run_game(g, "read:asset\\fdata\\release\\enUS\\0xd4e2f726.fdata", "list:asset\\archive\\*")
        self.assertEqual(out[0]["head"], "stock english text, long enough")
        self.assertEqual([i[0] for i in out[1]["items"]], ["data0.arc", "data4.arc"])
        self.assertFalse(status["enabled"])
        self.assertEqual(status["hooked"], [])
        self.assertIn("file mods: off ([FileMods] Enable=0)", log)
        os.remove(os.path.join(g, "ModLoader-settings.ini"))
        out, log, status = self.run_game(g, "read:asset\\fdata\\release\\enUS\\0xd4e2f726.fdata", "--disable-modloader")
        self.assertEqual(out[0]["head"], "stock english text, long enough")
        self.assertIn("file mods: off (--disable-modloader)", log)
        g2 = self.game(mods=False)
        out, log, status = self.run_game(g2, "read:asset\\fdata\\release\\enUS\\0xd4e2f726.fdata")
        self.assertEqual(out[0]["head"], "stock english text, long enough")
        self.assertIsNone(status)
        self.assertNotIn("file mods", log)

    def test_a_mods_archive_copy_that_is_not_an_archive_is_served_whole_and_bad_entries_are_reported(self):
        g = self.game()
        self.put(g, "aot3mods\\files\\Mod E\\filemod.ini", "[ArcEntries]\n0x0000000000000777 = entries\\missing.bin\n")
        self.put(g, "aot3mods\\files\\Mod F\\asset\\archive\\data0.arc", struct.pack("<I", fmods.MAGIC) + b"broken table")
        self.order(g, "Mod E : 1\nMod F : 1\n")
        out, log, status = self.run_game(g, "read:asset\\archive\\data0.arc")
        self.assertEqual(out[0]["size"], 4 + len(b"broken table"))               # served whole, the player sees the mod's choice
        self.assertIn("is served whole (the mod's archive could not be read as an archive)", log)
        mods = {m["name"]: m for m in status["mods"]}
        self.assertEqual(mods["Mod E"]["state"], "failed")
        self.assertIn("missing", mods["Mod E"]["note"])
        self.assertTrue(any("served whole" in n for n in status["notes"]))

    # ---------------------------------------------------------------- 3. the window plans the same
    def test_the_window_plan_matches_the_loader(self):
        g = self.game()
        out, log, status = self.run_game(g)
        p = fmods.plan(Paths(game=g, mods=os.path.join(g, "aot3mods", "mods"), home=os.path.join(g, "aot3mods")))
        keep = ("path", "mod", "kind", "source", "entries")
        self.assertEqual([{k: o[k] for k in keep} for o in p["overrides"]], [{k: o[k] for k in keep} for o in status["overrides"]])
        self.assertEqual(p["archives"], status["archives"])
        self.assertEqual(p["conflicts"], status["conflicts"])
        self.assertEqual([(m["name"], m["on"], m["position"], m["state"], m["files"]) for m in p["mods"]],
                         [(m["name"], m["on"], m["position"], m["state"], m["files"]) for m in status["mods"]])

    # ---------------------------------------------------------------- 4. the real files
    @unittest.skipUnless(os.path.isfile(os.path.join(REAL_GAME, "asset", "archive", "data1.arc")) and os.path.isdir(ANIME)
                         and os.path.isfile(REAL_EXE), "the real game archives, Anime Names or fullgame\\AOT3.exe are missing")
    def test_anime_names_on_copies_of_the_real_archives(self):
        try:
            from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        except ImportError:
            self.skipTest("cryptography is not installed")
        with open(REAL_EXE, "rb") as f:
            exe = f.read()
        raw = exe[0x3F2B7B4:0x3F2B7B4 + 32]
        key = b"".join(raw[i:i + 4][::-1] for i in range(0, 32, 4))
        iv, tail = exe[0x362EA60:0x362EA70], exe[0x362E710:0x362E710 + 304]
        self.assertEqual(key.hex()[:8], "67ab42c1")

        def dec(data):
            n = len(data) // 16 * 16
            out = bytearray()
            last = iv
            if n:
                d = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
                out += d.update(data[:n]) + d.finalize()
                last = data[n - 16:n]
            prev = last[0]
            for j, c in enumerate(data[n:]):
                out.append(c ^ tail[(prev % 19) * 16 + j] ^ last[j])
                prev = c
            return bytes(out)

        g = tempfile.mkdtemp(prefix="real ", dir=self.tmp)
        shutil.copy2(self.fake, os.path.join(g, "AOT3.exe"))
        shutil.copy2(LOADER, os.path.join(g, "dinput8.dll"))
        os.makedirs(os.path.join(g, "asset", "archive"))
        for n in ("data1.arc", "data4.arc"):
            shutil.copy2(os.path.join(REAL_GAME, "asset", "archive", n), os.path.join(g, "asset", "archive", n))
        shutil.copytree(os.path.join(ANIME, "asset"), os.path.join(g, "aot3mods", "files", "Anime Names", "asset"))
        before = tree_hashes(os.path.join(g, "asset"))
        cam, eren = 0xc0fd57c61e9f3ec0, 0x72855969ba5493af          # data4 entry 6 (camera settings), a data1 table with names
        want = "mount:nocase:%016x,%016x" % (cam, eren)
        out, log, status = self.run_game(g, want)
        e = out[0]["entries"]
        cam_text = dec(bytes.fromhex(e["%016x" % cam]["hex"]))
        eren_text = dec(bytes.fromhex(e["%016x" % eren]["hex"]))
        self.assertIn(b"Camera Tilt (ODM)", cam_text)
        self.assertNotIn(b"(VME)", cam_text)
        self.assertIn(b"Jaeger", eren_text)
        self.assertEqual(e["%016x" % cam]["arc"], "~ml_001_anime_names_data4.arc")
        self.assertEqual(e["%016x" % eren]["arc"], "~ml_002_anime_names_z_animenames.arc")
        arcs = {o["path"]: o["entries"] for o in status["overrides"] if o["kind"] == "archive"}
        self.assertEqual(arcs["asset\\archive\\~ml_001_anime_names_data4.arc"], 2 + 5)     # Anime Names changed 2 entries, game version 1.04 changed 5 others (its copy is older)
        self.assertEqual(arcs["asset\\archive\\~ml_002_anime_names_z_animenames.arc"], 424)
        self.assertEqual(before, tree_hashes(os.path.join(g, "asset")), "a game file changed")
        self.order(g, "Anime Names : 0\n")
        out, log, status = self.run_game(g, want)
        e = out[0]["entries"]
        self.assertIn(b"Camera Tilt (VME)", dec(bytes.fromhex(e["%016x" % cam]["hex"])))
        self.assertIn(b"Yeager", dec(bytes.fromhex(e["%016x" % eren]["hex"])))
        self.assertEqual(e["%016x" % cam]["arc"], "data4.arc")


# ---------------------------------------------------------------- PatchproxyReal
# Proof on the real files, with no game: Stutter Reduction 1.0's own dinput8.dll (Nexus mod 17) is loaded the way Mod Loader loads it,
# then its gate and its patch are called by the same code the loader uses (src\patchproxy.h) on a COPY of fullgame\AOT3.exe that is mapped
# into the test program as a copy on write image. The copy on disk is never written and the installed game is never touched.
MAIN = os.environ.get("AOT3_DEV") or ROOT         # the folder with the big files that git does not hold
DLL_SHA = "907eed43c0eaceca8f4af4346897587c5a98783a0c0315f23baee10b14cabc42"
EXE_SHA_PREFIX = "7025ed92"


def find(*parts):
    for base in (ROOT, MAIN):
        p = os.path.join(base, *parts)
        if os.path.isfile(p):
            return p
    return None


DLL = find("downloads", "nexus-17-2026-12-11", "x", "dinput8.dll")
DLL11 = find("downloads", "nexus-17-1.1-500", "x", "dinput8.dll")      # Stutter Reduction 1.1 of 23 Dec 2026
EXE104 = find("fullgame", "AOT3.exe")                                # game version 1.04 of 22 Dec 2026
EXE = find("fullgame", "AOT3-1.02-7025ed92.exe")      # Stutter Reduction 1.0 patches the 7 Dec build only
# what Stutter Reduction changes, from its disassembly (analysis\compat-nexus-9-and-17.md): rva, bytes before, bytes after (hex)
SPOT1 = (0xb6b98d, "488d05cc120000")                       # lea rax,[rip+x], becomes mov rax,[rip+y] (48 8b 05, a new rel32)
SPOT2 = (0x34c283b, "08", "10")                            # model loading slots 8 to 16
SPOT3_BEFORE = "70000000", "a0000000", "20010000", "80010000"      # four dwords at +0x14 +0x2c +0x44 +0x5c of the table at 0x363af10
SPOT3_AFTER = "80000000", "b0000000", "30010000", "90010000"
TABLE = 0x363af10


@unittest.skipUnless(DLL and EXE, "the Stutter Reduction file or fullgame\\AOT3.exe is not here (developer machine only)")
@needs_studio
class RealStutterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(DLL, "rb") as f:
            assert hashlib.sha256(f.read()).hexdigest() == DLL_SHA, "this is not Stutter Reduction 1.0 (sha256 differs)"
        cls.tmp = scratch(cls)
        cls.tool, = make(cls.tmp, SRC, ("test_patchproxy_real.exe", "test_patchproxy_real.cpp", "/MT", "kernel32.lib"))
        cls.exe = os.path.join(cls.tmp, "AOT3.exe")        # the copy, the installed game is never read here
        shutil.copy2(EXE, cls.exe)
        h = hashlib.sha256()
        with open(cls.exe, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 22), b""):
                h.update(chunk)
        assert h.hexdigest().startswith(EXE_SHA_PREFIX), "fullgame\\AOT3.exe is not the stock build the mod was written for"

    def apply(self):
        p = run_hidden([self.tool, DLL, self.exe])
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        facts = {}
        for line in p.stdout.splitlines():
            parts = line.split()
            if parts[0] == "bytes":
                facts[(parts[1], int(parts[2], 16))] = parts[3]
            else:
                facts[parts[0]] = " ".join(parts[1:])
        return facts

    def test_version_1_1_patches_game_version_1_04_and_refuses_1_02(self):
        if not (DLL11 and EXE104):
            self.skipTest("Stutter Reduction 1.1 or the 1.04 exe is not here")
        new = os.path.join(self.tmp, "AOT3-104.exe")
        shutil.copy2(EXE104, new)
        out = {}
        for name, dll, exe in (("1.1 on 1.04", DLL11, new), ("1.1 on 1.02", DLL11, self.exe), ("1.0 on 1.04", DLL, new), ("1.0 on 1.02", DLL, self.exe)):
            p = run_hidden([self.tool, dll, exe])
            self.assertEqual(p.returncode, 0, name + p.stdout[-800:] + p.stderr)
            out[name] = (next(x for x in p.stdout.splitlines() if x.startswith("outcome ")), [x.split()[1:] for x in p.stdout.splitlines() if x.startswith("changed ")])
        self.assertEqual({k: v[0] for k, v in out.items()}, {"1.1 on 1.04": "outcome patched patch", "1.1 on 1.02": "outcome refused gate",
                                                             "1.0 on 1.04": "outcome refused gate", "1.0 on 1.02": "outcome patched patch"})
        self.assertEqual(out["1.1 on 1.02"][1] + out["1.0 on 1.04"][1], [], "a refused file changes nothing")
        # the same six spots with the same new values, each at its place in the other build (the first one is an address, its bytes differ)
        a, b = out["1.0 on 1.02"][1], out["1.1 on 1.04"][1]
        self.assertEqual([x[1:] for x in a[1:] if len(x[1]) == 2], [x[1:] for x in b[1:] if len(x[1]) == 2], (a, b))

    def patch_byte(self, rva, value):
        """Change one byte of the COPY on disk (rva 0x34c283b is in .text, which sits at file offset rva minus a fixed delta)."""
        import struct
        with open(self.exe, "r+b") as f:
            d = f.read(0x1000)
            pe = struct.unpack_from("<I", d, 0x3C)[0]
            nsec = struct.unpack_from("<H", d, pe + 6)[0]
            opt = struct.unpack_from("<H", d, pe + 20)[0]
            for i in range(nsec):
                vsize, va, raw, ptr = struct.unpack_from("<IIII", d, pe + 24 + opt + i * 40 + 8)
                if va <= rva < va + max(vsize, raw):
                    f.seek(ptr + rva - va)
                    old = f.read(1)
                    f.seek(ptr + rva - va)
                    f.write(bytes([value]))
                    return old[0]
        raise AssertionError("rva not in a section")

    def test_the_file_is_known_to_the_table_and_its_loading_changes_nothing(self):
        facts = self.apply()
        self.assertEqual(facts["table"], "stutter-reduction")
        for rva in (SPOT1[0], SPOT2[0], TABLE):
            self.assertEqual(facts[("before", rva)], facts[("afterload", rva)], "LoadLibrary alone patches nothing (lpReserved is NULL)")

    def test_gate_and_patch_apply_the_three_changes_to_the_stock_exe_copy(self):
        facts = self.apply()
        self.assertEqual(facts["outcome"], "patched patch")
        self.assertEqual(facts[("before", SPOT1[0])], SPOT1[1])
        self.assertEqual(facts[("before", SPOT2[0])], SPOT2[1])
        after1 = facts[("after", SPOT1[0])]
        self.assertTrue(after1.startswith("488b05"), after1)             # mov rax,[rip+rel32]
        self.assertNotEqual(after1[6:], SPOT1[1][6:], "the rel32 now points at the cell the mod allocated")
        self.assertEqual(facts[("after", SPOT2[0])], SPOT2[2])
        before3, after3 = facts[("before", TABLE)], facts[("after", TABLE)]
        for off, b, a in zip((0x14, 0x2c, 0x44, 0x5c), SPOT3_BEFORE, SPOT3_AFTER):
            self.assertEqual(before3[off * 2:off * 2 + 8], b, hex(off))
            self.assertEqual(after3[off * 2:off * 2 + 8], a, hex(off))
        # everything else in the printed table is unchanged
        keep = [i for i in range(0x60) if not any(o <= i < o + 4 for o in (0x14, 0x2c, 0x44, 0x5c))]
        self.assertTrue(all(before3[i * 2:i * 2 + 2] == after3[i * 2:i * 2 + 2] for i in keep))

    def test_a_game_file_that_is_not_the_stock_build_is_refused_and_nothing_changes(self):
        old = self.patch_byte(SPOT2[0], 0x10)         # as if another mod (or the patch itself) had already changed the slot count
        try:
            facts = self.apply()
        finally:
            self.patch_byte(SPOT2[0], old)
        self.assertEqual(facts["outcome"], "refused gate")
        for rva in (SPOT1[0], SPOT2[0], TABLE):
            self.assertEqual(facts[("before", rva)], facts[("after", rva)], hex(rva))
        self.assertEqual(facts[("after", SPOT2[0])], "10")
