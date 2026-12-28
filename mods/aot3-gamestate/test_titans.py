"""Tests for the Titan read of memstate.py: Titans near the player from the game's actor table, with the
Titan kinds from titan_kinds.json. Fake memory only, no game needed.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aot3_testguard import here  # noqa: E402  first, it keeps the tests off the live data folder
import json
import struct
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import identity  # noqa: E402
import memstate as ms  # noqa: E402
from test_memstate import Mem  # noqa: E402

BASE = 0x140000000
G, ARR, P, R0, R, T = 0x20000000, 0x20001000, 0x20002000, 0x20003000, 0x20004000, 0x20010000
ACTORS = 0x20100000
PLAYER_KIND, SOLDIER_KIND, TITAN_KIND, ARMORED_KIND = 100, 204, 530, 710


def fake_game(actors):
    """Fake process memory holding the actor table chain of identity.Chain and the given actors [(kind_id, (x, y, z) cm)] or
    [(kind_id, (x, y, z), active)] (active: the f32 at +0xd4 is 1.0, the default) or [(kind_id, raw 0x100 bytes)]."""
    m = Mem()
    m.put(BASE + identity.ROOT_RVA, struct.pack("<Q", G))
    m.put(G + identity.STACK_COUNT, struct.pack("<Q", 1))
    m.put(G + identity.STACK_ARRAY, struct.pack("<Q", ARR))
    m.put(ARR, struct.pack("<Q", P) + bytes([0, 1]) + bytes(6))
    m.put(P + 0x10, struct.pack("<Q", R0))
    m.put(R0, struct.pack("<Q", R))
    m.put(R + identity.TABLE_OFS, struct.pack("<Q", T))
    slots = [0] * identity.SLOTS
    for i, item in enumerate(actors):
        a = ACTORS + i * 0x1000
        slots[(i * 3 + 1) % identity.SLOTS] = a   # filled slots with gaps, like the game's
        if isinstance(item[1], (bytes, bytearray)):
            m.put(a, bytes(item[1]))
            continue
        kind, pos = item[0], item[1]
        active = item[2] if len(item) > 2 else True
        b = bytearray(0x100)
        struct.pack_into("<6H", b, identity.A_KIND, kind, 0, 0, 0, 0xFFFF, 0)
        struct.pack_into("<3f", b, identity.A_POS, *pos)
        struct.pack_into("<f", b, ms.TITAN_ACTIVE_OFF, 1.0 if active else 0.0)
        m.put(a, bytes(b))
    m.put(T + identity.SLOTS_OFS, struct.pack("<%dQ" % identity.SLOTS, *slots))
    return m


ME = (10000.0, 500.0, 110000.0)


class TitanKindsFileTests(unittest.TestCase):
    @here
    def test_shipped_file_has_the_titan_forms_and_no_people(self):
        kinds = ms.load_titan_kinds()
        self.assertGreater(len(kinds), 150)
        for k in (696, 710, 720, 730, 760, 780, 790):        # Colossus, Armored, Female, Beast, Cart, War Hammer, Jaw (kind_titans.py)
            self.assertIn(k, kinds)
        for k in (0, 2, 4, 42, 100, 204, 205, 207, 208, 220, 221):   # cast, the player, generic people (kind_genders)
            self.assertNotIn(k, kinds)

    def test_missing_or_broken_file_is_no_titans(self):
        self.assertEqual(ms.load_titan_kinds(os.path.join(HERE, "no-such-file.json")), set())
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.json")
            with open(p, "w") as f:
                f.write("{broken")
            self.assertEqual(ms.load_titan_kinds(p), set())
            with open(p, "w") as f:
                json.dump({"titan_kinds": [5, "x", 7]}, f)
            self.assertEqual(ms.load_titan_kinds(p), {5, 7})


class TitanReaderTests(unittest.TestCase):
    kinds = {TITAN_KIND, ARMORED_KIND}

    def test_a_titan_waiting_at_its_spawn_point_does_not_count(self):
        """L629: the Titans far off sat on round spawn numbers with +0xd4 at 0, only the active ones (1.0) walked."""
        m = fake_game([(PLAYER_KIND, ME), (TITAN_KIND, (10000.0, 0.0, 111000.0), False), (TITAN_KIND, (10000.0, 0.0, 113000.0))])
        rd = ms.TitanReader(identity.Chain(m.read, BASE), kinds=self.kinds)
        self.assertEqual(rd.read(ME), {"count": 1, "nearest_m": 30.0, "within_m": ms.TITAN_RADIUS_M, "downed": 0})

    def test_a_killed_titan_counts_once_and_its_body_is_no_titan_near(self):
        """A ride of 28 Dec: the health went from 125 to 1 and the actor stayed for 17 s."""
        def look(hp):
            raw = bytearray(0x100)
            struct.pack_into("<H", raw, identity.A_KIND, TITAN_KIND)
            struct.pack_into("<3f", raw, identity.A_POS, 10000.0, 0.0, 111000.0)
            struct.pack_into("<i", raw, ms.TITAN_HP_OFF, hp)
            struct.pack_into("<f", raw, ms.TITAN_ACTIVE_OFF, 1.0)
            rd.chain = identity.Chain(fake_game([(PLAYER_KIND, ME), (TITAN_KIND, raw)]).read, BASE)
            got = rd.read(ME)
            return got["count"], got["downed"]
        rd = ms.TitanReader(None, kinds=self.kinds)
        self.assertEqual([look(hp) for hp in (1, 125, 1, 1)], [(0, 0), (1, 0), (0, 1), (0, 1)])

    def test_on(self):
        self.assertTrue(ms.TITANS_ON)


@here
class LiveFightReplayTests(unittest.TestCase):
    """The actor bytes read live in the story battle of round 629 (fixtures/titans-l629-fight.json, 126 actors: the player, Scouts,
    kind 490 and the 18 Titan kind actors), put back into fake memory and read with the shipped titan_kinds.json."""

    def setUp(self):
        with open(os.path.join(HERE, "fixtures", "titans-l629-fight.json"), encoding="utf-8") as f:
            self.doc = json.load(f)

    def test_three_active_titans_near_the_player(self):
        m = fake_game([(a["kind_id"], bytes.fromhex(a["raw"])) for a in self.doc["actors"]])
        r = ms.TitanReader(identity.Chain(m.read, BASE)).read(self.doc["player_cm"])
        self.assertEqual(r["count"], 3)
        self.assertTrue(8.0 <= r["nearest_m"] <= 10.0, r)   # 9.1 m in the probe line, its player position was read a moment earlier

    def test_without_the_active_check_the_far_spawn_points_would_count(self):
        kinds = ms.load_titan_kinds()
        acts = [{"kind_id": a["kind_id"], "pos": struct.unpack_from("<3f", bytes.fromhex(a["raw"]), identity.A_POS)}
                for a in self.doc["actors"]]
        self.assertEqual(ms.titans_near(acts, self.doc["player_cm"], kinds, radius_m=120)["count"], 11)
        self.assertEqual(sum(1 for a in acts if a["kind_id"] in kinds), 18)
        self.assertEqual(sum(1 for a in acts if a["kind_id"] == 490), 50)
        self.assertNotIn(490, kinds)


@here
class GameStateWiringTests(unittest.TestCase):
    """aot3_gamestate.titans_pass and titans_field: the reading reaches /state as "titans", once a second, only while fresh."""

    def setUp(self):
        import aot3_gamestate as gs
        self.gs = gs
        self.saved = (dict(gs._titans), gs.game_ids.get("reader"), dict(gs.S["titans"]))
        m = fake_game([(PLAYER_KIND, ME), (TITAN_KIND, (10000.0, 0.0, 112000.0)), (ARMORED_KIND, (10000.0, 0.0, 104000.0), False)])

        class Ident:
            chain = identity.Chain(m.read, BASE)
        self.ident = Ident()
        gs.game_ids["reader"] = self.ident
        gs._titans.update(reader=None, at=0.0, **{"for": None})
        self.me = (list(ME), (0.0, 1.0), True)

    def tearDown(self):
        gs = self.gs
        gs._titans.clear()
        gs._titans.update(self.saved[0])
        gs.game_ids["reader"] = self.saved[1]
        gs.S["titans"] = self.saved[2]

    def test_pass_then_field(self):
        gs = self.gs
        gs.titans_pass(self.me, now=1000.0)
        self.assertEqual(gs.titans_field(now=1001.0)["count"], 1)       # the inactive Armored Titan does not count
        self.assertEqual(gs.titans_field(now=1001.0)["nearest_m"], 20.0)
        self.assertIsNone(gs.titans_field(now=1000.0 + gs.TITANS_FRESH_S + 0.1))

    def test_once_a_second(self):
        gs = self.gs
        gs.titans_pass(self.me, now=1000.0)
        gs.S["titans"] = {"v": {"count": 9}, "t": 1000.0}
        gs.titans_pass(self.me, now=1000.5)                              # too soon: not read again
        self.assertEqual(gs.titans_field(now=1000.6)["count"], 9)
        gs.titans_pass(self.me, now=1001.1)
        self.assertEqual(gs.titans_field(now=1001.2)["count"], 1)

    def test_no_identity_reader_or_no_player_is_none(self):
        gs = self.gs
        gs.game_ids["reader"] = None
        gs.titans_pass(self.me, now=1000.0)
        self.assertIsNone(gs.titans_field(now=1000.1))
        gs.game_ids["reader"] = self.ident
        gs.titans_pass(None, now=1002.0)
        self.assertIsNone(gs.titans_field(now=1002.1))

    def test_live_reset_forgets_it(self):
        gs = self.gs
        gs.titans_pass(self.me, now=time.time())
        self.assertIsNotNone(gs.titans_field())
        gs.live_reset()
        self.assertIsNone(gs.titans_field())
