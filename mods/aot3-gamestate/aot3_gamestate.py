"""AOT3 Game State: one local service that tells other mods what is happening in Attack on Titan 3.

Sources: game memory (read only): the player and nearby characters with position and facing, the save root (mission, chapter, time of day,
bonds, the character quest title) and the screen kind (memstate.py: the game's state stack says gameplay, dialogue, a menu, the title or a
loading card), the game's own names for those characters (identity.py: each unit's actor in the game's actor table says its name id, so
Pixis is Pixis and a Garrison Soldier is a kind of person), the area (the stage byte of the save), the subtitles (the game's own subtitle
log), the gas of the player and the task (the mission text of the game's data, keyed on the mission id). No picture of the game is taken
and nothing is read from the screen. Nothing in the game is changed.

HTTP API on 127.0.0.1:8797 (JSON):
  GET  /health                     {"ok", "game", "version", "build", "exe", "perf"}, "perf" says what this part costs (memory reads of the
                                   screen kind, memory scans and the megabytes they read)
  GET  /state                      everything below in one object ("screen": {"screen", "kind", "source", "menu", "objective",
                                   "quest_title", "distance_m", "last_line", "gas", "location", ...} all from game memory and the game's
                                   data, see memstate.py and the README, "stage_id", "location" and "perf", as in /health), with the save root fields (mission_id,
                                   story_stage_detected, mission, time_of_day, play_time_s, objective_target, game_bonds, companion (who follows the player, "follows_player" on that character),
                                   savestate.py) and "exe": {"build": "ok", "stock": false, "features_off": [...],
                                   "sites_bad": [...]}, what the patch spot check (exeguard.py) found in AOT3.exe ("adapted": another game
                                   version in which AOT3 Hook found the places again, foundsites.py, with "live_checks", what
                                   the running game confirmed, liveproof.py): a patched
                                   exe keeps every feature whose spots still match (also in /health)
  GET  /speed?slow=0&wait=20       slow motion without polling: the answer comes as soon as the game is slow (slow=1: no longer slow), or
                                   after wait seconds (25 at most): {"time_scale", "slow", "lowest", "time"} (gamespeed.py)
  GET  /characters                 nearby characters, nearest first, with names when known. Each has "id_source" (manual, game, task
                                   or null), and for a unit the game named "name_id", "game_label", "game_kind", "cast"
                                   and "voice_id", plus "gender" ("male", "female" or null, only for a generic, unknown or named person and the later cast,
                                   from the actor's kind id), "kind_id" and "voice2_id", and "actor_slot" (the unit's place
                                   in the game's actor table, the same for one person while the level lives, which AI Companions
                                   keeps a made up name by), and "squad_name" (the name the game shows over a
                                   soldier of the player's squad, else null). /state also has "identity": whether the
                                   names from the game are on and why not
  GET  /target?max_m=8&max_deg=32  the character the player faces, else the widest sensible pick within max_m ("fallback": true,
                                   "pick" widened or closest), null only when nobody is within max_m. Plus "aim"
  POST /name {"unit", "name"}      set a name by hand: the player says who a unit is (the Who is this row, /name in the F6 box). An empty
                                   name clears it ("an ordinary soldier"). It wins over the task text
  POST /pause {"owner"}            talk pause (talkpause.py): open the game's pause menu while the player talks. Known
                                   build, AOT3 Hook and the gameplay screen only. A second call renews the lease
  POST /pause/beat {"owner"}       renew the lease (the pause ends 2 s after the last beat, and after 180 s in any case)
  POST /resume {"why"}             close the pause menu again (only the top level menu, nothing is pressed otherwise)
  GET  /pause                      whether a talk pause is on, the last event and counts
  The pause routes refuse a request that carries an Origin header (a web page).
It also writes state\\game_state.json (same content) for file based readers.

python aot3_gamestate.py [--port 8797] [--once]
"""
import argparse
import atexit
import collections
import ctypes
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
_LIB = os.path.join(HERE, "lib")  # release zips ship the helpers here, the dev tree uses prototype\
PROTO = os.environ.get("AOT3_PROTO") or (_LIB if os.path.isdir(_LIB) else os.path.join(os.path.dirname(os.path.dirname(HERE)), "prototype"))
sys.path.insert(0, PROTO)
sys.path.insert(0, HERE)

import aot_mem  # noqa: E402  memory reader (full game unit pool)
import aot_cam  # noqa: E402  the game camera (eye and target rows), read only
import aim  # noqa: E402  where the player looks: facing or camera, whichever was turned last
import targetpick  # noqa: E402  who F6 talks to: the choice among the people near the player
import memscan as ms  # noqa: E402
import savestate  # noqa: E402  the live save data root: mission id, time of day, play time, objective marker
import memstate  # noqa: E402  the screen kind from the game state stack (and the character quest record)
import gamespeed  # noqa: E402  the speed of the game world (slow motion)
import talkpause  # noqa: E402  the game's pause menu while the player talks (POST /pause, /resume)
import exeguard  # noqa: E402  patch spot check of AOT3.exe: a patched exe keeps what its patch did not touch
import liveproof  # noqa: E402  another game version: the unit fields are confirmed in the running game before they are used
import unitlist  # noqa: E402  who is in the level, from the game's own list of units
import oldunits  # noqa: E402  the units of a level that is over, told apart from the living ones
import identity  # noqa: E402  who each unit is, from the game's own actor table (the name id the game itself uses)
import namelayer  # noqa: E402  the names a file mod puts in the game's name table (read through the Mod Loader's file layering)

VERSION = "0.1.29"
STATE_FILE = os.path.join(PROTO, "state", "game_state.json")
LOG = os.path.join(PROTO, "state", "gamestate.log")
MISSION_LOG = os.path.join(PROTO, "state", "mission_ids.log")   # every new story mission id with the task text, to fill mission_stages.json
MISSION_TABLE = savestate.load_table()
MISSION_TEXT = savestate.load_mission_text()   # task, quest title, chapter and briefing summary of each story mission
MISSION_LOG_WAIT_S = 8.0    # a new mission id is written after this long, so the task text has been read
lock = threading.Lock()
S = {"screen": {}, "player": {}, "characters": [], "lines": [], "camera_yaw_deg": None, "game": False,
     "save": None, "updated": 0.0, "errors": collections.deque(maxlen=20),
     "camera": None,    # the game camera from memory (aot_cam.CameraTracker.view plus "at"), None when not found yet
     "aim": None,       # where the player looks now: {"yaw_deg", "source": "camera" or "player", ...}
     "mem": None,       # the screen kind of the last memory reading: {"fields", "reading", "at"} (update_kind)
     "subs": {"last": None, "t": None, "count": None},   # the newest line of the game's subtitle log since the last load, and when Game State first saw it
     "gas": {"v": None, "t": None},                       # the gas of the player unit (0 to 1) of the last unit pass
     "titans": {"v": None, "t": None},                    # Titans near the player from the actor table (memstate.TitanReader), at most once a second
     "area": {"stage": None, "since": None}}              # the stage byte while a level is loaded, and when it last changed
camera_tracker = aot_cam.CameraTracker()
aimer = aim.AimTracker()
target_keeper = targetpick.Keeper()    # the person /target picked a moment ago (the hold against jitter, see targetpick.py)
proc = {"h": None, "pid": None}   # the game process handle memory_loop opened, camera_loop reads through it too
CAMERA_FRESH_S = 1.5        # a camera reading older than this is not used (the scan thread is busy or the camera was lost)
manual = {}         # unit address -> name set by hand
# What the game says about each unit (identity.py): "reader" is the IdentityReader of this game process (None while the patch spot check
# of the identity site says no, or there is no game), "by_unit" the identities of the last memory pass, "status" the answer for /state.
game_ids = {"reader": None, "by_unit": {}, "status": {"on": False, "why": "no game", "units": 0, "identified": 0}, "logged": None}
units = {"addrs": [], "vt": None, "pid": None, "whole_due": None, "refresh_due": 0.0,
         "hint": [], "hint_n": 0, "hint_sizes": [], "spots": []}   # where the pool stood (kept while it is empty): spots, newest first, each the
#                                                                    addresses of one pool, hint = all of them, hint_n = units in the newest
POOL_SPOTS = 4         # the pool spots remembered (a pool often comes back to a place it stood at before)
SPOT_JOIN_BYTES = 16 * 2**20   # a new pool within this far of a remembered spot is the same spot
# Unit pool schedule (13 Dec 2026). A whole scan reads the game's whole private memory (8.6 GB, 150 to 270 percent of a core for 3 to 6 s and
# 2.8 GB more resident memory in the game), so it runs only when the pool is lost or may be a new one: units that vanished, a level load
# (the loading card shows), a pool that is new and gets one confirming scan, and a pool that has not moved at all for minutes (StaleWatch).
# A quiet pool is only looked at near where it stands, every UNIT_REFRESH_S, which finds units that were added to it and reads 64 MB.
UNIT_CONFIRM_S = 4.0   # a scan that found a different pool (a level load, units still spawning) is checked by a whole scan after this
UNIT_REFRESH_S = 30.0  # a quiet pool is looked at again near where it stands (units added to it), a few milliseconds
UNIT_REFRESH_AGAIN_S = 4.0   # ... and again this soon when that found a new unit (they come in bursts)
UNIT_REFRESH_NEAR_BYTES = 32 * 2**20   # the refresh reads this far from each unit of the pool, each way
UNIT_LOAD_SCAN_GAP_S = 30.0   # a loading card (memstate.LOAD_KINDS) asks for one whole scan, at most this often
NO_PLAYER_STEPS_S = (6.0, 20.0, 60.0, 180.0, 300.0)   # A live pool with no player unit in it for this long (then the next step) asks for one whole scan
STALE_STEPS_S = (120.0, 300.0, 900.0, 1800.0)   # StaleWatch: no unit moved for this long, then a whole scan. Each new scan waits the next step
UNIT_NEAR_PASS_S = ((120.0, 0.2), (None, 0.5))   # while there are no units: (empty for less than, seconds between the cheap near passes)
UNIT_EMPTY_SCAN_S = ((10.0, 0.5), (60.0, 2.0), (None, 30.0))   # ... and between whole pool scans when no pool was ever seen in this game process (a title screen: a scan reads 4.6 GB, 70 percent of a core with the old 5 s, L31). A load or the HUD showing starts the fast steps again (note_screen_kind)
EMPTY_RESTART_KINDS = ("card", "story_card", "gameplay")   # a screen kind that shows a level is loading or loaded: with no pool known, the empty scans start over at once
UNIT_EMPTY_WHOLE_S = ((120.0, 0.3), (None, 5.0))   # ... with a known pool (a load is going on): whole scans back to back, a long stretch backs off
UNIT_EMPTY_CAP_S = ((120.0, 0.4), (None, 5.0))     # ... and the capped scans between them (the first CAP_BYTES of the plan, nearest first)
UNIT_WHOLE_EVERY_S = 5.0   # during a load a whole scan (fresh listing, no cap) follows the capped ones this long after the last whole one ended
# Later loads (15 Dec 2026: the first load named people 4.7 s after Next, three more took 15 to 25 s). The pool of a level is born
# about when the card is left (every scan that started before the HUD found no valid unit, in all four loads), so the scan that names people is the first one
# that STARTS after the birth. The old schedule had a scan in flight over the birth (found nothing, 9 to 14 s on a busy PC), then waited its pause (5 s between whole scans),
# then read all 5.7 GB again, because a quick scan only stopped early on a pool as big as the last one (65 units after 72: never). Now:
UNIT_HUD_RESTART_GAP_S = 20.0   # the HUD showing with no pool drops the scan in flight and starts a fresh whole one at once, at most this often
UNIT_EARLY_MIN_UNITS = 6        # a quick scan (no pool known) stops once the player and this many units are valid ...
UNIT_EARLY_SHARE = 0.5          # ... or this share of the units of the last pool, whichever is more. The whole scan UNIT_CONFIRM_S later fills in the rest
NEAR_LIST_AGE_S = 1.0      # a near pass reuses its region listing this long (the whole listing of the game costs 230 to 520 ms, a window 40 ms)
CAP_LIST_AGE_S = 2.0       # ... a capped scan the listing of the whole process this long. A failed read drops the listing at once. A whole scan always lists anew
scan_cache = {}            # the region listings (aot_mem.find_vt_instances cache) of this game process
# What the part costs, for /state and /health ("perf"): the live check of a round reads these instead of guessing. Counted for the whole run.
perf = {"scans": collections.Counter(), "scan_ms": 0.0, "scan_mb": 0.0, "scan_skipped_mb": 0.0, "scan_ws_ms": 0.0, "camera_scans": 0, "camera_scan_ms": 0.0,
        "started": time.time(), "last_scan": None, "scans_cancelled": 0}


class Rates:
    """Counts per minute from totals sampled over time. sample(now, totals) is called now and then with a dict of running totals,
    per_minute(now, totals) says how many of each came in the last minute (or in the time since the first sample while that is
    shorter, scaled to a minute). Nothing is counted here itself."""

    def __init__(self, window_s=60.0, every_s=5.0):
        self.window_s, self.every_s = window_s, every_s
        self.samples = collections.deque()

    def sample(self, now, totals):
        if not self.samples or now - self.samples[-1][0] >= self.every_s:
            self.samples.append((now, dict(totals)))
        while len(self.samples) > 2 and self.samples[1][0] <= now - self.window_s:
            self.samples.popleft()

    def per_minute(self, now, totals):
        if not self.samples:
            return {k: 0.0 for k in totals}
        t0, old = self.samples[0]
        dt = now - t0
        if dt < 1.0:
            return {k: 0.0 for k in totals}
        return {k: round((v - old.get(k, 0)) * 60.0 / dt, 1) for k, v in totals.items()}


perf_rates = Rates()
screen_last = {"kind": None, "load_t": None}   # the screen kind before the last reading, and when a load last asked for a whole unit scan
api_seen = {"t": None}                       # when a consumer last read the state (also what decides if the camera is looked for)
CAMERA_DEMAND_S = 600.0                      # the camera is looked for only while a consumer read the state within this long
QUICK_SCAN_WORKERS = 2   # threads of the scan that runs while names wait. Was 6 (dummy process: 3 threads 370 ms, 6 threads 263 ms for 1.5 GB), which
#                          took 116 to 216 percent of a core on average and up to 711 percent during a load (13 Dec 2026), when the game itself
#                          loads on six cores. Two threads below normal priority. The confirm scans use aot_mem.SCAN_WORKERS (also 2)
units_wake = threading.Event()   # set when a scan found units, so memory_loop reads them at once instead of at the end of its 0.3 s sleep
WIDEN_CONE_DEG = (60.0, 90.0)     # pick_target: cones tried in turn when nobody is inside the narrow one
DEMAND_PATHS = ("/state", "/characters", "/target")   # a GET of these means a consumer wants the state (/health is only a look at the part)
ROUTES = {}                 # ("GET" or "POST", path) -> function(handler, query or body) -> (status, answer), filled by load_extension
PLAYER_HOLD_S = 3.0         # a pass that finds no player in a level keeps the player, the people and the Titans of the last good one this long


def log(msg):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(time.strftime("%H:%M:%S ") + msg + "\n")


# ---------------- names that survive a restart of this service ----------------
# The unit record itself does not say who it is, but its actor in the game's actor table does (identity.py, read live every pass, so
# those names need no keeping). The names that do not come from the game are the ones the player sets by hand (POST /name), keyed by the
# unit's address. The addresses of the unit pool stay the same for as long as the game process lives, but the names lived only in this
# service, so after a restart the soldier the player called Rico before was another unit after. Manual names
# are kept in the data folder with the identity of the game process (pid and start time) and put back for the units that are still in the
# pool. A new game process has other addresses, so a file of another process is never used.
DATA = os.environ.get("AOT3_DATA") or os.path.join(os.environ.get("LOCALAPPDATA", HERE), "AOT3Mods")
NAMES_FILE = os.path.join(DATA, "gamestate-names.json")
names_store = {"key": None, "restored": False, "written": None}   # key: identity of the game process this service reads

def process_key(pid):
    """pid and start time of a process ('1234:133800000000000000'), so a reused pid is not mistaken for the same game."""
    try:
        k32 = ctypes.WinDLL("kernel32")
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if h:
            try:
                t = [ctypes.c_ulonglong() for _ in range(4)]
                if k32.GetProcessTimes(ctypes.c_void_p(h), *[ctypes.byref(x) for x in t]):
                    return "%d:%d" % (pid, t[0].value)
            finally:
                k32.CloseHandle(ctypes.c_void_p(h))
    except Exception:
        pass
    return str(pid)


def set_names_session(key):
    """A game process was found: its names are restored on the next unit scan, and none are written before that."""
    names_store.update(key=key, restored=False, written=None)


def _read_names_file():
    try:
        with open(NAMES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def restore_names(addrs):
    """Put the kept names back on the units of this game process that are still in the pool. Runs once per game process, with the
    first unit scan that found units. Returns how many units got a name back."""
    if not names_store["key"] or names_store["restored"] or not addrs:
        return 0
    alive = set(addrs)
    data = _read_names_file()
    n = 0
    with lock:
        if data.get("session") == names_store["key"]:
            for k, name in (data.get("manual") or {}).items():
                try:
                    addr = int(str(k), 16)
                except ValueError:
                    continue
                if addr not in alive or not isinstance(name, str):
                    continue
                if addr not in manual:     # an empty manual name is "nobody special", it is kept too
                    manual[addr] = name.strip()[:40]
                    n += 1
        names_store["restored"] = True
    if n:
        log("names restored for %d unit%s of this game process" % (n, "" if n == 1 else "s"))
    return n


def persist_names():
    """Write the manual names, when they changed and the kept ones were restored first (so a fresh start never
    overwrites the file with an empty list). Never raises."""
    if not names_store["key"] or not names_store["restored"]:
        return False
    with lock:
        snap = {"session": names_store["key"], "manual": {hex(u): n for u, n in sorted(manual.items())}}
    if snap == names_store["written"]:
        return False
    try:
        os.makedirs(os.path.dirname(NAMES_FILE), exist_ok=True)
        tmp = NAMES_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(snap, f, indent=1)
        os.replace(tmp, NAMES_FILE)
        names_store["written"] = snap
        return True
    except OSError as exc:
        log("names could not be kept: %s" % exc)
        return False


def short_name(n):
    """'Mikasa Ackerman' -> 'Mikasa', 'Dot Pixis' -> 'Pixis', descriptions stay as they are."""
    special = {"Dot Pixis": "Pixis", "Hange Zoe": "Hange", "Rico Brzenska": "Rico", "Historia Reiss": "Historia"}
    if n in special:
        return special[n]
    parts = n.split()
    return parts[0] if len(parts) == 2 and parts[0][0].isupper() and parts[1][0].isupper() and "soldier" not in n.lower() else n


NOT_A_PERSON_RX = re.compile(r"\b(titans?|horses?)\b", re.I)
GENERIC_WORDS = {"soldier", "soldiers", "cadet", "cadets", "civilian", "civilians", "villager", "villagers", "guard", "guards",
                 "officer", "officers", "recruit", "recruits", "scout", "scouts", "garrison", "regiment", "corps", "member",
                 "titan", "titans", "unknown", "unnamed", "man", "woman", "boy", "girl", "child", "person", "people",
                 "citizen", "citizens", "merchant", "merchants", "survey", "military", "police"}


def is_proper(name):
    """True for a person's name ("Mikasa"), False for a description ("Garrison soldier")."""
    n = str(name or "").strip()
    return len(n) >= 2 and n[0].isupper() and not any(w in GENERIC_WORDS for w in re.findall(r"[a-z']+", n.lower()))


def person_of(name):
    """Is this unit a person? False when its name says a Titan or a horse, True when it names a person (a character or a description
    such as "Garrison soldier"), None while it has no name. The unit pool has no stature field we know of, so this is the only
    signal that tells a person from a Titan."""
    if not name:
        return None
    return not NOT_A_PERSON_RX.search(str(name))


def name_info(addr):
    """(name, source) of a unit. The order of naming, strongest first:
      "manual"  the player said who it is (POST /name). An empty manual name means "an ordinary soldier, nobody special": the unit
                stays unnamed whatever else says
      "game"    the game's own name for the character (identity.py): a cast name, a proper name, or the kind of person the game
                gives ("Garrison Soldier"), and never anything the task text says against it
      "task"    the person the quest task names, for the unit at the objective marker (save_fields, only when the game gave no name)
      None      no name: the brain picks a kind of person from the label and the area
    The marker unit's task name is added by save_fields, so name_info never returns "task"."""
    if addr in manual:
        return (manual[addr] or None), ("manual" if manual[addr] else None)
    g = game_ids["by_unit"].get(addr)
    if g and g.get("name"):
        return g["name"], "game"
    return None, None


def name_of(addr):
    """The name of a unit, see name_info for the order."""
    return name_info(addr)[0]


# ---------------- memory ----------------
class ReloadClock:
    """The times of one wait for names after a load, so a live round can split scan time from waiting time. It is armed when the
    player is gone from memory (a load) or a game process starts, takes marks (the gameplay screen after a non gameplay one, the level
    table, units found by a scan, the first names) and gives one line for gamestate.log when names are served. Pure: callers pass the times."""

    def __init__(self):
        self.t, self.info, self.armed, self.other_seen = {}, {}, False, False

    def arm(self, now, why):
        if not self.armed:
            self.t, self.info, self.armed, self.other_seen = {"lost": now}, {"why": why}, True, False

    def mark(self, name, now, **info):
        if self.armed and name not in self.t:
            self.t[name] = now
            self.info.update(info)

    def screen(self, now, kind):
        """The screen reading: the first gameplay one after a reading that was not gameplay is the level loaded."""
        if not self.armed:
            return
        if kind != "gameplay":
            self.other_seen = True
        elif self.other_seen:
            self.mark("screen", now)

    def named(self, now, named, units_n):
        """First names served: the log line, and the clock is off until the next load. None while nobody has a name."""
        if not self.armed or named <= 0:
            return None
        self.mark("named", now)
        t0 = self.t["lost"]
        parts = ["%s %.2f s" % (label, self.t[k] - t0) for k, label in
                 (("screen", "gameplay screen at"), ("level", "level table at"), ("units", "units found at"), ("named", "first names at"))
                 if k in self.t]
        extra = []
        if "units" in self.t:
            extra.append("%.0f ms from the units to the names" % ((self.t["named"] - self.t["units"]) * 1000))
            extra.append("last scan %s ms (%s)" % (self.info.get("scan_ms", "?"), self.info.get("mode", "?")))
        if "screen" in self.t:
            extra.append("%+.2f s from the gameplay screen to the names" % (self.t["named"] - self.t["screen"]))
        line = "names back (%s), %d of %d units named, counted from the player gone: %s%s" % (
            self.info.get("why"), named, units_n, ", ".join(parts), (". " + ", ".join(extra)) if extra else "")
        self.armed = False
        return line


reload_clock = ReloadClock()
scan_log = {"empty": 0, "at": 0.0}   # unit scans that found nothing are logged at most every 10 s, with how many were left out


def remember_spot(spots, addrs):
    """The pool spots after a pool at addrs was found: newest first, at most POOL_SPOTS. A pool within SPOT_JOIN_BYTES of a remembered
    spot replaces that spot (the same place again moves it to the front)."""
    new = sorted(addrs)
    kept = [x for x in spots if x and abs(min(x) - new[0]) > SPOT_JOIN_BYTES]
    return ([new] + kept)[:POOL_SPOTS]


def _hms(t):
    return time.strftime("%H:%M:%S", time.localtime(t)) + ".%03d" % int((t % 1) * 1000)


def _wait_for(table, empty_s):
    """The seconds a schedule table (UNIT_NEAR_PASS_S, UNIT_EMPTY_SCAN_S) asks for after the pool was empty for empty_s."""
    for limit, wait in table:
        if limit is None or empty_s < limit:
            return wait


_perf_lock = threading.Lock()


def count_scan(mode, stats):
    """One memory scan done: the counters of /state perf (how many, how long, how much of the game was read)."""
    with _perf_lock:
        perf["scans"][mode] += 1
        ms_ = float(stats.get("scan_ms") or 0) + float(stats.get("list_ms") or 0)
        perf["scan_ms"] += ms_
        perf["scan_mb"] += stats.get("bytes", 0) / 2**20
        perf["scan_skipped_mb"] += stats.get("skipped_bytes", 0) / 2**20
        perf["scan_ws_ms"] += float(stats.get("ws_ms") or 0)
        perf["last_scan"] = {"mode": mode, "ms": round(ms_), "mb": round(stats.get("bytes", 0) / 2**20, 1),
                             "skipped_mb": round(stats.get("skipped_bytes", 0) / 2**20, 1), "at": time.time()}


def refresh_units(h, pid):
    """The cheap look at a pool that is known: read 32 MB each way around its units (a few milliseconds, no listing of the whole game) and
    add the units found there that are not in the pool yet (units spawned into it). It only ever ADDS: a unit that is gone is dropped by
    the memory loop's own check, and a pool that moved somewhere else is the job of the whole scan (loss or a loading card). Replaces the
    whole scan every 90 s that read all 8.6 GB. Returns True when units were added."""
    vt = aot_mem._exe_base(h) + aot_mem.FULL_UNIT_VT_RVA
    with lock:
        pool = list(units["addrs"])
    if not pool:
        return False
    stats = {}
    t0 = time.time()
    found = aot_mem.find_vt_instances(h, vt, stats=stats, hints=pool, near=UNIT_REFRESH_NEAR_BYTES, workers=QUICK_SCAN_WORKERS,
                                      cache=scan_cache, cache_age=NEAR_LIST_AGE_S)
    t1 = time.time()
    count_scan("refresh", stats)
    if stats.get("failed_reads") and stats.get("listing") == "cached":
        scan_cache.clear()
    fresh = [a for a in found if aot_mem.check_full_unit(h, a, vt) and not old_units.is_old(read_unit(h), a)]
    with lock:
        current = units["addrs"]
        added = sorted(set(fresh) - set(current))
        if not added or not current:
            units["refresh_due"] = t1 + UNIT_REFRESH_S
            return False
        new = sorted(set(current) | set(added))
        spots = remember_spot([list(x) for x in (units.get("spots") or [])], new)
        units.update(addrs=new, spots=spots, hint=[a for x in spots for a in x], hint_n=len(new), refresh_due=t1 + UNIT_REFRESH_AGAIN_S)
    log("unit refresh near: %d unit%s added to the pool (now %d), %d ms, %.0f MB read" % (
        len(added), "" if len(added) == 1 else "s", len(new), round((t1 - t0) * 1000), stats.get("bytes", 0) / 2**20))
    units_wake.set()
    return True


def rescan(h, pid, mode="full", cancel=None):
    """Find the unit pool by its vtable. Names come back after a level load only once this has seen the new units, so it is the
    wait after a load (live round L20: 4.6 s with the old single thread scan, L22: 2.1 to 3.7 s). A scan that found a different pool
    of units is followed by another one UNIT_CONFIRM_S later, so units that were still spawning do not wait for the 90 s rescan.
    mode "full": read everything. "quick": read where the pool stood last time first (when it stood anywhere) and stop as soon as
    the player and enough valid units are found: as many as the last pool held, or, since L34, the player and half of them (at least
    UNIT_EARLY_MIN_UNITS), so a smaller pool than the last one, or the first pool of a game process, ends the scan early too (the full
    scan follows UNIT_CONFIRM_S later). cancel: an Event, set when the scan was made useless (a load, the HUD of a new level): the scan
    stops at its next chunk and publishes nothing. "near": only read near where the pool
    stood (64 MB around the last spot, 16 MB around the three spots before), a few milliseconds, and change nothing unless that
    already finds a whole pool. "cap": the first CAP_BYTES of the quick scan's order, the same rule. Hints, caps and early stops only
    reorder the reads or add early passes: a whole scan always follows. "refresh": see refresh_units, only looks for units added to a
    pool that is already known. Every scan that finds units is timed in gamestate.log. A scan that ends while another scan published a
    pool meanwhile keeps that pool's units that are still valid, it never replaces them with what it saw (L23b: a result of 0 units, or
    of the old pool only, overwrote the new pool a near pass had just found)."""
    if mode == "refresh":
        return refresh_units(h, pid)
    vt = aot_mem._exe_base(h) + aot_mem.FULL_UNIT_VT_RVA
    with lock:
        spots = [list(x) for x in (units.get("spots") or [])]
        if not spots and units.get("hint"):
            spots = [list(units["hint"])]
        expected, hint_sizes = int(units.get("hint_n") or 0), list(units.get("hint_sizes") or [])
        previous = units["addrs"]
        was = len(previous)
    hint = spots[0] if spots else []
    older = [a for x in spots[1:] for a in x]
    checked, left_out_old = {}, [0]

    def valid(a):
        if a not in checked:
            checked[a] = aot_mem.check_full_unit(h, a, vt)
            if checked[a] and old_units.is_old(read_unit(h), a):
                checked[a], left_out_old[0] = None, left_out_old[0] + 1
        return checked[a]

    def enough(found):
        good = [a for a in found if valid(a)]
        return expected > 0 and len(good) >= expected and any(valid(a)[2] for a in good)

    early_need = max(UNIT_EARLY_MIN_UNITS, int(math.ceil(expected * UNIT_EARLY_SHARE)))

    def enough_quick(found):
        """A pool of the same size as the last one is whole (the old rule). Otherwise the player and half the last pool's units, at least
        UNIT_EARLY_MIN_UNITS, are a pool well enough to name people with: the scan that confirms it follows. Near and capped passes keep
        the strict rule above, they take only a whole pool."""
        good = [a for a in found if valid(a)]
        if not good or not any(valid(a)[2] for a in good):
            return False
        return (expected > 0 and len(good) >= expected) or len(good) >= early_need

    kw = dict(cache=scan_cache, cancel=cancel)
    if mode == "quick":
        kw.update(enough=enough_quick, workers=QUICK_SCAN_WORKERS)     # also with no spot known: the first pool of a game process
        if hint:
            kw.update(hints=hint, extra_hints=older, hint_sizes=hint_sizes)
    elif mode != "full" and hint:
        kw.update(hints=hint, extra_hints=older, hint_sizes=hint_sizes, enough=enough, workers=QUICK_SCAN_WORKERS)
        if mode == "near":
            kw.update(near=aot_mem.NEAR_BYTES, extra_near=aot_mem.NEAR_EXTRA_BYTES, cache_age=NEAR_LIST_AGE_S)
        elif mode == "cap":
            kw.update(cap_bytes=aot_mem.CAP_BYTES, cache_age=CAP_LIST_AGE_S)
    elif mode in ("near", "cap"):
        return False             # nothing to look near
    else:
        # the level is on and its people are known already, nobody waits for this one. At full speed it took up to a third of the frame rate for its 1 to 2 s
        # (stand-in game on 6 cores: frames 20 percent longer, 53 with every core busy, now 5 and 13, and the scan takes about 5 s)
        kw.update(workers=1, rest=1.0)
    stats = {}
    t0 = time.time()
    found = aot_mem.find_vt_instances(h, vt, stats=stats, **kw)
    t1 = time.time()
    count_scan(mode, stats)
    if stats.get("cancelled") or (cancel is not None and cancel.is_set()):
        with _perf_lock:
            perf["scans_cancelled"] += 1
        log("unit scan %s cancelled after %d ms (%d of %s chunks, %.0f MB read): a new level made it useless, a fresh one follows" % (
            mode, round((t1 - t0) * 1000), stats.get("chunks", 0), stats.get("planned_chunks", "?"), stats.get("bytes", 0) / 2**20))
        units_wake.set()         # memory_loop starts the next scan now
        return False             # nothing of it is published, whatever it saw was read before the level changed
    if stats.get("failed_reads") and stats.get("listing") == "cached":
        scan_cache.clear()       # a region of the listing could not be read: it is out of date, the next pass lists anew
    addrs = [a for a in found if valid(a)]
    partial = bool(stats.get("early"))
    if mode in ("near", "cap") and not (addrs and enough(found)):
        if mode == "cap":
            scan_log["capped"] = scan_log.get("capped", 0) + 1
        return False             # the pool is not there (yet): stay as we are, the whole scan is looking too
    if mode in ("full", "quick"):
        units["whole_end"] = t1
    scan_ms = int(round((t1 - t0) * 1000))
    # A pool another scan published meanwhile is checked BEFORE the lock is taken: reading the game's memory under the global lock would
    # hold up everything that wants the lock (the snapshot, the memory loop) while the game pages the memory in (a load on a busy PC)
    seen_pool = units["addrs"]
    seen_valid = [a for a in seen_pool if valid(a)] if seen_pool and seen_pool is not previous else []
    with lock:
        if mode in ("near", "cap") and units["addrs"]:
            return False         # a whole scan got there first
        published = units["addrs"]
        if published is not previous and published:
            # another scan published a pool while this one was reading (a near pass found the new pool, this whole scan started
            # before it was born and read the old place). What it published stays, as far as it is still readable: this result
            # (0 units, or only the old pool) must not wipe it out. The memory loop drops a unit that is gone by itself.
            keep = seen_valid if published is seen_pool else [a for a in published if valid(a)]
            if not addrs and keep:
                return False     # this scan saw nobody, the pool of the other scan stands as it is
            addrs = sorted(set(addrs) | set(keep))
        changed = set(addrs) != set(units["addrs"])
        update = dict(addrs=addrs, vt=vt, pid=pid, quick=False)
        if addrs and (changed or partial):
            update["whole_due"] = t1 + UNIT_CONFIRM_S     # a different pool, or a scan that stopped early: one whole scan checks it soon
        elif addrs and not (units.get("whole_due") is not None and units["whole_due"] >= t0):
            update["whole_due"] = None                    # this scan was a whole one and nothing asked for another one while it read
        elif not addrs:
            update["whole_due"] = None
        update["refresh_due"] = t1 + UNIT_REFRESH_S
        if addrs:
            new_spots = remember_spot(spots, addrs)
            update.update(spots=new_spots, hint=[a for x in new_spots for a in x], hint_n=len(addrs),
                          hint_sizes=list(stats.get("hit_region_sizes") or hint_sizes))
        units.update(update)
        units["empty_scan_end"] = t1
        if addrs and (changed or not was):
            # only a scan that brought a different pool (or the first one after a load) is "the units found". A confirm scan that
            # re-reads the old pool in the middle of a load would otherwise be marked first (L23: "30642 ms from the units to the names")
            reload_clock.mark("units", t1, scan_ms=scan_ms, mode=mode)
    # one line per scan. A scan that finds nothing again and again (a load, a title screen) is logged only every 10 s, with the count
    if addrs or was or t1 - scan_log["at"] >= 10.0:
        left_out, scan_log["empty"], scan_log["at"] = scan_log["empty"], 0, t1
        capped, scan_log["capped"] = scan_log.get("capped", 0), 0
        log("unit scan %s: start %s end %s, %d ms (region listing %s ms, %s), %d units (was %d), %s regions, %s of %s chunks, %.0f MB read%s%s%s%s" % (
            mode, _hms(t0), _hms(t1), scan_ms, stats.get("list_ms", "?"), stats.get("listing", "?"), len(addrs), was, stats.get("regions", "?"),
            stats.get("chunks", "?"), stats.get("planned_chunks", "?"), stats.get("bytes", 0) / 2**20,
            # where in the plan the first copy lay (a live round reads this to see whether a pool was near the front), and the copies of
            # the unit vtable that were not valid units (a pool that is allocated before its units are filled in shows up here first)
            ", first copy after %s chunks (%s MB), %d vtable copies of which %d valid units, region sizes of the copies %s MB" % (
                stats.get("first_hit_chunks"), stats.get("first_hit_mb"), len(found), len(addrs),
                [round(s / 2**20) for s in stats.get("hit_region_sizes", [])]) if found else "",
            (", stopped early, the whole scan follows in %.0f s" % UNIT_CONFIRM_S if partial else "")
            + (", %d units of the level before left out" % left_out_old[0] if left_out_old[0] else ""),
            ", %d scans without units left out" % left_out if left_out else "",
            ", %d capped passes without a pool before this" % capped if capped else ""))
    else:
        scan_log["empty"] += 1
    if changed:
        log("units %d (was %d)" % (len(addrs), was))
    restore_names(addrs)    # the first scan of a game process: names kept by the last run of this service come back
    persist_names()         # ... and a unit that left the pool is dropped from the file
    units_wake.set()        # memory_loop reads the new units now
    return bool(addrs)


def rescan_async(h, pid, mode="full", cancel=None):
    """rescan on its own thread (memory_loop keeps reading the known units meanwhile). A failure waits the usual 90 s."""
    try:
        rescan(h, pid, mode, cancel)
    except Exception as exc:
        log("units rescan failed: %s" % exc)
        units["whole_due"] = None                    # a failed scan is not repeated every pass: the loss and load triggers ask again
        units["refresh_due"] = time.time() + UNIT_REFRESH_S
        units["empty_scan_end"] = time.time()
    finally:
        units["busy"] = False
        units_wake.set()                             # the loop does not finish its sleep before it starts the next scan


def start_scan(h, pid, mode):
    """A whole scan beside the 0.3 s reads (one at a time). It gets an Event that cancel_scan can set."""
    if units.get("busy"):
        return False
    units["busy"] = True
    cancel = threading.Event()
    units.update(cancel=cancel, scan_start=time.time(), scan_mode=mode)
    threading.Thread(target=rescan_async, args=(h, pid, mode, cancel), daemon=True).start()
    return True


def cancel_scan(why):
    """Drop the scan that is reading now: a load made what it reads useless (the pool it looks for is gone, or the level it was started
    in is over). It stops at its next 16 MB chunk and publishes nothing (rescan), the next one starts at once. True when one was running.
    A near look (refresh) is a few milliseconds and is not cancelled."""
    ev = units.get("cancel")
    if not units.get("busy") or ev is None or ev.is_set() or units.get("scan_mode") == "refresh":
        return False
    ev.set()
    log("unit scan %s (started %s) dropped: %s" % (units.get("scan_mode"), _hms(units.get("scan_start") or time.time()), why))
    return True


SUPPORTED_EXE = {  # sha256 of AOT3.exe builds whose memory layout we know (the stock file: the fast path, no signature is read)
    "3882b93ad5047dcb2bf3f2c74914d35eb77ab0e505ce7372e7f38d2c9e2c6bd3": "full game (Steam, version 1.04 of 22 Dec 2026)",
}
PATCHED_LABEL = "full game, patched by another mod"
ADAPTED_LABEL = "full game, another version than these mods were made for (adapted by itself)"
# Where the game keeps what Game State reads, as (module, name, address name in a search result). On the known build the numbers in the
# modules stand. On another game version start_game puts the found ones in, and the known ones back for the next game process.
GAME_ADDRS = ((aot_mem, "FULL_UNIT_VT_RVA", "units.vtable"), (savestate, "ROOT_PTR_RVA", "save.root.ptr"), (memstate, "ROOT_PTR_RVA", "save.root.ptr"),
              (identity, "ROOT_RVA", "save.root.ptr"), (memstate, "SUBLOG_RVA", "subtitle.log.ptr"))
KNOWN_ADDRS = tuple(getattr(m, name) for m, name, _ in GAME_ADDRS)
EXE_STATUS_FILE = os.path.join(DATA, "gamestate-exe.json")   # the result of the exe check, for AOT3 Support (beside /health)
_hash_cache = {}
exe_state = {"rep": None}    # the exeguard.Report of the game process memory_loop reads, None while there is none


def exe_path(pid):
    k32 = ctypes.WinDLL("kernel32")
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        buf, n = ctypes.create_unicode_buffer(1024), ctypes.c_ulong(1024)
        ok = k32.QueryFullProcessImageNameW(ctypes.c_void_p(h), 0, buf, ctypes.byref(n))
        return buf.value if ok else None
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def exe_build(pid):
    """(sha256, label or None). Hashing runs once per exe file version."""
    path = exe_path(pid)
    if not path:
        return None, None
    st = os.stat(path)
    key = (path, st.st_size, st.st_mtime)
    if key not in _hash_cache:
        d = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                d.update(chunk)
        _hash_cache[key] = d.hexdigest()
    sha = _hash_cache[key]
    label = next((v for k, v in SUPPORTED_EXE.items() if sha.startswith(k)), None)
    return sha, label


def exe_check(h, pid):
    """The exeguard.Report for the game process. The stock file (whole file sha256 known) is the fast path: every feature on, no
    signature read. Any other exe, for example one patched by Infinite ODM Gas or the ultrawide patch, is checked place by place
    in the memory of the process (the file on disk when memory cannot be read), see exeguard.py and exe_sites.py. Another game version
    is read where AOT3 Hook found the same places in it (exeguard.check_other_build)."""
    sha, label = exe_build(pid)
    if label:
        rep = exeguard.stock_report(sha, label)
    else:
        base = aot_mem._exe_base(h)
        rep = exeguard.check_memory(lambda addr, n: ms.read(h, addr, n), base)
        if rep.build == "unreadable":
            path = exe_path(pid)
            if path:
                rep = exeguard.check_file(path)
        if rep.build == "differs" and rep.source == "memory":
            rep = exeguard.check_other_build(lambda rva, n: ms.read(h, base + rva, n), base, exe_path(pid), DATA, rep.why)
        rep.sha256 = sha
        rep.label = (ADAPTED_LABEL if rep.build == "adapted" else PATCHED_LABEL) if rep.build_ok else None
    return rep


def use_addrs(rep):
    """Puts the addresses of this game process in place (GAME_ADDRS). One that was not found becomes None, and what reads it is off."""
    for (module, name, what), known in zip(GAME_ADDRS, KNOWN_ADDRS):
        setattr(module, name, rep.addr(what, known))


def exe_allows(feature):
    """True when the exe check of the running game switched `feature` on (see exeguard.FEATURE_BITS)."""
    rep = exe_state["rep"]
    return bool(rep and rep.has(feature))


def write_exe_status(rep, pid):
    """data folder\\gamestate-exe.json: what the exe check found, with the exe's size and write time (a status of an older exe is
    ignored by AOT3 Support). Never raises."""
    try:
        path = exe_path(pid)
        doc = dict(rep.as_dict(), sha256=rep.sha256, label=rep.label, pid=pid, time=int(time.time()), exe_path=path)
        if path:
            st = os.stat(path)
            doc["exe_size"] = st.st_size
            doc["exe_mtime"] = (st.st_mtime_ns // 100) + 116444736000000000   # FILETIME, the same unit the plugins write
        os.makedirs(os.path.dirname(EXE_STATUS_FILE), exist_ok=True)
        tmp = EXE_STATUS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=1)
        os.replace(tmp, EXE_STATUS_FILE)
    except Exception as exc:
        log("exe status file not written: %s" % exc)


def confirm_units(h, rep, pid, me_addr, me, others, now=None, signed=1):
    """The units of this pass as they may be used: (me, others). On the known game version always as they are. In another one nothing is given
    until the running game confirmed what is read there (liveproof.py). A change is logged and written for AOT3 Support.
    signed: how many units of the pool have the player sign."""
    proof = rep.live if rep is not None else None
    if proof is None:
        return me, others
    chain = identity.Chain(lambda addr, size: ms.read(h, addr, size), aot_mem._exe_base(h))
    if proof.feed(chain, me_addr, me, time.time() if now is None else now, [(a, r[0]) for a, r in others], signed):
        log("units in this game version: %s%s, the slot field %s, Titans %s" % (
            proof.state, " (%s)" % proof.why if proof.why else "", proof.slot.state, proof.titans))
        publish_exe(rep, pid)
    return (me, others) if proof.ok else (None, [])


def live_gas(h, rep, pid, me_addr, now=None):
    """The gas of the player unit (memstate.read_gas), in another game version only when the numbers around it are the ones that belong there."""
    rd = lambda addr, size: ms.read(h, addr, size)
    proof = rep.live if rep is not None else None
    if proof is not None:
        before = proof.gas.state
        ok = proof.gas_ok(rd, me_addr, time.time() if now is None else now)
        if proof.gas.state != before:
            log("the gas in this game version: %s" % proof.gas.state)
            publish_exe(rep, pid)
        if not ok:
            return None
    return memstate.read_gas(rd, me_addr)


def publish_exe(rep, pid):
    with lock:
        S["exe"] = rep.as_dict()
    write_exe_status(rep, pid)


def make_save_reader(h, exe, full_game):
    """The save root reader for this game process, or None when the exe is not one whose root pointer was checked: the exe check
    (exe_check) says whether the "save" feature is on (the stock file, or a patched exe whose patch spots match). The bond table
    is read only with the "bonds" feature. `exe` may also be the sha256 text of the file (older callers): the stock hash then
    decides. full_game: the process is AOT3.exe."""
    if not full_game:
        return None
    if isinstance(exe, str) or exe is None:
        if not savestate.supported(exe):
            return None
        return savestate.SaveRoot(lambda addr, size: ms.read(h, addr, size), aot_mem._exe_base(h))
    if not exe.has("save"):
        return None
    return savestate.SaveRoot(lambda addr, size: ms.read(h, addr, size), aot_mem._exe_base(h), bonds=exe.has("bonds"))


def make_screen_reader(h, exe, full_game):
    """The screen kind reader (memstate.ScreenMemory) for this game process, or None. It reads the same root as the save reader, so it
    is made on the same terms: the stock exe, or a patched one whose "save" spots still match. Without it the kind is "unknown"."""
    if not full_game:
        return None
    if isinstance(exe, str) or exe is None:
        if not savestate.supported(exe):
            return None
    elif not exe.has("save"):
        return None
    read = lambda addr, size: ms.read(h, addr, size)
    known = not isinstance(exe, str) and exe is not None and exe.live is None and exe.has("identity")      # else nobody can say who leads the player
    led = identity.Chain(read, aot_mem._exe_base(h)).led if known else None
    return memstate.ScreenMemory(read, aot_mem._exe_base(h), clock=time.time, every=KIND_READ_S, led=led)


def file_mod_names(names, pid):
    """The name table of this game process: the stock one, or (a file mod renames people) the names the game really has, read through the
    same layering the Mod Loader serves (namelayer.py). Never raises: whatever fails leaves the stock table."""
    try:
        exe = exe_path(pid) if pid else None
        if not exe:
            return names
        got = namelayer.read_names(os.path.dirname(exe), exe)
        if got is None:
            return names
        if all(got["labels"].get(k) == v for k, v in names.labels.items()):
            return names      # every stock label is there as it was (a new record or two at the end changes no name)
        log("names: the game's name table differs from the stock one, read from %s (%d records, %d copies of the table)" % (
            got["source"], got["records"], got["layers"]))
        return names.with_labels(got["labels"], got["source"])
    except Exception as exc:
        log("names: the file mod layering could not be read (%s), stock names stay" % type(exc).__name__)
        return names


def make_identity_reader(h, rep, mem_ok, pid=None):
    """The identity reader for this game process (and the status /state shows), or None. It runs only when the unit pool is read and
    the patch spot check switched the "identity" feature on, that is the stock exe or a patched one whose identity.actor spot,
    unit vtable and save root accessor still match. Otherwise Game State names units from the quest task or by a kind, and says why."""
    if not mem_ok:
        game_ids.update(reader=None, by_unit={}, status={"on": False, "why": "the unit pool is not read", "units": 0, "identified": 0})
        return None
    if not rep.has("identity"):
        why = rep.why_off("identity")
        game_ids.update(reader=None, by_unit={}, status={"on": False, "why": why, "units": 0, "identified": 0})
        return None
    reader = identity.IdentityReader(lambda addr, size: ms.read(h, addr, size), aot_mem._exe_base(h),
                                     names=file_mod_names(identity.NameTable.load(), pid), live=rep.live,
                                     ahead=None if rep.live else lambda pieces: ms.read_ahead(h, pieces, keep=True))
    game_ids.update(reader=reader, by_unit={}, logged=None, status={"on": True, "why": None, "units": 0, "identified": 0})
    return reader


def identity_pass(reader, me_addr, me, others, now=None):
    """One identity read for the units of this memory pass: stores the answer for name_of and the /state status. Never raises (a read
    that fails leaves the units unnamed by the game this pass)."""
    try:
        units_in = [(a, r[0], False) for a, r in others] + ([(me_addr, me[0], True)] if me else [])
        ids = reader.read(units_in)
        st = dict(reader.status, on=True, why=None)
        game_ids["player_hp"] = (st.get("player_hp"), time.time())
        game_ids.update(by_unit=ids, status=st)
        key = (st["identified"], st["units"], tuple(st.get("unknown_ids") or ()))
        now = time.time() if now is None else now
        if key != game_ids["logged"] and (game_ids["logged"] is None or now - game_ids.get("logged_at", 0) >= 30.0):
            game_ids.update(logged=key, logged_at=now)
            log("identity: %d of %d units named by the game%s%s" % (
                st["identified"], st["units"], ", not read: %s" % st["rejected"] if st["rejected"] else "",
                ", name ids without text: %s" % list(st["unknown_ids"]) if st.get("unknown_ids") else ""))
    except Exception as exc:
        game_ids.update(by_unit={})
        S["errors"].append("identity: %s" % exc)


_pid_watch = {"pid": None, "h": None, "k32": None}
_pid_lock = threading.Lock()


def _pid_k32():
    if _pid_watch["k32"] is not None:
        return _pid_watch["k32"]
    k = _pid_watch["k32"] = ctypes.WinDLL("kernel32")     # an instance of our own, so the argument types set here touch nobody else
    k.OpenProcess.restype = ctypes.c_void_p
    k.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    k.WaitForSingleObject.restype = ctypes.c_ulong
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    return k


def game_pid():
    """The game's process id, or None when it is not running. memscan.game_pid runs tasklist (a new process, about half a second
    measured 12 Dec 2026), far too slow for every 0.3 s pass of the memory loop. So the process found last is held by a SYNCHRONIZE
    handle, and while that handle is not signalled the game is still the same process and tasklist is not asked. memscan.game_pid
    raises SystemExit when the game is not running, which would end this thread quietly."""
    with _pid_lock:
        h = _pid_watch["h"]
        if h:
            k = _pid_k32()
            if k.WaitForSingleObject(h, 0) == 0x102:       # WAIT_TIMEOUT: still running
                return _pid_watch["pid"]
            k.CloseHandle(h)                               # ended (or the handle failed): look the game up again
            _pid_watch.update(pid=None, h=None)
        try:
            p = ms.game_pid()
        except SystemExit:
            return None
        h = _pid_k32().OpenProcess(0x100000, False, p) if p else None     # SYNCHRONIZE
        if h:
            _pid_watch.update(pid=p, h=h)
        return p


def bearing_of(yaw_deg, dx, dz):
    """Angle in degrees from the direction `yaw_deg` (atan2(x, z), 90 is +x) to the point (dx, dz) metres away. Positive is
    to the player's right (toward +z when looking along +x), negative to the left."""
    fx, fz = math.sin(math.radians(yaw_deg)), math.cos(math.radians(yaw_deg))
    return math.degrees(math.atan2(fx * dz - fz * dx, fx * dx + fz * dz))


def compute_world(me, others, camera, tracker, now, namer=lambda a: None):
    """The player and the characters around it from one memory pass.
    me = (pos_cm, (fx, fz), True) of the player unit, others = [(addr, (pos_cm, (fx, fz), False))], camera = the camera view from
    aot_cam (dict with "yaw_deg") or None, tracker = aim.AimTracker. Returns (player, chars, aim).
    `bearing_deg` of each character is measured from where the player looks (aim.py: the camera or the character's own
    facing, whichever was turned last), `bearing_facing_deg` from the player character's body facing alone and
    `bearing_camera_deg` from the camera alone (None while there is no camera reading). pick_target uses the two apart."""
    pos, (fx, fz), _ = me
    facing = round(math.degrees(math.atan2(fx, fz)), 1)
    cam_yaw = camera.get("yaw_deg") if camera else None
    yaw, source = tracker.update(now, facing, cam_yaw)
    player = {"pos": [round(float(v) / 100, 2) for v in pos], "facing_deg": facing}
    if cam_yaw is not None:
        player["camera_yaw_deg"] = cam_yaw
    chars = []
    for a, (cp, (cfx, cfz), _) in others:
        dx, dz, dy = (cp[0] - pos[0]) / 100, (cp[2] - pos[2]) / 100, (cp[1] - pos[1]) / 100
        chars.append({"unit": hex(a), "name": namer(a), "dist_m": round(math.hypot(dx, dz), 1),
                      "dy_m": round(dy, 1), "bearing_deg": round(bearing_of(yaw, dx, dz), 1),
                      "bearing_facing_deg": round(bearing_of(facing, dx, dz), 1),
                      "bearing_camera_deg": round(bearing_of(cam_yaw, dx, dz), 1) if cam_yaw is not None else None,
                      "rel": [round(dx, 2), round(dz, 2)], "pos": [round(float(v) / 100, 2) for v in cp],
                      "facing_deg": round(math.degrees(math.atan2(cfx, cfz)), 1)})
    chars.sort(key=lambda c: c["dist_m"])
    return player, chars, {"yaw_deg": round(yaw, 1), "source": source, "facing_deg": facing, "camera_yaw_deg": cam_yaw,
                           "camera_leads": tracker.camera_leads()}


def camera_now():
    """The camera view from the scan thread when it is fresh, else None (call with the lock held)."""
    c = S.get("camera")
    return c if c and time.time() - c["at"] <= CAMERA_FRESH_S else None


def start_game(h, p, first=True):
    """A game process was found: run the exe check and set up what it allows. Returns (mem_ok, saver, rep). mem_ok: the unit pool
    is read (the "units" feature, and the process is AOT3.exe). The camera and the aim need it too, the save root reader has its
    own feature ("save", and "bonds" for the bond table), so a patch that breaks one place switches off only what needs it."""
    rep = exe_check(h, p)
    use_addrs(rep)
    full = aot_mem.is_full_game(h)
    mem_ok = full and rep.has("units")
    if mem_ok and rep.build == "adapted":
        rep.live = liveproof.UnitProof()
    exe_state["rep"] = rep
    proc.update(h=h if mem_ok else None, pid=p if mem_ok else None)
    saver = make_save_reader(h, rep, full)
    screen_mem["reader"] = make_screen_reader(h, rep, full)
    speed_mem["reader"] = gamespeed.SpeedReader(lambda addr, size: ms.read(h, addr, size), aot_mem._exe_base(h)) if full and rep.has("speed") else None
    ident = make_identity_reader(h, rep, mem_ok, p)
    unit_list.update(reader=unitlist.UnitList(identity.Chain(read_unit(h), ident.chain.base), ident.chain.base + aot_mem.FULL_UNIT_VT_RVA) if ident else None,
                     rules=False, seen=0.0, alone=None, logged=None)
    set_names_session(process_key(p) if mem_ok else None)
    with lock:
        S["build"] = {"sha256": rep.sha256, "supported": mem_ok, "label": rep.label, "save_root": saver is not None,
                      "stock": rep.stock}
        S["exe"] = rep.as_dict()
        S["save"] = None
    quiet = rep.build == "unreadable" or rep.waiting
    if first or not quiet:                      # a retry that still has nothing to say stays quiet
        log("game pid %d build %s: %s" % (p, (rep.sha256 or "?")[:12], rep.summary()))
        for name, rva, why in rep.bad:
            log("patch spot %s (rva 0x%x) differs: %s" % (name, rva, why))
        if rep.build_ok and rep.features_off():
            log("features off: %s" % ", ".join("%s (%s)" % (n, exeguard.FEATURE_TEXT[n]) for n in rep.features_off()))
        if rep.build == "adapted":
            for n in rep.features_off():
                log("%s is off in this game version: %s" % (n, rep.why_off(n)))
        if mem_ok:
            ist = game_ids["status"]
            log("identity (the game's own names for characters) is %s" % ("on" if ist["on"] else
                "off: %s. Characters are named from the quest task or by a kind" % ist["why"]))
    if rep.build != "unreadable" and (first or not quiet):
        write_exe_status(rep, p)
    return mem_ok, saver, rep


def pool_signature(me_addr, me, others):
    """Where every unit of the pool stands and faces, as one comparable value (None while the player is not read)."""
    if not me:
        return None
    rows = [(a, tuple(float(v) for v in r[0]), tuple(r[1])) for a, r in others] + [(me_addr, tuple(float(v) for v in me[0]), tuple(me[1]))]
    return tuple(sorted(rows))


class StaleWatch:
    """A pool whose units have not moved at all for minutes may be a dead copy that is still readable (a level was loaded and the old
    pool stayed in memory) with the live pool somewhere else. update(signature, now) is True when the signature has not changed for the
    current step of `steps` (120 s, then 300, 900 and 1800 s: a player who stands still in a quiet place is checked rarely and a
    live pool changes all the time). The caller then asks for one whole scan."""

    def __init__(self, steps=STALE_STEPS_S):
        self.steps = steps
        self.reset()

    def reset(self):
        self.sig, self.since, self.step, self.last_step_s = None, None, 0, 0.0

    def update(self, sig, now):
        if sig is None:
            self.sig, self.since, self.step = None, None, 0
            return False
        if sig != self.sig or self.since is None:
            self.sig, self.since, self.step = sig, now, 0
            return False
        limit = self.steps[min(self.step, len(self.steps) - 1)]
        if now - self.since < limit:
            return False
        self.last_step_s, self.step, self.since = limit, self.step + 1, now
        return True


stale = StaleWatch()
# After several hub reloads in one game process /state named the units (identity read them) but "player" stayed empty for
# minutes. The pool was alive, so none of the loss triggers fired (those need a unit of the pool to be gone), the near look only ADDS units
# within 32 MB of the pool, and the stale watch is blind while there is no player (its signature is None). The player unit of the new level
# lived outside the pool this service held. This watch counts the time a live pool has no player unit and asks for a whole scan (a few
# seconds, then with growing pauses), which finds the unit wherever it is and adds it to the pool.
no_player = StaleWatch(NO_PLAYER_STEPS_S)
old_units = oldunits.OldUnits()     # the units of the level before, told apart from the ones of the level on screen
OLD_LOOK_S = 1.0                    # with a player: how often the units put aside are looked at again (without one: every pass)


def read_unit(h):
    return lambda addr, size: ms.read(h, addr, size)


def sort_old_units(h, me, me_addr, others, now, listed=False):
    """What the title and the loads leave behind (oldunits.py), once per pass of memory_loop. Returns the other units without the ones of the
    level before.
    While a title or a load shows: the units that are still readable are copied. The pool stays as it is, an empty one would start scans.
    When the level shows and no unit has the player sign: the pool is the old one. It is dropped and the search for a new level starts at
    once, as if the old units had gone away by themselves. With a player in the pool only the old ones among the others are dropped.
    In the level: a unit that rests while the game runs is dead and leaves the pool, one put aside that changes lives after all and comes back.
    listed: the pool is the game's own list, which holds nobody of the level before. Only the last rule is left."""
    if listed:
        old_units.shown = False
    if old_units.away is None and not old_units.shown and not old_units.copies and not old_units.back and not (me is not None and others):
        return others
    read = read_unit(h)
    if me is None and others and not listed:
        old_units.put_aside(read, [a for a, _ in others], now)
    if old_units.away is not None:
        return others
    if old_units.shown or (not listed and me is None and others and old_units.copies and all(old_units.is_old(read, a) for a, _ in others)):
        old_units.shown = False
        no_player.reset()
        if me is None and others:
            with lock:
                units.update(addrs=[], whole_due=None, quick=False, empty_since=now, empty_scan_end=0.0, hud_restart_t=now, scan_now=True)
            reload_clock.t.pop("units", None)
            log("a level shows and none of the %d units known is the player: they are from the level before and put aside, a fresh search starts now" % len(others))
            cancel_scan("it may have read before the level was there")
            units_wake.set()
            return []
    back = old_units.changed(read, now, 0.0 if me is None else OLD_LOOK_S, me_addr if me is not None else None, [a for a, _ in others])
    # on every pass, not only when the level begins to show: a unit can die in the middle of it, and one that came back by mistake rests again
    left = {a for a, _ in others if a not in back and old_units.is_old(read, a)}
    if left:
        with lock:
            units["addrs"] = [a for a in units["addrs"] if a not in left]
        log("%d units that rest are put aside, %d stay" % (len(left), len(others) - len(left) + (me is not None)))
        others = [x for x in others if x[0] not in left]
    if back:
        vt = aot_mem._exe_base(h) + aot_mem.FULL_UNIT_VT_RVA
        live = [(a, r) for a, r in ((a, aot_mem.check_full_unit(h, a, vt)) for a in list(back)) if r]
        if me is not None or any(r[2] for _, r in live):
            old_units.back = []
            with lock:
                new = sorted({a for a, _ in live} - set(units["addrs"]))
                if new:
                    units.update(addrs=sorted(set(units["addrs"]) | set(new)), vt=vt, scan_now=False)
                    if units.get("whole_due") is None and me is None:
                        units["whole_due"] = now + UNIT_CONFIRM_S
            if new:
                log("%d units that were put aside move again and are back in the pool (now %d)" % (len(new), len(units["addrs"])))
                units_wake.set()
    return others


# The game's own list of units (unitlist.py). While it can be read nothing searches the game's memory for them. rules: the pool is the list now,
# seen: when the list last held somebody, logged: the last thing said about it.
unit_list = {"reader": None, "rules": False, "seen": 0.0, "alone": None, "logged": None, "table": 0}
# table: the level in which the game keeps no units while its actor table holds the player (the opening of a new game), else 0
LIST_HOLD_S = 3.0           # an empty list, or one that cannot be read, keeps the units it gave this long (a load, the game writing it),
#                             and an empty one beside a level that shows is believed this long (alone: since when)


def take_list(h, pid, now):
    """The pool of this pass from the game's own list of units. False: the search has to find the units, because the list cannot be read, or
    because a level shows and the list holds nobody for LIST_HOLD_S. On the title and in a load an empty list is the truth."""
    reader = unit_list["reader"]
    got = reader.read() if reader is not None else None
    if got:
        unit_list["seen"] = now
    elif unit_list["rules"] and now - unit_list["seen"] < LIST_HOLD_S:
        return True
    if got or (screen_mem["reader"] is not None and screen_last["kind"] not in memstate.LEVEL_SCREENS):
        unit_list["alone"] = None
    elif got is not None:
        unit_list["alone"] = unit_list["alone"] or now
        if now - unit_list["alone"] >= LIST_HOLD_S and not table_level(reader.level):
            got = None
    if got or unit_list["table"] != getattr(reader, "level", 0):
        unit_list["table"] = 0
    why = "read" if got else "table" if unit_list["table"] else "empty" if got is not None else "not read"
    if reader is not None and why != unit_list["logged"]:
        unit_list["logged"] = why
        log("the game's own list of units: %s" % ("%d units" % len(got) if got else "nobody, the actor table says who is there" if unit_list["table"] else "nobody, no level shows" if got is not None else "it says nothing, the search looks for them"))
    if got is None:
        unit_list["rules"] = False
        return False
    read = read_unit(h)
    pool = [a for a in got if not old_units.is_old(read, a)]
    with lock:
        before = units["addrs"]
        if pool != before or not unit_list["rules"]:
            units.update(addrs=pool, vt=reader.vtable, pid=pid, whole_due=None, quick=False, scan_now=False, empty_since=None)
            if pool:
                units.update(hint=pool, hint_n=len(pool), spots=remember_spot([list(x) for x in units.get("spots") or []], pool))
    if not unit_list["rules"]:
        unit_list["rules"] = True
        cancel_scan("the game's own list of units says who is there")
    if pool and not before:
        reload_clock.mark("units", now, scan_ms=0, mode="list")
    if pool:
        restore_names(pool)
    return True


def table_level(level):
    """True in a level without units whose actor table holds the player. No search of the memory finds anybody there."""
    ident = game_ids["reader"]
    if level and unit_list["table"] != level and ident is not None and ident.people()[0] is not None:
        unit_list["table"] = level
    return bool(level) and unit_list["table"] == level


def player_by_place(others):
    """The unit (address, reading) that is the player when no unit has the sign, or None. The game takes the sign away with the first strike at a
    Titan, for up to a minute, while the player's own entry in its actor table stands exactly where the unit stands. By the place, not by the
    slot number: in the open land that number leads to somebody else. Exactly one unit may stand there. Not on the title, in a load, or before
    the units of the level before are sorted out."""
    ident = game_ids["reader"]
    if ident is None or not others or old_units.away is not None or old_units.shown:
        return None
    at = ident.chain.player_at()
    near = [(a, r) for a, r in others if identity.far_cm(at, r[0]) <= identity.POS_MATCH_CM] if at else []
    if len(near) != 1 or old_units.is_old(ident.chain.read, near[0][0]):
        return None
    return near[0][0], near[0][1][:2] + (True,)


def keep_world(held, alive, now):
    """True while a pass without a player keeps what the last good one gave (held: its player unit and time): a read that fails for a moment
    empties nothing. Not on the title, in a load, when the game says that no level runs, or when nobody of the level is left (alive: the units
    of this pass that may be used)."""
    return bool(held and alive) and old_units.away is None and game_ids["status"].get("level") is not False and now - held[1] < PLAYER_HOLD_S


def memory_loop():
    h, pid, mem_ok, saver, rep = None, None, False, None, None
    held = None         # (the player unit, when) of the last pass that had one
    retry_at = 0.0
    while True:
        try:
            p = game_pid()
            if not p:
                with lock:
                    S.update(game=False, player={}, characters=[], save=None, camera=None, aim=None)
                    S.pop("exe", None)
                exe_state["rep"] = None
                game_ids.update(reader=None, by_unit={}, status={"on": False, "why": "no game", "units": 0, "identified": 0})
                proc.update(h=None, pid=None)   # camera_loop sees this and starts over
                aimer.reset()
                target_keeper.forget()   # a held unit address means nothing in another game process
                talk.game_gone()
                live_reset()   # the game stopped: the lines, the gas and the area are forgotten
                screen_mem["reader"] = speed_mem["reader"] = None
                h, pid, saver, rep = None, None, None, None
                time.sleep(2)
                continue
            if p != pid:
                talk.game_gone()
                h, pid, held = ms.open_game(), p, None
                proc.update(h=None, pid=None)
                aimer.reset()
                target_keeper.forget()   # a held unit address means nothing in another game process
                live_reset()
                mem_ok, saver, rep = start_game(h, p)
                units.update(addrs=[], whole_due=None, refresh_due=0.0, hint=[], hint_n=0, hint_sizes=[], spots=[], quick=False, empty_since=None,
                             empty_scan_end=0.0, whole_end=0.0, scan_now=False, hud_restart_t=0.0)
                stale.reset()
                no_player.reset()
                old_units.reset()
                screen_last["load_t"] = None
                scan_cache.clear()
                reload_clock.arm(time.time(), "game started")
                retry_at = time.time() + 5.0
            elif rep is not None and rep.retry and time.time() >= retry_at:
                # the game was just starting and its image could not be read yet, or it is another game version and AOT3 Hook has not
                # written what it found in it (or found more meanwhile): look again, quietly
                mem_ok, saver, rep = start_game(h, p, first=False)
                retry_at = time.time() + 5.0
            if not mem_ok:
                # no unit pool (another game build, or a spot the pool needs differs): the save root may still be readable
                save = saver.read_state() if saver else None
                with lock:
                    S.update(game=True, player={}, characters=[], save=save, aim=None)
                time.sleep(1.0 if saver else 5)
                continue
            ms.read_ahead(h, ())    # after an error in the pass before
            units_wake.clear()      # a scan that finishes from here on cuts this pass's sleep short
            now = time.time()
            listed = take_list(h, pid, now)
            if listed:
                pass        # nothing to search for
            elif not units["addrs"]:
                # No units (a load, the first scan of a game process): a whole scan runs beside this loop, and meanwhile a cheap scan of
                # the memory near where the pool stood last time runs on every pass, because a pool that lands there is found within
                # milliseconds of its birth instead of when the whole scan comes round to it. A long empty stretch (a title screen) backs off.
                since = units.get("empty_since")
                if since is None:
                    since = units["empty_since"] = now
                hinted = bool(units.get("hint"))
                if hinted:
                    rescan(h, pid, "near")
                if not units["addrs"] and not units.get("busy"):
                    # a known pool means a load is going on: capped passes (the nearest 1.5 GB, a listing up to 2 s old) back to back and a whole
                    # scan every few seconds, no back off until the stretch is long. No pool ever seen (a title screen): whole scans, backing off
                    if not hinted:
                        mode, pause = "quick", _wait_for(UNIT_EMPTY_SCAN_S, now - since)
                    elif now - units.get("whole_end", 0.0) >= UNIT_WHOLE_EVERY_S:
                        mode, pause = "quick", _wait_for(UNIT_EMPTY_WHOLE_S, now - since)
                    else:
                        mode, pause = "cap", _wait_for(UNIT_EMPTY_CAP_S, now - since)
                    if units.get("scan_now"):
                        mode, pause = "quick", 0.0     # the HUD of a new level showed with no pool (note_screen_kind): a whole search now, no capped pass, no pause
                    if now - units.get("empty_scan_end", 0.0) >= pause and start_scan(h, pid, mode):
                        units["scan_now"] = False
            elif not units.get("busy"):
                # A known pool is not scanned on a timer any more (the whole scan every 90 s read 8.6 GB). A whole scan runs when it was asked for:
                # the pool lost units, a loading card was seen, a different pool is being confirmed, or nothing in it moved for minutes (stale).
                # Otherwise a cheap look near the pool every UNIT_REFRESH_S finds units that were added to it. Scans run beside the 0.3 s reads:
                # one takes 25 s and more, and live round L10 saw the player and everybody's bearing frozen that long while it ran in this loop
                due = units.get("whole_due")
                if due is not None and now >= due:
                    start_scan(h, pid, "quick" if units.get("quick") else "full")
                elif now >= units.get("refresh_due", 0.0):
                    units["refresh_due"] = now + UNIT_REFRESH_S      # also when the scan fails or finds nothing: no retry every pass
                    start_scan(h, pid, "refresh")
            if units["addrs"]:
                units["empty_since"] = None
                units["scan_now"] = False     # a pool was found, the HUD's request for a search is answered
            me, me_addr, others = None, None, []
            alive = []
            with lock:
                pool, vt = units["addrs"], units["vt"]
            if rep is None or rep.live is None:      # another game version proves itself with reads of the very moment
                ms.read_ahead(h, [(a, oldunits.UNIT_SIZE) for a in pool])     # every unit of this pass at once, dropped below
            for a in pool:
                r = aot_mem.check_full_unit(h, a, vt)
                if r:
                    alive.append(a)
                    if r[2]:
                        me, me_addr = r, a
                    else:
                        others.append((a, r))
            if me is None and (rep is None or rep.live is None or rep.live.ok):
                found = player_by_place(others)
                if found:
                    me_addr, me = found
                    others = [x for x in others if x[0] != me_addr]
            pool_died = False
            if len(alive) < len(pool) and not listed:
                with lock:
                    if units["addrs"] is pool:
                        if not alive:
                            units["addrs"] = []  # every unit is gone (a load): the passes for an empty pool take over
                            units["whole_due"] = 0.0
                            units["quick"] = True
                            pool_died = True
                        elif me is None or len(alive) * 2 <= len(pool):
                            units["whole_due"] = 0.0  # the player or half of the pool is gone: the pool may be somewhere else now
                            units["quick"] = True     # ... where the pool stood first, and no further than a whole pool
                        else:
                            # A few units left (died, despawned, left the area): drop them, and look near the pool soon for new ones. A whole scan for
                            # every unit that leaves would run all through a battle, where the frames matter most.
                            units["addrs"] = alive
                            units["refresh_due"] = min(units.get("refresh_due", 0.0), now + UNIT_REFRESH_AGAIN_S)
                            units["hint_n"] = len(alive)
            if pool_died:
                # a scan that was reading when the level went away (the whole scan a loading card asked for ran 11 s over the old pool in L34)
                # can only see the old level; the empty passes start a fresh one right away
                cancel_scan("the unit pool is gone, a load is going on")
            if alive and not listed and stale.update(pool_signature(me_addr, me, others), now):
                with lock:      # nothing moved for minutes: the pool may be a dead copy, look at the whole game once
                    if units["addrs"] is pool and units.get("whole_due") is None:
                        units["whole_due"] = now
                        units["quick"] = False
                log("unit pool did not change for %.0f s, a whole scan checks that it is the live one" % stale.last_step_s)
            others = sort_old_units(h, me, me_addr, others, now, listed)
            if old_units.away is not None or (alive and not units["addrs"]):
                pass        # a title or a load shows, there is no player to look for, or the pool was just dropped: the search runs already
            elif no_player.update("no player" if alive and me is None else None, now):
                with lock:      # units are alive but none is the player: it may live outside the pool, look at the whole game
                    if units["addrs"] is pool and units.get("whole_due") is None:
                        units["whole_due"] = now
                        units["quick"] = False
                if listed:
                    unit_list["reader"].distrust()
                    unit_list["seen"] = 0.0
                log("the pool of %d units has no player for %.0f s, a whole scan looks for it" % (len(alive), no_player.last_step_s))
            from_table = me is None and not alive and unit_list["table"] and game_ids["reader"] is not None and screen_last["kind"] in memstate.LEVEL_SCREENS
            if from_table:
                found, others = game_ids["reader"].people()
                me_addr, me = found or (None, None)
            player, chars, aim_now = {}, [], None
            me, others = (me, others) if from_table else confirm_units(h, rep, p, me_addr, me, others, signed=len(alive) - len(others))      # as they are, except in another game version
            confirmed = rep is None or rep.live is None or rep.live.ok
            if not confirmed:
                game_ids.update(by_unit={})
            elif from_table:
                game_ids.update(by_unit=game_ids["reader"].table_ids, status=dict(game_ids["reader"].status, on=True, why=None))
                game_ids["player_hp"] = (game_ids["reader"].status.get("player_hp"), time.time())
            elif game_ids["reader"] is not None:
                identity_pass(game_ids["reader"], me_addr, me, others)   # who each unit is, before the units are named below
            if me:
                with lock:
                    cam = camera_now()
                player, chars, aim_now = compute_world(me, others, cam, aimer, time.time(), name_of)
            held = (me, now) if me else held if keep_world(held, alive if confirmed else (), now) else None
            save = saver.read_state() if saver else None   # at most one small read a second, whatever this loop's pace
            with lock:
                S.update(game=True, save=save)
                if me or not held:
                    S.update(player=player, characters=chars, aim=aim_now)
            if me or not held:
                gas = live_gas(h, rep, p, me_addr) if me else None
                with lock:
                    S["gas"] = {"v": gas, "t": time.time()}
            titans_pass(held[0] if held and (rep is None or rep.live is None or rep.live.titans == liveproof.OK) else None)
            ms.read_ahead(h, ())
            if not me:
                reload_clock.arm(time.time(), "player gone")
            else:
                if game_ids["status"].get("level"):
                    reload_clock.mark("level", time.time())
                line = reload_clock.named(time.time(), sum(1 for c in chars if c.get("name")), len(chars) + 1)
                if line:
                    log(line)
            # sleep until the next pass, or until a scan has found units: they are read at once, not up to 0.3 s later
            units_wake.wait(0.3 if units["addrs"] or from_table else _wait_for(UNIT_NEAR_PASS_S, time.time() - (units.get("empty_since") or time.time())))
        except Exception as exc:
            S["errors"].append("memory: %s" % exc)
            log("memory error " + traceback.format_exc())
            h, pid = None, None
            time.sleep(3)


# ---------------- camera (aot_cam.py) ----------------
def player_cm_now():
    """The player unit position in cm as the unit pool has it (z with its +100000 offset), or None. Call without the lock."""
    with lock:
        pos = S["player"].get("pos") if S["player"] else None
    return [v * 100.0 for v in pos] if pos else None


CAMERA_TRUST_S = (10.0, 60.0)   # this long in play without an answer from the game's own camera, then the search looks for copies: before it ever gave one, after


def own_camera(way, me, now, playing):
    """(view or None, search). view: the camera from its own place in the game (unitlist.camera_address), when it looks at the player. search: True
    when that place says nothing for too long while the player plays, so the copies have to be looked for. way: {"good", "bad_s", "at"}, kept by the caller."""
    reader = unit_list["reader"]
    if reader is None:
        return None, True
    addr = unitlist.camera_address(reader.chain, identity.ROOT_RVA)
    view = aot_cam.check_pair(reader.chain.read, addr, me, aot_cam.FAST_NEAR_CM if way["good"] else aot_cam.NEAR_CM) if addr else None
    if view:
        way.update(good=True, bad_s=0.0, at=now)
        return dict(view, copies=1, live=True), False
    if playing and way["at"] is not None:
        way["bad_s"] += min(max(now - way["at"], 0.0), 1.0)
    way["at"] = now
    return None, way["bad_s"] >= CAMERA_TRUST_S[way["good"]]


def camera_loop():
    """Reads the camera about 3 times a second into S["camera"] from its own place in the game (own_camera). Only when that says nothing, it finds the camera pair copies in game memory (one scan of about a minute per game process, again when they are lost or stand still) and
    reads those. memory_loop turns that into the aim direction. The scan reads only resident
    pages (aot_cam.scan runs=), is not repeated every 20 s while it finds nothing (it waits twice as long each time,
    aot_cam.CameraTracker.gap_s) and runs only while a consumer read the state in the last CAMERA_DEMAND_S seconds.
    Its thread has the level of every other thread of the part (it was below them until 15 Dec 2026: a thread that holds the GIL and is
    kept off the CPU by a busy PC stops every other thread of the part, the HTTP answer too, see prototype dev gs_busy_stall.py)."""
    seen = None
    while True:
        try:
            h, pid = proc["h"], proc["pid"]
            if not h or not pid:
                seen = None
                with lock:
                    S["camera"] = None
                time.sleep(1.0)
                continue
            if pid != seen:
                camera_tracker.__init__()
                way = {"good": False, "bad_s": 0.0, "at": None}
                seen = pid
            me = player_cm_now()
            if me is None:      # a load or a menu: no player, nothing to anchor the camera to
                camera_tracker.level_gone()
                with lock:
                    S["camera"] = None
                time.sleep(0.5)
                continue
            rd = lambda a, n: ms.read(h, a, n)
            now = time.time()
            view, search = own_camera(way, me, now, screen_last["kind"] == "gameplay")
            if not search:
                with lock:
                    S["camera"] = dict(view, at=now) if view else None
                time.sleep(0.3)
                continue
            if camera_tracker.need_scan(now):
                if api_seen["t"] is None or now - api_seen["t"] > CAMERA_DEMAND_S:
                    time.sleep(1.0)     # nobody reads the state, so nobody needs the camera: no scan
                    continue
                t0 = time.time()
                cstats = {}
                if camera_tracker.lost():
                    log("the camera copies stand still for %.0f s of play, they belong to an older level: a new scan" % camera_tracker.silent_s)
                camera_tracker.scan_starts()
                addrs = aot_cam.scan(ms.block_reader(h), ms.regions(h), player_cm_now, stop=lambda: proc["pid"] != pid,
                                     runs=lambda a, n: aot_mem.resident_runs_or_none(h, a, n), stats=cstats, rest=1.0)    # it runs in the middle of a fight too, the frames go first
                camera_tracker.add(addrs, time.time())
                with _perf_lock:
                    perf["camera_scans"] += 1
                    perf["camera_scan_ms"] += (time.time() - t0) * 1000
                log("camera scan %.0f s, %d copies, %.0f MB read, %.0f MB not resident left out%s" % (
                    time.time() - t0, len(addrs), cstats.get("bytes", 0) / 2**20, cstats.get("skipped_bytes", 0) / 2**20,
                    "" if len(addrs) >= aot_cam.MIN_CANDS else ", next look in %.0f s" % camera_tracker.gap_s()))
                continue
            ms.read_ahead(h, [(a - aot_cam.CTX, 2 * aot_cam.CTX) for a in camera_tracker.cands if a >= aot_cam.CTX])
            view = camera_tracker.view(rd, me, now, playing=screen_last["kind"] == "gameplay")
            ms.read_ahead(h, ())
            with lock:
                S["camera"] = dict(view, at=now) if view else None
            time.sleep(0.3)
        except Exception as exc:
            S["errors"].append("camera: %s" % exc)
            log("camera error " + traceback.format_exc())
            time.sleep(3)


# ---------------- screen ----------------
# The screen kind (gameplay, dialogue, a menu, the title, a loading card), the area, the subtitles and the gas all come from the game's memory
# (memstate.py), read by kind_loop about four times a second (the gas by memory_loop with every unit pass). No picture of the game is taken
# and nothing is read from the screen. The task comes from the game's own mission text (mission_text.json) keyed on the mission id of the save
# root, see snapshot. Where the game cannot be read the kind is "unknown", which no mod takes for gameplay, and every other field is null.
KIND_POLL_S = 0.25      # kind_loop reads the state stack this often
KIND_READ_S = 0.2       # memstate.ScreenMemory reads memory at most this often
LINE_SHOW_S = 6.0       # a subtitle line is "on screen" (screen.last_line) this long after Game State first saw it in the game's log
LINES_KEPT = 12         # lines kept for /state "lines"
MARKER_PROVEN = False     # distance_m is told only once the HUD's objective marker record is found (L45: record 0 is not it)
NO_MARKER_STAGES = (30,) # stages whose objective marker is not found (L44: Corps Headquarters keeps the old field markers), distance_m is null there
GAS_FRESH_S = 2.0      # a gas reading older than this is not told (the unit pass stopped, or a load)
screen_mem = {"reader": None}   # the memstate.ScreenMemory of this game process, None without a game or on an exe that was not checked
speed_mem = {"reader": None}    # the gamespeed.SpeedReader of this game process, read only when somebody asks
kind_lock = threading.Lock()


def mark_demand(why="http", now=None):
    """A consumer read the state (GET /state, /characters, /target, POST /pause): the camera is looked for for the next
    CAMERA_DEMAND_S seconds."""
    now = time.time() if now is None else now
    api_seen["t"] = now


def screen_kind_reads():
    """How many times the state stack was read from memory (for /state perf)."""
    r = screen_mem["reader"]
    return r.reads if r is not None else 0


TITANS_EVERY_S = 1.0       # the Titan read walks the whole actor table, once a second is plenty for a fight sign
TITANS_FRESH_S = 3.0       # /state shows a Titan reading only this long
_titans = {"reader": None, "for": None, "at": 0.0}


def titans_pass(me, now=None):
    """Titans near the player (memstate.TitanReader on the identity reader's actor table chain), at most every TITANS_EVERY_S. Proven
    live in round 629 (the story battle). Never raises, a failed read leaves no reading."""
    now = time.time() if now is None else now
    if not memstate.TITANS_ON or now - _titans["at"] < TITANS_EVERY_S:
        return
    _titans["at"] = now
    ident = game_ids.get("reader")
    v = None
    try:
        if ident is not None:           # also without the player: a Titan that falls meanwhile still counts
            if _titans["for"] is not ident:
                _titans.update(reader=memstate.TitanReader(ident.chain), **{"for": ident})
            v = _titans["reader"].read(list(me[0]) if me else None)
            v = v if me else None
    except Exception as exc:
        S["errors"].append("titans: %s" % exc)
    with lock:
        S["titans"] = {"v": v, "t": now if v is not None else None}


def live_reset():
    """The game stopped or a new game process started: the lines, the gas and the area of the old one are forgotten."""
    with lock:
        S["subs"] = {"last": None, "t": None, "count": None}
        S["gas"] = {"v": None, "t": None}
        S["titans"] = {"v": None, "t": None}
        S["area"] = {"stage": None, "since": None}
        S["lines"] = []
        S["screen"] = {}


def take_lines(got, now):
    """Put what the subtitle log did (memstate.SubtitleLog.poll) into S. A load (the count starts over) forgets the lines of the level
    before. Lines that were already in the log when Game State first looked are context only: they are in "lines" but are never
    "on screen"."""
    if not got:
        return
    with lock:
        subs = S["subs"]
        if got["reset"]:
            S["lines"], subs["last"], subs["t"] = [], None, None
        for e in got["old"]:
            S["lines"] = (S["lines"] + [e["text"]])[-LINES_KEPT:]
        for e in got["new"]:
            S["lines"] = (S["lines"] + [e["text"]])[-LINES_KEPT:]
            subs["last"], subs["t"] = e, now
        subs["count"] = got["count"]


def take_stage(stage, now):
    """The stage byte of a reading (None when no level is loaded): remembers when it last changed."""
    with lock:
        area = S["area"]
        if area["stage"] != stage:
            area["stage"], area["since"] = stage, now


def update_kind(now=None):
    """Reads the screen kind from the game's memory (at most every KIND_READ_S), keeps it in S["mem"], and takes the subtitle log and the stage
    byte along. Tells what changes with the kind: the load clock (the gameplay screen after another one) and the unit scan trigger
    (note_screen_kind). Returns the screen fields: {"screen" (the name /state has always used), "kind" (the finer memory kind), "source",
    "menu"}. Never raises on a memory read, and a game that cannot be read gives "unknown", never "gameplay"."""
    now = time.time() if now is None else now
    reader = screen_mem["reader"]
    got_lines = None
    if reader is None:
        reading = {"kind": "unknown", "why": "the game state stack is not read (no game, or an exe that was not checked)", "at": now}
    else:
        with kind_lock:
            reading = reader.read_state()
            got_lines = reader.poll_lines() if reading.get("kind") not in ("boot", "unknown") else None
    fields = memstate.screen_fields(reading)
    if reader is None:
        fields["source"] = "none"
    legacy = fields["screen"]
    take_lines(got_lines, now)
    take_stage(reading.get("stage"), now)
    with lock:
        prev = S["mem"]
        S["mem"] = {"fields": fields, "reading": reading, "at": reading.get("at", now)}
        if not talk.holds_screen():     # a talk pause shows the game's pause menu: the screen stays what it was before, the pause is not the player's screen
            S["screen"] = dict(fields)
            S["updated"] = time.time()
    changed = prev is None or prev["fields"]["kind"] != fields["kind"]
    if changed:
        reload_clock.screen(now, legacy)
        note_screen_kind(legacy, now)
    return fields


def kind_loop():
    """Reads the screen kind from memory about four times a second, so that a level load, a menu or the title is noticed at once."""
    while True:
        try:
            update_kind()
            time.sleep(KIND_POLL_S)
        except Exception as exc:
            S["errors"].append("screen kind: %s" % exc)
            log("screen kind error " + traceback.format_exc())
            time.sleep(3)


def note_screen_kind(kind, now):
    """The screen kind of a reading. A loading card ("Next" on a profile or a story card, memstate.LOAD_KINDS) means a level was loaded
    and the unit pool may be a new one while the old one is still readable (after Return to Title Screen the old units stay in memory). One
    whole scan then looks for it, unless one ran in the last seconds anyway. Called when the kind changes, the card is the trigger of the
    first reading that shows it, not of every reading."""
    prev, screen_last["kind"] = screen_last["kind"], kind
    old_units.screen(kind)
    if kind in EMPTY_RESTART_KINDS and prev != kind:
        restart = False
        with lock:
            if not units["addrs"] and units.get("empty_since") is not None:
                # No pool and a level shows (a loading card, the HUD): the long back off of the title screen ends now, the empty scans
                # start over with their fast steps and the next one runs at once
                units.update(empty_since=now, empty_scan_end=0.0)
            if kind == "gameplay" and not units["addrs"] and now - units.get("hud_restart_t", 0.0) >= UNIT_HUD_RESTART_GAP_S:
                # The HUD of a level is up and no pool is known: the pool of this level exists now (L34: every scan that read before the card was
                # left saw nothing, the next load took the scan that happened to start after the birth plus the one in flight plus the pause
                # between whole scans). A scan in flight started before this moment may have passed the pool's place already: drop it and
                # search whole, now, once per load
                units.update(hud_restart_t=now, scan_now=True)
                restart = True
        if restart:
            cancel_scan("the HUD of a level shows and no pool is known, a fresh search starts now")
        units_wake.set()
    if kind not in memstate.LOAD_KINDS or prev in memstate.LOAD_KINDS:
        return False
    with lock:
        if not units["addrs"] or units.get("whole_due") is not None:
            return False        # no pool (the empty passes look for one, see above), or a whole scan is already asked for
        if now - units.get("whole_end", 0.0) < UNIT_LOAD_SCAN_GAP_S or now - (screen_last["load_t"] or 0.0) < UNIT_LOAD_SCAN_GAP_S:
            return False
        units.update(whole_due=now, quick=False)
        screen_last["load_t"] = now
    return True


def screen_live(kind_fields, mission, marker_cm, player, now):
    """The fields of the level that sit in `screen` beside the screen kind, all from game memory and the game's data: "objective" (the task of
    the mission text), "quest_title", "distance_m" (the marker minus the player), "last_line" (the newest subtitle while it is on screen) with
    "last_line_age_s", "last_line_sound", "last_line_kind" and "last_line_speaker" (always null: the shipped data has no speaker for a sound
    id), "gas" (0 to 1) and "player_hp" (0 to 1), all set only while the screen shows a level
    (gameplay or dialogue), on a menu, the title or a load they are null. "location" (the name of the stage, or null) is told on every
    screen where a level is loaded (a pause menu too), see take_stage.
    Returns (fields, stage): stage is memstate.area() of the stage byte, or None."""
    out = {"objective": None, "quest_title": None, "distance_m": None, "last_line": None, "last_line_age_s": None, "last_line_sound": None,
           "last_line_kind": None, "last_line_speaker": None, "gas": None, "player_hp": None, "location": None}
    with lock:
        area = dict(S["area"])
    stage = memstate.area(area.get("stage"))
    out["location"] = stage["name"] if stage else None
    if (kind_fields or {}).get("screen") not in memstate.LEVEL_SCREENS:
        return out, stage
    out["objective"] = (mission or {}).get("task")
    out["quest_title"] = (mission or {}).get("quest")
    # The marker the HUD shows is not found: record 0 was 828 m against the HUD's 1760 m in the field, 4283 m against 5 m at Corps
    # Headquarters and 5217 m against 180 m in Trost. A wrong distance is worse than none, so distance_m stays null until it is.
    if MARKER_PROVEN and not (stage and stage.get("stage") in NO_MARKER_STAGES):
        out["distance_m"] = savestate.marker_distance_m(marker_cm, (player or {}).get("pos"))
    with lock:
        subs, gas = dict(S["subs"]), dict(S["gas"])
    last = subs.get("last")
    if last and subs.get("t") is not None and 0 <= now - subs["t"] <= LINE_SHOW_S:
        out.update(last_line=last["text"], last_line_age_s=round(now - subs["t"], 1), last_line_sound=last["sound"], last_line_kind=last["kind"])
    hp, at = game_ids.get("player_hp") or (None, 0.0)
    if hp is not None and now - at <= GAS_FRESH_S:
        out["player_hp"] = hp
    if gas.get("v") is not None and gas.get("t") is not None and now - gas["t"] <= GAS_FRESH_S:
        out["gas"] = gas["v"]
    return out, stage


def titans_field(now=None):
    """/state "titans": {"count", "nearest_m", "within_m", "downed" (killed since the level began)} of the last fresh Titan reading, None when there is none."""
    now = time.time() if now is None else now
    with lock:
        t = dict(S["titans"])
    if t.get("v") is None or t.get("t") is None or now - t["t"] > TITANS_FRESH_S:
        return None
    return dict(t["v"])


# ---------------- talk pause (talkpause.py) ----------------
hook_input = talkpause.HookInput()


def talk_look():
    """'pause' when the game's state stack shows the top level pause menu (the state CGameStatePause on top), 'other' for any other screen.
    Read from memory, no picture. An unreadable stack raises, the talk pause then says it could not read the screen."""
    got = update_kind()
    if got["kind"] == "unknown" and screen_mem["reader"] is None:
        raise RuntimeError("the game state stack is not read on this build")
    return "pause" if got["kind"] == "pause_menu" else "other"


def talk_freeze_ok():
    """Whether the exe allows the menu free freeze: the two spots the AOT3 AI plugin's freeze uses match (exe_sites.py)."""
    if exe_allows("freeze"):
        return True, ""
    return False, "the exe differs at a spot the freeze needs (%s)" % exe_why("freeze")


def talk_menu_ok():
    """Whether the exe allows the pause menu method: the game's pause state spots match (exe_sites.py)."""
    if exe_allows("pause"):
        return True, ""
    return False, "the exe differs at a spot the pause menu needs (%s)" % exe_why("pause")


def exe_why(feature):
    """The names and reasons of the sites that switched `feature` off, for a log or an answer."""
    rep = exe_state["rep"]
    return rep.why_off(feature) if rep is not None else "the exe was not checked yet"


def talk_ready():
    if not game_pid():          # S["game"] waits for the first unit scan (about 25 s), the process check does not
        return False, "the game is not running"
    rep = exe_state["rep"]
    if rep is None or not rep.build_ok:
        # another game build (or not checked yet): a pause is only tried on a build the spots were taken from
        return False, "unknown game build (%s)" % (rep.why if rep is not None and rep.why else "the pause is only tried on a build it was tested on")
    if not (rep.has("freeze") or rep.has("pause")):
        return False, "this exe is patched at the spots the pause needs (%s)" % exe_why("pause")
    if not hook_input.hook_loaded():
        return False, "AOT3 Hook is not loaded"
    return True, ""


def talk_screen():
    """(screen kind, age in seconds) for the talk pause, from the game state stack read just now (never older than KIND_READ_S): a pause
    may only start on the gameplay screen, and an unknown screen is not gameplay."""
    got = update_kind()
    return got["screen"], max(0.0, time.time() - (S["mem"] or {}).get("at", time.time()))


# the menu free freeze of the AOT3 AI plugin is tried first (PREFER_FREEZE, on since L12), AOT3_FREEZE_PAUSE=0 turns it off, =1 forces it on
talk_freeze = talkpause.FreezePause() if talkpause.freeze_wanted(os.environ.get("AOT3_FREEZE_PAUSE")) else None
talk = talkpause.TalkPause(hook_input.tap_esc, talk_look, hook_input.keyblock, talk_ready, talk_screen, log=lambda m: log(m),
                           freeze=talk_freeze, freeze_ok=talk_freeze_ok, menu_ok=talk_menu_ok)


def talk_loop():
    while True:
        try:
            talk.tick()
        except Exception as exc:
            log("talk pause error %s" % exc)
        time.sleep(talkpause.TICK_S)


# ---------------- queries ----------------
def save_fields(save, chars, table=None, text=None):
    """What the save root adds to /state. All None when the root is not read (unknown build, no game, a load).
    mission is {"id", "task", "quest", "chapter", "stage"} (and "brief" when linked, "floating" for a battle step, character quest or
    request, "quest_source": "memory" when the quest title is the one of the character quest record in game memory, see
    savestate.mission_info) from mission_text.json for a mission id with text that may be told, or None.
    objective_target names the unit at the marker from the task when the task sends the player to one named person (the game's own task
    text of the mission). In that case the unit also carries the task name in `chars` (a list of copies made for this answer), and no
    other unit carries it: a person's name sits on one unit.
    game_bonds is {name: {"points", "level"}} (the game's own friendship points, 0 to 1000, and level 0 to 10) for the characters
    the game holds a bond for, in the game's character index order, or None when the table was not read."""
    if not save:
        return {"mission_id": None, "story_stage_detected": None, "story_stage_verified": None, "story_stage_source": None, "chapter": None,
                "time_of_day": None, "play_time_s": None,
                "objective_target": None, "mission": None, "game_bonds": None, "companion": None}
    mid = save.get("mission_id")
    table = MISSION_TABLE if table is None else table
    text = MISSION_TEXT if text is None else text
    stage_info, chapter = savestate.stage_with_chapter(
        savestate.stage_info_for_mission(mid, table), savestate.chapter_info(save.get("chapter_index"), table), mid,
        text)       # the chapter the game itself reports, when it is read and fits the mission
    mission = savestate.mission_info(mid, text, table, chapter, quest_index=save.get("character_quest"))
    who_task = (mission or {}).pop("who_task", None)    # "Talk to {who}": the game fills the person in, the unit at the marker has the name
    target = savestate.objective_target(save.get("marker_cm"), chars, task=(mission or {}).get("task"))
    if who_task and target and target.get("name") and target.get("name_source") in ("game", "manual"):
        mission["task"] = savestate.fill_who(who_task, target["name"])   # the unit at the marker, named by the game itself
    if target and target["name_source"] == "task":
        for c in chars:
            if c.get("unit") == target["unit"]:
                c["name"], c["person"], c["id_source"] = target["name"], True, "task"
            elif c.get("name") == target["name"] and c.get("id_source") != "game":    # the game's own name is never taken away
                c["name"], c["person"], c["id_source"] = None, None, None
    companion = savestate.companion_info(save.get("companion_index"))
    for c in chars:      # who follows the player (Team Up): the one character the save names, False for everyone else, None when the byte was not read
        c["follows_player"] = savestate.follows_player(c, companion) if save.get("companion_read") else None
    return {"mission_id": mid,
            "story_stage_detected": (stage_info or {}).get("stage"),
            "story_stage_verified": (stage_info or {}).get("verified"),
            "story_stage_source": (stage_info or {}).get("source") or ("mission" if stage_info else None),
            "chapter": chapter,
            "mission": mission,
            "time_of_day": savestate.time_of_day(save.get("hours")),
            "play_time_s": save.get("play_time_s"),
            "objective_target": target,
            "game_bonds": save.get("game_bonds"),
            "companion": companion}


_mission_seen = {"ids": set(), "pending": None}


def mission_log_tick(snap, now=None, path=None):
    """Writes one line to state\\mission_ids.log for each mission id not seen before in this run, a few seconds after
    it appears: the id, the stage it maps to (or null), the play time, the quest title, the task (both from the mission text of the
    game's data) and the area. This is how mission_stages.json gets filled during play."""
    now = time.time() if now is None else now
    mid = snap.get("mission_id")
    pend = _mission_seen["pending"]
    if mid is None or mid in _mission_seen["ids"]:
        _mission_seen["pending"] = None
        return False
    if not pend or pend["id"] != mid:
        _mission_seen["pending"] = {"id": mid, "t": now}
        return False
    if now - pend["t"] < MISSION_LOG_WAIT_S:
        return False
    scr = snap.get("screen") or {}
    row = {"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), "mission_id": mid,
           "stage": snap.get("story_stage_detected"), "play_time_s": snap.get("play_time_s"),
           "quest_title": (snap.get("mission") or {}).get("quest"), "objective": (snap.get("mission") or {}).get("task"),
           "location": snap.get("location"), "stage_id": snap.get("stage_id"), "screen_kind": scr.get("kind")}
    _mission_seen["ids"].add(mid)
    _mission_seen["pending"] = None
    with open(path or MISSION_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return True


def set_manual_name(unit, name):
    """The player says who a unit is (POST /name, the Who is this row and /name in the F6 box of AI Companions). unit is the address
    (an int), name the name to give. An empty name clears it: the unit is an ordinary soldier.
    A person's name sits on one unit, so another unit that was given the same name by hand loses it. Returns the name kept.
    A name set by hand wins over the game's own name and the quest task, and is kept in gamestate-names.json with the game process."""
    name = " ".join(str(name or "").split())[:40]
    with lock:
        if name and is_proper(name[:1].upper() + name[1:]):
            for u in [u for u, n in manual.items() if u != unit and n.lower() == name.lower()]:
                del manual[u]
        manual[unit] = name
    persist_names()
    return name


def line_polls():
    """How many times the subtitle log was looked at (for /state perf)."""
    r = screen_mem["reader"]
    return r.log.polls if r is not None else 0


def perf_snapshot(now=None):
    """What this part costs, counted for the whole run and per minute, for GET /state and /health ("perf"). A live check reads the
    state stack reads here, and how many memory scans ran and how much of the game they read."""
    now = time.time() if now is None else now
    with _perf_lock:
        scans = dict(perf["scans"])
        last_scan, scan_ms, scan_mb, skipped_mb, ws_ms = perf["last_scan"], perf["scan_ms"], perf["scan_mb"], perf["scan_skipped_mb"], perf["scan_ws_ms"]
        camera_scans, camera_ms = perf["camera_scans"], perf["camera_scan_ms"]
        scans_cancelled = perf["scans_cancelled"]
    totals = {"kind_reads": screen_kind_reads(), "line_polls": line_polls(), "scans": sum(scans.values()), "camera_scans": camera_scans}
    perf_rates.sample(now, totals)
    rate = perf_rates.per_minute(now, totals)
    return {"kind_reads": totals["kind_reads"], "kind_reads_per_min": rate["kind_reads"],
            "line_polls": totals["line_polls"], "line_polls_per_min": rate["line_polls"],
            "scans": scans, "scans_total": totals["scans"], "scans_per_min": rate["scans"], "scans_cancelled": scans_cancelled,
            "scan_ms_total": round(scan_ms),
            "scan_mb_total": round(scan_mb), "scan_skipped_mb_total": round(skipped_mb), "scan_ws_ms_total": round(ws_ms),
            "last_scan": last_scan, "camera_scans": camera_scans, "camera_scan_ms_total": round(camera_ms),
            "pool_units": len(units["addrs"]), "uptime_s": round(now - perf["started"])}


def snapshot():
    now = time.time()
    speed = speed_mem["reader"]
    time_scale = speed.read() if speed else None
    with lock:
        screen = dict(S["screen"])
        area = dict(S["area"])
        chars = []
        for c in S["characters"]:
            u = int(c["unit"], 16)
            n, src = name_info(u)
            g = game_ids["by_unit"].get(u) or {}
            chars.append(dict(c, name=n, person=person_of(n) if g.get("kind") != "titan" else False, stature_m=None, manual=u in manual,
                              id_source=src, name_id=g.get("name_id"), game_label=g.get("label"), game_kind=g.get("kind"),
                              cast=g.get("cast"), voice_id=g.get("voice_id"), gender=g.get("gender"), kind_id=g.get("kind_id"),
                              voice2_id=g.get("voice2_id"), actor_slot=g.get("slot"), squad_name=g.get("squad_name")))
        out = {"version": VERSION, "game": S["game"], "time": now, "screen": screen,
               "player": dict(S["player"]), "characters": chars, "lines": list(S["lines"]),
               "time_scale": time_scale, "camera_yaw_deg": S["camera_yaw_deg"], "build": S.get("build"), "exe": S.get("exe"), "errors": list(S["errors"])[-5:],
               "camera": ({k: v for k, v in S["camera"].items() if k != "at"} | {"age_s": round(now - S["camera"]["at"], 1)}
                          if S.get("camera") else None),
               "aim": dict(S["aim"]) if S.get("aim") else None,
               "identity": dict(game_ids["status"]), "talk_paused": talk.paused,
               "perf": perf_snapshot(now)}
        out.update(save_fields(S.get("save"), chars))
        marker = (S.get("save") or {}).get("marker_cm")
    live, stage = screen_live(screen, out.get("mission"), marker, out["player"], now)
    out["screen"].update(live)
    # the area: the stage byte of the save while a level is loaded, the name only for the three stages the game's Load list named
    out["stage_id"] = stage["stage"] if stage else None
    out["location"] = stage["name"] if stage else None
    out["location_age_s"] = round(max(0.0, now - area["since"]), 1) if stage and area.get("since") is not None else None
    out["titans"] = titans_field(now)
    return out


def pick_target(snap, max_m=8.0, max_deg=32.0, now=None, keeper=None):
    """Who F6 talks to (the rules live in targetpick.py). Everything is limited to max_m, the talk range. In this order:
      1. The person in the narrow cone (max_deg) of the player character's own body facing (bearing_facing_deg, not the camera):
         lowest angle/max_deg + distance/max_m wins. "fallback": false, "pick": "faced", "via": "body". Live round J11: with the
         camera first, a player who stood next to Christa was given the soldier the camera happened to look at.
      2. Nobody there: the same in the narrow cone of the camera (bearing_camera_deg, so the camera looks at somebody the body does
         not face, or the camera aim bearing_deg when only that is known). "fallback": false, "pick": "faced", "via": "camera".
         When the player turned the camera on purpose and the body has not turned since (snap["aim"]["camera_leads"]), steps 1 and 2
         swap: the person the player looks at with the mouse wins over the one the body still faces.
      3. Nobody faced by either: the same scoring in a wider cone of the body facing, 60 degrees, then 90 degrees (WIDEN_CONE_DEG).
         "fallback": true, "pick": "widened", "cone_deg" says which cone caught the person.
      4. Nobody in front at all: simply the closest person within max_m, behind the player too. "fallback": true,
         "pick": "closest", "cone_deg": 180.
      5. Nobody within max_m: None. The caller says that nobody is near.
    Inside a cone a named character (cast, a proper name, a name set by hand) within 20 degrees and 0.6 m of the best scoring person
    beats a generic person ("named": true). With a keeper the person picked less than 1.5 s ago stays unless a challenger scores clearly
    better ("held": true). The player's own unit is never picked.
    "fallback" keeps its old meaning (not in the narrow cone of anything) so that old callers still see a flag. A unit that has no
    bearing_facing_deg (an older caller, a test) is measured with bearing_deg, the aim of aim.py."""
    now = time.time() if now is None else now
    leads = bool((snap.get("aim") or {}).get("camera_leads"))
    return targetpick.choose(snap["characters"], max_m, max_deg, WIDEN_CONE_DEG, now, leads, keeper)


def legacy_file(snap):
    """state\\game_state.json in the shape the older bridge reads."""
    st = dict(snap["screen"])
    if snap["player"]:
        st.update(pos=snap["player"]["pos"], facing_deg=snap["player"]["facing_deg"])
    if snap.get("location"):
        st["location"], st["location_age_s"] = snap["location"], snap["location_age_s"]
    st["companions"] = [{"name": c["name"], "dist_m": c["dist_m"], "dy_m": c["dy_m"],
                         "bearing_deg": c["bearing_deg"], "unit": c["unit"]} for c in snap["characters"]]
    st["lines"] = snap["lines"]
    st["time"] = snap["time"]
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(st))        # not json.dump: that writes in thousands of small pieces and takes ten times as long
    os.replace(tmp, STATE_FILE)


def file_loop():
    while True:
        try:
            snap = latest_snapshot(FILE_SNAP_MAX_AGE_S) or snapshot()     # the publisher built one a moment ago: no second build
            legacy_file(snap)
            mission_log_tick(snap)
        except Exception as exc:
            log("file error %s" % exc)
        time.sleep(1.0)


# ---------------- the published snapshot ----------------
# GET /state used to build the snapshot in the HTTP thread: it took the global lock and read the part's state under it, so the answer
# waited for everything that held the lock or the GIL at that moment. On a loaded PC (the other game, a local model, other jobs) 25 of 2583
# polls timed out at 3 s and Events saw Game State "down" for 72 s. Now one publisher thread builds the snapshot (at most
# SNAP_FRESH_S old when somebody asks, every PUBLISH_IDLE_S otherwise) and the HTTP threads only hand out the last one. A request never
# waits for the lock, a scan or the screen: it waits at most SNAP_WAIT_S for a newer snapshot and then answers with the last one, marked
# "stale" in its body when it is older than SNAP_STALE_S, so a consumer can tell "Game State is slow" from "Game State is gone".
SNAP_FRESH_S = 0.3         # a published snapshot this young is answered as it is
SNAP_WAIT_S = 0.15         # an older one: the publisher is asked for a new snapshot and the answer waits this long for it, at most
SNAP_STALE_S = 3.0         # an answer older than this carries "stale": true and "age_s" in its body
PUBLISH_IDLE_S = 1.0       # the publisher builds a snapshot at least this often, also when nobody asks
FILE_SNAP_MAX_AGE_S = 2.0  # the state file loop reuses a published snapshot this young
published = {"snap": None, "body": None, "t": 0.0, "seq": 0, "running": False}
published_cond = threading.Condition()   # held for a moment only, never while a snapshot is built
snap_wanted = threading.Event()


def publish_once():
    """Build a snapshot (this may wait for the lock) and make it the published one. Returns it. The JSON body is not made here: only
    GET /state sends it, and nobody may ask for minutes (the title screen), so encode_body makes it the first time it is wanted."""
    snap = snapshot()
    with published_cond:
        published.update(snap=snap, body=None, t=float(snap.get("time") or time.time()), seq=published["seq"] + 1)
        published_cond.notify_all()
    return snap


def encode_body(snap):
    """The JSON body of a published snapshot (bytes), kept for the next /state answer while it is still the published one."""
    body = json.dumps(snap).encode()
    with published_cond:
        if published["snap"] is snap:
            published["body"] = body
    return body


def publish_loop(stop=None):
    """The only thread that builds the snapshot for the HTTP side. A failed build is logged and tried again. stop: an Event that ends
    the loop (tests)."""
    published["running"] = True
    try:
        while stop is None or not stop.is_set():
            try:
                snap_wanted.wait(PUBLISH_IDLE_S if stop is None else min(PUBLISH_IDLE_S, 0.1))
                snap_wanted.clear()
                publish_once()
            except Exception as exc:
                S["errors"].append("snapshot: %s" % exc)
                log("snapshot error " + traceback.format_exc())
                time.sleep(1.0)
    finally:
        published["running"] = False


def latest_snapshot(max_age):
    """The published snapshot when it is younger than max_age seconds, else None. Never waits."""
    with published_cond:
        snap, t = published["snap"], published["t"]
    return snap if snap is not None and time.time() - t <= max_age else None


def answer_snapshot(max_age=SNAP_FRESH_S, wait_s=SNAP_WAIT_S):
    """(snapshot, body bytes or None, age in seconds) for an HTTP answer, or (None, None, None) when none was ever built. The body is
    None while nobody has asked for it (encode_body makes it). Waits at most wait_s for a newer snapshot and never for the global
    lock. Without a running publisher (tests, --once) the snapshot is built right here."""
    with published_cond:
        snap, body, t, seq0, running = published["snap"], published["body"], published["t"], published["seq"], published["running"]
    now = time.time()
    if not running:       # no publisher thread: every answer is built here, so it shows the state of this moment
        snap = publish_once()
        with published_cond:
            body = published["body"]
        return snap, body, 0.0
    if snap is not None and now - t <= max_age:
        return snap, body, now - t
    snap_wanted.set()
    with published_cond:
        published_cond.wait_for(lambda: published["seq"] != seq0, wait_s)
        snap, body, t = published["snap"], published["body"], published["t"]
    if snap is None:
        return None, None, None
    return snap, body, max(0.0, time.time() - t)


def starting_state(now=None):
    """What /state says before the first snapshot exists (the part has just started): no game, nothing known."""
    return {"version": VERSION, "game": False, "time": time.time() if now is None else now, "starting": True, "screen": {}, "player": {},
            "characters": [], "lines": [], "errors": []}


class Server(ThreadingHTTPServer):
    """allow_reuse_address is off: on Windows SO_REUSEADDR lets a second Game State bind the same port beside the first one (both
    then read the game, and each gets some of the requests). Without it the second one fails to start, as the other mods do."""
    daemon_threads = True
    allow_reuse_address = False


class Handler(BaseHTTPRequestHandler):
    timeout = 20      # seconds a client may take to send its request: a silent connection cannot hold a thread for good

    def log_message(self, *a):
        pass

    def send(self, code, obj, body=None, age=None):
        b = json.dumps(obj).encode() if body is None else body
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        if age is not None:
            self.send_header("X-State-Age-Ms", str(int(age * 1000)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path in DEMAND_PATHS and q.get("pace") != "idle":     # ?pace=idle: a background poll (AOT3 Events) does not wake the camera search
            mark_demand("GET " + u.path)     # a consumer wants the state: the camera is looked for
        route = ROUTES.get(("GET", u.path))
        if route:
            return self.send(*route(self, q))
        if u.path == "/pause":
            return self.send(200, talk.status())
        if u.path == "/speed":
            try:
                slow, wait = q.get("slow", "0") == "1", float(q.get("wait", 0))
            except ValueError:
                return self.send(400, {"error": "wait must be a number of seconds"})
            v, low = gamespeed.wait_for(lambda: speed_mem["reader"], slow, wait)
            return self.send(200, {"time_scale": v, "slow": gamespeed.is_slow(v), "lowest": low, "time": time.time()})
        if u.path not in ("/health", "/state", "/characters", "/target"):
            return self.send(404, {"error": "unknown path"})
        # The answer is the published snapshot (see publish_loop): it never waits for the lock, a scan or the screen reading
        snap, body, age = answer_snapshot()
        if snap is None:
            snap, body, age = starting_state(), None, 0.0
        stale = age is not None and age > SNAP_STALE_S
        if u.path == "/health":
            return self.send(200, {"ok": True, "game": snap.get("game"), "version": VERSION, "build": snap.get("build"),
                                   "exe": snap.get("exe"), "perf": snap.get("perf"), "snapshot_age_s": round(age, 2), "stale": stale})
        if u.path == "/state":
            if stale or snap.get("starting"):     # a snapshot that is not young says so, so a consumer knows Game State is slow, not gone
                return self.send(200, dict(snap, stale=stale, age_s=round(age, 1)), age=age)
            return self.send(200, None, body=body or encode_body(snap), age=age)
        if u.path == "/characters":
            return self.send(200, {"characters": snap["characters"], "stale": stale}, age=age)
        t = pick_target(snap, float(q.get("max_m", 8)), float(q.get("max_deg", 32)), keeper=target_keeper)
        return self.send(200, {"target": t, "player": snap["player"], "aim": snap.get("aim"), "stale": stale}, age=age)

    def from_page(self):
        """True for a request a web page could have sent (an Origin header, or a Host that is not this machine)."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        return self.headers.get("Origin") is not None or host not in ("127.0.0.1", "localhost")

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            req = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self.send(400, {"error": "bad json"})
        if not isinstance(req, dict):
            return self.send(400, {"error": "bad json"})
        path = urlparse(self.path).path
        route = ROUTES.get(("POST", path))
        if route:
            return self.send(*route(self, req))
        if path in ("/pause", "/pause/beat", "/resume"):
            if self.from_page():
                return self.send(403, {"error": "a web page may not call this"})
            owner = str(req.get("owner") or "talk")[:40]
            if path == "/pause":
                mark_demand("POST /pause")
                return self.send(200, talk.pause(owner))
            if path == "/pause/beat":
                return self.send(200, talk.beat(owner))
            return self.send(200, talk.resume(str(req.get("why") or "talk ended")[:80]))
        if path == "/name":
            if self.from_page():        # a name goes into what the characters are told: no web page may set one
                return self.send(403, {"error": "a web page may not call this"})
            try:
                unit = int(str(req["unit"]), 16)
            except (KeyError, ValueError):
                return self.send(400, {"error": "send the unit as hex text, for example 0x1234abcd"})
            if not isinstance(req.get("name"), str):
                return self.send(400, {"error": "send the name as text (an empty name clears it)"})
            return self.send(200, {"ok": True, "name": set_manual_name(unit, req["name"])})
        self.send(404, {"error": "unknown path"})


def load_extension(argv):
    """An optional module with this file's name plus _dev sits beside it in the developers' tree only (no download holds it). It is
    imported when the file exists, adds its routes to ROUTES and may take its own options out of argv. Without the file nothing happens."""
    base = os.path.splitext(os.path.abspath(__file__))[0]
    if not os.path.isfile(base + "_dev.py"):
        return None
    import importlib
    return importlib.import_module(os.path.basename(base) + "_dev").install(sys.modules[__name__], argv)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8797)
    ap.add_argument("--once", action="store_true", help="run 20 s, print the state, exit")
    load_extension(sys.argv)
    a = ap.parse_args()
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    log("start %s" % VERSION)
    srv = None if a.once else Server(("127.0.0.1", a.port), Handler)     # first: a second copy ends here, before it reads the game
    loops = ([] if a.once else [publish_loop]) + [memory_loop, camera_loop, kind_loop, file_loop, talk_loop]
    for fn in loops:
        threading.Thread(target=fn, daemon=True).start()
    if a.once:
        time.sleep(20)
        s = snapshot()
        print(json.dumps(s, indent=1)[:4000])
        print("target", pick_target(s))
        return
    # The supervisor asks this part to quit at the end of the game (aot3_supervisor.run_part ends serve_forever like Ctrl+C and runs
    # the atexit handlers). The manual names are written on every change already, this writes them one last time and never raises.
    atexit.register(persist_names)
    srv.serve_forever()


if __name__ == "__main__":
    main()
