"""AOT3 Game State: the units of a level that is over, told apart from the ones of the level on screen.

After Return to Title Screen, and during a load, the units of the old level often stay readable: the memory is given back but nobody has
written over it yet. Such a unit still has its class, a place and a facing, so the pool check cannot tell it from a living one. What tells
them apart is that nothing happens to dead memory: a living unit changes many times a second (its animation alone does that).

So while a title or a load shows and no unit has the player sign, the whole record of every unit of the pool is copied (put_aside). Once the
level shows, a unit whose record still equals its copy is left out (is_old), and changed() looks at the copies again and again: a record that
differs at two looks in a row belongs to somebody who lives, and comes back without a scan. One difference alone is no life: the game writes into
the memory it took back now and then (L70, a dead Scout was listed beside the living one). Who comes back by such writes and then rests is left out
again. A copy never holds the player: only units without the player sign are copied, and the sign is inside the record.
Every unit of the level is watched like that, not only the copied ones: at the Headquarters all 71 people changed at least every 1.5 s, only the
dead rested (L72, 23 Dec 2026).
L71 (23 Dec 2026): the refresh and the scans asked without the time and put dead units back. So the answer hangs on no argument any more.

L69 (22 Dec 2026): 2 min 42 s without a player after a load from the title, and then every second person twice.
Pure: the callers pass the reads and the times. Everything here only reads.
"""
UNIT_SIZE = 0x600         # the units of a pool lie this far apart
STEADY_S = 3.0            # in a load: a record that did not change for this long and then does is a new unit at that place
TITLE_COPY_S = 5.0        # on the title nothing happens to the old units, so the copies are renewed only this often
LOAD_SCREENS = ("loading", "card", "story_card")
LEVEL_SCREENS = ("gameplay", "dialogue")
SETTLED = float("-inf")
LOOKS = 2                 # in a level: this many looks in a row with a change are life
STILL_S = 3.0             # in a level: a unit with a copy that rests for this long, while the game runs, is dead
CROWD = 3                 # more than this many units, and more than half of those that live, never die in one look: the world stands still
LOOK_MAX_S = 2.0          # one look never counts for more time than this


class OldUnits:
    def __init__(self):
        self.reset()

    def reset(self):
        """Another game process: every address means something else."""
        self.copies = {}          # unit address -> (its record, since when it is like that)
        self.watch = {}           # in a level: unit address -> [looks in a row with a change, self.ran at the last change, left out]
        self.ran = 0.0            # seconds the game ran, as far as the looks saw the player's record change
        self.mine, self.looked = None, 0.0
        self.reborn = set()       # addresses that became a new unit during the load that shows
        self.back = []            # units that changed since the level shows, not yet handed out
        self.away = None          # "title" or "load" while the screen is one of these, None in a level
        self.shown = False        # a level began to show and the pool was not sorted yet
        self.next_copy = self.next_look = 0.0

    def screen(self, name):
        """The screen name /state uses, on every change. Menus, options and cutscenes say nothing: they lie over a title and over a level."""
        where = "title" if name == "title" else "load" if name in LOAD_SCREENS else None
        if where:
            if self.away is None:
                self.reborn, self.next_copy = set(), 0.0
                for a in [a for a, w in self.watch.items() if not w[2]]:
                    self.copies.pop(a, None)                # it lived in the level that is over, put_aside copies it anew
                self.watch, self.mine, self.back = {}, None, []
            self.away, self.shown = where, False
        elif name in LEVEL_SCREENS and self.away:
            self.away, self.shown = None, True

    def put_aside(self, read, addrs, now):
        """The units of the pool while there is no player and a title or a load shows: copy them. read(address, size) gives bytes or None."""
        if self.away is None and not self.shown:
            return
        if self.away == "title":
            if now < self.next_copy:
                return
            self.next_copy = now + TITLE_COPY_S
        for a in addrs:
            if a in self.reborn:
                continue
            rec = read(a, UNIT_SIZE)
            if not rec:
                self.copies.pop(a, None)
                continue
            had = self.copies.get(a)
            if self.away == "title":
                self.copies[a] = (rec, SETTLED)
            elif had is None:
                self.copies[a] = (rec, now)
            elif had[0] != rec:
                if now - had[1] >= STEADY_S:
                    del self.copies[a]
                    self.reborn.add(a)
                else:
                    self.copies[a] = (rec, now)

    def is_old(self, read, addr):
        """True while the unit at addr is left out. Everybody who puts units into the pool asks this: the memory loop, the refresh and the scans.
        Before the first look at the level that is a unit whose record still equals its copy, afterwards what the looks say (changed). Only in
        a level: on the title the old units are the pool."""
        had = self.copies.get(addr) if self.away is None else None
        if had is None:
            return False
        if addr in self.watch:
            return self.watch[addr][2]
        return read(addr, len(had[0])) == had[0]

    def changed(self, read, now, every=0.0, player=None, pool=()):
        """One look at every unit that has a copy, in a level. The units of the pool get a copy too: people walk out of a door in the middle of a
        level and leave a dead record behind (L72). Returns the units that live after all, as far as they are not handed out yet
        (self.back, the caller takes them out of it). player: the address of the player's unit, None while nobody has the player sign.
        Left out units come back after LOOKS looks in a row with a change. A unit that rests for STILL_S is left out (again): one that was
        written to once or twice is dead memory. That time only runs while the player's own record changes, so nobody is left out while the
        game stands still (a menu, the talk pause), and not without a player."""
        if self.away is not None or not (self.copies or pool) or now < self.next_look:
            return self.back
        self.next_look = now + every
        mine = read(player, UNIT_SIZE) if player is not None else None
        if mine and self.mine and mine != self.mine:
            self.ran += min(max(0.0, now - self.looked), LOOK_MAX_S)
        self.mine, self.looked = mine, now
        self.copies.pop(player, None)
        self.watch.pop(player, None)
        for a in pool if player is not None else ():
            if a not in self.copies and a != player:
                rec = read(a, UNIT_SIZE)
                if rec:
                    self.copies[a], self.watch[a] = (rec, now), [0, self.ran, False]
        rests = []
        for a, (rec, _) in list(self.copies.items()):
            cur = read(a, len(rec))
            if not cur:
                self.copies.pop(a, None)
                self.watch.pop(a, None)
                continue
            w = self.watch.get(a)
            if w is None:
                w = self.watch[a] = [0, self.ran, cur == rec]          # changes in a row, the clock at the last change, left out
            if cur != rec:
                self.copies[a] = (cur, now)
                w[0], w[1] = w[0] + 1, self.ran
                if w[2] and w[0] >= LOOKS:
                    w[2] = False
                    self.back.append(a)
            else:
                w[0] = 0
                if not w[2] and self.ran - w[1] >= STILL_S:
                    rests.append(w)
        if len(rests) <= max(CROWD, sum(not w[2] for w in self.watch.values()) // 2):
            for w in rests:
                w[2] = True
        return self.back
