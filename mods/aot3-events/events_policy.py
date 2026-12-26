"""AOT3 Events policy: Game State snapshots in, events out. Pure: no I/O, no clock reads, no threads.

The caller passes the snapshot (the dict from AOT3 Game State GET /state, or None when Game State could not be
reached) and the time `now` in seconds. A test passes a fake clock. Every call returns a list of events
`{"type", "t", "data"}`. The adapter (aot3_events.py) gives them their rising id.

No per frame work: the adapter feeds this at 0.5 to 2 Hz, and every rule below counts seconds, not frames.

Event rules (all times are the defaults, the first three are settings):
  game_started      Game State says game=true for 2 s. game_stopped: game=false for 4 s, or Game State
                    not answering while the game process is gone (4 s), or while nobody can say whether the game process
                    runs (120 s). Game State that is slow or restarting while AOT3.exe runs is NOT a stop (live round L36: a
                    busy PC made Game State miss every poll for 72 s and Events announced game_stopped and game_started).
                    Stopping ends calm and battle first and forgets everything (no unit_left for each unit).
  area_changed      Game State's `stage_id` (the stage byte of the game) read as the same new number for 1 s or longer.
                    Only read on gameplay, dialogue and unknown screens. The first stage after game_started comes with
                    previous null. `area` is the stage name, or null for a stage the game's Load list never named (then
                    `stage_id` still says which one it is).
  objective_changed Game State's `mission_id`, read as the same new number for 1.5 s. The first reading after a start only
                    sets the baseline and sends nothing, so a restart of Events is not a new task. Data has the task text of the
                    new mission (null when the mission text has none), the previous one, both ids and the named units within
                    the squad radius (witnesses).
  unit_appeared     a NAMED unit (a proper name, not "Garrison soldier") within unit_range_m of the player is seen
  unit_left         for unit_debounce_s (3 s) / gone for unit_debounce_s. Leaving uses 25 percent more range so
                    the edge does not flicker. Unit tracking freezes while Game State has no player (loading).
  squad_formed      2 or more named units within squad_radius_m (15 m) of the player, each for squad_seconds
                    (10 s). A squad ends after 15 s with fewer than 2 of its members near, then may form again
                    (at least 60 s after the last squad_formed).
  battle_started    battle score (below) of 3 or more for 3 s on the gameplay screen. confidence "high" when the
  battle_ended      score reached 5, else "low". Ends after battle_end_seconds (20 s) with no direct sign (gas drop,
                    titan name, titan words in a subtitle or in the task) or with the score under 2. A crowd on its own,
                    with or without the gas bar, never keeps a battle going. A battle that ended like that does not start
                    again on a crowd until a direct sign shows or the crowd was gone for battle_end_seconds (no flapping).
                    Held while a menu or cutscene is on screen.
  calm_started      the screen is gameplay and for calm_seconds (20 s) nothing was bad: no battle, no battle build
  calm_ended        up, no objective or area change, no gas drop (0.15 of the bar), no new subtitle line or subtitle
                    on screen, no fast unit change (3 units entering or leaving the 40 m ring within 10 s). calm_ended says
                    why. Screens other than gameplay are bad after 2 s.

  moment_started    Game State's screen.kind is gift, dining or camping (the game's own moments, the states CGameStateGift, CGameStateDining and
  moment_ended      CGameStateCamping) for moment_hold_s (1.5 s). moment_ended comes when the screen has left it for the same time, with how
                    long it lasted. data.moment is "gift" (the game's gift menu, given or received is not told apart), "dining" or "camping".
                    Switch moment_events (default on). UNCONFIRMED against the game: the state ids are not known yet (live check G1).
  slow_motion_started  the game world runs slower (a finisher, a part break, Focus Mode), sent at once with the factor (0.2 is a fifth of
  slow_motion_ended    the speed). Ended after slow_gap_s (0.25 s) at normal speed, with its length and its lowest factor: hits close together
                    and steps from one factor to another are one slow motion. A menu or the talk pause ends it. These two do not come from
                    the snapshots but through speed(), and only while somebody wants them (aot3_events.py).

Battle score (only on the gameplay screen), activity signals plus one point of context when there is any activity:
  crowd 2 (5 or more unnamed units within 40 m), titan_name 2 (a unit the game named as a titan), titan_near 2 (Game State's
  "titans" reading: an active Titan of the game's actor table within titan_near_m, 60 m, proven live in round 629), churn 1, gas_drop 1
  (10 s after a drop of the gas bar), titan_talk 1 (a new subtitle that mentions titans, 15 s), context 1 (the gas bar
  is read, or titans are mentioned in the task).
No crowd and no churn sign counts in a hub (Game State's stage_id 1, 30 or 31: Trost District, Corps Headquarters, Training Area) and for
load_settle_s (20 s) after a load (Game State had no player, or the stage changed): a town crowd and units that stream in around a new level
are no fight (live round L61: a false low confidence battle after every hub load refused follow asks as combat). A gas drop, a unit the game
named as a titan and titan words still count there. /now shows `battle.crowd_held`: "hub", "load" or null.
The game gives no player hp (screen.player_hp is null), so there is no hp signal: a battle needs a crowd or a titan on top
of a gas drop, a titan name, a Titan near, or titan words in a subtitle or in the task. A town crowd that moves around is never a battle.
Every id is read from memory and goes through a hold time, and every event has a debounce and a flood cap
(30 of one type per minute, extras are counted in `dropped`).
"""
import collections
import difflib
import re
from types import SimpleNamespace

VERSION = "0.1.10"

EVENT_TYPES = ("game_started", "game_stopped", "area_changed", "objective_changed", "unit_appeared", "unit_left",
               "squad_formed", "calm_started", "calm_ended", "battle_started", "battle_ended", "moment_started", "moment_ended",
               "slow_motion_started", "slow_motion_ended")
SLOW_TYPES = EVENT_TYPES[-2:]
# The game's own moments (Game State screen.kind): a gift, a meal, a camp. UNCONFIRMED against the game, see memstate.MOMENT_CLASS_KINDS.
MOMENT_KINDS = ("gift", "dining", "camping")

# name: (kind, default, min, max). The same names and limits are in settings.schema.json.
SETTINGS = {
    "poll_hz": ("num", 2.0, 0.5, 2.0),
    "calm_seconds": ("num", 20, 5, 300),
    "unit_debounce_s": ("num", 3, 1, 10),
    "unit_range_m": ("num", 40, 10, 100),
    "squad_radius_m": ("num", 15, 5, 40),
    "squad_seconds": ("num", 10, 3, 60),
    "battle_events": ("bool", True, None, None),
    "moment_events": ("bool", True, None, None),
    "battle_end_seconds": ("num", 20, 5, 120),
    "webhooks": ("bool", True, None, None),
}

# Fixed numbers behind the rules. Tests may override them with Policy(tuning={...}).
TUNING = {
    "game_start_s": 2.0, "game_stop_s": 4.0, "gs_down_stop_s": 120.0,
    "screen_hold_s": 2.0, "stage_confirm_s": 1.0, "no_stage_s": 3.0, "hub_end_s": 3.0, "obj_confirm_s": 1.5, "similar": 0.8,
    "battle_range_m": 40.0, "crowd_units": 5, "churn_window_s": 10.0, "churn_limit": 3,
    "gas_drop": 0.15, "bar_window_s": 8.0, "bar_signal_s": 10.0, "titan_talk_s": 15.0, "titan_near_m": 60.0,
    "battle_start_s": 3.0, "score_start": 3, "score_hold": 2, "score_high": 5,
    "squad_dissolve_s": 15.0, "squad_cooldown_s": 60.0, "near_exit_factor": 1.25,
    "flood_cap": 30, "max_dt": 2.0, "moment_hold_s": 1.5, "slow_gap_s": 0.25,
    "load_settle_s": 20.0,   # after a load (no player in memory, or a new stage) units stream in: no crowd or churn sign for this long
}
# The hub stages of Game State's stage_id (1 Trost District, 30 Corps Headquarters, 31 Training Area, see memstate.HUB_STAGES): a town, where a crowd
# of soldiers and units coming and going are normal. A low confidence battle began 10 s after every hub load.
HUB_STAGES = (1, 30, 31)

GENERIC_WORDS = {
    "soldier", "soldiers", "cadet", "cadets", "civilian", "civilians", "villager", "villagers", "guard", "guards",
    "man", "woman", "boy", "girl", "child", "children", "person", "people", "officer", "officers", "merchant",
    "merchants", "citizen", "citizens", "resident", "residents", "titan", "titans", "unknown", "unnamed", "npc",
    "recruit", "recruits", "scout", "scouts", "garrison", "regiment", "corps", "member", "members", "crowd",
    "group", "someone", "stranger", "townsperson", "townspeople", "horse", "enemy", "enemies", "abnormal",
}
TITAN_RE = re.compile(r"\b(titans?|abnormals?|nape|colossal)\b", re.I)
GAMEPLAY_LIKE = ("gameplay", "dialogue", "unknown")
def titan_near(snap, max_m):
    """True when Game State's /state "titans" ({"count", "nearest_m"}, the game's actor table) has a Titan within max_m. Older Game
    State versions have no such field: False."""
    t = snap.get("titans") if isinstance(snap, dict) else None
    if not isinstance(t, dict):
        return False
    d, n = t.get("nearest_m"), t.get("count")
    return isinstance(n, int) and n > 0 and isinstance(d, (int, float)) and d <= max_m


DIRECT = {"gas_drop", "titan_name", "titan_talk", "titan_near"}  # signs that need no bar on screen


def make_config(raw=None):
    """Validated settings: unknown keys dropped, numbers clamped, wrong types fall back to the default."""
    raw = raw if isinstance(raw, dict) else {}
    cfg = {}
    for key, (kind, default, lo, hi) in SETTINGS.items():
        v = raw.get(key, default)
        if kind == "bool":
            cfg[key] = v if isinstance(v, bool) else default
        else:
            ok = isinstance(v, (int, float)) and not isinstance(v, bool) and v == v
            cfg[key] = min(hi, max(lo, v)) if ok else default
    return cfg


def is_named(name):
    """True for a proper name such as "Mikasa". Descriptions the game gives ("Garrison soldier",
    "Survey Corps soldier", "Titan") are not names."""
    if not isinstance(name, str):
        return False
    n = name.strip()
    if len(n) < 2 or not n[0].isupper():
        return False
    return not any(t in GENERIC_WORDS for t in re.findall(r"[a-z']+", n.lower()))


def _norm(t):
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def similar(a, b, limit=0.8):
    return difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio() >= limit


def screen_of(snap):
    """The screen dict of a snapshot and its type string."""
    scr = snap.get("screen") if isinstance(snap, dict) else None
    if isinstance(scr, str):
        scr = {"screen": scr}
    if not isinstance(scr, dict):
        scr = {}
    return scr, (scr.get("screen") or "unknown")


def area_name(snap, scr):
    """The name of the area: Game State's `location` (the name of the stage byte, null for a stage nobody named), else screen.location."""
    loc = snap.get("location") if isinstance(snap, dict) else None
    return loc if isinstance(loc, str) and loc.strip() else scr.get("location")


def objective_text(snap, scr):
    """The task text of the mission: Game State's `mission.task`, else screen.objective, else None."""
    m = snap.get("mission") if isinstance(snap, dict) else None
    task = m.get("task") if isinstance(m, dict) else None
    return task if isinstance(task, str) and task.strip() else (scr.get("objective") or None)


def fingerprint(snap):
    """Something that changes when the game state changes. The adapter polls slower while it stays the same."""
    if not isinstance(snap, dict):
        return None
    scr, stype = screen_of(snap)
    chars = snap.get("characters") or []
    names = tuple(sorted(c.get("name") for c in chars if is_named(c.get("name"))))
    gas = scr.get("gas")
    gas = round(gas, 1) if isinstance(gas, (int, float)) and not isinstance(gas, bool) else None
    return (bool(snap.get("game")), stype, snap.get("mission_id"), scr.get("objective"), snap.get("stage_id"), area_name(snap, scr),
            scr.get("last_line"), gas, names, len(chars))


class Hold:
    """A value that changes only after the new value was seen for hold_s seconds (the first value is taken at once)."""

    def __init__(self):
        self.value, self.cand, self.since, self.started = None, None, None, False

    def feed(self, raw, now, hold_s):
        if not self.started:
            self.value, self.started = raw, True
        elif raw == self.value:
            self.cand = None
        elif raw != self.cand:
            self.cand, self.since = raw, now
        elif now - self.since >= hold_s:
            self.value, self.cand = raw, None
        return self.value


class IdTracker:
    """A number from game memory (the stage byte, the mission id) that counts as changed only after the new value was read for
    hold_s seconds in a row. A reading of None (a load, an unreadable game) changes nothing and does not cancel a pending value.
    The first value is the baseline: feed gives (True, None) once for it, a later change gives (True, previous)."""

    def __init__(self):
        self.value, self.cand, self.since = None, None, None

    def feed(self, raw, now, hold_s):
        """Returns (changed, previous)."""
        if raw is None or isinstance(raw, bool) or not isinstance(raw, int):
            return False, None
        if raw == self.value:
            self.cand = None
            return False, None
        if raw != self.cand:
            self.cand, self.since = raw, now
        if now - self.since >= hold_s:
            prev, self.value, self.cand = self.value, raw, None
            return True, prev
        return False, None



class Presence:
    """Debounced set of keys. A key is present after it was observed for `debounce` s and gone after it was
    missing for `debounce` s. `present[key]` is the time the key was first observed (not the time it was confirmed)."""

    def __init__(self):
        self.present, self.pending, self.info = {}, {}, {}

    def update(self, observed, debounce, now):
        appeared, left = [], []
        for k, info in observed.items():
            self.info[k] = info
            if k in self.present:
                self.pending.pop(k, None)
                continue
            t0 = self.pending.setdefault(k, now)
            if now - t0 >= debounce:
                self.present[k] = t0
                del self.pending[k]
                appeared.append(k)
        for k in list(self.present):
            if k in observed:
                continue
            t0 = self.pending.setdefault(k, now)
            if now - t0 >= debounce:
                del self.present[k]
                del self.pending[k]
                left.append(k)
        for k in list(self.pending):
            if k not in self.present and k not in observed:
                del self.pending[k]
        return appeared, left


class Policy:
    def __init__(self, config=None, tuning=None):
        self.cfg = make_config(config)
        self.tn = SimpleNamespace(**dict(TUNING, **(tuning or {})))
        self.dropped = collections.Counter()
        self._recent = collections.defaultdict(collections.deque)
        self.running = False
        self._g_on = self._g_off = self._down_since = None
        self._reset_world()

    def set_config(self, config):
        self.cfg = make_config(config)

    # ------------------------------------------------------------------ state
    def _reset_world(self):
        self.last_t = None
        self.stype = None
        self._screen = Hold()
        self.area_t, self.obj_t = IdTracker(), IdTracker()
        self.area = self.objective = self.stage_id = self.mission_id = self._no_stage_t = None
        self._stage_names, self._mission_texts = {}, {}
        self.units, self.near = Presence(), Presence()
        self.squad, self._squad_lost, self._squad_t = None, None, None
        self._gas, self._gas_drop_t = collections.deque(), None
        self._ids, self._churn = None, collections.deque()
        self._line = None
        self._titan_talk_t = None
        self.battle = None            # None or {"since", "confidence", "peak", "signals"}
        self._hot_acc = self._quiet_acc = 0.0
        self._hot_peak = 0
        self._moment_hold = Hold()    # the moment kind the screen holds (gift, dining, camping) or None
        self.moment = None            # None or {"moment", "since"}
        self.slow = None              # None or {"since", "factor", "lowest", "normal_t" (back at normal speed since), "sent"}
        self._latched, self._latch_quiet = False, 0.0   # a battle that died without any direct sign may not restart on a crowd
        self.battle_score, self.battle_signals = 0, []
        self._load_t = None           # the last time a load was seen (no player in memory, or a new stage after another one)
        self.battle_held = None       # why a crowd or churn cannot make a battle now: "hub", "load" or None
        self.calm_since = None        # time calm_started was sent, None while not calm
        self._last_bad, self._bad_reason = 0.0, "start"

    def view(self, now=None):
        """What /now shows. `now` is only needed for the seconds counters."""
        quiet = round(now - self._last_bad, 1) if (now is not None and self.running) else None
        return {
            "game": self.running, "screen": self.stype, "area": self.area, "objective": self.objective,
            "calm": {"active": self.calm_since is not None, "since": self.calm_since, "quiet_s": quiet,
                     "last_bad": self._bad_reason},
            "squad": None if not self.squad else {"members": list(self.squad["members"]), "since": self.squad["since"]},
            "battle": {"active": self.battle is not None,
                       "confidence": self.battle["confidence"] if self.battle else None,
                       "since": self.battle["since"] if self.battle else None,
                       "score": self.battle_score, "signals": list(self.battle_signals), "crowd_held": self.battle_held},
            "units": sorted(self.units.present),
            "moment": {"active": self.moment is not None, "moment": self.moment["moment"] if self.moment else None,
                       "since": self.moment["since"] if self.moment else None},
            "slow_motion": {"active": self.slow is not None, "since": self.slow["since"] if self.slow else None,
                            "factor": self.slow["factor"] if self.slow else None},
        }

    def _emit(self, out, typ, now, data):
        dq = self._recent[typ]
        while dq and now - dq[0] > 60:
            dq.popleft()
        if len(dq) >= self.tn.flood_cap:
            self.dropped[typ] += 1
            return False
        dq.append(now)
        out.append({"type": typ, "t": round(now, 3), "data": data})
        return True

    # ------------------------------------------------------------------ feed
    def feed(self, snap, now, alive=None):
        """alive: what the caller knows about the game process while snap is None (Game State did not answer, or answered too slowly):
        True the game process runs, False it does not, None the caller cannot tell. Slow or silent Game State with a running game is not
        the game stopping, so nothing is sent for it however long it lasts. With the process gone the game stopped (game_stop_s).
        Without an answer from anybody the old rule stays, with a longer wait (gs_down_stop_s)."""
        out = []
        tn = self.tn
        if snap is None:  # Game State could not be reached, or it is slow
            if self._down_since is None:
                self._down_since = now
            down = now - self._down_since
            if self.running and alive is not True:
                if alive is False and down >= tn.game_stop_s:
                    self._stop(now, out, "game_closed")
                elif alive is None and down >= tn.gs_down_stop_s:
                    self._stop(now, out, "gamestate_down")
            return out
        self._down_since = None
        game = bool(snap.get("game"))
        if not self.running:
            if not game:
                self._g_on = None
                return out
            if self._g_on is None:
                self._g_on = now
            if now - self._g_on < tn.game_start_s:
                return out
            self._start(snap, now, out)
        else:
            if game:
                self._g_off = None
            else:
                if self._g_off is None:
                    self._g_off = now
                if now - self._g_off >= tn.game_stop_s:
                    self._stop(now, out, "game_closed")
                return out
        self._step(snap, now, out)
        return out

    def _start(self, snap, now, out):
        self.running = True
        self._reset_world()
        self.last_t = now
        self._last_bad = now
        b = snap.get("build") if isinstance(snap.get("build"), dict) else {}
        self._emit(out, "game_started", now, {"supported": b.get("supported"), "label": b.get("label"),
                                              "gamestate_version": snap.get("version")})

    def _stop(self, now, out, reason):
        if self.battle:
            self._end_battle(now, out, "game_stopped")
        if self.calm_since is not None:
            self._end_calm(now, out, "game_stopped")
        out += self.slow_over(now)
        self._emit(out, "game_stopped", now, {"reason": reason})
        self.running = False
        self._g_on = self._g_off = None
        self._reset_world()

    # ------------------------------------------------------------------ slow motion
    def speed(self, got):
        """One answer of Game State GET /speed ({"time_scale", "slow", "lowest", "time"}), read apart from the snapshots because a slow motion can be
        over in 0.1 s. Returns the events."""
        out, s, t = [], self.slow, got["time"]
        if not self.running:
            return out
        if got["slow"]:
            if s is None:
                f = got["time_scale"]
                s = self.slow = {"since": t, "factor": f, "lowest": f, "normal_t": None, "sent": False}
                s["sent"] = self._emit(out, "slow_motion_started", t, {"factor": f, "area": self.area})
            s["normal_t"] = None
        elif s and s["normal_t"] is None:
            s["normal_t"] = t
        if s and got["lowest"] is not None:
            s["lowest"] = min(s["lowest"], got["lowest"])
        if s and s["normal_t"] is not None and t - s["normal_t"] >= self.tn.slow_gap_s:
            out += self.slow_over(t)
        return out

    def slow_over(self, now):
        """The end of the slow motion that runs, if one does. Not held back by the flood cap: whoever got the start gets the end."""
        s, self.slow = self.slow, None
        if not s or not s["sent"]:
            return []
        end = now if s["normal_t"] is None else s["normal_t"]
        return [{"type": "slow_motion_ended", "t": round(now, 3), "data": {"length_s": round(max(0.0, end - s["since"]), 2), "lowest": s["lowest"], "area": self.area}}]

    # ------------------------------------------------------------------ one snapshot
    def _step(self, snap, now, out):
        tn, cfg = self.tn, self.cfg
        dt = min(now - self.last_t, tn.max_dt) if self.last_t is not None else 0.0
        self.last_t = now
        scr, raw_type = screen_of(snap)
        stype = self._screen.feed(raw_type, now, tn.screen_hold_s)
        self.stype = stype
        readable = stype in GAMEPLAY_LIKE and raw_type in GAMEPLAY_LIKE
        gameplay = stype == "gameplay"
        self._moments(snap, scr, now, out)
        bad = []
        if not gameplay:
            bad.append("screen:" + str(stype))

        # units from memory
        player = snap.get("player") or {}
        mem_ok = bool(player)
        if not mem_ok:
            self._load_t = now          # a load: Game State has no player until the level stands
        named_obs, near_obs, near_ids = {}, {}, set()
        unnamed_near, titan_name = 0, False
        if mem_ok:
            for i, c in enumerate(snap.get("characters") or []):
                d = c.get("dist_m")
                if not isinstance(d, (int, float)):
                    continue
                name = c.get("name")
                if d <= tn.battle_range_m:
                    near_ids.add(c.get("unit") or "#%d" % i)
                if is_named(name):
                    key = name.strip()
                    rng = cfg["unit_range_m"] * (tn.near_exit_factor if key in self.units.present else 1.0)
                    info = {"name": key, "dist_m": d, "bearing_deg": c.get("bearing_deg"), "unit": c.get("unit")}
                    if d <= rng and (key not in named_obs or d < named_obs[key]["dist_m"]):
                        named_obs[key] = info
                    srad = cfg["squad_radius_m"] * (tn.near_exit_factor if key in self.near.present else 1.0)
                    if d <= srad and (key not in near_obs or d < near_obs[key]["dist_m"]):
                        near_obs[key] = info
                else:
                    if d <= tn.battle_range_m:
                        unnamed_near += 1
                    if isinstance(name, str) and "titan" in name.lower() and d <= 60:
                        titan_name = True

        # subtitle lines
        line = scr.get("last_line")
        if line and (self._line is None or not similar(line, self._line, tn.similar)) and TITAN_RE.search(line):
            self._titan_talk_t = now
        if line:  # a subtitle on screen (new or still there) is not calm
            self._line = line
            bad.append("subtitle")

        # area (the stage byte) and objective (the mission id), both ids from game memory
        if readable:
            ch, prev = self.area_t.feed(snap.get("stage_id"), now, tn.stage_confirm_s)
            if ch:
                name = area_name(snap, scr)
                prev_name = self._stage_names.get(prev)
                self._stage_names[self.area_t.value] = name
                self.area, self.stage_id = name, self.area_t.value
                if prev is not None:
                    self._load_t = now      # a new stage after another one is a load too
                head, _, place = (name or "").partition(":")
                self._emit(out, "area_changed", now, {"area": name, "stage_id": self.stage_id, "district": head.strip(),
                                                      "place": place.strip(), "previous": prev_name, "previous_stage_id": prev})
                bad.append("area")
            ch, prev = self.obj_t.feed(snap.get("mission_id"), now, tn.obj_confirm_s)
            if snap.get("stage_id") is not None:
                self._no_stage_t, self.area = None, self._stage_names.get(self.area_t.value)
            elif self._no_stage_t is None:
                self._no_stage_t = now
            elif now - self._no_stage_t >= tn.no_stage_s:
                self.area = None          # a stage the game gives no number (a battle): the last place is not true any more
                if snap.get("mission_id") is None:
                    self.objective = None     # nor is the task of that place
            if ch:
                text = objective_text(snap, scr)
                prev_text = self._mission_texts.get(prev)
                self._mission_texts[self.obj_t.value] = text
                self.objective, self.mission_id = text, self.obj_t.value
                if prev is not None:   # the first reading only sets the baseline: nothing changed yet
                    d = scr.get("distance_m")
                    self._emit(out, "objective_changed", now, {"objective": text, "previous": prev_text, "mission_id": self.mission_id,
                                                               "previous_mission_id": prev, "area": self.area,
                                                               "near": sorted(near_obs),
                                                               "distance_m": d if isinstance(d, (int, float)) else None})
                    bad.append("objective")
            elif self.obj_t.value is not None and snap.get("mission_id") == self.obj_t.value:
                self.objective = self._mission_texts.get(self.obj_t.value)

        # unit presence and squad
        if mem_ok:
            deb = cfg["unit_debounce_s"]
            appeared, left = self.units.update(named_obs, deb, now)
            for k in appeared:
                i = self.units.info[k]
                self._emit(out, "unit_appeared", now, {"name": k, "dist_m": i["dist_m"], "bearing_deg": i["bearing_deg"],
                                                       "unit": i["unit"], "area": self.area,
                                                       "present": sorted(self.units.present)})
            for k in left:
                i = self.units.info.pop(k, {})
                self._emit(out, "unit_left", now, {"name": k, "last_dist_m": i.get("dist_m"), "area": self.area,
                                                   "present": sorted(self.units.present)})
            self.near.update(near_obs, deb, now)
            for k in [k for k in self.near.info if k not in self.near.present and k not in self.near.pending]:
                del self.near.info[k]
            self._squad(now, out)
            # churn: units entering or leaving the 40 m ring
            if self._ids is not None:
                diff = len(near_ids ^ self._ids)
                if diff:
                    self._churn.append((now, diff))
            self._ids = near_ids
        else:
            self._ids = None
            self._churn.clear()
        while self._churn and now - self._churn[0][0] > tn.churn_window_s:
            self._churn.popleft()
        churn = sum(d for _, d in self._churn)
        if churn >= tn.churn_limit:
            bad.append("churn")

        # gas (the one bar memory gives: 0 to 1 of the player unit). The old hp signal is gone, the player hp is not in memory.
        has_bar = False
        v = scr.get("gas") if gameplay else None
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            has_bar = True
            while self._gas and now - self._gas[0][0] > tn.bar_window_s:
                self._gas.popleft()
            top = max((x for _, x in self._gas), default=v)
            if top - v >= tn.gas_drop:
                self._gas_drop_t = now
                bad.append("gas_drop")
                self._gas.clear()
            self._gas.append((now, v))
        else:
            self._gas.clear()

        # battle
        if cfg["battle_events"] and gameplay:
            sig = {}
            # a hub is a town, and units stream in for a while after a load: a crowd and a busy ring are no battle there.
            # The direct signs (a gas drop, a unit named as a titan, titan words) still count.
            snap_stage = snap.get("stage_id")
            held = "hub" if snap_stage in HUB_STAGES else (
                "load" if self._load_t is not None and now - self._load_t < tn.load_settle_s else None)
            self.battle_held = held
            if self._gas_drop_t is not None and now - self._gas_drop_t <= tn.bar_signal_s:
                sig["gas_drop"] = 1
            if unnamed_near >= tn.crowd_units and not held:
                sig["crowd"] = 2
            if titan_name:
                sig["titan_name"] = 2
            if titan_near(snap, tn.titan_near_m):
                sig["titan_near"] = 2
            if churn >= tn.churn_limit and not held:
                sig["churn"] = 1
            if self._titan_talk_t is not None and now - self._titan_talk_t <= tn.titan_talk_s:
                sig["titan_talk"] = 1
            activity = sum(sig.values())
            titan_task = bool(TITAN_RE.search(scr.get("objective") or ""))
            context = has_bar or titan_task
            score = activity + (1 if (context and activity) else 0)
            if context and activity:
                sig["context"] = 1
            self.battle_score, self.battle_signals = score, sorted(sig)
            evidence = context or bool(DIRECT & set(sig))  # a crowd or a busy ring alone is just a town
            # what keeps a started battle alive: a direct sign, or titan words in the task. A crowd (and the gas bar)
            # alone only start one, they never hold one
            direct = bool(DIRECT & set(sig)) or titan_task
            self._battle(now, dt, score, sig, out, evidence, direct)
        elif not cfg["battle_events"] and self.battle:
            self._end_battle(now, out, "disabled")
        if self.battle or self._hot_acc > 0:
            bad.append("battle")

        # calm
        if bad:
            self._last_bad = now
            self._bad_reason = bad[0]
            if self.calm_since is not None:
                self._end_calm(now, out, bad[0])
        elif self.calm_since is None and gameplay and now - self._last_bad >= cfg["calm_seconds"]:
            self.calm_since = now
            self._emit(out, "calm_started", now, {"quiet_s": round(now - self._last_bad, 1), "area": self.area,
                                                  "objective": self.objective, "near": sorted(self.near.present)})

    def _moments(self, snap, scr, now, out):
        """moment_started and moment_ended from the screen kind (a gift, a meal, a camp). The kind must hold for moment_hold_s both ways."""
        kind = scr.get("kind") if self.cfg["moment_events"] else None
        mk = self._moment_hold.feed(kind if kind in MOMENT_KINDS else None, now, self.tn.moment_hold_s)
        cur = self.moment["moment"] if self.moment else None
        if mk == cur:
            return
        if self.moment:
            m, self.moment = self.moment, None
            self._emit(out, "moment_ended", now, {"moment": m["moment"], "duration_s": round(now - m["since"], 1), "area": self.area,
                                                   "near": sorted(self.near.present)})
        if mk:
            self.moment = {"moment": mk, "since": now}
            self._emit(out, "moment_started", now, {"moment": mk, "area": self.area, "near": sorted(self.near.present)})

    def _end_calm(self, now, out, reason):
        since, self.calm_since = self.calm_since, None
        self._emit(out, "calm_ended", now, {"reason": reason, "calm_s": round(now - since, 1)})

    def _battle(self, now, dt, score, sig, out, evidence, direct=True):
        tn = self.tn
        if self.battle is None:
            if self._latched:
                # the last battle ended with no direct sign (a crowd and bars only). It starts again only on a direct
                # sign, or after the crowd was gone for battle_end_seconds. Otherwise it would flap on and off.
                if DIRECT & set(sig):
                    self._latched = False
                else:
                    self._latch_quiet = 0.0 if score >= tn.score_start else self._latch_quiet + dt
                    if self._latch_quiet >= self.cfg["battle_end_seconds"]:
                        self._latched = False
                    self._hot_acc, self._hot_peak = 0.0, 0
                    return
            if score >= tn.score_start and evidence:
                self._hot_acc += dt
                self._hot_peak = max(self._hot_peak, score)
            else:
                self._hot_acc, self._hot_peak = 0.0, 0
            if self._hot_acc >= tn.battle_start_s:
                high = self._hot_peak >= tn.score_high
                self.battle = {"since": now, "confidence": "high" if high else "low", "peak": self._hot_peak,
                               "signals": set(sig), "in_hub": self.battle_held == "hub"}
                self._hot_acc, self._hot_peak, self._quiet_acc = 0.0, 0, 0.0
                self._emit(out, "battle_started", now, {"confidence": self.battle["confidence"], "score": score,
                                                        "signals": sorted(sig), "area": self.area,
                                                        "near": sorted(self.near.present)})
            return
        b = self.battle
        b["peak"] = max(b["peak"], score)
        b["signals"] |= set(sig)
        if score >= tn.score_high:
            b["confidence"] = "high"
        # back in a hub after a battle somewhere else: that one is over, only a direct sign seen here could mean another
        came_back = self.battle_held == "hub" and not b["in_hub"]
        if score >= tn.score_hold and (bool(DIRECT & set(sig)) if came_back else direct):
            self._quiet_acc = 0.0
        else:
            self._quiet_acc += dt
            if self._quiet_acc >= (tn.hub_end_s if came_back else self.cfg["battle_end_seconds"]):
                self._end_battle(now, out, "hub" if came_back else "quiet")

    def _end_battle(self, now, out, reason):
        b, self.battle = self.battle, None
        self._quiet_acc = 0.0
        if reason == "quiet" and not (DIRECT & b["signals"]):
            self._latched, self._latch_quiet = True, 0.0
        self.battle_score, self.battle_signals = 0, []
        self._emit(out, "battle_ended", now, {"confidence": b["confidence"], "duration_s": round(now - b["since"], 1),
                                              "peak_score": b["peak"], "signals": sorted(b["signals"]),
                                              "reason": reason})

    def _squad(self, now, out):
        tn, cfg = self.tn, self.cfg
        here = sorted(self.near.present)
        if self.squad is None:
            cands = sorted(k for k, t0 in self.near.present.items() if now - t0 >= cfg["squad_seconds"])
            if len(cands) >= 2 and (self._squad_t is None or now - self._squad_t >= tn.squad_cooldown_s):
                self.squad = {"members": cands, "since": now}
                self._squad_t, self._squad_lost = now, None
                self._emit(out, "squad_formed", now, {"members": cands, "radius_m": cfg["squad_radius_m"],
                                                      "area": self.area})
            return
        if len(set(self.squad["members"]) & set(here)) >= 2:
            self._squad_lost = None
            self.squad["members"] = here
        else:
            if self._squad_lost is None:
                self._squad_lost = now
            if now - self._squad_lost >= tn.squad_dissolve_s:
                self.squad, self._squad_lost = None, None
