"""AOT3 Game State: the units of the level from the game's own list of them, instead of a search through its whole memory.

The game keeps every unit of the level that runs in one list, sorted by unit id. Its own code looks a unit up there (set the team of a unit,
rva 0x340ef90, unit by id 0x9be300, a new unit 0x9bd7c0, all of version 1.04 and the same in 1.02):

    r     = the scene of the level that runs, the object that also holds the actor table (identity.Chain.scene)
    m     = [[[r + 0xb0] + 0x1a08] + 8]           the manager of the units
    n     = [m + 0x3a0], list = [m + 0x3b0]       n entries of 16 bytes: u32 unit id, pointer to the unit object at +8
    unit object: +8 u32 its id, +0x50 the part Game State reads as "unit" (vtable units.vtable)

About ten small reads, so it is asked on every pass: somebody who appears is known at the next one, somebody who is gone is gone, and nothing of
an older level is in it. A search read 1 to 9 GB for the same answer.
The answer proves itself in every game version: ids that rise, and under each pointer the unit vtable and the id of the entry. When that does
not hold the answer is None and the search does its work as before. Everything here only reads.
"""
import struct

SCENE_UNITS, UNITS_ENGINE, ENGINE_MANAGER = 0xB0, 0x1A08, 8
COUNT_OFS, LIST_OFS = 0x3A0, 0x3B0
MAX_UNITS = 4096            # the game stops at 300 of its own kind, a count beyond this is no count
ID_OFS, PART_OFS = 8, 0x50  # in the unit object
TRIES = 3                   # the game may write the list while it is read


class UnitList:
    """read() gives the addresses of all units (sorted), [] while there are none (no level runs, or it is just being made), or None when the list cannot be read or is not what it
    should be. `level`: the manager the last answer came from, another one after every load."""

    def __init__(self, chain, vtable):
        self.chain, self.vtable = chain, vtable
        self.level, self.known = 0, {}      # known: unit object -> its id, the entries that proved themselves
        self.distrusted = 0                 # a level whose list lacked the player (distrust)

    def distrust(self):
        """The list of this level is not used any more, the next level starts anew."""
        self.distrusted = self.level

    def read(self):
        scene = self.chain.scene()
        level = scene
        for ofs in (SCENE_UNITS, UNITS_ENGINE, ENGINE_MANAGER) if scene else ():
            raw = self.chain.read(level + ofs, 8)
            if not raw or len(raw) < 8:
                return None
            level = struct.unpack("<Q", raw)[0]
            if not level:
                break           # not made yet
        if level is None or (scene and not level):
            self.distrusted = 0
            return []
        if not level or level == self.distrusted:
            return None
        if level != self.level:
            self.level, self.known = level, {}
        for _ in range(TRIES):
            head = self.chain.read(level + COUNT_OFS, LIST_OFS + 8 - COUNT_OFS)
            if not head or len(head) < LIST_OFS + 8 - COUNT_OFS:
                return None
            n, at = struct.unpack_from("<Q", head, 0)[0], struct.unpack_from("<Q", head, LIST_OFS - COUNT_OFS)[0]
            if n == 0:
                return []
            raw = self.chain.read(at, n * 16) if at and n <= MAX_UNITS else None
            if not raw or len(raw) < n * 16:
                return None
            rows = list(struct.iter_unpack("<IIQ", raw))
            if all(a[0] < b[0] for a, b in zip(rows, rows[1:])) and self.chain.read(level + COUNT_OFS, len(head)) == head:
                return self.proven(rows)
        return None

    def proven(self, rows):
        """The units of the entries that are what they should be. One that is just being made is left to the next pass, but when most of
        them are not units the list is not the list."""
        good = {}
        for uid, _, obj in rows:
            if self.known.get(obj) == uid:
                good[obj] = uid
                continue
            rec = self.chain.read(obj, PART_OFS + 8) if obj else None
            if rec and len(rec) == PART_OFS + 8 and struct.unpack_from("<I", rec, ID_OFS)[0] == uid \
                    and struct.unpack_from("<Q", rec, PART_OFS)[0] == self.vtable:
                good[obj] = uid
        self.known = good
        return sorted(obj + PART_OFS for obj in good) if len(good) * 2 >= len(rows) else None
