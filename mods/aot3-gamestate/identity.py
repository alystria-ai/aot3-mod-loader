"""AOT3 Game State: who is this unit? The game's own answer, read only from outside the process.

Found in J12 (analysis\\character-identity.md, prototype\\re\\unit_identity.py) from the game's talk code, the function at rva 0x3403610
that returns the actor of a speaker slot:

    G     = [exe + 0x3F67588]                     the save root pointer (the same global savestate.py reads)
    n     = [G + 0x16628], arr = [G + 0x16638]    a stack of 16 byte entries, the game uses the last one
    e     = arr + (n - 1) * 16                    byte [e + 9] must be non zero (else no level is loaded)
    r     = [[[e] + 0x10]]
    T     = [r + 0x80]                            the actor table
    actor = [T + 0x590 + slot * 8]                slot 0 to 699 (the game checks 0x2bc), 0 = empty
    unit pool record (vtable 0x3cbea98) +0x3e8    i32 = the actor slot of that unit
    actor +0x4c u16 = name id, an index into the game's first name text table (Eren 0, Mikasa 1, Pixis 32, Garrison Soldier 85,
                      the player 146). +0x46 u16 = voice and bond index, valid only for the cast. +0x60 = position in cm.
    actor +0x44 u16 = kind id, the record number in the game's character kind table (data0 entry 164, 36 byte records). The kind
                      record says male or female (body type and voice pattern, see kind_genders.json and
                      prototype\\re\\missions\\build_kind_genders.py): Garrison Soldier is kind 204 (man) or 205 (woman). Nothing new is
                      read from the game for it, +0x44 is in the bytes the reader already takes.

Rules: nothing is written to the game, a reading is accepted only when the actor stands within MATCH_CM of the unit (a stale slot
during a load fails that), and the whole thing runs only when the patch spot check (exeguard.py, feature "identity", site
identity.actor of exe_sites.py) says the code is the code the chain was found in. The offsets of the actor record itself have no
code site of their own, they rest on the PE build check and on the position match.

What a name id means (NameTable.describe):
  cast     one of the 50 persona names of AI Companions (pinned in CAST below, the labels come from the game's table: Krista and
           Historia are the one person Historia, the English table spells Hange "Hans" and Porco "Galliard")
  named    a person with a proper name and no persona file (Lyra, Clara, Samuel): the game's label is the name
  generic  a kind of person (Garrison Soldier, Scout, MP, Spyglass Boy): the label is the kind, never a cast name
  titan    a Titan form (Colossus Titan, Eren as a Titan): not a person
  special  a group or one story figure (Squad Levi, [Everyone], Girl who Sasha Saved): no name, it would only point at a persona by accident
  player   the player character (hero_firstname)
  unknown  a name id the table has no text for: no name, the unit keeps whatever else names it

Gender: the identity of a generic or unknown person carries "gender" ("male", "female" or None) from the kind id of
its actor through KindTable. It is given only for these kinds of person: the standard body type 0 also dresses Hange and Yelena, so
the first 22 cast and the player leave the sex to their persona or to the creator. The later cast (LATER_CAST) carries it too, from the
kind table with KIND_OVERRIDES applied (Yelena's kind says male, she is a woman).
"""
import json
import os
import struct
import time

import savestate

HERE = os.path.dirname(os.path.abspath(__file__))
NAMES_FILE = os.path.join(HERE, "name_ids.json")
GENDERS_FILE = os.path.join(HERE, "kind_genders.json")

ROOT_RVA = savestate.ROOT_PTR_RVA        # 0x3F67588
FILM_RVA = 0x3F5DCD8                     # pointer to the film that plays in the level, null without one (29 Dec 2026)
STACK_COUNT, STACK_ARRAY = 0x16628, 0x16638
STACK_MAX = 64
TABLE_OFS = 0x80                         # [r + 0x80] = actor table T
SLOTS_OFS, SLOTS = 0x590, 700            # T + 0x590 + slot * 8, the game checks slot < 0x2bc
UNIT_SLOT_OFS = 0x3E8                    # unit pool record: i32 actor slot
A_KIND, A_VOICE, A_NAME, A_VOICE2 = 0x44, 0x46, 0x4C, 0x4E
A_POS = 0x60
A_FACING = 0x70                          # f32 x, y, z of a unit vector, where the person looks
A_ACTIVE = 0xD4                          # f32, how much of the person shows: 1.0, less while the camera is close to them, 0 while they only wait for the scene
A_LED, LED = 0x94, 0x1000                # u32, this bit while the game leads the person through a film of the opening (29 Dec 2026)
A_HP = 0xC4                              # i32 the full health, i32 the health now
A_SQUAD = 0x5E                           # u8, the soldier's row in the squad roster of the save, 0xff for everybody else
SCOUT_ID = 83                            # the name id of every soldier of the squad
SQUAD, SQUAD_ROW, SQUAD_ROWS = 0x90220, 0x30, 100      # the roster in the save root: u16 first name at +0x1a, u16 surname at +0x1c
ACTOR_READ = 0x80                        # bytes read per actor
ACTOR_AHEAD = 0xD8                       # up to the active mark a Titan is asked for (memstate.TITAN_ACTIVE_OFF)
PLAYER_NAME_ID = 146                     # "{{hero_firstname:0}}"
MATCH_CM = 150.0                         # the slot is the link, this only refuses a stale slot (idle characters drift 10+ cm between copies)
POS_MATCH_CM = 30.0                      # a unit whose slot misses is matched to the one actor this close to it (L33: the right actor sat at 0 cm)
NEAR_CM = 1000.0                         # another game version: actors this close are read once more together with the unit
GENDER_FOR_KINDS = ("generic", "unknown", "named")  # made up names need the sex, and so does the voice of a named person with no persona file (Lyra, Clara)
HOLD_S = 3.0                             # the actor table unreadable for a moment (a load) keeps the last names this long

# name id -> persona file name of AI Companions (mods\aot3-ai-companions\characters), the first 22 cast and the 28 later cast. The ids
# are the first name table's record numbers; the test compares the labels with the persona names and aliases. Krista (9) is Historia
# before the story says so.
FIRST_CAST = {
    0: "Eren", 1: "Mikasa", 2: "Armin", 3: "Reiner", 4: "Bertolt", 5: "Annie", 6: "Jean", 7: "Connie", 8: "Sasha",
    9: "Historia", 10: "Historia", 11: "Ymir", 12: "Levi", 71: "Levi", 13: "Hange", 14: "Erwin", 15: "Marco", 18: "Mike",
    20: "Petra", 25: "Rico", 30: "Hannes", 31: "Keith", 32: "Pixis", 33: "Kitz",
}
# the 28 later cast personas (agent-reports\later-cast.md), checked against name_ids.json: the label of each id is the
# persona name (Galliard is Porco's family name, see LABEL_ALIASES). Pinned so the brain gets a cast identity with its age and romance
# rules, never a bare "named" person (a named unit is protected and its romance stays closed).
LATER_CAST = {
    16: "Thomas", 17: "Mina", 19: "Oluo", 21: "Gunther", 22: "Eld", 23: "Moblit", 24: "Ian", 26: "Mitabi", 28: "Marlowe", 29: "Hitch",
    34: "Zackly", 35: "Nanaba", 36: "Gelgar", 38: "Nifa", 39: "Zeke", 40: "Kenny", 41: "Caven", 42: "Floch",
    44: "Porco", 45: "Pieck", 46: "Gabi", 47: "Falco", 49: "Magath", 54: "Yelena", 55: "Onyankopon", 56: "Niccolo", 57: "Kiyomi", 61: "Kamil",
}
CAST = {**FIRST_CAST, **LATER_CAST}
# the game's English label of a cast id when it is not the persona name (the table says "Hans" for Hange, "Krista" for Historia,
# "Galliard" for Porco)
LABEL_ALIASES = {"Hans": "Hange", "Krista": "Historia", "Galliard": "Porco"}
# kind ids whose record says the wrong sex (kind_genders.json is made from the body type and voice pattern, which cannot tell):
# kind 68 is Yelena, a woman dressed in the standard body 0 with no female voice pattern. The game's own voice and her persona say female.
# Kind 102 is Kamil: body 9 (the creator body, which the table cannot read a sex from, voice pattern 86 is in no range). His persona
# says male (L37 live round: gender null in /state).
KIND_OVERRIDES = {68: "female", 102: "male"}


def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


class NameTable:
    """name id -> what the game calls it, from name_ids.json (build_name_ids.py makes it from the game's own text table).
    A missing or damaged file leaves only the pinned cast: the generic and named labels are then unknown, never guessed."""

    def __init__(self, doc=None):
        doc = doc if isinstance(doc, dict) else {}
        raw = doc.get("labels") if isinstance(doc.get("labels"), dict) else {}
        self.labels = {}
        for k, v in raw.items():
            try:
                if isinstance(v, str) and v.strip():
                    self.labels[int(k)] = " ".join(v.split())
            except (TypeError, ValueError):
                continue
        self.named = {int(i) for i in doc.get("named") or [] if isinstance(i, int)}
        self.titans = {int(i) for i in doc.get("titans") or [] if isinstance(i, int)}
        self.special = {int(i) for i in doc.get("special") or [] if isinstance(i, int)}
        self.squad = [doc.get(k) if isinstance(doc.get(k), list) else [] for k in ("squad_first", "squad_last")]
        self.ok = bool(self.labels)
        self.source = "stock"       # "stock" (name_ids.json) or where the labels were read from instead (with_labels)

    @classmethod
    def load(cls, path=NAMES_FILE):
        try:
            with open(path, encoding="utf-8") as f:
                return cls(json.load(f))
        except (OSError, ValueError):
            return cls({})

    def with_labels(self, labels, source):
        """The same table with other labels: the names a file mod put in the game's first name table (namelayer.read_names), which
        decide what the game shows. Which ids are named, Titans or special stays the stock table's (the positions are the same), and the
        pinned cast stays the cast: a renamed cast member keeps the persona and shows the new text as the label."""
        out = NameTable.__new__(NameTable)
        out.labels = {int(k): v for k, v in labels.items() if isinstance(v, str) and v.strip()}
        out.named, out.titans, out.special = set(self.named), set(self.titans), set(self.special)
        out.ok, out.squad = bool(out.labels), self.squad
        out.source = source
        return out

    def describe(self, nid):
        """{"kind", "name", "cast", "label"} for a name id. name is None for kinds that give no name (player, unknown)."""
        label = self.labels.get(nid)
        cast = CAST.get(nid)
        if cast:
            return {"kind": "cast", "name": cast, "cast": cast, "label": label or cast}
        if nid == PLAYER_NAME_ID:
            return {"kind": "player", "name": None, "cast": None, "label": label or "player"}
        if not label:
            return {"kind": "unknown", "name": None, "cast": None, "label": None}
        if nid in self.special:
            return {"kind": "special", "name": None, "cast": None, "label": label}
        if nid in self.titans:
            name = label if "titan" in label.lower() else label + " Titan"
            return {"kind": "titan", "name": name, "cast": None, "label": label}
        if nid in self.named:
            return {"kind": "named", "name": label, "cast": None, "label": label}
        return {"kind": "generic", "name": label, "cast": None, "label": label}


class KindTable:
    """kind id (actor +0x44) -> "male" or "female", from kind_genders.json (build_kind_genders.py makes it from the game's own
    character kind table). A missing or damaged file means every gender is unknown, never guessed."""

    def __init__(self, doc=None):
        doc = doc if isinstance(doc, dict) else {}
        self.by = {}
        for key, g in (("male", "male"), ("female", "female")):
            for k in doc.get(key) or []:
                if isinstance(k, int) and not isinstance(k, bool) and 0 <= k < 0xFFFF:
                    self.by[k] = g
        self.ok = bool(self.by)
        if self.ok:
            self.by.update(KIND_OVERRIDES)      # a damaged or missing file stays empty: nothing is guessed

    @classmethod
    def load(cls, path=GENDERS_FILE):
        try:
            with open(path, encoding="utf-8") as f:
                return cls(json.load(f))
        except (OSError, ValueError):
            return cls({})

    def gender(self, kind_id):
        return self.by.get(kind_id)


class Chain:
    """Walks the actor table through read(addr, size) -> bytes or None. Only reads."""

    def __init__(self, read, exe_base, ahead=None):
        self.read = read
        self.ahead = ahead       # told the actors that are read next, so they can be read in one go (memscan.read_ahead), or None
        self.base = exe_base
        self.player = None       # (table, slot, record) of the player as led() found it last

    def q(self, a):
        b = self.read(a, 8) if a else None
        return struct.unpack("<Q", b)[0] if b and len(b) == 8 else 0

    def scene(self):
        """Address of the scene of the level that runs. None when the game says that no level is loaded (title, loading), 0 when the chain
        does not hold."""
        raw = self.read(self.base + ROOT_RVA, 8)
        if not raw or len(raw) < 8:
            return 0
        g = struct.unpack("<Q", raw)[0]
        if not g:
            return None
        head = self.read(g + STACK_COUNT, 8)
        arr = self.q(g + STACK_ARRAY)
        if not head or len(head) < 8:
            return 0
        n = struct.unpack("<Q", head)[0]
        if n == 0:
            return None
        if not arr or n > STACK_MAX:
            return 0
        e = arr + (n - 1) * 16
        flag = self.read(e + 9, 1)
        if not flag or len(flag) != 1:
            return 0
        if flag[0] == 0:
            return None
        p = self.q(e)
        return self.q(self.q(p + 0x10)) if p else 0

    def table(self):
        """Address of the actor table T, or 0 when the game is not in a level (title, loading) or the chain does not hold."""
        r = self.scene()
        return self.q(r + TABLE_OFS) if r else 0

    def slots(self, table):
        """The 700 actor pointers of the table, or None."""
        raw = self.read(table + SLOTS_OFS, SLOTS * 8)
        if not raw or len(raw) < SLOTS * 8:
            return None
        slots = struct.unpack("<%dQ" % SLOTS, raw[:SLOTS * 8])
        if self.ahead:
            self.ahead([(p, ACTOR_AHEAD) for p in slots if p])
        return slots

    def actor(self, addr):
        """{"name_id", "voice_id", "kind_id", "voice2_id", "pos"} of the actor record at addr, or None."""
        b = self.read(addr, ACTOR_READ) if addr else None
        if not b or len(b) < ACTOR_READ:
            return None
        kind, voice, _a, _b, name_id, voice2 = struct.unpack_from("<6H", b, A_KIND)
        return {"name_id": name_id, "voice_id": voice, "kind_id": kind, "voice2_id": voice2, "pos": struct.unpack_from("<3f", b, A_POS), "squad": b[A_SQUAD]}

    def health(self, slot):
        """How much of the full health the actor in a slot has, 0 to 1, or None."""
        table = self.table()
        b = self.read(self.q(table + SLOTS_OFS + slot * 8) + A_HP, 8) if table else None
        full, now = struct.unpack("<2i", b) if b and len(b) == 8 else (0, 0)
        return round(now / full, 2) if 0 < full <= 100000 and 0 <= now <= full else None

    def squad_ids(self, row):
        """(first name, surname) of a soldier in the squad roster, as positions in the game's two name tables, or None."""
        g = self.q(self.base + ROOT_RVA)
        b = self.read(g + SQUAD + row * SQUAD_ROW + 0x1A, 4) if g and row < SQUAD_ROWS else None
        return struct.unpack("<2H", b) if b and len(b) == 4 else None

    def player_at(self):
        """Where the player stands by the actor table (cm), or None when the table does not hold exactly one entry of the player."""
        table = self.table()
        slots = self.slots(table) if table else None
        found = [a["pos"] for a in (self.actor(p) for p in slots or () if p) if a and a["name_id"] == PLAYER_NAME_ID]
        return found[0] if len(found) == 1 else None

    def led(self, after_load=False):
        """True while the game itself leads the player: a film plays, the player's record is marked, or after a load the player does not
        show yet (the tips card). False in play, None when the actor table or the player in it cannot be read."""
        table = self.table()
        if not table:
            return None
        if not self.player or self.player[0] != table or self.q(table + SLOTS_OFS + self.player[1] * 8) != self.player[2] or not self.is_player(self.player[2]):
            found = [(table, i, p) for i, p in enumerate(self.slots(table) or ()) if p and self.is_player(p)]
            self.player = found[0] if len(found) == 1 else None
        b = self.read(self.player[2], ACTOR_AHEAD) if self.player else None
        if not b or len(b) < ACTOR_AHEAD:
            return None
        return bool(struct.unpack_from("<I", b, A_LED)[0] & LED or after_load and struct.unpack_from("<f", b, A_ACTIVE)[0] == 0.0 or self.q(self.q(self.base + FILM_RVA)))

    def is_player(self, addr):
        act = self.actor(addr)
        return bool(act) and act["name_id"] == PLAYER_NAME_ID

    def present(self, addr):
        """((x, y, z) in cm, (x, z) of the way they look) of an actor that is in the scene, else None."""
        b = self.read(addr, ACTOR_AHEAD) if addr else None
        if not b or len(b) < ACTOR_AHEAD or struct.unpack_from("<f", b, A_ACTIVE)[0] <= 0.0:
            return None
        fx, _fy, fz = struct.unpack_from("<3f", b, A_FACING)
        return struct.unpack_from("<3f", b, A_POS), (fx, fz)

    def unit_slot(self, unit_addr):
        b = self.read(unit_addr + UNIT_SLOT_OFS, 4)
        return struct.unpack("<i", b)[0] if b and len(b) == 4 else None


def far_cm(a, b):
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


class IdentityReader:
    """The game's identity of the units of the pool, one call per tick. read(units) takes [(unit address, position in cm)] (a third
    item True marks the player unit, whose identity must say "player") and gives {unit address: identity} for the units whose actor was found and stands within MATCH_CM of the unit. An identity is
    {"slot", "name_id", "kind", "name", "cast", "label", "voice_id", "kind_id", "voice2_id", "gender", "match_cm", "player"}: "name" is what
    Game State shows (None for the player, for a Titan-less unknown id and so on), "voice_id" is set for the cast only, "gender" for a
    generic, unknown or named person and for the later cast only (see the top of this file), "kind_id" and "voice2_id" are the raw actor numbers for diagnosis.
    `status` is what /state tells: how many units were identified, why the others were not, the ids the table has no text for."""

    def __init__(self, read, exe_base, names=None, clock=time.monotonic, hold_s=HOLD_S, kinds=None, live=None, ahead=None):
        self.chain = Chain(read, exe_base, ahead)
        self.names = names if names is not None else NameTable.load()
        self.kinds = kinds if kinds is not None else KindTable.load()
        self.clock, self.hold_s = clock, hold_s
        self.live = live          # liveproof.UnitProof in a game version the mods were not made for, None in the known one
        self.last = {}            # unit address -> (identity, time it was read)
        self.table_ids = {}       # key -> identity, the last people()
        self.unknown_ids = set()  # name ids seen that the table has no label for
        self.status = {"table": None, "level": False, "units": 0, "identified": 0, "rejected": {}, "names_in_table": len(self.names.labels), "names_from": getattr(self.names, "source", "stock"),
                       "kinds_in_table": len(self.kinds.by), "player_confirmed": None}

    def read(self, units):
        now = self.clock()
        out, rejected, me = {}, {}, None
        table = self.chain.table()
        slots = self.chain.slots(table) if table else None
        by_pos = None                 # [(slot, actor)] of the whole table, read once per tick only when a unit's own slot misses
        by_pos_hits = 0
        self.all_actors = None        # the same for unproven()
        for unit in units:
            addr, pos = unit[0], unit[1]
            ident, why = None, None
            if slots is None:
                why = "no level" if not table else "table unreadable"
            elif self.live is not None:
                ident, why = self.unproven(addr, pos, slots)
                by_pos_hits += bool(ident and ident.get("by_position"))
            else:
                slot = self.chain.unit_slot(addr)
                if slot is None:
                    why = "unit unreadable"
                elif not 0 <= slot < SLOTS:
                    why = "slot out of range"
                elif not slots[slot]:
                    why = "empty slot"
                else:
                    act = self.chain.actor(slots[slot])
                    if act is None:
                        why = "actor unreadable"
                    elif far_cm(act["pos"], pos) > MATCH_CM:
                        why = "actor far from the unit"
                    else:
                        ident = self.identity(slot, act, far_cm(act["pos"], pos))
                if ident is None and why in ("slot out of range", "empty slot", "actor far from the unit"):
                    # L33 (field mission 1028): the unit's slot field pointed 4 to 17 slots off, at actors 40 to 90 m away,
                    # while the unit's own actor sat elsewhere in the table at exactly its position (0 cm). Find it by position: the
                    # one actor within POS_MATCH_CM, and only when no second actor is that close (two people never share a spot).
                    if by_pos is None:
                        by_pos = [(i, a) for i, a in ((i, self.chain.actor(p)) for i, p in enumerate(slots) if p) if a is not None]
                    near = sorted((far_cm(a["pos"], pos), i, a) for i, a in by_pos if far_cm(a["pos"], pos) <= POS_MATCH_CM)
                    if len(near) == 1:
                        ident = self.identity(near[0][1], near[0][2], near[0][0])
                        ident["by_position"] = True
                        why = None
                        by_pos_hits += 1
            if ident is None and why in ("no level", "table unreadable"):
                held = self.last.get(addr)
                if held and now - held[1] <= self.hold_s:
                    ident = held[0]          # a load: keep what the game said a moment ago
            if ident is not None:
                out[addr] = ident
                if why is None:
                    self.last[addr] = (ident, now)
            else:
                rejected[why] = rejected.get(why, 0) + 1
                if why not in ("no level", "table unreadable"):
                    self.last.pop(addr, None)        # a stale slot or an empty one: nothing is held for this unit
            if len(unit) > 2 and unit[2]:
                me = addr
        if slots is not None and self.live is None:
            by_pos = self.one_unit_per_slot(units, out, slots, by_pos, rejected)
        for addr in [a for a in self.last if a not in {u[0] for u in units}]:
            del self.last[addr]
        self.status.update(table=hex(table) if table else None, level=bool(table), units=len(units), identified=len(out), by_position=by_pos_hits,
                           rejected=rejected, unknown_ids=sorted(self.unknown_ids)[:20],
                           player_confirmed=(out[me]["player"] if me in out else None),
                           player_hp=self.chain.health(out[me]["slot"]) if self.live is None and me in out and out[me]["player"] else None)
        return out

    def people(self):
        """Who is in the scene by the actor table alone, for a level in which the game keeps no units (the opening of a new game): (player, others),
        player (key, reading) or None, others a list of them, a reading as check_full_unit gives it, ((x, y, z), (fx, fz), player). A key is
        minus the slot minus 1 and never an address, so nobody can take it for a unit. table_ids says who they are."""
        self.table_ids, player, others = {}, None, []
        table = self.chain.table() if self.live is None else None
        slots = self.chain.slots(table) if table else None
        for slot, addr in enumerate(slots or ()):
            act = self.chain.actor(addr) if addr else None
            at = self.chain.present(addr) if act else None
            who = self.identity(slot, act, 0.0) if at else None
            if not who or not (who["player"] or who["kind"] in ("cast", "named", "generic")):
                continue
            key, reading = -slot - 1, at + (who["player"],)
            self.table_ids[key] = who
            if who["player"]:
                player = (key, reading) if player is None else player
            else:
                others.append((key, reading))
        self.status.update(table=hex(table) if table else None, level=bool(table), units=len(self.table_ids), identified=len(self.table_ids), by_position=0,
                           rejected={}, player_confirmed=player is not None, player_hp=self.chain.health(-player[0] - 1) if player else None)
        return player, others

    def one_unit_per_slot(self, units, out, slots, by_pos, rejected):
        """Two units with the same slot are two people, one of them still holds the slot of somebody near (L71: Oluo, 125 cm from Levi, was called
        Levi). The unit nearest to the actor keeps it. Another one that is not at the actor's own spot (two copies of one unit are) gets the one
        actor at its place, else no name. Returns by_pos, read here only when there is such a pair."""
        at = {u[0]: u[1] for u in units}
        by_slot = {}
        for addr, ident in out.items():
            by_slot.setdefault(ident["slot"], []).append(addr)
        for slot, addrs in by_slot.items():
            for addr in sorted(addrs, key=lambda a: out[a]["match_cm"])[1:]:
                if out[addr]["match_cm"] <= POS_MATCH_CM:
                    continue
                if by_pos is None:
                    by_pos = [(i, a) for i, a in ((i, self.chain.actor(p)) for i, p in enumerate(slots) if p) if a is not None]
                near = [(far_cm(a["pos"], at[addr]), i, a) for i, a in by_pos if i != slot and far_cm(a["pos"], at[addr]) <= POS_MATCH_CM]
                if len(near) == 1:
                    out[addr] = dict(self.identity(near[0][1], near[0][2], near[0][0]), by_position=True)
                    self.last[addr] = (out[addr], self.clock())
                else:
                    del out[addr]
                    self.last.pop(addr, None)
                    rejected["slot of another unit"] = rejected.get("slot of another unit", 0) + 1
        return by_pos

    def unproven(self, addr, pos, slots):
        """(identity or None, why not) of one unit in a game version the mods were not made for. The slot field has no proof in the code, so it
        is used only while liveproof.py says that the player's slot leads to the player's own actor. Until then, and when the slot misses,
        only the one actor within POS_MATCH_CM counts. The unit and its actor are read right after each other: at flight speed the position
        from the start of the pass is metres behind."""
        def far(act):
            now = self.live.fresh(self.chain, addr)
            return far_cm(act["pos"], now[0] if now else pos)
        if self.live.slot_ok:
            slot = self.chain.unit_slot(addr)
            act = self.chain.actor(slots[slot]) if slot is not None and 0 <= slot < SLOTS else None
            cm = far(act) if act else None
            if cm is not None and cm <= MATCH_CM:
                return self.identity(slot, act, cm), None
        if self.all_actors is None:
            self.all_actors = [(i, a["pos"]) for i, a in ((i, self.chain.actor(p)) for i, p in enumerate(slots) if p) if a is not None]
        near = []
        for i, at in self.all_actors:
            if far_cm(at, pos) <= NEAR_CM:
                act = self.chain.actor(slots[i])
                cm = far(act) if act else None
                if cm is not None and cm <= POS_MATCH_CM:
                    near.append((i, act, cm))
        if len(near) != 1:
            return None, "no actor at the unit's place" if not near else "more than one actor at the unit's place"
        return dict(self.identity(*near[0]), by_position=True), None

    def squad_name(self, act):
        """The name the game shows over a soldier of the player's squad ("Helga Ende"), or None. Not in a game version
        the mods were not made for, where the save may lie elsewhere."""
        ids = self.chain.squad_ids(act["squad"]) if self.live is None and act["name_id"] == SCOUT_ID and act.get("squad", 255) < SQUAD_ROWS else None
        names = [t[i] if i < len(t) else "" for i, t in zip(ids, self.names.squad)] if ids else []
        return " ".join(names) if names and all(names) else None

    def identity(self, slot, act, match_cm):
        nid = act["name_id"]
        d = self.names.describe(nid)
        if d["kind"] == "unknown":
            self.unknown_ids.add(nid)
        gender = self.kinds.gender(act["kind_id"]) if d["kind"] in GENDER_FOR_KINDS or nid in LATER_CAST else None
        return {"slot": slot, "name_id": nid, "kind": d["kind"], "name": d["name"], "cast": d["cast"], "label": d["label"],
                "voice_id": act["voice_id"] if d["cast"] else None, "kind_id": act["kind_id"], "voice2_id": act["voice2_id"],
                "gender": gender, "match_cm": round(match_cm, 2), "player": d["kind"] == "player", "squad_name": self.squad_name(act)}
