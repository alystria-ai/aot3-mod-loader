"""The Mod Loader window's worker asks the parts' /health less often while the window is hidden and AOT3 Hotkeys is up, and at once
when the window is shown (modloader_ui.App.health_interval, App.worker).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
import queue
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import modloader_ui as ui  # noqa: E402


class FakeServices:
    def __init__(self):
        self.asked = []

    def health(self, port):
        self.asked.append((time.monotonic(), port))
        return True

    def game_pid(self):
        return None

    def actions(self):
        return [], None


class FakeLog:
    def write(self, *a, **kw):
        pass


class FakeWatches:
    items = []


class FakeApp:
    """Just what App.worker uses, with the real worker and health_interval."""
    worker = ui.App.worker
    health_interval = ui.App.health_interval
    fetch_actions = ui.App.fetch_actions

    def __init__(self, visible, hotkeys_up):
        self.visible, self.hotkeys_up = visible, hotkeys_up
        self.stop, self.health_now = threading.Event(), threading.Event()
        self.services, self.q, self.log, self.watches = FakeServices(), queue.Queue(), FakeLog(), FakeWatches()

    def part_table(self):
        return {"gamestate": {"port": 8797}, "overlay": {"port": 8796}}

    def setting(self, group, key):
        return False

    def passes(self):
        """How many times every part was asked (one pass asks each port once)."""
        return sum(1 for _, port in self.services.asked if port == 8796)

    def run_for(self, seconds):
        t = threading.Thread(target=self.worker, daemon=True)
        t.start()
        self.addstop = lambda: (self.stop.set(), t.join(2))
        time.sleep(seconds)


class HealthIntervalTests(unittest.TestCase):

    def run_app(self, app, seconds):
        with mock.patch.object(ui, "HEALTH_S", 0.25), mock.patch.object(ui, "HEALTH_HIDDEN_S", 30.0):
            app.run_for(seconds)
            self.addCleanup(app.addstop)
        return app

    def test_showing_the_window_asks_at_once(self):
        app = self.run_app(FakeApp(visible=False, hotkeys_up=True), 0.5)
        self.assertEqual(app.passes(), 1)
        app.visible = True
        app.health_now.set()          # what show() does
        time.sleep(0.4)
        self.assertGreaterEqual(app.passes(), 2)
        self.assertFalse(app.health_now.is_set())
