"""The C++ test programs are built once per change of their sources, not in every run (each build took 5 to 20 seconds of the compiler).

build(bat, folder, ...) runs a build batch file of a test. What it made is kept in %LOCALAPPDATA%\\aot3-test-builds under a hash of the batch
file and of every source in the folders and beside the batch file. The next run with the same hash copies it back. Tests only.

make(...) writes that batch file for a list of programs, and python_host(...) makes a folder with a python.exe that stands in for the game."""
import ctypes
import glob
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

LANE = bool(os.environ.get("TEST_LANE"))        # a test machine without a compiler: the kept programs come with the checkout
CACHE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test-builds") if LANE else os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "aot3-test-builds")
SOURCES = (".cpp", ".c", ".h", ".inc", ".def")
KEEP_DAYS = 14
VCVARS = r"C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"
NO_WINDOW = 0x08000000
needs_studio = unittest.skipUnless(LANE or os.path.exists(VCVARS), "Visual Studio 2022 Community is not installed")


def _files(top):
    return sorted(os.path.join(d, n) for d, _, names in os.walk(top) for n in names)


def _key(bat, folders):
    top = os.path.dirname(bat)
    h = hashlib.sha256()
    with open(bat, encoding="ascii") as f:
        text = f.read()
    for i, folder in enumerate((top,) + folders):          # the same sources in another checkout are the same build
        text = re.sub(re.escape(folder), "<%d>" % i, text, flags=re.I)
    h.update(text.encode())
    for folder in folders + (top,):
        for path in _files(folder):
            if path.lower().endswith(SOURCES):
                h.update(os.path.relpath(path, folder).encode())
                with open(path, "rb") as f:
                    h.update(hashlib.sha256(f.read()).digest())
    return h.hexdigest()[:40]


def build(bat, *folders):
    """Returns the finished process of the compiler, or one with code 0 when the kept files were copied back."""
    top, kept = os.path.dirname(bat), os.path.join(CACHE, _key(bat, folders))
    if os.path.isdir(kept):
        shutil.copytree(kept, top, dirs_exist_ok=True)
        os.utime(kept)
        return subprocess.CompletedProcess([bat], 0, "from " + kept, "")
    if LANE:
        raise unittest.SkipTest("the C++ test program is not built yet")
    before = set(_files(top))
    done = subprocess.run(["cmd", "/c", bat], cwd=top, creationflags=NO_WINDOW, capture_output=True, text=True, timeout=600)
    made = [p for p in _files(top) if p not in before and p.lower().endswith((".exe", ".dll", ".lib", ".bin"))]
    if done.returncode == 0 and made:
        part = "%s.%d.part" % (kept, os.getpid())
        for path in made:
            to = os.path.join(part, os.path.relpath(path, top))
            os.makedirs(os.path.dirname(to), exist_ok=True)
            shutil.copy2(path, to)
        try:
            os.rename(part, kept)
        except OSError:                    # another run was first
            shutil.rmtree(part, ignore_errors=True)
        for name in os.listdir(CACHE):
            old = os.path.join(CACHE, name)
            if time.time() - os.stat(old).st_mtime > KEEP_DAYS * 86400:
                shutil.rmtree(old, ignore_errors=True)
    return done


def make(folder, sources, *programs, before=()):
    """Builds programs into folder. Each is (name of the .exe or .dll, its source in the folder sources, more flags, libraries).
    before: lines for the batch file ahead of them. Returns their paths."""
    lines, outs = ['@echo off', 'call "%s" >nul' % VCVARS] + list(before), []
    for name, source, flags, libs in programs:
        outs.append(os.path.join(folder, name))
        lines += ["if errorlevel 1 exit /b 1", 'cl /nologo %s /EHsc /O2 /W3 %s /I"%s" /Fo"%s.obj" /Fe:"%s" "%s" %s' % (
            "/LD /MT" if name.endswith(".dll") else "", flags, sources, outs[-1], outs[-1], os.path.join(sources, source), libs)]
    bat = os.path.join(folder, "build.bat")
    with open(bat, "w", encoding="ascii") as f:
        f.write("\n".join(lines) + "\n")
    built = build(bat, sources)
    if built.returncode or not all(map(os.path.exists, outs)):
        raise AssertionError("a test program did not build:\n" + built.stdout[-2500:] + built.stderr[-500:])
    return outs


def scratch(test, name="aot3 dll test "):
    """A temp folder that goes away with the test, or with the class when test is one."""
    folder = tempfile.mkdtemp(prefix=name)
    (test.addClassCleanup if isinstance(test, type) else test.addCleanup)(shutil.rmtree, folder, ignore_errors=True)
    return folder


def python_host(folder, **files):
    """Puts a copy of python.exe that runs from its own folder into folder, and files (name with _ for the dot: a path to copy, or text)."""
    home = os.path.dirname(sys.executable)
    shutil.copy2(os.path.join(home, "python.exe"), folder)
    for pattern in ("python3*.dll", "vcruntime140*.dll"):
        for path in glob.glob(os.path.join(home, pattern)):
            shutil.copy2(path, folder)
    for name, what in files.items():
        to = os.path.join(folder, ".".join(name.rsplit("_", 1)))
        if os.path.isabs(what):
            shutil.copy2(what, to)
        else:
            with open(to, "w", encoding="utf-8") as f:
                f.write(what)
    return os.path.join(folder, "python.exe")


def run_hidden(args, **kw):
    return subprocess.run(args, creationflags=NO_WINDOW, capture_output=True, text=True, timeout=300, **kw)


def read_log(*path):
    with open(os.path.join(*path), encoding="utf-8", errors="replace") as f:
        return f.read()


def mapping_exists(name):
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenFileMappingA.restype = ctypes.c_void_p
    h = k.OpenFileMappingA(4, 0, name.encode("ascii"))
    if h:
        k.CloseHandle(ctypes.c_void_p(h))
    return bool(h)
