"""Runs the tests, each file in a process of its own, a few side by side.

    python run_tests.py                     all test files here
    python run_tests.py overlay focus       the files with one of these words in their path
    python run_tests.py ../aot3-menu-creation    the tests of another folder
"""
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))


def one(path):
    try:
        done = subprocess.run([sys.executable, "-m", "unittest", os.path.basename(path)[:-3]], cwd=os.path.dirname(path), capture_output=True, text=True,
                              errors="replace", timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return path, done.returncode, done.stderr
    except subprocess.TimeoutExpired:
        return path, 1, "not done after 10 minutes"


def main(args):
    folders, words = [a for a in args if os.path.isdir(a)] or [HERE], [a for a in args if not os.path.isdir(a)]
    files = [os.path.join(base, n) for f in folders for base, _, names in os.walk(os.path.abspath(f)) for n in names if n.startswith("test_") and n.endswith(".py")]
    files = sorted(f for f in files if not words or any(w in f for w in words))
    bad = 0
    with ThreadPoolExecutor(4) as pool:
        for path, code, text in pool.map(one, files):
            print("FAIL" if code else "ok  ", os.path.relpath(path, HERE), "" if not code else "\n" + text[-3000:], flush=True)
            bad += bool(code)
    print("%d of %d test files failed" % (bad, len(files)) if bad else "all %d test files passed" % len(files))
    return bool(bad) or not files


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
