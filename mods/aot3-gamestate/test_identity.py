"""Tests for the names from the game itself (identity.py and its use in aot3_gamestate.py), J13.
No game and no network: the chain (save root, level stack, actor table, actors) is built in a fake process memory with the values the
live read on the Trost wall gave. The name table is the shipped name_ids.json, checked against the persona files of
AI Companions and, when the game data is on this PC, against the game's own text table.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
import json
import struct
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import aot3_gamestate as ag  # noqa: E402
import aot3_gamestate_dev as gsdev  # noqa: E402  the developers' test control, not in any download
import identity as idm  # noqa: E402
import unitlist  # noqa: E402
import savestate as ss  # noqa: E402

_TEST_LOG_DIR = tempfile.mkdtemp(prefix="aot3-gs-identity-test-logs-")
ag.LOG = os.path.join(_TEST_LOG_DIR, "gamestate.log")


BASE = 0x7FF600000000
G, ARR, P, PQ, R, T = 0x10000000, 0x11000000, 0x12000000, 0x12100000, 0x13000000, 0x14000000
ACTOR_AT = 0x20000000
UNIT_AT = 0x30000000

# slot: (kind, voice, name id, voice2, position cm) from the live read on the wall
WALL = {0: (4, 2, 2, 2, (22735.0, 19025.0, 112866.0)), 1: (0, 0, 0, 0, (22678.0, 19025.0, 112498.0)),
        2: (2, 1, 1, 1, (22725.0, 19025.0, 112642.0)), 3: (42, 30, 32, 30, (22618.0, 19025.0, 113085.0)),
        4: (204, 0, 85, 124, (22612.0, 19025.0, 112253.0)), 10: (100, 37, 146, 0xFFFF, (22499.0, 19025.0, 112928.0))}


class FakeGame:
    """A fake process memory with the chain the game uses. read(addr, size) like memscan.read, None where nothing is mapped."""

    def __init__(self, people=None, level=True, count=1):
        self.mem = {}
        self.reads = 0
        self.writes = 0           # nothing ever writes: the reader has no write function at all
        self.people = dict(WALL if people is None else people)
        self.units = {}
        g = bytearray(0x16640)
        struct.pack_into("<Q", g, idm.STACK_COUNT, count)
        struct.pack_into("<Q", g, idm.STACK_ARRAY, ARR)
        self.put(BASE + idm.ROOT_RVA, struct.pack("<Q", G))
        self.put(G, bytes(g))
        self.set_level(level, count)
        self.put(P, bytes(0x10) + struct.pack("<Q", PQ))
        self.put(PQ, struct.pack("<Q", R))
        self.put(R, bytes(idm.TABLE_OFS) + struct.pack("<Q", T))
        self.build()

    def put(self, addr, data):
        self.mem[addr] = bytes(data)

    def set_level(self, level=True, count=1):
        g = bytearray(self.mem[G])
        struct.pack_into("<Q", g, idm.STACK_COUNT, count)
        self.put(G, bytes(g))
        entries = bytearray(16 * max(count, 1))
        struct.pack_into("<Q", entries, (count - 1) * 16, P)
        entries[(count - 1) * 16 + 9] = 1 if level else 0
        self.put(ARR, bytes(entries))

    def build(self):
        slots = bytearray(idm.SLOTS * 8)
        for slot, (kind, voice, name, v2, pos) in self.people.items():
            a = ACTOR_AT + slot * 0xCE0
            struct.pack_into("<Q", slots, slot * 8, a)
            b = bytearray(idm.ACTOR_AHEAD)
            struct.pack_into("<f", b, idm.A_ACTIVE, 1.0)
            struct.pack_into("<6H", b, idm.A_KIND, kind, voice, 0xFFFF, 0x22, name, v2)
            struct.pack_into("<3f", b, idm.A_POS, *pos)
            self.put(a, b)
            self.add_unit(slot, slot, pos)
        self.put(T, bytes(idm.SLOTS_OFS) + bytes(slots))

    def add_unit(self, index, slot, pos):
        u = bytearray(0x400)
        struct.pack_into("<3f", u, 0x70, *pos)
        struct.pack_into("<i", u, idm.UNIT_SLOT_OFS, slot)
        addr = UNIT_AT + index * 0x600
        self.put(addr, u)
        self.units[index] = addr
        return addr

    def poke(self, addr, fmt, *vals):
        for start, data in self.mem.items():
            if start <= addr < start + len(data):
                b = bytearray(data)
                struct.pack_into(fmt, b, addr - start, *vals)
                self.mem[start] = bytes(b)
                return
        raise KeyError(hex(addr))

    def read(self, addr, size):
        self.reads += 1
        for start, data in self.mem.items():
            if start <= addr and addr + size <= start + len(data):
                return data[addr - start: addr - start + size]
        return None

    def unit_list(self, player_slot=10):
        return [(self.units[s], self.people[s][4], s == player_slot) for s in sorted(self.people)]


def reader_for(game, **kw):
    return idm.IdentityReader(game.read, BASE, **kw)


def table():
    return idm.NameTable.load()


class SquadTests(unittest.TestCase):
    """The soldiers of the player's squad (all name id 83) and the health, bytes of a ride outside the Walls."""

    def test_a_soldier_of_the_squad_has_the_name_the_game_shows_and_the_player_a_health(self):
        spots = {i: (i * 1000.0, 0.0, 100000.0) for i in range(4)}
        g = FakeGame({0: (107, 109, 83, 208, spots[0]), 1: (106, 49, 83, 225, spots[1]), 2: (200, 0, 83, 0, spots[2]), 3: (100, 37, 146, 0xFFFF, spots[3])})
        for slot, row in ((0, 1), (1, 0), (2, 0xFF)):
            g.poke(ACTOR_AT + slot * 0xCE0 + idm.A_SQUAD, "<B", row)
        for row, ids in ((0, (0, 1)), (1, (2, 0))):
            g.put(G + idm.SQUAD + row * idm.SQUAD_ROW + 0x1A, struct.pack("<2H", *ids))
        g.poke(ACTOR_AT + 3 * 0xCE0 + idm.A_HP, "<2i", 1000, 750)
        names = table()
        names.squad = [["Bruno", "", "Helga"], ["Ende", "Vogt"]]
        r = reader_for(g, names=names)
        got = r.read(g.unit_list(3))
        self.assertEqual([got[g.units[s]]["squad_name"] for s in range(4)], ["Helga Ende", "Bruno Vogt", None, None])
        self.assertEqual((r.status["player_hp"], r.chain.health(9)), (0.75, None))


# ---------------------------------------------------------------- the name table
class NameTableTests(unittest.TestCase):

    def test_without_the_file_only_the_pinned_cast_and_the_player_are_known(self):
        t = idm.NameTable.load(os.path.join(_TEST_LOG_DIR, "nothing.json"))
        self.assertFalse(t.ok)
        self.assertEqual(t.describe(32)["name"], "Pixis")
        self.assertEqual(t.describe(146)["kind"], "player")
        self.assertEqual(t.describe(85)["kind"], "unknown")        # never guessed
        broken = os.path.join(_TEST_LOG_DIR, "broken.json")
        with open(broken, "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertFalse(idm.NameTable.load(broken).ok)
        self.assertEqual(idm.NameTable({"labels": {"x": "Bad", "5": 7, "6": "  "}}).labels, {})

    @aot3_testguard.here
    def test_the_28_later_cast_ids_are_pinned_to_the_label_the_game_gives_them(self):
        want = {16: "Thomas", 17: "Mina", 19: "Oluo", 21: "Gunther", 22: "Eld", 23: "Moblit", 24: "Ian", 26: "Mitabi", 28: "Marlowe",
                29: "Hitch", 34: "Zackly", 35: "Nanaba", 36: "Gelgar", 38: "Nifa", 39: "Zeke", 40: "Kenny", 41: "Caven", 42: "Floch",
                44: "Porco", 45: "Pieck", 46: "Gabi", 47: "Falco", 49: "Magath", 54: "Yelena", 55: "Onyankopon", 56: "Niccolo",
                57: "Kiyomi", 61: "Kamil"}
        self.assertEqual(len(want), 28)
        self.assertEqual(idm.LATER_CAST, want)
        self.assertFalse(set(idm.FIRST_CAST) & set(idm.LATER_CAST))
        self.assertEqual(len(idm.CAST), len(idm.FIRST_CAST) + 28)
        t = table()
        for nid, persona in want.items():
            d = t.describe(nid)
            self.assertEqual((d["kind"], d["name"], d["cast"]), ("cast", persona, persona), nid)
            # the game's own label is the persona name, but for Porco whose label is the family name
            self.assertEqual(t.labels[nid], "Galliard" if nid == 44 else persona, nid)
        self.assertEqual(t.describe(44)["label"], "Galliard")
        self.assertEqual(idm.LABEL_ALIASES["Galliard"], "Porco")
        # the made up and minor people the game names stay what they were: no persona file, never a cast identity by accident
        for nid in (37, 43, 52, 58, 62, 63, 64, 65, 66, 67):
            self.assertEqual(t.describe(nid)["kind"], "named", nid)
            self.assertNotIn(nid, idm.CAST, nid)
        for nid in (156, 157):                      # Traute and Theo are labels of Caven and Magath, not people of their own
            self.assertNotIn(nid, idm.CAST, nid)


# ---------------------------------------------------------------- the chain in a fake process
class ChainTests(unittest.TestCase):

    def test_the_games_own_list_of_units_is_taken_whole_or_not_at_all(self):
        g, vt = FakeGame(), 0x7FF612345678
        scene, units, entry, cam = R, 0x71000000, 0x72000000, 0x73000000

        def at(size, *qwords):
            b = bytearray(size)
            for ofs, v in qwords:
                struct.pack_into("<Q", b, ofs, v)
            return b

        def fill(ids, count=None):
            rows = [(0x528 + i * 16, entry + uid * 0x100) for i, uid in enumerate(ids)] + [(0x530 + i * 16, uid) for i, uid in enumerate(ids)]
            g.put(units, at(0x1A10, (0x17E8, len(ids) if count is None else count), *rows))
        people = {uid: 0x75000000 - uid * 0x600 for uid in (3, 4, 5, 6)}
        for uid in (*people, 9):
            g.put(entry + uid * 0x100, at(0x78, (0x70, people.get(uid, 0x76000000))))
        for uid, obj in people.items():
            g.put(obj, at(0x58, (8, uid), (0x50, vt)))
        g.put(scene, at(0xB8, (idm.TABLE_OFS, T), (0xB0, units)))
        fill(people)
        lst = unitlist.UnitList(idm.Chain(g.read, BASE), vt)
        self.assertEqual(lst.read(), sorted(obj + 0x50 for obj in people.values()))
        fill([4, 5, 6])
        self.assertEqual(len(lst.read()), 3)                               # who left is gone at once
        fill([4, 5, 6, 9])
        self.assertEqual(len(lst.read()), 3)                               # one that is just being made waits for the next pass
        fill(people, 301)
        self.assertIsNone(lst.read())                                      # more than the game ever holds: not the list
        g.put(people[3], at(0x58, (8, 77), (0x50, vt)))
        g.put(people[4], at(0x58, (8, 4), (0x50, vt + 8)))
        g.put(people[5], bytes(0x58))
        self.assertIsNone(unitlist.UnitList(lst.chain, vt).read())         # other ids, another class, nothing there
        for uid, obj in people.items():
            g.put(obj, at(0x58, (8, uid), (0x50, vt)))
        fill(people)
        lst.read()
        lst.distrust()
        self.assertIsNone(lst.read())
        g.set_level(False)
        self.assertEqual(lst.read(), [])                                   # no level: nobody, and the next level starts anew
        g.set_level(True)
        self.assertEqual(len(lst.read()), 4)
        self.assertEqual(unitlist.camera_address(lst.chain, idm.ROOT_RVA), 0)
        root = bytearray(g.mem[G])
        struct.pack_into("<Q", root, 0, cam)
        g.put(G, root)
        g.put(cam, at(0x3DC0, (0x3DB8, cam + 0x4000)))
        g.put(cam + 0x4000, at(0x488, (0x480, cam + 0x5000)))
        self.assertEqual(unitlist.camera_address(lst.chain, idm.ROOT_RVA), cam + 0x5950)

    def test_a_level_without_units_names_people_by_the_actor_table_and_says_who_leads_the_player(self):
        g = FakeGame()
        r = reader_for(g, names=table())
        player, others = r.people()
        self.assertEqual((player[0], player[1][0], len(others)), (-11, WALL[10][4], len(WALL) - 1))
        self.assertTrue(all(key < 0 for key, _reading in others))                 # never taken for the address of a unit
        me = ACTOR_AT + 10 * 0xCE0
        self.assertIs(r.chain.led(), False)
        g.poke(me + idm.A_LED, "<I", 0x31100)
        self.assertIs(r.chain.led(), True)
        g.poke(me + idm.A_LED, "<I", 0x30100)
        g.poke(me + idm.A_ACTIVE, "<f", 0.0)
        self.assertEqual((r.chain.led(True), r.chain.led()), (True, False))        # the tips card, and a camera close to the player
        g.poke(me + idm.A_ACTIVE, "<f", 1.0)
        g.put(BASE + idm.FILM_RVA, struct.pack("<Q", 0x15000000))
        g.put(0x15000000, struct.pack("<Q", BASE))
        self.assertIs(r.chain.led(), True)                                         # a film plays
        g.put(BASE + idm.FILM_RVA, struct.pack("<Q", 0))
        self.assertIs(r.chain.led(), False)
        g.poke(ACTOR_AT + 4 * 0xCE0 + idm.A_ACTIVE, "<f", 0.0)
        self.assertEqual(len(r.people()[1]), len(others) - 1)                      # one who only waits for the scene
        g.set_level(False)
        self.assertEqual((r.people(), r.chain.led()), ((None, []), None))          # the people of a finished level are nobody

    def test_a_short_gap_keeps_the_names_and_a_stale_slot_does_not(self):
        now = [100.0]
        g = FakeGame()
        r = reader_for(g, clock=lambda: now[0], hold_s=3.0)
        self.assertEqual(len(r.read(g.unit_list())), 6)
        g.set_level(False)
        now[0] += 2.0
        held = r.read(g.unit_list())
        self.assertEqual(len(held), 6)                               # a load for 2 seconds: the names stay
        self.assertEqual(r.status["identified"], 6)
        now[0] += 2.0
        self.assertEqual(r.read(g.unit_list()), {})                  # 4 seconds: gone
        g.set_level(True)
        self.assertEqual(len(r.read(g.unit_list())), 6)
        # a unit whose actor moved away is never held, whatever the table does
        moved = [(g.units[2], (99999.0, 0.0, 0.0), False)]
        self.assertEqual(r.read(moved), {})
        g.set_level(False)
        now[0] += 1.0
        self.assertEqual(r.read(moved), {})
        # a unit that left the pool is forgotten
        r.read(g.unit_list())
        r.read([])
        self.assertEqual(r.last, {})

    def test_a_slot_field_that_points_elsewhere_is_matched_by_position(self):
        # L33 (field mission 1028): Krista's unit said slot 18 (Jean, 40 m away), her actor sat in slot 22 at 0 cm
        people = {18: (11, 5, 6, 0, (25669.0, 10013.0, 24131.0)), 22: (17, 5, 9, 0, (21725.0, 10050.0, 22483.0)),
                  21: (19, 5, 11, 0, (21736.0, 10050.0, 22565.0))}
        g = FakeGame(people)
        krista = g.add_unit(40, 18, (21725.0, 10050.0, 22483.0))
        ymir = g.add_unit(41, 99, (21736.0, 10050.0, 22565.0))          # an empty slot
        r = reader_for(g)
        out = r.read([(krista, (21725.0, 10050.0, 22483.0), False), (ymir, (21736.0, 10050.0, 22565.0), False)])
        self.assertEqual(out[krista]["name"], "Historia")
        self.assertEqual(out[krista]["slot"], 22)
        self.assertTrue(out[krista]["by_position"])
        self.assertEqual(out[ymir]["name"], "Ymir")
        self.assertEqual(r.status["by_position"], 2)
        self.assertEqual(r.status["rejected"], {})

    def test_two_actors_on_one_spot_name_nobody(self):
        people = {18: (11, 5, 6, 0, (25669.0, 10013.0, 24131.0)), 22: (17, 5, 9, 0, (1000.0, 0.0, 1000.0)),
                  23: (19, 5, 11, 0, (1010.0, 0.0, 1005.0))}
        g = FakeGame(people)
        unit = g.add_unit(40, 18, (1000.0, 0.0, 1000.0))
        r = reader_for(g)
        self.assertEqual(r.read([(unit, (1000.0, 0.0, 1000.0), False)]), {})
        self.assertEqual(r.status["rejected"], {"actor far from the unit": 1})

    def test_the_reader_has_no_way_to_write(self):
        self.assertFalse(any(n in dir(idm.Chain) for n in ("write", "poke", "write_memory")))
        with open(os.path.join(HERE, "identity.py"), encoding="utf-8") as f:
            self.assertNotIn("WriteProcessMemory", f.read())


# ---------------------------------------------------------------- Game State naming
class NamingTests(unittest.TestCase):
    """The order of naming: manual, the game, the task. A picture names nobody any more."""

    def setUp(self):
        self.saved = dict(ag.game_ids)
        ag.game_ids.update(reader=None, by_unit={}, status={"on": True, "why": None, "units": 0, "identified": 0}, logged=None)
        ag.manual.clear()
        with ag.lock:
            self.saved_s = {k: ag.S.get(k) for k in ("characters", "player", "save", "game", "screen")}

    def tearDown(self):
        ag.game_ids.clear()
        ag.game_ids.update(self.saved)
        ag.manual.clear()
        with ag.lock:
            ag.S.update(self.saved_s)

    def ident(self, nid, slot=0):
        d = table().describe(nid)
        return {"slot": slot, "name_id": nid, "kind": d["kind"], "name": d["name"], "cast": d["cast"], "label": d["label"],
                "voice_id": None, "match_cm": 0.0, "player": d["kind"] == "player"}

    def give(self, addr, nid):
        ag.game_ids["by_unit"][addr] = self.ident(nid)

    def test_manual_beats_the_game_and_an_empty_manual_name_clears_it(self):
        self.give(0x10, 32)
        ag.manual[0x10] = "Christa"
        self.assertEqual(ag.name_info(0x10), ("Christa", "manual"))
        ag.manual[0x10] = ""
        self.assertEqual(ag.name_info(0x10), (None, None))

    def chars_state(self, units, save=None):
        chars = []
        for addr, dist in units:
            chars.append({"unit": hex(addr), "name": None, "dist_m": dist, "dy_m": 0.0, "bearing_deg": 0.0, "bearing_facing_deg": 0.0,
                          "bearing_camera_deg": 0.0, "rel": [dist, 0.0], "pos": [dist, 0.0, 0.0], "facing_deg": 0.0})
        with ag.lock:
            ag.S.update(game=True, characters=chars, player={"pos": [0.0, 0.0, 0.0], "facing_deg": 0.0}, save=save)

    @aot3_testguard.here
    def test_state_says_where_each_name_came_from(self):
        self.give(0x10, 2)
        self.give(0x20, 85)
        self.give(0x30, 180)
        ag.manual[0x40] = "Christa"
        ag.game_ids["by_unit"][0x10]["voice_id"] = 2
        self.chars_state([(0x10, 2.0), (0x20, 3.0), (0x30, 4.0), (0x40, 5.0), (0x50, 6.0)])
        s = ag.snapshot()
        by = {c["unit"]: c for c in s["characters"]}
        self.assertEqual((by["0x10"]["name"], by["0x10"]["id_source"], by["0x10"]["name_id"], by["0x10"]["cast"]), ("Armin", "game", 2, "Armin"))
        self.assertEqual((by["0x10"]["game_label"], by["0x10"]["game_kind"], by["0x10"]["voice_id"]), ("Armin", "cast", 2))
        self.assertEqual((by["0x20"]["name"], by["0x20"]["id_source"], by["0x20"]["game_kind"], by["0x20"]["cast"]),
                         ("Garrison Soldier", "game", "generic", None))
        self.assertTrue(by["0x20"]["person"])
        self.assertEqual((by["0x30"]["name"], by["0x30"]["person"], by["0x30"]["id_source"]), ("Beast Titan", False, "game"))
        self.assertEqual((by["0x40"]["name"], by["0x40"]["id_source"], by["0x40"]["manual"]), ("Christa", "manual", True))
        self.assertEqual((by["0x50"]["name"], by["0x50"]["id_source"], by["0x50"]["name_id"]), (None, None, None))
        self.assertEqual(s["identity"]["on"], True)
        json.dumps(s)

    @aot3_testguard.here
    def test_the_task_does_not_take_a_name_from_a_unit_the_game_named(self):
        save = {"mission_id": 2030, "play_time_s": 1.0, "hours": 12.0, "marker_cm": [100.0, 0.0, 200.0]}
        chars = [{"unit": "0x9", "dist_m": 2.0, "pos": [1.0, 0.0, 2.0], "name": None, "person": None, "id_source": None, "manual": False},
                 {"unit": "0xa", "dist_m": 9.0, "pos": [30.0, 0.0, 30.0], "name": "Pixis", "person": True, "id_source": "game", "manual": False},
                 {"unit": "0xb", "dist_m": 9.0, "pos": [40.0, 0.0, 40.0], "name": "Pixis", "person": True, "id_source": "guess", "manual": False}]
        f = ag.save_fields(save, chars)
        self.assertEqual(f["objective_target"]["name"], "Pixis")
        self.assertEqual(chars[1]["name"], "Pixis")                 # the game's Pixis stays where the game put him
        self.assertIsNone(chars[2]["name"])                         # a picture's second Pixis goes

    @aot3_testguard.here
    def test_f6_targets_the_game_named_person(self):
        self.give(0x10, 85)
        self.give(0x20, 9)
        self.chars_state([(0x10, 6.0), (0x20, 3.0)])
        s = ag.snapshot()
        t = ag.pick_target(s)
        self.assertEqual((t["unit"], t["name"], t["id_source"], t["cast"]), ("0x20", "Historia", "game", "Historia"))
        self.assertEqual(gsdev.find_named(s, "Historia")["unit"], "0x20")


# ---------------------------------------------------------------- the memory pass
class PassTests(unittest.TestCase):
    def setUp(self):
        self.saved = dict(ag.game_ids)
        ag.game_ids.update(reader=None, by_unit={}, logged=None, status={"on": False, "why": None, "units": 0, "identified": 0})
        ag.game_ids.pop("logged_at", None)
        self.errors = len(ag.S["errors"])

    def tearDown(self):
        ag.game_ids.clear()
        ag.game_ids.update(self.saved)

    def split(self, g):
        import numpy as np
        me, others = None, []
        for s, (kind, voice, name, v2, pos) in g.people.items():
            r = (np.array(pos, dtype=float), (1.0, 0.0), s == 10)
            if s == 10:
                me, me_addr = r, g.units[s]
            else:
                others.append((g.units[s], r))
        return me_addr, me, others

    @aot3_testguard.here
    def test_the_pass_stores_the_names_the_status_and_one_log_line(self):
        g = FakeGame()
        reader = reader_for(g)
        me_addr, me, others = self.split(g)
        ag.identity_pass(reader, me_addr, me, others, now=1000.0)
        self.assertEqual(ag.game_ids["by_unit"][g.units[3]]["name"], "Pixis")
        self.assertEqual(ag.name_of(g.units[4]), "Garrison Soldier")
        st = ag.game_ids["status"]
        self.assertEqual((st["on"], st["identified"], st["units"], st["player_confirmed"]), (True, 6, 6, True))
        ag.identity_pass(reader, me_addr, me, others, now=1001.0)
        ag.identity_pass(reader, me_addr, me, others, now=1010.0)           # the same answer is not logged again
        with open(ag.LOG, encoding="utf-8") as f:
            lines = [l for l in f.read().splitlines() if "identity: 6 of 6" in l]
        self.assertEqual(len(lines), 1)

    def test_a_pass_that_fails_leaves_the_units_unnamed_by_the_game(self):
        class Boom:
            status = {}

            def read(self, units):
                raise RuntimeError("boom")
        ag.game_ids["by_unit"] = {0x1: {"name": "Eren"}}
        ag.identity_pass(Boom(), None, None, [])
        self.assertEqual(ag.game_ids["by_unit"], {})
        self.assertTrue(ag.S["errors"][-1].startswith("identity: boom"))

    def test_with_the_feature_off_nothing_is_read_and_the_status_says_why(self):
        class Rep:
            def has(self, f):
                return False

            def why_off(self, f):
                return "identity.actor: byte 3 is 0xee, expected 0x8b"
        h = object()
        with mock.patch.object(ag.aot_mem, "_exe_base", lambda h: BASE):
            self.assertIsNone(ag.make_identity_reader(h, Rep(), True))
            self.assertEqual(ag.game_ids["status"]["on"], False)
            self.assertIn("identity.actor", ag.game_ids["status"]["why"])
            self.assertEqual(ag.game_ids["by_unit"], {})
            self.assertIsNone(ag.make_identity_reader(h, Rep(), False))               # no unit pool: nothing to name
            self.assertIn("unit pool", ag.game_ids["status"]["why"])
            class On(Rep):
                live = None

                def has(self, f):
                    return True
            self.assertIsInstance(ag.make_identity_reader(h, On(), True), idm.IdentityReader)
            self.assertTrue(ag.game_ids["status"]["on"])
        # names come from the old sources then: a manual name, the task and pictures
        ag.game_ids["by_unit"] = {}
        self.assertEqual(ag.name_info(0x10), (None, None))


# ---------------------------------------------------------------- the sex of a generic person


def kinds():
    return idm.KindTable.load()


class KindGenderTests(unittest.TestCase):
    """The actor's kind id (+0x44) is the record number of the game's character kind table (data0 entry 164). The record's body type
    and voice pattern say male or female. The wall kinds 204 and 205 are the man and the woman Garrison Soldier."""

    def test_a_missing_or_damaged_file_means_unknown_never_a_guess(self):
        for doc in (None, {}, [], {"male": "x", "female": [True, -1, 99999, "a", 3.5]}):
            k = idm.KindTable(doc)
            self.assertFalse(k.ok)
            self.assertIsNone(k.gender(204))
        self.assertFalse(idm.KindTable.load(os.path.join(HERE, "nope.json")).ok)

    LATER_WOMEN = {"Yelena": (68, 54), "Pieck": (59, 45), "Gabi": (60, 46), "Nanaba": (46, 35), "Nifa": (50, 38), "Kiyomi": (71, 57),
                   "Hitch": (39, 29), "Mina": (27, 17), "Caven": (54, 41)}      # persona name: (kind id, name id), kind ids from the voice index of the game
    LATER_MEN = {"Zeke": (52, 39), "Porco": (58, 44), "Kenny": (53, 40), "Moblit": (33, 23), "Oluo": (29, 19), "Gelgar": (47, 36), "Eld": (32, 22),
                 "Gunther": (31, 21), "Ian": (34, 24), "Mitabi": (36, 26), "Zackly": (45, 34), "Thomas": (26, 16), "Marlowe": (38, 28),
                 "Floch": (55, 42), "Onyankopon": (69, 55), "Magath": (63, 49), "Niccolo": (70, 56), "Falco": (61, 47)}
