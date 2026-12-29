"""Tests for the redesigned Mod Loader window: the plain words of the Overview and Mods tabs (mlui_view.py), the tabs and their
names, the cards, the load choice of other mods, the empty states, the help card, the Windows scaling, and the rule that none of
it ever opens a window of its own or takes the focus. No game, temp folders only, nothing is ever shown on a screen.
"""
import json
import os
import re
import shutil
import sys
import time
import unittest
from tkinter import TclError
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_modloader_ui as base  # noqa: E402  (imports aot3_testguard first, keeps the tests off the live data folder)
import mlui_mods as mods  # noqa: E402
import mlui_settings as cfg  # noqa: E402
import mlui_view as view  # noqa: E402
import modloader_ui as ui  # noqa: E402

LAUNCHER_DLL = os.path.join(base.MODS, "aot3-launcher", "aot3_launcher.dll")
FOREIGN = base.read_bytes(base.LOADER).replace(b"AOT3 Mod Loader v", b"Other Mod Thing v").replace(b"AOT3 Hook v", b"OTHR Hook v")
OUTSIDE = "plugins\\dinput8\\ThaiMod\\dinput8.dll"


def row(**kw):
    r = {"rel": "plugins\\a.dll", "name": "a.dll", "kind": "plugin", "kind_text": "plugin", "state": "loaded", "enabled": True, "error": 0,
         "reason": "", "note": "", "init": True, "position": 1, "path": "x", "outside": False, "mode": "", "mode_source": "", "chain": False,
         "runs": "", "ran": "", "crashed": False}
    r.update(kw)
    return r


def part(name, folder="m", status="up", enabled=True, **kw):
    p = {"name": name, "folder": folder, "mod": folder, "version": "1", "port": 9000, "optional": False, "enabled": enabled, "pid": 5,
         "status": status, "script": "x.py", "cwd": "c", "log": "l"}
    p.update(kw)
    return p


class ViewTests(base.Tmp):
    def overview(self, **kw):
        a = dict(game="C:\\game", game_exe=True, dinput8_kind="loader-copy", status={"version": 1}, plugins=[row()], parts=[], cards=[],
                 game_running=True, dumps=[])
        a.update(kw)
        return view.overview(a["game"], a["game_exe"], a["dinput8_kind"], a["status"], a["plugins"], a["parts"], a["cards"],
                             a["game_running"], a["dumps"])

    def test_a_loaded_wrong_file_is_a_problem_on_the_card(self):
        ov = self.overview(plugins=[row(wrong_fix=True)])
        self.assertEqual((ov["level"], ov["stats"]["problems"]), ("bad", 1))
        self.assertIn("Wrong file", ov["problems"][0]["title"])
        self.assertIn("TitanShift Universal Fix Nexus", ov["problems"][0]["text"])
        self.assertEqual(self.overview(plugins=[row(wrong_fix=True, enabled=False)])["level"], "ok", "switched off")

    def test_a_healthy_start_says_everything_works_in_one_sentence(self):
        cards = view.mod_cards([part("alpha")], {"m": {"name": "Mod M", "version": "1.0"}}, self.mods)
        ov = self.overview(cards=cards, parts=[part("alpha")])
        self.assertEqual((ov["level"], ov["headline"]), ("ok", "Everything is working"))
        self.assertIn("1 mod on and 1 plugin loaded", ov["sub"])
        self.assertEqual(ov["problems"], [])
        self.assertEqual([c[1] for c in ov["checks"]], ["ok"] * 6)

    def test_a_failed_plugin_is_a_problem_with_a_plain_cause_and_a_fix(self):
        ov = self.overview(plugins=[row(state="failed", error=126, reason=mods.windows_error(126), name="camera_tweaks.dll")])
        p = ov["problems"][0]
        self.assertEqual(ov["level"], "bad")
        self.assertEqual(p["title"], "Camera tweaks could not start")
        self.assertIn("A DLL it needs is missing", p["text"])
        self.assertIn("Visual C++", p["fix"])
        self.assertEqual(p["button"][1], "tab:Mods")

    def test_a_missing_loader_and_a_missing_game_folder_each_get_their_own_problem(self):
        self.assertIn("not installed", self.overview(dinput8_kind=None)["problems"][0]["title"])
        ov = self.overview(game=None, game_exe=False, dinput8_kind=None, plugins=[])
        self.assertIn("The game folder was not found", [p["title"] for p in ov["problems"]])

    def test_a_recent_crash_file_is_a_warning_with_a_button_and_an_old_one_is_only_kept(self):
        now = time.time()
        ov = self.overview(dumps=[("crash.dmp", now - 3600, 5 << 20)])
        self.assertEqual(ov["level"], "warn")
        self.assertEqual(ov["problems"][0]["button"][1], "open_dumps")
        self.assertIn("The game crashed", ov["problems"][0]["title"])
        old = self.overview(dumps=[("crash.dmp", now - 30 * 86400, 5 << 20)])
        self.assertEqual(old["level"], "ok")
        self.assertEqual([c for c in old["checks"] if c[0] == "Crash files"][0][1], "muted")
        # a warning is something to look at, never counted as a problem to fix next to "One problem to fix"
        self.assertEqual((ov["stats"]["problems"], ov["stats"]["to_look_at"]), (0, 1))

    def test_a_crashed_other_mod_is_called_by_its_own_name_everywhere(self):
        # every other mod's file is called dinput8.dll, the Overview used to say "Dinput8 crashed." while the Mods tab said AaCrash
        crash = "plugins\\dinput8\\AaCrash\\dinput8.dll"
        r = row(rel=crash, name="dinput8.dll", kind="dinput8-proxy", outside=True, mode="early", chain=True, state="loaded", crashed=True)
        ov = self.overview(plugins=[r])
        self.assertEqual(ov["problems"][0]["title"], "AaCrash crashed")
        self.assertEqual(view.mod_title(r), view.friendly_mod_name(r))
        skipped = row(rel="plugins\\dinput8\\Old\\dinput8.dll", name="dinput8.dll", outside=True, state="skipped", note="skipped")
        self.assertEqual(self.overview(plugins=[skipped])["problems"][0]["title"], "Old was skipped")

    def test_the_header_shows_the_download_version_players_know_from_nexus(self):
        self.assertEqual(view.download_version(self.game, "1.0.0"), "1.0.0")
        folder = os.path.join(self.game, "aot3mods", "downloads", "aot3-mod-loader")
        os.makedirs(folder)
        with open(os.path.join(folder, "download.json"), "w", encoding="utf-8") as f:
            json.dump({"id": "aot3-mod-loader", "version": "1.0.6"}, f)
        self.assertEqual(view.download_version(self.game, "1.0.0"), "1.0.6")
        with open(os.path.join(folder, "download.json"), "w", encoding="utf-8") as f:
            f.write("{broken")
        self.assertEqual(view.download_version(self.game, "1.0.0"), "1.0.0")

    def test_a_mod_that_does_not_answer_is_a_problem_and_names_its_helper(self):
        parts = [part("alpha", status="up"), part("beta", status="down")]
        cards = view.mod_cards(parts, {"m": {"name": "Mod M", "version": "1"}}, self.mods)
        self.assertEqual((cards[0]["status"], cards[0]["tone"]), ("Not responding", "bad"))
        self.assertIn("beta", cards[0]["sentence"])
        ov = self.overview(cards=cards, parts=parts)
        self.assertEqual(ov["problems"][0]["title"], "Mod M is not responding")

    def test_known_nexus_mods_get_their_name_and_a_warning_when_they_cannot_work(self):
        stub = b"MZ\x00\x00 DirectInput8Create "
        titan = self.put("plugins/TitanShift.asi", stub + b"Aot3TitanTag")
        r = row(name="TitanShift.asi", kind="dinput8-proxy", path=titan)
        self.assertEqual(view.plugin_title(r), "Titan Shift")
        self.assertEqual(view.plugin_blurb(r), "Play as the shifters.")
        self.assertEqual(view.plugin_status(r)[:2], ("Loaded", "ok"))
        stutter = self.put("plugins/dinput8/Stutter/dinput8.dll", stub + "AoT3Loader".encode("utf-16-le") + "AoT3Physics.asi".encode("utf-16-le"))
        r = row(name="dinput8.dll", kind="dinput8-proxy", path=stutter, outside=True, mode="late")
        self.assertEqual(view.plugin_title(r), "Stutter Reduction")
        chip, tone, sentence = view.plugin_status(r)
        self.assertEqual((chip, tone), ("Loaded, no effect", "warn"))
        self.assertIn("does nothing next to Mod Loader", sentence)
        self.assertEqual(view.plugin_status(row(path=stutter, state="off", enabled=False))[:2], ("Off", "muted"))
        # the Survey Squad edition made for Mod Loader holds the same text as its standalone edition, it must not get the warning
        squad = self.put("plugins/SurveySquad.dll", b"MZ\x00\x00 AOT3Plugin_Init " + "SurveySquad.ini".encode("utf-16-le"))
        r = row(name="SurveySquad.dll", kind="plugin", path=squad)
        self.assertEqual(view.plugin_status(r)[:2], ("Loaded", "ok"))
        self.assertNotIn("standalone", view.plugin_title(r))
        # a copy of the loader or an unknown file keeps the plain wording
        other = self.put("plugins/other.dll", stub + b"nothing known")
        self.assertEqual(view.plugin_title(row(name="other.dll", path=other)), view.friendly_file("other.dll"))
        self.assertEqual(view.plugin_title(row(name="a.dll", kind="loader-copy", path=titan)), view.friendly_file("a.dll"))

    def test_stutter_reduction_version_1_shows_patched_or_why_not(self):
        # Mod Loader runs the patch of the exact file it knows (sha256, loader_rules.h PatchProxies). A stand in file is pinned for this test
        import hashlib
        om = view.othermods
        stub = b"MZ\x00\x00 DirectInput8Create " + "AoT3Loader".encode("utf-16-le") + "AoT3Physics.asi".encode("utf-16-le")
        known = self.put("plugins/dinput8.dll", stub)
        entry = [e for e in om.KNOWN if e["id"] == "stutter-reduction"][0]
        saved = entry["pinned"]
        try:
            entry["pinned"] = (hashlib.sha256(stub).hexdigest(),)
            om._CACHE.clear()
            r = row(name="dinput8.dll", kind="dinput8-proxy", path=known, outside=True, mode="early", effect="patched")
            self.assertEqual(view.plugin_status(r)[:2], ("Loaded, patched", "ok"))
            self.assertIn("runs its patch", view.plugin_status(r)[2])
            for effect, words in (("refused", "refused it"), ("failed", "it failed"), ("needs-early", "too late"), ("bad-image", "not the one"),
                                  ("", "Update Mod Loader")):
                chip, tone, sentence = view.plugin_status(dict(r, effect=effect))
                self.assertEqual((chip, tone), ("Loaded, no effect", "warn"), effect)
                self.assertIn(words, sentence, effect)
            self.assertEqual(view.plugin_status(dict(r, crashed=True))[:2], ("Crashed", "bad"))
            self.assertEqual(view.plugin_status(dict(r, state="off", enabled=False))[:2], ("Off", "muted"))
        finally:
            entry["pinned"] = saved
            om._CACHE.clear()
        # any other file of the mod (another version) never says patched, whatever the status file says
        self.assertEqual(view.plugin_status(dict(r, effect="patched"))[:2], ("Loaded, no effect", "warn"))


class DesignedWindow(base.Tmp):
    """The window built hidden (test mode): never shown, never mapped."""

    def setUp(self):
        super().setUp()
        self.put("AOT3.exe", "MZ")
        self.put("dinput8.dll", base.read_bytes(base.LOADER))

    def make_app(self, **kw):
        app = super().make_app(**kw)
        app.opened = []
        app.open_path = lambda p: app.opened.append(p)             # nothing may open Explorer while a test runs
        return app

    def two_part_mod(self):
        folder = os.path.join(self.mods, "two-parts")
        self.put("parts.json", json.dumps({"format": 1, "parts": [{"name": "alpha", "script": "a.py", "port": 8921},
                                                                  {"name": "beta", "script": "b.py", "port": 8922}]}), folder)
        self.put("release.json", json.dumps({"name": "Two Parts", "version": "1.2", "description": "Does two things at once."}), folder)
        self.put("a.py", "", folder)
        self.put("b.py", "", folder)

    def find(self, widget, cls, text):
        out = [widget] if isinstance(widget, cls) and str(widget.cget("text")) == text else []
        for c in widget.winfo_children():
            out += self.find(c, cls, text)
        return out

    # ------------------------------------------------------------ tabs
    def test_the_tabs_have_plain_names_in_two_groups_and_open_on_the_overview(self):
        app = self.make_app()
        self.assertEqual(list(app.pages), ["Overview", "Mods", "Log", "Settings", "Keys", "Game data", "Watches", "Export"])
        self.assertEqual(app.current.title, "Overview")
        self.assertEqual([t for t, p in app.pages.items() if p.advanced], ["Game data", "Watches", "Export"])
        self.assertEqual(list(app.pills), list(app.pages))
        self.assertTrue(app.pills["Overview"].selected)
        for page in app.pages.values():
            self.assertTrue(page.blurb, page.title)
        self.assertEqual(cfg.BY_KEY[("GUI", "StartTab")].default, "Overview")
        self.assertFalse(app.visible)

    # ------------------------------------------------------------ the overview
    def test_the_overview_answers_is_it_working_and_its_buttons_do_what_they_say(self):
        shutil_copy(LAUNCHER_DLL, os.path.join(self.game, "plugins", "aot3_launcher.dll"))
        shutil_copy(LAUNCHER_DLL, os.path.join(self.game, "plugins", "broken.dll"))
        self.put("aot3_modloader.status.json", json.dumps({"version": 1, "phase": "done", "plugins": [
            {"file": "plugins\\aot3_launcher.dll", "kind": "plugin", "state": "loaded", "error": 0, "init": True},
            {"file": "plugins\\broken.dll", "kind": "plugin", "state": "failed", "error": 126, "init": False}]}))
        app = self.make_app(pages=["Overview", "Mods"])
        app.handle(("health", {}, 1234))
        page = app.pages["Overview"]
        app.show_page("Overview")
        app.root.update()
        texts = base.texts_of(page.frame)
        self.assertIn("One problem to fix", texts)
        self.assertIn("Broken could not start", texts)
        self.assertTrue(any("Visual C++" in t for t in texts))
        self.assertIn("How to add a mod", texts)
        self.assertEqual(app.summary["stats"]["problems"], 1)
        for text, expect in (("The game folder", self.game), ("The plugins folder", os.path.join(self.game, "plugins")),
                             ("The mods folder", self.mods), ("The crash folder", self.paths.crashdumps)):
            app.opened.clear()
            self.find(page.frame, ui.Btn, text)[0]._click()
            self.assertEqual(app.opened, [expect], text)
        self.assertTrue(os.path.isdir(self.paths.crashdumps))             # made so the button never opens nothing
        self.find(page.frame, ui.Btn, "Show it on the Mods tab")[0]._click()
        self.assertEqual(app.current.title, "Mods")
        self.assertFalse(app.visible)

    # ------------------------------------------------------------ the mods tab
    def test_the_mods_tab_has_a_card_per_mod_plugin_and_other_mod(self):
        self.two_part_mod()
        shutil_copy(LAUNCHER_DLL, os.path.join(self.game, "plugins", "aot3_launcher.dll"))
        self.put(OUTSIDE, FOREIGN)
        app = self.make_app(pages=["Mods"])
        app.handle(("health", {8921: True, 8922: True}, 1234))
        app.show_page("Mods")
        app.root.update()
        page = app.pages["Mods"]
        self.assertEqual(sorted(page.rows), sorted(["m:two-parts", "p:plugins\\aot3_launcher.dll", "p:" + OUTSIDE]))
        texts = base.texts_of(page.sf.inner)
        self.assertIn("Two Parts", texts)
        self.assertIn("Does two things at once.", texts)
        self.assertTrue({"AOT3 Launcher", "ThaiMod"} <= set(texts))
        page.cards["m:two-parts"][0].chev.event_generate("<Button-1>")
        self.assertEqual((texts.count("Running"), page.open), (1, {"m:two-parts"}))  # the plugin says Loaded or New. One click opens
        self.assertEqual([page.jumps[n].cget("text") for n in ("Mods", "Plugins", "Other mods")], ["Mods  1", "Plugins  1", "Other mods  1"])

    def test_the_switch_of_a_mod_writes_mods_txt_for_all_its_parts(self):
        self.two_part_mod()
        app = self.make_app(pages=["Mods"])
        app.show_page("Mods")
        page = app.pages["Mods"]
        card = next(c for c in app.data["cards"] if c["folder"] == "two-parts")
        page.flip_mod(card)
        txt = base.read_text(os.path.join(self.mods, "mods.txt"))
        self.assertIn("alpha : 0", txt)
        self.assertIn("beta : 0", txt)
        card = next(c for c in app.data["cards"] if c["folder"] == "two-parts")
        self.assertFalse(card["enabled"])
        page.flip_mod(card)
        self.assertIn("alpha : 1", base.read_text(os.path.join(self.mods, "mods.txt")))

    def test_the_load_choice_of_another_mod_is_two_buttons_and_writes_the_ini(self):
        self.put(OUTSIDE, FOREIGN)
        app = self.make_app(pages=["Mods"])
        app.show_page("Mods")
        page = app.pages["Mods"]
        iid = "p:" + OUTSIDE
        texts = base.texts_of(page.sf.inner)
        self.assertIn(view.LOAD_NORMAL, texts)
        self.assertIn(view.LOAD_EARLY, texts)
        self.assertIn(view.LOAD_HELP, texts)
        self.assertEqual(page.seg.value, "late")                       # the default of plugins\dinput8
        self.assertNotIn("Use the default", texts)
        page.seg.command("early")                                       # a click on the second button
        self.assertIn(OUTSIDE + " = early", base.read_text(self.paths.outside_ini))
        self.assertEqual(page.seg.value, "early")
        self.assertIn("Use the default", base.texts_of(page.sf.inner))
        self.assertIn("input goes through it", " ".join(base.texts_of(page.sf.inner)))
        self.find(page.sf.inner, ui.Btn, "Use the default")[0]._click()
        self.assertNotIn(OUTSIDE, base.read_text(self.paths.outside_ini))
        self.assertEqual(page.seg.value, "late")
        # the switch turns it off and on again
        page.flip_plugin(page.rows[iid][1])
        self.assertIn("-dinput8.dll", base.read_text(self.paths.load_order))
        self.assertTrue(any("Switched off" in t for t in base.texts_of(page.sf.inner)))
        page.flip_plugin(page.rows[iid][1])
        self.assertNotIn("-dinput8.dll", base.read_text(self.paths.load_order))
        # its author ships it switched off: the player's switch wins
        with open(os.path.join(self.paths.game, ui.mods.manifest_rel(OUTSIDE)), "w", encoding="utf-8") as f:
            f.write("[AOT3Mod]\nLoad = off\n")
        page.refresh()
        page.flip_plugin(page.rows[iid][1])
        self.assertIn(OUTSIDE + " = late", base.read_text(self.paths.outside_ini))
        self.assertFalse(app.visible)

    def test_without_a_game_folder_the_mods_tab_says_so(self):
        from mlui_paths import Paths
        paths = Paths(game=None, mods=self.mods, home=os.path.join(self.tmp, "nohome"))
        self.paths = paths
        with mock.patch.dict(os.environ, {"AOT3_GAME_DIR": ""}):
            app = self.make_app(pages=["Overview", "Mods"])
        app.show_page("Mods")
        self.assertTrue(any("No game folder was found" in t for t in base.texts_of(app.pages["Mods"].sf.inner)))
        app.show_page("Overview")
        self.assertIn("The game folder was not found", base.texts_of(app.pages["Overview"].sf.inner))
        app.open_folder(None)
        self.assertEqual(app.opened, [])

    # ------------------------------------------------------------ the help card

    def test_escape_closes_the_help_before_it_hides_the_window(self):
        app = self.make_app(pages=())
        app.visible = True
        hidden = []
        app.hide = lambda: hidden.append(1)

        def press(sequence):
            """Run the Tk binding of a key the way Tk does (a generated key event is dropped by a window without the focus)."""
            script = app.root.bind_all(sequence)
            self.assertTrue(script, sequence)
            fields = {"%W": ".", "%T": "2", "%K": "Escape", "%A": "{}", "%E": "0"}
            try:
                app.root.tk.eval(re.sub(r"%[#bfhkstwxyAEKNWTXYD]", lambda m: fields.get(m.group(0), "0"), script))
            except TclError as exc:
                self.assertIn("break", str(exc))
        app.show_howto()
        press("<Escape>")
        self.assertIsNone(app.overlay)
        self.assertEqual(hidden, [])
        press("<Escape>")
        self.assertEqual(hidden, [1])
        press("<F1>")
        self.assertIsNotNone(app.overlay)
        app.visible = False

    # ------------------------------------------------------------ the theme

    def test_tree_columns_stay_inside_the_tree_when_it_narrows(self):
        """A Treeview keeps its column widths when it gets narrower, so fit_columns shares the room among the stretching columns."""
        for dpi in (1.0, 1.5):
            app = self.make_app(pages=(), dpi=dpi)
            th = app.th
            f, tree = ui.scrolled_tree(app.root, th, ("a", "b", "c"), ("A", "B", "C"), (300, 400, 80), show="tree headings", stretch=["b"])
            tree.column("#0", width=th.u(300), stretch=True)
            for width in (th.u(1200), th.u(700), th.u(520), th.u(300)):
                tree.fit_columns(type("E", (), {"width": width})())
                total = sum(int(tree.column(c, "width")) for c in ("#0", "a", "b", "c"))
                if width >= th.u(520):                  # room for the fixed columns and the minimum of the stretching ones
                    self.assertLessEqual(total, width, (dpi, width))
                for c in ("#0", "b"):
                    self.assertGreaterEqual(int(tree.column(c, "width")), th.u(60), (dpi, width, c))
            self.assertEqual(int(tree.column("c", "width")), th.u(80), "a column that does not stretch keeps its width")
            f.destroy()

    def test_showing_the_window_draws_only_what_changed(self):
        self.two_part_mod()
        self.put("release.json", json.dumps({"name": "Still", "version": "1"}), os.path.join(self.mods, "still"))
        self.put("parts.json", json.dumps({"format": 1, "parts": [{"name": "gamma", "script": "g.py", "port": 8923}]}), os.path.join(self.mods, "still"))
        app = self.make_app(pages=["Overview", "Mods"])
        app.game_pid, app.health = 4711, {8921: True, 8922: True, 8923: True}
        app.show_page("Mods")
        page = app.pages["Mods"]
        cards = {k: v[0] for k, v in page.cards.items()}
        page.on_window_shown()
        self.assertEqual({k: v[0] for k, v in page.cards.items()}, cards, "nothing changed, so it stands as it was")
        app.health = {8921: False, 8922: True, 8923: True}
        page.on_window_shown()
        now = {k: v[0] for k, v in page.cards.items()}
        self.assertIsNot(now["m:two-parts"], cards["m:two-parts"], "a part of this mod went down")
        self.assertEqual([w for w in now["m:two-parts"].master.pack_slaves()], [v for k, v in now.items() if k.startswith("m:")], "in its old place")
        self.assertIs(now["m:still"], cards["m:still"], "this one did not change")
        now["m:two-parts"].switch.set(not now["m:two-parts"].switch.value)          # a click that could not be carried out
        app.refresh_data()
        page.render()
        self.assertEqual(page.cards["m:two-parts"][0].switch.value, bool(app.data["cards"][[cd["folder"] for cd in app.data["cards"]].index("two-parts")]["enabled"]))
        app.show_page("Overview")
        page, first = app.pages["Overview"], app.pages["Overview"].badge
        page.on_window_shown()
        self.assertIs(page.badge, first)
        app.game_pid = None
        page.on_window_shown()
        self.assertIsNot(page.badge, first)

    def test_the_overview_sentence_keeps_its_room_in_the_smallest_window(self):
        app = self.make_app(pages=["Overview"], dpi=1.0)
        app.show_page("Overview")
        page = app.pages["Overview"]
        hero = page.badge.master.master
        for w, side in ((726, "bottom"), (1260, "right"), (726, "bottom")):       # the card's width at 1060 and at 1600 pixels
            hero.event_generate("<Configure>", width=w, height=200)
            self.assertEqual(page.stats.pack_info()["side"], side, w)


def shutil_copy(src, dst):
    if not os.path.exists(src):
        raise unittest.SkipTest("the built plugin %s is not there" % src)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)
