"""Game State: who follows the player (the save byte root+0x39158, live round L60). Read only and cheap: one more byte in the save root read.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  keeps the tests off the live data folder, keep it first
import struct
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import aot3_gamestate as gs  # noqa: E402
import savestate as ss  # noqa: E402

ROOT = 0x2000000000
BASE = 0x7FF600000000
PARTS = {"session": struct.pack("<f", 3.0), "marker": struct.pack("<3f", 0, 0, 0), "play": struct.pack("<d", 100.0),
         "mission": struct.pack("<H", 2500), "clock": struct.pack("<f", 12.0)}


def chars():
    return [{"unit": "0x1", "name": "Bertolt", "cast": "Bertolt", "voice_id": 4},
            {"unit": "0x2", "name": "Mikasa", "cast": "Mikasa", "voice_id": 1},
            {"unit": "0x3", "name": None, "cast": None, "voice_id": None},
            {"unit": "0x4", "name": "Titan", "cast": None, "voice_id": 4}]


class RootTests(unittest.TestCase):
    def make(self, companion):
        reads = []

        def read(addr, size):
            reads.append((addr - ROOT if addr != BASE + ss.ROOT_PTR_RVA else None, size))
            if addr == BASE + ss.ROOT_PTR_RVA:
                return struct.pack("<Q", ROOT)
            off = addr - ROOT
            if off == ss.OFF_COMPANION:
                return companion
            return {ss.OFF_SESSION: PARTS["session"], ss.OFF_MARKER: PARTS["marker"], ss.OFF_PLAY_TIME: PARTS["play"],
                    ss.OFF_MISSION: PARTS["mission"], ss.OFF_CLOCK: PARTS["clock"]}.get(off)

        return ss.SaveRoot(read, BASE, bonds=False), reads

    def test_the_root_reads_one_byte_for_the_companion(self):
        root, reads = self.make(b"\x04")
        got = root.read_state(now=1.0)
        self.assertEqual(got["companion_index"], 4)
        self.assertEqual([r for r in reads if r[0] == ss.OFF_COMPANION], [(ss.OFF_COMPANION, 1)])


class StateTests(unittest.TestCase):
    def fields(self, **save):
        base = {"mission_id": 2500, "chapter_index": 4, "play_time_s": 1.0, "hours": 12.0, "marker_cm": None}
        base.update(save)
        cs = chars()
        return gs.save_fields(base, cs, table=ss.load_table(), text=ss.load_mission_text()), cs

    def test_the_companion_is_published_and_marked_on_that_character_only(self):
        out, cs = self.fields(companion_index=4, companion_read=True)
        self.assertEqual(out["companion"], {"index": 4, "name": "Bertolt"})
        self.assertEqual([c["follows_player"] for c in cs], [True, False, False, False])

    def test_gunther_and_nifa_are_published_as_the_companion(self):
        for idx, name, voice in ((20, "Gunther", 20), (37, "Nifa", 285)):
            out, cs = self.fields(companion_index=idx, companion_read=True)
            self.assertEqual(out["companion"], {"index": idx, "name": name})
            self.assertEqual([c["follows_player"] for c in cs], [False] * 4)
        base = [{"name": "Nifa", "cast": "Nifa", "voice_id": 285}]
        self.assertTrue(ss.follows_player(base[0], ss.companion_info(37)))
