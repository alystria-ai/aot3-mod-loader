"""Who F6 talks to: the choice among the people near the player, as pure Python with no game access.

Game State feeds it the character list of one memory pass (each with dist_m, bearing_facing_deg, bearing_camera_deg, bearing_deg and
the identity fields) and gets one character back. The memory reading and the identity code are not touched here.

Three rules sit on top of the plain "lowest angle/cone + distance/max_m wins" score:

1. Which look comes first. The player character's body facing comes first (live round J11: a camera that was never turned on purpose
   gave a player who stood next to Christa the soldier the camera happened to look at). But when the player turned the camera on
   purpose, with the mouse or a stick, and the body has not turned since (aim.AimTracker.camera_leads), the camera comes first.
   Before this a player who stood facing one person and looked at the next one with the mouse was stuck on the first person, because
   the camera was only asked when nobody was inside the narrow cone of the body (player report on 0.1.11: "it'll detect one, but even
   if I stare solely at the other, it'll stay stuck on the first").
2. A named character beats a generic person when both are inside the cone and close to each other (NAMED_CLOSE_DEG and NAMED_CLOSE_M
   from the best scoring person). A made up name for a soldier next to Krista was the report of a player on 0.1.11. The player's own
   unit is never a target.
3. A small hold (Keeper). The person picked a moment ago stays picked while a challenger is only a little better (SWITCH_MARGIN),
   so two people who score the same do not trade places with every jitter of the aim. A clear turn to the other person is far more
   than the margin and switches at once, and the hold ends HOLD_S after the last pick, so an F6 press after a pause is scored fresh.
"""
import math
import threading

NAMED_CLOSE_DEG = 20.0   # a named person within this many degrees of the best scoring person counts as the same spot. Shoulder to
                         # shoulder at 1 m two people differ by up to 30 degrees, 20 catches people who nearly touch and still lets a
                         # generic person who is clearly more central win (the player aimed at him)
NAMED_CLOSE_M = 0.6      # and at most this much farther away than that person: about a body depth plus the noise of a position
NAMED_CLOSE_SEP_M = 1.0  # and the two stand at most this far apart. The angle alone grows with range: 20 degrees at 6 m is 2 m to the
                         # side, not a neighbour, and a player who aims at a soldier there must not get somebody two metres off
SWITCH_MARGIN = 0.15     # normalised score (angle/cone + distance/max_m), 0.15 is about 5 degrees in the 32 degree cone. Aim jitter is
                         # 1 to 2 degrees, two neighbours are 15 degrees and more apart, so a real turn is several times the margin
HOLD_S = 1.5             # the hold of the last pick ends this long after that person last won on their own score (not by the hold),
                         # so callers that ask again and again cannot keep a held person forever (an F6 press every few seconds is a
                         # new decision)


def is_player(c):
    """The player's own unit. Game State never lists it, this is a guard for a pool that does."""
    return c.get("player") is True or c.get("game_kind") == "player"


def is_named(c):
    """A story character: one the game named as cast or as a proper name, or one the player named by hand."""
    return bool(c.get("cast")) or c.get("game_kind") in ("cast", "named") or (c.get("id_source") == "manual" and bool(c.get("name")))


class Keeper:
    """The last pick, for the hold. One per running Game State, the callers that must not share state pass none."""

    def __init__(self):
        self.unit = None
        self.t = None
        self.lock = threading.Lock()    # Game State answers /target on several threads at once (ThreadingHTTPServer)

    def incumbent(self, now):
        if self.unit is None or self.t is None or now < self.t or now - self.t > HOLD_S:
            return None
        return self.unit

    def remember(self, unit, now, held=False):
        """A pick that only the hold kept does not renew the hold: it still ends HOLD_S after the person last won on their own."""
        if held and unit == self.unit and self.t is not None:
            return
        self.unit, self.t = unit, now

    def forget(self):
        self.unit = self.t = None


def _body(c):
    v = c.get("bearing_facing_deg")
    return v if isinstance(v, (int, float)) else c["bearing_deg"]


def _camera(c):
    v = c.get("bearing_camera_deg")
    return v if isinstance(v, (int, float)) else c["bearing_deg"]


def _apart_m(a, b, bearing):
    """How far apart two people stand on the ground, from their distances and bearings (law of cosines)."""
    da, db = a["dist_m"], b["dist_m"]
    d2 = da * da + db * db - 2.0 * da * db * math.cos(math.radians(bearing(a) - bearing(b)))
    return math.sqrt(max(0.0, d2))


def _best_in(ok, bearing, cone, max_m, incumbent):
    """The pick among the people inside one cone: (character, how) with how None, "named" or "held"."""
    def score(c):
        return abs(bearing(c)) / cone + c["dist_m"] / max_m
    best, how = min(ok, key=score), None
    if not is_named(best):
        near = [c for c in ok if is_named(c) and abs(bearing(c) - bearing(best)) <= NAMED_CLOSE_DEG
                and c["dist_m"] - best["dist_m"] <= NAMED_CLOSE_M and _apart_m(c, best, bearing) <= NAMED_CLOSE_SEP_M]
        if near:
            best, how = min(near, key=score), "named"
    if incumbent is not None and best.get("unit") != incumbent:
        inc = next((c for c in ok if c.get("unit") == incumbent), None)
        # a named person beating a generic one by the rule above is not held back, everything else keeps the person picked a moment ago
        if inc is not None and score(inc) - score(best) <= SWITCH_MARGIN and not (is_named(best) and not is_named(inc)):
            best, how = inc, "held"
    return best, how


def choose(chars, max_m=8.0, max_deg=32.0, widen=(60.0, 90.0), now=0.0, camera_leads=False, keeper=None):
    """Who F6 talks to, or None when nobody is within max_m. The answer is a copy of the character with "fallback", "pick" ("faced",
    "widened", "closest"), "cone_deg" and for a faced pick "via" ("body" or "camera"). "named": true says the named person rule decided,
    "held": true says the hold kept the person picked a moment ago. Steps in order:
      1. the narrow cone (max_deg) of the first look, the body facing, or the camera when camera_leads (the player turned it on purpose)
      2. the narrow cone of the other look
      3. the wider cones of the body facing (widen, 60 then 90 degrees)
      4. nobody in front: the closest person, behind the player too
    keeper: the hold, left out (None) where the choice must not depend on an earlier call."""
    if keeper is None:
        return _choose(chars, max_m, max_deg, widen, now, camera_leads, None)
    with keeper.lock:
        return _choose(chars, max_m, max_deg, widen, now, camera_leads, keeper)


def _choose(chars, max_m, max_deg, widen, now, camera_leads, keeper):
    in_range = [c for c in chars if c["dist_m"] <= max_m and not is_player(c)]
    if not in_range:
        return None
    looks = [(max_deg, "faced", "body", _body), (max_deg, "faced", "camera", _camera)]
    if camera_leads:
        looks.reverse()
    steps = looks + [(w, "widened", "body", _body) for w in widen if w > max_deg]
    incumbent = keeper.incumbent(now) if keeper is not None else None
    for cone, pick, via, bearing in steps:
        ok = [c for c in in_range if abs(bearing(c)) <= cone]
        if ok:
            best, how = _best_in(ok, bearing, cone, max_m, incumbent)
            out = dict(best, fallback=pick != "faced", pick=pick, cone_deg=cone)
            if pick == "faced":
                out["via"] = via
            if how:
                out[how] = True
            if keeper is not None:
                keeper.remember(best.get("unit"), now, held=how == "held")
            return out
    best = min(in_range, key=lambda c: c["dist_m"])
    if keeper is not None:
        keeper.remember(best.get("unit"), now)
    return dict(best, fallback=True, pick="closest", cone_deg=180.0)
