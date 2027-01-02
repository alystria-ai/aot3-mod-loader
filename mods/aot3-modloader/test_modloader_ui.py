"""Tests for the Mod Loader window (modloader_ui.py and its mlui_*.py data layer), with no game.

Every tab's data layer: ModLoader-settings.ini read and write, the console's log reading and filters, the plugin and part rows,
load_order.txt and mods.txt changes, the Live View tree, paths and search, raw memory reads (of this test's own process), watches,
every dumper, the keybinds, the HTTP control server, a window that is built but never shown, and the part quitting through the
supervisor's quit wrapper. Temp folders and free ports only. Nothing starts the game or touches its folder, the saves or the
data folder.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aot3_testguard import away_only, here  # noqa: E402  first, it keeps the tests off the live data folder
import aot3_testhttp as testhttp  # noqa: E402
import csv
import ctypes
import json
import queue
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import tkinter
import types
import unittest
import urllib.error
import urllib.request
import zipfile
from ctypes import wintypes
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
MODS = os.path.dirname(HERE)
sys.path.insert(0, HERE)


def keep_scaling(case, kw):
    """An App built with dpi (a picture at another Windows scaling) sets Tk's scaling, and Tk keeps that for every later window of the
    process (it belongs to the screen, not to the window). The test puts it back when it ends, so a later test gets its own scaling."""
    if kw.get("dpi"):
        probe = tkinter.Tk()
        probe.withdraw()
        before = probe.tk.call("tk", "scaling")
        probe.destroy()

        def restore():
            back = tkinter.Tk()
            back.withdraw()
            back.tk.call("tk", "scaling", before)
            back.destroy()
        case.addCleanup(restore)

import modloader_ui as ui  # noqa: E402
import modloader_ui_dev as _ui_dev  # noqa: E402
_ui_dev.install(ui)         # the developers' hooks (--test, Tk scaling for pictures), no download has this file
import mlui_console as con  # noqa: E402
import mlui_dumpers as dmp  # noqa: E402
import mlui_keys as keys  # noqa: E402
import mlui_live as live  # noqa: E402
import mlui_mods as mods  # noqa: E402
import mlui_settings as cfg  # noqa: E402
import mlui_win as win  # noqa: E402
from mlui_paths import Paths  # noqa: E402

NO_WINDOW = 0x08000000
EM, EN = chr(0x2014), chr(0x2013)
LOADER = os.path.join(HERE, "dinput8.dll")

STATE = {
    "version": "0.1.0", "game": True, "time": 1.0,
    "screen": {"screen": "gameplay", "objective": "Talk with Commander Pixis"},
    "player": {"pos": [224.99, 190.25, 1129.28], "facing_deg": 90.0},
    "camera": {"yaw_deg": 298.0, "pitch_deg": -12.5, "dist_m": 3.4, "copies": 200, "live": True, "age_s": 0.1},
    "characters": [
        {"unit": "0x1ea1623a840", "name": "Pixis", "dist_m": 2.0, "dy_m": 0.0, "bearing_deg": 52.7, "pos": [226.18, 190.25, 1130.85],
         "facing_deg": -102.0, "person": True, "stature_m": None},
        {"unit": "0x1ea1623a240", "name": "Mikasa", "dist_m": 3.7, "dy_m": 0.0, "bearing_deg": -51.6, "pos": [227.26, 190.25, 1126.41],
         "facing_deg": -106.0, "person": True, "stature_m": None},
        {"unit": "0x1ea16239c40", "name": None, "dist_m": 4.7, "dy_m": 0.0, "bearing_deg": -67.4, "pos": [226.78, 190.25, 1124.98],
         "facing_deg": -27.0, "person": None, "stature_m": None}],
    "mission_id": 2030, "mission": {"id": 2030, "task": "Talk with Commander Pixis", "quest": "Report on Eren's transformation",
                                    "chapter": "Chapter 1", "stage": "trost"},
    "time_of_day": {"hours": 18.0, "phase": "evening"}, "play_time_s": 9007.3,
    "game_bonds": {"Eren": {"points": 80, "level": 2}, "Jean": {"points": 140, "level": 3}},
}


def read_text(path, encoding="utf-8"):
    with open(path, encoding=encoding) as f:
        return f.read()


def zip_names(path):
    with zipfile.ZipFile(path) as z:
        return z.namelist()


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def human_text_ok(test, text, where=""):
    for bad in (EM, EN, "--", ";"):
        test.assertNotIn(bad, text, "%s: %r has %r" % (where, text, bad))


class BlankPage:
    """Stands in for a tab a test does not look at."""
    def __init__(self, app):
        self.frame = tkinter.Frame(app.content)

    def __getattr__(self, name):
        return lambda *a, **kw: None


def texts_of(widget):
    """Every text in the widget and what is in it."""
    try:
        out = [str(widget.cget("text"))]
    except tkinter.TclError:              # not every widget has one
        out = []
    for child in widget.winfo_children():
        out += texts_of(child)
    return out


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="modloader ui test ")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.game = os.path.join(self.tmp, "game")
        self.mods = os.path.join(self.tmp, "aot3mods", "mods")
        os.makedirs(os.path.join(self.game, "plugins"))
        os.makedirs(os.path.join(self.mods, "aot3-launcher", "logs"))
        self.paths = Paths(game=self.game, mods=self.mods, home=os.path.join(self.tmp, "home"))

    def put(self, rel, data, base=None):
        path = os.path.join(base or self.game, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        mode = "wb" if isinstance(data, bytes) else "w"
        with open(path, mode, **({} if isinstance(data, bytes) else {"encoding": "utf-8"})) as f:
            f.write(data)
        return path

    def make_app(self, geometry=None, pages=None, up_ports=(), game_pid=None, **kw):
        """The window, built hidden with the demo services. geometry: what an earlier run saved. pages: the titles of the tabs the test needs,
        the others stay empty (all tabs together are 1,000 parts and most of the time of these tests). None builds them all."""
        self.demo = os.path.join(self.tmp, "demo")
        self.put("demo.json", json.dumps({"state": STATE, "actions": [], "up_ports": list(up_ports), "game_pid": game_pid}), self.demo)
        if geometry:
            self.put("ui_state.json", json.dumps({"geometry": geometry}), self.paths.ui)
        keep_scaling(self, kw)
        tabs = [p if pages is None or p.title in pages else type("Blank" + p.__name__, (BlankPage,), {"title": p.title, "advanced": p.advanced})
                for p in ui.PAGES]
        with mock.patch.object(ui, "PAGES", tabs):
            app = ui.App(self.paths, ui.DemoServices(self.paths, self.demo), test=True, **kw)
        self.addCleanup(app.root.destroy)
        self.addCleanup(app.stop.set)
        return app


# ---------------------------------------------------------------- settings
class SettingsTests(Tmp):
    def test_defaults_without_any_file(self):
        values, sources = cfg.load(self.paths)
        self.assertEqual(values[("Plugins", "DelayMs")], 3000)
        self.assertTrue(values[("CrashDump", "EnableDumping")])
        self.assertEqual(values[("GUI", "ToggleKey")], "F3")
        self.assertEqual(set(sources.values()), {"default"})

    def test_save_writes_every_group_with_help_and_reads_back_the_same(self):
        values = cfg.defaults()
        values[("Plugins", "DelayMs")] = 2500
        values[("GUI", "FontScale")] = 1.25
        values[("Dumpers", "Format")] = "csv"
        written = cfg.save(self.paths, values)
        self.assertEqual(written, [self.paths.settings_ini])          # no aot3hook.ini just for a default
        text = read_text(self.paths.settings_ini, "utf-8")
        for g in cfg.GROUPS:
            if g.file == cfg.MAIN:
                self.assertIn("[%s]" % g.name, text)
        self.assertIn("DelayMs = 2500", text)
        self.assertIn("; [native] How long after the game starts", text)
        again, _ = cfg.load(self.paths)
        self.assertEqual(again, values)
        self.put("ModLoader-settings.ini", text.replace("ToggleKey = F3", "ToggleKey = Ctrl+F10"))
        self.assertEqual(cfg.load(self.paths)[0], values)             # the key of older versions was written by every save

    def test_a_rewrite_keeps_comments_unknown_keys_and_inline_comments(self):
        self.put("ModLoader-settings.ini", "; my own note\n[Plugins]\nDelayMs=100 ; fast please\nMyKey=7\n\n[Other]\nx=1\n")
        values, _ = cfg.load(self.paths)
        values[("Plugins", "DelayMs")] = 900
        cfg.save(self.paths, values)
        text = read_text(self.paths.settings_ini, "utf-8")
        self.assertTrue(text.startswith("; my own note"))
        self.assertIn("DelayMs = 900 ; fast please", text)
        self.assertIn("MyKey=7", text)
        self.assertIn("[Other]\nx=1", text)
        self.assertIn("LoadAsi = 1", text)
        self.assertLess(text.index("LoadAsi"), text.index("[Other]"))           # added inside its own section

    def test_the_hooks_group_goes_to_aot3hook_ini_and_keeps_its_other_keys(self):
        self.put("aot3hook.ini", "[hook]\nlips=1\n")
        values = cfg.defaults()
        values[("Hooks", "BackgroundPlay")] = False
        cfg.save(self.paths, values)
        text = read_text(self.paths.hook_ini, "utf-8")
        self.assertIn("lips=1", text)
        self.assertIn("background = 0", text)
        self.assertNotIn("[Hooks]", read_text(self.paths.settings_ini, "utf-8"))
        self.assertFalse(cfg.load(self.paths)[0][("Hooks", "BackgroundPlay")])

    def test_parse_refuses_bad_values_with_a_plain_sentence(self):
        s = cfg.BY_KEY[("Plugins", "DelayMs")]
        self.assertEqual(cfg.parse(s, "3000 ; c")[0], 3000)
        v, err = cfg.parse(s, "70000")
        self.assertIsNone(v)
        self.assertIn("from 0 to 60000", err)
        self.assertEqual(cfg.parse(cfg.BY_KEY[("General", "EnablePlugins")], "true")[0], True)
        self.assertIsNotNone(cfg.parse(cfg.BY_KEY[("GUI", "ToggleKey")], "Ctrl+")[1])
        self.assertEqual(cfg.parse(cfg.BY_KEY[("GUI", "Theme")], "Light")[0], "light")
        with self.assertRaises(ValueError):
            cfg.save(self.paths, {("Plugins", "DelayMs"): -5})

    def test_the_native_keys_are_the_ones_dinput8_reads(self):
        with open(os.path.join(HERE, "src", "aot3_modloader.cpp"), encoding="utf-8") as f:
            cpp = f.read()
        with open(os.path.join(HERE, "src", "filemods_win.h"), encoding="utf-8") as f:
            cpp += f.read()                 # [FileMods] Enable is read by the file mods part of the loader
        native = [(g.name, s.key) for g in cfg.GROUPS if g.file == cfg.MAIN for s in g.settings if s.native]
        self.assertEqual(len(native), 6)
        for section, key in native:
            self.assertIn('L"%s", L"%s"' % (section, key), cpp)
        self.assertIn('L"ModLoader-settings.ini"', cpp)


# ---------------------------------------------------------------- console
class ConsoleTests(Tmp):
    def test_levels_from_the_words_of_a_line(self):
        self.assertEqual(con.level_of("plugin failed to load: x.dll, error 126"), "error")
        self.assertEqual(con.level_of("plugins done: 5 loaded, 0 failed"), "info")
        self.assertEqual(con.level_of("WARNING objective text unsteady"), "warning")
        self.assertEqual(con.level_of("not loaded: plugins\\c.dll (not-a-dll)"), "warning")
        self.assertEqual(con.level_of("Traceback (most recent call last):"), "error")
        self.assertEqual(con.level_of("[debug] poll took 3 ms"), "debug")
        self.assertEqual(con.level_of("supervisor up pid 1"), "info")
        for fine in ("crash dumps on (small), written to aot3mods\\crashdumps", "Poll failed with 0x8007001e while the game is in the background, answered ok",
                     "not loaded: plugins\\aot3_hook.dll (early), switched off in load_order.txt", "exchange with Levi: brain 900 ms, refused False, group talk False"):
            self.assertEqual(con.level_of(fine), "info", fine)

    def test_time_is_split_off_in_the_three_formats_of_our_logs(self):
        self.assertEqual(con.split_time("12:01:02.345 AOT3 Mod Loader v1 loaded"), ("12:01:02", "AOT3 Mod Loader v1 loaded"))
        self.assertEqual(con.split_time("2026-12-10 12:01:02 events started"), ("12:01:02", "events started"))
        self.assertEqual(con.split_time("no time here"), ("", "no time here"))

    def test_a_source_reads_only_new_whole_lines_and_survives_a_rotation(self):
        path = self.put("a.log", "x" * 50 + "\nold line\n")
        s = con.Source("a", "A", path)
        self.assertEqual(s.read_new(20), ["old line"])          # the history start lands in the x line, which is dropped
        with open(path, "a", encoding="utf-8") as f:
            f.write("new one\npartial")
        self.assertEqual(s.read_new(20), ["new one"])
        with open(path, "a", encoding="utf-8") as f:
            f.write(" done\n")
        self.assertEqual(s.read_new(20), ["partial done"])
        self.put("a.log", "after rotation\n")
        self.assertEqual(s.read_new(20), ["after rotation"])
        self.assertEqual(con.Source("b", "B", os.path.join(self.tmp, "none.log")).read_new(10), [])

    def test_history_keeps_a_whole_line_that_starts_exactly_at_the_cutoff(self):
        path = self.put("a.log", b"discard\nkeep\n")
        source = con.Source("a", "A", path)
        self.assertEqual(source.read_new(len(b"keep\n")), ["keep"])

    def test_discover_poll_filter_and_clear(self):
        self.put("aot3_modloader.log", "10:00:01.000 AOT3 Mod Loader v1 loaded\n10:00:04.000 plugin failed to load: x.dll\n")
        self.put("supervisor.log", "2026-12-10 10:00:02 supervisor up\n", self.paths.logs)
        self.put("events.log", "2026-12-10 10:00:03 WARNING slow\n", self.paths.logs)
        sources = con.discover(self.paths)
        keys_ = [s.key for s in sources]
        self.assertEqual(keys_[:4], ["loader", "hook", "aiplugin", "launcher"])
        self.assertIn("supervisor", keys_)
        self.assertIn("events", keys_)
        c = con.Console(sources, max_lines=100, history_kb=4)
        new = c.poll()
        self.assertEqual([l.when for l in new], ["10:00:01", "10:00:02", "10:00:03", "10:00:04"])
        self.assertEqual(con.counts(c.lines), {"debug": 0, "info": 2, "warning": 1, "error": 1})
        self.assertEqual(len(con.visible(c.lines, levels={"error"})), 1)
        self.assertEqual([l.source for l in con.visible(c.lines, sources={"events"})], ["events"])
        self.assertEqual(len(con.visible(c.lines, query="SUPERVISOR")), 1)
        self.assertEqual(len(con.visible(c.lines, query=r"v\d loaded", regex=True)), 1)
        self.assertEqual(len(con.visible(c.lines, query="[bad", regex=True)), 0)          # a bad regex is plain text
        self.assertIn("[loader]", new[0].plain())
        c.clear()
        self.assertEqual(len(c.lines), 0)
        self.assertEqual(c.poll(), [])

    def test_the_window_log_is_cut_back(self):
        log = con.UiLog(os.path.join(self.tmp, "ui", "modloader_ui.log"))
        log.write("hello")
        log.write("hidden", debug=True)
        text = read_text(log.path, "utf-8")
        self.assertIn("hello", text)
        self.assertNotIn("hidden", text)


# ---------------------------------------------------------------- mods
class ModsTests(Tmp):
    @here
    def test_pe_exports_and_kinds_from_the_built_loader(self):
        names = mods.file_exports(LOADER)
        for n in ("DirectInput8Create", "AOT3Loader_Version", "AOT3Loader_PluginState"):
            self.assertIn(n, names)
        self.assertEqual(mods.classify(LOADER), "loader-copy")
        self.assertIsNone(mods.pe_exports(b"not a dll"))
        self.assertEqual(mods.classify(self.put("junk.dll", b"MZ junk")), "not-a-dll")
        hook = os.path.join(MODS, "aot3-hook", "aot3_hook.dll")
        if os.path.exists(hook):
            self.assertEqual(mods.classify(hook), "early")

    def test_the_order_rules_are_the_loaders(self):
        groups = [["plugins\\b.dll", "plugins\\A.dll", "plugins\\f_off.dll"], ["z.asi"], ["scripts\\s.asi"], []]
        rules = mods.parse_order("# note\ns.asi\n-f_off.dll\nnot_there.dll\n")
        self.assertEqual(mods.order(groups, rules), [("scripts\\s.asi", False), ("plugins\\A.dll", False), ("plugins\\b.dll", False),
                                                     ("plugins\\f_off.dll", True), ("z.asi", False)])

    def make_plugins(self):
        for name in ("aot3_hook.dll", "aot3_launcher.dll", "camera.dll"):
            shutil.copy2(LOADER, os.path.join(self.game, "plugins", name))
        self.put("scripts\\x.asi", b"MZ")
        self.put("aot3_modloader.status.json", json.dumps({"phase": "done", "plugins": [
            {"file": "plugins\\aot3_hook.dll", "kind": "early", "state": "loaded", "error": 0, "init": True, "note": ""},
            {"file": "plugins\\camera.dll", "kind": "plugin", "state": "failed", "error": 126, "init": False, "note": ""},
            {"file": "plugins\\gone.dll", "kind": "plugin", "state": "loaded", "error": 0, "init": True, "note": ""}]}))

    @here
    def test_plugin_rows_merge_the_last_status_with_the_files_now(self):
        self.make_plugins()
        rows = {r["name"]: r for r in mods.plugin_rows(self.paths)}
        self.assertEqual(rows["aot3_hook.dll"]["state"], "loaded")
        self.assertEqual(rows["camera.dll"]["state"], "failed")
        self.assertIn("A DLL it needs is missing", rows["camera.dll"]["reason"])
        self.assertEqual(rows["aot3_launcher.dll"]["state"], "new")
        self.assertEqual(rows["aot3_launcher.dll"]["kind"], "loader-copy")      # a copy of the loader, classified from its bytes
        self.assertEqual(rows["gone.dll"]["state"], "gone")
        self.assertEqual([r["position"] for r in mods.plugin_rows(self.paths)][:4], [1, 2, 3, 4])

    @here
    def test_switch_off_and_on_and_move_write_load_order_txt(self):
        self.make_plugins()
        mods.set_plugin_enabled(self.paths, "plugins\\camera.dll", False)
        text = read_text(self.paths.load_order, "utf-8")
        self.assertIn("-camera.dll", text)
        self.assertFalse({r["name"]: r for r in mods.plugin_rows(self.paths)}["camera.dll"]["enabled"])
        human_text_ok(self, "\n".join(l[1:] for l in text.splitlines() if l.startswith("#")), "load_order head")
        self.assertTrue(mods.move_plugin(self.paths, "plugins\\aot3_launcher.dll", -1))
        order = [r["name"] for r in mods.plugin_rows(self.paths) if r["position"]]
        self.assertLess(order.index("aot3_launcher.dll"), order.index("aot3_hook.dll"))
        self.assertFalse({r["name"]: r for r in mods.plugin_rows(self.paths)}["camera.dll"]["enabled"])   # still off
        self.assertFalse(mods.move_plugin(self.paths, "plugins\\aot3_launcher.dll", -1))                 # already first
        mods.set_plugin_enabled(self.paths, "plugins\\camera.dll", True)
        self.assertNotIn("-camera.dll", read_text(self.paths.load_order, "utf-8"))
        self.assertFalse(mods.move_plugin(self.paths, "plugins\\nothing.dll", 1))

    # ---- other mods' dinput8.dll files: folder, modes, rows (the same cases as src\test_loader.cpp, the loader decides)

    def test_mode_rules_are_the_loaders(self):
        text = "\ufeff; the player's choices\n[LoadMode]\nthaimod.dll = EARLY ; first\nplugins\\dinput8\\Foo\\dinput8.dll = late\nBar\\dinput8.dll=off\nbroken line\nnothing = maybe\n[Other]\nignored.dll = early\n"
        rules = mods.parse_modes(text)
        self.assertEqual([m for _, m in rules], ["early", "late", "off"])
        self.assertEqual(mods.mode_from_rules(rules, "plugins\\THAIMOD.dll"), "early")
        self.assertEqual(mods.mode_from_rules(rules, "plugins\\dinput8\\foo\\dinput8.dll"), "late")
        self.assertEqual(mods.mode_from_rules(rules, "plugins\\dinput8\\Other\\dinput8.dll"), "")
        self.assertEqual(mods.mode_from_rules(rules, "plugins\\ignored.dll"), "")
        self.assertEqual(mods.mode_from_rules(mods.parse_modes("[LoadMode]\nx.dll=early\nx.dll=late\n"), "plugins\\x.dll"), "late")
        self.assertEqual(mods.manifest_rel("plugins\\dinput8\\Foo\\dinput8.dll"), "plugins\\dinput8\\Foo\\dinput8.aot3.ini")
        self.assertEqual(mods.manifest_rel("plugins\\dinput8\\thai.mod\\noext"), "plugins\\dinput8\\thai.mod\\noext.aot3.ini")
        self.assertEqual(mods.mode_from_manifest("[AOT3Mod]\nName=Foo\nLoad = early\n"), "early")
        self.assertEqual(mods.mode_from_manifest("[aot3mod]\nload=late\n"), "late")
        self.assertEqual(mods.mode_from_manifest("[Other]\nLoad=early\n"), "")
        f = "plugins\\dinput8\\Foo\\dinput8.dll"
        self.assertEqual(mods.resolve_mode(f, True, "early", "early"), ("off", "load_order.txt", False))
        self.assertEqual(mods.resolve_mode(f, False, "late", "early"), ("late", "outside_mods.ini", False))
        self.assertEqual(mods.resolve_mode(f, False, "early", "late"), ("early", "outside_mods.ini", True))
        self.assertEqual(mods.resolve_mode(f, False, "", "early"), ("early", "manifest", True))
        self.assertEqual(mods.resolve_mode(f, False, "", ""), ("late", "default", False))
        self.assertEqual(mods.resolve_mode("PLUGINS\\DINPUT8\\x.dll", False, "", "")[0], "late")
        self.assertEqual(mods.resolve_mode("plugins\\dinput8.dll", False, "", ""), ("early", "default", False))
        self.assertEqual(mods.resolve_mode("bodysliders.asi", False, "", ""), ("early", "default", False))
        self.assertFalse(mods.in_dinput8_folder("plugins\\dinput8x\\a.dll"))

    def proxy_file(self, rel):
        # a file that exports DirectInput8Create and is not the loader: the loader's own bytes with the marker text changed
        data = read_bytes(LOADER).replace(b"AOT3 Mod Loader v", b"Other Mod Thing v").replace(b"AOT3 Hook v", b"OTHR Hook v")
        return self.put(rel, data)

    @here
    def test_outside_mod_rows_show_the_decision_and_the_last_start(self):
        self.proxy_file("plugins\\dinput8\\Foo\\dinput8.dll")
        self.proxy_file("plugins\\dinput8\\fixer.dll")
        self.proxy_file("plugins\\dinput8.dll")
        self.put("plugins\\dinput8\\fixer.aot3.ini", "[AOT3Mod]\nLoad=early\n")
        self.put("aot3_modloader.status.json", json.dumps({"phase": "done", "plugins": [
            {"file": "plugins\\dinput8\\fixer.dll", "kind": "dinput8-proxy", "state": "loaded", "error": 0, "init": False,
             "mode": "late", "mode_source": "default", "chained": False, "crashed": False, "note": ""}]}))
        rows = {r["rel"]: r for r in mods.plugin_rows(self.paths)}
        foo = rows["plugins\\dinput8\\Foo\\dinput8.dll"]
        self.assertTrue(foo["outside"])
        self.assertEqual((foo["mode"], foo["mode_source"], foo["chain"]), ("late", "default", False))
        self.assertIn("Late", foo["runs"])
        fx = rows["plugins\\dinput8\\fixer.dll"]
        self.assertEqual((fx["mode"], fx["mode_source"], fx["chain"]), ("early", "manifest", True))
        self.assertIn("chained", fx["runs"])
        self.assertIn("Late", fx["ran"])                                          # what the last start really did
        legacy = rows["plugins\\dinput8.dll"]
        self.assertEqual((legacy["mode"], legacy["chain"]), ("early", False))
        self.assertIn("not routed through it", legacy["runs"])
        self.assertFalse(rows["plugins\\dinput8.dll"]["crashed"])

    @here
    def test_choosing_early_or_late_writes_outside_mods_ini_and_keeps_the_rest(self):
        rel = "plugins\\dinput8\\Foo\\dinput8.dll"
        other = "plugins\\dinput8\\Bar\\dinput8.dll"
        self.proxy_file(rel)
        self.proxy_file(other)
        mods.set_outside_mode(self.paths, rel, "early")
        text = read_text(self.paths.outside_ini, "utf-8")
        self.assertIn("[LoadMode]", text)
        self.assertIn(rel + " = early", text)
        human_text_ok(self, "\n".join(l[1:] for l in text.splitlines() if l.startswith(";")), "outside_mods.ini head")
        mods.set_outside_mode(self.paths, other, "late")
        mods.set_outside_mode(self.paths, rel, "late")
        text = read_text(self.paths.outside_ini, "utf-8")
        self.assertEqual(text.count(rel), 1)
        self.assertIn(rel + " = late", text)
        self.assertIn(other + " = late", text)
        rows = {r["rel"]: r for r in mods.plugin_rows(self.paths)}
        self.assertEqual((rows[rel]["mode"], rows[rel]["mode_source"]), ("late", "outside_mods.ini"))
        # a hand written file with other sections and comments is kept, the line goes into [LoadMode]
        self.put("plugins\\outside_mods.ini", "; mine\n[LoadMode]\nbare.dll = early\n[Other]\nkeep = me\n")
        mods.set_outside_mode(self.paths, rel, "early")
        text = read_text(self.paths.outside_ini, "utf-8")
        self.assertLess(text.index(rel + " = early"), text.index("[Other]"))
        self.assertIn("; mine", text)
        self.assertIn("keep = me", text)
        self.assertIn("bare.dll = early", text)
        mods.set_outside_mode(self.paths, rel, "")                                  # back to the default
        self.assertNotIn(rel, read_text(self.paths.outside_ini, "utf-8"))
        with self.assertRaises(ValueError):
            mods.set_outside_mode(self.paths, rel, "sideways")

    @here
    def test_choosing_a_mode_switches_a_file_on_that_load_order_had_off(self):
        rel = "plugins\\dinput8\\Foo\\dinput8.dll"
        self.proxy_file(rel)
        mods.set_plugin_enabled(self.paths, rel, False)
        self.assertFalse({r["rel"]: r for r in mods.plugin_rows(self.paths)}[rel]["enabled"])
        self.assertEqual({r["rel"]: r for r in mods.plugin_rows(self.paths)}[rel]["mode"], "off")
        mods.set_outside_mode(self.paths, rel, "early")
        row = {r["rel"]: r for r in mods.plugin_rows(self.paths)}[rel]
        self.assertTrue(row["enabled"])
        self.assertEqual((row["mode"], row["chain"]), ("early", True))

    def test_part_rows_read_the_supervisor_and_mods_txt(self):
        for f in ("aot3-gamestate", "aot3-events", "aot3-modloader"):
            os.makedirs(os.path.join(self.mods, f))
            self.put("release.json", json.dumps({"name": "AOT3 " + f, "version": "0.1.0"}), os.path.join(self.mods, f))
        self.put("supervisor.json", json.dumps({"pid": 5, "children": {"gamestate": 11, "modloaderui": 13}, "stopped": ["events"],
                                                "off": []}), self.paths.logs)
        mods.set_part_enabled(self.paths, "modloaderui", False)
        rows = {r["name"]: r for r in mods.part_rows(self.paths, {8797: True, 8805: False})}
        self.assertEqual(set(rows), {"gamestate", "events", "modloaderui"})
        self.assertEqual(rows["gamestate"]["status"], "up")
        self.assertEqual(rows["gamestate"]["pid"], 11)
        self.assertEqual(rows["events"]["status"], "stopped")
        self.assertEqual(rows["modloaderui"]["status"], "down")
        self.assertFalse(rows["modloaderui"]["enabled"])
        self.assertEqual(rows["gamestate"]["mod"], "AOT3 aot3-gamestate")
        path = mods.ask(self.paths, "restart", "events")
        self.assertEqual(read_text(path, "utf-8"), "restart events\n")

    def test_a_new_mod_is_a_working_part_the_supervisor_accepts(self):
        folder = mods.create_mod(self.paths, "squad-notes", port=8911)
        doc = json.loads(read_text(os.path.join(folder, "parts.json"), encoding="utf-8"))
        self.assertEqual(doc["parts"][0], {"name": "squad-notes", "script": "squad_notes.py", "port": 8911})
        src = read_text(os.path.join(folder, "squad_notes.py"), "utf-8")
        compile(src, "squad_notes.py", "exec")
        import aot3_supervisor as sup
        old = sup.MODS
        try:
            sup.MODS = self.mods
            self.assertIn("squad-notes", sup.parts(py=sys.executable))
        finally:
            sup.MODS = old
        with self.assertRaises(ValueError):
            mods.create_mod(self.paths, "squad-notes")
        with self.assertRaises(ValueError):
            mods.create_mod(self.paths, "Bad Name")


# ---------------------------------------------------------------- live view and watches
class FakeMem:
    def __init__(self):
        self.base, self.root = 0x7FF600000000, 0x20000000
        self.data = {self.base + 0x3F67588: struct.pack("<Q", self.root), self.root + 0x2F3AC: struct.pack("<H", 2030),
                     self.root + 0x94850: struct.pack("<f", 18.5)}

    def modules(self):
        return {"aot3.exe": (self.base, 0x5000000)}

    def read(self, addr, n):
        for a, b in self.data.items():
            if a <= addr and addr + n <= a + len(b):
                return b[addr - a:addr - a + n]
        raise OSError("cannot read %d bytes at 0x%x" % (n, addr))


class LiveTests(unittest.TestCase):
    def test_a_proxy_set_for_windows_does_not_carry_the_calls_to_the_local_parts(self):
        """With a proxy of the PC (here through the environment, Windows' own proxy setting works the same through the registry)
        urlopen sends 127.0.0.1 through it: every part showed as down and no game data or hotkeys came."""
        from http.server import BaseHTTPRequestHandler

        class Local(BaseHTTPRequestHandler):
            def answer(self):
                body = json.dumps({"ok": True, "player": {}, "mods": []}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            do_GET = do_POST = answer

            def log_message(self, *a):
                pass
        srv = testhttp.serve(self, Local)
        port = srv.server_address[1]
        dead = {"http_proxy": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "no_proxy": "", "NO_PROXY": ""}
        with mock.patch.dict(os.environ, dead):
            self.assertTrue(ui.healthy(port))
            self.assertIsNone(live.fetch_state(port)[1])
            self.assertIsNone(keys.fetch_actions(port)[1])
            self.assertEqual(live.name_unit("0x1", "Rico", port), {"ok": True, "player": {}, "mods": []})
            self.assertEqual(keys.open_hotkeys_page(port), 200)

    def test_the_tree_has_sections_first_and_units_by_address(self):
        roots = live.build_tree(STATE)
        self.assertEqual([r.key for r in roots][:4], ["player", "camera", "characters", "mission"])
        chars = next(r for r in roots if r.key == "characters")
        self.assertEqual(chars.children[1].path, "characters[unit=0x1ea1623a240]")
        self.assertIn("Mikasa", chars.children[1].label)
        self.assertIn("characters[unit=0x1ea1623a240].dist_m", {n.path for n in live.walk(roots)})
        big = live.build_tree({"lines": list(range(25))}, per_group=10)
        self.assertEqual([g.label for g in big[0].children], ["[0 to 9]", "[10 to 19]", "[20 to 24]"])

    def test_search_by_text_regex_address_named_and_empty(self):
        roots = live.build_tree(STATE)
        self.assertIsNone(live.search(roots, ""))
        keep = live.search(roots, "mikasa")
        self.assertIn("characters", keep)
        self.assertIn("characters[unit=0x1ea1623a240].pos", keep)        # a matching unit shows all of itself
        self.assertNotIn("player", keep)
        keep = live.search(roots, "0x1ea1623a840")
        self.assertIn("characters[unit=0x1ea1623a840]", keep)
        keep = live.search(roots, r"^time_of_day\.\w+", regex=True)
        self.assertIn("time_of_day.phase", keep)
        keep = live.search(roots, "", named_only=True)
        self.assertNotIn("characters[unit=0x1ea16239c40].dist_m", keep)
        self.assertIn("characters[unit=0x1ea1623a840].dist_m", keep)
        keep = live.search(roots, "", hide_null=True)
        self.assertNotIn("characters[unit=0x1ea1623a840].stature_m", keep)
        self.assertEqual(live.show(3.70), "3.7")
        self.assertEqual(live.show([1.0, 2.5]), "[1, 2.5]")
        self.assertEqual(live.type_name([1, 2]), "list[2]")

    def test_address_expressions_with_modules_pointers_and_types(self):
        m = FakeMem()
        a = live.eval_address("[AOT3.exe+0x3F67588]+0x2F3AC", m)
        self.assertEqual(a, m.root + 0x2F3AC)
        self.assertEqual(live.read_typed(m, a, "u16"), 2030)
        self.assertEqual(live.read_typed(m, live.eval_address("[aot3.exe + 0x3f67588] + 0x94850", m), "f32"), 18.5)
        self.assertEqual(live.eval_address("0x10+16-2", m), 30)
        for bad in ("[AOT3.exe+0x10", "nosuch.dll+4", "+", ""):
            with self.assertRaises((ValueError, OSError)):
                live.eval_address(bad, m)

    @here
    def test_memory_reads_this_process_and_names_module_offsets(self):
        buf = ctypes.create_string_buffer(struct.pack("<IdH", 0xDEADBEEF, 2.5, 7) + b"hello\0")
        addr = ctypes.addressof(buf)
        with live.Memory(os.getpid()) as m:
            self.assertEqual(live.read_typed(m, addr, "u32"), 0xDEADBEEF)
            self.assertEqual(live.read_typed(m, addr + 4, "f64"), 2.5)
            self.assertEqual(live.read_typed(m, addr + 12, "u16"), 7)
            self.assertEqual(live.read_typed(m, addr + 14, "str"), "hello")
            exe = os.path.basename(sys.executable).lower()
            self.assertIn(exe, m.modules())
            base = m.modules()[exe][0]
            self.assertEqual(m.describe(base + 0x40), "%s+0x40" % exe)
            self.assertEqual(live.eval_address("%s+0x3c" % exe, m), base + 0x3C)
            with self.assertRaises(OSError):
                m.read(8, 4)
        self.assertIsNone(live.find_process("no such program here.exe"))

    def test_watches_count_changes_log_them_and_come_back(self):
        tmp = tempfile.mkdtemp(prefix="watches ")
        self.addCleanup(shutil.rmtree, tmp, True)
        ws = live.Watches(os.path.join(tmp, "logs"), os.path.join(tmp, "ui", "watches.json"))
        mik = ws.add(live.Watch("Mikasa", "state", "characters[unit=0x1ea1623a240].dist_m", log=True))
        ws.add(live.Watch("mission", "memory", "[AOT3.exe+0x3F67588]+0x2F3AC", "u16"))
        ws.add(live.Watch("Mikasa", "state", "player.facing_deg"))           # same name gets a number
        self.assertEqual([w.name for w in ws.items], ["Mikasa", "mission", "Mikasa (2)"])
        s = json.loads(json.dumps(STATE))
        self.assertEqual(ws.update(s, FakeMem(), now=100.0), [])
        s["characters"][1]["dist_m"] = 5.0
        changed = ws.update(s, FakeMem(), now=101.0)
        self.assertEqual([w.name for w in changed], ["Mikasa"])
        self.assertEqual((mik.prev, mik.value, mik.changes), (3.7, 5.0, 1))
        self.assertEqual(ws.get("mission").value, 2030)
        ws.update(s, None, now=102.0)
        self.assertEqual(ws.get("mission").error, "the game is not running")
        del s["characters"][1]
        ws.update(s, FakeMem(), now=103.0)
        self.assertEqual(mik.error, "not there now")
        logs = os.listdir(os.path.join(tmp, "logs"))
        self.assertEqual(len(logs), 1)
        rows = list(csv.reader(read_text(os.path.join(tmp, "logs", logs[0]), "utf-8").splitlines()))
        self.assertEqual(rows[0], ["time", "watch", "source", "old", "new"])
        self.assertEqual(rows[1][1:], ["Mikasa", "characters[unit=0x1ea1623a240].dist_m", "3.7", "5"])
        ws.save()
        back = live.Watches(store=ws.store)
        self.assertEqual(back.load(), 3)
        self.assertEqual(back.items[1].to_json(), {"name": "mission", "source": "memory", "expr": "[AOT3.exe+0x3F67588]+0x2F3AC",
                                                   "type": "u16", "enabled": True, "log": False})
        with self.assertRaises(ValueError):
            live.Watch("x", "memory", "0x10", "u128")
        with self.assertRaises(ValueError):
            live.Watch("x", "state", "a..b")


# ---------------------------------------------------------------- dumpers
class DumperTests(Tmp):
    def test_units_state_and_bonds_as_json_and_csv(self):
        out = os.path.join(self.tmp, "dumps")
        files = dmp.dump_units(STATE, out, "both", now=1e9)
        self.assertEqual([os.path.splitext(f)[1] for f in files], [".json", ".csv"])
        rows = list(csv.reader(read_text(files[1], "utf-8-sig").splitlines()))
        self.assertEqual(rows[0][:4], ["unit", "name", "person", "dist_m"])
        self.assertEqual(rows[2][:2], ["0x1ea1623a240", "Mikasa"])
        self.assertEqual(json.loads(read_text(files[0], encoding="utf-8"))["units"][0]["name"], "Pixis")
        again = dmp.dump_units(STATE, out, "csv", now=1e9)
        self.assertNotEqual(again[0], files[1])                    # the same second never overwrites
        self.assertEqual(json.loads(read_text(dmp.dump_state(STATE, out)[0], encoding="utf-8"))["mission_id"], 2030)
        b = dmp.dump_bonds(STATE, out, "csv")
        self.assertEqual(list(csv.reader(read_text(b[0], "utf-8-sig").splitlines()))[2], ["Jean", "140", "3"])

    def test_the_header_holds_the_plugin_api_and_the_save_root_offsets(self):
        path = dmp.write_header(os.path.join(MODS, "aot3-gamestate"), self.tmp)[0]
        text = read_text(path, "utf-8")
        for want in ("AOT3Plugin_Init(int loaderVersion)", "AOT3Plugin_EarlyLoad", "AOT3Plugin_DirectInputCreated",
                     "PFN_AOT3Loader_PluginState", "#define AOT3_ROOT_PTR_RVA", "0x3F67588", "AOT3_OFF_BONDS"):
            self.assertIn(want, text)

    @here
    def test_plugins_hotkeys_memory_bundle_recent_and_crash_dump_pruning(self):
        shutil.copy2(LOADER, os.path.join(self.game, "plugins", "x.dll"))
        p = dmp.dump_plugins(mods.plugin_rows(self.paths), mods.file_exports, self.tmp)[0]
        self.assertIn("export DirectInput8Create", read_text(p, "utf-8"))
        h = dmp.dump_hotkeys([{"mod": "modloader", "mod_title": "Mod Loader", "id": "toggle", "label": "Show", "kind": "press",
                               "key": "Ctrl+F10", "pad": "", "source": "default"}], self.tmp, "csv")[0]
        self.assertIn("Ctrl+F10", read_text(h, "utf-8-sig"))
        m = FakeMem()
        b, t = dmp.dump_memory(m, m.base + 0x3F67588, 8, self.tmp, "root")
        self.assertEqual(read_bytes(b), struct.pack("<Q", m.root))
        self.assertIn("root, 8 bytes at", read_text(t, "utf-8"))
        with self.assertRaises(ValueError):
            dmp.dump_memory(m, 0, 0, self.tmp)
        self.put("aot3_modloader.log", "loader log\n")
        self.put("gamestate.log", "gs\n", self.paths.logs)
        z = dmp.support_bundle(self.paths, self.tmp)[0]
        names = zip_names(z)
        self.assertIn("game/aot3_modloader.log", names)
        self.assertIn("logs/gamestate.log", names)
        self.assertIn("README.txt", names)
        self.assertGreaterEqual(len(dmp.recent(self.tmp, 3)), 3)
        crash = os.path.join(self.tmp, "crashdumps")
        for i in range(4):
            self.put("crash_2026_12_0%d_10_00_00.dmp" % (i + 1), b"MDMP", crash)
            os.utime(os.path.join(crash, "crash_2026_12_0%d_10_00_00.dmp" % (i + 1)), (1000 + i, 1000 + i))
        self.assertEqual(dmp.prune_crashdumps(crash, 2), ["crash_2026_12_02_10_00_00.dmp", "crash_2026_12_01_10_00_00.dmp"])
        self.assertEqual(dmp.size_text(2048), "2.0 KB")

# ---------------------------------------------------------------- keybinds
class KeyTests(unittest.TestCase):
    def test_bindings_parse(self):
        self.assertEqual(keys.parse_binding("Ctrl+F10"), (("Ctrl",), 0x79))
        self.assertEqual(keys.parse_binding("ctrl+shift+o"), (("Ctrl", "Shift"), ord("O")))
        self.assertIsNone(keys.parse_binding("Hyper+F10"))
        self.assertIsNone(keys.parse_binding(""))

    def test_aot3_hotkeys_accepts_the_declaration_file_with_its_default(self):
        with open(os.path.join(HERE, "hotkeys.json"), encoding="utf-8") as f:
            doc = json.load(f)
        for action in doc["actions"]:
            self.assertIn("ja", action["label_i18n"])
        sys.path.insert(0, os.path.join(MODS, "aot3-hotkeys"))
        import aot3_hotkeys as hk
        import hotkey_keys as hkk
        rules, problem = hkk.load_rules(os.path.join(MODS, "aot3-hotkeys", "game_keys.json"))
        self.assertFalse(problem)
        clean, errors, warns = hk.validate_decl(doc, rules, 8802)
        self.assertEqual(errors, [])
        self.assertEqual(clean["actions"][0]["default"], "F3")
        # the default does not clash with another mod's declared default
        taken = {r["key"] for r in keys.rows_from_files(MODS) if r["mod"] != keys.MOD_ID and r["key"]}
        self.assertNotIn("F3", taken)
        for a in doc["actions"]:
            human_text_ok(self, a["label"], a["id"])
            human_text_ok(self, a["help"].replace("Hot reload:", "Hot reload"), a["id"])

    def test_rows_from_the_hotkeys_listing_and_the_toggle_key(self):
        listing = {"mods": [{"mod": "modloader", "title": "Mod Loader", "actions": [
            {"id": "toggle", "label": "Show", "kind": "press", "key": {"binding": "Ctrl+F9", "default": "Ctrl+F10", "source": "you",
                                                                       "note": ""},
             "pad": {"binding": "Back+Y", "default": "", "source": "you", "note": ""}}]}]}
        rows = keys.rows_from_actions(listing)
        self.assertEqual(rows[0]["key"], "Ctrl+F9")
        self.assertEqual(rows[0]["pad"], "Back+Y")
        self.assertEqual(rows[0]["source"], "you")
        self.assertEqual(keys.toggle_binding(rows, "Ctrl+F10"), "Ctrl+F9")
        self.assertEqual(keys.toggle_binding([], "Ctrl+F10"), "Ctrl+F10")
        for k, what in keys.WINDOW_KEYS:
            human_text_ok(self, what, k)

    def test_the_fallback_key_watcher_never_calls_tk_and_asks_about_a_foreground_window_once(self):
        """The watcher runs on its own thread 25 times a second. A Tk call from there waits for the Tk loop, so it must use the
        handle drain keeps, and the game check (a process open) runs once per foreground window, not on every look."""
        stop = threading.Event()
        game_on, own = 0x7000, 0x5150
        # two presses in the game, then one that the window in front takes itself between two looks, still held when the game comes to the front
        looks = iter([(game_on, d) for d in (False, True, True, False, True, False)] + [(own, False), (game_on, True), (game_on, True)] + [(game_on, False)] * 9)
        now = [(game_on, False)]

        def tk_call():
            raise AssertionError("the key watcher called Tk from its own thread")

        def front():
            try:
                now[0] = next(looks)
            except StopIteration:
                stop.set()
            return now[0][0]
        fake = types.SimpleNamespace(stop=stop, hotkeys_up=False, setting=lambda g, k: "Ctrl+F10", hwnd=tk_call,
                                     _hwnd_seen=own, target_title="AOT3", q=queue.Queue())
        game = mock.Mock(return_value=True)
        with mock.patch.object(win, "foreground", side_effect=front), \
                mock.patch.object(win, "is_game_window", game), \
                mock.patch.object(win, "binding_down", side_effect=lambda b: now[0][1]), \
                mock.patch.object(stop, "wait", side_effect=lambda t: stop.is_set()):
            box = {}

            def run():
                try:
                    ui.App.key_watcher(fake)
                except Exception as exc:        # noqa: BLE001
                    box["error"] = exc
            t = threading.Thread(target=run)
            t.start()
            t.join(10)
        self.assertNotIn("error", box)
        self.assertEqual(game.call_count, 2)        # once each time the game came to the front
        self.assertEqual(fake.q.qsize(), 2, "one toggle per press")


# ---------------------------------------------------------------- the HTTP control server
class ServerTests(unittest.TestCase):
    def test_health_keys_and_refusals(self):

        class Stub:
            q = queue.Queue()
            visible = False
            key_there = threading.Event()
        port = free_port()
        srv = testhttp.serve(self, ui.make_server(Stub, port))
        base = "http://127.0.0.1:%d" % port
        doc = json.loads(urllib.request.urlopen(base + "/health", timeout=5).read())
        self.assertEqual((doc["ok"], doc["service"], doc["visible"]), (True, "modloader-ui", False))
        req = urllib.request.Request(base + "/key/toggle", data=b'{"event": "down"}', method="POST",
                                     headers={"Content-Type": "application/json"})
        self.assertEqual(urllib.request.urlopen(req, timeout=5).status, 200)
        self.assertEqual(Stub.q.get(timeout=2), ("key", "toggle"))
        self.assertTrue(Stub.key_there.is_set(), "the resting window is woken")
        for headers in ({"Origin": "http://evil.example"}, {"Host": "evil.example:%d" % port}):
            req = urllib.request.Request(base + "/key/toggle", data=b"{}", method="POST", headers=headers)
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(cm.exception.code, 403)
        self.assertTrue(Stub.q.empty())


# ---------------------------------------------------------------- the window, built but never shown
class WindowTests(Tmp):
    @here
    def test_every_tab_builds_and_works_without_ever_showing(self):
        shutil.copy2(LOADER, os.path.join(self.game, "plugins", "x.dll"))
        self.put("aot3_modloader.log", "10:00:01.000 AOT3 Mod Loader v1 loaded\n")
        app = self.make_app(up_ports=[8797], game_pid=1234)
        for title in app.pages:
            app.show_page(title)
            app.root.update()
        st, err = app.services.state()
        app.handle(("state", st, err))
        app.handle(("health", {8797: True, 8805: True}, 1234))
        app.handle(("actions", keys.rows_from_files(MODS), None))
        app.show_page("Game data")
        app.root.update()
        self.assertIn("characters[unit=0x1ea1623a240].dist_m", app.pages["Game data"].nodes)
        app.add_watch("characters[unit=0x1ea1623a240].dist_m")
        self.assertEqual(app.watches.items[-1].name, "dist_m")
        app.watches.update(app.state, app.services.memory())
        app.pages["Watches"].render()
        self.assertEqual(len(app.pages["Watches"].tree.get_children()), 1)
        out = app.dump("units")
        self.assertTrue(all(os.path.exists(p) for p in out))
        self.assertTrue(app.dump("memory", "[AOT3.exe+0x3F67588]+0x2F3AC", "2")[0].endswith(".bin"))
        with self.assertRaises(ValueError):
            app.dump("memory", "", "4")
        page = app.pages["Settings"]
        page.typed(("Plugins", "DelayMs"), "1500")
        self.assertTrue(page.save_btn.enabled)
        page.save()
        self.assertEqual(cfg.load(self.paths)[0][("Plugins", "DelayMs")], 1500)
        con_page = app.pages["Log"]
        app.show_page("Log")
        app.poll_console()
        con_page.q.set("")
        self.assertIn("lines from", con_page.foot.cget("text"))
        app.show_page("Mods")
        self.assertIn("p:plugins\\x.dll", app.pages["Mods"].rows)
        app.show_page("Keys")
        self.assertGreater(len(app.pages["Keys"].tree.get_children()), 3)
        app.show_howto()
        app.root.update()
        self.assertFalse(app.visible or app.root.winfo_ismapped() or win.user32.IsWindowVisible(app.hwnd()))
        self.assertNotEqual(win.foreground(), app.hwnd())

    @here
    def test_the_mods_tab_shows_file_mods_with_conflicts_and_its_switches_write_filemods_txt(self):
        import mlui_filemods as fmods
        self.put("asset\\fdata\\release\\x.fdata", "game")
        for name, text in (("Mod A", "a"), ("Mod B", "bb")):
            self.put("aot3mods\\files\\%s\\asset\\fdata\\release\\x.fdata" % name, text)
        self.put("aot3mods\\files\\Mod A\\filemod.ini", "[FileMod]\nVersion = 2.0\nAuthor = Someone\nDescription = Test text.\n")
        self.put("aot3mods\\files\\Empty\\readme.txt", "nothing under asset")
        app = self.make_app(pages=["Mods"])
        app.show_page("Mods")
        app.root.update()
        page = app.pages["Mods"]
        for iid in ("f:Empty", "f:Mod A", "f:Mod B"):
            self.assertIn(iid, page.rows)
        page.expand("f:Mod A")
        app.root.update()
        texts = texts_of(page.sf.inner)
        self.assertIn("Mod B wins on asset\\fdata\\release\\x.fdata.", texts)
        self.assertEqual(texts.count("Replaces 1 game file."), 2)
        self.assertTrue(any(t.strip() == "2.0 by Someone" for t in texts), texts)
        self.assertIn("WHAT IT CHANGES (1)", texts)
        self.assertIn("Test text.", texts)
        self.assertIn("FILE MODS", texts)
        page.flip_filemod(page.rows["f:Mod B"][1])
        self.assertIn("Mod B : 0", read_text(fmods.order_path(self.paths), "utf-8"))
        row = {r["name"]: r for r in app.data["filemods"]}["Mod A"]
        self.assertEqual(row["loses"], [])
        page.move_filemod(row, -1)
        names = [l.split(":")[0].strip() for l in read_text(fmods.order_path(self.paths), "utf-8").splitlines() if not l.startswith("#")]
        self.assertEqual(names, ["Mod A", "Empty", "Mod B"])
        self.assertFalse(app.visible)

    @here
    def test_toggle_follows_what_is_shown_not_who_has_the_focus(self):
        app = self.make_app(pages=())
        calls = []
        w = win
        patches = [mock.patch.object(w, n, lambda *a, _n=n, **k: calls.append(_n)) for n in
                   ("show_no_activate", "raise_no_activate", "set_no_activate", "set_topmost", "hide_window")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        with mock.patch.object(w, "foreground", lambda: 777):       # the game has the focus the whole time
            app.toggle()
            self.assertTrue(app.visible)
            self.assertEqual(calls[:4], ["set_no_activate", "show_no_activate", "set_topmost", "raise_no_activate"])
            del calls[:]
            app.toggle()                                            # shown but behind and not focused: this closes it
            self.assertFalse(app.visible)
            self.assertEqual(calls, ["hide_window"])
            del calls[:]
            app.toggle()
            self.assertTrue(app.visible)
            app.handle(("key", "toggle"))                           # the key from AOT3 Hotkeys takes the same road
            self.assertFalse(app.visible)
            app.handle(("key", "show"))
            app.handle(("key", "show"))                             # a second show only raises it again
            self.assertTrue(app.visible)
            app.handle(("key", "hide"))
            self.assertFalse(app.visible)

    @here
    def test_the_key_works_inside_the_window_too_and_follows_the_binding(self):
        app = self.make_app(pages=())
        self.assertEqual(keys.tk_sequence("Ctrl+F10"), "<Control-Key-F10>")
        self.assertEqual(app._toggle_seq, "<Key-F3>")
        self.assertTrue(app.root.bind_all("<Key-F3>"))
        self.assertTrue(app.root.bind_all("<Escape>"))
        # the player rebinds the key on the Hotkeys page: the window follows
        app.handle(("actions", [{"mod": "modloader", "id": "toggle", "key": "Ctrl+F9", "pad": "", "label": "x", "kind": "press",
                                 "source": "you", "note": "", "mod_title": "Mod Loader"}], None))
        self.assertEqual(app._toggle_seq, "<Control-Key-F9>")
        self.assertFalse(app.root.bind_all("<Key-F3>"))
        self.assertTrue(app.root.bind_all("<Control-Key-F9>"))
        # no key at all, or a bare letter that would take the key from the text boxes: nothing is bound
        app.handle(("actions", [{"mod": "modloader", "id": "toggle", "key": "", "pad": "", "label": "x", "kind": "press",
                                 "source": "you", "note": "", "mod_title": "Mod Loader"}], None))
        self.assertIsNone(app._toggle_seq)
        self.assertFalse(app.root.bind_all("<Control-Key-F9>"))
        for text, want in (("F9", "<Key-F9>"), ("Shift+F5", "<Shift-Key-F5>"), ("Ctrl+Shift+F", "<Control-Shift-Key-F>"),
                           ("Alt+PageUp", "<Alt-Key-Prior>"), ("F", None), ("Shift+G", None), ("", None), ("Ctrl+Bogus", None)):
            self.assertEqual(keys.tk_sequence(text), want, text)

    @here
    def test_the_bound_key_hides_a_visible_window(self):
        app = self.make_app(pages=())
        app.visible = True

        def press(sequence):
            """Run the Tk binding of a sequence the way Tk does when the key arrives, without any focus: a generated key event is
            dropped by a window that has no focus, so the bound script is evaluated with its %-fields filled in."""
            script = app.root.bind_all(sequence)
            self.assertTrue(script, sequence)
            fields = {"%W": ".", "%T": "2", "%K": "F3", "%A": "{}", "%E": "0"}
            try:
                app.root.tk.eval(re.sub(r"%[#bfhkstwxyAEKNWTXYD]", lambda m: fields.get(m.group(0), "0"), script))
            except tkinter.TclError as exc:                          # "break" outside a loop: the callback answered break, as it should
                self.assertIn("break", str(exc))
        with mock.patch.object(win, "hide_window"):
            press("<Key-F3>")
            self.assertFalse(app.visible)
            app.visible = True
            press("<Escape>")
            self.assertFalse(app.visible)
            with mock.patch.object(win, "show_no_activate"), mock.patch.object(win, "set_no_activate"),                     mock.patch.object(win, "raise_no_activate"), mock.patch.object(win, "set_topmost"):
                press("<Key-F3>")                   # hidden: the same key shows it
                self.assertTrue(app.visible)
                app.visible = False

    @here
    def test_a_window_shown_with_no_activate_keeps_its_title_bar_buttons(self):
        """L16-5: the old show made it a tool window (WS_EX_TOOLWINDOW), whose title bar has only a small close button."""
        app = self.make_app(pages=())
        app.root.update_idletasks()
        hwnd = app.hwnd()
        get = win.user32.GetWindowLongW
        style = get(hwnd, -16) & 0xFFFFFFFF
        for bit, name in ((0x20000, "minimize box"), (0x10000, "maximize box"), (0x80000, "system menu"), (0xC00000, "caption")):
            self.assertEqual(style & bit, bit, name)
        win.set_no_activate(hwnd, True)
        self.assertEqual(get(hwnd, -20) & win.WS_EX_NOACTIVATE, win.WS_EX_NOACTIVATE)
        self.assertEqual(get(hwnd, -20) & win.WS_EX_TOOLWINDOW, 0)
        win.set_no_activate(hwnd, False)
        self.assertEqual(get(hwnd, -20) & (win.WS_EX_NOACTIVATE | win.WS_EX_TOOLWINDOW), 0)
        self.assertEqual(get(hwnd, -16) & 0xFFFFFFFF & 0xCB0000, 0xCB0000)
        self.assertFalse(bool(win.user32.IsWindowVisible(hwnd)))

    @here
    def test_open_at_start_waits_for_the_game_window_then_shows_without_activation(self):
        app = self.make_app(pages=(), geometry="1462x916+266+266")     # saved on another screen: its position must not count, its size does
        app.game_wait_ms = 1
        app.settle_s = 0                                   # seen at rest: placed at once (the settle rule has its own test)
        looks, shown = [], []
        rect = (100, 100, 1380, 820)

        def find(title):
            looks.append(title)
            return (4321, rect) if len(looks) > 5 else None
        with mock.patch.object(win, "find_game_window", find), \
                mock.patch.object(win, "show_no_activate", lambda h: shown.append("show")), \
                mock.patch.object(win, "set_no_activate", lambda h, on: shown.append(("noact", on))), \
                mock.patch.object(win, "raise_no_activate", lambda *a: shown.append("raise")), \
                mock.patch.object(win, "set_topmost", lambda *a: shown.append("top")), \
                mock.patch.object(win, "work_area_of_window", lambda h: (0, 0, 1920, 1040)):
            app.open_at_start()
            end = time.time() + 5
            while not app.visible and time.time() < end:
                app.root.update()
                if len(looks) <= 5:
                    self.assertFalse(app.visible, "shown before the game window existed")
                    self.assertEqual(shown, [])
                time.sleep(0.002)
            self.assertTrue(app.visible)
            self.assertEqual(looks, ["AOT3"] * 6)
            self.assertNotIn("raise", shown)                   # OpenAtStart leaves the z-order alone
            self.assertEqual(shown[:3], [("noact", True), "show", "top"])
            self.assertEqual(app.root.geometry(), "1462x916+0+85")   # saved size, no side has room, so over the game's right part, inside the work area (the 39 px title bar and borders count)
            self.assertEqual(app._game_work, (0, 0, 1920, 1040))      # the game's monitor is remembered for the next show
        app.visible = False
        self.assertIn("at start, without the focus", read_text(app.log.path))

    def test_place_beside_takes_the_left_side_when_only_that_fits(self):
        work = (0, 0, 1920, 1040)
        self.assertEqual(win.place_beside((1000, 100, 1900, 700), work, (800, 600)), "800x600+200+100")

    def test_place_beside_shrinks_a_window_larger_than_the_work_area(self):
        self.assertEqual(win.place_beside((100, 100, 700, 500), (0, 0, 1920, 1040), (3000, 2000)), "1920x1040+0+0")
        self.assertEqual(win.place_beside(None, (0, 0, 1920, 1040), (1440, 860)), "1440x860+40+40")

    def test_work_area_of_window_reads_the_work_area_of_the_games_monitor(self):

        class FakeUser32:
            def __init__(self):
                self.calls = []

            def MonitorFromWindow(self, hwnd, flags):
                self.calls.append(("MonitorFromWindow", hwnd, flags))
                return 0x51 if hwnd == 4321 else 0

            def GetMonitorInfoW(self, hmon, info):
                self.calls.append(("GetMonitorInfoW", hmon))
                r = info.contents.rcWork                  # the work area, not the whole monitor: the taskbar is kept clear
                r.left, r.top, r.right, r.bottom = 6000, 0, 7920, 1040
                return 1
        fake = FakeUser32()
        with mock.patch.object(win, "user32", fake):
            self.assertEqual(win.work_area_of_window(4321), (6000, 0, 1920, 1040))
            self.assertEqual(fake.calls[0], ("MonitorFromWindow", 4321, 2))      # MONITOR_DEFAULTTONEAREST
            self.assertEqual(fake.calls[1][0], "GetMonitorInfoW")
            self.assertIsNone(win.work_area_of_window(0))                       # no window, no monitor query
        with mock.patch.object(win, "user32", None):
            self.assertIsNone(win.work_area_of_window(4321))
            self.assertIsNone(win.primary_work_area())

    def test_settle_step_gives_up_waiting_after_the_limit_from_the_first_sight(self):
        state, ready = win.settle_step(None, 1, (0, 0, 1000, 800), 0.0, 2.0, 20.0)
        for i in range(1, 20):                                                 # the game keeps moving, a second apart
            state, ready = win.settle_step(state, 1, (i, 0, i + 1000, 800), float(i), 2.0, 20.0)
            self.assertFalse(ready)
        state, ready = win.settle_step(state, 1, (20, 0, 1020, 800), 20.0, 2.0, 20.0)
        self.assertTrue(ready)

    def test_the_saved_position_check_still_reads_the_monitors(self):
        mons = {"A": (0, 0, 1707, 1067), "B": (2560, 0, 3440, 1440), "C": (6000, 0, 1920, 1080)}
        self.assertTrue(win.on_a_monitor("1440x860+6040+40", mons))
        self.assertTrue(win.on_a_monitor("100x100+-1880+40", {"A": (-1920, 0, 1920, 1080)}))
        self.assertFalse(win.on_a_monitor("1440x860+9000+40", mons))        # the monitor is gone
        self.assertFalse(win.on_a_monitor("", mons))
        self.assertFalse(win.on_a_monitor(None, mons))

    # ------------------------------------------------------------ L25: the whole window, frame included, fits the work area

    def test_fit_outer_pulls_a_window_inside_the_work_area_and_parse_geometry_reads_tk_strings(self):
        work = (-1920, 0, 1920, 1040)
        self.assertEqual(win.fit_outer((-1900, 10, 800, 600), work), (-1900, 10, 800, 600))             # already inside: untouched
        self.assertEqual(win.fit_outer((-100, 500, 800, 600), work), (-800, 440, 800, 600))   # pushed in at the right and bottom
        self.assertEqual(win.fit_outer((300, 300, 3000, 2000), work), (-1920, 0, 1920, 1040))           # too big: shrunk, then moved
        self.assertEqual(win.parse_geometry("1000x700+-380+100"), (1000, 700, -380, 100))
        self.assertEqual(win.parse_geometry("1000x700"), (1000, 700, None, None))
        self.assertIsNone(win.parse_geometry("+10+10"))
        self.assertIsNone(win.parse_geometry(None))

    def fitted(self, app, work):
        """The outer rect of the real, hidden window must lie inside work. Returns it."""
        l, t, w, h = win.outer_rect(app.hwnd())
        self.assertGreaterEqual(l, work[0])
        self.assertGreaterEqual(t, work[1])
        self.assertLessEqual(l + w, work[0] + work[2], "right edge %d past the work area" % (l + w))
        self.assertLessEqual(t + h, work[1] + work[3], "bottom edge %d past the work area" % (t + h))
        return l, t, w, h

    @here
    def test_a_saved_size_of_an_older_version_placed_beside_the_game_ends_inside_a_1080p_screen(self):
        """The L25 bug: saved 1774 by 1127, game on a 1920 by 1080 screen without a taskbar, the window rect went to bottom 1136."""
        work = (0, 0, 1920, 1080)
        app = self.make_app(pages=(), geometry="1774x1127+38+38")
        with mock.patch.object(win, "work_area_of_window", lambda h: work):
            app.place_at_start(4321, (0, 0, 1388, 824))
        app.root.update()
        l, t, w, h = self.fitted(app, work)
        self.assertEqual(app._game_work, work)
        self.assertIn("OpenAtStart placed the window at %dx%d+%d+%d" % (w - 16, h - 39, l, t), read_text(app.log.path))   # Tk was told the same
        self.assertGreaterEqual(w - 16, 900)                                                    # still a usable size

    def show(self, geometry, work, game=None):
        """Shows a window with this saved geometry the way the F3 key does (the Windows calls that would map it are quiet). Returns it and its place."""
        quiet = lambda *a, **k: None                                                           # noqa: E731
        app = self.make_app(pages=(), geometry=geometry)
        with mock.patch.object(win, "find_game_window", lambda title: game), \
                mock.patch.object(win, "work_area_of_window", lambda h: work), \
                mock.patch.object(win, "primary_work_area", lambda: work), \
                mock.patch.object(win, "show_no_activate", quiet), mock.patch.object(win, "set_no_activate", quiet), \
                mock.patch.object(win, "raise_no_activate", quiet), mock.patch.object(win, "set_topmost", quiet):
            app.show(True)
            first = app.root.geometry()
            app.root.update()
            app.visible = False
            app.show(True)
            self.assertEqual(app.root.geometry(), first, "the second show keeps the place")
        app.visible = False
        return app, first

    @here
    def test_the_first_show_with_nothing_saved_goes_beside_the_game_not_over_its_left_part(self):
        # The key opened the window at Tk's own place 260,260, which covered the left 420 px of the game
        game = (900, 347, 2266, 1115)
        app, first = self.show("1100x700", (0, 0, 3440, 1440), (4321, game))
        self.assertTrue(app._placed)
        x, y = (int(v) for v in first.split("+")[1:3])
        self.assertGreaterEqual(x, game[2])                      # to the right of the game, it fits

    @here
    def test_the_show_pulls_a_window_that_sits_half_off_the_bottom_right_corner_back_in(self):
        work = (0, 0, 1920, 1080)
        self.fitted(self.show("1180x780+1500+900", work)[0], work)

    @here
    def test_the_show_pulls_a_window_inside_a_screen_smaller_than_the_old_minimum_size(self):
        small = (0, 0, 1000, 700)
        app = self.show("1180x780+0+0", small)[0]
        self.fitted(app, small)
        self.assertEqual(app.fit_to_work(small), None)                                         # fitted: a second look changes nothing
        mw, mh = app.root.minsize()
        fw, fh = app.frame_extra()
        self.assertLessEqual(mw + fw, 1000)
        self.assertLessEqual(mh + fh, 700)

    @here
    def test_a_window_that_already_fits_is_left_where_the_player_put_it(self):
        app = self.make_app(pages=(), geometry="1100x700+300+200")
        with mock.patch.object(win, "work_area_of_window", lambda h: (0, 0, 1920, 1080)):
            app.fit_to_work()
            self.assertIsNone(app.fit_to_work())                                # the second look has nothing to change
        fw, fh = app.frame_extra()
        self.assertEqual(win.outer_rect(app.hwnd()), (300, 200, 1100 + fw, 700 + fh))     # the size and the place the player left

    @here
    def test_a_placement_reaches_the_hidden_window_itself_and_nothing_minimized_it_first(self):
        """The window opened on another screen than the game. The hidden window had been in front for a moment at its creation,
        the foreground release minimized it, and a minimized window keeps its old place, so the new geometry never reached it. With
        no foreground blip the real window is where Tk says (checked while it is hidden, nothing shows)."""
        app = self.make_app(pages=(), geometry="1100x700+3500+60")
        with mock.patch.object(win, "work_area_of_window", lambda h: (0, 0, 1920, 1040)):
            app.place_at_start(4321, (100, 100, 1380, 820))
        app.root.update()
        self.assertEqual(app.root.geometry(), "1100x700+264+100")
        hwnd = app.hwnd()
        rect = wintypes.RECT()
        win.user32.GetWindowRect(hwnd, ctypes.byref(rect))
        self.assertEqual((rect.left, rect.top), (264, 100))
        self.assertFalse(win.is_minimized(hwnd))
        self.assertFalse(bool(win.user32.IsWindowVisible(hwnd)))
        self.assertNotIn("was in front", read_text(app.log.path))

    @here
    def test_the_next_show_follows_the_game_to_its_new_monitor_but_never_moves_a_visible_window(self):
        A, B = (0, 0, 1920, 1040), (3000, 0, 1920, 1040)
        app = self.make_app(pages=(), geometry="1100x700+300+200")
        game = {"rect": (100, 100, 1380, 820), "work": A, "there": True}

        def find(title):
            return (4321, game["rect"]) if game["there"] else None

        def work_of(hwnd):
            if hwnd == 4321:
                return game["work"]
            return B if int(app.root.geometry().split("+")[1]) >= 3000 else A      # the window's own monitor, by where it is
        quiet = lambda *a, **k: None                                               # noqa: E731
        with mock.patch.object(win, "find_game_window", find), \
                mock.patch.object(win, "work_area_of_window", work_of), \
                mock.patch.object(win, "show_no_activate", quiet), mock.patch.object(win, "set_no_activate", quiet), \
                mock.patch.object(win, "raise_no_activate", quiet), mock.patch.object(win, "set_topmost", quiet):
            def geo():                                                             # what the real window has: size, then place
                app.root.update()
                l, t, w, h = win.outer_rect(app.hwnd())
                fw, fh = win.frame_extra(app.hwnd())
                return "%dx%d+%d+%d" % (w - fw, h - fh, l, t)
            # 1. first show by the key, the game is on the same monitor as the window: nothing moves
            app.show(True)
            self.assertTrue(app.visible)
            self.assertEqual(geo(), "1100x700+300+200", read_text(app.log.path))
            self.assertEqual(app._game_work, A)
            # 2. the player drags the visible window, the game moves to the other monitor meanwhile: the visible window stays
            app.root.geometry("+500+300")
            game["work"], game["rect"] = B, (3100, 100, 4380, 820)
            app.show(True)                                                         # the key again just raises it
            app.root.update()
            self.assertEqual(geo(), "1100x700+500+300")
            # 3. hidden after the game moved: it was seen at the hide, so the next show keeps the place the player gave the window
            app.hide()
            self.assertEqual(app._game_work, B)
            app.show(True)
            self.assertEqual(geo(), "1100x700+500+300")
            # 4. the game moves to another monitor while the window is hidden: the next show goes beside the game there
            app.hide()
            game["work"], game["rect"] = A, (100, 100, 1380, 820)
            app.show(True)
            self.assertEqual(geo(), "1100x700+264+100")
            self.assertEqual(app._game_work, A)
            self.assertIn("goes beside it", read_text(app.log.path))
            # 5. no game window: nothing moves
            app.hide()
            app.root.geometry("+40+60")
            game["there"] = False
            app.show(True)
            self.assertEqual(geo(), "1100x700+40+60")
            # 6. OpenAtStart's own show (front False) never runs the follow step
            app.hide()
            game["there"], game["work"] = True, B
            app.show(False)
            self.assertEqual(geo(), "1100x700+40+60")


# ---------------------------------------------------------------- the real window process on the invisible screen
class ForegroundSampler:
    """Records GetForegroundWindow every few milliseconds from before the window starts until it has quit. The moment a VISIBLE
    window of a watched process is the foreground window it ends those processes and remembers it in `bad` (a test window must never
    take the focus, and this test never tries to win it back).

    A HIDDEN window of the process in front is counted apart, in `hidden` as (start, seconds): Tk creates its real window at the
    start, and where the starting process may take the foreground (the tool shell and every process under it, measured 10 Dec 2026,
    the supervisor of a real game start does not) that window is the foreground one for a moment. The window gives it back with
    ShowWindow only, and the tests below require that this lasts well under a second and never happens once the window is shown."""

    def __init__(self, ms=5, strict=False):
        """strict=True: ANY window of a watched process in front, hidden ones too, is a failure and ends those processes at once."""
        self.ms, self.strict = ms, strict
        self.watch, self.procs, self.bad, self.samples, self.owners = set(), [], [], 0, set()
        self.hidden, self.since = [], None
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True, name="foreground-sampler")

    def start(self):
        self.thread.start()
        return self

    def loop(self):
        while not self.stop.is_set():
            fg = win.foreground()
            pid = win.window_pid(fg) if fg else 0
            self.samples += 1
            self.owners.add(pid)
            ours = bool(pid and pid in self.watch)
            shown = ours and bool(win.user32.IsWindowVisible(fg)) and not win.is_minimized(fg)
            if shown or (self.strict and ours):
                self.bad.append((time.time(), pid, win.window_title(fg)))
                for p in list(self.procs):
                    try:
                        p.kill()
                    except OSError:
                        pass
            if ours and not shown and self.since is None:
                self.since = time.time()
            elif not ours and self.since is not None:
                self.hidden.append((self.since, time.time() - self.since))
                self.since = None
            time.sleep(self.ms / 1000.0)

    def finish(self):
        self.stop.set()
        self.thread.join(timeout=5)
        sys.stderr.write("foreground sampler: %d samples, %d hidden episodes (longest %.3f s), a visible window in front: %d\n" % (
            self.samples, len(self.hidden), self.longest_hidden(), len(self.bad)))

    def longest_hidden(self):
        return max([d for _, d in self.hidden] + [0.0] + ([time.time() - self.since] if self.since else []))


def windows_of(pid):
    """Every top level window of a process: [(hwnd, title, visible)]."""
    out = []
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        if win.window_pid(hwnd) == pid:
            out.append((hwnd, win.window_title(hwnd), bool(win.user32.IsWindowVisible(hwnd))))
        return True
    win.user32.EnumWindows(proc_type(cb), 0)
    return out


def print_window(hwnd):
    """A touch from outside, like the L16 round's pictures: PrintWindow of the window into a memory bitmap (mlui_win.capture)."""
    img = win.capture(hwnd)
    return img.size[0] > 100 and img.size[1] > 100


STOPS = 8         # every fourth one is left alone, every second one takes the key first


@here
@away_only
class RealWindow(Tmp):
    """The real modloader_ui.py as a part, started through the supervisor's wrapper like the supervisor starts it, with the demo
    services (no port of the mod set is touched) and the window placed on DISPLAY9, the invisible screen. Skipped when DISPLAY9 is
    not there or switched off, because the window must never show on a screen in use."""

    def setUp(self):
        super().setUp()
        self.screen = (0, 0) if os.environ.get("OWN_DESKTOP") else ui.shot_screen()      # nobody sees a desktop of its own
        if not self.screen:
            self.skipTest("DISPLAY9, the invisible screen, is not there or is switched off")
        self.demo = os.path.join(self.tmp, "demo")
        self.put("demo.json", json.dumps({"state": STATE, "actions": [], "up_ports": [8797], "game_pid": None}), self.demo)
        self.home = os.path.join(self.tmp, "home")
        self.put("modloader/ui_state.json", json.dumps({"geometry": "1100x700+%d+%d" % (self.screen[0] + 60, self.screen[1] + 60),
                                                        "tab": "Mods"}), self.home)
        self.sampler = ForegroundSampler().start()
        self.addCleanup(self.sampler.finish)
        self.procs = []
        self.addCleanup(self.kill_all)

    def kill_all(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)
            for s in (p.stdin, p.stderr):
                try:
                    s.close()
                except (OSError, AttributeError):
                    pass

    def command(self, port, extra=()):
        sup = os.path.join(MODS, "aot3-launcher", "aot3_supervisor.py")
        return [sys.executable, sup, "part", os.path.join(HERE, "modloader_ui.py"), "--port", str(port), "--test", "--demo", self.demo,
                "--game-dir", self.game, "--mods-dir", self.mods, "--home", self.home] + list(extra)

    def start_part(self, extra=("--open-now",), command=None):
        port = free_port()
        p = subprocess.Popen(command(port, extra) if command else self.command(port, extra), stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        self.procs.append(p)
        self.sampler.watch.add(p.pid)
        self.sampler.procs.append(p)
        return p, port

    def health(self, port):
        try:
            return json.loads(urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=1).read())
        except (OSError, ValueError):
            return None

    def post(self, port, path):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        return urllib.request.urlopen(req, timeout=5).status

    def wait_health(self, p, port, visible=None, seconds=40):
        end = time.time() + seconds
        while time.time() < end and p.poll() is None and not self.sampler.bad:
            doc = self.health(port)
            if doc and (visible is None or doc["visible"] == visible):
                return doc
            time.sleep(0.05)
        try:
            tail = read_text(os.path.join(self.home, "modloader", "modloader_ui.log"))[-800:]
        except OSError:
            tail = "(no log)"
        self.fail("the window part did not reach visible=%s (exit %s, focus taken %s): %s | log: %s" % (
            visible, p.poll(), self.sampler.bad, p.stderr.read().decode(errors="replace") if p.poll() is not None else "", tail))

    def main_window(self, p):
        found = [w for w in windows_of(p.pid) if w[1] == ui.TITLE]
        return found[0] if found else None

    def test_open_at_start_shows_the_real_window_on_display9_and_the_process_never_owns_the_foreground(self):
        p, port = self.start_part()
        self.wait_health(p, port, visible=True)
        t_shown = time.time()
        end = time.time() + 3.0                                   # the whole time the window settles and the 500 ms no-activate ends
        while time.time() < end:
            self.assertEqual(self.sampler.bad, [], "the window took the focus")
            time.sleep(0.05)
        hwnd, title, visible = self.main_window(p)
        self.assertTrue(visible)
        rect = wintypes.RECT()
        win.user32.GetWindowRect(hwnd, ctypes.byref(rect))
        left, top, w, h = next(m[:4] for m in win.monitors().values() if tuple(m[:2]) == tuple(self.screen))
        self.assertTrue(left <= rect.left < left + w and top <= rect.top < top + h, "the window is not on the screen nobody sees")
        # L16-5: a normal title bar, minimize, maximize and close, no tool window
        style = win.user32.GetWindowLongW(hwnd, -16) & 0xFFFFFFFF
        ex = win.user32.GetWindowLongW(hwnd, -20) & 0xFFFFFFFF
        self.assertEqual(style & 0xCB0000, 0xCB0000)
        self.assertEqual(ex & (win.WS_EX_TOOLWINDOW | win.WS_EX_NOACTIVATE), 0)
        # the key from AOT3 Hotkeys twice: hidden, then shown and raised, still no focus
        self.assertEqual(self.post(port, "/key/toggle"), 200)
        self.wait_health(p, port, visible=False)
        self.assertEqual(self.post(port, "/key/toggle"), 200)
        self.wait_health(p, port, visible=True)
        time.sleep(1.5)
        self.assertEqual(self.sampler.bad, [])
        self.assertGreater(self.sampler.samples, 200)
        self.assertLess(self.sampler.longest_hidden(), 0.8, "the hidden window kept the foreground")
        self.assertTrue(all(start < t_shown for start, _ in self.sampler.hidden), "the hidden window took the foreground after the show")
        # a PrintWindow from outside can stop Tk's timers and events (see the stops test), so the touch comes last
        self.assertTrue(print_window(hwnd))
        p.stdin.write(b"quit\n")
        p.stdin.flush()
        p.wait(timeout=15)
        self.assertEqual(p.returncode, 0)
        log = read_text(os.path.join(self.home, "modloader", "modloader_ui.log"))
        self.assertIn("window shown (at start, without the focus)", log)
        self.assertNotIn("given back", log)
        self.assertIn("window hidden", log)

    def test_without_the_game_open_at_start_never_shows_the_window(self):
        """The real OpenAtStart (no --open-now) waits for a game window. None exists here, so nothing may appear and nothing may
        take the focus, however long it waits."""
        self.put("ModLoader-settings.ini", "[GUI]\nOpenAtStart=1\n", self.game)
        p, port = self.start_part(extra=(), command=lambda prt, extra: [c for c in self.command(prt, extra) if c != "--test"])
        self.wait_health(p, port, visible=False)
        end = time.time() + 5.0
        while time.time() < end:
            doc = self.health(port)
            self.assertIsNotNone(doc)
            self.assertFalse(doc["visible"])
            self.assertEqual(self.sampler.bad, [])
            time.sleep(0.1)
        self.assertEqual([w for w in windows_of(p.pid) if w[2]], [])
        p.stdin.write(b"quit\n")
        p.stdin.flush()
        p.wait(timeout=15)
        self.assertEqual(p.returncode, 0)

    def test_the_window_part_stops_in_under_2_seconds_every_time_through_the_supervisor(self):
        """L16-4: 5 of 13 supervised stops of the window part were ended by force after 8 s. Each start is the supervisor's own
        (part_command), each stop its own stop_children. The window is visible on DISPLAY9, every second run takes the key twice, and
        every run is touched from outside with PrintWindow just before the stop. That touch is what stopped Tk's timers and events in
        about 1 of 6 tries even for a 20 line Tk script (live round L16 touched its window the same way), and a part in that state
        never saw the quit line. The wrapper now ends such a part itself after 0.8 s, with its exit hooks and exit code 0."""
        sup_dir = os.path.join(MODS, "aot3-launcher")
        sys.path.insert(0, sup_dir)
        import aot3_supervisor as comp
        logs = os.path.join(self.tmp, "sup logs")
        os.makedirs(logs)
        took, hard = [], []
        with mock.patch.object(comp, "LOGS", logs):
            for i in range(STOPS):
                port = free_port()
                home = os.path.join(self.tmp, "home run %d" % i)          # its own log, so a run is judged by its own lines
                shutil.copytree(self.home, home)
                cmd = comp.part_command([sys.executable, os.path.join(HERE, "modloader_ui.py"), "--port", str(port), "--test",
                                         "--demo", self.demo, "--game-dir", self.game, "--mods-dir", self.mods, "--home", home,
                                         "--open-now"])
                p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
                self.procs.append(p)
                self.sampler.watch.add(p.pid)
                self.sampler.procs.append(p)
                self.wait_health(p, port, visible=True)
                found = self.main_window(p)
                self.assertIsNotNone(found, "run %d: no window" % i)
                time.sleep(0.2 + (i % 4) * 0.35)
                if i % 2 == 0:
                    self.post(port, "/key/toggle")
                    self.wait_health(p, port, visible=False)
                    self.post(port, "/key/toggle")
                    self.wait_health(p, port, visible=True)
                touched = i % 4 != 1                                          # every fourth run is left alone
                if touched:
                    self.assertTrue(print_window(found[0]))
                    time.sleep(0.3)
                    print_window(found[0])
                t0 = time.time()
                comp.stop_children({"modloaderui": p}, grace=comp.STOP_GRACE)
                took.append(time.time() - t0)
                self.assertEqual(p.returncode, 0, "run %d exit code" % i)
                hard.append("the Tk loop did not leave" in read_text(os.path.join(home, "modloader", "modloader_ui.log")))
                self.assertLess(took[-1], 2.0, "run %d took %.2f s" % (i, took[-1]))
                if not touched:
                    self.assertFalse(hard[-1], "run %d: an untouched window needed the wrapper to end it" % i)
                    self.assertLess(took[-1], 0.7, "run %d: an untouched window took %.2f s to quit" % (i, took[-1]))
                self.assertEqual(self.sampler.bad, [], "run %d: the window took the focus" % i)
                self.assertLess(self.sampler.longest_hidden(), 0.8, "run %d: the hidden window kept the foreground" % i)
        text = read_text(os.path.join(logs, "supervisor.log"))
        self.assertNotIn("did not quit", text)
        self.assertEqual(text.count("stopped 1 parts"), STOPS)
        sys.stderr.write("%d stops: slowest %.2f s, ended by the wrapper after a stalled Tk loop: %d\n" % (STOPS, max(took), sum(1 for h in hard if h)))

    def test_a_part_whose_tk_loop_is_stuck_is_ended_by_the_wrapper_with_code_0_and_its_state_saved(self):
        """The last resort of L16-4: the wrapper ends a part that asked for it (hard_after) when its Tk loop does not leave."""
        marker = os.path.join(self.tmp, "saved.txt")
        script = self.put("stuck_part.py", "\n".join([
            "import atexit, builtins, sys, time, tkinter",
            "root = tkinter.Tk()",
            "root.withdraw()",
            "q = builtins.AOT3_PART_QUIT",
            "q.hard_after = 0.5",
            "atexit.register(lambda: open(sys.argv[1], 'w').write('saved'))",
            "root.after(200, lambda: time.sleep(60))          # the Tk thread is busy and never reads the quit request",
            "root.mainloop()", ""]))
        sup = os.path.join(MODS, "aot3-launcher", "aot3_supervisor.py")
        p = subprocess.Popen([sys.executable, sup, "part", script, marker], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                             stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        self.procs.append(p)
        time.sleep(2.0)
        t0 = time.time()
        p.stdin.write(b"quit\n")
        p.stdin.flush()
        p.wait(timeout=15)
        self.assertLess(time.time() - t0, 2.0)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(read_text(marker), "saved")


# ---------------------------------------------------------------- the game process cache (L16-4)
class FakeRef:
    """Stands in for live.ProcessRef: counts the cheap checks and can be ended by the test."""
    made = []

    def __init__(self, pid):
        self.pid, self.up, self.checks, self.closed = pid, True, 0, False
        FakeRef.made.append(self)

    def alive(self):
        self.checks += 1
        return self.up

    def close(self):
        self.closed = True


class FakeProcessMem:
    made = []

    def __init__(self, pid):
        self.pid, self.closed = pid, False
        FakeProcessMem.made.append(self)

    def close(self):
        self.closed = True


class GameProcessCache(Tmp):
    def setUp(self):
        super().setUp()
        FakeRef.made, FakeProcessMem.made = [], []
        self.now = [100.0]
        self.found = [4242]
        self.snapshots = [0]

        def find(exe="AOT3.exe"):
            self.snapshots[0] += 1
            return self.found[0]
        for target, repl in ((ui.live, ("find_process", find)), (ui.live, ("ProcessRef", FakeRef)), (ui.live, ("Memory", FakeProcessMem))):
            patcher = mock.patch.object(target, repl[0], repl[1])
            patcher.start()
            self.addCleanup(patcher.stop)
        self.svc = ui.LiveServices(self.paths)
        self.svc.clock = lambda: self.now[0]

    def tick(self, seconds):
        self.now[0] += seconds

    def test_the_process_list_is_read_once_while_the_game_lives_even_at_250_ms(self):
        for _ in range(400):                                   # 100 s of the Watches page asking every 250 ms
            self.assertEqual(self.svc.game_pid(), 4242)
            self.tick(0.25)
        self.assertEqual(self.snapshots[0], 1)
        self.assertEqual(self.svc.lookups, 1)
        self.assertEqual(FakeRef.made[0].checks, 399)          # only the cheap liveness check ran

    def test_it_looks_again_when_the_cached_process_has_ended_and_then_at_most_every_2_seconds(self):
        self.assertEqual(self.svc.game_pid(), 4242)
        FakeRef.made[0].up = False
        self.found[0] = None
        self.tick(0.25)
        self.assertIsNone(self.svc.game_pid())                  # gone: one new look at once
        self.assertEqual(self.snapshots[0], 2)
        self.assertTrue(FakeRef.made[0].closed)
        for _ in range(7):                                      # 1.75 s of calls: no new look
            self.tick(0.25)
            self.assertIsNone(self.svc.game_pid())
        self.assertEqual(self.snapshots[0], 2)
        self.found[0] = 5555                                    # the game starts again
        self.tick(0.25)                                         # 2.0 s since the last look
        self.assertEqual(self.svc.game_pid(), 5555)
        self.assertEqual(self.snapshots[0], 3)
        for _ in range(40):
            self.tick(0.25)
            self.assertEqual(self.svc.game_pid(), 5555)
        self.assertEqual(self.snapshots[0], 3)

    def test_memory_is_opened_once_and_closed_when_the_game_ends(self):
        for _ in range(60):
            self.assertIs(self.svc.memory(), FakeProcessMem.made[0])
            self.tick(0.25)
        self.assertEqual(len(FakeProcessMem.made), 1)
        self.assertEqual(self.snapshots[0], 1)
        FakeRef.made[0].up = False
        self.found[0] = None
        self.assertIsNone(self.svc.memory())
        self.assertTrue(FakeProcessMem.made[0].closed)
        self.found[0] = 777
        self.tick(2.0)
        self.assertIs(self.svc.memory(), FakeProcessMem.made[1])
        self.assertEqual(FakeProcessMem.made[1].pid, 777)


class ProcessRefTests(unittest.TestCase):
    @here
    def test_a_real_process_is_alive_until_it_ends_with_the_handle_and_without(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], creationflags=NO_WINDOW)
        self.addCleanup(lambda: (p.kill(), p.wait(timeout=10)) if p.poll() is None else None)
        with_handle, without = live.ProcessRef(p.pid), live.ProcessRef(p.pid)
        self.assertTrue(with_handle.h)
        without.close()
        without.h = None                                        # the fallback: OpenProcess and GetExitCodeProcess on every check
        self.assertTrue(with_handle.alive())
        self.assertTrue(without.alive())
        p.kill()
        p.wait(timeout=10)
        self.assertFalse(with_handle.alive())
        self.assertFalse(without.alive())
        with_handle.close()
        with_handle.close()                                     # twice is fine
        self.assertTrue(live.ProcessRef(os.getpid()).alive())

# ---------------------------------------------------------------- no foreground blip at creation, proved hidden
@here
@away_only
class HiddenWindowCreation(Tmp):
    """The Mod Loader window part is created in a process of its own, hidden, and a sampler in this process looks at the foreground
    window every 10 ms for the whole life of that process. Tk's real window is made hidden and, where the starting process may take
    the foreground (this test's process, the launcher), Windows used to activate it for about 0.1 s. Nothing is ever shown, so
    no screen is needed. The sampler is strict: the first moment a window of the child is the foreground one it ends the child."""
    CHILD = "\n".join([
        "import os, sys, time",
        "sys.path.insert(0, sys.argv[1])",
        "import modloader_ui as ui",
        "from mlui_paths import Paths",
        "paths = Paths(game=sys.argv[2], mods=sys.argv[3], home=sys.argv[4])",
        "app = ui.App(paths, ui.DemoServices(paths, sys.argv[5]), test=True)",
        "end = time.time() + 3.0",
        "while time.time() < end:",
        "    app.root.update()",
        "    time.sleep(0.01)",
        "print('refused', app.activations_refused, 'visible', app.visible, 'released', os.path.exists(app.log.path) and 'was in front' in open(app.log.path).read())",
        "app.stop.set()",
        "app.root.destroy()", ""])

    def run_child(self):
        demo = os.path.join(self.tmp, "demo")
        self.put("demo.json", json.dumps({"state": STATE, "actions": [], "up_ports": [], "game_pid": None}), demo)
        sampler = ForegroundSampler(ms=10, strict=True).start()
        p = subprocess.Popen([sys.executable, "-c", self.CHILD, HERE, self.game, self.mods, os.path.join(self.tmp, "home"), demo], stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        sampler.watch.add(p.pid)
        sampler.procs.append(p)

        def cleanup():
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)
            for s in (p.stdout, p.stderr):
                s.close()
        self.addCleanup(cleanup)
        try:
            out, err = p.communicate(timeout=60)
        finally:
            sampler.finish()
        return sampler, p, out.decode(errors="replace"), err.decode(errors="replace")

    def test_creating_the_window_never_makes_any_window_of_ours_the_foreground_window(self):
        sampler, p, out, err = self.run_child()
        self.assertEqual(p.returncode, 0, err)
        self.assertIn("visible False", out)
        self.assertIn("released False", out, "the fallback release had to take the foreground back, even if the sampler missed it")
        self.assertGreater(sampler.samples, 250, "the sampler did not run for the 3 s")
        self.assertEqual(sampler.bad, [], "a window of the Mod Loader was the foreground window at creation: %s" % (sampler.bad,))
        self.assertEqual(sampler.hidden, [])
        self.assertEqual(sampler.longest_hidden(), 0.0)
        sys.stderr.write("hidden creation: %d samples every 10 ms, never in front, %s" % (sampler.samples, out))


# ---------------------------------------------------------------- the part, through the supervisor's quit wrapper
@here
@away_only
class PartTests(Tmp):
    def test_the_part_answers_health_stays_hidden_and_quits_with_code_0(self):
        port = free_port()
        sup = os.path.join(MODS, "aot3-launcher", "aot3_supervisor.py")
        env = dict(os.environ)
        p = subprocess.Popen([sys.executable, sup, "part", os.path.join(HERE, "modloader_ui.py"), "--port", str(port), "--test",
                              "--game-dir", self.game, "--mods-dir", self.mods, "--home", os.path.join(self.tmp, "home")],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW, env=env)
        def done():
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)
            for s in (p.stdin, p.stdout, p.stderr):
                s.close()
        self.addCleanup(done)
        doc, end = None, time.time() + 40
        while time.time() < end and p.poll() is None:
            try:
                doc = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=1).read())
                break
            except OSError:
                time.sleep(0.3)
        self.assertIsNotNone(doc, p.stderr.read().decode(errors="replace") if p.poll() is not None else "no answer")
        self.assertFalse(doc["visible"])
        second = subprocess.run([sys.executable, os.path.join(HERE, "modloader_ui.py"), "--port", str(port), "--test"],
                                capture_output=True, text=True, creationflags=NO_WINDOW, timeout=60)
        self.assertEqual(second.returncode, 0)
        self.assertIn("already running", second.stdout)
        t0 = time.time()
        p.stdin.write(b"quit\n")
        p.stdin.flush()
        p.wait(timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr.read().decode(errors="replace"))
        self.assertLess(time.time() - t0, 8)
        log = read_text(os.path.join(self.tmp, "home", "modloader", "modloader_ui.log"), "utf-8")
        self.assertIn("Mod Loader window ended", log)
