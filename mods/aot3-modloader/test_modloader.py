"""Tests for AOT3 Mod Loader (dinput8.dll), with no game.

1. src\\test_loader.cpp: the rules of src\\loader_rules.h (order, load_order.txt, classification from file bytes, JSON).
2. A stand-in game: a throwaway folder with a copy of python.exe (the "game"), the built loader as dinput8.dll beside it and a
   plugins folder full of fakes built from src\\test_fake_plugin.cpp: an early plugin, ordinary plugins, a foreign dinput8 proxy
   named dinput8.dll as is, a DLL whose DllMain fails, junk, an old AOT3 Hook dinput8.dll, a copy of the loader, .asi files in
   the game folder and in scripts\\, and a load_order.txt. A child Python loads the loader the way the game's import does,
   then calls DirectInput8Create, then waits for the worker. The events the fakes write, the log and the status file must
   show the rules in the README.
3. The same stand-in with the real plugins (aot3_hook.dll, aot3_ai.dll, aot3_launcher.dll is covered by its own tests).
4. Optional: THAIMOD's dinput8.dll (read from its zip in downloads) placed in plugins as is.

Nothing here starts the game or touches the game folder.
Needs Visual Studio 2022 Community (skipped without it).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
import glob
import json
import shutil
import struct
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
MODS = os.path.dirname(HERE)
SRC = os.path.join(HERE, "src")
LOADER = os.path.join(HERE, "dinput8.dll")
HOOK = os.path.join(MODS, "aot3-hook", "aot3_hook.dll")
AI = os.path.join(MODS, "aot3-ai-plugin", "aot3_ai.dll")
OLD_HOOK = os.path.join(os.path.dirname(MODS), "prototype", "focusmod", "v27", "dinput8.dll")
THAI_ZIP = os.path.join(os.path.dirname(MODS), "downloads", "nexus-mod5-thaimod-1.1", "*.zip")
REAL_STUTTER_SHA = "907eed43c0eaceca8f4af4346897587c5a98783a0c0315f23baee10b14cabc42"      # Stutter Reduction 1.0, the one file the loader runs a patch for
FAKES = {"early": "/DFAKE_EARLY", "proxy": "/DFAKE_PROXY", "plain": "", "fail": "/DFAKE_FAIL",
         "proxy_pass": "/DFAKE_PROXY /DFAKE_PROXY_PASS", "proxy_bare": "/DFAKE_PROXY /DFAKE_PROXY_BARE",
         "proxy_crash": "/DFAKE_PROXY /DFAKE_PROXY_CRASH", "crash_main": "/DFAKE_CRASH_MAIN", "crash_init": "/DFAKE_CRASH_INIT",
         "early_crash": "/DFAKE_EARLY /DFAKE_CRASH_MAIN",
         "throw_init": "/DFAKE_THROW_INIT", "slow_init": "/DFAKE_SLOW_INIT", "gfx": "/DFAKE_GFX",
         "patchproxy": "/DFAKE_PROXY /DFAKE_PATCHPROXY", "patchproxy_other": "/DFAKE_PROXY /DFAKE_PATCHPROXY /DFAKE_OTHER_BUILD"}

sys.path.insert(0, os.path.dirname(HERE))
from aot3_cppcache import make, mapping_exists, needs_studio, python_host, read_log, run_hidden, scratch  # noqa: E402

CHILD = r'''
import ctypes, json, os, sys, time
from ctypes import wintypes
game = os.path.dirname(sys.executable)
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.SetErrorMode(0x0001 | 0x0002 | 0x8000)   # a crash never shows a Windows error box
k.GetModuleHandleW.restype = ctypes.c_void_p
k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]

def events():
    try:
        with open(os.path.join(game, "events.txt")) as f:
            return [l.split()[:2] for l in f if l.strip()]
    except OSError:
        return []
k.SetUnhandledExceptionFilter.restype = ctypes.c_void_p
k.SetUnhandledExceptionFilter.argtypes = [ctypes.c_void_p]
filter_before = k.SetUnhandledExceptionFilter(None)
k.SetUnhandledExceptionFilter(filter_before)
loader = ctypes.WinDLL(sys.argv[1])
out = {"version": loader.AOT3Loader_Version(), "after_load": events()}
if os.environ.get("AOT3_TEST_DI_AFTER_DONE"):
    # the game asks for DirectInput only after the loader's worker is done (its last status write is behind us)
    for _ in range(100):
        time.sleep(0.1)
        try:
            with open(os.path.join(game, "aot3_modloader.status.json"), encoding="utf-8") as f:
                if json.load(f).get("phase") == "done":
                    break
        except (OSError, ValueError):
            pass
    out["done_before_di"] = True
wait_event = os.environ.get("AOT3_TEST_DI_AFTER_EVENT")
if wait_event:
    # the game asks for DirectInput while a plugin is inside the call named by that event (its init, say)
    for _ in range(200):
        if any(e[0] == wait_event for e in events()):
            break
        time.sleep(0.02)
    out["event_before_di"] = any(e[0] == wait_event for e in events())
class GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]
iid = GUID(0xBF798031, 0x483A, 0x4DA2, (ctypes.c_ubyte * 8)(0xAA, 0x99, 0x5D, 0x64, 0xED, 0x36, 0x97, 0x00))
fn = loader.DirectInput8Create
fn.restype = ctypes.c_long
fn.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
obj = ctypes.c_void_p()
hr = fn(k.GetModuleHandleW(None), 0x0800, ctypes.byref(iid), ctypes.byref(obj), None)
out["hr"] = hr & 0xFFFFFFFF
out["object"] = bool(obj.value)
out["after_di"] = events()
extra = int(os.environ.get("AOT3_TEST_DI_CALLS", "1")) - 1
for _ in range(extra):
    obj2 = ctypes.c_void_p()
    out["hr_last"] = fn(k.GetModuleHandleW(None), 0x0800, ctypes.byref(iid), ctypes.byref(obj2), None) & 0xFFFFFFFF
    out["object_last"] = bool(obj2.value)
st = os.path.join(game, "aot3_modloader.status.json")
for _ in range(100):
    time.sleep(0.1)
    try:
        with open(st, encoding="utf-8") as f:
            doc = json.load(f)
        if doc.get("phase") == "done":
            break
    except (OSError, ValueError):
        pass
time.sleep(0.3)
out["final"] = events()
loader.AOT3Loader_PluginState.argtypes = [wintypes.LPCWSTR]
out["state_b"] = loader.AOT3Loader_PluginState("b_plain.dll")
out["state_fail"] = loader.AOT3Loader_PluginState("plugins\\g_fail.dll")
out["state_none"] = loader.AOT3Loader_PluginState("nothing.dll")
out["filter_untouched"] = k.SetUnhandledExceptionFilter(filter_before) == filter_before
for name in sys.argv[2:]:
    h = k.GetModuleHandleW(os.path.join(game, name))
    out["loaded:" + name] = bool(h)
    if h and name.endswith("aot3_hook.dll"):
        out["hook_version"] = ctypes.CDLL(name, handle=h).AOT3Hook_Version()
print(json.dumps(out), flush=True)
'''

# Loads the loader, waits for its worker (which sets up the crash dumps), then crashes a new thread with no handler, the way
# a game crash reaches the unhandled exception filter. The Windows error box is switched off for this process.
CRASH_CHILD = r'''
import ctypes, json, os, sys, time
from ctypes import wintypes
game = os.path.dirname(sys.executable)
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.SetErrorMode(0x0001 | 0x0002 | 0x8000)
loader = ctypes.WinDLL(sys.argv[1])
st = os.path.join(game, "aot3_modloader.status.json")
for _ in range(100):
    time.sleep(0.1)
    try:
        with open(st, encoding="utf-8") as f:
            if json.load(f).get("phase") == "done":
                break
    except (OSError, ValueError):
        pass
print("ready", flush=True)
k.CreateThread.restype = ctypes.c_void_p
k.CreateThread.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
k.CreateThread(None, 0, ctypes.c_void_p(0x10), None, 0, None)
time.sleep(20)
print("still alive", flush=True)
'''


def pe_export_rvas(path):
    """{export name: rva} of an x64 DLL, read from the file (the fake patch proxy exports FakeGate and FakePatch for this)."""
    with open(path, "rb") as f:
        d = f.read()
    pe = struct.unpack_from("<I", d, 0x3C)[0]
    nsec, optsize = struct.unpack_from("<H", d, pe + 6)[0], struct.unpack_from("<H", d, pe + 20)[0]
    opt = pe + 24
    exp_rva = struct.unpack_from("<I", d, opt + 112)[0]
    secs = [struct.unpack_from("<IIII", d, opt + optsize + i * 40 + 8) for i in range(nsec)]    # vsize, va, rawsize, rawptr

    def off(rva):
        for vsize, va, raw, ptr in secs:
            if va <= rva < va + max(vsize, raw):
                return ptr + rva - va
        raise ValueError(rva)
    e = off(exp_rva)
    count, funcs, names, ords = struct.unpack_from("<IIII", d, e + 24)[0], struct.unpack_from("<I", d, e + 28)[0], \
        struct.unpack_from("<I", d, e + 32)[0], struct.unpack_from("<I", d, e + 36)[0]
    out = {}
    for i in range(count):
        name_rva = struct.unpack_from("<I", d, off(names) + i * 4)[0]
        n = off(name_rva)
        name = d[n:d.index(b"\0", n)].decode("ascii")
        ordinal = struct.unpack_from("<H", d, off(ords) + i * 2)[0]
        out[name] = struct.unpack_from("<I", d, off(funcs) + ordinal * 4)[0]
    return out


@needs_studio
@unittest.skipUnless(os.path.exists(LOADER), "dinput8.dll (the loader) has not been built")
class LoaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = scratch(cls)
        xa_lib = os.path.join(cls.tmp, "xaudio2_9_by_ordinal.lib")
        cls.exe, cls.fake_game, *fakes = make(
            cls.tmp, SRC, ("test_loader.exe", "test_loader.cpp", "", ""),
            ("test_fake_game.exe", "test_fake_game.cpp", "/MT /D_CRT_SECURE_NO_WARNINGS", '"%s" ole32.lib dinput8.lib dxguid.lib user32.lib' % xa_lib),
            *(("fake_%s.dll" % name, "test_fake_plugin.cpp", flag, "kernel32.lib") for name, flag in FAKES.items()),
            before=['lib /nologo /MACHINE:X64 /DEF:"%s" /OUT:"%s"' % (os.path.join(SRC, "test_fake_game_xaudio2.def"), xa_lib)])
        cls.fakes = dict(zip(FAKES, fakes))
        cls.build_patch_loader()

    @classmethod
    def build_patch_loader(cls):
        """A second loader, built from a COPY of the source in which the one table entry (Stutter Reduction 1.0) names the stand in
        patch proxy instead: its sha256 and its two rvas only exist once the fake is built. The shipped source holds no test code."""
        import hashlib
        with open(cls.fakes["patchproxy"], "rb") as f:
            cls.fake_sha = hashlib.sha256(f.read()).hexdigest()
        rv = pe_export_rvas(cls.fakes["patchproxy"])
        out_dir = os.path.join(cls.tmp, "patch loader")
        src_copy = os.path.join(out_dir, "src")
        shutil.copytree(SRC, src_copy, ignore=shutil.ignore_patterns("build", "test_*"))
        rules = os.path.join(src_copy, "loader_rules.h")
        with open(rules, "r", encoding="utf-8", newline="") as f:
            text = f.read()
        real = '154112,\n          "%s", 0x1da0, 0x16c0' % REAL_STUTTER_SHA
        real = real.replace("\n", "\r\n" if "\r\n" in text else "\n")
        assert text.count(real) == 1, "the Stutter Reduction table entry of loader_rules.h changed, update this test"
        with open(rules, "w", encoding="utf-8", newline="") as f:
            fake = '0,\n          "%s", 0x%x, 0x%x' % (cls.fake_sha, rv["FakeGate"], rv["FakePatch"])
            f.write(text.replace(real, fake.replace("\n", "\r\n" if "\r\n" in text else "\n")))
        cls.patch_loader, = make(out_dir, src_copy, ("dinput8.dll", "aot3_modloader.cpp", "", 'user32.lib kernel32.lib /link /DEF:"%s"' % (
            os.path.join(src_copy, "dinput8.def"))))

    # ---------------------------------------------------------------- helpers
    def game(self, files, ini="[loader]\ndelay_ms=300\n", order=None, hook_ini=None, loader=None):
        """A stand-in game folder. files maps a path relative to the game folder to a source file (or bytes)."""
        g = tempfile.mkdtemp(prefix="game ", dir=self.tmp)
        python_host(g, dinput8_dll=loader or LOADER, child_py=CHILD)
        os.makedirs(os.path.join(g, "plugins"))
        for rel, src in files.items():
            dst = os.path.join(g, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if isinstance(src, bytes):
                with open(dst, "wb") as f:
                    f.write(src)
            else:
                shutil.copy2(src, dst)
        if ini is not None:
            with open(os.path.join(g, "plugins", "aot3_modloader.ini"), "w", encoding="ascii") as f:
                f.write(ini)
        if order is not None:
            with open(os.path.join(g, "plugins", "load_order.txt"), "w", encoding="utf-8") as f:
                f.write(order)
        if hook_ini is not None:
            with open(os.path.join(g, "aot3hook.ini"), "w", encoding="ascii") as f:
                f.write(hook_ini)
        return g

    def mods_python(self, g):
        """The Python of the mods and crash_dump.py where the download puts them, so the loader writes dumps with its helper."""
        py, mod = os.path.join(g, "aot3mods", "runtime", "python"), os.path.join(g, "aot3mods", "mods", "aot3-modloader")
        os.makedirs(py)
        os.makedirs(mod)
        python_host(py)
        with open(os.path.join(py, "python%d%d._pth" % sys.version_info[:2]), "w", encoding="utf-8") as f:
            f.write("\n".join(os.path.join(sys.base_prefix, d) for d in ("Lib", "DLLs")))
        shutil.copy2(os.path.join(HERE, "crash_dump.py"), mod)

    def run_game(self, g, *check, di_calls=1, di_after_done=False, di_after_event=None):
        env = dict(os.environ)
        env["AOT3_TEST_DI_CALLS"] = str(di_calls)
        env.pop("AOT3_TEST_DI_AFTER_DONE", None)
        if di_after_done:
            env["AOT3_TEST_DI_AFTER_DONE"] = "1"
        env.pop("AOT3_TEST_DI_AFTER_EVENT", None)
        if di_after_event:
            env["AOT3_TEST_DI_AFTER_EVENT"] = di_after_event
        p = run_hidden([os.path.join(g, "python.exe"), os.path.join(g, "child.py"), os.path.join(g, "dinput8.dll")] + list(check), cwd=g, env=env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        report = json.loads(p.stdout.strip().splitlines()[-1])
        log = read_log(g, "aot3_modloader.log")
        status = json.loads(read_log(g, "aot3_modloader.status.json"))
        self.assertEqual(report["version"], 1)
        self.assertIn("AOT3 Mod Loader v1 loaded", log)
        return report, log, status

    # ---------------------------------------------------------------- 1. the rules
    def test_the_cpp_rule_tests_pass(self):
        out = run_hidden([self.exe])
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn(" 0 failed", out.stdout)

    def test_the_built_files_are_classified_right(self):
        def kind(path):
            return run_hidden([self.exe, "--classify", path]).stdout.strip()
        self.assertEqual(kind(LOADER), "loader-copy")
        self.assertEqual(kind(self.fakes["proxy"]), "dinput8-proxy")
        self.assertEqual(kind(self.fakes["early"]), "early")
        self.assertEqual(kind(self.fakes["plain"]), "plugin")
        if os.path.exists(HOOK):
            self.assertEqual(kind(HOOK), "early")
        if os.path.exists(AI):
            self.assertEqual(kind(AI), "plugin")
        if os.path.exists(OLD_HOOK):
            self.assertEqual(kind(OLD_HOOK), "old-hook")

    # ---------------------------------------------------------------- 2. the stand-in game
    def test_the_rules_in_a_stand_in_game(self):
        files = {
            "plugins\\a_early.dll": self.fakes["early"],
            "plugins\\b_plain.dll": self.fakes["plain"],
            "plugins\\dinput8.dll": self.fakes["proxy"],          # another mod's dinput8.dll, placed as is
            "plugins\\c_junk.dll": b"this is not a dll at all " * 10,
            "plugins\\e_loader_copy.dll": LOADER,
            "plugins\\f_off.dll": self.fakes["plain"],
            "plugins\\g_fail.dll": self.fakes["fail"],
            "plugins\\readme.txt": b"not a plugin",
            "z_root.asi": self.fakes["plain"],
            "scripts\\s_script.asi": self.fakes["plain"],
        }
        if os.path.exists(OLD_HOOK):
            files["plugins\\d_old_hook.dll"] = OLD_HOOK
        g = self.game(files, order="# test order\ns_script.asi\n-f_off.dll\nnot_there.dll\n")
        r, log, status = self.run_game(g)

        # early: the early plugin and the foreign proxy ran their DllMain while the loader loaded, nothing else did
        self.assertEqual(r["after_load"], [["attach", "a_early.dll"], ["attach", "dinput8.dll"], ["reserved-null", "dinput8.dll"]])
        # DirectInput went to System32, never through the proxy, and the early plugin got the object
        self.assertEqual(r["hr"], 0)
        self.assertTrue(r["object"])
        self.assertIn(["di", "a_early.dll"], r["after_di"])
        self.assertNotIn("proxy-create-called", [e[0] for e in r["final"]])
        # late: load_order.txt first, then the default order, init on each, the object replayed to late plugins
        late = [e for e in r["final"][len(r["after_di"]):]]
        attaches = [e[1] for e in late if e[0] == "attach"]
        self.assertEqual(attaches, ["s_script.asi", "b_plain.dll", "g_fail.dll", "z_root.asi"])
        self.assertEqual(late[0], ["init-v1", "a_early.dll"])        # the early plugin's init comes first, on the worker
        for name in ("b_plain.dll", "s_script.asi", "z_root.asi"):
            self.assertIn(["init-v1", name], late)
            self.assertIn(["di", name], late)
        self.assertNotIn("f_off.dll", [e[1] for e in r["final"]])
        self.assertNotIn("e_loader_copy.dll", [e[1] for e in r["final"]])
        self.assertNotIn("d_old_hook.dll", [e[1] for e in r["final"]])
        # the log and the status file
        self.assertIn("plugin failed to load: plugins\\g_fail.dll (plugin), error 1114, going on", log)
        self.assertIn("load_order.txt names not_there.dll", log)
        self.assertIn("not loaded: plugins\\c_junk.dll (not-a-dll)", log)
        self.assertIn("plugins done: 5 loaded, 1 failed", log)
        by = {p["file"]: p for p in status["plugins"]}
        self.assertEqual(status["phase"], "done")
        self.assertEqual(by["plugins\\a_early.dll"]["kind"], "early")
        self.assertTrue(by["plugins\\a_early.dll"]["init"])
        self.assertEqual(by["plugins\\dinput8.dll"]["kind"], "dinput8-proxy")
        self.assertEqual(by["plugins\\dinput8.dll"]["state"], "loaded")
        self.assertFalse(by["plugins\\dinput8.dll"]["init"])
        self.assertEqual(by["plugins\\dinput8.dll"]["mode"], "early")           # a proxy directly in plugins\\ keeps running as it always did
        self.assertEqual(by["plugins\\dinput8.dll"]["mode_source"], "default")
        self.assertFalse(by["plugins\\dinput8.dll"]["chained"])
        self.assertIn("another copy of AOT3 Mod Loader (v1), skipped", by["plugins\\e_loader_copy.dll"]["note"])
        self.assertEqual(by["plugins\\g_fail.dll"]["state"], "failed")
        self.assertEqual(by["plugins\\g_fail.dll"]["error"], 1114)
        self.assertEqual(by["plugins\\f_off.dll"]["state"], "off")
        self.assertEqual(by["plugins\\e_loader_copy.dll"]["state"], "skipped")
        self.assertEqual(by["plugins\\c_junk.dll"]["kind"], "not-a-dll")
        if os.path.exists(OLD_HOOK):
            self.assertEqual(by["plugins\\d_old_hook.dll"]["kind"], "old-hook")
            self.assertEqual(by["plugins\\d_old_hook.dll"]["state"], "skipped")
        self.assertNotIn("plugins\\readme.txt", by)
        self.assertEqual(r["state_b"], 1)
        self.assertEqual(r["state_fail"], -1)
        self.assertEqual(r["state_none"], -2)

    def test_no_plugins_folder_and_switched_off(self):
        g = self.game({}, ini=None)
        shutil.rmtree(os.path.join(g, "plugins"))
        r, log, status = self.run_game(g)
        self.assertEqual(r["hr"], 0)
        self.assertEqual(status["plugins"], [])
        self.assertIn("0 candidate files", log)
        g = self.game({"plugins\\b_plain.dll": self.fakes["plain"]}, ini="[loader]\nenabled=0\n")
        r, log, status = self.run_game(g)
        self.assertEqual(r["hr"], 0)
        self.assertEqual(r["final"], [])
        self.assertIn("EnablePlugins=0 (plugins\\aot3_modloader.ini)", log)
        self.assertEqual(status["phase"], "done")
        self.assertEqual(status["settings"], "plugins\\aot3_modloader.ini")

    # ---------------------------------------------------------------- ModLoader-settings.ini, command line, crash dumps
    def settings(self, g, text):
        with open(os.path.join(g, "ModLoader-settings.ini"), "w", encoding="utf-8") as f:
            f.write(text)

    def test_the_settings_file_wins_over_the_old_ini(self):
        files = {"z_root.asi": self.fakes["plain"], "plugins\\b_plain.dll": self.fakes["plain"]}
        g = self.game(files, ini="[loader]\nenabled=1\nasi=1\ndelay_ms=5000\n")
        self.settings(g, "; comment\n[Plugins]\nDelayMs = 200 ; short\nLoadAsi = false\n")
        r, log, status = self.run_game(g)
        self.assertEqual(status["settings"], "ModLoader-settings.ini")
        self.assertEqual([p["file"] for p in status["plugins"]], ["plugins\\b_plain.dll"])
        self.assertIn(["attach", "b_plain.dll"], r["final"])
        # a key the new file does not name still comes from the old ini, here EnablePlugins from enabled=0
        g = self.game({"plugins\\b_plain.dll": self.fakes["plain"]}, ini="[loader]\nenabled=0\n")
        self.settings(g, "[Plugins]\nDelayMs=100\n")
        r, log, status = self.run_game(g)
        self.assertEqual(r["final"], [])
        g = self.game({"plugins\\b_plain.dll": self.fakes["plain"]}, ini=None)
        self.settings(g, "[General]\nEnablePlugins=0\n")
        r, log, status = self.run_game(g)
        self.assertEqual(r["final"], [])
        self.assertIn("EnablePlugins=0 (ModLoader-settings.ini)", log)

    def test_disable_modloader_on_the_command_line(self):
        g = self.game({"plugins\\b_plain.dll": self.fakes["plain"]})
        r, log, status = self.run_game(g, "--disable-modloader")
        self.assertEqual(r["hr"], 0)
        self.assertEqual(r["final"], [])
        self.assertIn("--disable-modloader on the command line", log)

    def crash(self, g):
        with open(os.path.join(g, "crash.py"), "w", encoding="utf-8") as f:
            f.write(CRASH_CHILD)
        return run_hidden([os.path.join(g, "python.exe"), os.path.join(g, "crash.py"), os.path.join(g, "dinput8.dll")], cwd=g)

    def test_a_crash_writes_a_dump_with_and_without_the_python_of_the_mods(self):
        for helper in (True, False):
            with self.subTest(helper=helper):
                g = self.game({"plugins\\b_plain.dll": self.fakes["plain"]})
                if helper:
                    self.mods_python(g)
                p = self.crash(g)
                self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
                self.assertIn("ready", p.stdout)
                dump, = glob.glob(os.path.join(g, "aot3mods", "crashdumps", "crash_*.dmp"))
                with open(dump, "rb") as f:
                    self.assertEqual(f.read(4), b"MDMP")
                log = read_log(g, "aot3_modloader.log")
                self.assertIn("crash dumps on (small)", log)
                self.assertIn("crash: exception 0xc0000005, small dump written to", log)
                self.assertEqual("written from inside the game" in log, not helper, log)
                with open(os.path.join(g, "aot3_modloader.status.json"), encoding="utf-8") as f:
                    self.assertTrue(json.load(f)["crash_dumps"])

    def test_with_dumps_off_a_dllmain_crash_promises_no_dump(self):
        # audit of 12 Dec 2026: the log said a dump "follows once the loader has started its worker" with dumps switched off
        g = self.game({"plugins\\a_early_crash.dll": self.fakes["early_crash"], "plugins\\b_plain.dll": self.fakes["plain"]})
        self.settings(g, "[CrashDump]\nEnableDumping=0\n")
        r, log, status = self.run_game(g)
        self.assertRegex(log, r"plugins\\a_early_crash.dll crashed in its DllMain")
        self.assertNotIn("follows once the loader has started its worker", log)
        self.assertEqual(glob.glob(os.path.join(g, "aot3mods", "crashdumps", "*.dmp")), [])

    # ---------------------------------------------------------------- other mods' dinput8.dll: folder, modes, chain, crashes
    def outside(self, g, text):
        with open(os.path.join(g, "plugins", "outside_mods.ini"), "w", encoding="utf-8") as f:
            f.write(text)

    def manifest(self, g, rel, text):
        with open(os.path.join(g, rel), "w", encoding="utf-8") as f:
            f.write(text)

    def by_file(self, status):
        return {p["file"]: p for p in status["plugins"]}

    def count(self, events, what):
        return [e[1] for e in events if e[0] == what]

    def test_the_dinput8_folder_loads_late_and_unchained_unless_asked(self):
        g = self.game({"plugins\\dinput8\\Foo\\dinput8.dll": self.fakes["proxy_pass"],
                       "plugins\\dinput8\\bar_mod.dll": self.fakes["proxy_pass"]})
        r, log, status = self.run_game(g)
        by = self.by_file(status)
        for rel in ("plugins\\dinput8\\Foo\\dinput8.dll", "plugins\\dinput8\\bar_mod.dll"):
            self.assertEqual(by[rel]["kind"], "dinput8-proxy")
            self.assertEqual(by[rel]["state"], "loaded")
            self.assertEqual(by[rel]["mode"], "late")
            self.assertEqual(by[rel]["mode_source"], "default")
            self.assertFalse(by[rel]["chained"])
            self.assertIn("loaded late like a plugin", by[rel]["note"])
            self.assertIn("Set it to early", by[rel]["note"])               # a late file is not early yet, so this advice is right
        self.assertEqual(r["after_load"], [], "nothing of another mod runs inside the loader's DllMain")
        self.assertEqual(self.count(r["final"], "attach"), ["bar_mod.dll", "dinput8.dll"])         # sorted by path, on the worker
        self.assertEqual(self.count(r["final"], "proxy-create-called"), [], "late files are not chained")
        self.assertEqual(r["hr"], 0)
        self.assertTrue(r["object"])
        self.assertEqual(self.count(r["final"], "reserved-null"), ["bar_mod.dll", "dinput8.dll"])

    def test_the_chain_calls_every_early_file_in_the_load_order_and_the_first_object_wins(self):
        files = {"plugins\\dinput8\\B_second\\dinput8.dll": self.fakes["proxy_pass"],
                 "plugins\\dinput8\\A_first\\dinput8.dll": self.fakes["proxy_pass"],
                 "plugins\\dinput8\\C_fails.dll": self.fakes["proxy"],
                 "plugins\\b_plain.dll": self.fakes["plain"]}
        g = self.game(files)
        self.outside(g, "[LoadMode]\nplugins\\dinput8\\A_first\\dinput8.dll = early\nplugins\\dinput8\\B_second\\dinput8.dll = early\n"
                        "C_fails.dll = early\n")
        r, log, status = self.run_game(g)
        # all three ran in DllMain, in the order of the list, before the game created DirectInput
        self.assertEqual(self.count(r["after_load"], "attach"), ["dinput8.dll", "dinput8.dll", "C_fails.dll"])
        self.assertEqual(self.count(r["after_di"], "proxy-create-called"), ["dinput8.dll", "dinput8.dll", "C_fails.dll"])
        self.assertEqual(r["hr"], 0)
        self.assertTrue(r["object"])
        by = self.by_file(status)
        for rel in files:
            if rel.startswith("plugins\\dinput8"):
                self.assertEqual(by[rel]["mode"], "early")
                self.assertEqual(by[rel]["mode_source"], "outside_mods.ini")
                self.assertTrue(by[rel]["chained"], rel)
        self.assertRegex(log, r"DirectInput8Create chain: plugins\\dinput8\\A_first\\dinput8.dll gave the object, "
                              r"plugins\\dinput8\\B_second\\dinput8.dll hooked in, plugins\\dinput8\\C_fails.dll failed 0x777,")
        self.assertIn("(through 3 other mods)", log)
        self.assertIn(["di", "b_plain.dll"], r["final"])                       # our plugins still get the object the chain returned

    def test_when_every_chained_file_fails_windows_answers_and_the_game_never_notices(self):
        g = self.game({"plugins\\dinput8\\C_fails.dll": self.fakes["proxy"]})
        self.outside(g, "[LoadMode]\nC_fails.dll = early\n")
        r, log, status = self.run_game(g)
        self.assertEqual(self.count(r["after_di"], "proxy-create-called"), ["C_fails.dll"])
        self.assertEqual(r["hr"], 0)
        self.assertTrue(r["object"])
        self.assertIn("(System32)", log)

    def test_a_manifest_can_ask_for_early_and_the_player_overrides_it(self):
        g = self.game({"plugins\\dinput8\\fixer.dll": self.fakes["proxy_pass"], "plugins\\dinput8\\other.dll": self.fakes["proxy_pass"]})
        self.manifest(g, "plugins\\dinput8\\fixer.aot3.ini", "[AOT3Mod]\nName=Fixer\nLoad=early\n")
        self.manifest(g, "plugins\\dinput8\\other.aot3.ini", "[AOT3Mod]\nLoad=early\n")
        self.outside(g, "[LoadMode]\nother.dll = late\n")
        r, log, status = self.run_game(g)
        by = self.by_file(status)
        fx = by["plugins\\dinput8\\fixer.dll"]
        self.assertEqual((fx["mode"], fx["mode_source"], fx["chained"]), ("early", "manifest", True))
        ot = by["plugins\\dinput8\\other.dll"]
        self.assertEqual((ot["mode"], ot["mode_source"], ot["chained"]), ("late", "outside_mods.ini", False))
        self.assertEqual(self.count(r["after_load"], "attach"), ["fixer.dll"])
        self.assertEqual(self.count(r["after_di"], "proxy-create-called"), ["fixer.dll"])

    def test_off_in_the_ini_or_in_load_order_loads_nothing_and_says_why(self):
        g = self.game({"plugins\\dinput8\\one.dll": self.fakes["proxy_pass"], "plugins\\dinput8\\two.dll": self.fakes["proxy_pass"],
                       "plugins\\b_plain.dll": self.fakes["plain"]}, order="-two.dll\n")
        self.outside(g, "[LoadMode]\none.dll = off\n")
        r, log, status = self.run_game(g)
        by = self.by_file(status)
        self.assertEqual(by["plugins\\dinput8\\one.dll"]["state"], "off")
        self.assertEqual(by["plugins\\dinput8\\one.dll"]["note"], "switched off in outside_mods.ini")
        self.assertEqual(by["plugins\\dinput8\\two.dll"]["state"], "off")
        self.assertEqual(by["plugins\\dinput8\\two.dll"]["kind"], "dinput8-proxy")
        self.assertEqual(by["plugins\\dinput8\\two.dll"]["note"], "switched off in load_order.txt")
        self.assertEqual(self.count(r["final"], "attach"), ["b_plain.dll"])

    def test_a_proxy_directly_in_plugins_still_runs_early_unchained_and_can_be_chained_by_choice(self):
        g = self.game({"plugins\\dinput8.dll": self.fakes["proxy_pass"]})
        r, log, status = self.run_game(g)
        self.assertEqual(r["after_load"], [["attach", "dinput8.dll"], ["reserved-null", "dinput8.dll"]])
        self.assertEqual(self.count(r["final"], "proxy-create-called"), [])
        # The note told a file that is already early to "set it to early". It says what is true and names the other choice
        note = self.by_file(status)["plugins\\dinput8.dll"]["note"]
        self.assertIn("loaded before the game as it always was", note)
        self.assertNotIn("Set it to early", note)
        self.assertIn("Loads early (hooked into input)", note)
        g = self.game({"plugins\\dinput8.dll": self.fakes["proxy_pass"]})
        self.outside(g, "[LoadMode]\ndinput8.dll = early\n")
        r, log, status = self.run_game(g)
        self.assertEqual(self.count(r["after_di"], "proxy-create-called"), ["dinput8.dll"])
        self.assertTrue(self.by_file(status)["plugins\\dinput8.dll"]["chained"])
        self.assertIn("called by DirectInput8Create", self.by_file(status)["plugins\\dinput8.dll"]["note"])

    # ---------------------------------------------------------------- a dinput8.dll that patches only when the game imports it
    # (Stutter Reduction, Nexus mod 17). Its DllMain patches when lpReserved is not NULL, which a LoadLibrary never gives. For the
    # one file the table knows (by sha256) the loader calls the file's own gate and then its patch once. The fake has the same shape.
    def patch_game(self, files, **kw):
        return self.game(files, loader=self.patch_loader, **kw)

    def steer(self, g, name):
        with open(os.path.join(g, name), "w") as f:
            f.write("x")

    def test_a_pinned_patch_proxy_gets_its_gate_then_its_patch_once_with_the_exe_as_argument(self):
        g = self.patch_game({"plugins\\dinput8.dll": self.fakes["patchproxy"], "plugins\\b_plain.dll": self.fakes["plain"]})
        r, log, status = self.run_game(g)
        want = [["attach", "dinput8.dll"], ["reserved-null", "dinput8.dll"], ["gate", "dinput8.dll"], ["gate-arg-ok", "dinput8.dll"],
                ["patch", "dinput8.dll"], ["patch-arg-ok", "dinput8.dll"]]
        self.assertEqual(r["after_load"], want, "the C runtime and DllMain ran once, then gate, then patch, all inside the loader's DllMain")
        for e in ("attach", "gate", "patch"):
            self.assertEqual(self.count(r["final"], e), ["dinput8.dll"] + (["b_plain.dll"] if e == "attach" else []), e)
        self.assertEqual(r["hr"], 0)
        self.assertTrue(r["object"])
        p = self.by_file(status)["plugins\\dinput8.dll"]
        self.assertEqual((p["state"], p["effect"], p["crashed"], p["chained"]), ("loaded", "patched", False, False))
        self.assertIn("Mod Loader ran its patch and the game is patched", p["note"])
        self.assertIn("patch proxy: plugins\\dinput8.dll (Stutter Reduction 1.0) gate said yes, patch applied to the game", log)
        self.assertEqual(self.by_file(status)["plugins\\b_plain.dll"]["effect"], "")

    def test_a_gate_that_says_no_changes_nothing_and_is_shown(self):
        g = self.patch_game({"plugins\\dinput8.dll": self.fakes["patchproxy"]})
        self.steer(g, "gate_no.txt")
        r, log, status = self.run_game(g)
        self.assertEqual(self.count(r["final"], "gate"), ["dinput8.dll"])
        self.assertEqual(self.count(r["final"], "patch"), [], "no patch after a gate that said no")
        p = self.by_file(status)["plugins\\dinput8.dll"]
        self.assertEqual((p["state"], p["effect"]), ("loaded", "refused"))
        self.assertIn("its check refused this game file", p["note"])
        self.assertIn("gate said no", log)
        self.assertNotIn("patch applied", log)

    def test_a_gate_or_patch_that_crashes_is_caught_and_the_other_plugins_still_load(self):
        for flag, step in (("gate_crash.txt", "gate"), ("patch_crash.txt", "patch")):
            g = self.patch_game({"plugins\\dinput8.dll": self.fakes["patchproxy"], "plugins\\b_plain.dll": self.fakes["plain"]})
            self.steer(g, flag)
            r, log, status = self.run_game(g)
            p = self.by_file(status)["plugins\\dinput8.dll"]
            self.assertEqual((p["effect"], p["crashed"]), ("crashed", True), step)
            self.assertIn("crashed in its %s while Mod Loader ran its patch" % step, p["note"])
            self.assertRegex(log, r"plugins\\dinput8.dll crashed in %s \(exception 0xc0000005" % step)
            self.assertEqual(r["hr"], 0)
            self.assertEqual(self.by_file(status)["plugins\\b_plain.dll"]["state"], "loaded")
            self.assertEqual(self.count(r["final"], "patch"), ["dinput8.dll"] if step == "patch" else [], step)

    def test_another_file_of_the_same_shape_is_never_called(self):
        # a different build of the same mod has another sha256: it loads as any proxy does, its gate and patch are left alone
        g = self.patch_game({"plugins\\dinput8.dll": self.fakes["patchproxy_other"]})
        r, log, status = self.run_game(g)
        self.assertEqual(r["after_load"], [["attach", "dinput8.dll"], ["reserved-null", "dinput8.dll"]])
        self.assertEqual(self.count(r["final"], "gate") + self.count(r["final"], "patch"), [])
        self.assertEqual(self.by_file(status)["plugins\\dinput8.dll"]["effect"], "")
        self.assertNotIn("patch proxy:", log)
        # and the shipped loader knows no stand in: the pinned fake is an ordinary proxy there
        g = self.game({"plugins\\dinput8.dll": self.fakes["patchproxy"]})
        r, log, status = self.run_game(g)
        self.assertEqual(self.count(r["final"], "gate") + self.count(r["final"], "patch"), [])
        self.assertEqual(self.by_file(status)["plugins\\dinput8.dll"]["effect"], "")

    def test_the_shipped_loader_carries_nothing_of_the_test_table(self):
        with open(LOADER, "rb") as f:
            data = f.read()
        self.assertNotIn(b"test-patch-proxy", data)
        self.assertNotIn(b"test stand in", data)
        with open(os.path.join(SRC, "loader_rules.h"), encoding="utf-8") as f:
            self.assertNotIn("AOT3_TEST", f.read(), "no test switch in the source that ships")
        self.assertIn(b"stutter-reduction", data)
        self.assertIn("907eed43c0eaceca8f4af4346897587c5a98783a0c0315f23baee10b14cabc42".encode(), data)

    def test_a_patch_proxy_that_loads_late_is_not_patched_and_says_why(self):
        # plugins\dinput8\ files load late by default, after the game started: patching code then could race the game's own threads
        g = self.patch_game({"plugins\\dinput8\\Stutter\\dinput8.dll": self.fakes["patchproxy"]})
        r, log, status = self.run_game(g)
        self.assertEqual(r["after_load"], [])
        self.assertEqual(self.count(r["final"], "gate") + self.count(r["final"], "patch"), [])
        p = self.by_file(status)["plugins\\dinput8\\Stutter\\dinput8.dll"]
        self.assertEqual((p["state"], p["mode"], p["effect"]), ("loaded", "late", "needs-early"))
        self.assertIn("patches the game only when it runs before the game does", p["note"])
        self.assertIn("loaded late, so its patch was not applied", log)

    def test_a_proxy_that_loads_dinput8_by_bare_name_reaches_the_loader_and_cannot_loop(self):
        g = self.game({"plugins\\dinput8\\careless.dll": self.fakes["proxy_bare"]})
        self.outside(g, "[LoadMode]\ncareless.dll = early\n")
        r, log, status = self.run_game(g, di_calls=2)
        self.assertEqual(self.count(r["final"], "proxy-create-called"), ["careless.dll", "careless.dll"])     # one per game call, never nested
        self.assertEqual(r["hr"], 0)
        self.assertTrue(r["object"])
        self.assertEqual(r["hr_last"], 0)

    def test_a_proxy_that_crashes_in_directinput8create_is_logged_dumped_and_skipped(self):
        g = self.game({"plugins\\dinput8\\boom.dll": self.fakes["proxy_crash"], "plugins\\dinput8\\good.dll": self.fakes["proxy_pass"],
                       "plugins\\b_plain.dll": self.fakes["plain"]})
        self.outside(g, "[LoadMode]\nboom.dll = early\ngood.dll = early\n")
        r, log, status = self.run_game(g, di_calls=2)
        self.assertEqual(r["hr"], 0)
        self.assertTrue(r["object"])
        self.assertTrue(r["object_last"])
        self.assertEqual(self.count(r["final"], "proxy-create-called"), ["boom.dll", "good.dll", "good.dll"])     # boom only once
        self.assertRegex(log, r"plugins\\dinput8\\boom.dll crashed in DirectInput8Create \(exception 0xc0000005")
        self.assertIn("small dump written to", log)
        self.assertEqual(len(glob.glob(os.path.join(g, "aot3mods", "crashdumps", "crash_*boom_dll*.dmp"))), 1)
        self.assertIn(["init-v1", "b_plain.dll"], r["final"])
        self.assert_chain_crash_in_status(status, log)

    def assert_chain_crash_in_status(self, status, log):
        """The status file (and so the Mods tab) must call the crashed file failed and crashed, not loaded."""
        by = self.by_file(status)
        boom = by["plugins\\dinput8\\boom.dll"]
        self.assertEqual(boom["state"], "failed")
        self.assertTrue(boom["crashed"])
        self.assertTrue(boom["chained"])
        self.assertEqual(boom["note"], "crashed in DirectInput8Create, left out for the rest of this start")
        good = by["plugins\\dinput8\\good.dll"]
        self.assertEqual((good["state"], good["crashed"]), ("loaded", False))
        self.assertEqual(by["plugins\\b_plain.dll"]["state"], "loaded")
        self.assertEqual(status["phase"], "done")
        self.assertIn("plugins done: 2 loaded, 1 failed", log)

    def test_a_chain_crash_after_the_worker_is_done_rewrites_the_status_file(self):
        g = self.game({"plugins\\dinput8\\boom.dll": self.fakes["proxy_crash"], "plugins\\dinput8\\good.dll": self.fakes["proxy_pass"],
                       "plugins\\b_plain.dll": self.fakes["plain"]})
        self.outside(g, "[LoadMode]\nboom.dll = early\ngood.dll = early\n")
        r, log, status = self.run_game(g, di_after_done=True)
        self.assertTrue(r["done_before_di"])
        self.assertEqual(r["hr"], 0)
        self.assertTrue(r["object"])
        self.assertRegex(log, r"plugins\\dinput8\\boom.dll crashed in DirectInput8Create \(exception 0xc0000005")
        by = self.by_file(status)
        self.assertEqual(by["plugins\\dinput8\\boom.dll"]["state"], "failed")
        self.assertTrue(by["plugins\\dinput8\\boom.dll"]["crashed"])
        self.assertEqual(by["plugins\\dinput8\\good.dll"]["state"], "loaded")
        dump, = glob.glob(os.path.join(g, "aot3mods", "crashdumps", "crash_*.dmp"))
        self.assertLess(os.path.getmtime(os.path.join(g, "aot3_modloader.status.json")), os.path.getmtime(dump), "the status waited for the dump")

    def test_crashes_in_dllmain_and_init_are_caught_the_other_plugins_still_load(self):
        files = {"plugins\\a_early_crash.dll": self.fakes["early_crash"], "plugins\\b_plain.dll": self.fakes["plain"],
                 "plugins\\c_main_crash.dll": self.fakes["crash_main"], "plugins\\d_init_crash.dll": self.fakes["crash_init"],
                 "plugins\\dinput8\\proxy_boom.dll": self.fakes["proxy_pass"], "plugins\\e_plain.dll": self.fakes["plain"]}
        g = self.game(files)
        r, log, status = self.run_game(g)
        by = self.by_file(status)
        self.assertEqual(by["plugins\\a_early_crash.dll"]["state"], "failed")
        self.assertTrue(by["plugins\\a_early_crash.dll"]["crashed"])
        self.assertIn("crashed while loading (exception 0xc0000005)", by["plugins\\a_early_crash.dll"]["note"])
        self.assertEqual(by["plugins\\a_early_crash.dll"]["error"], 1114)
        self.assertEqual(by["plugins\\c_main_crash.dll"]["state"], "failed")
        self.assertTrue(by["plugins\\c_main_crash.dll"]["crashed"])
        self.assertEqual(by["plugins\\d_init_crash.dll"]["state"], "loaded")
        self.assertTrue(by["plugins\\d_init_crash.dll"]["crashed"])
        self.assertFalse(by["plugins\\d_init_crash.dll"]["init"])
        self.assertIn("crashed in AOT3Plugin_Init", by["plugins\\d_init_crash.dll"]["note"])
        for name in ("b_plain.dll", "e_plain.dll"):
            self.assertEqual(by["plugins\\" + name]["state"], "loaded")
            self.assertTrue(by["plugins\\" + name]["init"])
        self.assertEqual(r["hr"], 0)
        self.assertRegex(log, r"plugins\\a_early_crash.dll crashed in its DllMain \(exception 0xc0000005")
        self.assertRegex(log, r"plugins\\c_main_crash.dll crashed in its DllMain")
        self.assertRegex(log, r"plugins\\d_init_crash.dll crashed in AOT3Plugin_Init")
        self.assertIn("crash dump of plugins\\a_early_crash.dll follows once the loader has started its worker", log)   # DllMain time: no dump is written there
        dumps = glob.glob(os.path.join(g, "aot3mods", "crashdumps", "crash_*.dmp"))
        self.assertGreaterEqual(len(dumps), 3, dumps)
        for d in dumps:
            with open(d, "rb") as f:
                self.assertEqual(f.read(4), b"MDMP")

    def test_the_dump_of_a_dllmain_crash_names_the_thread_that_crashed(self):
        # audit of 12 Dec 2026: the dump of a crash inside an early plugin's DllMain waits for the worker, which wrote it with its
        # own thread id and the crashed thread's registers. MiniDumpWriteDump then failed now and then with 0x80070018 (the
        # flaky test above, 2 of 15 runs on main) and a dump that was written showed the registers under the wrong thread.
        g = self.game({"plugins\\a_early_crash.dll": self.fakes["early_crash"], "plugins\\b_plain.dll": self.fakes["plain"]})
        self.mods_python(g)
        r, log, status = self.run_game(g)
        with open(os.path.join(g, "events.txt")) as f:
            tids = [int(l.split()[2]) for l in f if l.startswith("attach a_early_crash.dll")]
        self.assertEqual(len(tids), 1)
        dumps = glob.glob(os.path.join(g, "aot3mods", "crashdumps", "crash_*_a_early_crash_dll.dmp"))
        self.assertEqual(len(dumps), 1, log)
        with open(dumps[0], "rb") as f:
            d = f.read()
        self.assertEqual(d[:4], b"MDMP")
        count, rva = struct.unpack_from("<II", d, 8)
        streams = {struct.unpack_from("<I", d, rva + 12 * i)[0]: struct.unpack_from("<I", d, rva + 12 * i + 8)[0] for i in range(count)}
        self.assertIn(6, streams, "an exception stream")                                 # ExceptionStream
        thread_id, = struct.unpack_from("<I", d, streams[6])
        code, = struct.unpack_from("<I", d, streams[6] + 8)
        self.assertEqual(code, 0xC0000005)
        self.assertEqual(thread_id, tids[0], "the exception is filed under the thread that ran the plugin's DllMain")

    def test_a_cpp_exception_out_of_init_is_caught_like_a_crash(self):
        # audit of 12 Dec 2026: the filter let C++ exceptions (0xE06D7363) pass, so a plugin whose AOT3Plugin_Init throws and does
        # not catch it took the whole game down instead of being left out
        files = {"plugins\\a_throw.dll": self.fakes["throw_init"], "plugins\\b_plain.dll": self.fakes["plain"]}
        g = self.game(files)
        r, log, status = self.run_game(g)
        by = self.by_file(status)
        self.assertEqual(by["plugins\\a_throw.dll"]["state"], "loaded")
        self.assertTrue(by["plugins\\a_throw.dll"]["crashed"])
        self.assertFalse(by["plugins\\a_throw.dll"]["init"])
        self.assertIn("crashed in AOT3Plugin_Init", by["plugins\\a_throw.dll"]["note"])
        self.assertRegex(log, r"plugins\\a_throw.dll crashed in AOT3Plugin_Init \(exception 0xe06d7363")
        self.assertEqual(by["plugins\\b_plain.dll"]["state"], "loaded")
        self.assertTrue(by["plugins\\b_plain.dll"]["init"])
        self.assertEqual(r["hr"], 0)

    def test_directinput_made_during_a_late_init_reaches_the_plugin_once_and_after_init(self):
        # audit of 12 Dec 2026: the loader published the plugin's module before AOT3Plugin_Init and outside its lock, so a
        # DirectInput object the game made meanwhile went to the plugin during its init and then a second time
        g = self.game({"plugins\\a_slow.dll": self.fakes["slow_init"]})
        r, log, status = self.run_game(g, di_after_event="init-v1")
        self.assertTrue(r["event_before_di"], "the game made DirectInput while the init ran")
        self.assertEqual(r["hr"], 0)
        mine = [e[0] for e in r["final"] if e[1] == "a_slow.dll"]
        self.assertEqual(mine.count("di"), 1, mine)
        self.assertLess(mine.index("init-done"), mine.index("di"), mine)

    # ---------------------------------------------------------------- the loader alone is a plain dinput8.dll
    def test_a_plugin_that_needs_dxgi_gets_the_one_beside_the_game(self):
        g = self.game({"plugins\\overlay.dll": self.fakes["gfx"], "dxgi.dll": os.path.join(os.environ["SystemRoot"], "System32", "dxgi.dll")})
        self.assertTrue(self.run_game(g, "dxgi.dll")[0]["loaded:dxgi.dll"])

    def test_the_loader_alone_only_forwards_directinput(self):
        g = self.game({}, ini=None)
        shutil.rmtree(os.path.join(g, "plugins"))
        r, log, status = self.run_game(g)
        self.assertEqual(r["hr"], 0)
        self.assertTrue(r["object"])
        self.assertTrue(r["filter_untouched"], "no unhandled exception filter is installed")
        self.assertIn("no plugin file and no aot3mods folder: only forwarding DirectInput to Windows, no crash filter and no thread", log)
        self.assertIn("(System32)", log)
        self.assertFalse(os.path.exists(os.path.join(g, "aot3mods")), "nothing is created in the game folder besides the log and the status")
        self.assertEqual(status["plugins"], [])
        self.assertEqual(status["phase"], "done")
        self.assertFalse(status["crash_dumps"])
        self.assertEqual(r["final"], [])
        left = sorted(n for n in os.listdir(g) if n not in ("python.exe", "child.py") and not n.startswith(("python3", "vcruntime")))
        self.assertEqual(left, ["aot3_modloader.log", "aot3_modloader.status.json", "dinput8.dll"])
        # an empty plugins folder or one with only text files is the same
        g = self.game({"plugins\\readme.txt": b"nothing"}, ini=None)
        r, log, status = self.run_game(g)
        self.assertIn("only forwarding DirectInput", log)
        self.assertTrue(r["filter_untouched"])

    def test_with_an_aot3mods_folder_the_loader_still_prepares_crash_dumps(self):
        g = self.game({}, ini=None)
        os.makedirs(os.path.join(g, "aot3mods"))
        r, log, status = self.run_game(g)
        self.assertNotIn("only forwarding DirectInput", log)
        self.assertIn("crash dumps on (small)", log)

    # ---------------------------------------------------------------- 3. the real plugins
    @unittest.skipUnless(os.path.exists(HOOK) and os.path.exists(AI), "aot3_hook.dll and aot3_ai.dll are not built")
    def test_the_real_plugins_load_through_the_loader(self):
        if mapping_exists("Local\\AOT3Hook_KeyBlock") or mapping_exists("Local\\AOT3Hook_Lip"):
            self.skipTest("a game or a tool owns the AOT3 Hook mappings right now, not touching them")
        g = self.game({"plugins\\aot3_hook.dll": HOOK, "plugins\\aot3_ai.dll": AI}, hook_ini="[hook]\nlips=0\n")
        r, log, status = self.run_game(g, "plugins\\aot3_hook.dll", "plugins\\aot3_ai.dll")
        self.assertEqual(r["hr"], 0)
        self.assertTrue(r["loaded:plugins\\aot3_hook.dll"])
        self.assertTrue(r["loaded:plugins\\aot3_ai.dll"])
        self.assertEqual(r["hook_version"], 30)
        by = {p["file"]: p for p in status["plugins"]}
        self.assertEqual(by["plugins\\aot3_hook.dll"]["kind"], "early")
        self.assertEqual(by["plugins\\aot3_ai.dll"]["state"], "loaded")
        self.assertTrue(by["plugins\\aot3_ai.dll"]["init"])
        self.assertLess(log.index("plugin loaded: plugins\\aot3_hook.dll (early)"), log.index("DirectInput8Create ver 0x800"))
        hook_log = read_log(g, "aot_bg_mod.log")
        self.assertIn("AOT3 Hook v30 loaded (plugin of AOT3 Mod Loader", hook_log)
        self.assertIn("key block ready", hook_log)
        self.assertIn("CreateDevice wrapped", hook_log)
        self.assertNotIn("plugin loaded", hook_log)          # the hook loads no plugins of its own any more
        ai_log = read_log(g, "aot3_ai.log")
        self.assertRegex(ai_log, r"AOT3 AI plugin v\d+ loaded by AOT3 Mod Loader v1")
        self.assertIn("lip movement off (aot3hook.ini)", ai_log)

    # ---------------------------------------------------------------- 4. THAIMOD's dinput8.dll, as is
    @unittest.skipUnless(glob.glob(THAI_ZIP), "the THAIMOD zip is not in downloads (developer machine only)")
    def test_thaimod_dinput8_in_plugins_as_is(self):
        # THAIMOD's DllMain pattern scans the exe of its own process (python.exe here, so nothing matches) and loads System32
        # dinput8.dll by full path. Read from the zip in memory, written only into the throwaway folder.
        with zipfile.ZipFile(glob.glob(THAI_ZIP)[0]) as z:
            data = z.read("dinput8.dll")
        g = self.game({"plugins\\dinput8.dll": data, "plugins\\b_plain.dll": self.fakes["plain"]})
        r, log, status = self.run_game(g)
        self.assertEqual(r["hr"], 0)
        self.assertTrue(r["object"])
        by = {p["file"]: p for p in status["plugins"]}
        self.assertEqual(by["plugins\\dinput8.dll"]["kind"], "dinput8-proxy")
        self.assertEqual(by["plugins\\dinput8.dll"]["state"], "loaded")
        self.assertIn("plugin loaded: plugins\\dinput8.dll (dinput8-proxy)", log)

    # ---------------------------------------------------------------- 5. the second entry, XAudio2_9.dll (Project Liberio)
    def xaudio_game(self, files, entry_names=("XAudio2_9.dll",), ini="[loader]\ndelay_ms=300\n"):
        """A stand-in game folder whose exe imports dinput8.dll and xaudio2_9.dll like AOT3.exe. The loader is copied in under
        each of entry_names (no dinput8.dll unless asked for)."""
        g = tempfile.mkdtemp(prefix="game ", dir=self.tmp)
        shutil.copy2(self.fake_game, os.path.join(g, "AOT3.exe"))
        for name in entry_names:
            shutil.copy2(LOADER, os.path.join(g, name))
        os.makedirs(os.path.join(g, "plugins"))
        for rel, src in files.items():
            dst = os.path.join(g, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if isinstance(src, bytes):
                with open(dst, "wb") as f:
                    f.write(src)
            else:
                shutil.copy2(src, dst)
        with open(os.path.join(g, "plugins", "aot3_modloader.ini"), "w", encoding="ascii") as f:
            f.write(ini)
        return g

    def run_xaudio_game(self, g):
        p = run_hidden([os.path.join(g, "AOT3.exe")], cwd=g)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        report = json.loads(p.stdout.strip().splitlines()[-1])
        log = read_log(g, "aot3_modloader.log")
        status = json.loads(read_log(g, "aot3_modloader.status.json"))
        with open(os.path.join(g, "events.txt")) as f:
            events = [l.split()[:2] for l in f if l.strip()]
        return report, log, status, events

    def test_the_xaudio2_exports_keep_the_ordinals_of_windows(self):
        # AOT3.exe imports xaudio2_9.dll by ordinal 2, so the loader's exports must sit at Windows' own ordinals
        with open(LOADER, "rb") as f:
            d = f.read()
        pe = struct.unpack_from("<I", d, 0x3C)[0]
        nsec = struct.unpack_from("<H", d, pe + 6)[0]
        optsize = struct.unpack_from("<H", d, pe + 20)[0]
        exp_rva = struct.unpack_from("<I", d, pe + 24 + 112)[0]
        secs = [struct.unpack_from("<4I", d, pe + 24 + optsize + 40 * i + 8) for i in range(nsec)]

        def off(rva):
            for vsize, va, rsize, rptr in secs:
                if va <= rva < va + max(vsize, rsize):
                    return rptr + rva - va
            raise AssertionError("rva outside the sections")
        e = off(exp_rva)
        base, count, names, nameaddr, ordaddr = struct.unpack_from("<I", d, e + 16)[0], struct.unpack_from("<I", d, e + 24)[0], \
            struct.unpack_from("<I", d, e + 24)[0], struct.unpack_from("<I", d, e + 32)[0], struct.unpack_from("<I", d, e + 36)[0]
        ordinals = {}
        for i in range(count):
            name = d[off(struct.unpack_from("<I", d, off(nameaddr) + 4 * i)[0]):].split(b"\0", 1)[0].decode()
            ordinals[name] = base + struct.unpack_from("<H", d, off(ordaddr) + 2 * i)[0]
        windows = {"XAudio2Create": 1, "CreateAudioReverb": 2, "CreateAudioVolumeMeter": 3, "CreateFX": 4, "X3DAudioCalculate": 5,
                   "X3DAudioInitialize": 6, "CreateAudioReverbV2_8": 7, "XAudio2CreateV2_9": 8, "XAudio2CreateWithVersionInfo": 9,
                   "XAudio2CreateWithSharedContexts": 10}
        for name, number in windows.items():
            self.assertEqual(ordinals.get(name), number, name)
        for name in ("DirectInput8Create", "AOT3Loader_Version", "AOT3Loader_GameDir", "AOT3Loader_PluginState"):
            self.assertIn(name, ordinals)

    def test_the_loader_as_xaudio2_9_runs_plugins_and_hooks_directinput(self):
        # no dinput8.dll in the game folder at all: the game's xaudio2_9.dll import finds the loader first
        g = self.xaudio_game({"plugins\\a_early.dll": self.fakes["early"], "plugins\\b_plain.dll": self.fakes["plain"]})
        self.assertFalse(os.path.exists(os.path.join(g, "dinput8.dll")))
        r, log, status, events = self.run_xaudio_game(g)
        self.assertEqual(r["hr_di"], 0, "DirectInput8Create answered through the loader")
        self.assertEqual(r["hr_xa"], 0, "XAudio2 was forwarded to Windows")
        self.assertEqual(r["hr_reverb"], 0, "export by ordinal 2 was forwarded to Windows")
        self.assertEqual(r["xaudio2_9_is_in_game_folder"], 1, "the game folder's file is the one that was loaded")
        self.assertIn("AOT3 Mod Loader v1 loaded", log)
        self.assertIn("entry XAudio2_9.dll", log)
        self.assertIn("the game's DirectInput8Create import now goes through the loader", log)
        self.assertIn("(System32)", log, "the game's DirectInput call reached Fwd_DirectInput8Create")
        self.assertEqual(status["entry"], "XAudio2_9.dll")
        self.assertTrue(status["direct_input_hooked"])
        by = self.by_file(status)
        self.assertEqual(by["plugins\\a_early.dll"]["state"], "loaded")
        self.assertEqual(by["plugins\\b_plain.dll"]["state"], "loaded")
        self.assertIn(["init-v1", "b_plain.dll"], events)
        self.assertIn(["di", "b_plain.dll"], events, "a plugin got the DirectInput object that the game made")
        self.assertIn(["di", "a_early.dll"], events)

    def test_two_copies_of_the_loader_in_one_game_run_it_once(self):
        g = self.xaudio_game({"plugins\\b_plain.dll": self.fakes["plain"]}, entry_names=("dinput8.dll", "XAudio2_9.dll"))
        r, log, status, events = self.run_xaudio_game(g)
        self.assertEqual(r["hr_di"], 0)
        self.assertEqual(r["hr_xa"], 0)
        self.assertEqual([e for e in events if e[0] == "attach"], [["attach", "b_plain.dll"]], events)
        self.assertEqual(log.count("plugins done:"), 1, log)
        self.assertIn("another copy of the loader already runs in this game", log)
