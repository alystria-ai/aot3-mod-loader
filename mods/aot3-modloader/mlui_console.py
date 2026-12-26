"""The Log tab's data: the log files of the loader, of every plugin and of every mod part, read as they grow.

Nothing here writes a log. Each source is a file. The console reads the last HistoryKB of it when the window opens, then only
what was added since (a file that shrank was cut back or moved to .old, so it is read from its start again). Each line gets a
level from its own words, since the logs are plain text from programs in C, C++ and Python.
"""
import collections
import glob
import os
import re
import time

LEVELS = ("debug", "info", "warning", "error")

# (key, label, path parts below the game folder) for the native files. The parts' logs come from the logs folder.
NATIVE = (("loader", "Loader", ("aot3_modloader.log",)),
          ("hook", "Hook", ("aot_bg_mod.log",)),
          ("aiplugin", "AI plugin", ("aot3_ai.log",)),
          ("launcher", "Launcher", ("plugins", "aot3_launcher.log")))

_ERROR = re.compile(r"\b(error|errors|failed|failure|traceback|exception|crash|crashed|could not|cannot|can't|fatal)\b", re.I)
_WARN = re.compile(r"\b(warn|warning|warnings|not loaded|skipped|refused|left down|missing|retry|retrying|timed out|"
                   r"did not|not found|needs attention|stale)\b", re.I)
_DEBUG = re.compile(r"\b(debug|dbg|trace)\b|^\s*\[debug\]", re.I)
_ZERO = re.compile(r"\b0 (failed|errors?|problems?)\b", re.I)
# lines that say all is well with a word that sounds bad: the crash dump setting, a quiet answer in the background, a mod the player switched off
_FINE = re.compile(r"^\s*crash dumps on\b|, answered ok\s*$|, switched off in load_order\.txt\s*$", re.I)
_TAG = re.compile(r"\b(DEBUG|INFO|WARNING|WARN|ERROR|CRITICAL)\b[:\]]?")
_TIME = re.compile(r"^\s*(?:\d{4}-\d{2}-\d{2}[ T])?(\d{2}:\d{2}:\d{2})(?:[.,]\d+)?\s*")


def level_of(text):
    m = _TAG.search(text[:60])
    if m:
        t = m.group(1).upper()
        return {"WARN": "warning", "CRITICAL": "error"}.get(t, t.lower())
    if _FINE.search(text):
        return "info"
    clean = _ZERO.sub("", text)
    if _ERROR.search(clean):
        return "error"
    if _WARN.search(clean):
        return "warning"
    if _DEBUG.search(clean):
        return "debug"
    return "info"


def split_time(text):
    """("12:01:02", rest) when the line starts with a time, else ("", text)."""
    m = _TIME.match(text)
    if not m:
        return "", text
    return m.group(1), text[m.end():]


class Source:
    def __init__(self, key, label, path):
        self.key, self.label, self.path = key, label, path
        self.offset = None
        self.partial = b""
        self.skip_first = False

    def read_new(self, history_bytes):
        """New complete lines since the last read (the first read starts history_bytes before the end)."""
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        first = self.offset is None
        offset = max(0, size - history_bytes) if first else self.offset
        if size < offset:                      # cut back or rotated: read the new file from its start
            self.offset = offset = 0
            self.partial, self.skip_first = b"", False
        if size == offset:
            return []
        try:
            with open(self.path, "rb") as f:
                if first and offset:
                    f.seek(offset - 1)
                    self.skip_first = f.read(1) != b"\n"
                f.seek(offset)
                data = f.read(size - offset)
        except OSError:
            return []
        self.offset = offset + len(data)
        if self.skip_first:
            _, newline, data = data.partition(b"\n")
            self.skip_first = not newline
        data = self.partial + data
        parts = data.split(b"\n")
        self.partial = parts.pop()
        return [p.rstrip(b"\r").decode("utf-8", "replace") for p in parts if p.strip()]


def discover(paths):
    """Every log the Log tab can show, as Sources, native files first, then the supervisor, then each part by name."""
    out = []
    if paths.game:
        for key, label, parts in NATIVE:
            out.append(Source(key, label, os.path.join(paths.game, *parts)))
    sup = os.path.join(paths.logs, "supervisor.log")
    out.append(Source("supervisor", "Supervisor", sup))
    for path in sorted(glob.glob(os.path.join(paths.logs, "*.log"))):
        name = os.path.splitext(os.path.basename(path))[0]
        if name == "supervisor":
            continue
        out.append(Source(name, name, path))
    ui = paths.ui_file("modloader_ui.log")
    if not any(s.path == ui for s in out):
        out.append(Source("window", "Mod Loader window", ui))
    return out


class Line:
    __slots__ = ("seq", "when", "source", "level", "text")

    def __init__(self, seq, when, source, level, text):
        self.seq, self.when, self.source, self.level, self.text = seq, when, source, level, text

    def plain(self):
        return "%s  [%s]  %s" % (self.when or "        ", self.source, self.text)


class Console:
    """The lines of every source, newest last, at most max_lines."""

    def __init__(self, sources, max_lines=5000, history_kb=64):
        self.sources = {s.key: s for s in sources}
        self.lines = collections.deque(maxlen=max_lines)
        self.history = history_kb * 1024
        self.seq = 0
        self.cleared_at = 0

    def add_sources(self, sources):
        for s in sources:
            if s.key not in self.sources:
                self.sources[s.key] = s

    def poll(self):
        """Read every source, return the new Lines (also kept in self.lines)."""
        new = []
        for s in self.sources.values():
            for text in s.read_new(self.history):
                when, rest = split_time(text)
                self.seq += 1
                new.append(Line(self.seq, when, s.key, level_of(rest), rest))
        # lines of several files read in one pass are put in time order where both have a time
        new.sort(key=lambda l: (l.when or "99", l.seq))
        for l in new:
            self.lines.append(l)
        return new

    def clear(self):
        self.lines.clear()
        self.cleared_at = self.seq

    def resize(self, max_lines):
        self.lines = collections.deque(self.lines, maxlen=max_lines)


def matcher(query, regex=False, case=False):
    """A function text -> bool for the search box, or None for an empty query. A bad regular expression matches as plain text."""
    if not query:
        return None
    if regex:
        try:
            rx = re.compile(query, 0 if case else re.I)
            return lambda t: bool(rx.search(t))
        except re.error:
            pass
    q = query if case else query.lower()
    return (lambda t: q in t) if case else (lambda t: q in t.lower())


def visible(lines, levels=None, sources=None, query="", regex=False):
    """The lines the filters let through. levels and sources are sets (None means all)."""
    m = matcher(query, regex)
    out = []
    for l in lines:
        if levels is not None and l.level not in levels:
            continue
        if sources is not None and l.source not in sources:
            continue
        if m and not (m(l.text) or m(l.source)):
            continue
        out.append(l)
    return out


def counts(lines):
    c = collections.Counter(l.level for l in lines)
    return {lv: c.get(lv, 0) for lv in LEVELS}


class UiLog:
    """The window's own log, modloader_ui.log in the window's folder (cut back past 256 KB)."""

    def __init__(self, path, verbose=False):
        self.path, self.verbose = path, verbose

    def write(self, msg, debug=False):
        if debug and not self.verbose:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            if os.path.exists(self.path) and os.path.getsize(self.path) > 256 * 1024:
                os.replace(self.path, self.path + ".old")
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + ("[debug] " if debug else "") + msg + "\n")
        except OSError:
            pass
