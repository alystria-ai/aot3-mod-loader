"""Tests for mods\\aot3_testguard.py (the guard that keeps the mod tests off the live data folder).
The live folder is replaced by a temp folder named like it, so nothing real is touched.
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import aot3_testguard as guard  # noqa: E402


class FakeLive(unittest.TestCase):
    """A stand in for %LOCALAPPDATA%\\AOT3Mods that the guard treats as the live folder."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="aot3-guard-test-")
        self.live = os.path.join(self.base, "AOT3Mods")
        os.makedirs(self.live)
        self.keep = os.path.join(self.live, "last_talk.json")
        with open(self.keep, "w") as f:
            f.write("{}")
        self.saved = (guard.LIVE, guard._NEEDLES, list(guard.VIOLATIONS))
        guard.LIVE = {os.path.normcase(os.path.realpath(self.live))}
        guard._NEEDLES = {"aot3mods"}
        del guard.VIOLATIONS[:]

    def tearDown(self):
        guard.LIVE, guard._NEEDLES = self.saved[0], self.saved[1]
        guard.VIOLATIONS[:] = self.saved[2]
        shutil.rmtree(self.base, ignore_errors=True)


class RefusalTests(FakeLive):
    def test_a_write_is_refused_and_remembered(self):
        for mode in ("w", "a", "wb", "r+", "x"):
            with self.assertRaises(PermissionError):
                open(os.path.join(self.live, "new.json"), mode)
        self.assertEqual(len(guard.VIOLATIONS), 5)
        self.assertFalse(os.path.exists(os.path.join(self.live, "new.json")))

    def test_reads_and_a_listing_are_fine(self):
        with open(self.keep) as f:
            self.assertEqual(f.read(), "{}")
        self.assertIn("last_talk.json", os.listdir(self.live))
        self.assertEqual(guard.VIOLATIONS, [])

    def test_remove_rename_mkdir_and_copy_are_refused_and_nothing_changes(self):
        with self.assertRaises(PermissionError):
            os.remove(self.keep)
        with self.assertRaises(PermissionError):
            os.replace(self.keep, os.path.join(self.live, "b.json"))
        with self.assertRaises(PermissionError):
            os.mkdir(os.path.join(self.live, "sub"))
        outside = os.path.join(self.base, "outside.json")
        with open(outside, "w") as f:
            f.write("x")
        with self.assertRaises(PermissionError):
            shutil.copyfile(outside, os.path.join(self.live, "c.json"))
        with self.assertRaises(PermissionError):
            os.replace(outside, os.path.join(self.live, "d.json"))     # moving something in is a write too
        self.assertEqual(os.listdir(self.live), ["last_talk.json"])
        self.assertTrue(os.path.exists(outside))
        self.assertEqual(len(guard.VIOLATIONS), 5)

    def test_a_folder_beside_it_with_a_similar_name_is_not_the_live_one(self):
        other = os.path.join(self.base, "AOT3Mods-copy")
        os.makedirs(other)
        with open(os.path.join(other, "x.json"), "w") as f:
            f.write("{}")
        self.assertEqual(guard.VIOLATIONS, [])


class PortTests(unittest.TestCase):
    def test_a_connection_to_a_service_port_is_refused_at_once(self):
        import socket
        import time
        before = len(guard.BLOCKED)
        for port in (8795, 8797, 8798, 8804, 8766):
            t = time.time()
            with self.assertRaises(ConnectionRefusedError):
                socket.create_connection(("127.0.0.1", port), timeout=5)
            self.assertLess(time.time() - t, 1.0)
        self.assertEqual(len(guard.BLOCKED), before + 5)

    def test_a_server_of_the_test_on_another_port_is_reachable(self):
        import socket
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        try:
            self.assertNotIn(srv.getsockname()[1], guard.SERVICE_PORTS)
            socket.create_connection(srv.getsockname(), timeout=5).close()
        finally:
            srv.close()


class FailureTests(FakeLive):
    def test_a_test_that_swallows_the_error_still_fails(self):
        live = self.live

        class Swallows(unittest.TestCase):
            def test_it(self):
                try:
                    open(os.path.join(live, "x.json"), "w")
                except PermissionError:
                    pass                     # the code under test hides the refusal

        class Fine(unittest.TestCase):
            def test_it(self):
                open(os.devnull).close()

        result = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromTestCase(Swallows).run(result)
        unittest.defaultTestLoader.loadTestsFromTestCase(Fine).run(result)
        self.assertEqual((result.testsRun, len(result.failures), len(result.errors)), (2, 1, 0))
        self.assertIn("live data folder", result.failures[0][1])
        self.assertIn("x.json", result.failures[0][1])


class IsolationTests(unittest.TestCase):
    def test_aot3_data_is_a_temp_folder_after_the_guard_was_imported(self):
        data = os.environ.get("AOT3_DATA")
        self.assertTrue(data)
        self.assertFalse(guard.is_live(os.path.join(data, "config.json")))

    @guard.here
    def test_the_dev_temp_folder_is_used_only_when_it_is_there_and_a_test_did_not_choose_one_inside(self):
        import aot3_tempclean as clean
        base = tempfile.mkdtemp(prefix="aot3-guard-test-")
        mine = os.path.join(base, "mine")
        with mock.patch.dict(os.environ), mock.patch.object(tempfile, "tempdir", tempfile.tempdir):
            before = dict(os.environ)
            self.assertFalse(clean.use_dev_temp(os.path.join(base, "missing")))
            self.assertEqual(dict(os.environ), before)
            self.assertTrue(clean.use_dev_temp(base))
            self.assertEqual({os.environ[n] for n in ("TEMP", "TMP", "TMPDIR")} | {tempfile.gettempdir()}, {base})
            os.mkdir(mine)
            os.environ.update(TEMP=mine, TMP=mine)      # TMPDIR is still the one of the process that started the test
            self.assertTrue(clean.use_dev_temp(base))
            self.assertEqual(tempfile.gettempdir(), mine)

    def test_the_default_live_folder_is_known(self):
        base = os.environ.get("LOCALAPPDATA")
        if base:
            self.assertTrue(any(os.path.normcase(os.path.realpath(os.path.join(base, "AOT3Mods"))) == f for f in guard.LIVE))
