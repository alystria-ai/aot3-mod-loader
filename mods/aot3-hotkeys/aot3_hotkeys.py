"""AOT3 Hotkeys: one service that owns the rebindable keys and controller buttons of every AOT3 mod.

python aot3_hotkeys.py [--port 8802] [--data FOLDER] [--open] [--game-title AOT3] [--game-exe AOT3.exe]

A mod declares its actions in hotkeys.json (format in README.md). This service finds the file, reads the keyboard
and the controller while the game, the overlay or its own page is in front, and tells the mod with one local HTTP
call when an action goes down (and, for a hold action, when it comes up). It only READS keys: nothing is blocked,
sent or changed, so the game and every other program see the same keys as before.

Where declarations are found (rescanned on change):
  - every <mods folder>\\*\\hotkeys.json beside this mod (the dev tree and the release layout are the same)
  - DATA\\hotkeys\\*.json (DATA is AOT3_DATA or %LOCALAPPDATA%\\AOT3Mods)
The player's own choices are saved in DATA\\hotkeys.json (atomic, per mod and action).

Safety (same rules as AOT3 Settings and the Companion Manager):
  - loopback only, the Host header must be exactly 127.0.0.1:<port>
  - a call that carries an Origin must come from this server's own origin
  - every POST must be application/json, at most 128 KiB
  - the page and every call that changes anything or reads keys (/capture) need the session token (DATA\\hotkeys-url.txt),
    except /open, which can only open the page in the browser
  - strict Content-Security-Policy (script and style by nonce, no external assets)
  - an action's url is only ever an http://127.0.0.1:<port>/... address, never this service, and redirects are not followed
"""
import argparse
import hmac
import json
import os
import queue
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import hotkey_keys as K  # noqa: E402
import hotkeys_strings  # noqa: E402
from aot3_ui_language import CODES, localized  # noqa: E402
from hotkeys_strings import MANY, tr  # noqa: E402

DEFAULT_PORT = 8802
BODY_LIMIT = 128 * 1024
DRAIN_LIMIT = 1024 * 1024
DECL_LIMIT = 256 * 1024
UA = "aot3-hotkeys/0.1"
CAPTURE_MAX_S = 10.0
MOD_RX = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
ID_RX = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")
CONTROL_RX = re.compile(r"[\x00-\x1f\x7f]")
DECL_TOP = {"mod", "title", "version", "description", "actions"}
DECL_ACTION = {"id", "label", "label_i18n", "help", "help_i18n", "default", "kind", "url", "pad"}
KINDS = ("press", "hold")
DEVICES = ("key", "pad")
DEVICE_WORD = {"key": "key", "pad": "button"}


class ApiError(Exception):
    def __init__(self, status, code, message, **extra):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class PlainText:
    def __init__(self, text):
        self.text = text


def default_data():
    return os.environ.get("AOT3_DATA") or os.path.join(os.environ.get("LOCALAPPDATA", HERE), "AOT3Mods")


def atomic_write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def file_sig(path):
    try:
        st = os.stat(path)
        return "%d:%d" % (st.st_mtime_ns, st.st_size)
    except OSError:
        return "-"


def loopback_url(u, own_port=None):
    """True for http://127.0.0.1:<port>/... only (no host name, no user info, not our own port)."""
    if not isinstance(u, str) or len(u) > 500 or CONTROL_RX.search(u):
        return False
    try:
        p = urlsplit(u)
        port = p.port
    except ValueError:
        return False
    if p.scheme != "http" or p.hostname != "127.0.0.1" or p.username is not None or p.password is not None or not port:
        return False
    return own_port is None or port != own_port


def one_line(s, n):
    return CONTROL_RX.sub(" ", s).strip()[:n]


# ---------------------------------------------------------------- declarations
def validate_decl(doc, rules, own_port=None):
    """(clean, errors, warnings). A file with an error is not loaded. A bad default only loses that default."""
    errors, warns = [], []
    if not isinstance(doc, dict):
        return None, ["The file must hold one JSON object."], warns
    for k in doc:
        if k not in DECL_TOP:
            warns.append("Unknown field \"%s\" is ignored." % one_line(str(k), 40))
    mod = doc.get("mod")
    if not isinstance(mod, str) or not MOD_RX.fullmatch(mod):
        errors.append("\"mod\" must be 1 to 40 lower case letters, numbers, hyphens or underscores.")
    title = doc.get("title", mod if isinstance(mod, str) else "")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 80 or CONTROL_RX.search(title):
        errors.append("\"title\" must be 1 to 80 characters of text.")
    desc = doc.get("description", "")
    if not isinstance(desc, str) or len(desc) > 300 or CONTROL_RX.search(desc):
        errors.append("\"description\" must be text of at most 300 characters.")
    acts = doc.get("actions")
    if not isinstance(acts, list) or not 1 <= len(acts) <= 60:
        errors.append("\"actions\" must be a list of 1 to 60 actions.")
        return None, errors, warns
    clean, seen = [], set()
    for i, a in enumerate(acts):
        where = "Action %d" % (i + 1)
        if not isinstance(a, dict):
            errors.append("%s must be an object." % where)
            continue
        aid = a.get("id")
        if not isinstance(aid, str) or not ID_RX.fullmatch(aid):
            errors.append("%s: \"id\" must be letters, numbers, underscore, dot or hyphen (up to 64)." % where)
            continue
        where = "Action \"%s\"" % aid
        if aid in seen:
            errors.append("%s is listed twice." % where)
            continue
        seen.add(aid)
        for k in a:
            if k not in DECL_ACTION:
                warns.append("%s: unknown field \"%s\" is ignored." % (where, one_line(str(k), 40)))
        label = a.get("label")
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 80 or CONTROL_RX.search(label):
            errors.append("%s: \"label\" must be 1 to 80 characters of text." % where)
        help_ = a.get("help", "")
        if not isinstance(help_, str) or len(help_) > 300 or CONTROL_RX.search(help_):
            errors.append("%s: \"help\" must be text of at most 300 characters." % where)
        if a.get("kind") not in KINDS:
            errors.append("%s: \"kind\" must be \"press\" or \"hold\"." % where)
        if not loopback_url(a.get("url"), own_port):
            errors.append("%s: \"url\" must be an http://127.0.0.1:<port>/... address of your mod (not this service)." % where)
        entry = {"id": aid, "label": label.strip() if isinstance(label, str) else "", "help": help_.strip() if isinstance(help_, str) else "",
                 "kind": a.get("kind"), "url": a.get("url"), "default": "", "pad": ""}
        for field, dev in (("default", "key"), ("pad", "pad")):
            raw = a.get(field, "")
            if raw in (None, ""):
                continue
            try:
                if dev == "key":
                    mods, key = K.parse_key(raw)
                    K.check_key(mods, key, rules)
                    entry[field] = K.format_key(mods, key)
                else:
                    btn = K.parse_pad(raw)
                    K.check_pad(btn, rules)
                    entry[field] = K.format_pad(btn)
            except K.BindingError as exc:
                warns.append("%s: the default %s \"%s\" was dropped. %s" % (where, DEVICE_WORD[dev], one_line(str(raw), 40), exc.message))
            except TypeError:
                warns.append("%s: \"%s\" must be text." % (where, field))
        for field, most in (("label_i18n", 80), ("help_i18n", 300)):
            names = a.get(field)
            if isinstance(names, dict):
                entry[field] = {k: one_line(v, most) for k, v in names.items() if k in CODES and isinstance(v, str)}
        clean.append(entry)
    if errors:
        return None, errors, warns
    return {"mod": mod, "title": title.strip(), "description": desc.strip(), "actions": clean}, [], warns


class Registry:
    """Finds and checks hotkeys.json files. mods is {mod id: clean declaration}, problems a list of {path, errors}."""

    def __init__(self, roots, rules, interval=1.0, own_port_fn=lambda: None):
        self.roots, self.rules, self.interval, self.own_port_fn = roots, rules, interval, own_port_fn
        self.mods, self.problems, self.version = {}, [], 0
        self._sig, self._next = None, 0.0

    def candidates(self):
        out = []
        for kind, root in self.roots:
            try:
                names = sorted(os.listdir(root))
            except OSError:
                continue
            for n in names:
                p = os.path.join(root, n, "hotkeys.json") if kind == "sibling" else os.path.join(root, n)
                if kind == "data" and not n.lower().endswith(".json"):
                    continue
                if os.path.isfile(p):
                    out.append((kind, p))
        return out

    def refresh(self, force=False):
        now = time.monotonic()
        if not force and now < self._next:
            return False
        self._next = now + self.interval
        cands = self.candidates()
        sig = tuple((p, file_sig(p)) for _, p in cands) + (("port", self.own_port_fn()),)
        if sig == self._sig:
            return False
        mods, problems = {}, []
        for kind, path in cands:
            try:
                if os.path.getsize(path) > DECL_LIMIT:
                    problems.append({"path": path, "errors": ["The file is bigger than 256 KiB."]})
                    continue
                with open(path, encoding="utf-8-sig") as f:
                    doc = json.load(f)
            except (OSError, ValueError) as exc:
                problems.append({"path": path, "errors": ["The file cannot be read as JSON (%s)." % type(exc).__name__]})
                continue
            clean, errs, warns = validate_decl(doc, self.rules, self.own_port_fn())
            if errs:
                problems.append({"path": path, "errors": errs})
                continue
            if clean["mod"] in mods:
                problems.append({"path": path, "errors": ["The mod \"%s\" is already declared by %s, so this file is ignored." % (
                    clean["mod"], mods[clean["mod"]]["path"])]})
                continue
            clean["path"], clean["source"], clean["warnings"] = path, kind, warns
            mods[clean["mod"]] = clean
        self.mods, self.problems, self._sig = mods, problems, sig
        self.version += 1
        return True


# ---------------------------------------------------------------- delivery to the mods
class Dispatcher:
    """Posts events to the mods. One worker per action keeps its down and up in order and a slow mod from
    delaying the others. A worker ends after 30 idle seconds."""

    def __init__(self, log=lambda m: None, timeout=2.0, idle_s=30.0):
        self.log, self.timeout, self.idle_s = log, timeout, idle_s
        self.lock = threading.Lock()
        self.queues = {}
        self.last = {}
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
        self._busy = 0
        self._idle = threading.Condition(self.lock)

    def send(self, rule, event, held_ms=None):
        body = {"action": rule.action, "mod": rule.mod, "event": event, "source": "keyboard" if rule.device == "key" else "controller",
                "binding": rule.text}
        if held_ms is not None:
            body["held_ms"] = int(held_ms)
        key = (rule.mod, rule.action)
        with self.lock:
            q = self.queues.get(key)
            if q is None:
                q = self.queues[key] = queue.Queue(maxsize=64)
                threading.Thread(target=self._work, args=(key, q), daemon=True, name="hk-" + rule.action).start()
            try:
                q.put_nowait((rule.url, body))
                self._busy += 1
            except queue.Full:
                self.last[key] = {"event": event, "ok": False, "message": "The mod is too slow, an event was dropped.", "at": time.time()}

    def _work(self, key, q):
        while True:
            try:
                url, body = q.get(timeout=self.idle_s)
            except queue.Empty:
                with self.lock:
                    if q.empty():
                        if self.queues.get(key) is q:
                            del self.queues[key]
                        return
                continue
            ok, msg = self._post(url, body)
            with self.lock:
                prev = self.last.get(key)
                self.last[key] = {"event": body["event"], "ok": ok, "message": msg, "at": time.time()}
                self._busy -= 1
                self._idle.notify_all()
            if not ok and (prev is None or prev.get("ok")):
                self.log("delivery to %s/%s failed: %s" % (key[0], key[1], msg))

    def _post(self, url, body):
        if not loopback_url(url):
            return False, "The address is not allowed."
        req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", "User-Agent": UA}, method="POST")
        try:
            with self.opener.open(req, timeout=self.timeout) as r:
                r.read(1000)
                return True, "HTTP %d" % r.status
        except urllib.error.HTTPError as exc:
            return False, "The mod answered HTTP %d." % exc.code
        except Exception:
            return False, "The mod did not answer. Check that it is running."

    def wait_idle(self, timeout=5.0):
        end = time.monotonic() + timeout
        with self.lock:
            while self._busy > 0:
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._idle.wait(left)
        return True


# ---------------------------------------------------------------- the key engine
class Rule:
    __slots__ = ("id", "mod", "action", "kind", "device", "text", "mods", "vk", "buttons", "url", "label")

    def __init__(self, mod, action, kind, device, text, url, label=""):
        self.mod, self.action, self.kind, self.device, self.text, self.url, self.label = mod, action, kind, device, text, url, label
        self.id = (mod, action, device)
        self.mods, self.vk, self.buttons = frozenset(), None, frozenset()
        if device == "key":
            mods, key = K.parse_key(text)
            self.mods, self.vk = frozenset(mods), K.KEYS[key]
        else:
            self.buttons = frozenset(K.parse_pad(text))

    def sig(self):
        return (self.text, self.kind, self.url)


class Capture:
    def __init__(self, mod, action, device, started):
        self.mod, self.action, self.device, self.started = mod, action, device, started
        self.event = threading.Event()
        self.result = None
        self.gate_seen = False
        self.key_ignore = set()
        self.pad_wait = False
        self.pad_peak, self.pad_cur, self.pad_changed = set(), frozenset(), 0.0


class Engine:
    """Reads the keyboard and the pad on a timer and turns presses into dispatcher events. tick() does one pass, so a
    test can drive it by hand with fake sources and a fake clock. Nothing is read while none of our windows is in front.

    Press rules: a key counts on its rising edge, with exactly the modifiers of the binding held at that moment (F5 and
    Shift+F5 are two bindings that never fire together). A key already held when the game came to the front, or when
    the bindings changed, does nothing until it has been released. A hold ends when its key comes up, whatever the
    modifiers do, or at once when the window loses focus. A pad combination fires when exactly its buttons are down and,
    if a bigger combination exists that starts with the same buttons, only after the set has stayed the same for
    pad_settle_s. Once a button of a combination has been released, nothing fires until every button is up."""

    def __init__(self, keys, pad, focus, dispatcher, clock=time.monotonic, poll_s=0.025, idle_s=0.1, capture_grace_s=0.25,
                 pad_settle_s=0.06, pad_stable_s=0.6, on_idle=None, log=lambda m: None):
        self.keys, self.pad, self.focus, self.disp, self.clock, self.log = keys, pad, focus, dispatcher, clock, log
        self.poll_s, self.idle_s, self.capture_grace_s = poll_s, idle_s, capture_grace_s
        self.pad_settle_s, self.pad_stable_s, self.on_idle = pad_settle_s, pad_stable_s, on_idle
        self.lock = threading.RLock()
        self.rules, self.key_rules, self.pad_rules = [], [], []
        self.active = {}      # rule id -> rule, while its press is down
        self.held_by = {}     # (mod, action) -> {device: rule}, with the time of the first down in t_first
        self.t_first = {}
        self.prev_keys = None
        self.prev_pad, self.pad_shrunk, self.pad_changed = None, False, 0.0
        self.capture = None
        self.gate = None
        self._stop = threading.Event()
        self._thread = None
        self._next_idle = 0.0

    # ---- rules
    def set_rules(self, rules):
        now = self.clock()
        with self.lock:
            new = {r.id: r for r in rules}
            for rid, old in list(self.active.items()):
                nr = new.get(rid)
                if nr is None or nr.sig() != old.sig():
                    self._up(old, now)
            self.rules = list(rules)
            self.key_rules = [r for r in rules if r.device == "key"]
            self.pad_rules = [r for r in rules if r.device == "pad"]
            self.prev_keys = None
            self.prev_pad = None

    def held_actions(self):
        with self.lock:
            return sorted(self.held_by)

    # ---- events
    def _down(self, rule, now):
        key = (rule.mod, rule.action)
        with self.lock:
            devs = self.held_by.setdefault(key, {})
            first = not devs
            devs[rule.device] = rule
            self.active[rule.id] = rule
            if first:
                self.t_first[key] = now
                self.disp.send(rule, "down")

    def _up(self, rule, now):
        key = (rule.mod, rule.action)
        with self.lock:
            self.active.pop(rule.id, None)
            devs = self.held_by.get(key)
            if not devs or rule.device not in devs:
                return
            del devs[rule.device]
            if not devs:
                del self.held_by[key]
                t0 = self.t_first.pop(key, now)
                if rule.kind == "hold":
                    self.disp.send(rule, "up", held_ms=max(0.0, (now - t0) * 1000.0))

    def release_all(self):
        now = self.clock()
        with self.lock:
            for rule in list(self.active.values()):
                self._up(rule, now)

    # ---- one pass
    def tick(self):
        """Returns True when one of our windows was in front (so the caller should poll fast)."""
        where = self.focus.state()
        with self.lock:
            cap = self.capture
            self.gate = where
            ok = where in ("game", "overlay") or (cap is not None and where == "page")
            if not ok:
                self.release_all()
                self.prev_keys, self.prev_pad = None, None
                return False
            now = self.clock()
            if cap is not None:
                cap.gate_seen = True
                self._capture_tick(now, cap)
            else:
                self._dispatch_tick(now)
            return True

    def _mods_down(self):
        return frozenset(m for m, vks in K.MOD_VKS.items() if any(self.keys.is_down(v) for v in vks))

    def _dispatch_tick(self, now):
        if self.key_rules:
            vks = {r.vk for r in self.key_rules}
            down = {vk: self.keys.is_down(vk) for vk in vks}
            mods = self._mods_down()
            prev = self.prev_keys
            self.prev_keys = down
            if prev is not None:
                for rule in self.key_rules:
                    if rule.id in self.active:
                        if not down[rule.vk]:
                            self._up(rule, now)
                    elif down[rule.vk] and not prev.get(rule.vk) and mods == rule.mods:
                        self._down(rule, now)
            else:  # first look since the window came to the front: whatever is held stays held
                for rule in list(self.key_rules):
                    if rule.id in self.active and not down[rule.vk]:
                        self._up(rule, now)
        if self.pad_rules:
            cur = self.pad.buttons()
            prev = self.prev_pad
            self.prev_pad = cur
            if prev is None:
                self.pad_shrunk = bool(cur)   # buttons already held when we started looking never fire
                self.pad_changed = now
            elif cur != prev:
                self.pad_changed = now
                if not cur:
                    self.pad_shrunk = False
                elif not prev <= cur:
                    self.pad_shrunk = True
            for rule in self.pad_rules:
                if rule.id in self.active and not rule.buttons <= cur:
                    self._up(rule, now)
            if cur and not self.pad_shrunk:
                for rule in self.pad_rules:
                    if rule.id in self.active or rule.buttons != cur:
                        continue
                    bigger = any(o is not rule and rule.buttons < o.buttons for o in self.pad_rules)
                    if bigger and now - self.pad_changed < self.pad_settle_s:
                        continue
                    self._down(rule, now)

    # ---- capture
    def run_capture(self, mod, action, device, timeout):
        """Waits up to timeout seconds for one key, combination or pad chord. Returns a dict:
        {"status": "done", "device": "key", "mods": (...), "key": "F6"} or {... "device": "pad", "buttons": (...)},
        {"status": "cancelled"} or {"status": "timeout", "gate_seen": bool}. Raises RuntimeError("busy")."""
        cap = Capture(mod, action, device, self.clock())
        with self.lock:
            if self.capture is not None:
                raise RuntimeError("busy")
            self.release_all()
            if device in ("any", "key"):
                cap.key_ignore = {vk for vk in K.VK_TO_KEY if self.keys.is_down(vk)}
            if device in ("any", "pad"):
                cap.pad_wait = bool(self.pad.buttons())
            self.capture = cap
        cap.event.wait(timeout)
        with self.lock:
            if self.capture is cap:
                self.capture = None
                self.prev_keys, self.prev_pad = None, None
            if cap.result is None:
                cap.result = {"status": "timeout", "gate_seen": cap.gate_seen}
        return cap.result

    def cancel_capture(self):
        with self.lock:
            cap = self.capture
            if cap is not None:
                self._finish(cap, {"status": "cancelled"})
            return cap is not None

    def _finish(self, cap, result):
        cap.result = result
        self.capture = None
        self.prev_keys, self.prev_pad = None, None
        cap.event.set()

    def _capture_tick(self, now, cap):
        in_grace = now - cap.started < self.capture_grace_s
        if cap.device in ("any", "key"):
            mods = None
            for vk, name in K.VK_TO_KEY.items():
                down = self.keys.is_down(vk)
                if vk in cap.key_ignore:
                    if not down:
                        cap.key_ignore.discard(vk)
                    continue
                if not down:
                    continue
                if in_grace:
                    cap.key_ignore.add(vk)   # a key already pressed when the wait began (a held Enter) must come up first
                    continue
                mods = self._mods_down()
                if name == "Esc" and not mods:
                    return self._finish(cap, {"status": "cancelled"})
                return self._finish(cap, {"status": "done", "device": "key", "mods": tuple(m for m in K.MOD_ORDER if m in mods), "key": name})
        if cap.device in ("any", "pad"):
            cur = self.pad.buttons()
            if cap.pad_wait:
                if not cur:
                    cap.pad_wait = False
                return
            if cur:
                cap.pad_peak |= cur
                if cur != cap.pad_cur:
                    cap.pad_cur, cap.pad_changed = cur, now
                elif now - cap.pad_changed >= self.pad_stable_s:
                    return self._finish_pad(cap)
            else:
                cap.pad_cur = cur
                if cap.pad_peak:
                    return self._finish_pad(cap)

    def _finish_pad(self, cap):
        buttons = tuple(b for b in K.PAD_ORDER if b in cap.pad_peak)[:K.PAD_MAX]
        if buttons == ("B",):
            return self._finish(cap, {"status": "cancelled"})
        self._finish(cap, {"status": "done", "device": "pad", "buttons": buttons})

    # ---- thread
    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="hotkeys-engine")
            self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(2)
        self.release_all()

    def _run(self):
        while not self._stop.is_set():
            try:
                fast = self.tick()
                if self.on_idle and time.monotonic() >= self._next_idle:
                    self._next_idle = time.monotonic() + 1.0
                    self.on_idle()
            except Exception as exc:
                fast = False
                self.log("engine error %s %s" % (type(exc).__name__, exc))
            self._stop.wait(self.poll_s if (fast or self.active) else self.idle_s)


# ---------------------------------------------------------------- the app
class App:
    def __init__(self, data=None, here=HERE, port=DEFAULT_PORT, roots=None, keys=None, pad=None, focus=None, scan_interval=1.0,
                 engine_options=None, run_engine=True, game_title="AOT3", game_exe="AOT3.exe", opener=None, extensions=None):
        self.here = here
        self.extensions = EXTENSIONS if extensions is None else list(extensions)
        self.data = data or default_data()
        self.port = port
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.RLock()
        self.rules, self.rules_problem = K.load_rules(os.path.join(here, "game_keys.json"))
        if roots is None:
            roots = [("sibling", os.path.dirname(here)), ("data", os.path.join(self.data, "hotkeys"))]
        self.registry = Registry(roots, self.rules, scan_interval, lambda: self.port)
        self.store_file = os.path.join(self.data, "hotkeys.json")
        self.open_page = opener or (lambda url: os.startfile(url))
        if keys is None or focus is None or pad is None:
            import hotkey_input as I
            keys = I.KeyboardReader() if keys is None else keys
            pad = I.XInputReader() if pad is None else pad
            focus = I.FocusReader(game_title, game_exe) if focus is None else focus
        for ext in self.extensions:
            keys, pad, focus = ext.wrap_readers(self, keys, pad, focus)
        self.pad = pad
        self.dispatcher = Dispatcher(self.log)
        self.engine = Engine(keys, pad, focus, self.dispatcher, on_idle=self.sync, log=self.log, **(engine_options or {}))
        self._rev = None
        self.resolved = {}
        self.run_engine = run_engine

    # ---- small helpers
    def log(self, msg):
        try:
            os.makedirs(self.data, exist_ok=True)
            path = os.path.join(self.data, "hotkeys.log")
            if os.path.exists(path) and os.path.getsize(path) > 256 * 1024:
                os.replace(path, path + ".old")
            with open(path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + re.sub(r"[\r\n]+", " ", msg)[:400] + "\n")
        except OSError:
            pass

    def version(self):
        """files.json (written into every release zip), then release.json (the dev tree), then dev."""
        for name in ("files.json", "release.json"):
            try:
                with open(os.path.join(self.here, name), encoding="utf-8") as f:
                    version = json.load(f).get("version")
            except (OSError, ValueError, AttributeError):
                continue
            if version:
                return str(version)
        return "dev"

    def start(self):
        self.sync(force=True)
        if self.run_engine:
            self.engine.start()

    def stop(self):
        self.engine.stop()
        self.dispatcher.wait_idle(2.0)

    # ---- the player's choices
    def read_store(self):
        """{mod: {action: {"key": text, "pad": text}}}. A file that is not valid is kept under a new name, never lost."""
        path = self.store_file
        if not os.path.exists(path):
            return {}
        try:
            with open(path, encoding="utf-8-sig") as f:
                doc = json.load(f)
            if not isinstance(doc, dict):
                raise ValueError("not an object")
        except (OSError, ValueError):
            keep = "%s.bad-%s" % (path, time.strftime("%Y%m%d-%H%M%S"))
            try:
                os.replace(path, keep)
                self.log("hotkeys.json was not valid JSON, kept as %s" % os.path.basename(keep))
            except OSError:
                pass
            return {}
        out = {}
        for mod, acts in (doc.get("bindings") or {}).items() if isinstance(doc.get("bindings"), dict) else []:
            if not isinstance(acts, dict):
                continue
            for aid, rec in acts.items():
                if isinstance(rec, dict):
                    for dev in DEVICES:
                        if isinstance(rec.get(dev), str):
                            out.setdefault(mod, {}).setdefault(aid, {})[dev] = rec[dev]
        return out

    def write_store(self, overrides):
        atomic_write(self.store_file, json.dumps({"version": 1, "bindings": overrides}, indent=1, sort_keys=True) + "\n")

    # ---- resolving what every action has right now
    def resolve(self):
        """The effective binding of every action and device. A player's own choice comes first, then each default in
        the order of the mods and their actions. Two actions never share a binding: the later one is left without."""
        overrides = self.read_store()
        items = [(m, a) for m in (self.registry.mods[k] for k in sorted(self.registry.mods)) for a in m["actions"]]
        res, taken = {}, {d: {} for d in DEVICES}

        def claim(rec, text, dev, mod, a):
            try:
                if dev == "key":
                    mods, key = K.parse_key(text)
                    K.check_key(mods, key, self.rules)
                    canon = K.format_key(mods, key)
                else:
                    btn = K.parse_pad(text)
                    K.check_pad(btn, self.rules)
                    canon = K.format_pad(btn)
            except K.BindingError as exc:
                rec["wanted"] = one_line(text, 40)
                rec["note"] = "\"%s\" was dropped. %s" % (rec["wanted"], exc.message)
                return
            other = taken[dev].get(canon)
            if other is not None and other != (mod["mod"], a["id"]):
                om, oa = other
                rec["note"] = "%s is also used for %s, so this action has no %s until you pick one." % (
                    canon, self.label_of(om, oa), DEVICE_WORD[dev])
                rec.update(wanted=canon, conflict_with={"mod": om, "action": oa})
                return
            taken[dev][canon] = (mod["mod"], a["id"])
            rec["binding"] = canon

        for phase in ("you", "default"):
            for mod, a in items:
                for dev in DEVICES:
                    rec = res.setdefault((mod["mod"], a["id"], dev), {"binding": "", "default": a["default"] if dev == "key" else a["pad"],
                                                                       "source": "none", "note": ""})
                    ov = overrides.get(mod["mod"], {}).get(a["id"], {}).get(dev)
                    if phase == "you":
                        if ov is None:
                            continue
                        rec["source"] = "you" if ov else "cleared"
                        if ov:
                            claim(rec, ov, dev, mod, a)
                    elif ov is None and rec["default"]:
                        rec["source"] = "default"
                        claim(rec, rec["default"], dev, mod, a)
        return res

    def label_of(self, mod_id, action_id):
        mod = self.registry.mods.get(mod_id)
        if not mod:
            return action_id
        for a in mod["actions"]:
            if a["id"] == action_id:
                return "%s (%s)" % (localized(a, hotkeys_strings.language())["label"], mod["title"])
        return action_id

    def sync(self, force=False):
        """Reload declarations and choices when a file changed, and give the engine its rules. Cheap when nothing changed."""
        with self.lock:
            self.registry.refresh(force)
            rev = (self.registry.version, file_sig(self.store_file))
            if rev == self._rev and not force:
                return False
            self._rev = rev
            self.resolved = self.resolve()
            rules = []
            for mod_id in sorted(self.registry.mods):
                mod = self.registry.mods[mod_id]
                for a in mod["actions"]:
                    for dev in DEVICES:
                        text = self.resolved[(mod_id, a["id"], dev)]["binding"]
                        if text:
                            rules.append(Rule(mod_id, a["id"], a["kind"], dev, text, a["url"], a["label"]))
            self.engine.set_rules(rules)
            return True

    def rev(self):
        return zlib.crc32(("%s|%s" % self._rev).encode()) if self._rev else 0

    # ---- lookups
    def find(self, mod_id, action_id):
        mod = self.registry.mods.get(mod_id) if isinstance(mod_id, str) else None
        if not mod:
            raise ApiError(404, "unknown_mod", "That mod has no hotkeys here.")
        for a in mod["actions"]:
            if a["id"] == action_id:
                return mod, a
        raise ApiError(404, "unknown_action", "That action does not exist.")

    @staticmethod
    def device_arg(device, allow_any=False):
        if device in DEVICES or (allow_any and device in ("any", "", None)):
            return device or "any"
        raise ApiError(400, "bad_device", "device must be \"key\" or \"pad\".")

    @staticmethod
    def is_more(a):
        """An action its mod gives no key and no button: shown below the others, so they do not hide the ones in use."""
        return not (a["default"] or a["pad"])

    def more_title(self):
        """The heading above those actions."""
        some = any(self.resolved.get((k, a["id"], dev), {}).get("binding") for k, m in self.registry.mods.items() for a in m["actions"] if self.is_more(a) for dev in DEVICES)
        return tr("More keys") if some else tr("More keys (none set)")

    def action_state(self, mod, a):
        held = (mod["mod"], a["id"]) in self.engine.held_actions()
        shown = localized(a, hotkeys_strings.language())
        out = {"id": a["id"], "label": shown["label"], "help": shown["help"], "kind": a["kind"], "url": a["url"], "held": held, "more": self.is_more(a)}
        for dev in DEVICES:
            out[dev] = dict(self.resolved.get((mod["mod"], a["id"], dev)) or {"binding": "", "default": "", "source": "none", "note": ""})
            other = out[dev].get("conflict_with")
            used_for = localized(self.find(other["mod"], other["action"])[1], hotkeys_strings.language())["label"] if other else ""
            out[dev]["note"] = hotkeys_strings.note(out[dev], used_for)
        d = self.dispatcher.last.get((mod["mod"], a["id"]))
        out["delivery"] = dict(d) if d else None
        return out

    def listing(self):
        self.sync()
        mods = []
        for k in sorted(self.registry.mods):
            m = self.registry.mods[k]
            mods.append({"mod": m["mod"], "title": m["title"], "description": m["description"], "source": m["source"],
                         "warnings": m["warnings"], "actions": [self.action_state(m, a) for a in m["actions"]]})
        problems = list(self.registry.problems)
        if self.rules_problem:
            problems.append({"path": os.path.join(self.here, "game_keys.json"), "errors": [self.rules_problem]})
        return {"ok": True, "rev": self.rev(), "mods": mods, "more_title": self.more_title(), "problems": problems, "gate": self.engine.gate or "none",
                "pad": self.pad.status() if hasattr(self.pad, "status") else {"available": True, "connected": 0, "message": ""}}

    def summary_text(self):
        self.sync()
        first, more, code = [], [], hotkeys_strings.language()
        for k in sorted(self.registry.mods):
            m = self.registry.mods[k]
            for a in m["actions"]:
                parts = []
                for dev, word in (("key", tr("keyboard %s")), ("pad", tr("controller %s"))):
                    b = self.resolved.get((k, a["id"], dev), {}).get("binding")
                    if b:
                        parts.append(word % b)
                (more if self.is_more(a) else first).append("%s (%s): %s" % (localized(a, code)["label"], m["title"], ", ".join(parts) if parts else tr("no key set")))
        head, mods, lines = tr(MANY), len(self.registry.mods), first + more
        if head == MANY:            # English has a form for one, the other languages are worded so that they need none
            head = head.replace("actions", "action" if len(lines) == 1 else "actions").replace("mods", "mod" if mods == 1 else "mods")
        head = head % (len(lines), mods)
        return "\n".join([head] + first + ([self.more_title()] + more if more else []))

    def rules_listing(self):
        return {"ok": True,
                "keys": [{"key": k, "reason": "%s %s." % (k, v.rstrip("."))} for k, v in self.rules["keys"].items()],
                "modifiers": self.rules["modifiers"],
                "pad": [{"button": k, "reason": "%s %s." % (k, v.rstrip("."))} for k, v in self.rules["pad_single"].items()],
                "windows": [v for v in list(K.RESERVED.values()) + list(K.RESERVED_KEYS.values())] +
                           ["Combinations with the Windows key belong to Windows."]}

    # ---- changing bindings
    def _validate(self, mod, a, dev, text):
        """(canonical text, warnings) or ApiError. Refuses unknown names, the game's keys, Windows keys and keys another action has."""
        try:
            if dev == "key":
                mods, key = K.parse_key(text)
                warns = K.check_key(mods, key, self.rules)
                canon = K.format_key(mods, key)
            else:
                btn = K.parse_pad(text)
                warns = K.check_pad(btn, self.rules)
                canon = K.format_pad(btn)
        except K.BindingError as exc:
            raise ApiError(400, "refused", exc.message, reason=exc.reason, binding=one_line(str(text), 60))
        for (m, aid, d), rec in self.resolved.items():
            if d == dev and rec["binding"] == canon and (m, aid) != (mod["mod"], a["id"]):
                raise ApiError(400, "refused", "%s is already used for %s. Clear that one first, or pick another %s." % (
                    canon, self.label_of(m, aid), DEVICE_WORD[dev]), reason="conflict", binding=canon,
                    conflict_with={"mod": m, "action": aid, "label": self.action_state(*self.find(m, aid))["label"]})
        return canon, warns

    def _save(self, mod_id, action_id, dev, value):
        """value: text or "" (cleared) or None (back to the default)."""
        overrides = self.read_store()
        acts = overrides.setdefault(mod_id, {}).setdefault(action_id, {})
        if value is None:
            acts.pop(dev, None)
        else:
            acts[dev] = value
        if not acts:
            overrides[mod_id].pop(action_id, None)
        if not overrides[mod_id]:
            overrides.pop(mod_id, None)
        self.write_store(overrides)

    def _after(self, mod, a, extra=None):
        self.sync(force=True)
        out = {"ok": True, "action": self.action_state(mod, a)}
        out.update(extra or {})
        return out

    def bind(self, mod_id, action_id, device, text):
        dev = self.device_arg(device)
        with self.lock:
            self.sync()
            mod, a = self.find(mod_id, action_id)
            canon, warns = self._validate(mod, a, dev, text)
            self._save(mod_id, action_id, dev, canon)
            return self._after(mod, a, {"binding": canon, "device": dev, "warnings": warns,
                                        "message": "%s is now %s." % (a["label"], canon)})

    def clear(self, mod_id, action_id, device=None):
        with self.lock:
            self.sync()
            mod, a = self.find(mod_id, action_id)
            devs = DEVICES if device in (None, "", "any") else (self.device_arg(device),)
            for dev in devs:
                self._save(mod_id, action_id, dev, "")
            return self._after(mod, a, {"message": "%s has no %s now." % (a["label"], "key or button" if len(devs) == 2 else DEVICE_WORD[devs[0]])})

    def defaults(self, mod_id=None, action_id=None, device=None):
        with self.lock:
            self.sync()
            if action_id and not mod_id:
                raise ApiError(400, "bad_query", "Name the mod as well as the action.")
            if mod_id:
                if action_id:
                    self.find(mod_id, action_id)
                elif mod_id not in self.registry.mods:
                    raise ApiError(404, "unknown_mod", "That mod has no hotkeys here.")
            devs = DEVICES if device in (None, "", "any") else (self.device_arg(device),)
            overrides = self.read_store()
            for m_id in list(overrides):
                if mod_id and m_id != mod_id:
                    continue
                for a_id in list(overrides[m_id]):
                    if action_id and a_id != action_id:
                        continue
                    for dev in devs:
                        overrides[m_id][a_id].pop(dev, None)
                    if not overrides[m_id][a_id]:
                        del overrides[m_id][a_id]
                if not overrides[m_id]:
                    del overrides[m_id]
            self.write_store(overrides)
            self.sync(force=True)
            notes = [rec["note"] for (m, aid, d), rec in self.resolved.items()
                     if rec["note"] and rec.get("conflict_with") and (not mod_id or m == mod_id) and (not action_id or aid == action_id)]
            return {"ok": True, "message": "The default keys are back." + (" " + " ".join(notes) if notes else ""), "notes": notes,
                    "mods": self.listing()["mods"]}

    def capture(self, mod_id, action_id, device, timeout):
        dev = self.device_arg(device, allow_any=True)
        with self.lock:
            self.sync()
            self.find(mod_id, action_id)
        try:
            res = self.engine.run_capture(mod_id, action_id, dev, timeout)
        except RuntimeError:
            raise ApiError(409, "busy", "Another key is already waiting to be set. Finish that one or wait a few seconds.")
        if res["status"] == "cancelled":
            return {"ok": True, "cancelled": True, "message": "Cancelled. Nothing changed."}
        if res["status"] == "timeout":
            where = ("No key or button was pressed in %g seconds. Press Change and try again." % timeout) if res.get("gate_seen") else (
                "Nothing was read in %g seconds because neither this page nor the game was in front. Click this page, press Change "
                "and then press the key." % timeout)
            raise ApiError(408, "timeout", where)
        text = K.format_key(res["mods"], res["key"]) if res["device"] == "key" else K.format_pad(res["buttons"])
        with self.lock:
            self.sync()
            mod, a = self.find(mod_id, action_id)
            canon, warns = self._validate(mod, a, res["device"], text)
            self._save(mod_id, action_id, res["device"], canon)
            return self._after(mod, a, {"binding": canon, "device": res["device"], "warnings": warns,
                                        "message": "%s is now %s." % (a["label"], canon)})

    # ---- routing
    def route(self, method, path, query, body):
        q = lambda name: (query.get(name) or [""])[0]
        for ext in self.extensions:
            out = ext.route(self, method, path, query, body)
            if out is not None:
                return out
        if method == "GET":
            if path == "/health":
                self.sync()
                n = sum(len(m["actions"]) for m in self.registry.mods.values())
                st = self.pad.status() if hasattr(self.pad, "status") else {}
                out = {"ok": True, "service": "aot3-hotkeys", "version": self.version(), "mods": len(self.registry.mods), "actions": n,
                       "gate": self.engine.gate or "none", "controller": st, "problems": len(self.registry.problems)}
                for ext in self.extensions:
                    ext.health(self, out)
                return out
            if path == "/actions":
                data = self.listing()
                if q("mod"):
                    data["mods"] = [m for m in data["mods"] if m["mod"] == q("mod")]
                    if not data["mods"]:
                        raise ApiError(404, "unknown_mod", "That mod has no hotkeys here.")
                return data
            if path == "/binding":
                self.sync()
                mod, a = self.find(q("mod"), q("action"))
                return {"ok": True, "action": self.action_state(mod, a)}
            if path == "/rev":
                self.sync()
                return {"ok": True, "rev": self.rev()}
            if path == "/rules":
                return self.rules_listing()
            if path == "/summary":
                return PlainText(self.summary_text())
        elif method == "POST":
            if path == "/bind":
                if not isinstance(body, dict) or not isinstance(body.get("binding"), str):
                    raise ApiError(400, "bad_body", "Send {\"binding\": \"F6\"}. Use /clear to remove a binding.")
                return self.bind(q("mod"), q("action"), q("device"), body["binding"])
            if path == "/capture":
                try:
                    timeout = min(CAPTURE_MAX_S, max(0.2, float(q("timeout") or CAPTURE_MAX_S)))
                except ValueError:
                    raise ApiError(400, "bad_timeout", "timeout must be a number of seconds, at most 10.")
                return self.capture(q("mod"), q("action"), q("device"), timeout)
            if path == "/capture/cancel":
                return {"ok": True, "cancelled": self.engine.cancel_capture()}
            if path == "/clear":
                return self.clear(q("mod"), q("action"), q("device"))
            if path == "/defaults":
                return self.defaults(q("mod") or None, q("action") or None, q("device") or None)
            if path == "/open":
                try:
                    self.open_page(page_url(self))
                except OSError:
                    raise ApiError(500, "no_browser", "Could not open the browser. Use the address in hotkeys-url.txt in the AOT3Mods folder.")
                return {"ok": True, "message": "Opened the hotkeys page in your browser."}
        raise ApiError(404, "not_found", "Not found.")


NO_TOKEN_POSTS = ("/open",)


# ---------------------------------------------------------------- http
def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "AOT3Hotkeys"
        timeout = 20      # seconds a client may take to send its request: a silent connection cannot hold a thread for good
        sys_version = ""

        def log_message(self, *a):
            pass

        def base_headers(self):
            return {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                    "Cross-Origin-Resource-Policy": "same-origin", "Cross-Origin-Opener-Policy": "same-origin",
                    "X-Frame-Options": "DENY"}

        def reply(self, status, body, ctype="application/json; charset=utf-8", extra=None):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in {**self.base_headers(), **(extra or {})}.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def fail(self, status, code, message, **extra):
            self.reply(status, dict({"ok": False, "error": code, "message": message}, **extra))

        def drain(self, n):
            # reads the refused body that is already on its way: at most DRAIN_LIMIT, and each read waits at most 0.5 s, so a client that
            # declares a length and never sends the body cannot hold this thread. The connection's old timeout comes back afterwards.
            left = min(n, DRAIN_LIMIT)
            old = self.connection.gettimeout()
            self.connection.settimeout(0.5)
            try:
                while left > 0:
                    chunk = self.rfile.read(min(65536, left))
                    if not chunk:
                        break
                    left -= len(chunk)
            except OSError:
                pass
            finally:
                self.connection.settimeout(old)

        def drain_declared(self):
            """Reads the body of a request that is about to be refused. Answering and closing with the body unread makes Windows reset the
            connection, and the client then sees an abort instead of the refusal."""
            raw_len = self.headers.get("Content-Length")
            if self.command not in ("GET", "HEAD") and raw_len and raw_len.isdigit():
                self.drain(int(raw_len))

        def page(self, query):
            t = (query.get("t") or [""])[0]
            if not hmac.compare_digest(t.encode("utf-8", "ignore"), app.token.encode()):
                return self.reply(403, b"Open the hotkeys page with the address saved in hotkeys-url.txt in the AOT3Mods data folder.",
                                  "text/plain; charset=utf-8")
            try:
                with open(os.path.join(app.here, "hotkeys_page.html"), encoding="utf-8") as f:
                    html = f.read()
            except OSError:
                return self.fail(500, "no_page", "hotkeys_page.html is missing from the mod folder.")
            nonce = secrets.token_urlsafe(16)
            html = html.replace("__NONCE__", nonce).replace("__TOKEN__", app.token)
            if getattr(app, "page_inject", ""):
                html = html.replace("</body>", app.page_inject.replace("__NONCE__", nonce) + "</body>")
            csp = ("default-src 'none'; script-src 'nonce-%s'; style-src 'nonce-%s'; connect-src 'self'; "
                   "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'" % (nonce, nonce))
            return self.reply(200, html.encode("utf-8"), "text/html; charset=utf-8", {"Content-Security-Policy": csp})

        def handle_any(self, method):
            try:
                if self.headers.get("Host") != "127.0.0.1:%d" % app.port:
                    self.drain_declared()
                    return self.reply(403, b"", "text/plain")
                parts = urlsplit(self.path)
                query = parse_qs(parts.query)
                origin = self.headers.get("Origin")
                if any(ext.owns(parts.path) for ext in app.extensions):
                    # a path of an extension: no browser page may use it, not even this service's own page
                    if origin:
                        self.drain_declared()
                        return self.fail(403, "forbidden", "Request from a web page refused.")
                elif origin and origin != "http://127.0.0.1:%d" % app.port:
                    self.drain_declared()
                    return self.fail(403, "forbidden", "Request from another site refused.")
                if method == "GET" and parts.path in ("/", "/index.html"):
                    return self.page(query)
                if method not in ("GET", "POST"):
                    self.drain_declared()
                    return self.fail(405, "bad_method", "Method not allowed.")
                body = None
                if method == "POST":
                    ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                    if ctype != "application/json":
                        self.drain_declared()
                        return self.fail(415, "bad_type", "Only JSON is accepted. Send Content-Type: application/json.")
                    raw_len = self.headers.get("Content-Length")
                    if raw_len is None or not raw_len.isdigit():
                        return self.fail(411, "length_needed", "A Content-Length is needed.")
                    n = int(raw_len)
                    if n > BODY_LIMIT:
                        self.drain(n)
                        return self.fail(413, "too_big", "That request is too big (limit 128 KiB).")
                    if parts.path not in NO_TOKEN_POSTS:
                        got = self.headers.get("X-Hotkeys-Token") or ""
                        if not hmac.compare_digest(got.encode("utf-8", "ignore"), app.token.encode()):
                            self.drain(n)
                            return self.fail(401, "unauthorized", "This call needs the session token from hotkeys-url.txt (header X-Hotkeys-Token).")
                    raw = self.rfile.read(n) if n else b""
                    try:
                        body = json.loads(raw.decode("utf-8")) if raw else {}
                    except (ValueError, UnicodeDecodeError):
                        return self.fail(400, "bad_json", "The request was not valid JSON.")
                out = app.route(method, parts.path, query, body)
                if isinstance(out, PlainText):
                    return self.reply(200, out.text.encode("utf-8"), "text/plain; charset=utf-8")
                self.reply(200, out)
            except ApiError as exc:
                self.fail(exc.status, exc.code, exc.message, **exc.extra)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as exc:
                app.log("error %s %s %s" % (method, self.path[:80], type(exc).__name__))
                try:
                    self.fail(500, "server_error", "Something went wrong inside AOT3 Hotkeys (%s). It is written to hotkeys.log." % type(exc).__name__)
                except Exception:
                    pass

        def do_GET(self):
            self.handle_any("GET")

        def do_POST(self):
            self.handle_any("POST")

        def do_PUT(self):
            self.handle_any("PUT")

        def do_DELETE(self):
            self.handle_any("DELETE")

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def make_server(app, port):
    srv = Server(("127.0.0.1", port), make_handler(app))
    app.port = srv.server_address[1]
    srv.app = app
    return srv


def url_file(data):
    return os.path.join(data, "hotkeys-url.txt")


def page_url(app):
    return "http://127.0.0.1:%d/?t=%s" % (app.port, app.token)


def already_running(port):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open("http://127.0.0.1:%d/health" % port, timeout=2) as r:
            return json.loads(r.read()).get("service") == "aot3-hotkeys"
    except Exception:
        return False


EXTENSIONS = []    # modules that add to the service (wrap_readers, owns, route, health), filled by load_extension, empty in a download


def load_extension(argv):
    """An optional module with this file's name plus _dev sits beside it in the developers' tree only (no download holds it). It is
    imported when the file exists and may add itself to EXTENSIONS and take its own options out of argv. Without the file nothing happens."""
    base = os.path.splitext(os.path.abspath(__file__))[0]
    if not os.path.isfile(base + "_dev.py"):
        return None
    import importlib
    return importlib.import_module(os.path.basename(base) + "_dev").install(sys.modules[__name__], argv)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--data", default=None, help="data folder (default: AOT3_DATA or %%LOCALAPPDATA%%\\AOT3Mods)")
    ap.add_argument("--game-title", default="AOT3", help="exact title of the game window")
    ap.add_argument("--game-exe", default="AOT3.exe", help="program that owns the game window")
    ap.add_argument("--open", action="store_true", help="open the page in the default browser")
    load_extension(sys.argv if argv is None else argv)
    a = ap.parse_args(argv)
    if already_running(a.port):
        print("AOT3 Hotkeys is already running.")
        if a.open:
            try:
                os.startfile(open(url_file(a.data or default_data()), encoding="utf-8").read().strip())
            except OSError:
                pass
        return 0
    app = App(data=a.data, port=a.port, game_title=a.game_title, game_exe=a.game_exe)
    try:
        srv = make_server(app, a.port)
    except OSError as exc:
        print("Cannot start AOT3 Hotkeys on port %d: %s" % (a.port, exc))
        return 1
    atomic_write(url_file(app.data), page_url(app) + "\n")
    app.start()
    n = sum(len(m["actions"]) for m in app.registry.mods.values())
    print("AOT3 Hotkeys ready, %d actions from %d mods (address saved in %s)" % (n, len(app.registry.mods), url_file(app.data)), flush=True)
    if a.open:
        try:
            os.startfile(page_url(app))
        except OSError:
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.stop()
        try:
            os.remove(url_file(app.data))
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
