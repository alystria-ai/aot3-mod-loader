"""AOT3 Events: turns AOT3 Game State snapshots into events other mods subscribe to.

A thin adapter around events_policy.py (all the rules live there, with tests). This file polls, keeps the
events, serves them and posts them to subscribers.

HTTP API on 127.0.0.1:8803 (JSON):
  GET /events?since=<id|now>&wait=<s>&types=a,b&limit=<n>   events with id above since. wait up to 25 s (long poll)
  GET /now                                                   calm, area, objective, squad, battle, screen
  GET /health                                                service and Game State status, subscribers
  GET /status                                                the same in a few plain text lines (for the settings page)
Webhooks: a mod's `events.subscribe.json` in its folder, {"mod", "url", "types": [...]}. Each event is posted as
JSON to the url (127.0.0.1 only, 2 s timeout, dropped on failure, logged once).

Polling: Game State GET /state?pace=idle (a background poll: it does not count as a consumer that wakes the camera search of Game State) at 2 Hz at most. After a minute without any change in the game state, 0.5 Hz. While
Game State is down: 2, 4, 8, 16, 30 s between tries, and /health says so. When it does not answer (or answers with a snapshot marked stale) but AOT3.exe
runs, Game State is only slow: tries come at most 4 s apart and the game is not reported as stopped. /health says "slow" then.

Slow motion (it can be over in 0.1 s) does not come from that poll: while a webhook or a caller of /events wants it, one request waits at Game
State (GET /speed), which answers when the speed changes. While nobody wants it nothing is asked.

python aot3_events.py [--port 8803] [--gamestate http://127.0.0.1:8797] [--data DIR] [--mods-dir DIR]
python aot3_events.py --replay snapshots.json      feed a recorded list of {"t", "snap"} and print the events
"""
import argparse
import collections
import ctypes
import glob
import json
import os
import queue
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from events_strings import tr
import events_policy as pol

VERSION = pol.VERSION
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("AOT3_DATA") or os.path.join(os.environ.get("LOCALAPPDATA", HERE), "AOT3Mods")
MODS_DIR = os.environ.get("AOT3_MODS_DIR") or os.path.dirname(HERE)
GS_URL = (os.environ.get("AOT3_GAMESTATE_URL") or "http://127.0.0.1:8797").rstrip("/")
STORE = "aot3-events.json"
MAX_WAIT = 25.0
MIN_DELAY = 0.5       # never poll faster than 2 Hz
IDLE_AFTER_S = 60.0   # without any change for this long, poll at IDLE_HZ
IDLE_HZ = 0.5
BACKOFF = (2, 4, 8, 16, 30)
BACKOFF_ALIVE_MAX_S = 4   # Game State does not answer but the game process runs: it is busy or restarting, look again soon
STATE_TIMEOUT_S = 3.0     # one poll of Game State waits this long (a busy PC answered in 3 to 4.5 s in L36, a cached answer takes milliseconds)
GAME_EXE = "AOT3.exe"
SPEED_WAIT_S = 20.0       # one GET /speed waits at Game State this long, at most
SPEED_KEEP_S = 10.0       # a caller of /events who wants slow motion has asked again this soon after the last answer
SPEED_RETRY_S = 5.0       # Game State does not answer /speed (it is not there, or too old to know it)
MAINTAIN_S = 5.0      # settings file and subscriber files are looked at this often


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def http_get_json(url, timeout=STATE_TIMEOUT_S):
    with _OPENER.open(url, timeout=timeout) as r:
        return json.loads(r.read(4_000_000).decode("utf-8"))


def http_post(url, body, timeout=2.0):
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    with _OPENER.open(req, timeout=timeout) as r:
        r.read(1024)
        return r.status


def game_running(exe=GAME_EXE):
    """True when a process called AOT3.exe runs, False when none does, None when Windows could not say. A list of the process names is
    one system call (a few milliseconds), asked only after Game State failed to answer: this is how Events tells "Game State is slow"
    from "the game stopped"."""
    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes as wt

        class ProcessEntry(ctypes.Structure):
            _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                        ("pcPriClassBase", wt.LONG), ("dwFlags", wt.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
        k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
        k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(ProcessEntry)]
        k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(ProcessEntry)]
        k32.CloseHandle.argtypes = [wt.HANDLE]
        snap = k32.CreateToolhelp32Snapshot(0x2, 0)       # TH32CS_SNAPPROCESS
        if not snap or snap == ctypes.c_void_p(-1).value:
            return None
        try:
            entry = ProcessEntry()
            entry.dwSize = ctypes.sizeof(ProcessEntry)
            ok = k32.Process32FirstW(snap, ctypes.byref(entry))
            want = exe.lower()
            while ok:
                if entry.szExeFile.lower() == want:
                    return True
                ok = k32.Process32NextW(snap, ctypes.byref(entry))
            return False
        finally:
            k32.CloseHandle(snap)
    except Exception:
        return None


class GameStateSlow(Exception):
    """Game State answered, but with a snapshot it marked stale: its own loops are late, what it says is old."""


class Logger:
    """Appends to DATA\\logs\\aot3-events.log, cut at 500 KB. Never raises."""

    def __init__(self, path=None):
        self.path = path

    def __call__(self, msg):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            if os.path.exists(self.path) and os.path.getsize(self.path) > 500_000:
                os.replace(self.path, self.path + ".1")
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
        except OSError:
            pass


# ---------------------------------------------------------------------------- the event list
class Bus:
    def __init__(self, cap=500):
        self.cond = threading.Condition()
        self.events = collections.deque(maxlen=cap)
        self.last_id = 0
        self.epoch = "%x" % int(time.time())
        self.closed = False

    def publish(self, events):
        full = []
        with self.cond:
            for e in events:
                self.last_id += 1
                e = {"id": self.last_id, "type": e["type"], "t": e["t"], "data": e["data"]}
                self.events.append(e)
                full.append(e)
            if full:
                self.cond.notify_all()
        return full

    def close(self):
        with self.cond:
            self.closed = True
            self.cond.notify_all()

    def get(self, since=0, types=None, wait=0.0, limit=200):
        """(events, info). since beyond the last id means the service restarted: start from the oldest event."""
        deadline = time.monotonic() + max(0.0, min(wait, MAX_WAIT))
        reset = missed = False
        with self.cond:
            if since > self.last_id:
                since, reset = 0, True
            while True:
                out = [e for e in self.events if e["id"] > since and (not types or e["type"] in types)]
                rem = deadline - time.monotonic()
                if out or rem <= 0 or self.closed:
                    break
                self.cond.wait(rem)
            if self.events and since > 0 and since + 1 < self.events[0]["id"]:
                missed = True
            elif self.events and since == 0 and self.events[0]["id"] > 1:
                missed = True
            cursor = out[limit - 1]["id"] if len(out) > limit else self.last_id
            return out[:limit], {"last_id": cursor, "epoch": self.epoch, "missed": missed, "reset": reset}


# ---------------------------------------------------------------------------- webhooks
def parse_subscription(item):
    """(subscription or None, note). A subscription is {"mod", "url", "types"} with types as a list (empty is all)."""
    if not isinstance(item, dict):
        return None, "not a JSON object"
    mod, url = item.get("mod"), item.get("url")
    if not isinstance(mod, str) or not mod.strip():
        return None, "missing mod"
    if not isinstance(url, str):
        return None, "missing url"
    try:
        u = urlparse(url)
        port = u.port
    except ValueError:
        return None, "bad url"
    if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost") or port is None or u.username:
        return None, "url must be http://127.0.0.1:<port>/... (local only)"
    types, note = item.get("types"), ""
    if types is None or types == []:
        types = []
    elif isinstance(types, list) and all(isinstance(t, str) for t in types):
        known = [t for t in types if t in pol.EVENT_TYPES]
        if len(known) != len(types):
            note = "unknown types ignored: " + ", ".join(t for t in types if t not in pol.EVENT_TYPES)
        if not known:
            return None, "no known event type in types. " + note
        types = known
    else:
        return None, "types must be a list of event type names"
    return {"mod": mod.strip()[:60], "url": url, "types": types}, note


class Subscriber:
    def __init__(self, sub, post, log, sync):
        self.sub, self.post, self.log, self.sync = sub, post, log, sync
        self.sent = self.dropped = 0
        self.failing = False
        self.q = None if sync else queue.Queue(maxsize=50)
        self.thread = None
        if not sync:
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    def wants(self, typ):
        return not self.sub["types"] or typ in self.sub["types"]

    def send(self, event):
        if self.sync:
            self._deliver(event)
        else:
            try:
                self.q.put_nowait(event)
            except queue.Full:
                self.dropped += 1

    def stop(self):
        if self.q is not None:
            try:
                self.q.put_nowait(None)
            except queue.Full:
                pass

    def _run(self):
        while True:
            e = self.q.get()
            if e is None:
                return
            self._deliver(e)

    def _deliver(self, event):
        try:
            self.post(self.sub["url"], json.dumps(event).encode("utf-8"), 2.0)
            self.sent += 1
            self.failing = False
        except Exception as exc:
            self.dropped += 1
            if not self.failing:
                self.failing = True
                self.log("webhook %s (%s) failed, event dropped: %s" % (self.sub["mod"], self.sub["url"], exc))

    def info(self):
        return {"mod": self.sub["mod"], "url": self.sub["url"], "types": self.sub["types"], "sent": self.sent,
                "dropped": self.dropped, "failing": self.failing}


class Subscribers:
    def __init__(self, mods_dir, post=http_post, log=None, sync=False):
        self.mods_dir, self.post, self.log, self.sync = mods_dir, post, log or Logger(), sync
        self.subs = {}       # (mod, url) -> Subscriber
        self.problems = {}   # file -> note
        self._logged = set()

    def scan(self):
        found, problems = {}, {}
        for path in sorted(glob.glob(os.path.join(self.mods_dir, "*", "events.subscribe.json"))):
            try:
                with open(path, encoding="utf-8") as f:
                    raw = json.load(f)
            except (OSError, ValueError) as exc:
                problems[path] = "cannot read: %s" % exc
                continue
            for i, item in enumerate(raw if isinstance(raw, list) else [raw]):
                sub, note = parse_subscription(item)
                if note:
                    problems["%s#%d" % (path, i)] = note
                if sub:
                    found[(sub["mod"], sub["url"])] = sub
        for key, text in problems.items():
            if (key, text) not in self._logged:
                self._logged.add((key, text))
                self.log("subscription file problem %s: %s" % (key, text))
        for key in list(self.subs):
            if key not in found:
                self.subs.pop(key).stop()
        for key, sub in found.items():
            if key in self.subs:
                self.subs[key].sub = sub
            else:
                self.subs[key] = Subscriber(sub, self.post, self.log, self.sync)
        self.problems = problems

    def dispatch(self, events):
        for s in list(self.subs.values()):
            for e in events:
                if s.wants(e["type"]):
                    s.send(e)

    def stop(self):
        for s in self.subs.values():
            s.stop()
        self.subs = {}


# ---------------------------------------------------------------------------- settings
def load_settings(path):
    """(config, problem or None). A missing file is normal, a broken one gives defaults and a note."""
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return pol.make_config({}), None
    except (OSError, ValueError) as exc:
        return pol.make_config({}), "settings file unreadable, defaults used: %s" % exc
    if not isinstance(raw, dict):
        return pol.make_config({}), "settings file is not a JSON object, defaults used"
    return pol.make_config(raw), None


# ---------------------------------------------------------------------------- the service
class Service:
    def __init__(self, gs_url=GS_URL, data_dir=DATA, mods_dir=MODS_DIR, fetch=None, post=http_post,
                 clock=time.time, sync_hooks=False, log=None, game_alive=game_running):
        self.gs_url = gs_url.rstrip("/")
        self.game_alive = game_alive    # () -> True, False or None: does the game process run (asked only when Game State did not answer)
        self.data_dir = data_dir
        self.fetch = fetch or http_get_json
        self.clock = clock
        self.log = log or Logger(os.path.join(data_dir, "logs", "aot3-events.log"))
        self.policy = pol.Policy()
        self.bus = Bus()
        self.subs = Subscribers(mods_dir, post=post, log=self.log, sync=sync_hooks)
        self.lock = threading.RLock()
        self.started = clock()
        self.polls = 0
        self.gs = {"up": None, "since": None, "error": None, "fails": 0, "retry_s": None, "version": None, "slow": False, "game_process": None}
        self._fp, self._last_change = None, self.started
        self._maint_t = None
        self._store_sig, self.settings_problem = None, None
        self.cfg = pol.make_config({})
        self.stop_flag = threading.Event()
        self.speed_until = 0.0          # a caller of /events wants slow motion until then
        self.speed_wake = threading.Event()

    # settings and subscriber files
    def maintain(self, now, force=False):
        if not force and self._maint_t is not None and now - self._maint_t < MAINTAIN_S:
            return
        self._maint_t = now
        path = os.path.join(self.data_dir, STORE)
        try:
            st = os.stat(path)
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = None
        if sig != self._store_sig:
            self._store_sig = sig
            cfg, problem = load_settings(path)
            with self.lock:
                self.cfg = cfg
                self.policy.set_config(cfg)
            if problem != self.settings_problem:
                self.settings_problem = problem
                if problem:
                    self.log(problem)
        self.subs.scan()
        if self.speed_wanted():
            self.speed_wake.set()

    # slow motion
    def speed_wanted(self):
        return self.clock() < self.speed_until or (self.cfg["webhooks"] and any(s.wants(t) for s in list(self.subs.subs.values()) for t in pol.SLOW_TYPES))

    def want_speed(self, types, wait):
        """Somebody asks for events of these types (none named: all of them) and waits this long."""
        if not types or types & set(pol.SLOW_TYPES):
            self.speed_until = max(self.speed_until, self.clock() + min(max(0.0, wait), MAX_WAIT) + SPEED_KEEP_S)
            self.speed_wake.set()

    def speed_step(self):
        """One question to Game State. Returns the seconds to wait before the next one, None: until somebody wants slow motion again."""
        s = self.policy.slow
        pause, got = 0.0, None
        if not self.speed_wanted():
            pause = None
        elif not self.policy.running:
            pause = 1.0
        else:
            wait = SPEED_WAIT_S if s is None or s["normal_t"] is None else self.policy.tn.slow_gap_s
            try:
                got = self.fetch("%s/speed?slow=%d&wait=%s" % (self.gs_url, s is not None and s["normal_t"] is None, wait), wait + STATE_TIMEOUT_S)
            except Exception:
                pause = SPEED_RETRY_S
        with self.lock:
            events = self.policy.speed(got) if got else self.policy.slow_over(self.clock())
        self.publish(events)
        return pause

    def speed_run(self):
        while not self.stop_flag.is_set():
            self.speed_wake.clear()
            try:
                pause = self.speed_step()
            except Exception as exc:  # as in run
                self.log("speed error %s: %s" % (type(exc).__name__, exc))
                pause = SPEED_RETRY_S
            if pause is None:
                self.speed_wake.wait()
            else:
                self.stop_flag.wait(pause)

    # one poll
    def tick(self):
        """Poll Game State once, run the policy, publish. Returns the seconds to wait before the next call."""
        now = self.clock()
        self.maintain(now)
        self.polls += 1
        snap = None
        alive = None
        try:
            snap = self.fetch(self.gs_url + "/state?pace=idle")   # a background poll: it does not wake the camera search of Game State
            if not isinstance(snap, dict):
                raise ValueError("Game State answered something that is not a state object")
            if snap.get("stale"):
                raise GameStateSlow("its newest snapshot is %s s old" % snap.get("age_s", "?"))
            if not self.gs["up"]:
                self.log("Game State reachable" + (" again" if self.gs["since"] else ""))
            self.gs.update(up=True, since=now, error=None, fails=0, retry_s=None, version=snap.get("version"), slow=False, game_process=None)
        except Exception as exc:
            snap = None
            self.gs["fails"] += 1
            self.gs["error"] = "%s: %s" % (type(exc).__name__, exc)
            try:
                alive = self.game_alive()
            except Exception:
                alive = None
            slow = alive is True       # the game runs, so Game State is busy (or restarting), not gone
            if self.gs["up"] is not False:
                self.log("Game State %s (%s), %s" % ("is slow" if slow else "not reachable", self.gs["error"],
                                                     "looking again soon, the game is still running" if slow else "backing off"))
                self.gs["since"] = now
            self.gs["up"] = False
            self.gs["retry_s"] = BACKOFF[min(self.gs["fails"], len(BACKOFF)) - 1]
            if slow:
                self.gs["retry_s"] = min(self.gs["retry_s"], BACKOFF_ALIVE_MAX_S)
            self.gs["slow"], self.gs["game_process"] = slow, alive
        with self.lock:
            events = self.policy.feed(snap, now, alive)
        self.publish(events)
        fp = pol.fingerprint(snap)
        if events or fp != self._fp:
            self._last_change = now
        self._fp = fp
        return self.delay(now)

    def publish(self, events):
        full = self.bus.publish(events)
        for e in full:
            self.log("event %d %s %s" % (e["id"], e["type"], json.dumps(e["data"])[:300]))
        if self.cfg["webhooks"]:
            self.subs.dispatch(full)

    def delay(self, now):
        if self.gs["up"] is False:
            return float(self.gs["retry_s"])
        base = 1.0 / self.cfg["poll_hz"]
        if now - self._last_change >= IDLE_AFTER_S:
            base = max(base, 1.0 / IDLE_HZ)
        return max(MIN_DELAY, base)

    def run(self):
        self.maintain(self.clock(), force=True)
        self.log("start %s, Game State at %s" % (VERSION, self.gs_url))
        while not self.stop_flag.is_set():
            try:
                wait = self.tick()
            except Exception as exc:  # a bug in the policy must not kill the service
                self.log("tick error %s: %s" % (type(exc).__name__, exc))
                wait = 5.0
            self.stop_flag.wait(wait)

    def stop(self):
        self.stop_flag.set()
        self.speed_wake.set()
        self.bus.close()
        self.subs.stop()

    # answers
    def now_view(self):
        t = self.clock()
        with self.lock:
            v = self.policy.view(t)
        v["gamestate"] = self.gs_view()
        v["last_event_id"] = self.bus.last_id
        v["time"] = round(t, 3)
        return v

    def gs_view(self):
        g = self.gs
        return {"up": bool(g["up"]), "url": self.gs_url, "error": g["error"], "retry_in_s": g["retry_s"],
                "fails": g["fails"], "version": g["version"], "slow": bool(g["slow"]), "game_process": g["game_process"]}

    def health(self):
        t = self.clock()
        return {"ok": True, "mod": "aot3-events", "version": VERSION, "uptime_s": round(t - self.started, 1),
                "gamestate": self.gs_view(), "game": self.policy.running, "polls": self.polls,
                "poll_delay_s": self.delay(t), "last_event_id": self.bus.last_id, "epoch": self.bus.epoch,
                "dropped": dict(self.policy.dropped), "settings": self.cfg, "settings_problem": self.settings_problem,
                "subscribers": [s.info() for s in self.subs.subs.values()], "subscriber_problems": self.subs.problems}

    def status_text(self):
        v = self.now_view()
        g = v["gamestate"]
        lines = ["AOT3 Events %s" % VERSION,
                 "Game State: " + (tr("up") if g["up"] else tr("slow, the game is running (%s), retry in %ss" if g["slow"] else
                                                              "NOT reachable (%s), retry in %ss") % (g["error"], g["retry_in_s"])),
                 tr("Game: running, screen %s" if v["game"] else "Game: not running, screen %s") % v["screen"],
                 tr("Area: %s") % (v["area"] or tr("unknown")), tr("Objective: %s") % (v["objective"] or tr("unknown")),
                 tr("Calm: %s") % tr("yes" if v["calm"]["active"] else "no"),
                 tr("Battle: %s") % ((tr("yes (%s)") % v["battle"]["confidence"]) if v["battle"]["active"] else tr("no")),
                 tr("Squad: %s") % (", ".join(v["squad"]["members"]) if v["squad"] else tr("none")),
                 tr("Events so far: %d, subscribers: %d") % (self.bus.last_id, len(self.subs.subs))]
        return "\n".join(lines)


# ---------------------------------------------------------------------------- http
def make_handler(service):
    class Handler(BaseHTTPRequestHandler):
        timeout = 20      # seconds a client may take to send its request: a silent connection cannot hold a thread for good

        def log_message(self, *a):
            pass

        def send(self, code, obj, ctype="application/json"):
            b = obj.encode("utf-8") if isinstance(obj, str) else json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(b)
            except OSError:
                pass

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/health":
                return self.send(200, service.health())
            if u.path == "/now":
                return self.send(200, service.now_view())
            if u.path == "/status":
                return self.send(200, service.status_text(), "text/plain")
            if u.path == "/events":
                try:
                    raw = q.get("since", "0")
                    since = service.bus.last_id if raw in ("now", "latest") else int(raw)
                    wait = float(q.get("wait", 0))
                    limit = max(1, min(int(q.get("limit", 200)), 500))
                except ValueError:
                    return self.send(400, {"error": "since must be a number or now, wait a number of seconds"})
                types = {t for t in q.get("types", "").split(",") if t}
                unknown = sorted(t for t in types if t not in pol.EVENT_TYPES)
                service.want_speed(types, wait)
                events, info = service.bus.get(since, types, wait, limit)
                out = dict(info, events=events, gamestate_up=bool(service.gs["up"]))
                if unknown:
                    out["unknown_types"] = unknown
                return self.send(200, out)
            self.send(404, {"error": "unknown path", "paths": ["/events", "/now", "/health", "/status"]})

    return Handler


class Server(ThreadingHTTPServer):
    """allow_reuse_address is off: on Windows SO_REUSEADDR lets a second copy bind the same port beside the first one, so "already
    running" was never noticed. Without it the second one fails to start, as the other mods do."""
    daemon_threads = True
    allow_reuse_address = False


def make_server(service, port, host="127.0.0.1"):
    return Server((host, port), make_handler(service))


# ---------------------------------------------------------------------------- replay
def replay(path, config=None, tuning=None):
    """Feed a recorded file (a list of {"t": seconds, "snap": object or null}) through the policy. Returns events with ids."""
    with open(path, encoding="utf-8") as f:
        frames = json.load(f)
    if isinstance(frames, dict):  # {"_note": ..., "frames": [...]}
        frames = frames["frames"]
    policy = pol.Policy(config, tuning)
    bus = Bus(cap=100000)
    for fr in frames:
        bus.publish(policy.feed(fr.get("snap"), float(fr["t"])))
    return list(bus.events)


def main():
    ap = argparse.ArgumentParser(description="AOT3 Events service")
    ap.add_argument("--port", type=int, default=8803)
    ap.add_argument("--gamestate", default=GS_URL)
    ap.add_argument("--data", default=DATA)
    ap.add_argument("--mods-dir", default=MODS_DIR)
    ap.add_argument("--replay", default=None, help="print the events a recorded snapshot file produces, then exit")
    a = ap.parse_args()
    if a.replay:
        for e in replay(a.replay, load_settings(os.path.join(a.data, STORE))[0]):
            print(json.dumps(e))
        return 0
    svc = Service(a.gamestate, a.data, a.mods_dir)
    try:
        srv = make_server(svc, a.port)
    except OSError as exc:
        print("cannot listen on 127.0.0.1:%d (%s). Is AOT3 Events already running?" % (a.port, exc), file=sys.stderr)
        return 1
    threading.Thread(target=svc.run, daemon=True).start()
    threading.Thread(target=svc.speed_run, daemon=True).start()
    print("AOT3 Events %s on http://127.0.0.1:%d (Game State at %s)" % (VERSION, a.port, svc.gs_url), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        svc.stop()
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
