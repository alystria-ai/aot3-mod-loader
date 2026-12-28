"""AOT3 Game State: the units of the level and the game camera from the places where the game itself keeps them, instead of a search through its
whole memory. Both were compared with that search in the running game (version 1.04): the same units, the same direction.

    r     = the scene of the level that runs, the object that also holds the actor table (identity.Chain.scene)
    u     = [r + 0xb0]                            the units of the level
    n     = [u + 0x17e8], rows at u + 0x528       n rows of 16 bytes: pointer to the entry of a unit, u32 unit id at +8
    unit object = [entry + 0x70]: +8 u32 its id, +0x50 the part Game State reads as "unit" (vtable units.vtable)
The game looks a unit up there when it sets its team (rva 0x340ef90, 0x29688a0).

    c     = [[[root] + 0x3db8] + 0x480]           the camera, eye at +0x950 and the point it looks at in the next 16 bytes

A few small reads, so both are asked on every pass: somebody who appears is known at the next one, somebody who is gone is gone, and nothing of an
older level is in it. A search read 1 to 9 GB for the same answer.
The answers prove themselves in every game version: every row leads to a unit vtable and the id of the row, and the camera looks at the player.
When that does not hold the answer is None and the search does its work as before. Everything here only reads.
"""
import struct

SCENE_UNITS, ROWS_OFS, COUNT_OFS = 0xB0, 0x528, 0x17E8
MAX_UNITS = 300             # the game stops there
ENTRY_UNIT = 0x70
ID_OFS, PART_OFS = 8, 0x50  # in the unit object
CAMERA_WAY = (0, 0x3DB8, 0x480)     # from the save root
CAMERA_EYE = 0x950


class UnitList:
    """read() gives the addresses of all units (sorted), [] while there are none (no level runs, or it is just being made), or None when the
    list cannot be read or is not what it should be."""

    def __init__(self, chain, vtable):
        self.chain, self.vtable = chain, vtable
        self.level, self.known = 0, {}      # known: (entry, id) -> unit object, the rows that proved themselves
        self.distrusted = 0                 # a level whose list lacked the player (distrust)

    def distrust(self):
        """The list of this level is not used any more, the next level starts anew."""
        self.distrusted = self.level

    def read(self):
        scene = self.chain.scene()
        if scene is None:
            self.distrusted = 0
            return []
        raw = self.chain.read(scene + SCENE_UNITS, 8) if scene else None
        if not raw or len(raw) < 8:
            return None
        level = struct.unpack("<Q", raw)[0]
        if not level:
            return []
        if level == self.distrusted:
            return None
        if level != self.level:
            self.level, self.known = level, {}
        size = COUNT_OFS + 8 - ROWS_OFS                 # rows and count in one read
        raw = self.chain.read(level + ROWS_OFS, size)
        if not raw or len(raw) < size:
            return None
        n = struct.unpack_from("<Q", raw, size - 8)[0]
        if n > MAX_UNITS:
            return None
        rows = [struct.unpack_from("<QI", raw, i * 16) for i in range(n)]
        good = {}
        for row in rows:                                # one that is just being made is left to the next pass
            obj = self.known.get(row) or self.unit(*row)
            if obj:
                good[row] = obj
        self.known = good
        return sorted(obj + PART_OFS for obj in good.values()) if len(good) * 2 >= n else None

    def unit(self, entry, uid):
        obj = self.chain.q(entry + ENTRY_UNIT) if entry else 0
        rec = self.chain.read(obj, PART_OFS + 8) if obj else None
        if rec and len(rec) == PART_OFS + 8 and struct.unpack_from("<I", rec, ID_OFS)[0] == uid \
                and struct.unpack_from("<Q", rec, PART_OFS)[0] == self.vtable:
            return obj
        return 0


def camera_address(chain, root_rva):
    """Where the eye and the target of the camera stand now, or 0. It is another place after a load, so it is asked at every look."""
    at = chain.q(chain.base + root_rva)
    for ofs in CAMERA_WAY:
        at = chain.q(at + ofs) if at else 0
    return at + CAMERA_EYE if at else 0
