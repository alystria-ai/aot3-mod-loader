"""Every part the supervisor starts gets OPENBLAS_NUM_THREADS=1 unless the player set it, and never asks Windows through _wmi."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
import json
import shutil
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import aot3_supervisor as comp  # noqa: E402


class PartEnvTests(unittest.TestCase):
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
                    "json.dump([os.environ.get('OPENBLAS_NUM_THREADS'), sys.modules['_wmi'], bool(platform.machine()), built, len(reads)], open('env.json', 'w'))\n")
        logs = os.path.join(self.work, "logs")
        os.makedirs(logs)
        with self.without_blas_var(), mock.patch.object(comp, "LOGS", logs):
            proc = comp.spawn("envpart", {"cmd": [sys.executable, "env_dump.py"], "cwd": self.work}, clean=False)
            self.assertEqual(proc.wait(timeout=30), 0)
        with open(os.path.join(self.work, "env.json")) as f:
            self.assertEqual(json.load(f), ["1", None, True, 0, 1], "the certificates of Windows are read at the first https request, not before")

    def test_a_part_may_print_a_name_that_the_code_page_does_not_have(self):
        with open(os.path.join(self.work, "say.py"), "w") as f:
            f.write("print('Jos\\u00e9 \\u591c')\n")
        env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONIOENCODING", "PYTHONUTF8")}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(comp, "LOGS", self.work):
            proc = comp.spawn("saypart", {"cmd": [sys.executable, "say.py"], "cwd": self.work}, clean=False)
            self.assertEqual(proc.wait(timeout=30), 0)
        with open(os.path.join(self.work, "saypart.log"), encoding="utf-8", errors="replace") as f:
            self.assertIn("Jos\u00e9 \u591c", f.read())
