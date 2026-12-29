"""Tests for memstate.py: the screen kind from the game state stack, the character quest of the mission record, the stage (area), the subtitle
log and the gas. Every case below was seen live in rounds L39 to L41 (15 Dec 2026), the bytes are the ones dumped there. No game and no screen needed."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  keeps the tests off the live data folder, keep it first
import struct
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import memstate as ms  # noqa: E402

BASE = 0x140000000
ROOT = 0x1F0000000
STATES = 0x2A0000000      # state objects, one 0x100 slot each
VTABLES = 0x2B0000000     # vtables, one 0x100 slot each
CODE = 0x2C0000000        # the code of slot 1 of each vtable
ARRAY = 0x2D0000000


class Mem:
    def __init__(self):
        self.regions = {}
        self.calls = []

    def put(self, addr, data):
        self.regions[addr] = bytes(data)

    def read(self, addr, size):
        self.calls.append((addr, size))
        for start, data in self.regions.items():
            if start <= addr and addr + size <= start + len(data):
                return data[addr - start: addr - start + size]
        return None


def game(stack, mask=0, scenes=1, root=ROOT, code_for=None, recs=None, mission=None):
    """Fake memory of a game whose state stack holds `stack` (state ids, bottom first). code_for: {id: 3 code bytes} to break a state's code."""
    m = Mem()
    m.put(BASE + ms.ROOT_PTR_RVA, struct.pack("<Q", root))
    if not root:
        return m
    m.put(root + ms.STACK_COUNT_OFF, struct.pack("<Q", len(stack)))
    m.put(root + ms.STACK_ARRAY_OFF, struct.pack("<Q", ARRAY))
    m.put(root + ms.MASK_OFF, struct.pack("<I", mask))
    m.put(root + ms.SCENES_OFF, struct.pack("<Q", scenes))
    ptrs = []
    for i, sid in enumerate(stack):
        st = STATES + 0x100 * i
        vt = VTABLES + 0x100 * (sid if sid is not None else 255)
        fn = CODE + 0x10 * (sid if sid is not None else 255)
        ptrs.append(st)
        m.put(st, struct.pack("<Q", vt))
        m.put(vt + 8, struct.pack("<Q", fn))
        code = (code_for or {}).get(sid, bytes([0xB0, sid if sid is not None else 0, 0xC3]))
        m.put(fn, code)
    m.put(ARRAY, struct.pack("<%dQ" % len(ptrs), *ptrs) if ptrs else b"\0" * 8)
    if mission is not None:
        m.put(root + ms.MISSION_OFF, struct.pack("<H", mission))
    if recs is not None:
        m.put(root + ms.MISSION_RECS_OFF, recs)
    return m


def reader(mem, **kw):
    return ms.ScreenMemory(mem.read, BASE, clock=lambda: 100.0, **kw)


class ScreenKindPureTests(unittest.TestCase):
    CASES = [  # (stack ids, mask, scenes) -> kind, every case seen live in L39
        ((), 0, 0, "boot"), ((1, 74), 0, 0, "opening"), ((1,), 0, 0, "opening"), ((2,), 0, 0, "title"),
        ((2, 53), 0, 0, "options"), ((2, 42), 0, 0, "message_box"), ((3,), 8, 0, "loading"), ((3,), 8, 1, "loading_card"),
        ((46,), 8, 1, "loading"), ((3, 4), 8, 1, "loading"), ((3,), 0, 1, "gameplay"), ((3,), 0, 0, "loading"),   # No scene with the mask clear is the blink between two load cards
        ((3, 36), 0, 1, "pause_menu"), ((3, 36, 42), 0, 1, "message_box"), ((3, 38), 0, 1, "info_menu"),
        ((3, 7), 0, 1, "dialogue"), ((3, 36, 53), 0, 1, "options"),
        ((3, 22), 0, 1, "sortie_menu"), ((3, 22, 38), 0, 1, "info_menu"),   # the sortie screen, seen in L40 and L42
        ((3, 54), 0, 1, "mission_report"), ((3, 70), 0, 1, "mission_report"), ((3, 69), 0, 1, "return_scene"), ((3, 41), 0, 1, "tutorial"),   # seen in L44
    ]

    def test_every_kind_seen_live(self):
        for ids, mask, scenes, want in self.CASES:
            self.assertEqual(ms.screen_kind(list(ids), mask, scenes), want, (ids, mask, scenes))


class LegacyMapTests(unittest.TestCase):
    def test_every_kind_has_the_name_the_other_mods_know(self):
        want = {"gameplay": ("gameplay", None), "dialogue": ("dialogue", None), "pause_menu": ("menu", "pause"),
                "info_menu": ("menu", "status"), "message_box": ("menu", "message_box"), "options": ("options", None),
                "title": ("title", None), "opening": ("title", None), "loading": ("loading", None), "loading_card": ("card", None),
                "boot": ("unknown", None), "unknown": ("unknown", None), "tips_card": ("card", None), "cutscene": ("cutscene", None),
                "return_scene": ("cutscene", None), "mission_report": ("menu", "report"), "tutorial": ("menu", "tutorial")}
        for kind, legacy in want.items():
            self.assertEqual(ms.legacy_screen(kind), legacy, kind)


class ScreenMemoryTests(unittest.TestCase):
    def kind(self, stack, **kw):
        return reader(game(stack, **kw)).read_state()["kind"]

    def test_a_count_that_is_not_a_stack_is_unknown(self):
        m = game([3])
        m.put(ROOT + ms.STACK_COUNT_OFF, struct.pack("<Q", 5000))
        self.assertEqual(reader(m).read_state()["kind"], "unknown")

    def test_reads_are_limited_and_the_answer_is_reused(self):
        t = [100.0]
        m = game([3])
        r = ms.ScreenMemory(m.read, BASE, clock=lambda: t[0], every=0.2)
        r.read_state()
        first = len(m.calls)
        for dt in (0.0, 0.1, 0.19):
            t[0] = 100.0 + dt
            r.read_state()
        self.assertEqual((len(m.calls), r.reads), (first, 1))
        t[0] = 100.2
        r.read_state()
        self.assertEqual(r.reads, 2)

    def test_the_module_cannot_write_to_the_game(self):
        with open(os.path.join(HERE, "memstate.py"), encoding="utf-8") as f:
            src = f.read()
        for bad in ("WriteProcessMemory", "VirtualProtect", "VirtualAlloc", "CreateRemoteThread", "ctypes", "import os", "import socket"):
            self.assertNotIn(bad, src)


# the mission records as dumped live (hq_a for 2500, s1_hq_a for 1028, train_card for the story part)
RECS = bytes(0x80) + bytes.fromhex("00000000c409ffff02ff00ffff00ffff") + bytes.fromhex("000000000404ffff0216ffffff00ffff") \
    + bytes.fromhex("00000000ffffffffffffffff00000000")
TITLES = ["Eren's Wishes", "Trade-off", "Busy Days"]


class MissionRecordTests(unittest.TestCase):
    def test_the_records_as_dumped_live(self):
        self.assertEqual(ms.mission_record(RECS, 2500), {"mission": 2500, "battle": 0xFFFF, "state": 2, "daily": 0xFF,
                                                         "character_quest": 0, "sub_quest": None})
        self.assertEqual(ms.mission_record(RECS, 1028), {"mission": 1028, "battle": 0xFFFF, "state": 2, "daily": 0x16,
                                                         "character_quest": None, "sub_quest": None})

    def test_no_mission_and_a_mission_without_a_record_give_none(self):
        for m in (0xFFFF, 1234, None, True, "2500", 2500.0):
            self.assertIsNone(ms.mission_record(RECS, m), m)
        self.assertIsNone(ms.mission_record(None, 2500))
        self.assertIsNone(ms.mission_record(b"", 2500))

    def test_the_character_quest_of_2500_is_index_0(self):
        self.assertEqual(ms.character_quest_index(RECS, 2500, TITLES), 0)


class ControlAndHoldTests(unittest.TestCase):
    """The tips card at the end of a field load, the cutscene after a failed sortie and the blinks between load cards."""

    def run_frames(self, frames, every=0.25):
        """frames: (stack, mask, scenes, led) per read, `every` seconds apart. Returns the kinds read_state reported."""
        t = [100.0]
        m, now = Mem(), [None]
        r = ms.ScreenMemory(lambda a, n: m.read(a, n), BASE, clock=lambda: t[0], every=0.0, led=lambda after_load: now[0])
        kinds = []
        for i, (stack, mask, scenes, now[0]) in enumerate(frames):
            m.regions = game(stack, mask=mask, scenes=scenes).regions
            t[0] = 100.0 + i * every
            kinds.append(r.read_state()["kind"])
        return kinds

    def test_a_field_load_as_traced_live(self):
        """tr2: progress card, the blink with no scene, the card again, then the tips card with Next, then gameplay."""
        frames = [([3], 0, 1, False), ([46], 8, 1, False), ([3], 8, 1, False), ([3], 0, 0, True), ([3], 8, 1, True),
                  ([3], 0, 1, True), ([3], 0, 1, True), ([3], 0, 1, False), ([3], 0, 1, False), ([3], 0, 1, False), ([3], 0, 1, False)]
        kinds = self.run_frames(frames)
        self.assertEqual(kinds[0], "gameplay")
        self.assertEqual(kinds[1:6], ["loading", "loading_card", "loading", "loading_card", "tips_card"])
        self.assertEqual(kinds[6:9], ["tips_card", "tips_card", "tips_card"])   # gameplay held for 0.6 s
        self.assertEqual(kinds[10], "gameplay")
        self.assertNotIn("gameplay", kinds[1:10])

    def test_the_held_reading_keeps_the_fresh_kind(self):
        t = [100.0]
        m = game([3], mask=8, scenes=1)
        r = ms.ScreenMemory(m.read, BASE, clock=lambda: t[0], every=0.0)
        r.read_state()
        m.regions = game([3]).regions
        t[0] = 100.1
        got = r.read_state()
        self.assertEqual((got["kind"], got.get("raw_kind"), got.get("held")), ("loading_card", "gameplay", True))

    def test_a_cutscene_that_lasts_is_reported_after_half_a_second(self):
        frames = [([3], 0, 1, False)] + [([3], 0, 1, True)] * 4
        self.assertEqual(self.run_frames(frames), ["gameplay", "gameplay", "gameplay", "cutscene", "cutscene"])
        self.assertEqual(self.run_frames([([3], 0, 1, None)] * 4), ["gameplay"] * 4)      # nobody can say who leads the player: play
