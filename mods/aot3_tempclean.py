"""Temp folders clean up after themselves (AI Mod Kit release playbook rule 14, owner 16 Dec 2026).

Two helpers, both only for folders of the temp directory:

  track_mkdtemp()      every tempfile.mkdtemp (and so every TemporaryDirectory, in the whole process) is remembered and deleted when the
                       process ends. aot3_testguard turns it on for every mod test, so a test that forgets its own cleanup
                       leaves nothing behind (before this, one machine held 313 "aot3 gs switch" folders and 72 "aot3 gs test" ones).
  sweep_stale(...)     deletes folders of known prefixes that a killed process left behind and that are older than a limit. A build calls
                       it for its own prefixes at the start.

rmtree here tolerates read only files and a file that is still locked for a moment (it tries again), and it never raises.
"""
import atexit
import os
import shutil
import stat
import sys
import tempfile
import threading
import time

_lock = threading.Lock()
_made = []                       # folders this process made with mkdtemp
_installed = False
# Prefixes of folders that only our own builds and tests make in the temp directory (a folder of another prefix is never swept).
BUILD_PREFIXES = ("aot3 install test ", "aot3 install proof ", "aot3 live proof ", "aot3 local pack ", "aot3 local pins ", "aot3 embed stage ")
TEST_PREFIXES = ("aot3 ", "aot3-", "aot3_")


# On the owner's PC the tests keep their temp folders here, because Windows Defender skips this folder (owner, 23 Dec 2026: scanning small
# test files took 7 of 32 cores). Only test data goes there, nothing downloaded.
DEV_TEMP = "E:\\Temp\\dev-tests"


def use_dev_temp(folder=None):
    """Moves the temp folder of this process and of its children to DEV_TEMP. Nothing changes on another system, when that folder is missing, or
    when a test already gave this process a temp folder in there. Call it before the first temp file. True when the folder is in use."""
    folder = folder or DEV_TEMP
    if os.name != "nt" or not os.path.isdir(folder):
        return False
    root = os.path.normcase(os.path.realpath(folder)) + os.sep
    chosen = [p for p in map(os.environ.get, ("TEMP", "TMP", "TMPDIR")) if p and os.path.normcase(os.path.realpath(p)).startswith(root)]
    for name in ("TEMP", "TMP", "TMPDIR"):
        os.environ[name] = chosen[0] if chosen else folder
    tempfile.tempdir = None          # tempfile remembers its first answer
    return True


def temp_root():
    return os.path.normcase(os.path.realpath(tempfile.gettempdir()))


def under_temp(path):
    p = os.path.normcase(os.path.realpath(path))
    root = temp_root().rstrip("\\/")
    return p.startswith(root + os.sep) and p != root


def _writable(func, path, exc_info=None):
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def rmtree(path, tries=4, wait=0.5):
    """Deletes a folder tree and returns True when it is gone. Tries again when a file is still locked. Never raises."""
    for n in range(tries):
        if not os.path.exists(path):
            return True
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(path, onexc=_writable)
            else:
                shutil.rmtree(path, onerror=_writable)
        except OSError:
            pass
        if not os.path.exists(path):
            return True
        if n + 1 < tries:
            time.sleep(wait)
    return not os.path.exists(path)


def _hook(event, args):
    if event == "tempfile.mkdtemp":
        with _lock:
            _made.append(str(args[0]))


def made_folders():
    with _lock:
        return list(_made)


def cleanup_made():
    """Deletes the folders of this process that are still there. Returns how many it deleted."""
    with _lock:
        paths, _made[:] = list(_made), []
    n = 0
    for p in reversed(paths):
        try:
            if os.path.isdir(p) and under_temp(p) and rmtree(p, tries=2, wait=0.2):
                n += 1
        except Exception:
            pass
    return n


def track_mkdtemp():
    """Switch it on once per process (a second call does nothing)."""
    global _installed
    if _installed or getattr(sys, "_aot3_tempclean", False):
        return
    _installed = True
    sys._aot3_tempclean = True
    sys.addaudithook(_hook)
    atexit.register(cleanup_made)


def sweep_stale(prefixes, older_than_s, now=None, folder=None, dry_run=False):
    """Deletes the sub folders of the temp directory (or folder) whose name starts with one of prefixes and that were last changed more than
    older_than_s seconds ago. Returns the list of paths it deleted (or would delete). A folder that cannot be deleted is skipped."""
    folder = folder or tempfile.gettempdir()
    now = time.time() if now is None else now
    gone = []
    try:
        names = os.listdir(folder)
    except OSError:
        return gone
    for n in names:
        if not n.startswith(tuple(prefixes)):
            continue
        p = os.path.join(folder, n)
        try:
            if not os.path.isdir(p) or os.path.islink(p) or now - os.stat(p).st_mtime < older_than_s:
                continue
        except OSError:
            continue
        if dry_run or rmtree(p, tries=2, wait=0.2):
            gone.append(p)
    return gone
