"""Runs every test marked with @aot3_testguard.here, from all mods. They need this PC: Windows calls (win32), the shipped DLLs, game data, the AI Mod Kit.
Everything else runs on the office machine, where the marked tests do not exist.

Run: python run_here.py [part of a file name ...]     (without a name: all of them)
"""
import os
import re
import subprocess
import sys
import unittest

MODS = os.path.dirname(os.path.abspath(__file__))
MARK = re.compile(r"^ *@(?:(?:aot3_test)?guard\.)?here$", re.M)
# One file in a process of its own: only the marked tests of it
CHILD = r'''
import os, sys, unittest
path = sys.argv[1]
os.chdir(os.path.dirname(path)); sys.path[:0] = [os.path.dirname(path), sys.argv[2]]
name = os.path.basename(path)[:-3]
def walk(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from walk(t)
        elif isinstance(t, unittest.loader._FailedTest) or getattr(type(t), "_aot3_here", False) or getattr(getattr(type(t), t._testMethodName), "_aot3_here", False):
            yield t
sys.argv = [path]
result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(walk(unittest.defaultTestLoader.loadTestsFromName(name))))
sys.exit(not result.wasSuccessful())
'''


def marked(words=()):
    for folder, _, names in sorted(os.walk(MODS, followlinks=True)):
        for name in sorted(names):
            path = os.path.join(folder, name)
            if name.startswith("test_") and name.endswith(".py") and name != "run_here.py" and (not words or any(w in name for w in words)):
                with open(path, encoding="utf-8") as f:
                    if MARK.search(f.read()):
                        yield path


class MarkedTests(unittest.TestCase):
    words = ()

    @unittest.skipUnless(os.name == "nt", "these tests are for this PC")
    def test_every_marked_test(self):
        paths = list(marked(self.words))
        self.assertTrue(paths)
        for path in paths:
            with self.subTest(file=os.path.relpath(path, MODS)):
                done = subprocess.run([sys.executable, "-c", CHILD, path, MODS], capture_output=True, text=True, encoding="utf-8", errors="replace",
                                      creationflags=0x08000000, timeout=600)
                self.assertEqual(done.returncode, 0, done.stderr[-4000:])
                self.assertNotIn("Ran 0 tests", done.stderr)
                sys.stderr.writelines(line + "\n" for line in done.stderr.splitlines() if " ... skipped " in line)


if __name__ == "__main__":
    MarkedTests.words = tuple(sys.argv[1:])
    unittest.main(argv=sys.argv[:1])
