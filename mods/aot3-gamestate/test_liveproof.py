"""Tests for liveproof.py and its use in Game State: in a game version the mods were not made for, the player, the characters, the camera and
the aim are given only after the running game confirmed the unit fields against the actor table. A fake game memory, no game.
"""
import os as _os
import sys as _sys
_up = _os.path.dirname(_os.path.abspath(__file__))
while not _os.path.exists(_os.path.join(_up, "aot3_testguard.py")) and _os.path.dirname(_up) != _up:
    _up = _os.path.dirname(_up)
if _up not in _sys.path:
    _sys.path.insert(0, _up)
import aot3_testguard  # noqa: F401,E402  keeps the tests off the live data folder (mods/aot3_testguard.py), keep it first

import json
import os
import struct
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import aot3_gamestate as ag  # noqa: E402
import exeguard as eg  # noqa: E402
import identity  # noqa: E402
import liveproof as lp  # noqa: E402
import memstate  # noqa: E402

BASE = 0x7FF600000000
ROOT, STACK, E0, P1, R, TABLE = 0x10000000, 0x10100000, 0x10200000, 0x10300000, 0x10400000, 0x10500000
UNIT, OTHER = 0x20000000, 0x20001000
PLAYER_AT = (22678.0, 19024.0, 112498.0)


class FakeGame:
    """A sparse memory with the actor table chain, two actors and the player's bar block."""

    def __init__(self):
        self.mem = {}
        self.q(BASE + identity.ROOT_RVA, ROOT)
        self.q(ROOT + identity.STACK_COUNT, 1)
        self.q(ROOT + identity.STACK_ARRAY, STACK)
        self.q(STACK, E0)
        self.put(STACK + 9, b"\x01")
        self.q(E0 + 0x10, P1)
        self.q(P1, R)
        self.q(R + identity.TABLE_OFS, TABLE)
        self.put(TABLE + identity.SLOTS_OFS, bytes(identity.SLOTS * 8))
        self.actor(7, 0x30000000, identity.PLAYER_NAME_ID, PLAYER_AT, active=1.0)
        self.actor(9, 0x30010000, 32, (22000.0, 19024.0, 112000.0))
        self.put(UNIT + identity.UNIT_SLOT_OFS, struct.pack("<i", 7))
        self.bars(0x40000000, 0x40000000)

    def put(self, a, b):
        for i, x in enumerate(b):
            self.mem[a + i] = x

    def q(self, a, v):
        self.put(a, struct.pack("<Q", v))

    def read(self, a, n):
        return bytes(self.mem.get(a + i, 0) for i in range(n)) if a in self.mem else None

    def actor(self, slot, at, name_id, pos, facing=(0.0, 0.0, 1.0), active=0.0):
        self.put(at, bytes(0x100))
        self.put(at + identity.A_KIND, struct.pack("<6H", 1, 2, 0, 0, name_id, 0))
        self.put(at + identity.A_POS, struct.pack("<3f", *pos))
        self.put(at + lp.ACTOR_FACING, struct.pack("<3f", *facing))
        self.put(at + memstate.TITAN_ACTIVE_OFF, struct.pack("<f", active))
        self.q(TABLE + identity.SLOTS_OFS + slot * 8, at)

    def bars(self, one, two, now=1000, top=1000, gas=0.75, second=0x42000000):
        self.q(UNIT + memstate.UNIT_BARS_PTR, 0x41000000)
        self.q(0x41000000 + memstate.BARS_BLOCK_PTR, one)
        self.q(UNIT + lp.UNIT_BARS2_PTR, second)
        self.q(0x42000000 + lp.BARS2_BLOCK_PTR, two)
        self.put(one + 0xC4, struct.pack("<2i", top, now) + bytes(4))        # the maximum first (L69)
        self.put(one + memstate.GAS_OFF, struct.pack("<f", gas))

    def stand(self, unit, me):
        self.put(unit + lp.UNIT_POS, struct.pack("<7f", *me[0], 1.0, me[1][0], 0.0, me[1][1]))

    def chain(self):
        return identity.Chain(self.read, BASE)


def me_at(pos=PLAYER_AT, way=(0.0, 1.0)):
    return pos, way, True


class ProofTests(unittest.TestCase):
    def setUp(self):
        self.g = FakeGame()
        self.p = lp.UnitProof()
        self.now = 100.0

    def feed(self, me, times=1, step=0.3, units=1, others=None, signed=1):
        changed = []
        for _ in range(times):
            self.now += step
            if me:
                self.g.stand(UNIT, me)
            changed.append(self.p.feed(self.g.chain(), UNIT, me, self.now, [(OTHER, (22000.0, 19024.0, 112000.0))] * units if others is None else others, signed))
        return changed

    def walk(self, times, me_id=0, signed=1, others=None, step_cm=50.0):
        """The player and the actor of slot 7 (name id me_id) go along x together."""
        for i in range(times):
            at = (PLAYER_AT[0] + i * step_cm, PLAYER_AT[1], PLAYER_AT[2])
            self.g.actor(7, 0x30000000, me_id, at, active=1.0)
            self.feed(me_at(at), signed=signed, others=others)

    def test_a_field_that_moved_is_never_confirmed(self):
        for me, word in ((me_at((22678.0, 19024.0, 112900.0)), "stand"), (me_at(way=(0.0, -1.0)), "look"), (me_at(way=(1.0, 0.0)), "look"), (me_at(way=(0.0, 0.0)), "look"),
                         (me_at((0.0, 0.0, 0.0)), "stand")):
            self.p = lp.UnitProof()
            self.feed(me, 20)
            self.assertEqual(self.p.state, lp.WAIT, me)
            self.feed(me, 40)
            self.assertEqual(self.p.state, lp.OFF, me)
            self.assertIn(word, self.p.why)
            self.feed(me_at(), lp.GOOD_READS)                   # it agrees after all
            self.assertTrue(self.p.ok)

    def test_another_played_character_right_from_the_start(self):
        self.walk(lp.OTHER_READS - 1)
        self.assertEqual(self.p.state, lp.WAIT)
        self.walk(lp.OTHER_READS + 1)
        self.assertEqual((self.p.state, self.p.titans), (lp.OK, lp.OK))
        self.feed(me_at(way=(0.0, -1.0)), 50)                   # and it is taken back like any other
        self.assertEqual(self.p.state, lp.OFF)

    def test_the_slot_field_is_trusted_only_after_the_players_own_actor(self):
        self.g.put(UNIT + identity.UNIT_SLOT_OFS, struct.pack("<i", 9))
        self.feed(me_at(), 30)
        self.assertEqual((self.p.ok, self.p.slot_ok, self.p.slot.state), (True, False, lp.OFF))
        self.g.put(UNIT + identity.UNIT_SLOT_OFS, struct.pack("<i", 7))
        self.feed(me_at(), 15)
        self.assertTrue(self.p.slot_ok)
        self.g.put(OTHER + identity.UNIT_SLOT_OFS, struct.pack("<i", 7))        # every unit says 7: no slot at all
        self.feed(me_at())
        self.assertEqual((self.p.slot_ok, self.p.slot.state), (False, lp.OK))   # not used at once, told when it lasts
        self.feed(me_at(), 15)
        self.assertEqual(self.p.slot.state, lp.OFF)

    def test_the_unit_is_read_again_beside_its_actor(self):
        old, new = me_at((PLAYER_AT[0] - 400.0, PLAYER_AT[1], PLAYER_AT[2])), me_at()
        self.g.stand(UNIT, new)                                 # 4 m further than at the start of the pass
        for _ in range(lp.GOOD_READS):
            self.p.feed(self.g.chain(), UNIT, old, 1.0, [])
        self.assertTrue(self.p.ok)

    def test_another_played_character_is_fine_once_the_fields_are_proven(self):
        self.feed(me_at(), lp.GOOD_READS)
        self.g.actor(7, 0x30000000, 0, PLAYER_AT)               # the story lets the player be somebody else
        self.feed(me_at(), 60)
        self.assertTrue(self.p.ok)

    def test_no_player_sign_at_all_is_said_after_a_while(self):
        self.assertEqual(sum(self.feed(None, 190)), 0)
        self.assertEqual(sum(self.feed(None, 20)), 1)
        self.assertEqual((self.p.state, "player sign" in self.p.why), (lp.OFF, True))
        self.p = lp.UnitProof()
        self.feed(None, 400, units=0)                           # no units at all: a title screen
        self.assertEqual(self.p.state, lp.WAIT)

    def test_the_gas_while_hurt_and_in_a_battle_without_the_second_way(self):
        """L69: 250 of 1000 with a red screen, and the second pointer of the player's unit was 0 all through the battle."""
        t = iter(range(100, 100000))
        ok = lambda: [self.p.gas_ok(self.g.read, UNIT, next(t)) for _ in range(5)][-1]
        for kw, want in ((dict(now=250), True), (dict(now=0), True), (dict(now=250, second=0), True), (dict(second=0), True),
                         (dict(now=250, top=100), False), (dict(second=0, now=2000), False), (dict(second=0x43000000), False), (dict(second=7), False),
                         (dict(two=0), False), (dict(one=0, second=0), False)):
            self.g.bars(**dict(dict(one=0x40000000, two=0x40000000), **kw))
            self.assertEqual(ok(), want, kw)


class InGameState(unittest.TestCase):
    def setUp(self):
        self.g = FakeGame()
        self.tmp = tempfile.mkdtemp(prefix="aot3 gs live ")
        self.status = os.path.join(self.tmp, "gamestate-exe.json")
        self.logged = []
        for target, name, value in ((ag.ms, "read", lambda h, a, n: self.g.read(a, n)), (ag.aot_mem, "_exe_base", lambda h: BASE), (ag, "log", self.logged.append),
                                    (ag, "EXE_STATUS_FILE", self.status), (ag, "exe_path", lambda pid: None)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: (os.path.exists(self.status) and os.remove(self.status), os.rmdir(self.tmp), ag.S.pop("exe", None)))
        self.rep = eg.Report("adapted", "PE time stamp", "search")
        self.rep.enabled = eg.ALL_BITS
        self.rep.proved = {"subtitle.log.ptr": 1}
        self.rep.found = mock.Mock(found=241, known=241, features={}, **{"on.return_value": True})
        self.rep.live = lp.UnitProof()

    def test_nothing_is_given_before_it_is_confirmed(self):
        me, others = me_at(), [(OTHER, me_at((22000.0, 19024.0, 112000.0)))]
        self.g.stand(UNIT, me)
        for i in range(lp.GOOD_READS - 1):
            self.assertEqual(ag.confirm_units("h", self.rep, 1, UNIT, me, others, now=float(i)), (None, []))
        self.assertEqual(self.logged, [])
        self.assertEqual(ag.confirm_units("h", self.rep, 1, UNIT, me, others, now=9.0), (me, others))
        self.assertIn("units in this game version: confirmed", self.logged[-1])
        with open(self.status, encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual((doc["live_checks"]["units"], doc["features_off"]), ("confirmed", []))
        self.assertEqual([ag.live_gas("h", self.rep, 1, UNIT, now=float(i)) for i in range(5)], [None] * 3 + [0.75] * 2)
        self.assertEqual(ag.S["exe"]["live_checks"]["gas"], "confirmed")
        self.assertEqual(len([x for x in self.logged if "gas" in x]), 1)

    def test_a_contradiction_is_off_with_its_reason(self):
        bad = me_at(way=(0.0, -1.0))
        self.g.stand(UNIT, bad)
        for i in range(60):
            self.assertEqual(ag.confirm_units("h", self.rep, 1, UNIT, bad, [], now=float(i)), (None, []))
        d = ag.S["exe"]
        self.assertEqual(d["features_off"], ["units", "camera", "aim", "identity"])
        self.assertIn("does not look where", d["off_why"]["units"])
        self.assertEqual(len(self.logged), 1)
        self.g.bars(0x40000000, 0x40000100)
        for i in range(5):
            self.assertIsNone(ag.live_gas("h", self.rep, 1, UNIT, now=float(i)))
        self.assertEqual(ag.S["exe"]["live_checks"]["gas"], "off")

    def names(self, rounds=1, start=0.0):
        """What identity_pass gives for the player and Mikasa after some passes, the way memory_loop runs them."""
        me, her = me_at(), me_at(self.HER)
        self.g.stand(UNIT, me)
        self.g.stand(OTHER, her)
        for i in range(rounds):
            m, o = ag.confirm_units("h", self.rep, 1, UNIT, me, [(OTHER, her)], now=start + i * 0.3)
        ag.identity_pass(self.reader, UNIT, m, o)
        return {a: (d["label"], bool(d.get("by_position"))) for a, d in ag.game_ids["by_unit"].items()}

    HER = (22778.0, 19024.0, 112498.0)

    @aot3_testguard.here
    def test_a_slot_field_that_moved_names_nobody_wrong(self):
        old = dict(ag.game_ids)
        self.addCleanup(lambda: (ag.game_ids.clear(), ag.game_ids.update(old)))
        self.g.actor(9, 0x30010000, 32, (22728.0, 19024.0, 112498.0))           # Pixis between the player and Mikasa, half a metre from both
        self.g.actor(12, 0x30020000, 1, self.HER)
        for u in (UNIT, OTHER):
            self.g.put(u + identity.UNIT_SLOT_OFS, struct.pack("<i", 9))         # what stands at +0x3e8 now leads to him
        self.reader = ag.make_identity_reader("h", self.rep, True, 1)
        self.assertIs(self.reader.live, self.rep.live)
        got = self.names(40)
        self.assertEqual({a: v[0] for a, v in got.items()}, {UNIT: self.reader.names.labels[146], OTHER: "Mikasa"})
        self.assertTrue(all(v[1] for v in got.values()))
        self.assertEqual(ag.S["exe"]["live_checks"]["slot"], "off")
        # the known version believes the slot, but only one of two units can have it (L71): the other one gets who stands at her place
        known = identity.IdentityReader(self.g.read, BASE)
        self.assertEqual({d["label"] for d in known.read([(UNIT, PLAYER_AT), (OTHER, self.HER)]).values()}, {"Pixis", "Mikasa"})
        # a slot field that is right is used once it held
        self.g.put(UNIT + identity.UNIT_SLOT_OFS, struct.pack("<i", 7))
        self.g.put(OTHER + identity.UNIT_SLOT_OFS, struct.pack("<i", 12))
        self.assertEqual({v[1] for v in self.names(3, 100.0).values()}, {True})
        got = self.names(15, 101.0)
        self.assertEqual(got, {UNIT: (self.reader.names.labels[146], False), OTHER: ("Mikasa", False)})
        # two people on one spot have no name while only the place counts
        self.g.put(UNIT + identity.UNIT_SLOT_OFS, struct.pack("<i", 9))
        self.g.actor(13, 0x30030000, 2, self.HER)
        self.assertNotIn(OTHER, self.names(1, 106.0))

    def test_the_known_build_does_none_of_this(self):
        rep = eg.stock_report("ab" * 32, "full game")
        self.g.read = lambda a, n: self.fail("nothing is read") if a != UNIT + memstate.UNIT_BARS_PTR else None
        me, others = me_at(way=(0.0, -1.0)), [(OTHER, me_at())]
        for r in (rep, None):
            got = ag.confirm_units("h", r, 1, UNIT, me, others)
            self.assertIs(got[0], me)
            self.assertIs(got[1], others)
            self.assertIsNone(ag.live_gas("h", r, 1, UNIT))
        self.assertNotIn("live_checks", rep.as_dict())
        self.assertFalse(os.path.exists(self.status))
