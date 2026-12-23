"""AOT3 Game State: proof in the running game for what no code of it proves (only in a game version the mods were not made for).

After a small game update AOT3 Hook finds the places the mods use again, and functions that did not change prove the offsets inside the save
data and the actor records. The class of the units (the pool Game State scans) has no such functions: nothing in the code tells its fields
apart from those of other classes. So Game State compares what it reads there with the actor table, whose offsets are proven:

    the unit with the player sign (+0x3c0) must stand where the player's own actor stands (unit +0x70, actor +0x60, name id 146) and look
    the same way (unit +0x80, actor +0x70), a few reads in a row.

Until then no player, no characters, no camera and no aim are given. When they stop agreeing for a while they are taken back. When the story
lets the player be somebody else from the start there is no name id 146 at that place: then the one actor within 30 cm must look the same way
for more reads and go along for some metres.
The slot field of a unit (+0x3e8, which actor it is), the gas and the Titans rest on more fields without proof in the code, each has its own
check here. Until the slot of the player's unit has led to the player's own actor, units are named by position only (identity.py). On the known
game version none of this runs. Everything here only reads.
"""
import math
import struct

import identity
import memstate

ACTOR_FACING = 0x70          # 3 f32, the way the actor looks (x, 0, z), the same as unit +0x80
GOOD_READS = 3               # agreeing reads in a row before the units are used
BAD_S = 10.0                 # disagreeing this long: off, with the reason (a load or a jump disagrees for a moment)
NO_PLAYER_S = 60.0           # units in a loaded level and none has the player sign this long: the sign is not where it was
OTHER_READS = 20             # another character than the own one is played from the start: this many reads in a row (about 6 s) ...
MOVED_CM = 300.0             # ... and this far from where they began, with the one actor that stays within identity.POS_MATCH_CM
HOLD_S = 3.0                 # the slot field and the gas: agreeing this long before they are used, not agreeing this long before that is told
GAP_S = 2.0                  # no read for longer than this is a pause, not doubt
NEAR_CM = 1000.0             # actors this close to where the unit was read are compared with where it is right now
UNIT_POS = 0x70              # 3 f32 position in cm, 1.0, 3 f32 facing (aot_mem.check_full_unit)
SAME_WAY = 0.7               # dot product of the two facings (within 45 degrees, a body that turns fast is a little behind)
UNIT_BARS2_PTR, BARS2_BLOCK_PTR = 0x5C0, 0x430    # a second way from the unit to its bar block (L40): both lead to the same one, and the second is 0 in a battle (L69)
BARS_MAX_OFF, BARS_NOW_OFF = 0xC4, 0xC8           # two i32 in the bar block beside the gas, most likely health: 1000 of 1000, 250 of 1000 while hurt (L69)
WAIT, OK, OFF = "waiting", "confirmed", "off"


def _f3(b):
    return struct.unpack("<3f", b) if b and len(b) == 12 else None


def same_way(a, b):
    """True when two (x, z) directions agree. Something that is no direction (length far from 1) never does."""
    la, lb = math.hypot(*a), math.hypot(*b)
    if not (0.8 < la < 1.2 and 0.8 < lb < 1.2):
        return False
    return (a[0] * b[0] + a[1] * b[1]) / (la * lb) >= SAME_WAY


class Held:
    """A check that may come out differently from read to read. `given` is True only while it has agreed for HOLD_S without a break, so a doubtful
    value is hidden at once. `state` is what is told and written: "confirmed" when it is given, "off" when it was not for HOLD_S."""

    def __init__(self):
        self.state, self.given = WAIT, False
        self.good_since, self.good, self.doubt_since, self.fed = None, 0, None, None

    def feed(self, ok, now):
        """One read. Returns `given`."""
        if self.fed is None or now - self.fed > GAP_S:
            self.doubt_since = None              # nothing was read for a while (a load): doubt is counted from here on
        self.fed = now
        self.good_since = (now if self.good_since is None else self.good_since) if ok else None
        self.good = self.good + 1 if ok else 0
        self.given = ok and self.good >= GOOD_READS and now - self.good_since >= HOLD_S
        if self.given:
            self.state, self.doubt_since = OK, None
        else:
            self.doubt_since = now if self.doubt_since is None else self.doubt_since
            if not ok and now - self.doubt_since >= HOLD_S:
                self.state = OFF
        return self.given


class UnitProof:
    """One per game process. feed() once per pass over the units, then `ok` says if they may be used."""

    def __init__(self):
        self.state, self.why = WAIT, "a level must be loaded first"
        self.good, self.bad_since, self.alone_since = 0, None, None
        self.seen_player = False       # the player's own actor was matched once: from then on another played character is fine too
        self.other = None              # [actor, first position, reads, how far it went]: another played character that is being proven
        self.titans, self.slot, self.gas = WAIT, Held(), Held()

    @property
    def ok(self):
        return self.state == OK

    @property
    def slot_ok(self):
        """The slot field of a unit (+0x3e8) may be used in this pass (identity.py). Until then units are named by position only."""
        return self.ok and self.slot.given

    def fresh(self, chain, unit, me=None):
        """((x, y, z), (facing x, facing z)) of a unit read this moment, else `me`. The pool pass read it a while ago, and at flight speed the
        record in the actor table is metres further by now: both are read right after each other."""
        b = chain.read(unit + UNIT_POS, 0x1C) if unit else None
        if not b or len(b) != 0x1C:
            return me
        v = struct.unpack("<7f", b)
        return (v[:3], (v[4], v[6])) if all(math.isfinite(x) for x in v) else me

    def look(self, chain, me_addr, me, signed=1, others=()):
        """None: nothing to compare right now. Else (verdict, why, address of the actor). The verdict is "same" (the player's own record),
        "other" (another character is played, not proven yet) or "" (it does not agree). signed: how many units have the player sign."""
        table = chain.table()
        slots = chain.slots(table) if table else None
        if not slots or not me:
            return None
        slot = chain.unit_slot(me_addr)
        own = slots[slot] if slot is not None and 0 <= slot < len(slots) else 0
        spot, found, close, records = "the unit with the player sign does not stand where the player's own record says", 0, [], []
        story = 0              # another played character, by a slot field that is proven
        for p in ([own] if own else []) + [p for p in slots if p and p != own]:
            a = chain.actor(p)
            if a is None:
                continue
            player = a["name_id"] == identity.PLAYER_NAME_ID
            if player:
                records.append(a["pos"])
            if identity.far_cm(a["pos"], me[0]) > NEAR_CM:
                continue
            far = identity.far_cm(a["pos"], self.fresh(chain, me_addr, me)[0])
            if far <= identity.MATCH_CM and player:
                found = p
                break
            if far <= identity.MATCH_CM and p == own and self.seen_player and self.slot.given:
                story = p
            if far <= identity.POS_MATCH_CM:
                close.append(p)
        verdict, found = "same", found or story
        if not found:
            if len(close) != 1:
                return "", spot, 0
            found = close[0]
            if not self.seen_player:
                # The story lets the player be somebody else right from the start. Only a unit that is the one with the sign, and not while the
                # player's own record belongs to another unit: then the sign is what moved.
                if signed != 1 or any(identity.far_cm(r, u) <= identity.MATCH_CM for r in records for u in others):
                    return "", spot, 0
                verdict = "other"
        way = _f3(chain.read(found + ACTOR_FACING, 12))
        if way is None or not same_way((way[0], way[2]), self.fresh(chain, me_addr, me)[1]):
            return "", "the unit with the player sign does not look where the player's own record says", 0
        return verdict, "", found

    def moved(self, actor, pos):
        """True when the same one actor went along with the unit for OTHER_READS reads in a row and over MOVED_CM."""
        if self.other is None or self.other[0] != actor:
            self.other = [actor, pos, 0, 0.0]
        self.other[2] += 1
        self.other[3] = max(self.other[3], identity.far_cm(pos, self.other[1]))
        return self.other[2] >= OTHER_READS and self.other[3] >= MOVED_CM

    def look_slot(self, chain, me_addr, actor, others, now):
        """The slot field: the player's slot must be the one that holds the player's own actor, and no other unit may have the same number
        (a field that moved can read the same small number in every unit)."""
        slot = chain.unit_slot(me_addr)
        table = chain.table()
        slots = chain.slots(table) if table else None
        if not slots:
            return
        ok = slot is not None and 0 <= slot < len(slots) and slots[slot] == actor and not any(chain.unit_slot(u) == slot for u in others)
        self.slot.feed(ok, now)

    def feed(self, chain, me_addr, me, now, others=(), signed=1):
        """One look. others: [(address, position in cm)] of the other units. signed: how many units have the player sign.
        Returns True when the state changed."""
        before = (self.state, self.why if self.state == OFF else "", self.titans, self.slot.state)
        got = self.look(chain, me_addr, me, signed, [u[1] for u in others])
        if got is None:
            self.good, self.bad_since, self.other = 0, None, None      # a load, a cutscene: what was settled stands
            if me or not others or self.state != WAIT or not chain.table():
                self.alone_since = None
                return False
            self.alone_since = now if self.alone_since is None else self.alone_since
            if now - self.alone_since < NO_PLAYER_S:
                return False
            self.state, self.why = OFF, "none of the units in the level has the player sign"
            return True
        verdict, why, actor = got
        self.alone_since = None
        if verdict == "other" and not self.moved(actor, self.fresh(chain, me_addr, me)[0]):
            self.good, self.bad_since = 0, None
            self.state, self.why = WAIT, "another character is played, this needs a few steps to be sure"
        elif verdict:
            self.good += 1
            if verdict == "other" or self.good >= GOOD_READS:
                self.state, self.why = OK, ""
            self.bad_since, self.seen_player, self.other = None, True, None
        else:
            self.good, self.other = 0, None
            self.bad_since = now if self.bad_since is None else self.bad_since
            if now - self.bad_since >= BAD_S:
                self.state, self.why = OFF, why
        if verdict and self.ok:
            self.look_slot(chain, me_addr, actor, [u[0] for u in others], now)
            b = chain.read(actor + memstate.TITAN_ACTIVE_OFF, 4)
            if b and len(b) == 4 and struct.unpack("<f", b)[0] == 1.0:
                self.titans = OK                             # the player is active, so this is the field that says so
        return (self.state, self.why if self.state == OFF else "", self.titans, self.slot.state) != before

    def gas_ok(self, read, unit, now):
        """The gas may be told: both ways lead to the same bar block (or the second does not exist: its pointer in the unit is 0, as for the player
        in the battle of L69), and the numbers beside the gas are the ones that belong there. One read
        that does not fit hides it at once, `gas.state` follows only when that lasts (Held)."""
        def q(a):
            b = read(a, 8)
            v = struct.unpack("<Q", b)[0] if b and len(b) == 8 else 0
            return v if 0x10000 <= v <= 0x7FFFFFFFFFFF and not v & 7 else 0

        def way(first, second):
            p = q(unit + first) if unit else 0
            return q(p + second) if p else 0
        block = way(memstate.UNIT_BARS_PTR, memstate.BARS_BLOCK_PTR)
        ok = bool(block) and (read(unit + UNIT_BARS2_PTR, 8) == bytes(8) or way(UNIT_BARS2_PTR, BARS2_BLOCK_PTR) == block)
        if ok:
            b = read(block + BARS_MAX_OFF, 8)
            top, left = struct.unpack("<2i", b) if b and len(b) == 8 else (0, -1)
            ok = 0 <= left <= top and 0 < top <= 100000
        return self.gas.feed(ok, now) if unit else False

    def as_dict(self):
        """For /state and /health "exe": what was compared in the running game and how it came out."""
        return {"units": self.state, "why": self.why or None, "slot": self.slot.state, "gas": self.gas.state, "titans": self.titans}
