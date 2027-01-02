"""Tests for the supervisor (aot3_supervisor.py): following the game process, the Python from runtime.json, one supervisor at
a time, setup-required.json for a required part that stays down, and the command line.
A fake child process stands in for the game and small python scripts stand in for the parts, on ports that nothing uses. Logs,
the pid file and the data folder are temp folders. No real part, port or game is touched.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
import aot3_testhttp as testhttp  # noqa: E402
import base64
import contextlib
import ctypes
import io
import json
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import uuid
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import aot3_supervisor as comp  # noqa: E402
import aot3_supervisor_dev as sdev  # noqa: E402  the test mode of the developers' tree, not in any download

sdev.install(comp)
REAL_HEALTHY = comp.healthy

NO_WINDOW = 0x08000000
# each of these parts writes a file when it runs, a quit sent before that would only meet a Python that is still starting
UP = "import os\nopen('up-%d' % os.getpid(), 'w').close()\n"
SLEEPER = UP + "import time\nwhile True:\n    time.sleep(1)\n"
CRASHER = "import sys\nprint('Traceback: No module named lost_package')\nsys.exit(3)\n"
# a part that starts a grandchild of its own (like the Gateway's llama-server) and writes the grandchild's pid into a file
GRANDPARENT = ("import subprocess, sys, time\n"
               "g = subprocess.Popen([sys.executable, 'sleeper.py'], creationflags=0x08000000)\n"
               "open('grandchild.pid', 'w').write(str(g.pid))\n"
               "while True:\n    time.sleep(1)\n")


def fake_game():
    """A process that stands in for the game: it only sleeps until it is killed."""
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"], creationflags=NO_WINDOW)


def kill(proc):
    if proc and proc.poll() is None:
        proc.kill()
        proc.wait(timeout=10)


needs_ai = unittest.skipUnless(os.path.isdir(os.path.join(os.path.dirname(HERE), "aot3-ai-companions")), "AI Companions is not beside this mod")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aot3 supervisor test ")
        self.logs = os.path.join(self.tmp, "logs")
        self.data = os.path.join(self.tmp, "data")
        self.work = os.path.join(self.tmp, "parts")
        for d in (self.logs, self.data, self.work):
            os.makedirs(d)
        for name, text in (("sleeper.py", SLEEPER), ("crasher.py", CRASHER), ("grandparent.py", GRANDPARENT)):
            with open(os.path.join(self.work, name), "w") as f:
                f.write(text)
        patches = [mock.patch.object(comp, "LOGS", self.logs), mock.patch.object(comp, "PIDFILE", os.path.join(self.logs, "supervisor.json")),
                   mock.patch.dict(os.environ, {"AOT3_DATA": self.data}), mock.patch.multiple(comp, PART_POLL=0.3, GAME_POLL=0.1),
                   mock.patch.object(comp, "BACKOFF", [0.1]),
                   mock.patch.object(comp, "healthy", lambda port: False)]         # asking a closed port takes Windows two seconds
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.games, self.threads = [], []
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for g in self.games:
            kill(g)
        for t in self.threads:                      # a supervisor thread ends within seconds once its game is gone
            t.join(timeout=30)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def game(self):
        g = fake_game()
        self.games.append(g)
        return g, (g.pid, comp.process_start(g.pid))

    def part(self, script="sleeper.py", port=8990, optional=False):
        p = {"cmd": [sys.executable, script], "cwd": self.work, "port": port}
        if optional:
            p["optional"] = True
        return p

    def run_in_thread(self, **kw):
        kw.setdefault("lock_name", "Local\\AOT3Test_" + uuid.uuid4().hex)
        kw.setdefault("notice", False)
        box = {}

        def target():
            try:
                box["rc"] = comp.run(**kw)
            except BaseException as exc:                        # noqa: BLE001
                box["error"] = exc
        t = threading.Thread(target=target, daemon=True)
        t.start()
        self.threads.append(t)
        return t, box

    def wait_for(self, cond, seconds=20, what="condition"):
        end = time.time() + seconds
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.1)
        self.fail("timed out waiting for %s. Supervisor log:\n%s" % (what, self.supervisor_log()))

    def wait_up(self, count):
        self.wait_for(lambda: len([n for n in os.listdir(self.work) if n.startswith("up-")]) >= count, what="%d parts to run" % count)

    def pidfile(self):
        try:
            with open(comp.PIDFILE) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def supervisor_log(self):
        try:
            return open(os.path.join(self.logs, "supervisor.log"), encoding="utf-8").read()
        except OSError:
            return ""


# ---------------------------------------------------------------- runtime.json
class RuntimeTests(Base):
    def write(self, doc, raw=None):
        with open(os.path.join(self.data, "runtime.json"), "w", encoding="utf-8") as f:
            f.write(raw if raw is not None else json.dumps(doc))

    def test_damaged_files_are_no_runtime(self):
        py = sys.executable
        for raw in ("", "{", "[1, 2]", "null", '{"python": 5}', '{"python": "relative\\\\python.exe"}',
                    json.dumps({"python": os.path.join(self.tmp, "gone", "python.exe")}), json.dumps({"pythonw": py})):
            self.write(None, raw)
            self.assertIsNone(comp.read_runtime(), raw)

    def test_a_damaged_bundle_falls_back_to_the_data_folder(self):
        bundle = os.path.join(self.tmp, "bundle")
        os.makedirs(bundle)
        with open(os.path.join(bundle, "runtime.json"), "w") as f:
            json.dump({"python": os.path.join("python", "python.exe")}, f)          # names a Python that is not there
        self.write({"python": sys.executable})
        self.assertEqual(comp.read_runtime(bundle=bundle)["python"], sys.executable)

    def priority_of(self, part):
        """The priority classes (Windows GetPriorityClass) of a part started by spawn: at its start, of a program it starts then, and after it opened
        its port (the five seconds after that are taken out)."""
        kernel = ctypes.WinDLL("kernel32")
        kernel.SetPriorityClass(ctypes.c_void_p(-1), 0x20)      # a part takes over the idle class of a test machine
        script = os.path.join(self.work, "prio_dump.py")
        with open(script, "w") as f:
            f.write("import ctypes, socket, subprocess, sys, threading\nk = ctypes.WinDLL('kernel32')\nk.GetPriorityClass.argtypes = [ctypes.c_void_p]\n"
                    "child = subprocess.Popen([sys.executable, '-c', 'input()'], stdin=subprocess.PIPE, creationflags=0x08000000)\n"
                    "seen = [k.GetPriorityClass(-1), k.GetPriorityClass(int(child._handle))]\nchild.communicate(b'\\n')\n"
                    "timer, made = threading.Timer, []\nthreading.Timer = lambda s, *a: made.append(timer(0, *a)) or made[0]\n"
                    "s = socket.socket()\ns.bind(('127.0.0.1', 0))\ns.listen()\nfor t in made:\n    t.join()\n"
                    "open('prio.txt', 'w').write(repr(seen + [k.GetPriorityClass(-1)]))\n")
        proc = comp.spawn("priopart", dict(part, cmd=[sys.executable, "prio_dump.py"], cwd=self.work))
        self.assertEqual(proc.wait(timeout=30), 0)
        return json.loads(open(os.path.join(self.work, "prio.txt")).read())

    def test_a_part_starts_at_normal_priority_and_goes_below_once_it_is_up_so_the_game_wins_when_the_cpu_is_short(self):
        self.assertEqual(self.priority_of({}), [0x20, 0x4000, 0x4000])          # NORMAL_PRIORITY_CLASS, then BELOW_NORMAL_PRIORITY_CLASS
        self.assertEqual(comp.part_priority_flags({}), comp.BELOW_NORMAL_PRIORITY_CLASS)

    @needs_ai
    def test_the_voice_server_keeps_the_normal_priority_it_plays_audio_itself(self):
        self.assertEqual(self.priority_of({"priority": "normal"}), [0x20] * 3)      # NORMAL_PRIORITY_CLASS
        self.assertEqual(comp.parts()["tts"].get("priority"), "normal")
        self.assertTrue(all(p.get("priority") != "normal" for name, p in comp.parts().items() if name not in ("tts", "gamestate")))


# ---------------------------------------------------------------- game watch
class GameWatchTests(Base):
    def test_own_process_is_alive_with_the_right_start_time_and_gone_with_a_wrong_one(self):
        start = comp.process_start(os.getpid())
        self.assertGreater(start, 0)
        self.assertTrue(comp.game_alive(os.getpid(), start))
        self.assertTrue(comp.game_alive(os.getpid()))                 # no start time given: only the id counts
        self.assertFalse(comp.game_alive(os.getpid(), start + 10_000_000))     # the id was reused by another program

    def test_an_ended_process_is_gone(self):
        g, game = self.game()
        self.assertTrue(comp.game_alive(*game))
        kill(g)
        self.assertFalse(comp.game_alive(*game))
        self.assertFalse(comp.game_alive(g.pid))

    def test_an_id_that_never_existed_is_gone(self):
        self.assertFalse(comp.game_alive(1_999_999_996))

    def test_the_exit_of_the_game_stops_every_part_within_10_seconds(self):
        g, game = self.game()
        ps = {"gamestate": self.part(port=8981), "overlay": self.part(port=8982), "brain": self.part(port=8983),
              "talk": self.part("grandparent.py", port=8984), "tts": self.part(port=8985, optional=True)}
        t, box = self.run_in_thread(game=game, ps=ps)
        self.wait_for(lambda: len(self.pidfile().get("children", {})) == 5, what="five parts to start")
        self.wait_for(lambda: os.path.isfile(os.path.join(self.work, "grandchild.pid")), what="the grandchild")
        children = list(self.pidfile()["children"].values())
        grandchild = int(open(os.path.join(self.work, "grandchild.pid")).read())
        # with the creation time, so a process id that Windows hands to another program after the part has ended is not "still running"
        started = {pid: comp.process_start(pid) for pid in children + [grandchild]}
        for pid in children + [grandchild]:
            self.assertTrue(comp.game_alive(pid, started[pid]), pid)
        t0 = time.time()
        kill(g)
        t.join(timeout=15)
        took = time.time() - t0
        self.assertFalse(t.is_alive(), "the supervisor did not end")
        self.assertNotIn("error", box, box)
        self.assertEqual(box.get("rc"), 0)
        self.assertLess(took, 10, "stopping took %.1f s" % took)
        for pid in children + [grandchild]:
            self.assertFalse(comp.game_alive(pid, started[pid]), "pid %d still runs" % pid)
        self.assertFalse(os.path.exists(comp.PIDFILE), "the pid file of a finished supervisor must go")
        self.assertIn("the game (pid %d) has ended" % game[0], self.supervisor_log())

    def test_the_game_and_its_start_time_are_in_the_pid_file(self):
        g, game = self.game()
        t, box = self.run_in_thread(game=game, ps={"gamestate": self.part(port=8981)})
        self.wait_for(lambda: self.pidfile().get("children"), what="the part to start")
        self.assertEqual(self.pidfile()["game"], list(game))
        kill(g)
        t.join(timeout=15)

    def test_the_pid_file_holds_the_creation_times_of_the_supervisor_and_its_parts(self):
        stop = threading.Event()
        t, box = self.run_in_thread(ps={"gamestate": self.part(port=8981)}, stop=stop)
        try:
            self.wait_for(lambda: self.pidfile().get("children"), what="the part to start")
            doc = self.pidfile()
            self.assertEqual(doc["pid_start"], comp.process_start(os.getpid()))
            pid = doc["children"]["gamestate"]
            self.assertTrue(doc["child_starts"]["gamestate"])
            self.assertEqual(doc["child_starts"]["gamestate"], comp.process_start(pid))
        finally:
            stop.set()
            t.join(timeout=15)

    def test_a_crash_of_the_supervisor_loop_still_stops_the_parts(self):
        g, game = self.game()
        calls = {"n": 0}
        real = comp.game_alive

        def flaky(pid, start=0):
            calls["n"] += 1
            if calls["n"] > 3:
                raise RuntimeError("boom")
            return real(pid, start)
        seen = {}
        with mock.patch.object(comp, "game_alive", flaky):
            t, box = self.run_in_thread(game=game, ps={"gamestate": self.part(port=8981)})
            self.wait_for(lambda: self.pidfile().get("children", {}).get("gamestate"), what="the part to start")
            seen["pid"] = self.pidfile()["children"]["gamestate"]
            t.join(timeout=20)
        self.assertIn("error", box)
        self.assertFalse(comp.game_alive(seen["pid"]))
        self.assertIn("supervisor crashed", self.supervisor_log())

    def test_the_kill_job_ends_a_part_when_its_supervisor_is_killed(self):
        helper = os.path.join(self.work, "job_helper.py")
        with open(helper, "w") as f:
            f.write("import subprocess, sys, time\n"
                    "sys.path.insert(0, sys.argv[1])\n"
                    "import aot3_supervisor as c\n"
                    "job = c.KillJob()\n"
                    "p = subprocess.Popen([sys.executable, 'sleeper.py'], cwd=sys.argv[2], creationflags=0x08000000)\n"
                    "assert job.add(p), 'the part could not be put in the job'\n"
                    "open(sys.argv[3], 'w').write(str(p.pid))\n"
                    "time.sleep(300)\n")
        out = os.path.join(self.work, "job_child.pid")
        sup = subprocess.Popen([sys.executable, helper, HERE, self.work, out], creationflags=NO_WINDOW)
        self.games.append(sup)
        self.wait_for(lambda: os.path.isfile(out) and open(out).read().strip(), what="the part of the helper")
        child = int(open(out).read())
        self.assertTrue(comp.game_alive(child))
        kill(sup)
        self.wait_for(lambda: not comp.game_alive(child), seconds=10, what="the part to be ended by the job")


# ---------------------------------------------------------------- one supervisor
class SingleInstanceTests(Base):
    def test_a_second_supervisor_is_refused_until_the_first_lets_go(self):
        name = "Local\\AOT3Test_" + uuid.uuid4().hex
        first = comp.take_single_instance(name)
        self.assertTrue(first)
        self.assertIsNone(comp.take_single_instance(name))
        comp._k32().CloseHandle(first)
        again = comp.take_single_instance(name)
        self.assertTrue(again)
        comp._k32().CloseHandle(again)

    def test_run_exits_with_3_and_starts_nothing_when_another_supervisor_runs(self):
        name = "Local\\AOT3Test_" + uuid.uuid4().hex
        held = comp.take_single_instance(name)
        try:
            rc = comp.run(ps={"gamestate": self.part(port=8981)}, lock_name=name, notice=False)
        finally:
            comp._k32().CloseHandle(held)
        self.assertEqual(rc, 3)
        self.assertFalse(os.path.exists(comp.PIDFILE))
        self.assertIn("another supervisor is already running", self.supervisor_log())


# ---------------------------------------------------------------- setup-required.json
class SetupRequiredTests(Base):
    def required(self):
        try:
            with open(os.path.join(self.data, "setup-required.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def test_the_file_is_written_in_the_runtime_data_folder_named_by_aot3_data(self):
        comp.write_setup_required({"brain": {"reason": "x", "port": 1}})
        self.assertTrue(os.path.isfile(os.path.join(self.data, "setup-required.json")))

    def test_a_required_part_that_dies_five_times_is_reported_once_with_its_log(self):
        g, game = self.game()
        notices = []
        ps = {"gamestate": self.part("crasher.py", port=8981), "overlay": self.part(port=8982),
              "talk": self.part("crasher.py", port=8984, optional=True)}
        t, box = self.run_in_thread(game=game, ps=ps, notifier=lambda title, text: notices.append((title, text)))
        self.wait_for(lambda: self.required() is not None, what="setup-required.json")
        doc = self.required()
        self.assertEqual([p["part"] for p in doc["problems"]], ["gamestate"])        # the optional crasher is not required
        pr = doc["problems"][0]
        self.assertIn("5 times", pr["reason"])
        self.assertTrue(any("lost_package" in row for row in pr["log_tail"]), pr["log_tail"])
        self.wait_for(lambda: len(notices) == 1, what="the notice")
        self.assertEqual(notices[0][0], "AOT3 mods")
        self.assertIn("AOT3 Game State", notices[0][1])
        self.assertLessEqual(len(notices[0][1]), 255)
        time.sleep(1.2)
        self.assertEqual(len(notices), 1, "the player is told once per part")
        kill(g)
        t.join(timeout=15)

    def test_a_missing_program_file_is_reported_at_once(self):
        g, game = self.game()
        notices = []
        ps = {"brain": {"cmd": [sys.executable, "not_there.py"], "cwd": self.work, "port": 8983},
              "gateway": {"cmd": [sys.executable, "not_there.py"], "cwd": self.work, "port": 8980, "optional": True}}
        t, box = self.run_in_thread(game=game, ps=ps, notifier=lambda title, text: notices.append(text))
        self.wait_for(lambda: self.required() is not None, what="setup-required.json")
        doc = self.required()
        self.assertEqual([p["part"] for p in doc["problems"]], ["brain"])
        self.assertIn("missing", doc["problems"][0]["reason"])
        self.wait_for(lambda: len(notices) == 1, what="the notice")
        kill(g)
        t.join(timeout=15)

    def test_one_part_that_cannot_be_spawned_keeps_the_other_parts_running(self):
        stop = threading.Event()
        self.addCleanup(stop.set)
        ps = {"healthy": self.part(port=8988), "broken": self.part(port=8989)}
        spawn = comp.spawn

        def spawn_part(name, *args):
            if name == "broken":
                raise OSError("cannot start test part")
            return spawn(name, *args)

        with mock.patch.object(comp, "spawn", side_effect=spawn_part), mock.patch.object(comp, "healthy", return_value=False):
            t, box = self.run_in_thread(ps=ps, stop=stop, notifier=lambda *_: None)
            try:
                self.wait_for(lambda: (self.required() and self.pidfile().get("children")) or not t.is_alive(),
                              what="failed start report and running parts")
                self.assertNotIn("error", box)
                self.assertTrue(comp.game_alive(self.pidfile()["children"]["healthy"]))
                self.assertEqual([p["part"] for p in self.required()["problems"]], ["broken"])
            finally:
                stop.set()
                t.join(15)

    def test_a_missing_python_is_named_as_such(self):
        g, game = self.game()
        ps = {"brain": {"cmd": [os.path.join(self.tmp, "no", "python.exe"), "x.py"], "cwd": self.work, "port": 8983}}
        t, box = self.run_in_thread(game=game, ps=ps, notifier=lambda *a: None)
        self.wait_for(lambda: self.required() is not None, what="setup-required.json")
        self.assertIn("Python", self.required()["problems"][0]["reason"])
        kill(g)
        t.join(timeout=15)

    def test_a_part_that_comes_up_clears_its_entry_and_the_file(self):
        g, game = self.game()
        up = {"on": False}
        ps = {"brain": {"cmd": [sys.executable, "not_there.py"], "cwd": self.work, "port": 8983}}
        with mock.patch.object(comp, "healthy", lambda port: up["on"]):
            t, box = self.run_in_thread(game=game, ps=ps, notifier=lambda *a: None)
            self.wait_for(lambda: self.required() is not None, what="setup-required.json")
            up["on"] = True
            self.wait_for(lambda: self.required() is None, what="the file to go once the part answers")
            kill(g)
            t.join(timeout=15)

    def test_a_notifier_that_fails_never_stops_the_supervisor(self):
        def boom(title, text):
            raise OSError("no powershell")
        self.assertIsNone(comp.surface_problem("brain", "x", {}, notifier=boom))
        self.assertIn("could not show the notice", self.supervisor_log())

    def test_the_balloon_script_parses_and_reaches_the_text_through_the_environment(self):
        seen = {}

        def fake_popen(args, **kw):
            seen["args"], seen["env"] = args, kw["env"]
            return mock.Mock()
        with mock.patch.object(comp.subprocess, "Popen", fake_popen):
            comp.notify_balloon("AOT3 mods", "It's \"quoted\" and $weird `text`")
        self.assertIn("-WindowStyle", seen["args"])
        self.assertEqual(seen["args"][seen["args"].index("-WindowStyle") + 1], "Hidden")
        self.assertEqual(seen["env"]["AOT3_NOTIFY_TEXT"], "It's \"quoted\" and $weird `text`")
        script = base64.b64decode(seen["args"][-1]).decode("utf-16-le")
        self.assertNotIn("quoted", script)
        env = dict(os.environ, AOT3_SCRIPT=script)
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                            "$null = [scriptblock]::Create($env:AOT3_SCRIPT); 'parsed'"],
                           capture_output=True, text=True, env=env, timeout=60, creationflags=NO_WINDOW)
        self.assertEqual(r.stdout.strip(), "parsed", r.stderr)      # parsed only, it is never run, so no balloon appears


class PartEnvTests(unittest.TestCase):
    """Every part gets OPENBLAS_NUM_THREADS=1 unless the player set it, and never asks Windows through _wmi."""
    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="aot3 part env ")
        self.addCleanup(shutil.rmtree, self.work, True)

    def without_blas_var(self):
        env = {k: v for k, v in os.environ.items() if k.upper() != "OPENBLAS_NUM_THREADS"}
        return mock.patch.dict(os.environ, env, clear=True)

    def test_a_started_part_sees_the_variable(self):
        script = os.path.join(self.work, "env_dump.py")
        with open(script, "w") as f:
            f.write("import json, os, platform, ssl, sys, urllib.request\nreads = []\nssl.SSLContext.load_default_certs = lambda *a, **k: reads.append(1)\n"
                    "opener = urllib.request.build_opener()\nbuilt = len(reads)\ntry:\n    opener.open('https://127.0.0.1:1/', timeout=1)\nexcept OSError:\n    pass\n"
                    "json.dump([os.environ.get('OPENBLAS_NUM_THREADS'), sys.modules['_wmi'], bool(platform.machine()), built, len(reads), os.environ.get('TCL_LIBRARY')], open('env.json', 'w'))\n")
        logs = os.path.join(self.work, "logs")
        os.makedirs(logs)
        with self.without_blas_var(), mock.patch.object(comp, "LOGS", logs), mock.patch.dict(os.environ, {"TCL_LIBRARY": self.work}):
            proc = comp.spawn("envpart", {"cmd": [sys.executable, "env_dump.py"], "cwd": self.work}, clean=True)
            self.assertEqual(proc.wait(timeout=30), 0)
        with open(os.path.join(self.work, "env.json")) as f:
            self.assertEqual(json.load(f), ["1", None, True, 0, 1, None], "the certificates of Windows are read at the first https request, not before")

    def test_a_part_may_print_a_name_that_the_code_page_does_not_have(self):
        with open(os.path.join(self.work, "say.py"), "w") as f:
            f.write("print('Jos\\u00e9 \\u591c')\n")
        env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONIOENCODING", "PYTHONUTF8")}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(comp, "LOGS", self.work):
            proc = comp.spawn("saypart", {"cmd": [sys.executable, "say.py"], "cwd": self.work}, clean=False)
            self.assertEqual(proc.wait(timeout=30), 0)
        with open(os.path.join(self.work, "saypart.log"), encoding="utf-8", errors="replace") as f:
            self.assertIn("Jos\u00e9 \u591c", f.read())


# ---------------------------------------------------------------- the command line
class CommandLineTests(unittest.TestCase):
    def test_bad_game_arguments_exit_2(self):
        for argv in (["run", "--game-pid"], ["run", "--game-pid", "abc"], ["run", "--game-start", "5"], ["run", "--game-pid", "0"],
                     ["run", "--game-pid", "5", "--game-start", "x"]):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(comp.main(argv), 2, argv)
            self.assertIn("run:", err.getvalue())


class InstalledModsTests(unittest.TestCase):
    """Only the parts of the mods that are installed are started: the Mod Loader download works alone, with Menu Creation, and with
    AI Companions, and another author's mod can list its own parts in parts.json."""

    LOADER = ("aot3-gamestate", "aot3-events", "aot3-hotkeys", "aot3-launcher")
    MENU = ("aot3-overlay", "aot3-settings", "aot3-menu")
    AI = ("aot3-ai-companions", "aot3-ai-gateway", "aot3-voice", "aot3-support")

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aot3 installed mods ")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.mods = os.path.join(self.tmp, "mods")
        os.makedirs(self.mods)
        for patch in (mock.patch.object(comp, "MODS", self.mods), mock.patch.object(comp, "LOGS", os.path.join(self.tmp, "logs")),
                      mock.patch.dict(os.environ, {"AOT3_DATA": os.path.join(self.tmp, "data")})):
            patch.start()
            self.addCleanup(patch.stop)
        os.makedirs(os.path.join(self.tmp, "logs"))

    def install(self, *folders):
        for f in folders:
            os.makedirs(os.path.join(self.mods, f), exist_ok=True)

    def names(self):
        return sorted(comp.parts(py=sys.executable))

    def test_the_voice_is_looked_for_where_the_installed_version_listens(self):
        self.install("aot3-voice")
        file = os.path.join(self.mods, "aot3-voice", "parts.json")
        for text, port in ((None, 8766), ("{broken", 8766), ('{"format": 1, "parts": [{"name": "tts", "script": "aot3_voice.py", "port": 8806}]}', 8806)):
            if text:
                with open(file, "w") as f:
                    f.write(text)
            tts = comp.parts(py=sys.executable)["tts"]
            self.assertEqual((tts["port"], "--port" in tts["cmd"]), (port, False), text)     # an older voice must stay where its talk service looks

    @needs_ai
    def test_the_old_name_of_the_supervisor_is_the_supervisor(self):
        old = os.path.join(os.path.dirname(HERE), "aot3-ai-companions")
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import aot3_companions as c, aot3_supervisor as s; "
                "print(c is s, hasattr(c, 'parts'))")
        out = subprocess.run([sys.executable, "-c", code, old], capture_output=True, text=True, creationflags=NO_WINDOW)
        self.assertEqual(out.stdout.split(), ["True", "True"], out.stderr)
        help_out = subprocess.run([sys.executable, os.path.join(old, "aot3_companions.py"), "--help"], capture_output=True, text=True,
                                  creationflags=NO_WINDOW)
        self.assertEqual(help_out.returncode, 0)
        self.assertIn("aot3_supervisor.py", help_out.stdout)


# ---------------------------------------------------------------- the quit path of the parts
POLITE = (UP + "import atexit, time\n"
          "atexit.register(lambda: open('polite.atexit', 'w').write('atexit'))\n"
          "try:\n    while True:\n        time.sleep(0.2)\n"
          "finally:\n    open('polite.finally', 'w').write('finally')\n")
# a part that swallows the interrupt and carries on: it never quits, only the timeout ends it
HUNG = UP + "import time\nwhile True:\n    try:\n        time.sleep(0.2)\n    except KeyboardInterrupt:\n        pass\n"
TKPART = ("import tkinter as tk\n"
          "root = tk.Tk()\nroot.withdraw()\nroot.after(0, lambda: open('tk.running', 'w').close())\n"
          "try:\n    root.mainloop()\nfinally:\n    open('tk.finally', 'w').write('finally')\n")


class LocalHealthTests(unittest.TestCase):
    def test_a_proxy_set_for_windows_does_not_hide_a_running_part(self):
        """A proxy of the PC (here through the environment, as Windows' own proxy setting does through the registry) must not
        carry the supervisor's look at a local part: through the proxy the part would count as down and be started again."""
        from http.server import BaseHTTPRequestHandler

        class Health(BaseHTTPRequestHandler):
            def do_GET(self):
                body = b'{"ok": true}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        srv = testhttp.serve(self, Health)
        dead = {"http_proxy": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "no_proxy": "", "NO_PROXY": ""}
        with mock.patch.dict(os.environ, dead):
            self.assertTrue(comp.healthy(srv.server_address[1]))


class QuitPathTests(Base):
    """How the supervisor asks the parts to quit. In L11 taskkill without /F was the only ask, and a part without a window
    (nine of the eleven) cannot be asked that way, so every part was ended by force at the end of the game."""

    def script(self, name, text):
        with open(os.path.join(self.work, name), "w") as f:
            f.write(text)

    def marker(self, name):
        return os.path.isfile(os.path.join(self.work, name))

    def spawn_one(self, script, args=()):
        p = {"cmd": [sys.executable, script] + list(args), "cwd": self.work, "port": 8990}
        proc = comp.spawn("quitpart", p)
        self.addCleanup(kill, proc)
        return proc

    def forced_calls(self):
        """Wrap _taskkill so a test can see who was ended by force (taskkill /F)."""
        calls = []
        real = comp._taskkill

        def spy(pid, force):
            calls.append((pid, force))
            return real(pid, force)
        patch = mock.patch.object(comp, "_taskkill", spy)
        patch.start()
        self.addCleanup(patch.stop)
        return calls

    # ---- the supervisor level

    def test_a_hung_part_is_ended_only_after_the_timeout_and_the_others_still_quit_politely(self):
        self.script("polite.py", POLITE)
        self.script("hung.py", HUNG)
        calls = self.forced_calls()
        stop = threading.Event()
        with mock.patch.object(comp, "STOP_GRACE", 2.0):
            t, box = self.run_in_thread(ps={"polite": self.part("polite.py", port=8981), "hung": self.part("hung.py", port=8982)},
                                        stop=stop)
            self.wait_for(lambda: len(self.pidfile().get("children", {})) == 2, what="both parts to start")
            kids = dict(self.pidfile()["children"])
            starts = {n: comp.process_start(pid) for n, pid in kids.items()}
            self.wait_up(2)
            t0 = time.time()
            stop.set()
            t.join(timeout=20)
            took = time.time() - t0
        self.assertEqual(box.get("rc"), 0)
        self.assertGreaterEqual(took, 1.9, "the hung part was ended before the timeout")
        self.assertLess(took, 12)
        self.assertEqual([c for c in calls if c[1]], [(kids["hung"], True)], "only the hung part is ended by force")
        self.assertFalse(comp.game_alive(kids["hung"], starts["hung"]))
        self.assertFalse(comp.game_alive(kids["polite"], starts["polite"]))
        log = self.supervisor_log()
        self.assertIn("hung did not quit within 2 s, ending it", log)
        self.assertNotIn("polite did not quit", log)
        self.assertIn("polite 0", log)

    def test_the_game_ending_quits_every_part_politely(self):
        self.script("polite.py", POLITE)
        calls = self.forced_calls()
        g, game = self.game()
        ps = {"gamestate": self.part("polite.py", port=8981), "overlay": self.part(port=8982), "brain": self.part(port=8983)}
        t, box = self.run_in_thread(game=game, ps=ps)
        self.wait_for(lambda: len(self.pidfile().get("children", {})) == 3, what="three parts to start")
        self.wait_up(3)
        kill(g)
        t.join(timeout=20)
        self.assertEqual(box.get("rc"), 0)
        self.assertEqual(calls, [])
        log = self.supervisor_log()
        self.assertNotIn("did not quit", log)
        self.assertIn("exit codes brain 0, gamestate 0, overlay 0", log)

    # ---- the wrapper inside the part

    def test_a_part_with_a_window_loop_quits_by_ending_the_tk_main_loop(self):
        self.script("tkpart.py", TKPART)
        proc = self.spawn_one("tkpart.py")
        end = time.time() + 30
        while not self.marker("tk.running") and proc.poll() is None and time.time() < end:
            time.sleep(0.05)
        self.assertIsNone(proc.poll(), "the window program ended by itself")
        comp.ask_to_quit(proc)
        self.assertEqual(proc.wait(timeout=10), 0)
        self.assertTrue(self.marker("tk.finally"))

    def test_closing_the_kill_job_returns_only_when_the_processes_in_it_are_gone(self):
        job = comp.KillJob()
        procs = [subprocess.Popen([sys.executable, "sleeper.py"], cwd=self.work, creationflags=NO_WINDOW) for _ in range(3)]
        self.addCleanup(lambda: [kill(p) for p in procs])
        self.assertTrue(all(job.add(p) for p in procs))
        self.assertLessEqual({p.pid for p in procs}, set(job.pids()))      # Windows may add a conhost.exe
        job.close()
        self.assertTrue(all(p.poll() is not None for p in procs), "the job returned while a process in it still ran")

    def test_a_process_without_the_pipe_is_still_asked_the_old_way(self):
        fake = mock.Mock(stdin=None, pid=4321)
        with mock.patch.object(comp, "_taskkill", return_value="ask") as tk:
            self.assertEqual(comp.ask_to_quit(fake), "ask")
        tk.assert_called_once_with(4321, False)

    # ---- the stop command

    def _fake_supervisor(self, answers):
        """A pid file for a supervisor with pid 4242 and a part 4243. Its pid counts as alive until the stop file is taken
        (answers=True: it sees the file, removes it and ends) or for ever (answers=False: it never answers)."""
        with open(comp.PIDFILE, "w") as f:
            json.dump({"pid": 4242, "pid_start": 100, "children": {"talk": 4243}, "child_starts": {"talk": 200}}, f)
        gone = threading.Event()

        def alive(pid, start=0):
            return pid == 4242 and start == 100 and not gone.is_set()

        def watcher():
            while not gone.is_set():
                if os.path.exists(comp.stop_file()):
                    os.remove(comp.stop_file())
                    gone.set()
                time.sleep(0.05)
        if answers:
            threading.Thread(target=watcher, daemon=True).start()
        self.addCleanup(gone.set)
        return alive

    def test_the_stop_command_ends_by_force_only_when_the_supervisor_does_not_answer(self):
        alive = self._fake_supervisor(False)
        with mock.patch.object(comp, "game_alive", alive), mock.patch.object(comp.subprocess, "run") as run, \
                contextlib.redirect_stdout(io.StringIO()):
            t0 = time.time()
            comp.stop(wait=1.0)
        self.assertGreaterEqual(time.time() - t0, 1.0)
        self.assertEqual([c.args[0][:3] for c in run.call_args_list], [["taskkill", "/PID", "4242"]])
        self.assertFalse(os.path.exists(comp.stop_file()), "the stop file of an unanswered request must not stay")

    def test_the_stop_command_never_ends_by_force_from_a_pid_file_without_creation_times(self):
        with open(comp.PIDFILE, "w") as f:
            json.dump({"pid": 4242, "children": {"talk": 4243}}, f)
        with mock.patch.object(comp, "game_alive", return_value=True), mock.patch.object(comp.subprocess, "run") as run, \
                contextlib.redirect_stdout(io.StringIO()):
            comp.stop(wait=0.3)
        run.assert_not_called()


class RealPartsQuitTests(Base):
    """Every real part of the mod set, started the way the supervisor starts it (comp.spawn, hidden, through the quit wrapper) on
    test ports (every port 20000 higher, the Overlay and the Menu look for a window that does not exist) and with the data folder
    that aot3_testguard made, then stopped through the supervisor's own stop_children. Each must leave with exit code 0 well inside
    the grace time. Skipped while a live part set runs on this PC (some parts call the real ports of the others)."""
    SHIFT = 20000

    def live_stack_running(self):
        if os.environ.get("TEST_LANE"):             # that machine refuses every connection of a test to a live port
            return False
        for port in comp.KNOWN_PORTS:
            probe = socket.socket()
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                return True
            finally:
                probe.close()
        return False

    def test_every_part_quits_by_itself_with_exit_code_0(self):
        if self.live_stack_running():
            self.skipTest("a live set of parts is running on this PC")
        with open(os.path.join(self.data, "aot3-voice.json"), "w") as f:
            json.dump({"voice_provider": "off"}, f)          # the voice server starts without its models (60 to 85 s less)
        with mock.patch.dict(os.environ, {comp.PROOF_SHIFT_ENV: str(self.SHIFT)}):
            ps = sdev.parts(test=True)
        self.assertTrue(ps, "no part is installed here")
        for name, p in ps.items():
            self.assertGreater(p["port"], self.SHIFT, name)
        started, early, procs = [], {}, {}
        for name, p in ps.items():                           # all at once, the slowest start is the wait
            procs[name] = comp.spawn(name, p, clean=False)
            self.addCleanup(kill, procs[name])
        end = time.time() + 60
        for name, p in ps.items():
            with self.subTest(part=name):
                proc = procs[name]
                while time.time() < end and proc.poll() is None and not REAL_HEALTHY(p["port"]):
                    time.sleep(0.25)
                if proc.poll() is not None:
                    early[name] = proc.returncode            # could not start here (a missing package or model): nothing to quit
                    continue
                self.assertTrue(REAL_HEALTHY(p["port"]), "%s never answered" % name)
                t0 = time.time()
                comp.stop_children({name: proc}, grace=comp.STOP_GRACE)
                took = time.time() - t0
                self.assertEqual(proc.returncode, 0, "%s did not quit with code 0 (%s)" % (name, proc.returncode))
                self.assertLess(took, comp.STOP_GRACE - 1, "%s needed the whole grace time" % name)
                started.append(name)
        self.assertNotIn("did not quit", self.supervisor_log())
        self.assertGreaterEqual(len(started), max(1, len(ps) - 1), "parts that could not start here: %r" % early)


class ControlTests(Base):
    """mods.txt switches parts off, supervisor.control restarts, stops and starts a part of a running supervisor (the Mod Loader
    window uses both)."""

    def setUp(self):
        super().setUp()
        self.mods = os.path.join(self.tmp, "mods")
        os.makedirs(self.mods)
        p = mock.patch.object(comp, "MODS", self.mods)
        p.start()
        self.addCleanup(p.stop)

    def test_bad_requests_are_refused_when_written_and_logged_when_read(self):
        ctl = comp.supervisor_control
        with self.assertRaises(ValueError):
            ctl.request(self.logs, "kill", "events")
        with self.assertRaises(ValueError):
            ctl.request(self.logs, "stop", "../x")
        with open(os.path.join(self.logs, ctl.CONTROL), "w") as f:
            f.write("restart events\nformat c\n\n")
        self.assertEqual(ctl.take_requests(self.logs), [("restart", "events"), ("bad", "format c")])
        self.assertEqual(ctl.take_requests(self.logs), [])
        self.assertFalse(os.path.exists(os.path.join(self.logs, ctl.CONTROL)))

    def test_a_switched_off_part_is_not_started_and_is_named_in_the_pid_file(self):
        comp.supervisor_control.write_mods_txt(self.mods, {"b": False})
        table = {"a": self.part(port=8981, optional=True), "b": self.part(port=8982, optional=True)}
        stop = threading.Event()
        with mock.patch.object(comp, "parts", lambda *a, **k: dict(table)):
            t, box = self.run_in_thread(stop=stop)
            self.wait_for(lambda: self.pidfile().get("children"), what="the part to start")
        self.assertEqual(list(self.pidfile()["children"]), ["a"])
        self.assertEqual(self.pidfile()["off"], ["b"])
        self.assertIn("switched off in mods.txt, not started: b", self.supervisor_log())
        stop.set()
        t.join(timeout=20)

    def test_restart_stop_and_start_through_the_control_file(self):
        ctl = comp.supervisor_control
        stop = threading.Event()
        t, box = self.run_in_thread(ps={"a": self.part(port=8981, optional=True), "b": self.part(port=8982, optional=True)}, stop=stop)
        self.wait_for(lambda: len(self.pidfile().get("children", {})) == 2, what="two parts")
        first = self.pidfile()["children"]["a"]
        ctl.request(self.logs, "restart", "a")
        self.wait_for(lambda: self.pidfile().get("children", {}).get("a") not in (None, first), what="a new process for a")
        self.assertFalse(comp.game_alive(first))
        ctl.request(self.logs, "stop", "b")
        self.wait_for(lambda: "b" not in self.pidfile().get("children", {}), what="b to stop")
        self.assertEqual(self.pidfile()["stopped"], ["b"])
        time.sleep(1.0)                               # a stopped part is not started again by the normal pass
        self.assertNotIn("b", self.pidfile().get("children", {}))
        ctl.request(self.logs, "start", "b")
        self.wait_for(lambda: "b" in self.pidfile().get("children", {}), what="b to start again")
        self.assertEqual(self.pidfile()["stopped"], [])
        ctl.request(self.logs, "restart", "nothere")
        self.wait_for(lambda: "no such part here" in self.supervisor_log(), what="the unknown part line")
        log = self.supervisor_log()
        self.assertNotIn("died 5 times", log)
        self.assertIn("supervisor.control: restart a", log)
        stop.set()
        t.join(timeout=20)
        self.assertEqual(box.get("rc"), 0)


# ---------------------------------------------------------------- error reports and usage stats (AOT3 Support)
class FakeTelemetry:
    """Stands in for aot3_telemetry.Telemetry: records what the supervisor tells it."""

    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            if self.fail:
                raise RuntimeError("telemetry broke")
        return call

    def names(self):
        return [c[0] for c in self.calls]


class TelemetryTests(Base):
    def run_with(self, tel, notice=True, ps=None, seconds=1.5, game=True, until=None):
        g, gm = self.game()
        stop = threading.Event()
        with mock.patch.object(comp, "start_telemetry", return_value=tel) as starter, mock.patch.object(comp, "setup_notice"):
            t, box = self.run_in_thread(game=gm if game else None, ps=ps or {}, notice=notice, stop=stop)
            end = time.monotonic() + seconds
            while time.monotonic() < end and not (until and until in tel.names()):
                time.sleep(0.05)
            stop.set()
            t.join(timeout=20)
        return starter, box

    def test_a_part_that_crashes_is_reported_once_per_exit_with_the_exit_code(self):
        tel = FakeTelemetry()
        self.run_with(tel, ps={"talk": self.part("crasher.py", port=8986)}, seconds=20, until="record_part_exit")
        exits = [c for c in tel.calls if c[0] == "record_part_exit"]
        self.assertTrue(exits)
        self.assertEqual(exits[0][1][:2], ("talk", 3))
        self.assertIn("parts_up", exits[0][2])

    def test_a_broken_telemetry_or_pid_file_never_stops_the_supervisor(self):
        tel = FakeTelemetry(fail=True)
        with mock.patch.object(comp, "PIDFILE", os.path.join(comp.LOGS, "no folder", "x.json")):
            _, box = self.run_with(tel, ps={"talk": self.part("crasher.py", port=8989)}, seconds=2)
        self.assertEqual(box.get("rc"), 0)
        self.assertNotIn("error", box)

    def test_tests_and_the_install_proof_never_start_telemetry(self):
        starter, _ = self.run_with(FakeTelemetry(), notice=False, seconds=0.5)
        starter.assert_not_called()
        with mock.patch.dict(os.environ, {comp.PROOF_SHIFT_ENV: "5"}):
            starter, _ = self.run_with(FakeTelemetry(), notice=True, seconds=0.5)
        starter.assert_not_called()
