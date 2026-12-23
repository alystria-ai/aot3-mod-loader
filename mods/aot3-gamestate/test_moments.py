"""Tests for the game's own moments in memstate.py (gap row 11, 18 Dec 2026): the states Gift (29), Dining (14) and Camping (15). Their ids were
read offline from the exe, the 15 ids seen live are checked here against the same table. That these states are on top of the stack at a gift, a
meal or a camp is UNCONFIRMED, see agent-reports/gap-game.md live check G1. The memory is fake.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  keeps the tests off the live data folder, keep it first
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import memstate as ms  # noqa: E402
from test_memstate import game, reader  # noqa: E402

LIVE_SEEN = {1: "Opening", 2: "Title", 3: "Ingame", 4: "DailyAreaChange", 7: "Dialog", 22: "SelectExplore", 36: "Pause", 38: "InfoMenu",
             41: "Tutorial", 42: "MessageWindow", 46: "HandleFlow", 53: "Option", 54: "ExploreResult", 69: "FailExploreReturn", 74: "SystemCheck"}


class StateTableTests(unittest.TestCase):
    def test_the_table_agrees_with_every_id_seen_live(self):
        for sid, name in LIVE_SEEN.items():
            self.assertEqual(ms.STATE_NAMES[sid], name, sid)


class MomentKindTests(unittest.TestCase):
    CASES = ((29, "gift"), (14, "dining"), (15, "camping"))

    def test_the_kind_reaches_the_screen_fields_as_a_menu(self):
        fields = ms.screen_fields(reader(game([3, 14])).read_state())
        self.assertEqual(fields, {"screen": "menu", "kind": "dining", "source": "memory", "menu": "dining"})

    def test_an_unmapped_state_stays_unknown_and_is_named(self):
        got = reader(game([3, 72])).read_state()
        self.assertEqual(got["kind"], "unknown")
        self.assertIn("Gallery", got["why"])
        self.assertIn("72", got["why"])
        self.assertEqual(ms.screen_fields(got)["screen"], "unknown")
