"""Tests for AOT3 Launcher (aot3_launcher.dll, the plugin of AOT3 Mod Loader that starts the mods with the game).
1. The shipped DLL is loaded into this process from a temp "game folder" and AOT3Plugin_Init is called, like the loader does. A tiny
   script stands in for aot3_supervisor.py and writes down how it was started (arguments, folder, environment). Nothing is
   started on a real port and no game folder, data folder or real runtime.json is touched.
2. The real AOT3 Mod Loader (mods\\aot3-modloader\\dinput8.dll) is loaded into a throwaway copy of python.exe, with the launcher in
   <that folder>\\plugins, and must find the plugin, call it and get the stand in started (about 5 s).
3. The source is built with MSVC into a temp folder (skipped without Visual Studio 2022) and must load, export the same functions
   and depend on nothing but kernel32.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
import ctypes
import json
import shutil
import subprocess
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
MODS = os.path.dirname(HERE)
DLL = os.path.join(HERE, "aot3_launcher.dll")
LOADER = os.path.join(MODS, "aot3-modloader", "dinput8.dll")
SRC = os.path.join(HERE, "src")
sys.path.insert(0, MODS)
from aot3_cppcache import NO_WINDOW, VCVARS, needs_studio, python_host, read_log, scratch  # noqa: E402
EM, EN = chr(0x2014), chr(0x2013)
ST_IDLE, ST_RUNNING, ST_DISABLED, ST_FAILED = 0, 1, 2, 3
FAKE_SUPERVISOR = (
    "import json, os, sys, time\n"
    "here = os.path.dirname(os.path.abspath(__file__))\n"
    "time.sleep(float(os.environ.get('FAKE_SLEEP', '0')))\n"
    "json.dump({'argv': sys.argv[1:], 'cwd': os.getcwd(), 'env': sorted(k.upper() for k in os.environ), 'exe': sys.executable},\n"
    "          open(os.path.join(here, 'out.tmp'), 'w'))\n"
    "os.replace(os.path.join(here, 'out.tmp'), os.path.join(here, 'out.json'))\n")


def sys_python():
    """A python.exe that runs without a venv launcher, so the child the plugin starts behaves like the runtime's."""
    return sys.executable.replace("pythonw.exe", "python.exe")


def process_start(pid):
    sys.path.insert(0, os.path.join(MODS, "aot3-launcher"))
    import aot3_supervisor
    return aot3_supervisor.process_start(pid)


@unittest.skipUnless(os.path.exists(DLL), "aot3_launcher.dll has not been built (src\\build_launcher.bat)")
class PluginTests(unittest.TestCase):
    def setUp(self):
        self.tmp = scratch(self)
        self.plugins = os.path.join(self.tmp, "Game Folder", "aot3mods", "plugins")
        self.mods = os.path.join(self.tmp, "My Mods")
        self.data = os.path.join(self.tmp, "data")
        for d in (self.plugins, self.data, os.path.join(self.mods, "aot3-launcher")):
            os.makedirs(d)
        self.script = os.path.join(self.mods, "aot3-launcher", "aot3_supervisor.py")
        with open(self.script, "w") as f:
            f.write(FAKE_SUPERVISOR)
        self.out = os.path.join(self.mods, "aot3-launcher", "out.json")
        self.dll_path = os.path.join(self.plugins, "aot3_launcher.dll")
        shutil.copyfile(DLL, self.dll_path)
        patch = mock.patch.dict(os.environ, {"AOT3_DATA": self.data})
        patch.start()
        self.addCleanup(patch.stop)

    # helpers
    def ini(self, text):
        with open(os.path.join(self.plugins, "launcher.ini"), "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode("utf-8"))

    def runtime(self, doc=None, raw=None, ensure_ascii=False):
        doc = doc if doc is not None else {"python": sys_python(), "pythonw": sys_python(), "version": "3.12.10"}
        with open(os.path.join(self.data, "runtime.json"), "wb") as f:
            f.write(raw if raw is not None else json.dumps(doc, ensure_ascii=ensure_ascii).encode("utf-8"))

    def good_setup(self):
        self.ini("[launcher]\nenabled=1\nmods_dir=%s\n" % self.mods)
        self.runtime()

    def load(self):
        dll = ctypes.WinDLL(self.dll_path)
        self.addCleanup(self.free, dll._handle)
        dll.AOT3Plugin_Init.argtypes = [ctypes.c_int]
        dll.AOT3Plugin_Init.restype = None
        dll.AOT3Launcher_Status.restype = ctypes.c_int
        self.dll = dll
        return dll

    @staticmethod
    def free(handle):
        time.sleep(0.2)                    # the launcher thread has long finished, this only lets the temp folder be deleted
        kernel = ctypes.WinDLL("kernel32")
        kernel.FreeLibrary.argtypes = [ctypes.c_void_p]
        kernel.FreeLibrary(handle)

    def start(self, wait=True):
        dll = self.load()
        t0 = time.time()
        dll.AOT3Plugin_Init(25)
        self.init_seconds = time.time() - t0
        if wait:
            end = time.time() + 15
            while time.time() < end and dll.AOT3Launcher_Status() == ST_IDLE:
                time.sleep(0.05)
        return dll.AOT3Launcher_Status()

    def out_json(self, seconds=15):
        end = time.time() + seconds
        while time.time() < end:
            if os.path.isfile(self.out):
                with open(self.out) as f:
                    return json.load(f)
            time.sleep(0.1)
        self.fail("the stand in supervisor never wrote out.json. Log:\n" + self.log())

    def log(self):
        try:
            return read_log(self.plugins, "aot3_launcher.log")
        except OSError:
            return ""

    def problem(self):
        with open(os.path.join(self.data, "setup-required.json"), encoding="utf-8") as f:
            return json.load(f)

    def assertNothingStarted(self):
        time.sleep(1.0)
        self.assertFalse(os.path.exists(self.out), "the supervisor was started")

    # the normal start
    def test_it_starts_the_supervisor_with_the_game_pid_and_start_time(self):
        self.good_setup()
        with mock.patch.dict(os.environ, {"PYTHONHOME": os.path.join(self.tmp, "no such home"), "PYTHONPATH": os.path.join(self.tmp, "x"),
                                          "PYTHONSTARTUP": os.path.join(self.tmp, "y.py"), "KEEP_ME": "yes"}):
            self.assertEqual(self.start(), ST_RUNNING, self.log())
            out = self.out_json()
        self.assertEqual(out["argv"], ["run", "--game-pid", str(os.getpid()), "--game-start", str(process_start(os.getpid()))])
        self.assertEqual(os.path.normcase(out["cwd"]), os.path.normcase(os.path.dirname(self.script)))
        for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"):
            self.assertNotIn(name, out["env"])
        self.assertIn("KEEP_ME", out["env"])
        self.assertIn("AOT3_DATA", out["env"])
        self.assertIn("started the mods", self.log())
        self.assertIn("loaded by AOT3 Mod Loader v25", self.log())
        self.assertFalse(os.path.exists(os.path.join(self.data, "setup-required.json")))

    def test_the_game_never_waits_for_it(self):
        self.good_setup()
        with mock.patch.dict(os.environ, {"FAKE_SLEEP": "4"}):
            self.assertEqual(self.start(), ST_RUNNING)
            took = self.init_seconds
        self.assertLess(took, 0.5, "AOT3Plugin_Init took %.2f s" % took)
        self.assertFalse(os.path.exists(self.out), "Init must not wait for the supervisor")
        self.out_json(20)

    def test_a_second_init_call_does_not_start_a_second_supervisor(self):
        self.good_setup()
        dll = self.load()
        dll.AOT3Plugin_Init(25)
        dll.AOT3Plugin_Init(25)
        end = time.time() + 15
        while time.time() < end and dll.AOT3Launcher_Status() == ST_IDLE:
            time.sleep(0.05)
        self.out_json()
        self.assertEqual(self.log().count("started the mods"), 1)

    # launcher.ini
    def test_enabled_0_turns_it_off(self):
        for value in ("0", "false", "No", "OFF"):
            with self.subTest(value):
                self.fresh_dll()
                self.ini("[launcher]\nenabled=%s\nmods_dir=%s\n" % (value, self.mods))
                self.runtime()
                self.assertEqual(self.start(), ST_DISABLED)
                self.assertNothingStarted()
                self.assertIn("enabled=0", self.log())
                self.assertFalse(os.path.exists(os.path.join(self.data, "setup-required.json")), "off is a choice, not a problem")

    def fresh_dll(self):
        """A fresh copy of the DLL, so that it is a new instance with a new state."""
        self.dll_path = os.path.join(self.plugins, "p%d.dll" % int(time.time() * 1000000))
        shutil.copyfile(DLL, self.dll_path)

    def bundle_python(self):
        r"""The bundled runtime of the download: <game folder>\aot3mods\runtime\python with a console exe under both names."""
        py_dir = os.path.join(os.path.dirname(self.plugins), "runtime", "python")
        os.makedirs(py_dir)
        python_host(py_dir)
        return py_dir

    def test_the_download_layout_needs_no_ini_and_no_runtime_json(self):
        r"""The download is extracted into the game folder: mods in ..\mods, Python in ..\runtime\python, no launcher.ini."""
        mods = os.path.join(os.path.dirname(self.plugins), "mods")
        shutil.copytree(self.mods, mods)
        self.out = os.path.join(mods, "aot3-launcher", "out.json")
        py_dir = self.bundle_python()
        self.assertFalse(os.path.exists(os.path.join(self.plugins, "launcher.ini")))
        self.assertEqual(self.start(), ST_RUNNING, self.log())
        out = self.out_json()
        self.assertEqual(os.path.normcase(os.path.realpath(out["exe"])), os.path.normcase(os.path.realpath(os.path.join(py_dir, "python.exe"))))
        self.assertEqual(os.path.normcase(os.path.realpath(out["cwd"])), os.path.normcase(os.path.realpath(os.path.dirname(self.script.replace(self.mods, mods)))))
        self.assertIn("no launcher.ini", self.log())
        self.assertFalse(os.path.exists(os.path.join(self.data, "setup-required.json")))

    def test_the_bundled_python_wins_over_runtime_json(self):
        mods = os.path.join(os.path.dirname(self.plugins), "mods")
        shutil.copytree(self.mods, mods)
        self.out = os.path.join(mods, "aot3-launcher", "out.json")
        py_dir = self.bundle_python()
        other = os.path.join(self.tmp, "elsewhere", "python.exe")
        os.makedirs(os.path.dirname(other))
        shutil.copyfile(sys_python(), other)
        self.runtime({"python": other, "pythonw": other})
        self.assertEqual(self.start(), ST_RUNNING, self.log())
        self.assertEqual(os.path.normcase(os.path.realpath(self.out_json()["exe"])),
                         os.path.normcase(os.path.realpath(os.path.join(py_dir, "python.exe"))))

    def test_a_missing_ini_and_no_mods_beside_the_plugin_says_so(self):
        self.runtime()
        self.assertEqual(self.start(), ST_FAILED)
        self.assertNothingStarted()
        self.assertIn("incomplete", self.problem()["problems"][0]["reason"])
        self.assertIn("extract", self.problem()["problems"][0]["reason"])

    def test_a_utf16_ini_works_too(self):
        self.ini(b"\xff\xfe" + ("[launcher]\r\nmods_dir=%s\r\n" % self.mods).encode("utf-16-le"))
        self.runtime()
        self.assertEqual(self.start(), ST_RUNNING, self.log())
        self.out_json()

    def test_non_english_folders_and_json_escapes(self):
        odd = os.path.join(self.tmp, "Mods \u00e4\u00f6 \u65e5\u672c \U0001F600")
        shutil.copytree(self.mods, odd)
        script_out = os.path.join(odd, "aot3-launcher", "out.json")
        for ensure_ascii in (False, True):
            with self.subTest(ensure_ascii=ensure_ascii):
                self.fresh_dll()
                if os.path.exists(script_out):
                    os.remove(script_out)
                self.ini("[launcher]\nmods_dir=%s\n" % odd)
                self.runtime(ensure_ascii=ensure_ascii)
                self.assertEqual(self.start(), ST_RUNNING, self.log())
                end = time.time() + 15
                while time.time() < end and not os.path.exists(script_out):
                    time.sleep(0.1)
                self.assertTrue(os.path.exists(script_out), self.log())

    # runtime.json
    def test_no_runtime_means_nothing_starts_and_setup_required_says_so(self):
        self.ini("[launcher]\nmods_dir=%s\n" % self.mods)
        self.assertEqual(self.start(), ST_FAILED)
        self.assertNothingStarted()
        doc = self.problem()
        self.assertEqual(doc["format"], 1)
        self.assertEqual(doc["writer"], "launcher")
        self.assertEqual(doc["problems"][0]["part"], "launcher")
        self.assertIn("extract the Mod Loader download", doc["problems"][0]["reason"])
        self.assertEqual(doc["problems"][0]["log_tail"], [])
        self.assertIn("no Python found", self.log())
        for bad in (EM, EN, ";"):
            self.assertNotIn(bad, doc["problems"][0]["reason"])

    def test_damaged_runtime_files_count_as_no_runtime(self):
        gone = os.path.join(self.tmp, "gone", "pythonw.exe")
        cases = {"empty": b"", "cut off": b'{"python": "C:\\\\x', "array": b'["pythonw"]', "text": b"not json at all",
                 "wrong type": b'{"pythonw": 5}', "relative": b'{"pythonw": "pythonw.exe"}',
                 "gone": json.dumps({"python": gone, "pythonw": gone}).encode(), "bad escape": b'{"pythonw": "C:\\q"}'}
        for name, raw in cases.items():
            with self.subTest(name):
                self.fresh_dll()
                self.ini("[launcher]\nmods_dir=%s\n" % self.mods)
                self.runtime(raw=raw)
                self.assertEqual(self.start(), ST_FAILED, name)
                self.assertNothingStarted()


@unittest.skipUnless(os.path.exists(DLL) and os.path.exists(LOADER), "needs the built launcher and the built AOT3 Mod Loader")
class WithTheRealLoaderTests(unittest.TestCase):
    """AOT3 Mod Loader (dinput8.dll) loads every DLL in <game>\\plugins about 3 s after it starts and calls AOT3Plugin_Init.
    With the launcher in <game>\\plugins and the mods in <game>\\aot3mods\\mods (the layout of the download, no launcher.ini),
    the mods must start."""

    def test_the_loader_loads_the_plugin_and_the_mods_start(self):
        tmp = scratch(self)
        host = os.path.join(tmp, "Fake Game")
        plugins = os.path.join(host, "plugins")
        mods = os.path.join(host, "aot3mods", "mods")
        data = os.path.join(tmp, "data")
        for d in (plugins, data, os.path.join(mods, "aot3-launcher")):
            os.makedirs(d)
        python_host(host, dinput8_dll=LOADER)
        shutil.copy2(DLL, os.path.join(plugins, "aot3_launcher.dll"))
        with open(os.path.join(data, "runtime.json"), "w") as f:
            json.dump({"python": sys_python(), "pythonw": sys_python()}, f)
        with open(os.path.join(mods, "aot3-launcher", "aot3_supervisor.py"), "w") as f:
            f.write(FAKE_SUPERVISOR)
        child = os.path.join(host, "child.py")
        with open(child, "w", encoding="utf-8") as f:
            f.write("import ctypes, os, sys, time\n"
                    "dll = ctypes.WinDLL(sys.argv[1])\n"
                    "print('ready', os.getpid(), flush=True)\n"
                    "end = time.time() + 20\n"
                    "while time.time() < end and not os.path.exists(sys.argv[2]):\n"
                    "    time.sleep(0.2)\n")
        out = os.path.join(mods, "aot3-launcher", "out.json")
        env = dict(os.environ, AOT3_DATA=data)
        p = subprocess.Popen([os.path.join(host, "python.exe"), child, os.path.join(host, "dinput8.dll"), out], cwd=host, env=env,
                             creationflags=NO_WINDOW, stdout=subprocess.PIPE, text=True)
        try:
            pid = int(p.stdout.readline().split()[1])
            end = time.time() + 20
            while time.time() < end and not os.path.exists(out):
                time.sleep(0.2)
            self.assertTrue(os.path.exists(out), "the mods were not started through the loader")
            with open(out) as f:
                doc = json.load(f)
            self.assertEqual(doc["argv"][:3], ["run", "--game-pid", str(pid)])
        finally:
            p.kill()
            p.wait(timeout=10)
            p.stdout.close()
        loader_log = read_log(host, "aot3_modloader.log")
        self.assertIn("plugin loaded: plugins\\aot3_launcher.dll (plugin) (init called)", loader_log)
        text = read_log(plugins, "aot3_launcher.log")
        self.assertIn("loaded by AOT3 Mod Loader v1", text)
        self.assertIn("started the mods", text)


@unittest.skipUnless(os.path.exists(VCVARS), "Visual Studio 2022 Community is not installed")
class BuildTests(unittest.TestCase):
    def test_the_source_builds_and_the_dll_depends_on_kernel32_only(self):
        tmp = scratch(self)
        script = os.path.join(tmp, "build.bat")
        with open(script, "w") as f:
            f.write('@echo off\r\ncall "%s" >nul\r\nif errorlevel 1 exit /b 1\r\ncd /d "%s"\r\n'
                    'cl /nologo /LD /MT /O2 /W3 /WX /GS /Fo"%s\\\\" /Fe:"%s\\built.dll" "%s" kernel32.lib /link /DYNAMICBASE /NXCOMPAT\r\n'
                    'if errorlevel 1 exit /b 1\r\ndumpbin /nologo /dependents "%s\\built.dll"\r\ndumpbin /nologo /exports "%s\\built.dll"\r\n'
                    % (VCVARS, tmp, tmp, tmp, os.path.join(SRC, "aot_launcher.c"), tmp, tmp))
        r = subprocess.run(["cmd.exe", "/c", script], capture_output=True, text=True, timeout=300, creationflags=NO_WINDOW)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        dlls = [line.strip().lower() for line in r.stdout.split("Image has the following dependencies:")[1].split("Summary")[0].splitlines()
                if line.strip().lower().endswith(".dll")]
        self.assertEqual(dlls, ["kernel32.dll"])
        for name in ("AOT3Plugin_Init", "AOT3Launcher_Status", "AOT3Launcher_Version"):
            self.assertIn(name, r.stdout)
        dll = ctypes.WinDLL(os.path.join(tmp, "built.dll"))
        self.assertEqual(dll.AOT3Launcher_Version(), 1)
