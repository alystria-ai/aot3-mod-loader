"""The Game data and Watches tabs: the game data AOT3 Game State reads, as a tree, and values followed over time.

The Game data tab asks Game State (127.0.0.1:8797, GET /state) and shows the answer as a tree: the player, the camera and aim, every
unit near you (name, position, distance, facing, address), the mission, the time of day, the game's bond points, the screen.
A path names one value, for example `player.pos[0]` or `characters[unit=0x1ea1623a840].dist_m` (a unit is picked by its address,
so the path follows that unit while the list is re-sorted by distance).

Watches follow either such a path or a raw memory address of the game with a type, for example `[AOT3.exe+0x3F67588]+0x2F3AC`
as u16 (the current mission id). Square brackets read a pointer (8 bytes) at the address inside. Memory is only ever read
(OpenProcess with PROCESS_VM_READ), never written.
"""
import ctypes
import csv
import json
import os
import re
import struct
import time
import urllib.request
from ctypes import wintypes

from modloader_strings import tr

GAMESTATE_PORT = 8797
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # local services only, never through a proxy of Windows


# ------------------------------------------------------------------ Game State
def fetch_state(port=GAMESTATE_PORT, timeout=1.5):
    """(state dict, None) or (None, a short reason)."""
    try:
        with LOCAL.open("http://127.0.0.1:%d/state" % port, timeout=timeout) as r:
            doc = json.loads(r.read())
        return (doc, None) if isinstance(doc, dict) else (None, tr("Game State gave no object"))
    except OSError:
        return None, tr("Game State is not running")
    except ValueError:
        return None, tr("Game State gave an answer that is not JSON")


def name_unit(unit, name, port=GAMESTATE_PORT, timeout=2.0):
    """POST /name: give a unit a name in Game State (the one safe edit the Game data tab offers)."""
    body = json.dumps({"unit": unit, "name": name}).encode()
    req = urllib.request.Request("http://127.0.0.1:%d/name" % port, data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    with LOCAL.open(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


# ------------------------------------------------------------------ the tree
SECTION_ORDER = ("player", "camera", "aim", "characters", "objective_target", "mission", "mission_id", "story_stage_detected",
                 "time_of_day", "play_time_s", "game_bonds", "screen", "location", "stage_id", "location_age_s", "lines", "build",
                 "talk_paused", "game", "version", "errors")


class Node:
    __slots__ = ("path", "key", "label", "value", "children", "kind", "unit")

    def __init__(self, path, key, label, value, kind, unit=None):
        self.path, self.key, self.label, self.value, self.kind, self.unit = path, key, label, value, kind, unit
        self.children = []


def type_name(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "float"
    if isinstance(v, str):
        return "text"
    if isinstance(v, list):
        return "list[%d]" % len(v)
    if isinstance(v, dict):
        return "object"
    return type(v).__name__


def show(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return ("%.3f" % v).rstrip("0").rstrip(".") if abs(v) < 1e9 else repr(v)
    if isinstance(v, (list, dict)):
        if isinstance(v, list) and len(v) <= 4 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v):
            return "[" + ", ".join(show(x) for x in v) + "]"
        return type_name(v)
    return str(v)


def unit_label(c, addresses=True):
    name = c.get("name") or (tr("a person") if c.get("person") else tr("unit"))
    bits = [name]
    if c.get("dist_m") is not None:
        bits.append("%s m" % show(c["dist_m"]))
    if addresses and c.get("unit"):
        bits.append(c["unit"])
    return "   ".join(bits)


def _child_path(parent, key):
    if isinstance(key, int):
        return "%s[%d]" % (parent, key)
    return "%s.%s" % (parent, key) if parent else str(key)


def build_tree(state, per_group=200, addresses=True):
    """The roots of the tree for a /state answer, known sections first."""
    keys = [k for k in SECTION_ORDER if k in state] + sorted(k for k in state if k not in SECTION_ORDER and k != "time")
    return [_node("", k, state[k], per_group, addresses) for k in keys]


def _node(parent, key, value, per_group, addresses, label=None, path=None):
    path = path or _child_path(parent, key)
    if isinstance(value, dict):
        n = Node(path, key, label or str(key), value, "object", unit=value.get("unit") if isinstance(value.get("unit"), str) else None)
        for k, v in value.items():
            n.children.append(_node(path, k, v, per_group, addresses))
        return n
    if isinstance(value, list) and any(isinstance(x, (dict, list)) for x in value) or isinstance(value, list) and len(value) > 4:
        n = Node(path, key, label or "%s (%d)" % (key, len(value)), value, "list")
        kids = []
        for i, item in enumerate(value):
            if isinstance(item, dict) and isinstance(item.get("unit"), str):
                kids.append(_node(path, i, item, per_group, addresses, label=unit_label(item, addresses),
                                  path="%s[unit=%s]" % (path, item["unit"])))
            else:
                kids.append(_node(path, i, item, per_group, addresses, label="[%d]" % i))
        if len(kids) > per_group:
            for start in range(0, len(kids), per_group):
                g = Node("%s#%d" % (path, start), start, "[%d to %d]" % (start, min(start + per_group, len(kids)) - 1), None, "group")
                g.children = kids[start:start + per_group]
                n.children.append(g)
        else:
            n.children = kids
        return n
    return Node(path, key, label or str(key), value, "value")


def walk(nodes):
    for n in nodes:
        yield n
        yield from walk(n.children)


_STEP = re.compile(r"\.?([A-Za-z_][A-Za-z0-9_]*)|\[(\d+)\]|\[([A-Za-z_]+)=([^\]]+)\]")


def parse_path(path):
    """['player', 'pos', 0] or ['characters', ('unit', '0x1'), 'dist_m']. Raises ValueError on a bad path."""
    steps, at = [], 0
    path = path.strip()
    while at < len(path):
        m = _STEP.match(path, at)
        if not m or m.end() == at:
            raise ValueError(tr("not a Game data path: %r") % path)
        if m.group(1):
            steps.append(m.group(1))
        elif m.group(2):
            steps.append(int(m.group(2)))
        else:
            steps.append((m.group(3), m.group(4)))
        at = m.end()
    if not steps:
        raise ValueError(tr("empty path"))
    return steps


def get_path(state, path):
    """The value at path, or raises KeyError when it is not there (now)."""
    cur = state
    for step in parse_path(path):
        if isinstance(step, tuple):
            if not isinstance(cur, list):
                raise KeyError(path)
            k, v = step
            hit = [x for x in cur if isinstance(x, dict) and str(x.get(k)) == v]
            if not hit:
                raise KeyError(path)
            cur = hit[0]
        elif isinstance(step, int):
            if not isinstance(cur, list) or step >= len(cur):
                raise KeyError(path)
            cur = cur[step]
        else:
            if not isinstance(cur, dict) or step not in cur:
                raise KeyError(path)
            cur = cur[step]
    return cur


def search(roots, query, regex=False, match_address=True, named_only=False, hide_null=False):
    """The set of node paths to show: matches and every ancestor of a match. An empty query with no filter shows everything
    (returns None)."""
    if not query and not named_only and not hide_null:
        return None
    rx = None
    if query and regex:
        try:
            rx = re.compile(query, re.I)
        except re.error:
            rx = None
    q = (query or "").lower()
    addr = None
    if match_address and re.match(r"^\s*(0x)?[0-9a-fA-F]{6,16}\s*$", query or ""):
        addr = int(query, 16)
    keep = set()

    def hit(n):
        if hide_null and n.kind == "value" and n.value is None:
            return False
        if not query:
            return n.kind == "value"
        text = "%s %s %s" % (n.path, n.label, show(n.value) if n.kind == "value" else "")
        if addr is not None and n.unit:
            try:
                if int(n.unit, 16) == addr:
                    return True
            except ValueError:
                pass
        return bool(rx.search(text)) if rx else q in text.lower()

    def visit(n, ancestors, named_ok):
        if named_only and n.unit and isinstance(n.value, dict) and "[unit=" in n.path and not n.value.get("name"):
            named_ok = False
        found = False
        if named_ok and hit(n):
            found = True
            keep.add(n.path)
            for a in ancestors:
                keep.add(a)
            for d in walk(n.children):         # a matching object shows all of itself
                if not (hide_null and d.kind == "value" and d.value is None):
                    keep.add(d.path)
        for c in n.children:
            found = visit(c, ancestors + [n.path], named_ok) or found
        return found
    for r in roots:
        visit(r, [], True)
    return keep


# ------------------------------------------------------------------ game memory, read only
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS, TH32CS_SNAPMODULE, TH32CS_SNAPMODULE32 = 0x2, 0x8, 0x10


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


class MODULEENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("th32ModuleID", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("GlblcntUsage", wintypes.DWORD), ("ProccntUsage", wintypes.DWORD), ("modBaseAddr", ctypes.c_void_p),
                ("modBaseSize", wintypes.DWORD), ("hModule", wintypes.HMODULE), ("szModule", ctypes.c_wchar * 256),
                ("szExePath", ctypes.c_wchar * 260)]


def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k.Module32FirstW.argtypes = k.Module32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    return k


def find_process(exe="AOT3.exe"):
    """The process id of the first process with that file name, or None."""
    k = _k32()
    snap = k.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return None
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.szExeFile.lower() == exe.lower():
                return e.th32ProcessID
            ok = k.Process32NextW(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    return None


SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT, STILL_ACTIVE = 0x102, 259


class ProcessRef:
    """A cheap "is this process still running" check for a process id found once (find_process makes a snapshot of every process,
    far too much to repeat every 250 ms). While the process is open here its id cannot be given to another program, so a running
    handle always means the same process. alive() is one WaitForSingleObject with a zero wait on that handle. When the handle
    cannot be opened (a process of a more privileged user) it falls back to OpenProcess and GetExitCodeProcess on every check.
    close() lets go of the handle."""

    def __init__(self, pid, k32=None):
        self.pid = pid
        self.k = k32 or _k32()
        self.h = self.k.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid) or None

    def alive(self):
        k = self.k
        if self.h:
            return k.WaitForSingleObject(self.h, 0) == WAIT_TIMEOUT
        h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, self.pid)
        if not h:
            return False                      # not openable at all: gone (or not ours to watch)
        try:
            code = wintypes.DWORD(0)
            return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == STILL_ACTIVE
        finally:
            k.CloseHandle(h)

    def close(self):
        if self.h:
            self.k.CloseHandle(self.h)
            self.h = None


class Memory:
    """Reads another process's memory. Never writes. Use as a context manager or call close()."""

    def __init__(self, pid):
        self.pid = pid
        self.k = _k32()
        self.h = self.k.OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not self.h:
            raise OSError(tr("cannot open process %d for reading (error %d)") % (pid, ctypes.get_last_error()))
        self._modules = None

    def close(self):
        if self.h:
            self.k.CloseHandle(self.h)
            self.h = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def read(self, addr, n):
        buf = ctypes.create_string_buffer(n)
        got = ctypes.c_size_t(0)
        if not self.k.ReadProcessMemory(self.h, ctypes.c_void_p(addr), buf, n, ctypes.byref(got)) or got.value != n:
            raise OSError(tr("cannot read %d bytes at 0x%x") % (n, addr))
        return buf.raw

    def modules(self):
        """{lower case module name: (base, size)}."""
        if self._modules is None:
            out = {}
            snap = self.k.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, self.pid)
            if snap and snap != wintypes.HANDLE(-1).value:
                try:
                    e = MODULEENTRY32W()
                    e.dwSize = ctypes.sizeof(e)
                    ok = self.k.Module32FirstW(snap, ctypes.byref(e))
                    while ok:
                        out[e.szModule.lower()] = (e.modBaseAddr or 0, e.modBaseSize)
                        ok = self.k.Module32NextW(snap, ctypes.byref(e))
                finally:
                    self.k.CloseHandle(snap)
            self._modules = out
        return self._modules

    def describe(self, addr):
        """"AOT3.exe+0x3f67588" for an address inside a module (UE4SS's UseModuleOffsets), else "0x...". """
        for name, (base, size) in self.modules().items():
            if base <= addr < base + size:
                return "%s+0x%x" % (name, addr - base)
        return "0x%x" % addr


TYPES = {"u8": ("<B", 1), "u16": ("<H", 2), "u32": ("<I", 4), "u64": ("<Q", 8), "i8": ("<b", 1), "i16": ("<h", 2),
         "i32": ("<i", 4), "i64": ("<q", 8), "f32": ("<f", 4), "f64": ("<d", 8), "ptr": ("<Q", 8), "bool": ("<?", 1),
         "str": (None, 64), "wstr": (None, 128)}


def _tokens(expr):
    return re.findall(r"\[|\]|\+|-|[A-Za-z0-9_.]+", expr.replace(" ", ""))


def eval_address(expr, mem):
    """The address an expression names. Grammar: sum of terms joined by + or -, a term is a number (hex with 0x, or plain
    hex of 6 or more digits, else decimal), a module name (its base, case ignored) or [expression] (the 8 byte pointer read
    there). mem needs read(addr, n) and modules()."""
    toks = _tokens(expr)
    pos = [0]

    def term():
        t = toks[pos[0]] if pos[0] < len(toks) else None
        if t is None:
            raise ValueError(tr("an address expression ends too early: %r") % expr)
        pos[0] += 1
        if t == "[":
            v = sum_()
            if pos[0] >= len(toks) or toks[pos[0]] != "]":
                raise ValueError(tr("a [ without its ] in %r") % expr)
            pos[0] += 1
            return struct.unpack("<Q", mem.read(v, 8))[0]
        low = t.lower()
        if low.startswith("0x"):
            return int(low, 16)
        if re.match(r"^[0-9a-f]{6,16}$", low) and not low.isdigit():
            return int(low, 16)
        if low.isdigit():
            return int(low)
        mods = mem.modules()
        if low in mods:
            return mods[low][0]
        raise ValueError(tr("unknown name in an address: %s") % t)

    def sum_():
        v = term()
        while pos[0] < len(toks) and toks[pos[0]] in "+-":
            op = toks[pos[0]]
            pos[0] += 1
            v = v + term() if op == "+" else v - term()
        return v
    v = sum_()
    if pos[0] != len(toks):
        raise ValueError(tr("cannot read %r as an address") % expr)
    return v


def read_typed(mem, addr, kind):
    if kind not in TYPES:
        raise ValueError(tr("unknown type %s") % kind)
    fmt_, n = TYPES[kind]
    raw = mem.read(addr, n)
    if kind == "str":
        return raw.split(b"\0", 1)[0].decode("utf-8", "replace")
    if kind == "wstr":
        return raw.decode("utf-16-le", "replace").split("\0", 1)[0]
    v = struct.unpack(fmt_, raw)[0]
    if kind == "ptr":
        return "0x%x" % v
    if kind in ("f32", "f64"):
        return round(v, 6)
    return v


# ------------------------------------------------------------------ watches
class Watch:
    FIELDS = ("name", "source", "expr", "type", "enabled", "log")

    def __init__(self, name, source, expr, type="auto", enabled=True, log=False):
        if source not in ("state", "memory"):
            raise ValueError(tr("a watch reads the state or the memory"))
        if source == "memory" and type not in TYPES:
            raise ValueError(tr("a memory watch needs one of the types %s") % ", ".join(TYPES))
        if source == "state":
            parse_path(expr)
        self.name, self.source, self.expr, self.type, self.enabled, self.log = name or expr, source, expr, type, enabled, log
        self.value, self.prev, self.changes, self.changed_at, self.error, self.reads = None, None, 0, None, None, 0
        self.address = None

    def to_json(self):
        return {k: getattr(self, k) for k in self.FIELDS}

    @classmethod
    def from_json(cls, d):
        return cls(d.get("name"), d.get("source", "state"), d.get("expr", ""), d.get("type", "auto"), bool(d.get("enabled", True)),
                   bool(d.get("log", False)))


class Watches:
    """The watch list. update() reads every enabled watch and returns those whose value changed. Changes of a watch with log
    on are appended to <log folder>\\watches_<date>.csv (time, watch, old value, new value)."""

    def __init__(self, log_dir=None, store=None):
        self.items, self.log_dir, self.store = [], log_dir, store

    def add(self, w):
        if any(x.name == w.name for x in self.items):
            base, i = w.name, 2
            while any(x.name == "%s (%d)" % (base, i) for x in self.items):
                i += 1
            w.name = "%s (%d)" % (base, i)
        self.items.append(w)
        return w

    def remove(self, name):
        self.items = [w for w in self.items if w.name != name]

    def get(self, name):
        for w in self.items:
            if w.name == name:
                return w
        return None

    def update(self, state=None, mem=None, now=None):
        now = now or time.time()
        changed = []
        for w in self.items:
            if not w.enabled:
                continue
            try:
                if w.source == "state":
                    if state is None:
                        raise KeyError("no state")
                    v = get_path(state, w.expr)
                    v = show(v) if isinstance(v, (dict, list)) else v
                else:
                    if mem is None:
                        raise OSError(tr("the game is not running"))
                    w.address = eval_address(w.expr, mem)
                    v = read_typed(mem, w.address, w.type)
                w.error = None
            except (KeyError, OSError, ValueError, struct.error) as exc:
                w.error = tr("not there now") if isinstance(exc, KeyError) else str(exc)
                continue
            w.reads += 1
            if w.reads > 1 and v != w.value:
                w.prev, w.value, w.changes, w.changed_at = w.value, v, w.changes + 1, now
                changed.append(w)
                if w.log:
                    self._log(w, now)
                continue
            w.value = v
            if w.reads == 1:
                w.changed_at = now
        return changed

    def _log(self, w, now):
        if not self.log_dir:
            return
        try:
            os.makedirs(self.log_dir, exist_ok=True)
            path = os.path.join(self.log_dir, "watches_%s.csv" % time.strftime("%Y-%m-%d", time.localtime(now)))
            new = not os.path.exists(path)
            with open(path, "a", encoding="utf-8", newline="") as f:
                out = csv.writer(f)
                if new:
                    out.writerow(["time", "watch", "source", "old", "new"])
                out.writerow([time.strftime("%H:%M:%S", time.localtime(now)) + ".%03d" % int((now % 1) * 1000), w.name,
                              w.expr, show(w.prev), show(w.value)])
        except OSError:
            pass

    def save(self):
        if not self.store:
            return
        os.makedirs(os.path.dirname(self.store), exist_ok=True)
        tmp = self.store + ".part"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"format": 1, "watches": [w.to_json() for w in self.items]}, f, indent=1)
        os.replace(tmp, self.store)

    def load(self):
        try:
            with open(self.store, encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError, TypeError):
            return 0
        n = 0
        for d in doc.get("watches", []) if isinstance(doc, dict) else []:
            try:
                self.add(Watch.from_json(d))
                n += 1
            except (ValueError, TypeError):
                continue
        return n
