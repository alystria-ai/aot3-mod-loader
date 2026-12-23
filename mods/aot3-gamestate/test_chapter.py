"""Tests for the chapter of the story as the game itself reports it (15 Dec 2026, player report: in Liberio, Chapter 9, the characters talk as at Trost).

The mission table maps the story hub ids 2400 to 2499 (Chapter 9 and the Final Chapter) to the marley stage, but nobody has seen those ids in the
running game, so that stage is a guess and AI Companions never lets a guess lift the characters above the player's own Story stage. The save keeps
the chapter index too (the field A3B4C5D6 of the SEBU block, an index into the game's ChapterNameString table: 2 is Chapter 1, 10 is Chapter 9). It was
read in the decrypted saves: 2 at mission 2030, 3 at mission 1028, 4 at mission 2500. These tests prove the code that reads it by its shape, checks
it against the mission, and turns it into a verified stage. The bytes below are the real values of those saves. No game, no network.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  keeps the tests off the live data folder, keep it first
import struct
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "aot3-ai-companions"))
import aot3_gamestate as gs  # noqa: E402
import savestate as ss  # noqa: E402

TABLE = ss.load_table()
TEXT = ss.load_mission_text()

# the 12 bytes at root+0x2f3ae read in the running game by live round L35 (15 Dec 2026, read only): SAVE No. 1 (mission 1028, Chapter 2)
# and SAVE No. 2 (mission 2500, Corps HQ, Chapter 3)
LIVE = {1028: (bytes.fromhex("ffff1eff02ff000003040100"), 3), 2500: (bytes.fromhex("ffff1eff0204000004040100"), 4)}


def as_live(values, tail=b"\x04\x01\x00"):
    """The six save fields laid out the way the running game keeps them (see savestate.chapter_from_layout)."""
    return b"\xff\xff" + bytes(values[:4]) + struct.pack("<H", values[4]) + bytes([values[5]]) + tail


class LayoutTests(unittest.TestCase):
    def test_chapter_9_and_the_final_chapter_read_through(self):
        for chapter in (10, 11):
            self.assertEqual(ss.chapter_from_layout(as_live([30, 255, 2, 255, 0, chapter])), chapter)

    def test_a_shape_that_does_not_fit_is_no_chapter(self):
        for raw in (None, b"", b"\x00" * 5, b"\x00" * 12, bytes(range(12)), as_live([30, 255, 3, 255, 0, 3]), as_live([30, 254, 2, 255, 0, 3]),
                    as_live([30, 255, 2, 255, 0, 12]), as_live([30, 255, 2, 255, 0, 255]), LIVE[2500][0][:11], "text", 12):
            self.assertIsNone(ss.chapter_from_layout(raw), raw)

    def test_the_root_reads_the_layout_after_the_mission_id(self):
        self.assertEqual(ss.OFF_LAYOUT, ss.OFF_MISSION + 2)
        reads = []
        root = 0x2000000000

        def read(addr, size):
            reads.append((addr, size))
            if addr == 0x7FF600000000 + ss.ROOT_PTR_RVA:
                return struct.pack("<Q", root)
            off = addr - root
            if off == ss.OFF_LAYOUT:
                return as_live([30, 255, 2, 255, 0, 10])[:size]
            table = {ss.OFF_SESSION: struct.pack("<f", 1.0), ss.OFF_MARKER: struct.pack("<3f", 1, 2, 3), ss.OFF_PLAY_TIME: struct.pack("<d", 99.0),
                     ss.OFF_MISSION: struct.pack("<H", 2410), ss.OFF_CLOCK: struct.pack("<f", 18.0)}
            return table.get(off)

        got = ss.SaveRoot(read, 0x7FF600000000, bonds=False).read_state(now=1.0)
        self.assertEqual((got["mission_id"], got["chapter_index"]), (2410, 10))
        self.assertIn((root + ss.OFF_LAYOUT, ss.LAYOUT_BYTES), reads)


class TableTests(unittest.TestCase):
    def test_nothing_but_chapter_9_and_the_final_chapter_is_marley_and_stages_never_go_back(self):
        """The 104th cadets open for romance only at the marley stage (the same safety rule as the mission ranges)."""
        order = TABLE["stages"]
        last = -1
        for c in sorted(TABLE["chapters"], key=lambda c: c["index"]):
            if c["stage"] == "marley":
                self.assertIn(c["name"], ("Chapter 9", "The Final Chapter"))
            if c["stage"]:
                self.assertGreaterEqual(order.index(c["stage"]), last, c)
                last = order.index(c["stage"])

    def test_the_chapter_info_of_an_index(self):
        self.assertEqual(ss.chapter_info(10, TABLE), {"index": 10, "name": "Chapter 9", "stage": "marley"})
        self.assertEqual(ss.chapter_info(4, TABLE)["stage"], "female_titan")
        self.assertEqual(ss.chapter_info(1, TABLE), {"index": 1, "name": "Prelude", "stage": None})
        for bad in (None, 12, -1, True, "10", 10.0):
            self.assertIsNone(ss.chapter_info(bad, TABLE), bad)
        broken = {"stages": ["trost"], "chapters": [{"index": 2, "name": "Chapter 1", "stage": "nonsense"}, {"name": "x"}]}
        self.assertIsNone(ss.chapter_info(2, broken))
        self.assertIsNone(ss.chapter_info(2, {"stages": ["trost"]}))

    @aot3_testguard.here
    def test_the_hub_chapter_of_a_mission_id(self):
        for mid, want in ((2010, 1), (2030, 2), (2040, 2), (2060, 3), (2110, 4), (2410, 10), (2421, 10), (2460, 11), (2481, 11)):
            self.assertEqual(ss.hub_chapter_index(mid, TEXT), want, mid)
        for mid in (1028, 2500, 5, None, True, "2410", 2031):
            self.assertIsNone(ss.hub_chapter_index(mid, TEXT), mid)


class StageTests(unittest.TestCase):
    GUESS = {"stage": "marley", "verified": False}

    def stage(self, mission_stage, chapter_index, mission_id=None):
        return ss.stage_with_chapter(mission_stage, ss.chapter_info(chapter_index, TABLE), mission_id, TEXT)

    def test_the_prelude_and_unknown_chapters_leave_the_mission_table_alone(self):
        for index in (0, 1, 12, None):
            got, _ = self.stage({"stage": "trost", "verified": False}, index, 2010)
            self.assertEqual(got, {"stage": "trost", "verified": False}, index)


class SnapshotTests(unittest.TestCase):
    def fields(self, mid, chapter_index):
        return gs.save_fields({"mission_id": mid, "chapter_index": chapter_index, "play_time_s": 1.0, "hours": 12.0, "marker_cm": None}, [],
                              table=TABLE, text=TEXT)

    def test_the_two_saves_of_live_round_l35(self):
        """SAVE No. 1 (field mission 1028, Load list Chapter 2) and SAVE No. 2 (Corps HQ 2500, Chapter 3) as the running game gave them."""
        f = self.fields(1028, ss.chapter_from_layout(LIVE[1028][0]))
        self.assertEqual((f["story_stage_detected"], f["story_stage_verified"], f["chapter"]["name"]), ("trost", True, "Chapter 2"))
        f = self.fields(2500, ss.chapter_from_layout(LIVE[2500][0]))
        self.assertEqual((f["story_stage_detected"], f["story_stage_verified"], f["story_stage_source"], f["chapter"]["name"]),
                         ("female_titan", True, "chapter", "Chapter 3"))

    def test_without_the_chapter_the_guess_stays_a_guess(self):
        f = self.fields(2410, None)
        self.assertEqual((f["story_stage_detected"], f["story_stage_verified"], f["story_stage_source"]), ("marley", False, "mission"))
        self.assertIsNone(f["chapter"])
