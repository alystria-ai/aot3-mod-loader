"""Tests for the published snapshot of Game State (live round L36, 15 Dec 2026, branch gs-busy-stall).

L36: on a loaded PC 25 of 2583 /state polls timed out (3 s, gaps up to 4.5 s) and Events saw Game State "down" for 72 s. The cause (see
agent-reports\\gs-busy-stall.md, measured with prototype\\dev\\gs_busy_stall.py): a below normal part is not run at all while every core is
busy, and a scan thread below the other threads of a part keeps the GIL while it is kept off the CPU. The code side of the answer:
  * /state, /health, /characters and /target never wait for the global lock, a scan or the screen: one publisher thread builds the
    snapshot, the HTTP threads hand out the last one (at most SNAP_WAIT_S wait for a newer one), marked "stale" when it is old,
  * the scan threads and the camera thread have the level of the other threads (aot_mem.SCAN_THREAD_LEVEL 0).
No game, no screen, no key.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
import aot3_testhttp as testhttp  # noqa: E402
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import aot3_gamestate as ag  # noqa: E402  (also puts the helpers folder on sys.path)
import aot_mem  # noqa: E402
import memscan as ms  # noqa: E402

_TEST_LOG_DIR = tempfile.mkdtemp(prefix="aot3-gs-publish-logs-")
ag.LOG = os.path.join(_TEST_LOG_DIR, "gamestate.log")
ag.MISSION_LOG = os.path.join(_TEST_LOG_DIR, "mission_ids.log")

FAST_S = 0.3     # "answers fast": an answer waits up to SNAP_WAIT_S (0.15 s) for a new snapshot, the rest is room for a busy PC (0.2 failed 1 run in 12)


def get(port, path, timeout=10):
    t = time.perf_counter()
    status, out, r = testhttp.request(port, "GET", path, timeout=timeout)
    return status, out, time.perf_counter() - t, dict(r.getheaders())


class PublishCase(unittest.TestCase):
    """The real Handler on a real local server. Nothing of the game: S holds whatever the test puts there."""

    publisher = True

    def setUp(self):
        self.saved = {k: ag.published[k] for k in ("snap", "body", "t", "seq", "running")}
        ag.published.update(snap=None, body=None, t=0.0, running=False)
        # test_gamestate.py imports the developers' extension, which puts its own /health and /dev routes into the module (one process, one suite)
        patch = mock.patch.dict(ag.ROUTES, {}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.srv = ag.Server(("127.0.0.1", 0), ag.Handler)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.stop = threading.Event()
        self.thread = None
        if self.publisher:
            self.start_publisher()

    def start_publisher(self):
        self.thread = threading.Thread(target=ag.publish_loop, args=(self.stop,), daemon=True)
        self.thread.start()
        deadline = time.time() + 5
        while ag.published["running"] is False and time.time() < deadline:
            time.sleep(0.005)

    def tearDown(self):
        self.stop.set()
        if self.thread:
            self.thread.join(5)
        self.srv.shutdown()
        self.srv.server_close()
        ag.published.update(self.saved)

    def wait_for(self, cond, limit=5.0):
        t = time.time()
        while time.time() - t < limit:
            if cond():
                return
            time.sleep(0.01)
        self.fail("timed out")


class AnswersFromTheLastSnapshotTests(PublishCase):
    def test_state_answers_with_the_snapshot_and_a_fresh_one_when_the_last_is_old(self):
        st, a, dt, hdr = get(self.port, "/state")
        self.assertEqual(st, 200)
        self.assertEqual(a["version"], ag.VERSION)
        self.assertNotIn("stale", a)
        self.assertIn("X-State-Age-Ms", hdr)
        time.sleep(ag.SNAP_FRESH_S + 0.1)
        _, b, _, _ = get(self.port, "/state")
        self.assertGreater(b["time"], a["time"], "a snapshot older than SNAP_FRESH_S is replaced by the publisher before the answer")


class StalledPartTests(PublishCase):
    """The tasks's case: something holds the global lock (a scan, a long read), the publisher cannot build, /state still answers fast."""

    def hold_lock(self, seconds):
        taken, release = threading.Event(), threading.Event()

        def holder():
            with ag.lock:
                taken.set()
                release.wait(seconds)
        t = threading.Thread(target=holder, daemon=True)
        t.start()
        self.assertTrue(taken.wait(5))
        self.addCleanup(release.set)
        self.addCleanup(t.join, 5)
        return release

    @aot3_testguard.here
    def test_no_snapshot_yet_and_a_blocked_publisher_gives_a_starting_answer_fast(self):
        release = self.hold_lock(3.0)
        st, a, dt, _ = get(self.port, "/state")
        self.assertEqual(st, 200)
        self.assertTrue(a["starting"])
        self.assertFalse(a["game"])
        self.assertLess(dt, FAST_S + ag.SNAP_WAIT_S)
        st, t, dt, _ = get(self.port, "/target")
        self.assertIsNone(t["target"])
        self.assertLess(dt, FAST_S + ag.SNAP_WAIT_S)
        release.set()
        self.wait_for(lambda: not get(self.port, "/state")[1].get("starting"))


class FileLoopTests(unittest.TestCase):
    def test_the_state_file_loop_reuses_a_snapshot_the_publisher_just_built(self):
        snap = {"time": time.time(), "marker": "from the publisher", "characters": [], "screen": {}, "player": {}, "lines": []}
        with mock.patch.dict(ag.published, {"snap": snap, "t": snap["time"]}):
            self.assertIs(ag.latest_snapshot(ag.FILE_SNAP_MAX_AGE_S), snap)
            ag.published["t"] = time.time() - 10
            self.assertIsNone(ag.latest_snapshot(ag.FILE_SNAP_MAX_AGE_S))


@aot3_testguard.here
class FlatThreadLevelTests(unittest.TestCase):
    """prototype\\dev\\gs_busy_stall.py: a scan thread below the other threads of a normal part made /state stall 2 to 4 s (4 of 61 polls) while
    all cores were busy, the same scan at the level of the other threads did not (0 of 100, 91 ms at most)."""

    def run_in_thread(self, fn):
        out = []
        t = threading.Thread(target=lambda: out.append(fn()))
        t.start()
        t.join(10)
        return out[0]

    def scan_levels(self, level):
        class Mem:
            def listing(self, h, lo=0, hi=0x7FFFFFFFFFFF):
                return [(0x10000, 0x4000)]

            def read_into(self, h, addr, ptr, size):
                return size
        seen = []
        real = ms.set_thread_priority

        def spy(lvl):
            seen.append(lvl)
            return real(lvl)

        def work():
            mem = Mem()
            with mock.patch.multiple(ms, regions=mem.listing, read_into=mem.read_into), mock.patch.object(ms, "set_thread_priority", spy), \
                    mock.patch.object(aot_mem, "RESIDENT_ONLY", False), mock.patch.object(aot_mem, "SCAN_THREAD_LEVEL", level):
                aot_mem.find_vt_instances(None, 0x7FF612345678, workers=2)
            return real(0)
        after = self.run_in_thread(work)
        return seen, after

    def test_the_scan_threads_keep_the_level_of_the_other_threads_by_default(self):
        self.assertEqual(aot_mem.SCAN_THREAD_LEVEL, 0)
        seen, after = self.scan_levels(aot_mem.SCAN_THREAD_LEVEL)
        self.assertEqual(seen, [], "no thread of the scan changed its level")
        self.assertEqual(after, 0)

    def test_a_lower_level_is_still_possible_and_gives_the_callers_thread_back_as_it_was(self):
        seen, after = self.scan_levels(ms.THREAD_BELOW_NORMAL)
        self.assertIn(ms.THREAD_BELOW_NORMAL, seen)
        self.assertEqual(after, 0, "the thread that called the scan is not left low")
