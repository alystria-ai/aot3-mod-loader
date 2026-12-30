"""Keeps the mod tests off the live data folder (%LOCALAPPDATA%\\AOT3Mods, or the folder AOT3_DATA names when it was moved).

Live round L7 (8 Dec 2026) found tests writing last_talk.json and others into the real data folder while the game ran. Every
test file starts with

    try:
        import aot3_testguard  # noqa: F401   (mods\\aot3_testguard.py, before the first import of a mod)
    except ImportError:
        pass

which does three things, in this order, the moment it is imported:

 1. Isolates. When AOT3_DATA is not set, or names the live folder, it is set to a new temp folder (removed at exit). The mods read
    AOT3_DATA when they are imported, and child processes started by a test inherit it, so almost nothing reaches the live folder
    in the first place. A test that sets AOT3_DATA itself for its own temp folder is left alone.
 2. Blocks. A Python audit hook refuses every write into the live folder made by this process (open for writing, remove, rename,
    replace, mkdir, rmdir, truncate, copyfile) with a PermissionError. Reads are fine. Nothing is ever deleted there.
 3. Fails. Each write that was refused is remembered, and the test that was running when it happened (a server thread of the test
    included) is reported as FAILED with the path and where it came from, even when the code under test swallowed the error.

 4. Keeps off the live services. A connection from this process to a port of the mod set on this machine (8795 to 8805, the brain,
    talk service, Game State, Events, overlay, voice and the rest, and 8766 of an older voice server) is refused at once with
    ConnectionRefusedError, so a test that forgot to stub a call never waits for a connect timeout or talks to the running
    stack. The refusal is listed in BLOCKED and in a line at exit, it does not fail the test (code that fails open is tested that
    way on purpose). Tests that need a server start their own on a random free port.

Not covered on purpose: another process (the live stack) writing into the folder while a test runs. That is not the test's doing.
Set AOT3_TESTGUARD=0 to switch the guard off (only to look at a problem, never for a real run).
"""
import atexit
import ctypes
import os
import shutil
import socketserver
import sys
import tempfile
import threading
import traceback
import unittest

try:
    import aot3_tempclean
    aot3_tempclean.use_dev_temp()     # before the first temp file: E:\Temp\dev-tests when the PC has it, for this process and its children
except ImportError:
    aot3_tempclean = None
ENABLED = os.environ.get("AOT3_TESTGUARD", "1") != "0"
VIOLATIONS = []                 # (path, how it was reached), in the order they happened
_lock = threading.Lock()
_TMP_ROOT = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
DEAD_PORT = 1            # nobody listens here: refused at once, where Windows itself tries a closed port for 2 s
SERVICE_PORTS = frozenset(list(range(8795, 8807)) + [8766])     # 8805 is the Mod Loader window, 8806 the voice server (8766 in older ones)
BLOCKED = []                    # (host, port) of every refused connection
_LOOPBACK = {"127.0.0.1", "localhost", "::1", "0.0.0.0", ""}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC


def dev(*parts):
    """The path of a big file or folder that git does not hold (the game exe, downloads, built zips): in this checkout, else below the folder AOT3_DEV."""
    near, far = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), *parts), os.environ.get("AOT3_DEV")
    return near if os.path.exists(near) or not far else os.path.join(far, *parts)


def away_only(cls):
    """Class decorator for tests that start a real window process: Tk's window is in front for a moment even while hidden, which takes the keyboard from
    whoever is typing. They are skipped while the PC had input in the last 10 minutes. AOT3_WINDOW_TESTS=1 runs them anyway."""
    before = cls.setUpClass

    def set_up(klass):
        if os.name == "nt" and os.environ.get("AOT3_WINDOW_TESTS") != "1":
            last = (ctypes.c_uint * 2)(8, 0)
            if ctypes.windll.user32.GetLastInputInfo(last) and (ctypes.windll.kernel32.GetTickCount() - last[1]) & 0xFFFFFFFF < 600000:
                raise unittest.SkipTest("the PC is in use, window tests wait (AOT3_WINDOW_TESTS=1 runs them)")
        before.__func__(klass)
    cls.setUpClass = classmethod(set_up)
    return cls


def here(test):
    """Marks a test (or a class of tests) that only this PC can run: Windows itself, a file that never leaves it (game data, built DLLs, the kit). On the
    office machine a marked test does not exist, so the rest of its file can pass there. mods/run_here.py runs all marked tests on this PC."""
    if os.name != "nt":
        return None
    test._aot3_here = True
    return test


def _norm(p):
    return os.path.normcase(os.path.realpath(p))


def _live_folders(env_before):
    """The folders that are the live data folder: the Windows default, and AOT3_DATA when it was set before the guard ran and does
    not sit in the temp folder (a test runner may have set it to its own temp folder)."""
    out = set()
    base = os.environ.get("LOCALAPPDATA")
    if base:
        out.add(_norm(os.path.join(base, "AOT3Mods")))
    if env_before and not _is_under(_norm(env_before), _TMP_ROOT):
        out.add(_norm(env_before))
    return out


def _is_under(path, folder):
    return path == folder or path.startswith(folder.rstrip("\\/") + os.sep)


_env_before = os.environ.get("AOT3_DATA")
LIVE = _live_folders(_env_before)
_NEEDLES = {os.path.basename(f.rstrip("\\/")) for f in LIVE if os.path.basename(f.rstrip("\\/"))}   # folder names, lower case
ISOLATED = None                  # the temp folder this guard made, or None


def _isolate():
    global ISOLATED
    cur = os.environ.get("AOT3_DATA")
    if cur and _norm(cur) not in LIVE:
        return
    ISOLATED = tempfile.mkdtemp(prefix="aot3-test-data-")
    os.environ["AOT3_DATA"] = ISOLATED
    atexit.register(shutil.rmtree, ISOLATED, True)


def is_live(path):
    """True when path is the live data folder or inside it."""
    try:
        if isinstance(path, int) or path is None:
            return False
        path = os.fspath(path)
        if isinstance(path, bytes):
            path = os.fsdecode(path)
        low = path.lower()
        if not any(n in low for n in _NEEDLES):      # cheap test first: most opens are nowhere near the live folder
            return False
        p = _norm(path)
        return any(_is_under(p, f) for f in LIVE)
    except Exception:
        return False


def _refuse(path, how):
    where = "".join(traceback.format_list([f for f in traceback.extract_stack(limit=12) if "aot3_testguard" not in f.filename][-4:]))
    with _lock:
        VIOLATIONS.append((str(path), how, where))
    raise PermissionError("aot3_testguard: a test tried to %s in the live data folder: %s" % (how, path))


def _is_write(mode, flags):
    if isinstance(mode, str) and any(c in mode for c in "wax+"):
        return True
    return isinstance(flags, int) and bool(flags & _WRITE_FLAGS)


def _hook(event, args):
    try:
        if event == "open":
            path, mode, flags = args
            if _is_write(mode, flags) and is_live(path):
                _refuse(path, "open for writing")
        elif event in ("os.remove", "os.rmdir", "os.mkdir", "os.truncate"):
            if is_live(args[0]):
                _refuse(args[0], event[3:])
        elif event == "os.rename":
            for p in args[:2]:
                if is_live(p):
                    _refuse(p, "rename or replace")
        elif event == "shutil.copyfile":
            if is_live(args[1]):
                _refuse(args[1], "copy a file")
        elif event == "socket.connect":
            addr = args[1]
            if isinstance(addr, tuple) and len(addr) >= 2 and addr[0] in _LOOPBACK and addr[1] == DEAD_PORT:
                raise ConnectionRefusedError(10061, "nobody listens on this port")
            if isinstance(addr, tuple) and len(addr) >= 2 and addr[0] in _LOOPBACK and addr[1] in SERVICE_PORTS:
                with _lock:
                    BLOCKED.append((addr[0], addr[1]))
                raise ConnectionRefusedError(10061, "aot3_testguard: a test tried to reach the service port %s on this machine" % addr[1])
    except (PermissionError, ConnectionRefusedError):
        raise
    except Exception:
        pass            # the guard itself never breaks a test


def _wrap_run():
    original = unittest.TestCase.run
    if getattr(original, "_aot3_guard", False):
        return

    def run(self, result=None):
        mark = len(VIOLATIONS)
        out = original(self, result)
        new = VIOLATIONS[mark:]
        if new and result is not None:
            msg = "the test wrote into the live data folder (%d time%s), the write was refused:\n%s" % (
                len(new), "" if len(new) == 1 else "s", "\n".join("  %s (%s)\n%s" % (p, how, where) for p, how, where in new[:5]))
            try:
                raise AssertionError(msg)
            except AssertionError:
                result.addFailure(self, sys.exc_info())
        return out
    run._aot3_guard = True
    unittest.TestCase.run = run


def report():
    """Written to stderr at exit when something was refused outside any test (a thread that outlived its test)."""
    if BLOCKED:
        sys.stderr.write("aot3_testguard: %d connection(s) to a live service port were refused: %s\n" % (
            len(BLOCKED), ", ".join(sorted({str(p) for _, p in BLOCKED}))))
    if VIOLATIONS:
        sys.stderr.write("aot3_testguard: %d write(s) into the live data folder were refused: %s\n" % (
            len(VIOLATIONS), ", ".join(sorted({v[0] for v in VIOLATIONS})[:5])))


def _quick_servers():
    """6. Stops test servers at once. serve_forever looks for a stop only every half second, and a test starts up to six servers: that wait
    was most of the time of the Support tests (23 Dec 2026)."""
    original = socketserver.BaseServer.serve_forever
    if not getattr(original, "_aot3_quick", False):
        def serve_forever(self, poll_interval=0.01):
            return original(self, min(poll_interval, 0.01))
        serve_forever._aot3_quick = True
        socketserver.BaseServer.serve_forever = serve_forever


def _track_temp():
    """5. Cleans up. Every temp folder this process makes with tempfile.mkdtemp (so every TemporaryDirectory) is deleted when it ends, also when
    the test forgot to (one PC held 313 'aot3 gs switch' folders from this). Folders of a process that was killed are swept by the next build."""
    if aot3_tempclean:
        aot3_tempclean.track_mkdtemp()


if os.name != "nt":
    import aot3_linuxstand
    aot3_linuxstand.install()     # the Windows names the mods bind at import, so their tests run on the office machine too
if ENABLED:
    _isolate()
    # The shared model store (mods\model_store.py of AI Companions) belongs to every mod on the PC: a test never reads it unless the test points
    # AOT3_MODEL_STORE or AI_MODELS_DIR at a temp store of its own.
    os.environ.setdefault("AOT3_MODEL_STORE", "off")
    _track_temp()
    _quick_servers()
    if not getattr(sys, "_aot3_testguard_hook", False):
        sys._aot3_testguard_hook = True
        sys.addaudithook(_hook)
        atexit.register(report)
    _wrap_run()
