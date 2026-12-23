"""Tests for the readers of memstate.py that replaced the screen reader: the stage (the area), the subtitle log and the gas of the player.
The bytes are the ones logged live in rounds L40 and L41 (15 Dec 2026). No game and no screen needed.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aot3_testguard import here  # noqa: E402  first, it keeps the tests off the live data folder
import json
import struct
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import memstate as ms  # noqa: E402
from test_memstate import Mem, game, reader, BASE, ROOT  # noqa: E402


# ---------------------------------------------------------------- the stage (the area), L40
def game_stage(stack, stage, root=ROOT, **kw):
    m = game(stack, root=root, **kw)
    m.put(root + ms.STAGE_OFF, bytes([stage]))
    return m


class AreaTests(unittest.TestCase):
    @here
    def test_another_stage_has_its_name_from_the_area_table(self):
        """L44: record k of the game's area table (data1 737) names stage k, which holds for all three stages seen live."""
        self.assertEqual(ms.area(55), {"stage": 55, "name": "Restaurant"})
        self.assertGreaterEqual(len(ms.STAGE_TABLE), 70)
        for st, name in ms.STAGE_NAMES.items():
            self.assertEqual(ms.STAGE_TABLE[st], name)

    def test_a_missing_or_broken_table_gives_the_three_live_names_only(self):
        import tempfile
        d = tempfile.mkdtemp(prefix="aot3-l44-")
        try:
            self.assertEqual(ms.load_stage_names(os.path.join(d, "none.json")), ms.STAGE_NAMES)
            bad = os.path.join(d, "bad.json")
            with open(bad, "w", encoding="utf-8") as f:
                f.write("{not json")
            self.assertEqual(ms.load_stage_names(bad), ms.STAGE_NAMES)
            odd = os.path.join(d, "odd.json")
            with open(odd, "w", encoding="utf-8") as f:
                json.dump({"stage_names": {"30": "Wrong", "7": "  Town ", "x": "No", "300": "Far", "8": "", "9": 5}}, f)
            got = ms.load_stage_names(odd)
            self.assertEqual(got[30], "Corps Headquarters")
            self.assertEqual(got[7], "Town")
            self.assertEqual(set(got) - set(ms.STAGE_NAMES), {7})
        finally:
            import shutil
            shutil.rmtree(d, ignore_errors=True)

# ---------------------------------------------------------------- the hub area, L46
def game_hub(stack, stage, hub, place=None, place_id=193, **kw):
    m = game_stage(stack, stage, **kw)
    if place is not None:
        m.put(ROOT + ms.PLACE_OFF, struct.pack("<II", place_id, place))
    m.put(ROOT + ms.HUB_AREA_OFF, struct.pack("<I", hub))
    return m


# (stage byte, hub area value) -> the place the player stood in, every pair read live in round L46 (two sessions, 16 Dec 2026):
# map fast travels Corps HQ to the Training Area and back, the Training Area to Trost and back, and save loads of slot 2 (HQ),
# slot 3 (Training Area) and slot 4 (Trost) each followed by a fast travel.
L46_LIVE = [
    (30, 3, 30, "title load of SAVE No. 2, Corps HQ"),
    (30, 4, 31, "map fast travel Corps HQ to the Training Area: the byte stays 30"),
    (31, 4, 31, "after the save into slot 3 in the Training Area the byte turns 31"),
    (1, 2, 1, "map fast travel Training Area to Trost Town Square: the byte turns 1 (a load across stages)"),
    (31, 4, 31, "save load of slot 3, the Training Area"),
    (31, 3, 30, "map fast travel from the loaded Training Area to Corps HQ: the byte stays 31"),
    (30, 3, 30, "save load of slot 2, Corps HQ"),
    (30, 4, 31, "map fast travel from the loaded HQ to the Training Area"),
    (1, 2, 1, "save load of slot 4, Trost"),
    (31, 4, 31, "map fast travel from Trost to the Training Area: the byte turns 31"),
    (30, 2, 30, "L66, game version 1.04: save load of a Chapter 7 save at Corps HQ, the value reads 2 there"),
]


class HubAreaTests(unittest.TestCase):
    def test_a_place_value_that_is_not_known_or_not_behind_its_id_is_not_used(self):
        self.assertEqual(reader(game_hub([3], 30, 4, 3, place_id=7)).read_state()["stage"], 31, "the hub area value decides")
        self.assertEqual(reader(game_hub([3], 30, 3, 3, place_id=7)).read_state()["stage"], 30)
        self.assertEqual(reader(game_hub([3], 31, 0, 7)).read_state()["stage"], 31)
        self.assertEqual(reader(game_hub([3], 40, 3, 2)).read_state()["stage"], 40, "a field stage stays, the value is stale in a battle")

    def test_every_pair_read_live_gives_the_place_the_player_stood_in(self):
        for byte, hub, want, what in L46_LIVE:
            self.assertEqual(ms.live_stage(byte, hub), want, what)
            got = reader(game_hub([3], byte, hub)).read_state()
            self.assertEqual(got["stage"], want, what)
            self.assertEqual((got["stage_byte"], got["hub_area"]), (byte, hub), what)

    @here
    def test_the_names_follow_the_place(self):
        self.assertEqual(ms.area(ms.live_stage(30, 4))["name"], "Training Area")
        self.assertEqual(ms.area(ms.live_stage(31, 3))["name"], "Corps Headquarters")
        self.assertEqual(ms.area(ms.live_stage(1, 2))["name"], "Trost District")

    def test_menus_keep_the_place_and_loads_and_title_have_none(self):
        self.assertEqual(reader(game_hub([3, 36], 31, 3)).read_state()["stage"], 30, "pause menu over the HQ")
        self.assertEqual(reader(game_hub([3, 38], 30, 4)).read_state()["stage"], 31, "the map over the Training Area")
        self.assertIsNone(reader(game_hub([3], 30, 4, mask=8, scenes=1)).read_state()["stage"], "the Next card of the load")
        self.assertIsNone(reader(game_hub([2], 31, 3)).read_state()["stage"], "title screen")


# ---------------------------------------------------------------- the subtitle log, L41
def entry_bytes(text, snd, a, b):
    """One 0x410 byte log entry as it sits in the game: u16 length, the text, zeros up to +0x404, the sound id, a (u16), b (u32)."""
    t = text.encode("utf-8")
    return struct.pack("<H", len(t)) + t + bytes(0x402 - len(t)) + struct.pack("<IHHI", snd, a, 0, b)


KAMIL = "That went well. If we can keep that up, we'll have the bases set up in no time."
MIKASA = "I just hope...Eren comes back unscathed."
LOGBLK = 0x3E0000000


class LogMem(Mem):
    """A fake game whose subtitle log holds the entries put in with line(k, ...), the count set with set_count."""

    SIZE = 8 + ms.SUBLOG_CAP * ms.SUBLOG_ENTRY + ms.SUBLOG_COUNT_OFF + 16

    def __init__(self):
        super().__init__()
        self.put(BASE + ms.SUBLOG_RVA, struct.pack("<Q", LOGBLK))
        self.blk = bytearray(self.SIZE)

    def set_count(self, n):
        struct.pack_into("<I", self.blk, ms.SUBLOG_COUNT_OFF, n)

    def line(self, k, text, snd=0x1490FD9C, a=61, b=0x01000056):
        at = 8 + (k % ms.SUBLOG_CAP) * ms.SUBLOG_ENTRY
        self.blk[at:at + ms.SUBLOG_ENTRY] = entry_bytes(text, snd, a, b)

    def read(self, addr, size):
        if LOGBLK <= addr and addr + size <= LOGBLK + self.SIZE:
            self.calls.append((addr, size))
            return bytes(self.blk[addr - LOGBLK: addr - LOGBLK + size])
        return super().read(addr, size)


def log_reader(mem):
    return ms.SubtitleLog(mem.read, BASE)


class SubEntryTests(unittest.TestCase):
    def test_the_entries_read_live_in_l41(self):
        self.assertEqual(ms.sub_entry(entry_bytes(KAMIL, 0x1490FD9C, 61, 16777302)),
                         {"text": KAMIL, "sound": "1490fd9c", "a": 61, "b": 16777302, "kind": "field"})
        self.assertEqual(ms.sub_entry(entry_bytes(MIKASA, 0x3200BB07, 1, 1)),
                         {"text": MIKASA, "sound": "3200bb07", "a": 1, "b": 1, "kind": "chat"})
        self.assertEqual(ms.sub_entry(entry_bytes("Huh? Is there a problem?", 0x12345678, 0, 0))["kind"], "ambient")
        self.assertIsNone(ms.sub_entry(entry_bytes("odd", 1, 7, 7))["kind"])

    def test_a_short_empty_or_odd_entry_is_none(self):
        for bad in (None, b"", bytes(ms.SUBLOG_ENTRY), entry_bytes("x", 1, 1, 1)[:0x40F], "text", struct.pack("<H", 0x500) + bytes(0x40E)):
            self.assertIsNone(ms.sub_entry(bad))


class SubtitleLogTests(unittest.TestCase):
    def test_the_first_look_reports_nothing_as_new_and_keeps_the_last_lines_as_context(self):
        m = LogMem()
        for k, t in enumerate(("one", "two", "three", "four", "five")):
            m.line(k, t, snd=k + 1)
        m.set_count(5)
        got = log_reader(m).poll()
        self.assertEqual((got["count"], got["new"], got["reset"]), (5, [], False))
        self.assertEqual([e["text"] for e in got["old"]], ["three", "four", "five"])

    def test_an_entry_the_game_has_not_written_yet_is_not_the_old_line_that_stands_there(self):
        """The count may be raised before the text is written: the old entry in that place must not be taken for the new line."""
        m = LogMem()
        m.line(0, "from the level before", snd=0x99)
        m.line(1, "also old", snd=0x98)
        m.set_count(2)
        r = log_reader(m)
        r.poll()
        m.set_count(0)
        r.poll()
        m.set_count(2)                       # two lines counted, nothing written yet: slots 0 and 1 still hold the old ones
        self.assertEqual(r.poll()["new"], [])
        m.line(0, "new zero", snd=0x1)
        self.assertEqual([e["text"] for e in r.poll()["new"]], ["new zero"])
        m.line(1, "new one", snd=0x2)
        self.assertEqual([e["text"] for e in r.poll()["new"]], ["new one"])

    def test_the_screen_reader_polls_the_log(self):
        m = LogMem()
        m.regions.update(game([3]).regions)
        r = reader(m)
        self.assertEqual(r.poll_lines()["count"], 0)
        self.assertEqual(r.log.polls, 1)


# ---------------------------------------------------------------- the gas of the player, L40
