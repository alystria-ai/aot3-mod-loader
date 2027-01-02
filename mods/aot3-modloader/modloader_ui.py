"""The Mod Loader window for Attack on Titan 3, like the UE4SS GUI: its own window beside the game.

Tabs: Overview (is it working, in plain words, with what to do about each problem), Mods (a card per mod, plugin and other mod
with its status, an on and off switch and a drawer of details, how other mods' dinput8.dll load, restart), Log (every log, filters,
search), Settings (ModLoader-settings.ini), Keys, and for modders Game data (the data of AOT3 Game State as a searchable tree with a
property view), Watches (values over time, Game data paths or raw memory) and Export (the dumpers: units, state, missions, bonds,
plugins, hotkeys, a plugin header, memory, a support bundle). A help card (F1) says how to add a mod. The tabs sit in a sidebar
on the left under the wings emblem, with a status card at its foot. Cards, buttons and pills are rounded with smooth pictures that
mlui_art.py draws at run time (Tk itself has no rounded corners).

The supervisor of AOT3 Launcher starts it hidden with the game (part "modloaderui", port 8805). It shows on its key (an AOT3
Hotkeys action, F3 by default) or at game start when [GUI] OpenAtStart=1 (it waits until the game window exists, then
shows beside it). It never takes the focus: it is shown with SW_SHOWNOACTIVATE and raised with SWP_NOACTIVATE, on its key too, and
the player clicks it to use it. The same key hides it again, from the game and from the window itself (shown or hidden is what
counts, not who has the focus), and so does Esc. Closing the window only hides it, the part ends with the game.

python modloader_ui.py [--port 8805] [--target-title AOT3] [--show] [--open-now]
  --show     show the window at once, raised above the game (for a developer)
  --open-now show it at once the way OpenAtStart does, without waiting for the game (for tests)
python modloader_ui.py --demo FOLDER --shots OUT [--anywhere] [--dpi 1.5] [--size 1366x768] [--only overview,mods]
  draws every tab with the sample data in FOLDER into OUT\\*.png, then exits (the gallery pictures). The window is drawn on the invisible screen DISPLAY9, or with --anywhere as a ghost on the
  primary screen: nearly transparent, clicks go through it, never activated, no taskbar button.

HTTP on 127.0.0.1:<port>: GET /health, POST /key/toggle, /key/restart_all, /key/dump_units (from AOT3 Hotkeys), POST /show and
/hide. A request with an Origin header (a web page) or another Host is refused.
"""
import argparse
import atexit
import builtins
import json
import os
import queue
import socket
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tkinter import ttk

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from modloader_strings import tr
import mlui_console as con  # noqa: E402
import mlui_dumpers as dmp  # noqa: E402
import mlui_filemods as fmods  # noqa: E402
import mlui_keys as keys  # noqa: E402
import mlui_art as art  # noqa: E402
import mlui_live as live  # noqa: E402
import mlui_mods as mods  # noqa: E402
import mlui_settings as cfg  # noqa: E402
import mlui_view as view  # noqa: E402
import mlui_win as win  # noqa: E402
try:
    import othermods  # noqa: E402     # tidy at start: mods copied in with their zip's own folder
except ImportError:                    # a copy of the files without it still works
    othermods = None
from mlui_paths import Paths, ensure_dir  # noqa: E402


def N_(text):
    """Marks an English text that is shown later through tr (a sink or a table), so test_texts finds it."""
    return text


def _t(text):
    """tr for anything a widget may be given (a number or a list is shown as it is)."""
    return tr(text) if isinstance(text, str) else text

VERSION = "1.0.0"
TITLE = "Mod Loader for Attack on Titan 3"
PORT = 8805
HOTKEYS_PORT = 8802
GAMESTATE_PORT = 8797
HEALTH_S = 3.0           # how often the worker asks every part's /health while the window shows or AOT3 Hotkeys is down
HIDDEN_LOOK_S = 0.5        # the loops of a hidden window look this often for something to do, a shown one every 0.1 s
HEALTH_HIDDEN_S = 15.0   # ... while the window is hidden and AOT3 Hotkeys is up (nobody sees the header, the fallback key is off)
HARD_QUIT_S = 0.8        # after a quit request the supervisor's wrapper ends the part by itself when the Tk loop has not (see run_part)

# One accent, the green of the Survey Corps cloaks, on a deep green graphite ladder: side is the sidebar, bg the page, panel the cards
# on it, panel2 a raised control, panel3 its hover, field a well (inputs, trees, the log). The three tones (ok, warn, bad) only ever
# mean a status. brand, brand_edge, wing_a, wing_b and emblem_line are the colours of the wings emblem (wing_a is also the knob of a
# switch that is on). Every text colour keeps at least 4.5 to 1 contrast on bg, panel, field and the sidebar (a test checks it).
PALETTES = {
    "dark": {"bg": "#0d1311", "side": "#090d0c", "panel": "#141c19", "panel2": "#1c2622", "panel3": "#26332e", "field": "#0a0f0d",
             "ink": "#e8f0ec", "muted": "#93a59d", "line": "#212d29", "line2": "#354640", "accent": "#3cc180", "accent_hi": "#7fdcaa",
             "accent_ink": "#04150c", "accent_soft": "#123222", "ok": "#8bd66b", "warn": "#f0b44a", "bad": "#ff7d72",
             "select": "#173d2a", "brand": "#1d5a3a", "brand_edge": "#3cc180", "wing_a": "#f1eee4", "wing_b": "#6ea8e0",
             "emblem_line": "#0a1f14"},
    "light": {"bg": "#eef3f0", "side": "#e1e9e4", "panel": "#ffffff", "panel2": "#f2f6f4", "panel3": "#e3ebe7", "field": "#f7faf8",
              "ink": "#0f1a15", "muted": "#4b5b54", "line": "#d7e1dc", "line2": "#b3c4bb", "accent": "#1d7d4f", "accent_hi": "#145c39",
              "accent_ink": "#ffffff", "accent_soft": "#dff0e6", "ok": "#2f6b12", "warn": "#8a5a00", "bad": "#b3261e",
              "select": "#cfe8da", "brand": "#1f6b44", "brand_edge": "#2f9e66", "wing_a": "#ffffff", "wing_b": "#4f8fd0",
              "emblem_line": "#0b2618"},
}
LEVEL_NAMES = {"debug": N_("Debug"), "info": N_("Info"), "warning": N_("Warning"), "error": N_("Error")}
LEVEL_COLOR = {"debug": "muted", "info": "ink", "warning": "warn", "error": "bad"}
STATUS_COLOR = {"loaded": "ok", "up": "ok", "failed": "bad", "down": "bad", "gone": "bad", "skipped": "warn", "off": "muted",
                "stopped": "warn", "new": "accent", "pending": "warn", "starting": "warn", "not running": "muted"}


# ====================================================================== services (live, or the demo data for screenshots)
def healthy(port, timeout=0.4):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=timeout).close()
    except OSError:
        return False
    try:
        with live.LOCAL.open("http://127.0.0.1:%d/health" % port, timeout=1.5) as r:
            return bool(json.loads(r.read()).get("ok", True))
    except Exception:              # noqa: BLE001
        return False


class LiveServices:
    GAME_LOOKUP_S = 2.0           # how long a "no game process" answer stands before the process list is read again

    def __init__(self, paths):
        self.paths = paths
        self._mem, self._pid = None, None
        self._game, self._lookup_at = None, None      # the cached game (a live.ProcessRef) and when the process list was last read
        self.clock = time.monotonic
        self.lookups = 0                              # how many times the whole process list was read (tests count it)

    def state(self):
        return live.fetch_state(GAMESTATE_PORT)

    def actions(self):
        rows, err = keys.fetch_actions(HOTKEYS_PORT)
        if rows is None:
            return keys.rows_from_files(self.paths.mods), err
        return rows, None

    def health(self, port):
        return healthy(port)

    def game_pid(self):
        """The game's process id or None. The id is found once with a snapshot of the process list and then only checked for being
        alive (one zero wait on a process handle, no snapshot), because the Watches page asks every 250 ms. The list is read again
        only when the cached process has ended, and when no game was found at most every GAME_LOOKUP_S seconds."""
        if self._game is not None:
            if self._game.alive():
                return self._game.pid
            self.forget_game()
        now = self.clock()
        if self._lookup_at is not None and now - self._lookup_at < self.GAME_LOOKUP_S:
            return None
        self._lookup_at = now
        self.lookups += 1
        try:
            pid = live.find_process("AOT3.exe")
        except OSError:
            return None
        if not pid:
            return None
        self._game = live.ProcessRef(pid)
        return pid

    def forget_game(self):
        """The cached game process is gone (or a read from it failed): let go of it and of the memory handle, the next
        game_pid() looks at the process list again."""
        if self._game is not None:
            self._game.close()
        self._game, self._lookup_at = None, None
        self.close_memory()

    def memory(self):
        pid = self.game_pid()
        if not pid:
            self.close_memory()
            return None
        if self._pid != pid:
            self.close_memory()
            try:
                self._mem, self._pid = live.Memory(pid), pid
            except OSError:
                return None
        return self._mem

    def close_memory(self):
        if self._mem:
            self._mem.close()
        self._mem, self._pid = None, None

    def name_unit(self, unit, name):
        return live.name_unit(unit, name, GAMESTATE_PORT)

    def open_hotkeys(self):
        return keys.open_hotkeys_page(HOTKEYS_PORT)


class DemoMemory:
    """Sample memory for the screenshots: AOT3.exe at a fixed base and a save root with a mission id and a play time."""
    BASE, ROOT = 0x7FF6A1200000, 0x1EA0F400000

    def modules(self):
        return {"aot3.exe": (self.BASE, 0x4800000)}

    def read(self, addr, n):
        import struct
        data = {self.BASE + 0x3F67588: struct.pack("<Q", self.ROOT), self.ROOT + 0x2F3AC: struct.pack("<H", 2030),
                self.ROOT + 0x2F3A0: struct.pack("<d", 9007.3 + (time.time() % 1000)), self.ROOT + 0x94850: struct.pack("<f", 18.0)}
        for a, b in data.items():
            if a <= addr < a + len(b):
                return (b[addr - a:] + bytes(n))[:n]
        return bytes((addr + i) * 7 & 0xFF for i in range(n))

    def describe(self, addr):
        return "AOT3.exe+0x%x" % (addr - self.BASE) if self.BASE <= addr < self.BASE + 0x4800000 else "0x%x" % addr

    def close(self):
        pass


class DemoServices(LiveServices):
    def __init__(self, paths, folder):
        super().__init__(paths)
        with open(os.path.join(folder, "demo.json"), encoding="utf-8") as f:
            self.demo = json.load(f)
        self.t0 = time.time()

    def state(self):
        import math
        doc = json.loads(json.dumps(self.demo["state"]))
        t = time.time() - self.t0
        doc["play_time_s"] = round(doc.get("play_time_s", 0) + t, 1)
        if doc.get("player", {}).get("pos"):
            doc["player"]["pos"][0] = round(doc["player"]["pos"][0] + 0.4 * math.sin(t / 2.0), 2)
        for i, c in enumerate(doc.get("characters") or []):
            if c.get("dist_m") is not None:
                c["dist_m"] = round(c["dist_m"] + 0.3 * math.sin(t / 1.5 + i), 1)
        if doc.get("camera"):
            doc["camera"]["yaw_deg"] = round(doc["camera"]["yaw_deg"] + 6 * math.sin(t / 3.0), 1)
        return doc, None

    def actions(self):
        return self.demo["actions"], None

    def health(self, port):
        return port in self.demo.get("up_ports", [])

    def game_pid(self):
        return self.demo.get("game_pid")

    def memory(self):
        return DemoMemory()

    def name_unit(self, unit, name):
        return {"ok": True}

    def open_hotkeys(self):
        return 200


# ====================================================================== small widgets
mix = art.mix


def round_rect(cv, x1, y1, x2, y2, r, **kw):
    """A rounded rectangle on a canvas (a smoothed polygon). r is clipped to half the shorter side, so r large makes a pill."""
    r = max(0, min(int(r), (x2 - x1) // 2, (y2 - y1) // 2))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return cv.create_polygon(pts, smooth=True, **kw)


# The icon of each tab in the sidebar (Segoe Fluent Icons, or Segoe MDL2 Assets on Windows 10). Without either font the names stand alone.
ICONS = {"Overview": "", "Mods": "", "Log": "", "Settings": "", "Keys": "", "Game data": "",
         "Watches": "", "Export": "", "help": "", "search": ""}


class Theme:
    """Colours, fonts, sizes and pictures of the window: a deep green graphite ladder with the Survey Corps green as its one accent,
    Segoe UI Variable throughout (Segoe UI when the Variable family is not installed), small caps section labels, rounded cards.
    Sizes come from one 4 px grid: th.u(n) is n pixels at 100 % screen scaling, times the Windows scaling of the screen (dpi) and
    the FontScale setting. Fonts are in points, Tk scales those itself. The type scale is 8 caps label, 9 small, 10 body, 12 h3,
    16 h2, 22 page title, 26 hero. th.art makes the smooth pictures (corners, pills, switches, badges, the emblem)."""

    def __init__(self, root, name="dark", scale=1.0, dpi=None):
        self.root, self.name, self.scale = root, name, scale
        if dpi is None:
            try:
                dpi = root.winfo_fpixels("1i") / 96.0
            except tk.TclError:
                dpi = 1.0
        self.dpi = min(4.0, max(1.0, float(dpi)))
        self.ui = self.dpi * scale
        self.c = dict(PALETTES.get(name, PALETTES["dark"]))
        for tone in ("ok", "warn", "bad"):
            self.c[tone + "_soft"] = mix(self.c["panel"], self.c[tone], 0.14)
        self.art = art.Art(root)
        fam = set(tkfont.families(root))
        body = next((f for f in ("Segoe UI Variable Text", "Segoe UI") if f in fam), "TkDefaultFont")
        semi = next((f for f in ("Segoe UI Variable Text Semibold", "Segoe UI Semibold") if f in fam), None)
        disp = next((f for f in ("Segoe UI Variable Display Semib", "Segoe UI Semibold") if f in fam), semi)
        mono = next((f for f in ("Cascadia Mono", "Consolas") if f in fam), "TkFixedFont")
        icons = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in fam), None)
        self.families = {"body": body, "semibold": semi, "display": disp, "mono": mono, "icons": icons}
        s = lambda n: max(7, int(round(n * scale)))         # noqa: E731

        def strong(face, n):
            """A semibold face is a family of its own on Windows, so it is named without the bold flag. Without one, bold."""
            return (face, s(n)) if face else (body, s(n), "bold")
        self.f = {"body": (body, s(10)), "bold": strong(semi, 10), "small": (body, s(9)), "smallb": strong(semi, 9),
                  "eyebrow": strong(semi, 8), "title": strong(disp, 22), "h2": strong(disp, 16), "h3": strong(semi, 12),
                  "mono": (mono, s(10)), "monos": (mono, s(9)), "big": strong(disp, 20), "hero": strong(disp, 26),
                  "tab": strong(semi, 10), "nav": strong(semi, 10), "glyph": strong(semi, 13), "num": strong(disp, 24),
                  "brand": strong(disp, 15), "tile": strong(disp, 17)}
        self.f["chevron"] = (icons, s(9)) if icons else self.f["glyph"]
        self.f["icon"] = (icons, s(12)) if icons else self.f["body"]
        self.f["icon_s"] = (icons, s(10)) if icons else self.f["small"]
        self.chevron = {False: "", True: ""} if icons else {False: "▸", True: "▾"}      # closed, open
        self.icons = dict(ICONS) if icons else {k: "" for k in ICONS}
        self.row = self.u(30)

    def u(self, n):
        """n pixels of the 100 % layout, scaled to this screen."""
        return int(round(n * self.ui)) if n == 0 else max(1, int(round(n * self.ui)))

    def style(self):
        c, st = self.c, ttk.Style(self.root)
        st.theme_use("clam")
        st.configure(".", background=c["bg"], foreground=c["ink"], fieldbackground=c["field"], bordercolor=c["line"],
                     lightcolor=c["line"], darkcolor=c["line"], troughcolor=c["panel"], focuscolor=c["accent"],
                     selectbackground=c["select"], selectforeground=c["ink"], insertcolor=c["ink"], font=self.f["body"])
        st.configure("Treeview", background=c["field"], fieldbackground=c["field"], foreground=c["ink"], rowheight=self.row,
                     bordercolor=c["field"], borderwidth=0, font=self.f["body"])
        st.map("Treeview", background=[("selected", c["select"])], foreground=[("selected", c["ink"])])
        st.configure("Treeview.Heading", background=c["field"], foreground=c["muted"], relief="flat", font=self.f["smallb"],
                     bordercolor=c["line"], lightcolor=c["field"], darkcolor=c["line"], padding=(self.u(10), self.u(7)))
        st.map("Treeview.Heading", background=[("active", c["panel2"])], foreground=[("active", c["ink"])])
        st.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        # scrollbars: a slim thumb in a quiet trough, no arrow buttons (the wheel, a drag and a click in the trough all work)
        bar = self.u(10)
        for o, side in (("Vertical", "ns"), ("Horizontal", "we")):
            st.layout("%s.TScrollbar" % o, [("%s.Scrollbar.trough" % o, {"sticky": side, "children": [
                ("%s.Scrollbar.thumb" % o, {"expand": "1", "sticky": "nswe"})]})])
            st.configure("%s.TScrollbar" % o, background=c["line2"], troughcolor=c["bg"], bordercolor=c["bg"], lightcolor=c["line2"],
                         darkcolor=c["line2"], gripcount=0, arrowsize=bar, width=bar, relief="flat")
            st.map("%s.TScrollbar" % o, background=[("pressed", c["accent"]), ("active", c["muted"])],
                   lightcolor=[("pressed", c["accent"]), ("active", c["muted"])], darkcolor=[("pressed", c["accent"]), ("active", c["muted"])])
        for name, trough in (("Well", "field"), ("Card", "panel")):
            st.layout("%s.Vertical.TScrollbar" % name, st.layout("Vertical.TScrollbar"))
            st.configure("%s.Vertical.TScrollbar" % name, background=c["line2"], troughcolor=c[trough], bordercolor=c[trough],
                         lightcolor=c["line2"], darkcolor=c["line2"], gripcount=0, arrowsize=bar, width=bar, relief="flat")
            st.map("%s.Vertical.TScrollbar" % name, background=[("pressed", c["accent"]), ("active", c["muted"])],
                   lightcolor=[("pressed", c["accent"]), ("active", c["muted"])], darkcolor=[("pressed", c["accent"]), ("active", c["muted"])])
        st.configure("TEntry", fieldbackground=c["field"], foreground=c["ink"], bordercolor=c["line2"], lightcolor=c["field"],
                     darkcolor=c["field"], padding=(self.u(10), self.u(6)), insertcolor=c["ink"])
        st.map("TEntry", bordercolor=[("focus", c["accent"]), ("hover", c["muted"])], lightcolor=[("focus", c["field"])],
               darkcolor=[("focus", c["field"])])
        # the entry inside a rounded search field: the field draws the edge, the entry has none of its own
        st.configure("Field.TEntry", fieldbackground=c["field"], foreground=c["ink"], bordercolor=c["field"], lightcolor=c["field"],
                     darkcolor=c["field"], padding=(self.u(4), self.u(6)), insertcolor=c["ink"])
        st.map("Field.TEntry", bordercolor=[("focus", c["field"]), ("hover", c["field"])], lightcolor=[("focus", c["field"])],
               darkcolor=[("focus", c["field"])])
        st.configure("TCombobox", fieldbackground=c["field"], background=c["panel2"], foreground=c["ink"], arrowcolor=c["muted"],
                     bordercolor=c["line2"], lightcolor=c["field"], darkcolor=c["field"], padding=(self.u(10), self.u(5)),
                     arrowsize=self.u(14))
        st.map("TCombobox", fieldbackground=[("readonly", c["field"])], foreground=[("readonly", c["ink"])],
               selectbackground=[("readonly", c["field"])], selectforeground=[("readonly", c["ink"])],
               bordercolor=[("focus", c["accent"]), ("hover", c["muted"])], arrowcolor=[("hover", c["ink"])],
               background=[("active", c["panel3"])])
        self.root.option_add("*TCombobox*Listbox.background", c["panel2"])
        self.root.option_add("*TCombobox*Listbox.foreground", c["ink"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", c["select"])
        self.root.option_add("*TCombobox*Listbox.font", self.f["body"])
        st.configure("TPanedwindow", background=c["bg"])
        st.configure("Sash", sashthickness=self.u(8), background=c["bg"], bordercolor=c["bg"], lightcolor=c["bg"], darkcolor=c["bg"])
        return st

    def tone(self, name):
        """The text colour of a tone: ok, warn, bad, accent or muted."""
        return self.c.get({"accent": "accent_hi"}.get(name, name), self.c["muted"])

    def soft(self, name):
        """The tinted background that goes with a tone."""
        if name == "accent":
            return self.c["accent_soft"]
        return self.c.get(name + "_soft", self.c["panel2"])

    def color(self, name):
        """A palette colour by its name, or the colour itself when it is one already."""
        return self.c.get(name, name)

    def hue(self, name):
        """The three colours of a mod's icon tile (fill, edge, letter): a hue of its own from its name, calm on the card."""
        dark = self.name != "light"
        ink = art.hue_color(name, 0.74 if dark else 0.30, 0.55)
        return mix(self.c["panel"], ink, 0.16 if dark else 0.12), mix(self.c["panel"], ink, 0.34 if dark else 0.30), ink


def inside(widget, ancestor):
    while widget is not None:
        if widget is ancestor:
            return True
        widget = getattr(widget, "master", None)
    return False


def hoverable(widget, enter, leave):
    """enter() when the pointer comes into widget or any child of it, leave() once it has left all of them. A child gets its own
    Enter and Leave when the pointer crosses it, so a plain bind on the parent would flicker."""
    state = {"on": False}

    def check():
        if not state["on"]:
            return
        try:
            if not widget.winfo_exists():                 # the card was rebuilt while the pointer was on it
                return
            under = widget.winfo_containing(*widget.winfo_pointerxy())
        except (tk.TclError, KeyError):
            under = None
        if not inside(under, widget):
            state["on"] = False
            leave()

    def go_in(_e=None):
        if not state["on"]:
            state["on"] = True
            enter()

    def go_out(_e=None):
        widget.after(30, check)

    def bind(w):
        w.bind("<Enter>", go_in, add="+")
        w.bind("<Leave>", go_out, add="+")
        for k in w.winfo_children():
            bind(k)
    bind(widget)


def rounded(widget, th, r, fill=None, edge=None, outer=None, **kw):
    """Give a Frame or a Label smooth rounded corners (see mlui_art.Rounded). The widget keeps them as widget.round."""
    widget.round = art.Rounded(widget, th.art, r, fill or widget.cget("bg"), edge, outer, **kw)
    return widget.round


class Btn(tk.Label):
    """A rounded flat button. kind: primary (accent fill), ghost (raised fill), danger (red text), quiet (text only, a fill on
    hover). It shows a hover colour while the pointer is on it and a pressed colour while the mouse button is down, and acts on the
    release."""

    def __init__(self, parent, th, text, command=None, kind="ghost", small=False, **kw):
        self.th, self.kind, self.command, self.enabled, self.down = th, kind, command, True, False
        self.no_toggle = True
        super().__init__(parent, text=tr(text), font=th.f["smallb" if small else "bold"], cursor="hand2",
                         padx=th.u(13 if small else 18), pady=th.u(5 if small else 8), bd=0, highlightthickness=1, **kw)
        self.hover = False
        rounded(self, th, th.u(7 if small else 9), th.c["panel2"], th.c["line"])
        self.paint()
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False, down=False))
        self.bind("<ButtonPress-1>", lambda e: self._set(down=True))
        self.bind("<ButtonRelease-1>", self._release)

    def _set(self, hover=None, down=None):
        if hover is not None:
            self.hover = hover
        if down is not None:
            self.down = down
        self.paint()

    def paint(self, hover=None):
        c = self.th.c
        hover = self.hover if hover is None else hover
        try:
            around = self.master.cget("bg")
        except tk.TclError:
            around = c["panel"]
        if not self.enabled:
            idle = c["panel2"] if self.kind != "quiet" else around
            self.configure(bg=idle, fg=mix(c["muted"], idle, 0.5), highlightbackground=idle, highlightcolor=idle)
            self.round.paint(fill=idle, edge=idle, outer=around)
            return
        down = self.down
        if self.kind == "primary":
            bg = mix(c["accent"], "#000000", 0.2) if down else c["accent_hi"] if hover else c["accent"]
            fg, edge = c["accent_ink"], bg
        elif self.kind == "quiet":
            bg = c["panel3"] if down else c["panel2"] if hover else around
            fg, edge = (c["accent_hi"] if hover else c["muted"]), bg
        elif self.kind == "danger":
            bg = c["panel"] if down else self.th.soft("bad") if hover else c["panel2"]
            fg, edge = c["bad"], c["bad"] if hover else c["panel2"]
        else:
            # ghost: a raised fill with a hairline edge, lighter on hover, the accent edge while the mouse button is down
            bg = c["panel"] if down else c["panel3"] if hover else c["panel2"]
            fg, edge = c["ink"], (c["accent"] if down else c["line2"] if hover else c["line"])
        self.configure(bg=bg, fg=fg, highlightbackground=edge, highlightcolor=edge)
        self.round.paint(fill=bg, edge=edge, outer=around)

    def set_enabled(self, on):
        self.enabled = bool(on)
        self.configure(cursor="hand2" if on else "arrow")
        self.paint()

    def set_text(self, text):
        self.configure(text=tr(text))

    def _release(self, e):
        was = self.down
        self._set(down=False)
        try:
            x, y = e.x_root - self.winfo_rootx(), e.y_root - self.winfo_rooty()     # the release may come from a corner piece
        except (tk.TclError, TypeError):
            x, y = e.x, e.y
        if was and self.enabled and self.command and 0 <= x < self.winfo_width() and 0 <= y < self.winfo_height():
            self.command()

    def _click(self, e=None):
        """What a click does (a test can call it)."""
        if self.enabled and self.command:
            self.command()


class Toggle(tk.Canvas):
    """The on and off switch: a smooth 42 by 24 pill that fills with the accent when on, the knob slides to the right, and it
    lights up on hover."""

    def __init__(self, parent, th, value=False, command=None, bg=None):
        self.th, self.value, self.command, self.hover = th, bool(value), command, False
        self.no_toggle = True
        self.w, self.h = th.u(42), th.u(24)
        if bg is None:
            try:
                bg = parent.cget("bg")
            except tk.TclError:
                bg = th.c["panel"]
        super().__init__(parent, width=self.w, height=self.h, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.bind("<Button-1>", self._click)
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.draw()

    def _hover(self, on):
        self.hover = on
        self.draw()

    def draw(self):
        c = self.th.c
        self.delete("all")
        if self.value:
            track, edge, knob = (c["accent_hi"] if self.hover else c["accent"]), None, c["wing_a"]
        else:
            track, edge, knob = (c["line2"] if self.hover else c["panel3"]), c["line2"], (c["ink"] if self.hover else c["muted"])
        self.create_image(0, 0, image=self.th.art.switch(self.w, self.h, self.value, track, knob, self.cget("bg"), edge), anchor="nw")

    def set(self, v):
        self.value = bool(v)
        self.draw()

    def _click(self, e=None):
        self.set(not self.value)
        if self.command:
            self.command(self.value)


class Pill(tk.Label):
    """A filter or jump choice: a fully rounded outline, lifted on hover, filled with a tint of its tone (the accent) while it is on."""

    def __init__(self, parent, th, text, command=None, selected=False, small=False, tone=None):
        self.th, self.command, self.selected, self.tone = th, command, selected, tone
        self.no_toggle = True
        font = th.f["smallb" if small else "bold"]
        pady = th.u(4 if small else 7)
        super().__init__(parent, text=tr(text), font=font, padx=th.u(13 if small else 16), pady=pady, cursor="hand2", bd=0,
                         highlightthickness=1)
        h = tkfont.Font(font=font).metrics("linespace") + 2 * pady + 2
        rounded(self, th, h // 2, th.c["bg"], th.c["line"])
        self.paint(False)
        self.bind("<Enter>", lambda e: self.paint(True))
        self.bind("<Leave>", lambda e: self.paint(False))
        self.bind("<Button-1>", lambda e: self.command and self.command())

    def paint(self, hover=False):
        c = self.th.c
        if self.selected and self.tone:
            bg, fg, edge = self.th.soft(self.tone), c[self.tone], c[self.tone]
        elif self.selected:
            bg, fg, edge = c["accent_soft"], c["accent_hi"], c["accent"]
        else:
            try:
                around = self.master.cget("bg")
            except tk.TclError:
                around = c["bg"]
            bg, fg, edge = (c["panel2"] if hover else around), (c["ink"] if hover else c["muted"]), (c["line2"] if hover else c["line"])
        self.configure(bg=bg, fg=fg, highlightbackground=edge, highlightcolor=edge)
        self.round.paint(fill=bg, edge=edge)

    def select(self, on):
        self.selected = on
        self.paint(False)


class Chip(tk.Canvas):
    """A status pill: a dot and a word on a smooth rounded tint of the tone (ok, warn, bad, accent, muted). One canvas drawing (the
    pill, the dot, the word), so it is a true pill. big makes the larger size, minw gives a minimum width (the pills of a column of
    cards then line up). cget("text") is the word and cget("bg") the tint, like the label it replaced."""

    def __init__(self, parent, th, text="", tone="muted", big=False, minw=0):
        try:
            outer = parent.cget("bg")
        except tk.TclError:
            outer = th.c["panel"]
        super().__init__(parent, bd=0, highlightthickness=0, bg=outer)
        self.th, self.big, self.minw = th, big, minw
        self.font = tkfont.Font(font=th.f["bold" if big else "smallb"])
        self.fill = self.ink = ""
        self.set(text, tone)

    def set(self, text, tone):
        th = self.th
        text = _t(text)                  # the pill is sized from the words it shows, so measure the translated ones
        self.tone, self.shown = tone, text
        self.fill = th.soft(tone)
        self.ink = th.tone(tone)
        pad, gap, d = th.u(12 if self.big else 11), th.u(7), th.u(7 if self.big else 6)
        tw = self.font.measure(text)
        w = max(self.minw, pad * 2 + d + gap + tw)
        h = self.font.metrics("linespace") + th.u(10 if self.big else 7)
        self.configure(width=w, height=h)
        self.delete("all")
        self.create_image(0, 0, image=th.art.pill(w, h, self.fill, self.cget("bg")), anchor="nw")
        cy = h // 2
        x = max(pad, (w - (d + gap + tw)) // 2)       # a pill wider than its word centres the dot and the word
        self.create_image(x, cy - d // 2, image=th.art.dot(d, self.ink, self.fill), anchor="nw")
        self.create_text(x + d + gap, cy, text=text, fill=self.ink, font=self.font, anchor="w")

    def cget(self, name):
        if name == "text":
            return self.shown
        if name in ("bg", "background"):
            return self.fill
        return super().cget(name)


class Seg(tk.Frame):
    """A choice of one out of a few, side by side, rounded at both ends. options is [(value, text)], value the picked one or None
    (none looks picked)."""

    def __init__(self, parent, th, options, value, command, bg=None):
        super().__init__(parent, bg=bg or parent.cget("bg"), bd=0)
        self.th, self.options, self.value, self.command = th, options, value, command
        self.no_toggle = True
        self.buttons = {}
        for i, (val, text) in enumerate(options):
            b = tk.Label(self, text=_t(text), font=th.f["smallb"], padx=th.u(16), pady=th.u(6), cursor="hand2", bd=0, highlightthickness=1)
            b.no_toggle = True
            b.pack(side="left")
            ends = (("nw", "sw") if i == 0 else ()) + (("ne", "se") if i == len(options) - 1 else ())
            if ends:
                rounded(b, th, th.u(8), th.c["panel"], th.c["line2"], corners=ends)
            b.bind("<Enter>", lambda e, v=val: self.paint(v))
            b.bind("<Leave>", lambda e: self.paint(None))
            b.bind("<Button-1>", lambda e, v=val: self.command and self.command(v))
            self.buttons[val] = b
        self.paint(None)

    def paint(self, hover):
        c = self.th.c
        for val, b in self.buttons.items():
            if val == self.value:
                bg, fg, edge = c["accent_soft"], c["accent_hi"], c["accent"]
            else:
                on = val == hover
                bg, fg, edge = (c["panel2"] if on else c["panel"]), (c["ink"] if on else c["muted"]), c["line2"]
            b.configure(bg=bg, fg=fg, highlightbackground=edge, highlightcolor=edge)
            if getattr(b, "round", None):
                b.round.paint(fill=bg, edge=edge, outer=self.cget("bg"))

    def set(self, value):
        self.value = value
        self.paint(None)


class Badge(tk.Canvas):
    """A smooth round badge (a letter or a glyph inside a ring in the colour of its tone), or with shape tile the rounded square
    icon of a mod in the colours of its name (color is that name)."""

    def __init__(self, parent, th, text, tone="accent", size=40, bg=None, font="h2", shape="circle", color=None):
        self.th, self.font, self.shape, self.color = th, font, shape, color
        self.size = th.u(size)
        if bg is None:
            try:
                bg = parent.cget("bg")
            except tk.TclError:
                bg = th.c["panel"]
        super().__init__(parent, width=self.size, height=self.size, bg=bg, highlightthickness=0, bd=0)
        self.set(text, tone)

    def set(self, text, tone):
        self.delete("all")
        th, n = self.th, self.size
        if self.color:
            fill, ring, ink = th.hue(self.color)
        else:
            ring = th.tone(tone) if tone != "muted" else th.c["line2"]
            fill = th.soft(tone) if tone != "muted" else th.c["panel2"]
            ink = th.tone(tone) if tone != "muted" else th.c["muted"]
        img = th.art.badge(n, fill, ring, self.cget("bg"), self.shape, ring_w=max(1.0, th.u(1.5) if self.shape == "circle" else th.ui),
                           radius=th.u(12) * n / th.u(44) if self.shape == "tile" else None)
        self.create_image(0, 0, image=img, anchor="nw")
        self.create_text(n // 2, n // 2, text=text, fill=ink, font=th.f[self.font])


class Ring(tk.Canvas):
    """The big status ring of the Overview hero: a soft halo, a thick ring in the tone and the glyph in the middle."""

    def __init__(self, parent, th, glyph, tone, size=84):
        self.th, self.size = th, th.u(size)
        super().__init__(parent, width=self.size, height=self.size, bg=parent.cget("bg"), highlightthickness=0, bd=0)
        n = self.size
        color = th.tone(tone)
        self.create_image(0, 0, image=th.art.glow_ring(n, color, mix(parent.cget("bg"), color, 0.12), parent.cget("bg"),
                                                       max(2, th.u(3))), anchor="nw")
        self.create_text(n // 2, n // 2, text=glyph, fill=color, font=th.f["num"])


def emblem(parent, th, size, bg=None):
    """The wings emblem of the window (a Label with the smooth picture)."""
    c = th.c
    bg = bg or parent.cget("bg")
    img = th.art.emblem(th.u(size), bg, c["brand"], c["brand_edge"], c["wing_a"], c["wing_b"], c["emblem_line"])
    return tk.Label(parent, image=img, bg=bg, bd=0, highlightthickness=0, padx=0, pady=0)


class NavItem(tk.Frame):
    """A tab in the sidebar: an icon and the name, on a rounded highlight while it is the open one (with the accent bar at its left
    edge, .line) or under the pointer. hint is its key (Ctrl+1 and so on). set_note shows a small count, such as the problems."""

    def __init__(self, parent, th, text, icon, command, hint="", bg=None):
        self.base = bg or th.c["side"]
        super().__init__(parent, bg=self.base, cursor="hand2", bd=0, highlightthickness=0)
        self.th, self.command, self.selected, self.hover = th, command, False, False
        self.no_toggle = True
        self.line = tk.Frame(self, width=max(3, th.u(3)), bg=self.base)
        self.line.pack(side="left", fill="y", pady=th.u(10), padx=(th.u(3), 0))
        self.icon = tk.Label(self, text=icon, font=th.f["icon"], bg=self.base, bd=0, width=2, cursor="hand2")
        if icon:
            self.icon.pack(side="left", padx=(th.u(8), 0))
        self.lbl = tk.Label(self, text=text, font=th.f["nav"], anchor="w", bg=self.base, bd=0, padx=th.u(10), pady=th.u(9),
                            cursor="hand2")
        self.lbl.pack(side="left", fill="x", expand=True)
        self.hint = tk.Label(self, text=hint, font=th.f["small"], bg=self.base, bd=0, cursor="hand2")
        if hint:
            self.hint.pack(side="right", padx=(0, th.u(12)))
        self.note = tk.Label(self, text="", font=th.f["smallb"], bd=0, padx=th.u(7), pady=0, cursor="hand2")
        rounded(self.note, th, th.u(8), self.base, None, bw=0)
        rounded(self, th, th.u(10), self.base, None, self.base, bw=0)
        for w in (self, self.line, self.icon, self.lbl, self.hint, self.note):
            w.bind("<Button-1>", lambda e: self.command())
        hoverable(self, lambda: self._hover(True), lambda: self._hover(False))
        self.paint()

    def _hover(self, on):
        self.hover = on
        self.paint()

    def set_note(self, text, tone="bad"):
        """A small count beside the name (empty text hides it)."""
        self.note_tone = tone
        if text:
            self.note.configure(text=text)
            if not self.note.winfo_ismapped():
                self.note.pack(side="right", padx=(0, self.th.u(8)), before=self.hint if self.hint.winfo_manager() else None)
        else:
            self.note.pack_forget()
        self.paint()

    def paint(self, hover=None):
        c = self.th.c
        hover = self.hover if hover is None else hover
        if self.selected:
            bg, fg, icon, line, hint = c["accent_soft"], c["ink"], c["accent_hi"], c["accent"], c["accent_hi"]
        elif hover:
            bg, fg, icon, line, hint = c["panel2"], c["ink"], c["ink"], c["panel2"], c["muted"]
        else:
            bg, fg, icon, line, hint = self.base, c["muted"], c["muted"], self.base, mix(c["muted"], self.base, 0.35)
        self.configure(bg=bg)
        self.lbl.configure(bg=bg, fg=fg)
        self.icon.configure(bg=bg, fg=icon)
        self.hint.configure(bg=bg, fg=hint)
        self.line.configure(bg=line)
        tone = getattr(self, "note_tone", "bad")
        self.note.configure(bg=self.th.soft(tone), fg=self.th.tone(tone))
        self.note.round.paint(fill=self.th.soft(tone), outer=bg)
        self.round.paint(fill=bg, outer=self.base)

    def select(self, on):
        self.selected = on
        self.paint(False)


class ScrollFrame(tk.Frame):
    """A frame that scrolls: .inner is where the content goes. The wheel works while the pointer is over it."""

    def __init__(self, parent, th, bg=None):
        self.bgc = bg or th.c["bg"]
        super().__init__(parent, bg=self.bgc, bd=0)
        self.th = th
        self.canvas = tk.Canvas(self, bg=self.bgc, highlightthickness=0, bd=0)
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.bar.pack(side="right", fill="y")
        self.inner = tk.Frame(self.canvas, bg=self.bgc)
        self.win_id = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.win_id, width=e.width))
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self.wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.inner.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self.wheel))

    def wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 120) * 3, "units")

    def position(self):
        return self.canvas.yview()[0]

    def restore(self, pos):
        """The new content is complete: show it, at the place the old one was scrolled to."""
        self.update_idletasks()
        self.canvas.itemconfigure(self.win_id, state="normal")
        self.update_idletasks()
        self.canvas.yview_moveto(pos)

    def clear(self):
        """Take the content out. The list is hidden until restore: Windows moved every part of a list that was on the screen while it was
        built, which took longer than building it (23 Dec 2026). Building in a second frame and swapping cost more than this.
        In a window that is hidden itself the list stays, so its layout is done before the window comes up."""
        if self.canvas.winfo_viewable():
            self.canvas.itemconfigure(self.win_id, state="hidden")
        for w in self.inner.winfo_children():
            w.destroy()


def card(parent, th, padx=18, pady=16, fill="panel", edge="line", radius=14):
    """A rounded card: outer is what is placed, inner is where its content goes."""
    fill, edge = th.color(fill), th.color(edge)
    outer = tk.Frame(parent, bg=fill, highlightthickness=1, highlightbackground=edge, highlightcolor=edge, bd=0)
    rounded(outer, th, th.u(radius), fill, edge)
    inner = tk.Frame(outer, bg=fill, bd=0)
    inner.pack(fill="both", expand=True, padx=th.u(padx), pady=th.u(pady))
    return outer, inner


def well(parent, th, radius=12, pad=5):
    """A rounded sunken area for a tree, the log or a long list: outer is placed, inner holds the content."""
    outer = tk.Frame(parent, bg=th.c["field"], highlightthickness=1, highlightbackground=th.c["line"], highlightcolor=th.c["line"], bd=0)
    rounded(outer, th, th.u(radius), th.c["field"], th.c["line"])
    inner = tk.Frame(outer, bg=th.c["field"], bd=0)
    inner.pack(fill="both", expand=True, padx=th.u(pad), pady=th.u(pad))
    return outer, inner


def fit(lbl, start=240):
    """Let a label's lines wrap at the width it is given (it must be packed or gridded to fill across), not at a fixed width, so a
    narrow window rewraps the text instead of cutting it off. start is the wrap width (100 % pixels) until the first layout."""
    lbl.configure(wraplength=max(60, int(start * float(getattr(lbl, "_ui", 1.0)))))

    state = {"prev": None, "pair": None}

    def on(e):
        w = max(60, e.width - 2 * int(float(str(lbl.cget("padx")))) - 2)
        cur = int(float(str(lbl.cget("wraplength"))))
        if abs(w - cur) <= 2:
            return
        if w < cur and e.width >= lbl.winfo_reqwidth():
            return                       # it has all the room it asks for: a narrower wrap would only shrink it again, step by step
        pair = state["pair"]
        if pair and pair[0] - 2 <= w <= pair[1] + 2:
            return                       # still the same flip, the narrower width already fits both
        state["pair"] = None
        if state["prev"] is not None and abs(w - state["prev"]) <= 2:
            # the width goes back to the one before: a new wrap changes the height, which shows or hides a scroll bar, which
            # changes the width again (the Keys tab looped like this for ever, L63 day). Keep the narrower width and stop.
            state["pair"] = (min(w, cur), max(w, cur))
            lbl.configure(wraplength=min(w, cur))
            return
        state["prev"] = cur
        lbl.configure(wraplength=w)
    lbl.bind("<Configure>", on, add="+")
    return lbl


def label(parent, th, text="", font="body", fg="ink", bg="panel", **kw):
    lb = tk.Label(parent, text=_t(text), font=th.f[font], fg=th.color(fg), bg=th.color(bg), bd=0, **kw)
    lb._ui = th.ui
    return lb


def eyebrow(parent, th, text, bg="panel", fg="muted"):
    """A small caps section label."""
    return label(parent, th, tr(text).upper(), "eyebrow", fg, bg, anchor="w")


def tag(parent, th, text, fg="muted", bg="panel2", font="smallb"):
    """A small rounded tag (a version, a count, a key)."""
    t = label(parent, th, text, font, fg, bg, padx=th.u(7), pady=th.u(1))
    # no update_idletasks here: a label knows its size at once, and a layout before the window has its width makes every text shrink step by step
    rounded(t, th, max(3, t.winfo_reqheight() // 2), th.color(bg), None, bw=0)
    return t


def entry(parent, th, var, width=30, placeholder="", style="TEntry"):
    placeholder = tr(placeholder)
    e = ttk.Entry(parent, textvariable=var, width=width, font=th.f["body"], style=style)
    if placeholder:
        ph = {"on": False}

        def show_ph(_=None):
            if not var.get() and e.focus_get() is not e:
                ph["on"] = True
                var.set(placeholder)
                e.configure(foreground=th.c["muted"])

        def hide_ph(_=None):
            if ph["on"]:
                ph["on"] = False
                var.set("")
                e.configure(foreground=th.c["ink"])
        e.bind("<FocusIn>", hide_ph)
        e.bind("<FocusOut>", show_ph)
        e.real = lambda: "" if ph["on"] else var.get()
        show_ph()
    else:
        e.real = var.get
    return e


def search_box(parent, th, var, width=30, placeholder=""):
    """A rounded search field with a magnifier: box is placed, the entry inside (returned second) works like entry()."""
    c = th.c
    box = tk.Frame(parent, bg=c["field"], highlightthickness=1, highlightbackground=c["line2"], highlightcolor=c["line2"], bd=0,
                   cursor="xterm")
    rounded(box, th, th.u(10), c["field"], c["line2"])
    if th.icons["search"]:
        tk.Label(box, text=th.icons["search"], font=th.f["icon_s"], fg=c["muted"], bg=c["field"], bd=0).pack(side="left", padx=(th.u(12), 0))
    e = entry(box, th, var, width, placeholder, style="Field.TEntry")
    e.pack(side="left", fill="x", expand=True, padx=(th.u(6), th.u(10)), pady=th.u(2))

    def edge(color):
        box.configure(highlightbackground=color, highlightcolor=color)
        box.round.paint(edge=color)
    e.bind("<FocusIn>", lambda _e: edge(c["accent"]), add="+")
    e.bind("<FocusOut>", lambda _e: edge(c["line2"]), add="+")
    return box, e


def scrolled_tree(parent, th, columns, headings, widths, show="headings", stretch=None):
    frame, inner = well(parent, th, 12, 4)
    tree = ttk.Treeview(inner, columns=columns, show=show, selectmode="browse")
    for col, head, w in zip(columns, headings, widths):
        tree.heading(col, text=tr(head), anchor="w")
        tree.column(col, width=th.u(w), minwidth=th.u(40), anchor="w", stretch=(col in (stretch or [columns[-1]])))
    fit_columns(tree, th)
    sb = ttk.Scrollbar(inner, orient="vertical", command=tree.yview, style="Well.Vertical.TScrollbar")
    tree.configure(yscrollcommand=sb.set)
    tree.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y", pady=th.u(4))
    for name, col in (("ok", "ok"), ("bad", "bad"), ("warn", "warn"), ("muted", "muted"), ("accent", "accent_hi"),
                      ("group", "accent_hi")):
        tree.tag_configure(name, foreground=th.c[col])
    tree.tag_configure("group", font=th.f["bold"], background=th.c["panel"])
    tree.tag_configure("odd", background=th.c["field"])
    tree.tag_configure("hover", background=th.c["panel"])
    row_hover(tree)
    return frame, tree


def fit_columns(tree, th):
    """Keep every column of a tree inside its width. A Treeview does not narrow its columns when it gets narrower, so at 150 percent
    the last ones fell off the right edge (seen 14 Dec on Game data). On each resize the stretching columns share what the fixed
    ones leave, in the ratio of their first widths, never under 60 px (100 % pixels). The tree column itself counts as stretching."""
    def plan():
        cols = (["#0"] if "tree" in str(tree.cget("show")) else []) + list(tree.cget("columns"))
        return {c: (int(tree.column(c, "width")), bool(int(tree.column(c, "stretch")))) for c in cols}
    state = {"base": None, "w": None}

    def on(e):
        if state["base"] is None:
            state["base"] = plan()            # read after the page set its own widths (the tree column of Game data)
        if e.width == state["w"] or e.width < 50:
            return
        state["w"] = e.width
        base = state["base"]
        fixed = sum(w for w, s in base.values() if not s)
        grow = {c: w for c, (w, s) in base.items() if s}
        room = max(len(grow) * th.u(60), e.width - fixed - 2)
        total = max(1, sum(grow.values()))
        for c, w in grow.items():
            tree.column(c, width=max(th.u(60), int(room * w / total)))
    tree.bind("<Configure>", on, add="+")
    tree.fit_columns = on


def row_hover(tree):
    """The row under the pointer is lifted with the tag "hover" (never while it is the selected row, which keeps its own colour)."""
    state = {"row": None}

    def put(iid, on):
        if iid and tree.exists(iid):
            tags = [t for t in tree.item(iid, "tags") if t != "hover"]
            tree.item(iid, tags=tuple(tags + ["hover"] if on else tags))

    def move(iid):
        if iid == state["row"]:
            return
        put(state["row"], False)
        state["row"] = iid if iid and iid not in tree.selection() else None
        put(state["row"], True)
    tree.hover_row = move
    tree.bind("<Motion>", lambda e: move(tree.identify_row(e.y)), add="+")
    tree.bind("<Leave>", lambda e: move(None), add="+")

    def picked(_e):
        if state["row"] is not None and state["row"] in tree.selection():
            put(state["row"], False)
            state["row"] = None
    tree.bind("<<TreeviewSelect>>", picked, add="+")


class ModRow(tk.Frame):
    """One mod, plugin or part as a rounded card: an icon tile in the colours of its name, the name with its version tag, what it
    is in one line, an optional sentence about a problem, a status pill, an on and off switch and a chevron that opens the details
    drawer. A slim bar left of the icon (.strip) wears the status: calm green while all is well, red or amber for a problem.
    extra(parent) may add a row of controls under the text (the load choice of another mod's dinput8.dll). details(drawer) fills the
    drawer. A click on the card (not on a control) opens or closes the drawer. The edge, the bar and the chevron light up on hover."""

    def __init__(self, parent, th, letter, title, sub="", desc="", chip=("", "muted"), sentence="", switch=None, extra=None,
                 details=None, expanded=False, on_toggle=None):
        c = th.c
        super().__init__(parent, bg=c["panel"], highlightthickness=1, highlightbackground=c["line"], highlightcolor=c["line"], bd=0)
        self.th, self.details, self.open, self.on_toggle = th, details, bool(expanded), on_toggle
        self.tone = chip[1]
        rounded(self, th, th.u(14), c["panel"], c["line"])
        head = tk.Frame(self, bg=c["panel"])
        head.pack(fill="x")
        self.strip = tk.Frame(head, width=max(3, th.u(3)), bd=0)
        self.strip.pack(side="left", fill="y", padx=(th.u(8), 0), pady=th.u(18))
        self._paint_strip(False)
        top = tk.Frame(head, bg=c["panel"])
        top.pack(fill="x", padx=(th.u(12), th.u(14)), pady=th.u(14))
        self.badge = Badge(top, th, letter, chip[1], size=44, shape="tile", color=title, font="tile")
        self.badge.pack(side="left", padx=(0, th.u(16)), anchor="n")
        self.chev = tk.Label(top, text=th.chevron[False], font=th.f["chevron"], fg=c["muted"], bg=c["panel"], cursor="hand2", width=2)
        self.chev.pack(side="right")
        if switch is not None:
            self.switch = Toggle(top, th, switch[0], switch[1])
            self.switch.pack(side="right", padx=(th.u(12), th.u(6)))
        self.chip = Chip(top, th, *chip, minw=th.u(96))
        self.chip.pack(side="right", padx=(th.u(12), th.u(8)))
        body = tk.Frame(top, bg=c["panel"])
        body.pack(side="left", fill="x", expand=True)
        line = tk.Frame(body, bg=c["panel"])
        line.pack(fill="x")
        label(line, th, title, "h3", anchor="w").pack(side="left")
        if sub:
            tag(line, th, sub, "muted", "panel2", "small").pack(side="left", padx=(th.u(10), 0))
        self.desc = label(body, th, desc, "body", "muted", anchor="w", justify="left")
        self.desc.pack(fill="x", pady=(th.u(3), 0))
        self.sentence = None
        if sentence:
            tone = chip[1] if chip[1] in ("bad", "warn", "ok") else "muted"
            self.sentence = label(body, th, sentence, "small", tone if tone != "ok" else "ink", anchor="w", justify="left")
            self.sentence.pack(fill="x", pady=(th.u(4), 0))
        body.bind("<Configure>", self._wrap)
        if ModRow.last_wrap:
            self.wrap_at(ModRow.last_wrap)
        if extra:
            extra(body)
        self.drawer = tk.Frame(self, bg=c["field"])
        self.body = body
        self._bind_click(self)       # it goes through every child, once each: two bindings open and close the drawer in one click
        self.refresh_drawer()
        hoverable(self, lambda: self._hover(True), lambda: self._hover(False))

    last_wrap = None        # the width the texts of the last card wrapped at: a new card starts with it, so its height is right at once

    def _wrap(self, e):
        self.wrap_at(max(self.th.u(160), e.width - 4))

    def wrap_at(self, w):
        if w != getattr(self, "_wrap_w", None):
            self._wrap_w = ModRow.last_wrap = w
            for lb in (self.desc, self.sentence):
                if lb is not None:
                    lb.configure(wraplength=w)

    def _bind_click(self, w):
        if getattr(w, "no_toggle", False):
            return
        w.bind("<Button-1>", lambda e: self.toggle(), add="+")
        for k in w.winfo_children():
            self._bind_click(k)

    def _paint_strip(self, lit):
        c = self.th.c
        full = {"ok": c["ok"], "bad": c["bad"], "warn": c["warn"], "accent": c["accent"]}.get(self.tone, c["line2"])
        self.strip.configure(bg=full if lit or self.tone != "ok" else mix(c["panel"], full, 0.55))

    def _hover(self, on):
        c = self.th.c
        edge = c["line2"] if on else c["line"]
        self.configure(highlightbackground=edge, highlightcolor=edge)
        self.round.paint(edge=edge)
        self.chev.configure(fg=c["accent_hi"] if on or self.open else c["muted"])
        self._paint_strip(on)

    def refresh_drawer(self):
        for w in self.drawer.winfo_children():
            w.destroy()
        self.chev.configure(text=self.th.chevron[self.open])
        if self.open and self.details:
            tk.Frame(self.drawer, bg=self.th.c["line"], height=1).pack(fill="x")
            inner = tk.Frame(self.drawer, bg=self.th.c["field"])
            inner.pack(fill="x", padx=self.th.u(20), pady=self.th.u(14))
            self.details(inner)
            self.drawer.pack(fill="x")
            self.round.paint(fills={"sw": self.th.c["field"], "se": self.th.c["field"]})
        else:
            self.drawer.pack_forget()
            self.round.paint(fills={})
        self.round.front()

    def toggle(self):
        self.open = not self.open
        self.refresh_drawer()
        if self.on_toggle:
            self.on_toggle(self.open)


# ====================================================================== the pages
class Page:
    """One tab. title is its name (also the key of App.pages and what ui_state.json and StartTab hold), blurb is the plain line
    under the heading that says what the tab is for, advanced marks the tabs for modders."""
    title = ""
    blurb = ""
    advanced = False

    def __init__(self, app):
        self.app, self.th = app, app.th
        self.frame = tk.Frame(app.content, bg=self.th.c["bg"])
        self.top = self.heading()

    def heading(self):
        """The top of a tab: its name large in the display face, what it is for in a plain line under it, its buttons on the right."""
        th, c = self.th, self.th.c
        row = tk.Frame(self.frame, bg=c["bg"])
        row.pack(fill="x", pady=(0, th.u(18)))
        self.actions = tk.Frame(row, bg=c["bg"])
        self.actions.pack(side="right", anchor="s")       # before the words: a narrow window shortens the blurb, never the buttons
        words = tk.Frame(row, bg=c["bg"])
        words.pack(side="left", fill="x", expand=True)
        line = tk.Frame(words, bg=c["bg"])
        line.pack(anchor="w")
        label(line, th, tr(self.title), "title", bg="bg").pack(side="left")
        if self.advanced:
            tag(line, th, tr("For modders").upper(), "accent_hi", "accent_soft", "eyebrow").pack(side="left", padx=(th.u(12), 0), pady=(th.u(4), 0))
        # wraps at the width left beside the buttons (L32: "...the mission and m" was cut under the Game data status at 1180 px)
        self.blurb_label = fit(label(words, th, tr(self.blurb), "body", "muted", "bg", anchor="w", justify="left"), 520)
        self.blurb_label.pack(anchor="w", fill="x", pady=(th.u(2), 0))
        return row

    drawn = None            # what the last render showed (signature), of the tabs that have one

    def on_show(self):
        pass

    def on_window_shown(self):
        """The window came up with this tab in it. A hidden window keeps the Mods and Overview tabs drawn, and drawing them again took
        seconds on a busy PC while the window stood there empty, so those two draw only what changed."""
        self.on_show()

    def render_if_changed(self):
        """Draw again only when there is something new to show. True when it did."""
        if self.drawn is not None and self.drawn == self.signature():
            return False
        self.render()
        return True

    def refresh(self):
        pass

    def search(self):
        pass

    def tick(self):
        pass


class ConsolePage(Page):
    title = "Log"
    blurb = "What the loader and every mod write as they run. Errors are red."

    def __init__(self, app):
        super().__init__(app)
        th, c = self.th, self.th.c
        self.paused = False
        self.levels = {"info", "warning", "error"} | ({"debug"} if app.setting("Console", "ShowDebug") else set())
        self.sources = None
        bar = tk.Frame(self.frame, bg=c["bg"])
        bar.pack(fill="x", pady=(th.u(0), th.u(12)))
        self.q = tk.StringVar()
        # a grid: in a small window the search box gives way (the source button was cut off when the counts had four digits, L77)
        bar.grid_columnconfigure(0, weight=1)
        bar.grid_columnconfigure(9, weight=1000)
        box, self.search_entry = search_box(bar, th, self.q, 22, "Search the log")
        box.grid(row=0, column=0, sticky="we")
        self.q.trace_add("write", lambda *a: self.rebuild())
        self.regex = tk.BooleanVar(value=False)
        self.regex_pill = Pill(bar, th, ".* Regex", self.toggle_regex, small=True)
        self.regex_pill.grid(row=0, column=1, padx=(th.u(8), th.u(14)))
        self.level_pills = {}
        for i, lv in enumerate(con.LEVELS):
            p = Pill(bar, th, LEVEL_NAMES.get(lv, lv.capitalize()), lambda lv=lv: self.toggle_level(lv), selected=lv in self.levels, small=True,
                     tone={"warning": "warn", "error": "bad"}.get(lv))
            p.grid(row=0, column=2 + i, padx=th.u(3))
            self.level_pills[lv] = p
        self.src_btn = Btn(bar, th, "All sources  ▾", self.source_menu, small=True)
        self.src_btn.grid(row=0, column=8, padx=(th.u(14), th.u(0)))
        for text, cmd in ((N_("Open logs"), self.open_logs), (N_("Clear"), self.clear), (N_("Copy"), self.copy)):
            Btn(self.actions, th, text, cmd, small=True).pack(side="right", padx=(th.u(8), th.u(0)))
        self.pause_btn = Btn(self.actions, th, "Pause", self.toggle_pause, small=True)
        self.pause_btn.pack(side="right", padx=(th.u(8), th.u(0)))
        # the footer line is packed before the log, so a short window shortens the log, never the footer
        self.foot = label(self.frame, th, "", "small", "muted", "bg", anchor="w")
        self.foot.pack(fill="x", side="bottom", pady=(th.u(10), th.u(0)))
        outer, box = well(self.frame, th, 14, 6)
        outer.pack(fill="both", expand=True)
        self.text = tk.Text(box, height=8, bg=c["field"], fg=c["ink"], font=th.f["mono"], bd=0, highlightthickness=0, wrap="none",
                            insertbackground=c["ink"], selectbackground=c["select"], padx=th.u(12), pady=th.u(8), spacing1=th.u(2), spacing3=th.u(3))
        sb = ttk.Scrollbar(box, orient="vertical", command=self.text.yview, style="Well.Vertical.TScrollbar")
        self.text.configure(yscrollcommand=sb.set)
        self.text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y", pady=th.u(4))
        self.text.tag_configure("time", foreground=c["muted"])
        self.text.tag_configure("src", foreground=c["accent_hi"])
        for lv, col in LEVEL_COLOR.items():
            self.text.tag_configure("lv_" + lv, foreground=c[col])
        # a warning or an error tints its whole line, so a problem stands out when the log scrolls by
        self.text.tag_configure("row_warning", background=th.soft("warn"))
        self.text.tag_configure("row_error", background=th.soft("bad"))
        self.text.tag_configure("hit", background=c["accent_soft"], foreground=c["accent_hi"])
        self.text.configure(state="disabled")
        self.src_colors = {}

    def toggle_regex(self):
        self.regex.set(not self.regex.get())
        self.regex_pill.select(self.regex.get())
        self.rebuild()

    def toggle_level(self, lv):
        self.levels ^= {lv}
        self.level_pills[lv].select(lv in self.levels)
        self.rebuild()

    def source_menu(self):
        m = tk.Menu(self.frame, tearoff=0, bg=self.th.c["panel2"], fg=self.th.c["ink"], activebackground=self.th.c["select"],
                    activeforeground=self.th.c["ink"], font=self.th.f["body"], bd=0)
        m.add_command(label=tr("All sources"), command=lambda: self.set_sources(None))
        m.add_separator()
        for key, s in self.app.console.sources.items():
            on = self.sources is None or key in self.sources
            m.add_command(label=("✓  " if on else "     ") + s.label, command=lambda k=key: self.flip_source(k))
        x, y = self.src_btn.winfo_rootx(), self.src_btn.winfo_rooty() + self.src_btn.winfo_height()
        m.tk_popup(x, y)

    def flip_source(self, key):
        allk = set(self.app.console.sources)
        cur = set(allk if self.sources is None else self.sources)
        cur ^= {key}
        self.set_sources(None if cur == allk else cur)

    def set_sources(self, s):
        self.sources = s
        n = len(self.app.console.sources)
        self.src_btn.set_text(("All sources" if s is None else tr("%d of %d sources") % (len(s), n)) + "  ▾")
        self.rebuild()

    def toggle_pause(self):
        self.paused = not self.paused
        self.pause_btn.set_text("Resume" if self.paused else "Pause")
        if not self.paused:
            self.rebuild()
        self.update_foot()

    def clear(self):
        self.app.console.clear()
        self.rebuild()

    def copy(self):
        lines = self.shown()
        self.app.root.clipboard_clear()
        self.app.root.clipboard_append("\n".join(l.plain() for l in lines))
        self.app.toast(tr("Copied %d lines") % len(lines))

    def open_logs(self):
        self.app.open_path(self.app.paths.logs)

    def shown(self):
        return con.visible(self.app.console.lines, self.levels, self.sources, self.search_entry.real(), self.regex.get())

    def source_label(self, key):
        s = self.app.console.sources.get(key)
        return s.label if s else key

    def rebuild(self):
        if self.paused:
            return
        t = self.text
        t.configure(state="normal")
        t.delete("1.0", "end")
        for l in self.shown()[-4000:]:
            self.put(l)
        t.configure(state="disabled")
        self.highlight()
        if self.app.setting("Console", "FollowOutput"):
            t.see("end")
        self.update_foot()

    def put(self, l):
        t = self.text
        row = ("row_" + l.level,) if l.level in ("warning", "error") else ()
        t.insert("end", (l.when or "--:--:--") + "  ", ("time",) + row)
        t.insert("end", "%-11s " % self.source_label(l.source)[:11], ("src",) + row)
        t.insert("end", l.text + "\n", ("lv_" + l.level,) + row)

    def highlight(self):
        q = self.search_entry.real()
        self.text.tag_remove("hit", "1.0", "end")
        if not q or self.regex.get():
            return
        start = "1.0"
        while True:
            pos = self.text.search(q, start, "end", nocase=True)
            if not pos:
                break
            end = "%s+%dc" % (pos, len(q))
            self.text.tag_add("hit", pos, end)
            start = end

    def add(self, new):
        if self.paused or not new:
            self.update_foot()
            return
        m = con.matcher(self.search_entry.real(), self.regex.get())
        t = self.text
        at_end = t.yview()[1] > 0.98
        t.configure(state="normal")
        for l in new:
            if l.level in self.levels and (self.sources is None or l.source in self.sources) and (not m or m(l.text) or m(l.source)):
                self.put(l)
        lines = int(t.index("end-1c").split(".")[0])
        if lines > 4500:
            t.delete("1.0", "%d.0" % (lines - 4000))
        t.configure(state="disabled")
        if self.app.setting("Console", "FollowOutput") and at_end:
            t.see("end")
        self.update_foot()

    def update_foot(self):
        total = len(self.app.console.lines)
        cnt = con.counts(self.app.console.lines)
        for lv, p in self.level_pills.items():
            p.configure(text="%s  %d" % (tr(LEVEL_NAMES.get(lv, lv.capitalize())), cnt[lv]))
        template = (tr("%s lines from %d logs, %s shown, paused") if self.paused else
                    tr("%s lines from %d logs, %s shown, following new lines") if self.app.setting("Console", "FollowOutput") else
                    tr("%s lines from %d logs, %s shown"))
        self.foot.configure(text=template % ("{:,}".format(total), len(self.app.console.sources), "{:,}".format(len(self.shown()))))

    def search(self):
        self.search_entry.focus_set()

    def on_show(self):
        self.rebuild()


class OverviewPage(Page):
    title = "Overview"
    blurb = "Is it working? The answer in plain words, and what to do about anything that is not."

    def __init__(self, app):
        super().__init__(app)
        th = self.th
        Btn(self.actions, th, "Refresh", self.on_show, small=True).pack(side="right")
        self.sf = ScrollFrame(self.frame, th)
        self.sf.pack(fill="both", expand=True)

    def on_show(self):
        self.app.refresh_data()
        self.render()

    def refresh(self):
        self.on_show()

    def signature(self):
        return repr(self.app.summary)

    def on_window_shown(self):
        self.app.refresh_data()
        self.render_if_changed()

    def render(self):
        self.drawn = self.signature()
        app, th, c = self.app, self.th, self.th.c
        ov = app.summary
        pos = self.sf.position()
        self.sf.clear()
        inner = self.sf.inner
        tone = {"ok": "ok", "warn": "warn", "bad": "bad", "idle": "accent"}[ov["level"]]
        glyph = {"ok": "✓", "warn": "!", "bad": "!", "idle": "○"}[ov["level"]]
        # the answer: a hero card tinted in its tone, one big sentence and the numbers behind it
        color = th.tone(tone)
        fill, edge = mix(c["panel"], color, 0.09), mix(c["panel"], color, 0.42)
        hero, hbox = card(inner, th, 28, 24, fill, edge, radius=20)
        hero.pack(fill="x", pady=(0, th.u(22)), padx=(0, th.u(14)))
        self.badge = Ring(hbox, th, glyph, tone, size=84)
        self.badge.pack(side="left", padx=(0, th.u(24)))
        stats = tk.Frame(hbox, bg=fill)
        stats.pack(side="right", padx=(th.u(20), 0))
        st = ov["stats"]
        for num, name in (("%d of %d" % (st["mods_on"], st["mods_total"]), N_("mods on")),
                          ("%d" % st["plugins_loaded"], N_("plugins loaded")), ("%d" % st["problems"], N_("to fix")),
                          ("%d" % st.get("to_look_at", 0), N_("to look at"))):
            if name == "to look at" and not st.get("to_look_at"):
                continue
            ntone = ("bad" if name == "to fix" and st["problems"] else "warn" if name == "to look at" else "ink")
            tile, cell = card(stats, th, 16, 12, mix(fill, c["field"], 0.55), mix(fill, color, 0.22), radius=14)
            tile.pack(side="left", padx=(th.u(10), 0))
            label(cell, th, num, "num", ntone, cell.cget("bg"), anchor="w").pack(anchor="w")
            eyebrow(cell, th, name, cell.cget("bg")).pack(anchor="w", pady=(th.u(2), 0))
        words = tk.Frame(hbox, bg=fill)
        words.pack(side="left", fill="x", expand=True)
        eyebrow(words, th, "Status", fill, fg=tone if tone != "accent" else "accent_hi").pack(anchor="w", pady=(0, th.u(4)))
        self.headline = label(words, th, ov["headline"], "hero", "ink", fill, anchor="w", justify="left")
        self.headline.pack(fill="x")
        self.sub = label(words, th, ov["sub"], "body", "muted", fill, anchor="w", justify="left")
        self.sub.pack(fill="x", pady=(th.u(6), 0))
        wide = {"on": True}

        def arrange(e):
            """The numbers stand beside the sentence, or under it when the sentence would get too little room (a small window)."""
            on = e.width - 2 * th.u(28) - th.u(84 + 24) - stats.winfo_reqwidth() - th.u(20) >= th.u(300)
            if on != wide["on"]:
                wide["on"] = on
                if on:
                    stats.pack_configure(side="right", anchor="center", padx=(th.u(20), 0), pady=0, before=self.badge)
                else:
                    stats.pack_configure(side="bottom", anchor="w", padx=0, pady=(th.u(18), 0), before=self.badge)
        hero.bind("<Configure>", arrange, add="+")
        self.stats = stats
        words.bind("<Configure>", lambda e: (self.headline.configure(wraplength=max(th.u(200), e.width - 4)),
                                             self.sub.configure(wraplength=max(th.u(200), e.width - 4))))
        # what to do about each problem
        if ov["problems"]:
            head = tk.Frame(inner, bg=c["bg"])
            head.pack(fill="x", pady=(0, th.u(10)), padx=(0, th.u(14)))
            label(head, th, "Needs attention", "h2", "ink", "bg").pack(side="left")
            tag(head, th, "%d" % len(ov["problems"]), "ink", "panel2").pack(side="left", padx=(th.u(10), 0), pady=(th.u(3), 0))
            for p in ov["problems"]:
                self.problem_card(inner, p)
            tk.Frame(inner, bg=c["bg"], height=th.u(12)).pack()
        cols = tk.Frame(inner, bg=c["bg"])
        cols.pack(fill="x", padx=(0, th.u(14)))
        cols.grid_columnconfigure(0, weight=3, uniform="o")
        cols.grid_columnconfigure(1, weight=2, uniform="o")
        outer, box = card(cols, th, 22, 18)
        outer.grid(row=0, column=0, sticky="nsew", padx=(0, th.u(10)))
        label(box, th, "Checklist", "h3", anchor="w").pack(anchor="w", pady=(0, th.u(10)))
        grid = tk.Frame(box, bg=c["panel"])
        grid.pack(fill="x")
        grid.grid_columnconfigure(2, weight=1)
        name_w = max(13, min(26, max([len(tr(n)) for n, _tone, _text in ov["checks"]] or [0])))      # sized from the shown words
        for i, (name, ctone, text) in enumerate(ov["checks"]):
            g = {"ok": "✓", "warn": "!", "bad": "✕", "muted": "○"}[ctone]
            Badge(grid, th, g, ctone, size=24, font="smallb").grid(row=i, column=0, sticky="nw", pady=th.u(5), padx=(0, th.u(12)))
            label(grid, th, name, "bold", anchor="w", width=name_w).grid(row=i, column=1, sticky="nw", pady=th.u(6))
            fit(label(grid, th, text, "body", "ink" if ctone != "muted" else "muted", anchor="w", justify="left")).grid(
                row=i, column=2, sticky="nwe", pady=th.u(6))
        outer2, box2 = card(cols, th, 22, 18)
        outer2.grid(row=0, column=1, sticky="nsew", padx=(th.u(10), 0))
        label(box2, th, "Open", "h3", anchor="w").pack(anchor="w", pady=(0, th.u(10)))
        Btn(box2, th, "How to add a mod", app.show_howto, kind="primary", anchor="w").pack(fill="x", pady=(0, th.u(10)))
        for text, action in ((N_("The game folder"), "open_game"), (N_("The plugins folder"), "open_plugins"), (N_("The mods folder"), "open_mods"),
                             (N_("The log files"), "open_logs"), (N_("The crash folder"), "open_dumps")):
            Btn(box2, th, text, lambda a=action: app.act(a), anchor="w").pack(fill="x", pady=th.u(3))
        tk.Frame(inner, bg=c["bg"], height=th.u(10)).pack()
        self.sf.restore(pos)

    def problem_card(self, parent, p):
        app, th, c = self.app, self.th, self.th.c
        tone = p["tone"]
        color = th.tone(tone)
        fill = mix(c["panel"], color, 0.10)
        outer, box = card(parent, th, 20, 16, fill, mix(c["panel"], color, 0.55), radius=16)
        outer.pack(fill="x", pady=(0, th.u(10)), padx=(0, th.u(14)))
        Badge(box, th, "!" if tone != "ok" else "✓", tone, size=36, font="h3", bg=fill).pack(side="left", anchor="n",
                                                                                                padx=(0, th.u(16)))
        if p["button"]:
            Btn(box, th, p["button"][0], lambda a=p["button"][1]: app.act(a), small=True).pack(side="right", padx=(th.u(16), 0))
        body = tk.Frame(box, bg=fill)
        body.pack(side="left", fill="x", expand=True)
        label(body, th, p["title"], "h3", tone, fill, anchor="w").pack(fill="x")
        fit(label(body, th, p["text"], "body", "ink", fill, anchor="w", justify="left"), 400).pack(fill="x", pady=(th.u(3), 0))
        if p["fix"]:
            row = tk.Frame(body, bg=fill)
            row.pack(fill="x", pady=(th.u(6), 0))
            label(row, th, tr("What to do") + "  ", "smallb", "ink", fill).pack(side="left", anchor="n")
            fit(label(row, th, p["fix"], "small", "ink", fill, anchor="w", justify="left"), 360).pack(side="left", fill="x", expand=True)


class ModsPage(Page):
    title = "Mods"
    blurb = "Switch mods on or off and see whether each one runs."

    def __init__(self, app):
        super().__init__(app)
        th, c = self.th, self.th.c
        bar = tk.Frame(self.frame, bg=c["bg"])
        bar.pack(fill="x", pady=(0, th.u(14)))
        self.query = tk.StringVar()
        box, self.filter = search_box(bar, th, self.query, 20, "Filter the list")
        box.pack(side="left")
        self.query.trace_add("write", lambda *a: self.render())
        act = self.actions
        Btn(act, th, "How to add a mod", app.show_howto, kind="primary", small=True).pack(side="right")
        Btn(act, th, "Plugins folder", lambda: app.act("open_plugins"), small=True).pack(side="right", padx=th.u(8))
        Btn(act, th, "Restart all", self.restart_all, small=True).pack(side="right")
        Btn(act, th, "New mod", self.new_mod, small=True).pack(side="right", padx=th.u(8))
        Btn(act, th, "Refresh", self.refresh, small=True).pack(side="right")
        jump = bar
        self.jumps = {}
        for i, name in enumerate((N_("Mods"), N_("Plugins"), N_("Other mods"), N_("File mods"))):
            pill = Pill(jump, th, name, lambda n=name: self.jump(n), small=True)
            pill.pack(side="left", padx=(th.u(14) if i == 0 else 0, th.u(8)))
            self.jumps[name] = pill
        bar.pack_configure(pady=(0, th.u(6)))
        # its own line under the filter row: beside the four chips it was cut off at its left end (19 Dec pictures)
        self.count = label(self.frame, th, "", "small", "muted", "bg", anchor="w", justify="left")
        self.count.pack(fill="x", pady=(0, th.u(12)))
        self.sf = ScrollFrame(self.frame, th)
        self.sf.pack(fill="both", expand=True)
        self.rows = {}
        self.plan, self.shape, self.cards, self.counts = [], None, {}, {}      # what the list should show, and what stands there now
        self.open = set()            # the ids of the cards whose drawer is open, kept over a refresh
        self.collapsed = set()       # the sections the player folded away
        self.anchors = {}
        self.sel = None

    # ------------------------------------------------------------------ data
    def refresh(self):
        view.forget_descriptions()
        self.app.refresh_data()
        self.render()

    def on_show(self):
        self.refresh()

    def signature(self):
        d = self.app.data
        return repr((d, [view.plugin_blurb(r) for r in d["plugins"]] if d else None, self.query.get() if self.filter.real() else "",
                     sorted(self.open), sorted(self.collapsed)))

    def on_window_shown(self):
        view.forget_descriptions()
        self.app.refresh_data()
        if not self.render_if_changed():
            self.app.update_header(fresh=False)

    def expand(self, iid, on=True):
        """Open or close the drawer of a card (a test and the code that jumps to a mod use this)."""
        (self.open.add if on else self.open.discard)(iid)
        self.sel = iid if on else None
        self.render()

    def toggled(self, iid, on):
        (self.open.add if on else self.open.discard)(iid)
        self.sel = iid if on else None

    # ------------------------------------------------------------------ drawing
    def section(self, title, count, help):
        """Plan a section: its header and the cards that add_row and empty put into it. draw makes it."""
        sec = {"title": title, "count": count, "help": help, "items": []}
        self.plan.append(sec)
        return sec

    def make_section(self, parent, title, count, help):
        """A section header (click it to fold the section away) and the frame its cards go in."""
        th = self.th
        head = tk.Frame(parent, bg=th.c["bg"], cursor="hand2")
        head.pack(fill="x", pady=(th.u(18), th.u(10)), padx=(0, th.u(14)))
        folded = title in self.collapsed
        tk.Label(head, text=th.chevron[not folded], font=th.f["chevron"], fg=th.c["muted"], bg=th.c["bg"], bd=0).pack(side="left", padx=(0, th.u(8)))
        eyebrow(head, th, tr(title), "bg", "ink").pack(side="left")
        self.counts[title] = tag(head, th, count, "muted", "panel2", "small")
        self.counts[title].pack(side="left", padx=(th.u(10), 0))
        words = label(head, th, help, "small", "muted", "bg", anchor="e", justify="right")
        words.pack(side="right")
        used = sum(w.winfo_reqwidth() for w in head.winfo_children() if w is not words) + th.u(60)
        head.bind("<Configure>", lambda e: words.configure(wraplength=max(th.u(160), e.width - used)))      # beside the count, never under it
        tk.Frame(head, bg=th.c["line"], height=1).pack(side="left", fill="x", expand=True, padx=th.u(14))      # the rule between them
        for w in [head] + list(head.winfo_children()):        # (a corner piece of the count tag answers through the tag's own binding)
            w.bind("<Button-1>", lambda e, t=title: self.fold(t))
        self.anchors[title] = head
        body = tk.Frame(parent, bg=th.c["bg"])
        if not folded:
            body.pack(fill="x", padx=(0, th.u(14)))
        return body                  # a folded section's cards are still made, in a frame that is never shown

    def fold(self, title):
        (self.collapsed.discard if title in self.collapsed else self.collapsed.add)(title)
        self.render()

    def jump(self, title):
        """Scroll to a section, opening it first when it was folded away."""
        if title in self.collapsed:
            self.collapsed.discard(title)
            self.render()
        self.sf.update_idletasks()
        total = max(1, self.sf.inner.winfo_height())
        head = self.anchors.get(title)
        if head is not None:
            self.sf.canvas.yview_moveto(max(0.0, (head.winfo_y() - self.th.u(8)) / total))

    def empty(self, sec, text, buttons=()):
        """Plan a card with a plain text (nothing to list here)."""
        sec["items"].append({"id": "e:" + text, "sig": "", "make": lambda parent: self.make_empty(parent, text, buttons)})

    def make_empty(self, parent, text, buttons):
        th, c = self.th, self.th.c
        box, inner = card(parent, th, 22, 18, "panel", "line2")
        box.pack(fill="x")
        fit(label(inner, th, text, "body", "muted", anchor="w", justify="left"), 400).pack(fill="x")
        if buttons:
            row = tk.Frame(inner, bg=c["panel"])
            row.pack(fill="x", pady=(th.u(10), 0))
            for i, (text, cmd, kind) in enumerate(buttons):
                Btn(row, th, text, cmd, kind=kind, small=True).pack(side="left", padx=(0 if i == 0 else th.u(6), 0))
        return box

    def add_row(self, sec, iid, kind, data, **kw):
        """Plan the card of a mod, a plugin or a file mod."""
        def make(parent):
            row = ModRow(parent, self.th, expanded=iid in self.open, on_toggle=lambda on: self.toggled(iid, on), **kw)
            row.pack(fill="x", pady=(0, self.th.u(10)))
            return row
        shown = [kw.get(k) for k in ("letter", "title", "sub", "desc", "chip", "sentence")]
        sec["items"].append({"id": iid, "sig": repr((data, shown)), "make": make, "on": kw["switch"][0]})
        self.rows[iid] = (kind, data)

    def draw(self):
        """Bring the list to the plan. With the same sections and cards as before only the cards that say something else are made again,
        in their place: drawing the whole list took over 8 s on a busy PC, and the window stood there empty."""
        shape = [(sec["title"], sec["title"] in self.collapsed, [it["id"] for it in sec["items"]]) for sec in self.plan]
        if self.shape != shape:
            pos = self.sf.position()
            self.sf.clear()
            self.anchors, self.counts, self.cards = {}, {}, {}
            for sec in self.plan:
                body = self.make_section(self.sf.inner, sec["title"], sec["count"], sec["help"]) if sec["title"] else self.sf.inner
                for it in sec["items"]:
                    self.cards[it["id"]] = (it["make"](body), it["sig"])
            tk.Frame(self.sf.inner, bg=self.th.c["bg"], height=self.th.u(8)).pack()
            self.shape = shape
            self.sf.restore(pos)
            return
        for sec in self.plan:
            if sec["title"]:
                self.counts[sec["title"]].configure(text=_t(sec["count"]))
            for it in sec["items"]:
                card_, sig = self.cards[it["id"]]
                if "on" not in it:
                    continue
                is_open = it["id"] in self.open             # an open drawer shows more than the card says, so it is always made again
                if sig == it["sig"] and not is_open and not card_.open and card_.switch.value == bool(it["on"]):
                    continue
                new = it["make"](card_.master)
                new.pack_configure(before=card_)
                card_.destroy()
                self.cards[it["id"]] = (new, it["sig"])

    def render(self):
        app, th, c = self.app, self.th, self.th.c
        d = app.data
        if d is None:
            return
        self.drawn = self.signature()
        self.rows, self.plan = {}, []
        q = self.query.get() if self.filter.real() else ""
        if not app.paths.game:
            self.empty(self.section("", "", ""), "No game folder was found, so there are no plugins to show. The Mod Loader belongs in the game folder, "
                              "next to AOT3.exe.")
        plugins = d["plugins"]
        outside = [r for r in plugins if r["outside"]]
        normal = normal_all = [r for r in plugins if not r["outside"]]
        cards = [cd for cd in d["cards"] if view.matches(" ".join((cd["name"], cd["desc"], cd["folder"])), q)]
        normal = [r for r in normal if view.matches(" ".join((view.plugin_title(r), r["name"], view.plugin_blurb(r))), q)]
        outside_shown = [r for r in outside if view.matches(" ".join((r["name"], r["rel"])), q)]

        on = sum(1 for cd in d["cards"] if cd["enabled"])
        body = self.section("Mods", tr("%d on of %d") % (on, len(d["cards"])),
                            "Mods with helper programs. They start and stop with the game. A change here counts from the next start.")
        if cards:
            for cd in cards:
                self.add_row(body, "m:" + cd["folder"], "mod", cd, letter=view.initial(cd["name"]), title=cd["name"],
                             sub=cd["version"], desc=cd["desc"], chip=(cd["status"], cd["tone"]), sentence=cd["sentence"],
                             switch=(cd["enabled"], lambda on_, cd=cd: self.flip_mod(cd)), details=lambda dr, cd=cd: self.mod_details(dr, cd))
        elif q:
            self.empty(body, tr("No mod matches “%s”.") % q.strip())
        else:
            self.empty(body, "No mods found. The mods of the AOT3 downloads live in the aot3mods\\mods folder, one folder each.",
                       [("Open the mods folder", lambda: app.act("open_mods"), "ghost")])

        loaded = sum(1 for r in normal if r["state"] == "loaded")
        body = self.section("Plugins", tr("%d loaded of %d") % (loaded, len(normal)),
                            "Small programs the game loads when it starts. A change here counts from the next start.")
        if normal:
            for r in normal:
                chip = view.plugin_status(r)
                title = view.plugin_title(r)
                self.add_row(body, "p:" + r["rel"], "plugin", r, letter=view.initial(title), title=title,
                             sub=r["name"] if title.lower() != r["name"].lower() else "", desc=view.plugin_blurb(r),
                             chip=chip[:2], sentence=chip[2], switch=(r["enabled"], lambda on_, r=r: self.flip_plugin(r)),
                             details=lambda dr, r=r: self.plugin_details(dr, r))
        elif q:
            self.empty(body, tr("No plugin matches “%s”.") % q.strip())
        else:
            self.empty(body, "No plugin files yet. A plugin is a dll file in the plugins folder, next to AOT3.exe.",
                       [("Open the plugins folder", lambda: app.act("open_plugins"), "ghost")])

        body = self.section("Other mods", "%d" % len(outside),
                            "Mods that come with their own dinput8.dll. The Mod Loader runs them for you.")
        if outside_shown:
            for r in outside_shown:
                chip = view.plugin_status(r)
                self.add_row(body, "p:" + r["rel"], "plugin", r, letter=view.initial(view.mod_title(r)), title=view.mod_title(r),
                             sub=r["rel"].rsplit("\\", 1)[0] if "\\" in r["rel"] else "", desc=view.outside_line(r) if r["mode"] != "off" else
                             "Switched off. It is not loaded.", chip=chip[:2], sentence=chip[2] if chip[1] in ("bad", "warn") else "",
                             switch=(r["mode"] != "off", lambda on_, r=r: self.flip_plugin(r)),
                             extra=lambda b, r=r: self.load_controls(b, r), details=lambda dr, r=r: self.plugin_details(dr, r))
        elif q:
            self.empty(body, tr("No other mod matches “%s”.") % q.strip())
        else:
            self.empty(body, "No other mods yet. To add one that comes with its own dinput8.dll, put it in its own folder inside "
                             "plugins\\dinput8. It then shows up here, and you choose how it loads.",
                       [("Open plugins\\dinput8", lambda: app.act("open_dinput8"), "ghost"),
                        ("How to add a mod", app.show_howto, "quiet")])

        files = d.get("filemods") or []
        files_shown = [r for r in files if view.matches(" ".join((r["name"], r["desc"], r.get("author", ""))), q)]
        on_files = sum(1 for r in files if r["state"] == "on")
        body = self.section("File mods", tr("%d on of %d") % (on_files, len(files)),
                            "Mods that change game files. The game reads theirs, its own stay as they are. A change counts from the next start.")
        if files_shown:
            for r in files_shown:
                self.add_row(body, "f:" + r["name"], "filemod", r, letter=view.initial(r["name"]), title=r["name"],
                             sub=" ".join(x for x in (r.get("version", ""), tr("by %s") % r["author"] if r.get("author") else "") if x),
                             desc=r["desc"], chip=(r["chip"], r["tone"]), sentence=r["sentence"],
                             switch=(r["on"], lambda on_, r=r: self.flip_filemod(r)), details=lambda dr, r=r: self.filemod_details(dr, r))
        elif q:
            self.empty(body, tr("No file mod matches “%s”.") % q.strip())
        else:
            self.empty(body, "No file mods yet. A file mod is a folder in aot3mods\\files with the game's asset folder inside, for "
                             "example aot3mods\\files\\Anime Names\\asset\\archive. Extract such a mod's zip into the game folder and it "
                             "shows up here.", [("Open aot3mods\\files", lambda: app.act("open_files"), "ghost")])
        self.draw()
        bad = sum(1 for cd in d["cards"] if cd["tone"] == "bad") + sum(1 for r in plugins if r["state"] == "failed" or r.get("crashed"))
        n_loaded = sum(1 for r in plugins if r["state"] == "loaded")
        self.count.configure(text=(tr("%d mods on, %d plugins loaded, %d with a problem") % (on, n_loaded, bad) if bad else
                                   tr("%d mods on, %d plugins loaded") % (on, n_loaded)), fg=c["bad"] if bad else c["muted"])
        for name, n in ((N_("Mods"), len(d["cards"])), (N_("Plugins"), len(normal_all)), (N_("Other mods"), len(outside)), (N_("File mods"), len(files))):
            self.jumps[name].configure(text="%s  %d" % (tr(name), n))
        app.update_header(fresh=False)

    def load_controls(self, body, r):
        th, c = self.th, self.th.c
        wrap = tk.Frame(body, bg=c["panel"])
        wrap.pack(fill="x", pady=(th.u(10), 0))
        self.seg = Seg(wrap, th, [("late", view.LOAD_NORMAL), ("early", view.LOAD_EARLY)], view.outside_choice(r),
                       lambda v, r=r: self.set_mode(r, v))
        self.seg.pack(side="left")
        if r["mode_source"] == "outside_mods.ini":
            Btn(wrap, th, "Use the default", lambda r=r: self.set_mode(r, ""), kind="quiet", small=True).pack(side="left", padx=th.u(8))
        fit(label(body, th, view.LOAD_HELP, "small", "muted", anchor="w", justify="left"), 360).pack(fill="x", pady=(th.u(6), 0))

    def facts(self, d, facts):
        th = self.th
        grid = tk.Frame(d, bg=th.c["field"])
        grid.pack(fill="x")
        for i, (k, v) in enumerate(facts):
            label(grid, th, k, "small", "muted", "field", anchor="w").grid(row=i, column=0, sticky="nw", pady=th.u(2))
            fit(label(grid, th, v, "body", "ink", "field", anchor="w", justify="left"), 360).grid(
                row=i, column=1, sticky="we", padx=(th.u(16), 0), pady=th.u(2))
        grid.grid_columnconfigure(1, weight=1)
        return grid

    def plugin_details(self, d, r):
        th, c = self.th, self.th.c
        facts = [(N_("File"), r["rel"]), (N_("Kind"), r["kind_text"]), (N_("Load order"), "%s" % (r["position"] or tr("not listed"))),
                 (N_("Init called"), tr("yes") if r["init"] else tr("no"))]
        if r.get("outside"):
            facts.append((N_("Runs"), tr("%s (decided by %s)") % (r["runs"], r["mode_source"])))
            if r.get("ran") and r["ran"] != r["runs"]:
                facts.append((N_("Ran at the last start"), r["ran"]))
        self.facts(d, facts)
        if r.get("reason"):
            fit(label(d, th, r["reason"], "small", "bad", "field", anchor="w", justify="left"), 360).pack(fill="x", pady=(th.u(8), 0))
        names = mods.file_exports(r["path"]) or []
        eyebrow(d, th, tr("Exports (%d)") % len(names), "field").pack(anchor="w", pady=(th.u(12), th.u(4)))
        lb = tk.Text(d, height=min(6, max(2, len(names))), bg=c["bg"], fg=c["ink"], font=th.f["monos"], bd=0, highlightthickness=1,
                     highlightbackground=c["line"], padx=th.u(8), pady=th.u(6), wrap="none")
        lb.insert("end", "\n".join(sorted(names)) or tr("no exports"))
        lb.configure(state="disabled")
        lb.pack(fill="x")
        btns = tk.Frame(d, bg=c["field"])
        btns.pack(fill="x", pady=(th.u(12), 0))
        Btn(btns, th, "Load earlier", lambda: self.move(r, -1), small=True).pack(side="left")
        Btn(btns, th, "Load later", lambda: self.move(r, 1), small=True).pack(side="left", padx=th.u(6))
        Btn(btns, th, "Open folder", lambda: self.app.open_path(os.path.dirname(r["path"])), small=True).pack(side="left")
        Btn(btns, th, "Loader log", lambda: self.app.show_log("loader"), small=True).pack(side="left", padx=th.u(6))

    def filemod_details(self, d, r):
        th, c = self.th, self.th.c
        facts = [(N_("Folder"), r["folder"]), (N_("Load order"), tr("%d (a mod lower in the list wins)") % r["position"])]
        if r.get("ran"):
            facts.append((N_("Last game start"), r["ran"]))
        self.facts(d, facts)
        if r.get("about"):
            fit(label(d, th, r["about"], "small", "muted", "field", anchor="w", justify="left"), 360).pack(fill="x", pady=(th.u(8), 0))
        for text, tone in [(x[:1].upper() + x[1:] + ".", "warn") for x in r["loses"]] + [(x[:1].upper() + x[1:] + ".", "muted") for x in r["wins"]]:
            fit(label(d, th, text, "small", tone, "field", anchor="w", justify="left"), 360).pack(fill="x", pady=(th.u(4), 0))
        lines = []
        won = {o["path"] for o in r["overrides"]}
        for o in r.get("provides", []):
            if o["kind"] == "archive":
                if o["entries"] == 1:
                    lines.append(tr("%s  (1 changed entry, mounted after the game's archives)") % o["path"])
                else:
                    lines.append(tr("%s  (%d changed entries, mounted after the game's archives)") % (o["path"], o["entries"]))
            else:
                mine = o["path"] in won
                if o["kind"] == "replace":
                    text = tr("%s  (replaces the game's)") if mine else tr("%s  (replaces the game's, another mod wins it)")
                else:
                    text = tr("%s  (new)") if mine else tr("%s  (new, another mod wins it)")
                lines.append(text % o["path"])
        eyebrow(d, th, tr("What it changes (%d)") % len(lines), "field").pack(anchor="w", pady=(th.u(12), th.u(4)))
        lb = tk.Text(d, height=min(8, max(2, len(lines))), bg=c["bg"], fg=c["ink"], font=th.f["monos"], bd=0, highlightthickness=1,
                     highlightbackground=c["line"], padx=th.u(8), pady=th.u(6), wrap="none")
        lb.insert("end", "\n".join(lines) or tr("nothing while the mod is off"))
        lb.configure(state="disabled")
        lb.pack(fill="x")
        btns = tk.Frame(d, bg=c["field"])
        btns.pack(fill="x", pady=(th.u(12), 0))
        Btn(btns, th, "Load earlier", lambda: self.move_filemod(r, -1), small=True).pack(side="left")
        Btn(btns, th, "Load later", lambda: self.move_filemod(r, 1), small=True).pack(side="left", padx=th.u(6))
        Btn(btns, th, "Open folder", lambda: self.app.open_path(r["folder"]), small=True).pack(side="left")
        Btn(btns, th, "Loader log", lambda: self.app.show_log("loader"), small=True).pack(side="left", padx=th.u(6))

    def mod_details(self, d, cd):
        th, c = self.th, self.th.c
        label(d, th, "Helper programs of this mod. Each one is a small program that starts with the game.", "small", "muted", "field",
              anchor="w").pack(fill="x", pady=(0, th.u(6)))
        for p in cd["parts"]:
            text, tone = view.part_status(p)
            row = tk.Frame(d, bg=c["field"])
            row.pack(fill="x", pady=th.u(4))
            label(row, th, p["name"], "bold", "ink", "field").pack(side="left")
            Chip(row, th, text, tone).pack(side="left", padx=th.u(10))
            label(row, th, tr("port %d%s, %s") % (p["port"], tr(", process %d") % p["pid"] if p["pid"] else "",
                                                  tr("optional") if p["optional"] else tr("needed by the mod")), "small", "muted", "field").pack(side="left")
            Btn(row, th, "Switch off" if p["enabled"] else "Switch on", lambda p=p: self.flip_part(p), small=True).pack(side="right")
            Btn(row, th, "Start" if p["status"] == "stopped" else "Stop",
                lambda p=p: self.part_action("start" if p["status"] == "stopped" else "stop", p), small=True).pack(side="right", padx=th.u(6))
            Btn(row, th, "Restart", lambda p=p: self.part_action("restart", p), kind="primary", small=True).pack(side="right")
        btns = tk.Frame(d, bg=c["field"])
        btns.pack(fill="x", pady=(th.u(8), 0))
        first = cd["parts"][0]
        Btn(btns, th, "Open folder", lambda: self.app.open_path(first["cwd"]), small=True).pack(side="left")
        for p in cd["parts"]:
            Btn(btns, th, tr("Log of %s") % p["name"] if len(cd["parts"]) > 1 else "Its log", lambda p=p: self.app.show_log(p["name"]),
                small=True).pack(side="left", padx=(th.u(6), 0))

    # ------------------------------------------------------------------ actions
    def flip_plugin(self, r):
        try:
            on = (r.get("mode") == "off") if r.get("outside") else (not r["enabled"])
            if on and r.get("outside") and r["mode_source"] == "outside_mods.ini":
                mods.set_outside_mode(self.app.paths, r["rel"], "")        # the choice in the ini was off, back to the default
            elif on and r["mode_source"] == "manifest":        # its author ships it off: only a choice of the player beats that
                mods.set_outside_mode(self.app.paths, r["rel"], mods.resolve_mode(r["rel"], False, "", "")[0])
            if not (on and r.get("outside") and r["enabled"]):
                mods.set_plugin_enabled(self.app.paths, r["rel"], on)
            self.app.toast((tr("%s is on from the next game start") if on else tr("%s is off from the next game start")) % view.mod_title(r))
        except OSError as exc:
            self.app.toast(tr("Could not write load_order.txt (%s)") % exc.strerror, bad=True)
        self.refresh()

    def flip_filemod(self, r):
        try:
            fmods.set_enabled(self.app.paths, r["name"], not r["on"])
            self.app.toast((tr("%s is off from the next game start") if r["on"] else tr("%s is on from the next game start")) % r["name"])
        except OSError as exc:
            self.app.toast(tr("Could not write filemods.txt (%s)") % exc.strerror, bad=True)
        self.refresh()

    def move_filemod(self, r, step):
        try:
            if fmods.move(self.app.paths, r["name"], step):
                self.app.toast("Load order of the file mods saved, it counts from the next game start")
        except OSError as exc:
            self.app.toast(tr("Could not write filemods.txt (%s)") % exc.strerror, bad=True)
        self.refresh()

    def set_mode(self, r, mode):
        try:
            mods.set_outside_mode(self.app.paths, r["rel"], mode)
            self.app.toast({"early": tr("%s will load early, hooked into input, from the next game start"),
                            "late": tr("%s will load normally from the next game start"),
                            "": tr("%s will load the default way from the next game start")}[mode] % r["name"])
        except OSError as exc:
            self.app.toast(tr("Could not write outside_mods.ini (%s)") % exc.strerror, bad=True)
        self.refresh()

    def move(self, r, step):
        try:
            if mods.move_plugin(self.app.paths, r["rel"], step):
                self.app.toast("Load order saved, it counts from the next game start")
        except OSError as exc:
            self.app.toast(tr("Could not write load_order.txt (%s)") % exc.strerror, bad=True)
        self.refresh()

    def flip_mod(self, cd):
        on = not cd["enabled"]
        try:
            mods.set_parts_enabled(self.app.paths, [p["name"] for p in cd["parts"]], on)
            self.app.toast((tr("%s will be on from the next game start") if on else tr("%s will be off from the next game start")) % cd["name"])
        except OSError as exc:
            self.app.toast(tr("Could not write mods.txt (%s)") % exc.strerror, bad=True)
        self.refresh()

    def flip_part(self, r):
        try:
            mods.set_part_enabled(self.app.paths, r["name"], not r["enabled"])
            self.app.toast((tr("%s is off in mods.txt, from the next game start") if r["enabled"] else
                            tr("%s is on in mods.txt, from the next game start")) % r["name"])
        except OSError as exc:
            self.app.toast(tr("Could not write mods.txt (%s)") % exc.strerror, bad=True)
        self.refresh()

    def part_action(self, action, r):
        try:
            mods.ask(self.app.paths, action, r["name"])
            self.app.toast({"start": tr("Asked the supervisor to start %s"), "stop": tr("Asked the supervisor to stop %s"),
                            "restart": tr("Asked the supervisor to restart %s")}.get(action, tr("Asked the supervisor to restart %s")) % r["name"])
        except (OSError, ValueError) as exc:
            self.app.toast(str(exc), bad=True)
        self.app.after(1500, self.refresh)

    def restart_all(self):
        self.app.restart_all()

    def new_mod(self):
        self.app.ask_text("New mod", "A short name for the folder, for example squad-notes. The Mod Loader makes the folder with a "
                          "helper program that starts with the game.", self._create)

    def _create(self, name):
        try:
            folder = mods.create_mod(self.app.paths, name.strip())
            self.app.toast(tr("Made %s, it starts with the next game") % os.path.basename(folder))
            self.app.open_path(folder)
        except (OSError, ValueError) as exc:
            self.app.toast(str(exc), bad=True)
        self.refresh()

    def search(self):
        self.filter.focus_set()


class LivePage(Page):
    title = "Game data"
    advanced = True
    blurb = "What the game knows right now, as a tree: you, the people near you, the mission and more."

    def __init__(self, app):
        super().__init__(app)
        th, c = self.th, self.th.c
        self.paused, self.state, self.err, self.at = False, None, None, 0
        self.history, self.hpos = [], -1
        bar = tk.Frame(self.frame, bg=c["bg"])
        bar.pack(fill="x", pady=(th.u(0), th.u(12)))
        self.q = tk.StringVar()
        box, self.search_entry = search_box(bar, th, self.q, 36, "Search names, paths, values or an address")
        box.pack(side="left")
        self.q.trace_add("write", lambda *a: self.render())
        saved = app.ui_state.get("live_filters", {})
        self.opts = {}
        for key, text, default in (("regex", ".* Regex", False), ("address", N_("Match address"), True), ("named", N_("Named only"), False),
                                   ("hide_null", N_("Hide empty"), False)):
            self.opts[key] = bool(saved.get(key, default))
            p = Pill(bar, th, text, None, selected=self.opts[key], small=True)
            p.command = (lambda k=key, p=p: self.flip(k, p))          # the pill's click runs its command once
            p.pack(side="left", padx=(th.u(10) if key == "regex" else th.u(4), 0))
        self.pause_btn = Btn(self.actions, th, "Pause", self.toggle_pause, small=True)
        self.pause_btn.pack(side="right")
        self.status = label(self.actions, th, "", "small", "muted", "bg")
        self.status.pack(side="right", padx=(0, th.u(12)))
        body = tk.Frame(self.frame, bg=c["bg"])
        body.pack(fill="both", expand=True)
        right = tk.Frame(body, bg=c["bg"], width=th.u(400))
        right.pack(side="right", fill="y")
        right.pack_propagate(False)
        left = tk.Frame(body, bg=c["bg"])
        left.pack(side="left", fill="both", expand=True, padx=(th.u(0), th.u(14)))
        f, self.tree = scrolled_tree(left, th, ("value", "type"), ("Value", "Type"), (260, 74), show="tree headings",
                                     stretch=["value"])
        self.tree.heading("#0", text=tr("Field"), anchor="w")
        self.tree.column("#0", width=th.u(300), stretch=True)
        f.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.select())
        outer, self.prop = card(right, th, 20, 18)
        outer.pack(fill="both", expand=True)
        self.open_paths = set(app.ui_state.get("live_open", ["player", "characters", "mission", "time_of_day"]))
        self.sel_path = None
        self.nodes = {}

    def flip(self, key, pill):
        self.opts[key] = not self.opts[key]
        pill.select(self.opts[key])
        self.app.ui_state["live_filters"] = dict(self.opts)
        self.render()

    def toggle_pause(self):
        self.paused = not self.paused
        self.pause_btn.set_text("Resume" if self.paused else "Pause")

    def take(self, state, err):
        if self.paused:
            return
        self.state, self.err, self.at = state, err, time.time()
        if self.app.current is self:
            self.render()

    def render(self):
        th, t = self.th, self.tree
        if self.state is None:
            t.delete(*t.get_children())
            self.status.configure(text=self.err or tr("waiting for Game State"))
            self.draw_prop(None)
            return
        for iid in list(self.nodes):
            if iid in self.nodes and t.exists(iid) and t.item(iid, "open"):
                self.open_paths.add(iid)
            elif t.exists(iid):
                self.open_paths.discard(iid)
        roots = live.build_tree(self.state, self.app.setting("LiveView", "ItemsPerGroup"), self.app.setting("LiveView", "ShowAddresses"))
        keep = live.search(roots, self.search_entry.real(), self.opts["regex"], self.opts["address"], self.opts["named"],
                           self.opts["hide_null"])
        y = t.yview()[0]
        t.delete(*t.get_children())
        self.nodes = {}
        searching = keep is not None

        def add(parent, n, depth):
            if keep is not None and n.path not in keep:
                return
            self.nodes[n.path] = n
            val = live.show(n.value) if n.kind == "value" else (tr("%d items") % len(n.value) if n.kind == "list" else "")
            tag = "muted" if n.kind == "value" and n.value is None else ("accent" if n.kind != "value" and depth == 0 else "")
            t.insert(parent, "end", n.path, text=n.label, values=(val, live.type_name(n.value) if n.kind != "group" else ""),
                     open=searching or n.path in self.open_paths, tags=(tag,))
            for ch in n.children:
                add(n.path, ch, depth + 1)
        for r in roots:
            add("", r, 0)
        if self.sel_path and t.exists(self.sel_path):
            t.selection_set(self.sel_path)
        t.yview_moveto(y)
        units = len(self.state.get("characters") or [])
        self.status.configure(text=tr("Game State up, %d units, %s fields, refreshed %s") % (
            units, "{:,}".format(len(self.nodes)), time.strftime("%H:%M:%S", time.localtime(self.at))))
        self.draw_prop(self.nodes.get(self.sel_path))

    def select(self):
        sel = self.tree.selection()
        if not sel:
            return
        if sel[0] != self.sel_path:
            self.sel_path = sel[0]
            self.history = self.history[:self.hpos + 1] + [sel[0]]
            self.hpos = len(self.history) - 1
        self.draw_prop(self.nodes.get(self.sel_path))

    def go(self, step):
        j = self.hpos + step
        if 0 <= j < len(self.history) and self.tree.exists(self.history[j]):
            self.hpos = j
            self.sel_path = self.history[j]
            self.tree.selection_set(self.sel_path)
            self.tree.see(self.sel_path)

    def draw_prop(self, n):
        d, th = self.prop, self.th
        for w in d.winfo_children():
            w.destroy()
        top = tk.Frame(d, bg=th.c["panel"])
        top.pack(fill="x")
        eyebrow(top, th, "Property").pack(side="left")
        Btn(top, th, "›", lambda: self.go(1), small=True).pack(side="right")
        Btn(top, th, "‹", lambda: self.go(-1), small=True).pack(side="right", padx=th.u(4))
        if n is None:
            label(d, th, "Pick a field on the left to see it here, follow it in Watches or copy its path.", "body", "muted",
                  wraplength=th.u(360), justify="left").pack(anchor="w", pady=th.u(10))
            return
        label(d, th, n.label, "h2", anchor="w", wraplength=th.u(380), justify="left").pack(anchor="w", pady=(th.u(6), th.u(2)))
        label(d, th, n.path, "monos", "accent_hi", anchor="w", wraplength=th.u(440), justify="left").pack(anchor="w")
        val, vin = well(d, th, 12, 6)
        val.pack(fill="x", pady=th.u(14))
        text = json.dumps(n.value, indent=1)[:1500] if n.kind != "value" else live.show(n.value)
        label(vin, th, text, "mono" if n.kind != "value" else "big", "ink", "field", anchor="w", justify="left",
              wraplength=th.u(370)).pack(fill="x", padx=th.u(8), pady=th.u(6))
        facts = tk.Frame(d, bg=th.c["panel"])
        facts.pack(fill="x")
        rows = [(N_("Type"), live.type_name(n.value)), (N_("Read"), time.strftime("%H:%M:%S", time.localtime(self.at)) if self.at else "")]
        if n.unit:
            rows.append((N_("Unit address"), n.unit))
        for i, (k, v) in enumerate(rows):
            label(facts, th, k, "small", "muted", anchor="w").grid(row=i, column=0, sticky="w", pady=th.u(2))
            label(facts, th, v, "body", anchor="w").grid(row=i, column=1, sticky="w", padx=(th.u(14), th.u(0)), pady=th.u(2))
        btns = tk.Frame(d, bg=th.c["panel"])
        btns.pack(fill="x", side="bottom", pady=(th.u(14), th.u(0)))
        if n.kind == "value":
            Btn(btns, th, "Watch it", lambda: self.app.add_watch(n.path), kind="primary", small=True).pack(side="left")
        Btn(btns, th, "Copy path", lambda: self.app.copy(n.path), small=True).pack(side="left", padx=th.u(6))
        Btn(btns, th, "Copy value", lambda: self.app.copy(text), small=True).pack(side="left")
        if n.unit:
            Btn(btns, th, "Name it", lambda: self.name_unit(n), small=True).pack(side="right")

    def name_unit(self, n):
        def done(name):
            try:
                self.app.services.name_unit(n.unit, name.strip())
                self.app.toast(tr("Game State calls %s %s now") % (n.unit, name.strip()))
            except Exception as exc:            # noqa: BLE001
                self.app.toast(tr("Game State did not take the name (%s)") % type(exc).__name__, bad=True)
        self.app.ask_text("Name this unit", tr("Game State uses this name for the unit at %s until the game ends.") % n.unit, done)

    def search(self):
        self.search_entry.focus_set()

    def on_show(self):
        self.render()

    def remember(self):
        self.app.ui_state["live_open"] = sorted(self.open_paths)[:200]


class WatchesPage(Page):
    title = "Watches"
    advanced = True
    blurb = "Follow values as they change, and save the changes to a file."

    def __init__(self, app):
        super().__init__(app)
        th, c = self.th, self.th.c
        outer, add = card(self.frame, th, 20, 16)
        outer.pack(fill="x", pady=(th.u(0), th.u(14)))
        label(add, th, "Add a watch", "h3", anchor="w").grid(row=0, column=0, columnspan=6, sticky="w", pady=(th.u(0), th.u(8)))
        self.expr = tk.StringVar()
        self.expr_entry = entry(add, th, self.expr, 34, "player.pos[0]  or  [AOT3.exe+0x3F67588]+0x2F3AC")
        self.expr_entry.grid(row=1, column=0, sticky="we", ipady=th.u(2))
        self.type = tk.StringVar(value="auto")
        cb = ttk.Combobox(add, textvariable=self.type, values=["auto"] + list(live.TYPES), width=7, state="readonly", font=th.f["body"])
        cb.grid(row=1, column=1, padx=th.u(8))
        self.wname = tk.StringVar()
        self.name_entry = entry(add, th, self.wname, 15, "Name (optional)")
        self.name_entry.grid(row=1, column=2, ipady=th.u(2))
        self.log_new = Toggle(add, th, False)
        self.log_new.grid(row=1, column=3, padx=(th.u(14), th.u(4)))
        label(add, th, "Log changes", "small", "muted").grid(row=1, column=4, padx=(th.u(0), th.u(14)))
        Btn(add, th, "Add watch", self.add_from_bar, kind="primary").grid(row=1, column=5)
        add.grid_columnconfigure(0, weight=1)
        label(add, th, "Auto follows a Game data path. A type reads that address of the game's memory, read only. Square brackets "
              "read a pointer.", "small", "muted", anchor="w").grid(row=2, column=0, columnspan=6, sticky="w", pady=(th.u(6), th.u(0)))
        f, self.tree = scrolled_tree(self.frame, th, ("on", "name", "source", "type", "value", "prev", "changes", "when", "log"),
                                     ("On", "Watch", "Reads", "Type", "Value", "Before", "Changes", "Last change", "Log"),
                                     (40, 170, 240, 56, 110, 100, 80, 100, 44), stretch=["source", "value"])
        bar = tk.Frame(self.frame, bg=c["bg"])
        bar.pack(fill="x", side="bottom", pady=(th.u(12), th.u(0)))       # before the list, so a short window shortens the list
        f.pack(fill="both", expand=True)
        for text, cmd in ((N_("Switch on or off"), self.flip), (N_("Log on or off"), self.flip_log), (N_("Remove"), self.remove)):
            Btn(bar, th, text, cmd, small=True).pack(side="left", padx=(th.u(0), th.u(6)))
        Btn(bar, th, "Open the change logs", lambda: self.app.open_path(ensure_dir(self.app.paths.watch_logs)), small=True).pack(
            side="right")
        self.foot = label(bar, th, "", "small", "muted", "bg")
        self.foot.pack(side="right", padx=th.u(12))

    def add_from_bar(self):
        expr = self.expr_entry.real().strip()
        if not expr:
            self.app.toast("Type a Game data path or an address first", bad=True)
            return
        kind = self.type.get()
        src = "state" if kind == "auto" else "memory"
        try:
            w = live.Watch(self.name_entry.real().strip() or expr, src, expr, kind if src == "memory" else "auto",
                           log=self.log_new.value)
        except ValueError as exc:
            self.app.toast(str(exc), bad=True)
            return
        if src == "memory" and not self.app.setting("Debug", "AllowMemoryReads"):
            self.app.toast("Memory reads are off in Settings, Debug", bad=True)
            return
        self.app.watches.add(w)
        self.app.save_watches()
        self.expr.set("")
        self.render()

    def selected(self):
        sel = self.tree.selection()
        return self.app.watches.get(sel[0]) if sel else None

    def flip(self):
        w = self.selected()
        if w:
            w.enabled = not w.enabled
            self.app.save_watches()
            self.render()

    def flip_log(self):
        w = self.selected()
        if w:
            w.log = not w.log
            self.app.save_watches()
            self.render()

    def remove(self):
        w = self.selected()
        if w:
            self.app.watches.remove(w.name)
            self.app.save_watches()
            self.render()

    def render(self, changed=()):
        t = self.tree
        sel = t.selection()
        names = {w.name for w in self.app.watches.items}
        for iid in t.get_children():
            if iid not in names:
                t.delete(iid)
        for w in self.app.watches.items:
            when = time.strftime("%H:%M:%S", time.localtime(w.changed_at)) if w.changed_at else ""
            src = w.expr + ("   " + self.app.describe(w.address) if w.source == "memory" and w.address is not None and
                            not w.expr.lower().startswith("0x") else "")
            vals = ("✓" if w.enabled else "–", w.name, src, w.type if w.source == "memory" else "path",
                    w.error or live.show(w.value), "" if w.prev is None and not w.changes else live.show(w.prev), w.changes, when,
                    "✓" if w.log else "")
            tag = "muted" if not w.enabled else "bad" if w.error else "accent" if w in changed else ""
            if t.exists(w.name):
                t.item(w.name, values=vals, tags=(tag,) + (("hover",) if "hover" in t.item(w.name, "tags") else ()))
            else:
                t.insert("", "end", w.name, values=vals, tags=(tag,))
        if sel and t.exists(sel[0]):
            t.selection_set(sel[0])
        n = len(self.app.watches.items)
        self.foot.configure(text=tr("%d watches, read every %d ms") % (n, self.app.setting("Watches", "IntervalMs")))

    def on_show(self):
        self.render()


class DumpersPage(Page):
    title = "Export"
    advanced = True
    blurb = "Save what the game and the mods know to files (these are the dumpers)."

    def __init__(self, app):
        super().__init__(app)
        th, c = self.th, self.th.c
        top = tk.Frame(self.frame, bg=c["bg"])
        top.pack(fill="x", pady=(th.u(0), th.u(10)))
        self.where = label(top, th, "", "small", "muted", "bg")
        self.where.pack(side="left")
        Btn(top, th, "Open the dumps folder", lambda: self.app.open_path(ensure_dir(self.app.dump_dir())), small=True).pack(side="right")
        self.sf = ScrollFrame(self.frame, th)               # the cards and the recent dumps scroll in a short window
        self.sf.pack(fill="both", expand=True)
        grid = tk.Frame(self.sf.inner, bg=c["bg"])
        grid.pack(fill="x", padx=(0, th.u(12)))
        self.results = {}
        cols = 3
        for i, (key, title, desc, needs) in enumerate(dmp.DUMPERS):
            outer, inner = card(grid, th, 18, 14)
            gap = th.u(6)
            outer.grid(row=i // cols, column=i % cols, sticky="nsew", padx=(0 if i % cols == 0 else gap, 0 if i % cols == cols - 1 else gap),
                       pady=gap)
            head = tk.Frame(inner, bg=c["panel"])
            head.pack(fill="x")
            Btn(head, th, "Dump", lambda k=key: self.run(k), kind="primary", small=True).pack(side="right")      # first: never cut off
            # wraps beside the button (L32: "Plugins and their export" and "Plugin header (C and C+" ran under it at 1180 px)
            fit(label(head, th, title, "h3", anchor="w", justify="left"), 150).pack(side="left", fill="x", expand=True)
            fit(label(inner, th, desc, "small", "muted", anchor="w", justify="left"), 220).pack(
                fill="x", pady=(th.u(4), th.u(0)))
            if needs:
                tag(inner, th, {"state": "Game State", "game": N_("game folder"), "memory": N_("running game")}[needs],
                    "muted", "panel2", "small").pack(anchor="w", pady=(th.u(8), 0))
            if key == "memory":
                row = tk.Frame(inner, bg=c["panel"])
                row.pack(fill="x", pady=(th.u(8), th.u(0)))
                self.addr = tk.StringVar()
                self.addr_entry = entry(row, th, self.addr, 21, "[AOT3.exe+0x3F67588]")
                self.length = tk.StringVar(value="256")
                # the length and its unit first, so a narrow card narrows the address field, never cuts the word bytes
                label(row, th, "bytes", "small", "muted").pack(side="right")
                ttk.Entry(row, textvariable=self.length, width=5, font=th.f["body"]).pack(side="right", padx=th.u(6), ipady=th.u(1))
                self.addr_entry.pack(side="left", fill="x", expand=True, ipady=th.u(1))
            res = label(inner, th, "", "small", "ok", anchor="w")
            self.results[key] = res
        for col in range(cols):
            grid.grid_columnconfigure(col, weight=1, uniform="d")
        recent_outer, recent = card(self.sf.inner, th, 18, 12)
        recent_outer.pack(fill="x", padx=(0, th.u(12)), pady=(th.u(10), th.u(0)))
        eyebrow(recent, th, "Recent dumps").pack(anchor="w")
        self.recent = label(recent, th, "", "monos", "ink", anchor="nw", justify="left")
        self.recent.pack(fill="both", expand=True, pady=(th.u(4), th.u(0)))

    def run(self, key):
        try:
            paths = self.app.dump(key, self.addr_entry.real() if key == "memory" else None,
                                  self.length.get() if key == "memory" else None)
            self.results[key].configure(text=tr("Wrote %s") % ", ".join(os.path.basename(p) for p in paths), fg=self.th.c["ok"])
        except Exception as exc:       # noqa: BLE001  shown to the player, never a crash of the window
            self.results[key].configure(text=str(exc)[:120], fg=self.th.c["bad"])
        self.results[key].pack(fill="x", pady=(self.th.u(6), 0))
        self.render_recent()

    def render_recent(self):
        rows = dmp.recent(self.app.dump_dir(), 5)
        self.recent.configure(text="\n".join("%-46s %10s   %s" % (n, dmp.size_text(s), "%d %s %s" % (time.localtime(m).tm_mday, view.month_text(time.localtime(m)),
                                                                                           time.strftime("%H:%M:%S", time.localtime(m))))
                                             for n, s, m in rows) or tr("No dumps yet."))
        self.where.configure(text=tr("Dumps go to %s") % self.app.dump_dir())

    def on_show(self):
        self.render_recent()


class SettingsPage(Page):
    title = "Settings"
    blurb = "Every setting of the Mod Loader. Switches marked READ AT GAME START count from the next start."

    def __init__(self, app):
        super().__init__(app)
        th, c = self.th, self.th.c
        self.values, self.sources = cfg.load(app.paths)
        self.saved = dict(self.values)
        self.widgets = {}
        # the save bar is packed first (at the bottom), so a short window shortens the list of settings, never the bar
        bar, bin_ = card(self.frame, th, 16, 10)
        bar.pack(fill="x", side="bottom", pady=(th.u(12), th.u(0)))
        body = tk.Frame(self.frame, bg=c["bg"])
        body.pack(fill="both", expand=True)
        side = tk.Frame(body, bg=c["bg"], width=th.u(196))
        side.pack(side="left", fill="y", padx=(th.u(0), th.u(16)))
        side.pack_propagate(False)
        eyebrow(side, th, "Groups", bg="bg").pack(anchor="w", padx=th.u(12), pady=(th.u(4), th.u(8)))
        box = tk.Frame(body, bg=c["bg"])
        box.pack(side="left", fill="both", expand=True)
        self.canvas = tk.Canvas(box, bg=c["bg"], highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.inner = tk.Frame(self.canvas, bg=c["bg"])
        self.win_id = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.win_id, width=e.width))
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self.wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))
        self.group_frames, self.side_pills = {}, {}
        for g in cfg.GROUPS:
            p = NavItem(side, th, tr(g.title), "", lambda g=g: self.jump(g.name), bg=c["bg"])
            p.pack(fill="x", pady=th.u(1))
            self.side_pills[g.name] = p
            self.build_group(g)
        self.save_btn = Btn(bin_, th, "Save", self.save, kind="primary", small=True)
        self.save_btn.pack(side="right", padx=(th.u(8), 0))
        Btn(bin_, th, "Open the file", lambda: self.app.open_path(self.app.paths.settings_ini or ""), small=True).pack(side="right", padx=th.u(8))
        Btn(bin_, th, "Defaults", self.defaults, small=True).pack(side="right")
        Btn(bin_, th, "Undo changes", self.revert, small=True).pack(side="right", padx=th.u(8))
        # after the buttons and wrapping: a long path pushed two of them out of a small window
        self.bar_text = fit(label(bin_, th, "", "small", "muted", anchor="w", justify="left"), 300)
        self.bar_text.pack(side="left", fill="x", expand=True)
        self.update_bar()

    def wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 120) * 3, "units")

    def jump(self, name):
        f = self.group_frames[name]
        self.inner.update_idletasks()
        total = max(1, self.inner.winfo_height())
        self.canvas.yview_moveto(f.winfo_y() / total)
        for n, p in self.side_pills.items():
            p.select(n == name)

    def build_group(self, g):
        th, c = self.th, self.th.c
        outer, inner = card(self.inner, th, 24, 18)
        outer.pack(fill="x", padx=(th.u(0), th.u(12)), pady=(th.u(0), th.u(14)))
        self.group_frames[g.name] = outer
        head = tk.Frame(inner, bg=c["panel"])
        head.pack(fill="x")
        label(head, th, g.title, "h2", anchor="w").pack(side="left")
        label(head, th, tr("[%s]  in %s") % (g.settings[0].section, "aot3hook.ini" if g.file == cfg.HOOK else "ModLoader-settings.ini"),
              "monos", "muted").pack(side="right")
        label(inner, th, g.help, "body", "muted", anchor="w").pack(fill="x", pady=(th.u(4), th.u(10)))
        for s in g.settings:
            row = tk.Frame(inner, bg=c["panel"])
            row.pack(fill="x", pady=th.u(0))
            mark = tk.Frame(row, bg=c["panel"], width=3)
            mark.pack(side="left", fill="y", padx=(th.u(0), th.u(10)))
            ctl = tk.Frame(row, bg=c["panel"])
            ctl.pack(side="right", padx=(th.u(16), th.u(4)))           # before the text, so a narrow window wraps the text, never hides it
            text = tk.Frame(row, bg=c["panel"])
            text.pack(side="left", fill="x", expand=True, pady=th.u(11))
            top = tk.Frame(text, bg=c["panel"])
            top.pack(fill="x")
            label(top, th, s.label, "bold", anchor="w").pack(side="left")
            label(top, th, "  " + s.key, "monos", "muted").pack(side="left")
            if s.native:
                tag(top, th, "READ AT GAME START", "warn", "warn_soft", "eyebrow").pack(side="left", padx=(th.u(10), th.u(0)))
            fit(label(text, th, s.help, "small", "muted", anchor="w", justify="left"), 360).pack(fill="x")
            key = (g.name, s.key)
            v = self.values[key]
            if s.kind == "bool":
                w = Toggle(ctl, th, v, command=lambda val, key=key: self.set(key, val))
                w.pack()
            elif s.kind == "choice":
                var = tk.StringVar(value=tr(v))
                w = ttk.Combobox(ctl, textvariable=var, values=[tr(x) for x in s.choices], state="readonly", width=12, font=th.f["body"])
                w.bind("<<ComboboxSelected>>", lambda e, key=key, var=var, s=s: self.set(key, self.stored_choice(s, var.get())))
                w.var = var
                w.pack()
            else:
                var = tk.StringVar(value=cfg.fmt(s, v))
                w = ttk.Entry(ctl, textvariable=var, width=14 if s.kind != "text" else 30, font=th.f["body"])
                var.trace_add("write", lambda *a, key=key, var=var: self.typed(key, var.get()))
                w.var = var
                w.pack()
            tk.Frame(inner, bg=c["line"], height=1).pack(fill="x")
            self.widgets[key] = (w, mark, s)

    @staticmethod
    def stored_choice(s, shown):
        """The stored (English) value of the choice a player picked by its translated name."""
        return next((c for c in s.choices if tr(c) == shown), shown)

    def typed(self, key, text):
        s = self.widgets[key][2]
        v, err = cfg.parse(s, text)
        self.widgets[key][1].configure(bg=self.th.c["bad"] if err else self.th.c["panel"])
        if not err:
            self.set(key, v)
        else:
            self.bar_text.configure(text=err, fg=self.th.c["bad"])

    def set(self, key, v):
        self.values[key] = v
        self.update_bar()

    def update_bar(self):
        ch = cfg.changed(self.values, self.saved)
        for key, (w, mark, s) in self.widgets.items():
            if mark["bg"] != self.th.c["bad"]:
                mark.configure(bg=self.th.c["accent"] if key in ch else self.th.c["panel"])
        native = [k for k in ch if self.widgets[k][2].native]
        if not ch:
            text = tr("Saved in %s") % (self.app.paths.settings_ini or tr("no game folder was found"))
        else:
            text = (tr("1 unsaved change") if len(ch) == 1 else tr("%d unsaved changes") % len(ch)) + (
                tr(", %d of them count from the next game start") % len(native) if native else "")
        self.bar_text.configure(text=text, fg=self.th.c["muted"] if not ch else self.th.c["accent_hi"])
        self.save_btn.set_enabled(bool(ch))

    def load_into_widgets(self):
        for key, (w, mark, s) in self.widgets.items():
            v = self.values[key]
            if isinstance(w, Toggle):
                w.set(v)
            else:
                w.var.set(cfg.fmt(s, v) if s.kind != "choice" else tr(v))
            mark.configure(bg=self.th.c["panel"])
        self.update_bar()

    def revert(self):
        self.values = dict(self.saved)
        self.load_into_widgets()

    def defaults(self):
        self.values = cfg.defaults()
        self.load_into_widgets()

    def save(self):
        try:
            written = cfg.save(self.app.paths, self.values)
        except (OSError, ValueError) as exc:
            self.app.toast(str(exc), bad=True)
            return
        self.saved = dict(self.values)
        self.app.settings_changed(dict(self.values))
        self.update_bar()
        self.app.toast(tr("Saved %s") % ", ".join(os.path.basename(p) for p in written))


class KeybindsPage(Page):
    title = "Keys"
    blurb = "Every key and controller button of every mod, and the keys of this window."

    def __init__(self, app):
        super().__init__(app)
        th, c = self.th, self.th.c
        top = tk.Frame(self.frame, bg=c["bg"])
        top.pack(fill="x")
        outer, inner = card(top, th, 22, 18)
        outer.pack(side="left", fill="both", expand=True, padx=(th.u(0), th.u(8)))
        eyebrow(inner, th, "Mod Loader window").pack(anchor="w")
        self.toggle_row = tk.Frame(inner, bg=c["panel"])
        self.toggle_row.pack(fill="x", pady=(th.u(8), th.u(10)))
        label(self.toggle_row, th, "Show or hide this window", "h3").pack(side="left")
        self.toggle_key = label(self.toggle_row, th, "", "mono", "accent_hi", "accent_soft", padx=th.u(12), pady=th.u(4))
        rounded(self.toggle_key, th, th.u(8), th.c["accent_soft"], th.c["accent"])
        self.toggle_key.configure(highlightthickness=1, highlightbackground=th.c["accent"])
        self.toggle_key.pack(side="right")
        self.toggle_note = fit(label(inner, th, "", "small", "muted", anchor="w", justify="left"), 300)
        self.toggle_note.pack(fill="x")
        outer2, inner2 = card(top, th, 22, 18)
        outer2.pack(side="left", fill="both", expand=True, padx=(th.u(8), th.u(0)))
        eyebrow(inner2, th, "Inside the window").pack(anchor="w", pady=(th.u(0), th.u(6)))
        grid = tk.Frame(inner2, bg=c["panel"])
        grid.pack(fill="x")
        for i, (k, what) in enumerate(keys.WINDOW_KEYS):
            tag(grid, th, k, "accent_hi", "panel2", "monos").grid(row=i, column=0, sticky="w", pady=th.u(1), padx=(0, th.u(12)))
            fit(label(grid, th, what, "small", "ink", anchor="w", justify="left"), 260).grid(row=i, column=1, sticky="we", pady=th.u(1))
        grid.grid_columnconfigure(1, weight=1)
        bar = tk.Frame(self.frame, bg=c["bg"])
        bar.pack(fill="x", pady=(th.u(18), th.u(10)))
        label(bar, th, "Every mod's hotkeys", "h2", bg="bg").pack(side="left")
        Btn(bar, th, "Change keys on the Hotkeys page", self.open_page, kind="primary", small=True).pack(side="right")
        Btn(bar, th, "Refresh", lambda: self.app.request("actions"), small=True).pack(side="right", padx=th.u(6))
        self.src = fit(label(bar, th, "", "small", "muted", "bg", anchor="w", justify="left"), 200)      # it wraps between the title and the buttons
        self.src.pack(side="left", fill="x", expand=True, padx=th.u(12))
        f, self.tree = scrolled_tree(self.frame, th, ("mod", "label", "key", "pad", "source"),
                                     ("Mod", "Action", "Key", "Controller", "Set by"), (200, 320, 130, 130, 100), stretch=["label"])
        f.pack(fill="both", expand=True)

    def open_page(self):
        try:
            self.app.services.open_hotkeys()
            self.app.toast("The Hotkeys page opens in your browser")
        except Exception:          # noqa: BLE001
            self.app.toast("AOT3 Hotkeys is not running, so its page cannot open", bad=True)

    def render(self):
        rows, err = self.app.actions, self.app.actions_err
        t = self.tree
        t.delete(*t.get_children())
        last = None
        for r in sorted(rows or [], key=lambda r: (r["mod_title"] or "", r["label"] or "")):
            t.insert("", "end", values=(r["mod_title"] if r["mod_title"] != last else "", r["label"], r["key"] or tr("none"),
                                        r["pad"] or "", tr({"you": N_("you"), "default": N_("default"), "cleared": N_("cleared")}.get(r["source"],
                                                                                                                         r["source"]))),
                     tags=("accent" if r.get("mod") == keys.MOD_ID else "",))
            last = r["mod_title"]
        self.src.configure(text=(tr("From AOT3 Hotkeys, %d actions") % len(rows or [])) if not err else
                           tr("%s, showing the defaults the mods declare") % err)
        key = self.app.toggle_key_text()
        self.toggle_key.configure(text=key or tr("no key"))
        self.toggle_note.configure(text=(tr("Set on the Hotkeys page like every other key, a controller button works too.")
                                         if not err else tr("AOT3 Hotkeys is not running, so the window watches [GUI] ToggleKey "
                                                            "of ModLoader-settings.ini itself while the game is in front.")) + " " +
                                   tr("UE4SS uses Ctrl+O for its window, F3 stays clear of the game's keys."))

    def on_show(self):
        self.render()


PAGES = (OverviewPage, ModsPage, ConsolePage, SettingsPage, KeybindsPage, LivePage, WatchesPage, DumpersPage)


# ====================================================================== the app
class App:
    def __init__(self, paths, services, test=False, target_title="AOT3", port=PORT, offscreen=False, overrides=None, dpi=None):
        self.paths, self.services, self.test, self.target_title, self.port = paths, services, test, target_title, port
        self.offscreen, self.forced_dpi = offscreen, dpi
        self.data, self.summary, self.overlay = None, None, None         # what the tabs show (refresh_data) and the open help card
        self.q = queue.Queue()
        self.ui_state = self.load_ui_state()
        self.values, _ = cfg.load(paths)
        self.values.update(overrides or {})
        self.polls = 0
        self.log = con.UiLog(paths.ui_file("modloader_ui.log"), self.setting("Debug", "VerboseLog"))
        self.health, self.actions, self.actions_err = {}, [], None
        self.hotkeys_up, self.game_pid = False, None
        self.last_plugins, self.last_parts, self._table = [], [], None
        self.visible, self.stop = False, threading.Event()
        self.health_now = threading.Event()      # show() sets it: the worker asks the parts at once instead of at its next turn
        self.open_now, self.game_wait_ms = False, 1000
        self.settle_s, self.settle_max_s, self.settle_poll_ms = 2.0, 20.0, 250     # OpenAtStart: the game must stay put this long
        self._game_seen = None
        self._game_work = None                   # work area of the game's monitor at the last placement or hide (None: not known yet)
        # False until the window has a place of its own: nothing saved yet (a first open), so the first show goes beside the game
        # instead of the place Tk picks by itself (L32: over the left part of the game)
        self._placed = bool(offscreen or not win.user32 or win.on_a_monitor(str(self.ui_state.get("geometry") or ""), win.monitors()))
        self._geo, self._tab, self._saved, self.main_done = None, None, False, False
        self._want = (None, None)                # client size Tk was last told to give the window (a hidden Tk window shows it only when mapped)
        self._toggle_seq = None
        self._hwnd_seen = None                   # the window's handle as drain last read it on the Tk thread (the key watcher uses it)
        self.part_quit = getattr(builtins, "AOT3_PART_QUIT", None)       # set by the supervisor's quit wrapper (run_part)
        if self.part_quit is not None:
            self.part_quit.hard_after = HARD_QUIT_S
        self.console = con.Console(con.discover(paths), self.setting("Console", "MaxLines"), self.setting("Console", "HistoryKB"))
        self.watches = live.Watches(paths.watch_logs, paths.ui_file("watches.json"))
        if self.setting("Watches", "SaveWatches"):
            self.watches.load()
        self.state, self.state_err = None, None
        self.mtimes = {}
        with win.no_activation() as guard:           # Tk's real window is made hidden, it must not become the foreground one
            self.root = tk.Tk()
            self.root.withdraw()
            self.root.title(TITLE)
            if dpi and SCALING_HOOK:                 # a picture at another Windows scaling, set up by the developers' extension
                SCALING_HOOK(self.root, dpi)
            self.th = Theme(self.root, self.setting("GUI", "Theme"), self.setting("GUI", "FontScale"), dpi)
            self.th.style()
            self.root.configure(bg=self.th.c["bg"])
            self.root.protocol("WM_DELETE_WINDOW", self.hide)
            self.root.minsize(*self.min_size())
            geo = self.ui_state.get("geometry")
            geo = geo if geo and not offscreen else "%dx%d" % self.default_size(win.primary_work_area())
            self.root.geometry(geo)
            self._want = (win.parse_geometry(geo) or (None, None))[:2]     # the client size Tk will give the window when it is mapped
            self.build()
            self.bind_keys()
            self.root.update_idletasks()             # Tk creates the real window now, while it is hidden
        self.activations_refused = guard.blocked     # how many times Windows was told no (the tests print it)
        self.log.write("the hidden window was created, %d activations refused" % guard.blocked, debug=True)
        self.release_hidden_foreground()
        self.key_there = threading.Event()
        self.root.bind("<<AOT3Key>>", self.key_came)
        self._drain_id = self.root.after(100, self.drain)
        self.root.after(400, self.poll_console)

    # ------------------------------------------------------------------ settings and state
    def setting(self, group, key):
        return self.values.get((group, key), cfg.BY_KEY[(group, key)].default)

    def settings_changed(self, values):
        self.values = values
        self.log.verbose = self.setting("Debug", "VerboseLog")
        self.console.resize(self.setting("Console", "MaxLines"))
        if self.visible:                    # SetWindowPos only: Tk's wm attributes can activate the window
            win.set_topmost(self.hwnd(), bool(self.setting("GUI", "AlwaysOnTop")))

    def load_ui_state(self):
        try:
            with open(self.paths.ui_file("ui_state.json"), encoding="utf-8") as f:
                doc = json.load(f)
            return doc if isinstance(doc, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_ui_state(self, cached=False):
        """cached=True never touches Tk (the exit hook of a part that was ended from outside the Tk thread uses it)."""
        if self.offscreen:
            return
        try:
            if cached:
                if self._geo:
                    self.ui_state["geometry"] = self._geo
                if self._tab:
                    self.ui_state["tab"] = self._tab
            else:
                self.ui_state["geometry"] = self.root.geometry()
                self.ui_state["tab"] = self.current.title
            self.pages["Game data"].remember()
            ensure_dir(self.paths.ui)
            with open(self.paths.ui_file("ui_state.json"), "w", encoding="utf-8") as f:
                json.dump(self.ui_state, f, indent=1)
        except (OSError, tk.TclError, RuntimeError):
            pass

    def save_watches(self):
        if self.setting("Watches", "SaveWatches"):
            try:
                self.watches.save()
            except OSError as exc:
                self.log.write("watches not saved: %s" % exc)

    def part_table(self):
        if self._table is None:
            self._table = mods.part_table(self.paths)
        return self._table

    def dump_dir(self):
        return self.setting("Dumpers", "Folder") or self.paths.dumps

    # ------------------------------------------------------------------ building
    def min_size(self, work=None, frame=(0, 0)):
        """The smallest client size. It never asks for more than the work area minus the frame: a minimum bigger than the screen
        would make the window taller than the monitor, the content scrolls instead."""
        w, h = self.th.u(1060), self.th.u(640)
        if work:
            w, h = min(w, max(1, work[2] - frame[0])), min(h, max(1, work[3] - frame[1]))
        return w, h

    def default_size(self, work=None, frame=(0, 0)):
        """The client size of a window nobody has sized yet: 1180 by 780 at 100 % scaling, never bigger than 94 % of the width and
        90 % of the height of work, the work area (left, top, width, height) of the monitor it lands on, so it fits a 1366 by 768
        laptop screen too. Without a work area the screen the window is on stands in for it. frame is what the title bar and the
        borders add to the client area, so the whole window stays inside the work area."""
        if work:
            sw, sh = work[2], work[3]
        else:
            try:
                sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            except tk.TclError:
                sw, sh = 1920, 1080
        w, h = min(self.th.u(1180), int(sw * 0.94)), min(self.th.u(780), int(sh * 0.9))
        return max(1, min(w, sw - frame[0])), max(1, min(h, sh - frame[1]))

    def frame_extra(self):
        """What the title bar and the borders add to the client size, measured on the real window (0, 0 when that is not known)."""
        return (win.frame_extra(self.hwnd()) if win.user32 else None) or (0, 0)

    def apply_geometry(self, geo):
        """Set a Tk geometry on the window and on the real window at once. Tk takes a new size for a hidden window only when it is
        mapped, so a size set only through Tk can come back later as a different one. The real window gets the outer rect (the
        client size plus the frame), so what Windows shows is what the fit worked out."""
        self.root.geometry(geo)
        parsed = win.parse_geometry(geo)
        if parsed:
            self._want = parsed[:2]
        hwnd = self.hwnd()
        if win.user32 and hwnd and parsed:
            w, h, x, y = parsed
            fw, fh = self.frame_extra()
            cur = win.outer_rect(hwnd) or (0, 0, 0, 0)
            win.set_outer_rect(hwnd, cur[0] if x is None else x, cur[1] if y is None else y, w + fw, h + fh)

    def fit_to_work(self, work=None):
        """Keep the whole outer window, title bar and borders included, inside the work area (the screen without the taskbar) of the
        monitor it is on. A saved size from an older version, a size the player gave on a bigger screen, a minimum size and a window
        that sits half over an edge are all pulled in. The size shrinks first, then the place moves. The content scrolls, the
        window never grows to hold it. The size it starts from is the one Tk was told (a hidden Tk window can still be the size of
        its content, L25), and the real window is brought to it. Never activates anything, works on a hidden window. Returns the
        geometry it set when it changed anything, else None (also when this is not Windows)."""
        if not win.user32:
            return None
        hwnd = self.hwnd()
        rect = win.outer_rect(hwnd) if hwnd else None
        work = work or ((win.work_area_of_window(hwnd) if hwnd else None) or win.primary_work_area())
        if not rect or not work:
            return None
        fw, fh = self.frame_extra()
        self.root.minsize(*self.min_size(work, (fw, fh)))
        want_w, want_h = self._want if self._want[0] else (rect[2] - fw, rect[3] - fh)
        new = win.fit_outer((rect[0], rect[1], want_w + fw, want_h + fh), work)
        if new == rect:
            return None
        geo = "%dx%d+%d+%d" % (new[2] - fw, new[3] - fh, new[0], new[1])
        self.apply_geometry(geo)
        self.log.write("the window was %s, now %s, inside its work area %s" % (rect, geo, work))
        return geo

    def build(self):
        """The sidebar on the left (the emblem and name, the tabs, the status card and Help at its foot) and the page on the right
        (the open tab over a footer line)."""
        th, c = self.th, self.th.c
        side = tk.Frame(self.root, bg=c["side"], width=th.u(244))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Frame(self.root, bg=c["line"], width=1).pack(side="left", fill="y")
        main = tk.Frame(self.root, bg=c["bg"])
        main.pack(side="left", fill="both", expand=True)
        # the emblem and the name
        brand = tk.Frame(side, bg=c["side"])
        brand.pack(fill="x", padx=th.u(20), pady=(th.u(22), th.u(20)))
        emblem(brand, th, 46).pack(side="left", padx=(0, th.u(12)))
        titles = tk.Frame(brand, bg=c["side"])
        titles.pack(side="left", fill="x")
        label(titles, th, "Mod Loader", "brand", "ink", "side", anchor="w").pack(anchor="w")
        label(titles, th, "for Attack on Titan 3", "small", "muted", "side", anchor="w").pack(anchor="w")
        label(titles, th, tr("version %s") % view.download_version(self.paths.game, VERSION), "small", "muted", "side",
              anchor="w").pack(anchor="w")
        # the foot of the sidebar: how it all goes, and Help (packed before the tabs, so a short window never hides it)
        bottom = tk.Frame(side, bg=c["side"])
        bottom.pack(side="bottom", fill="x", padx=th.u(14), pady=(0, th.u(16)))
        self.chips = tk.Frame(bottom, bg=c["side"])
        self.chips.pack(fill="x")
        Btn(bottom, th, "Help", self.show_howto, small=True).pack(fill="x", pady=(th.u(10), 0))
        # the tabs
        nav = tk.Frame(side, bg=c["side"])
        nav.pack(fill="x", padx=th.u(12))
        self.pages, self.pills = {}, {}
        advanced_started = False
        for i, cls in enumerate(PAGES):
            if cls.advanced and not advanced_started:
                advanced_started = True
                eyebrow(nav, th, tr("For modders"), "side").pack(fill="x", padx=th.u(14), pady=(th.u(18), th.u(6)))
            tab = NavItem(nav, th, tr(cls.title), th.icons.get(cls.title, ""), lambda t=cls.title: self.show_page(t), hint="Ctrl+%d" % (i + 1))
            tab.pack(fill="x", pady=th.u(1))
            self.pills[cls.title] = tab
        # the page: the footer is packed before the content, so a window that is short for its content clips the content (it
        # scrolls), never the footer
        foot = tk.Frame(main, bg=c["bg"])
        foot.pack(fill="x", side="bottom")
        tk.Frame(main, bg=c["line"], height=1).pack(fill="x", side="bottom", padx=th.u(32))
        self.foot_text = label(foot, th, "", "small", "muted", "bg")
        self.foot_text.pack(side="left", padx=th.u(32), pady=th.u(10))
        self.foot_key = label(foot, th, "", "small", "muted", "bg")
        self.foot_key.pack(side="right", padx=th.u(32))
        self.content = tk.Frame(main, bg=c["bg"])
        self.content.pack(fill="both", expand=True, padx=th.u(32), pady=(th.u(28), th.u(16)))
        for cls in PAGES:
            self.pages[cls.title] = cls(self)
        self.current = None
        start = cfg.tab_name(self.ui_state.get("tab")) or cfg.tab_name(self.setting("GUI", "StartTab")) or "Overview"
        self.show_page(start)
        self.update_header()

    def show_page(self, title):
        title = cfg.tab_name(title) or title
        self.hide_howto()
        if self.current:
            self.current.frame.pack_forget()
            self.pills[self.current.title].select(False)
        self.current = self.pages[title]
        self.current.frame.pack(fill="both", expand=True)
        self.pills[title].select(True)
        self.current.on_show()

    # ------------------------------------------------------------------ what the tabs show
    def loader_kind(self):
        """The kind of the loader file in the game folder (loader-copy is ours), None when there is none. That is dinput8.dll, or
        XAudio2_9.dll when that one is ours (Project Liberio mode). Read again only when a file changed."""
        keys = []
        for name in ("XAudio2_9.dll", "dinput8.dll"):
            path = self.paths.in_game(name)
            try:
                st = os.stat(path) if path and os.path.isfile(path) else None
            except OSError:
                st = None
            keys.append((st.st_mtime, st.st_size) if st else None)
        key = tuple(keys)
        if getattr(self, "_loader", None) and self._loader[0] == key:
            return self._loader[1]
        kind = None
        for name, k in zip(("XAudio2_9.dll", "dinput8.dll"), keys):
            if k is None:
                continue
            found = mods.classify(self.paths.in_game(name))
            if name == "XAudio2_9.dll" and found != "loader-copy":
                continue                     # any other XAudio2_9.dll is not ours and says nothing about the loader
            kind = found
            break
        self._loader = (key, kind)
        return kind

    def refresh_data(self):
        """Read everything the Overview and Mods tabs show: the plugin rows (files and status), the parts, the mods built from them."""
        plugins = mods.plugin_rows(self.paths, asi=self.setting("Plugins", "LoadAsi"))
        try:
            filemods = fmods.rows(self.paths)
        except Exception:            # noqa: BLE001  a damaged file mod must not stop the window
            filemods = []
        self.data = {"plugins": plugins, "filemods": filemods}
        self.regroup()
        self.last_plugins = plugins
        return self.data

    def regroup(self):
        """The parts and the mods again (their health changes often), on the plugin rows already read."""
        parts = mods.part_rows(self.paths, self.health, self.part_table())
        self.last_parts = parts
        self.data["parts"] = parts
        self.data["cards"] = view.mod_cards(parts, mods.mod_folders(self.paths), self.paths.mods)
        game = self.paths.game
        exe = bool(game and os.path.isfile(os.path.join(game, "AOT3.exe")))
        self.summary = view.overview(game, exe, self.loader_kind(), mods.read_status(self.paths) if game else None, self.data["plugins"],
                                     parts, self.data["cards"], bool(self.game_pid), view.crash_dumps(self.paths.crashdumps))

    def update_header(self, fresh=True):
        """The status card at the foot of the sidebar (how it all goes, whether the game runs, how many mods are on: it is there on
        every tab, a click on it opens the Overview), the count of problems beside the Overview tab, and the footer's key line."""
        th, c = self.th, self.th.c
        if self.data is None:
            self.refresh_data()
        elif fresh:
            self.regroup()
        for w in self.chips.winfo_children():
            w.destroy()
        ov, st = self.summary, self.summary["stats"]
        tone = {"ok": "ok", "warn": "warn", "bad": "bad", "idle": "accent"}[ov["level"]]
        color = th.tone(tone)
        fill, edge = mix(c["side"], color, 0.10), mix(c["side"], color, 0.38)
        status, box = card(self.chips, th, 14, 12, fill, edge, radius=14)
        status.pack(fill="x")
        top = tk.Frame(box, bg=fill)
        top.pack(fill="x")
        tk.Label(top, image=th.art.dot(th.u(10), color, fill), bg=fill, bd=0).pack(side="left", anchor="n", pady=(th.u(5), 0))
        label(top, th, ov["headline"], "bold", "ink", fill, anchor="w", justify="left", wraplength=th.u(168)).pack(
            side="left", fill="x", padx=(th.u(10), 0))
        for text, ctone in ((tr("Game running") if self.game_pid else tr("Game not running"), "ok" if self.game_pid else "muted"),
                            (tr("%d of %d mods on") % (st["mods_on"], st["mods_total"]), "ok" if st["mods_total"] and st["mods_on"] else "muted")):
            row = tk.Frame(box, bg=fill)
            row.pack(fill="x", pady=(th.u(6), 0))
            dcolor = th.tone(ctone) if ctone != "muted" else c["line2"]
            tk.Label(row, image=th.art.dot(th.u(7), dcolor, fill), bg=fill, bd=0).pack(side="left", padx=(th.u(2), 0))
            label(row, th, text, "small", "ink" if ctone != "muted" else "muted", fill, anchor="w").pack(side="left", padx=(th.u(11), 0))

        def every(w):
            yield w
            for k in w.winfo_children():
                yield from every(k)
        for w in every(status):
            w.configure(cursor="hand2")
            if not getattr(w, "corner_piece", False):
                w.bind("<Button-1>", lambda e: self.show_page("Overview"))
        self.status_chip = status
        n = st["problems"] + st.get("to_look_at", 0)
        self.pills["Overview"].set_note(str(n) if n else "", "bad" if st["problems"] else "warn")
        key = self.toggle_key_text()
        self.foot_key.configure(text=(tr("%s shows or hides this window") % key) if key else "")
        self.bind_toggle(key)
        if not self.foot_text.cget("text"):
            self.foot_text.configure(text=tr("Game folder %s") % (self.paths.game or tr("not found")))

    def act(self, action):
        """What a button on the Overview or in the help card does, by name."""
        p = self.paths
        if action == "open_game":
            self.open_folder(p.game)
        elif action == "open_self":          # the folder of this window's files, where Repair Mod Loader.bat is
            self.open_folder(os.path.dirname(os.path.abspath(__file__)))
        elif action == "open_plugins":
            self.open_folder(p.plugins, make=True)
        elif action == "open_dinput8":
            self.open_folder(os.path.join(p.plugins, "dinput8") if p.plugins else None, make=True)
        elif action == "open_mods":
            self.open_folder(p.mods)
        elif action == "open_files":
            self.open_folder(fmods.files_dir(p), make=True)
        elif action == "open_logs":
            self.open_folder(p.logs)
        elif action == "open_dumps":
            self.open_folder(p.crashdumps, make=True)
        elif action == "howto":
            self.show_howto()
        elif action.startswith("tab:"):
            self.show_page(action[4:])
        elif action.startswith("log:"):
            self.show_log(action[4:])

    def open_folder(self, path, make=False):
        if not path:
            self.toast("No game folder was found, so there is no folder to open.", bad=True)
            return
        if make:
            try:
                os.makedirs(path, exist_ok=True)
            except OSError as exc:
                self.toast(tr("Could not make the folder %s (%s)") % (path, exc.strerror), bad=True)
                return
        self.open_path(path)

    # ------------------------------------------------------------------ the help card
    def show_howto(self):
        """How to add a mod, as a card over the tab (not a second window, so nothing can take the focus). Esc, a click outside it or
        Got it closes it."""
        if self.overlay is not None:
            return
        th, c = self.th, self.th.c
        scrim = tk.Frame(self.content, bg=mix(c["bg"], "#000000", 0.45))
        scrim.place(x=0, y=0, relwidth=1, relheight=1)
        scrim.bind("<Button-1>", lambda e: self.hide_howto())
        outer, inner = card(scrim, th, 34, 18, "panel", "line2", radius=20)
        outer.place(relx=0.5, rely=0.5, anchor="center")
        top = tk.Frame(inner, bg=c["panel"])
        top.pack(fill="x")
        emblem(top, th, 52).pack(side="left", padx=(0, th.u(16)))
        words = tk.Frame(top, bg=c["panel"])
        words.pack(side="left", fill="x")
        eyebrow(words, th, "Help").pack(anchor="w")
        label(words, th, "How to add a mod", "title", anchor="w").pack(anchor="w", pady=(th.u(2), th.u(2)))
        label(words, th, "This works for almost every mod.", "body", "muted", anchor="w").pack(anchor="w")
        steps = tk.Frame(inner, bg=c["panel"])
        steps.pack(fill="x", pady=(th.u(16), th.u(4)))
        for i, (num, head, text) in enumerate(view.HOW_TO_ADD):
            Badge(steps, th, num, "accent", size=32, font="h3").grid(row=i, column=0, sticky="n", pady=th.u(4), padx=(0, th.u(16)))
            box = tk.Frame(steps, bg=c["panel"])
            box.grid(row=i, column=1, sticky="w", pady=th.u(4))
            label(box, th, head, "bold", anchor="w").pack(anchor="w")
            label(box, th, text, "small", "muted", anchor="w", justify="left", wraplength=th.u(560)).pack(anchor="w")
        game = self.paths.game
        tk.Frame(inner, bg=c["line"], height=1).pack(fill="x", pady=th.u(12))
        eyebrow(inner, th, "Where the folders are").pack(anchor="w", pady=(0, th.u(6)))
        for name, sub in (("plugins", N_("Plugin dll files and asi files")), ("plugins\\dinput8", N_("Mods that come with their own dinput8.dll")),
                          ("aot3mods\\mods", N_("Helper program mods"))):
            row = tk.Frame(inner, bg=c["panel"])
            row.pack(fill="x", pady=th.u(2))
            cell = tk.Frame(row, bg=c["panel"], width=th.u(150), height=th.u(24))
            cell.pack(side="left")
            cell.pack_propagate(False)
            tag(cell, th, name, "accent_hi", "panel2", "monos").pack(side="left")
            label(row, th, sub, "small", "muted", anchor="w").pack(side="left", padx=(th.u(8), 0))
        if game:
            label(inner, th, tr("Inside %s") % game, "small", "muted", anchor="w", wraplength=th.u(620), justify="left").pack(anchor="w", pady=(th.u(6), 0))
        row = tk.Frame(inner, bg=c["panel"])
        row.pack(fill="x", pady=(th.u(18), 0))
        Btn(row, th, "Got it", self.hide_howto, kind="primary").pack(side="right")
        Btn(row, th, "Open the mods folder", lambda: self.act("open_mods"), small=True).pack(side="left")
        Btn(row, th, "Open plugins\\dinput8", lambda: self.act("open_dinput8"), small=True).pack(side="left", padx=th.u(6))
        Btn(row, th, "Open the plugins folder", lambda: self.act("open_plugins"), small=True).pack(side="left")
        for w in (outer,):
            w.bind("<Button-1>", lambda e: "break")      # (the corner pieces carry this binding too)
        scrim.tkraise()
        self.overlay = scrim

    def hide_howto(self):
        if self.overlay is not None:
            try:
                self.overlay.destroy()
            except tk.TclError:
                pass
            self.overlay = None

    def toggle_key_text(self):
        return keys.toggle_binding(self.actions if not self.actions_err else [], self.setting("GUI", "ToggleKey"))

    def bind_keys(self):
        r = self.root
        for i, cls in enumerate(PAGES):
            r.bind_all("<Control-Key-%d>" % (i + 1), lambda e, t=cls.title: self.show_page(t))
        r.bind_all("<Control-f>", lambda e: self.current.search())
        r.bind_all("<F5>", lambda e: (self.current.refresh(), self.current.on_show()))
        r.bind_all("<Control-l>", lambda e: self.pages["Log"].clear())
        r.bind_all("<Control-p>", lambda e: self.pages["Log"].toggle_pause())
        r.bind_all("<Control-r>", lambda e: self.restart_all())
        r.bind_all("<Control-s>", lambda e: self.pages["Settings"].save())
        r.bind_all("<F1>", lambda e: self.show_howto())
        r.bind_all("<Escape>", lambda e: self.hide_howto() if self.overlay is not None else self.hide())
        self.bind_toggle(self.toggle_key_text())

    def bind_toggle(self, text):
        """The key that shows the window also hides it while the window itself has the keyboard. AOT3 Hotkeys only reads keys while
        the game or the Overlay is in front, so a click on this window leaves it deaf to its own key without this."""
        seq = keys.tk_sequence(text)
        if seq == self._toggle_seq:
            return
        if self._toggle_seq:
            self.root.unbind_all(self._toggle_seq)
        self._toggle_seq = seq
        if seq:
            self.root.bind_all(seq, lambda e: (self.toggle(), "break")[1])

    # ------------------------------------------------------------------ helpers the pages use
    def after(self, ms, fn):
        return self.root.after(ms, fn)

    def toast(self, text, bad=False):
        self.foot_text.configure(text=_t(text), fg=self.th.c["bad"] if bad else self.th.c["accent_hi"])
        self.log.write(("problem: " if bad else "") + text)
        self.root.after(6000, lambda: self.foot_text.configure(fg=self.th.c["muted"]))

    def copy(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.toast("Copied")

    def open_path(self, path):
        if not path:
            return
        try:
            os.startfile(path if os.path.exists(path) else os.path.dirname(path))
        except OSError as exc:
            self.toast(tr("Could not open %s (%s)") % (path, exc.strerror), bad=True)

    def show_log(self, name):
        p = self.pages["Log"]
        p.set_sources({name} if name in self.console.sources else None)
        self.show_page("Log")

    def describe(self, addr):
        mem = self.services.memory() if self.setting("Debug", "AllowMemoryReads") else None
        try:
            return mem.describe(addr) if mem else "0x%x" % addr
        except Exception:          # noqa: BLE001
            return "0x%x" % addr

    def add_watch(self, path):
        w = self.watches.add(live.Watch(path.split(".")[-1] if "]" not in path.split(".")[-1] else path, "state", path))
        self.save_watches()
        self.toast(tr("Watching %s") % w.name)
        self.show_page("Watches")

    def restart_all(self):
        try:
            mods.ask(self.paths, "restart", "*")
            self.toast("Asked the supervisor to restart every part")
        except (OSError, ValueError) as exc:
            self.toast(str(exc), bad=True)

    def ask_text(self, title, text, done):
        th, c = self.th, self.th.c
        title, text = tr(title), tr(text)
        d = tk.Toplevel(self.root, bg=c["panel"])
        d.title(title)
        d.transient(self.root)
        d.resizable(False, False)
        label(d, th, title, "h2", anchor="w").pack(fill="x", padx=th.u(20), pady=(th.u(16), th.u(4)))
        label(d, th, text, "small", "muted", anchor="w", justify="left", wraplength=th.u(420)).pack(fill="x", padx=th.u(20))
        var = tk.StringVar()
        e = ttk.Entry(d, textvariable=var, width=40, font=th.f["body"])
        e.pack(fill="x", padx=th.u(20), pady=th.u(12))
        row = tk.Frame(d, bg=c["panel"])
        row.pack(fill="x", padx=th.u(20), pady=(th.u(0), th.u(16)))

        def ok(_=None):
            v = var.get().strip()
            d.destroy()
            if v:
                done(v)
        Btn(row, th, "OK", ok, kind="primary", small=True).pack(side="right")
        Btn(row, th, "Cancel", d.destroy, small=True).pack(side="right", padx=th.u(6))
        e.bind("<Return>", ok)
        e.focus_set()
        self.dark_title(d)

    def dark_title(self, top):
        try:
            top.update_idletasks()
            hwnd = win.user32.GetAncestor(top.winfo_id(), 2) if win.user32 else None
            win.title_bar_colors(hwnd, self.th.name == "dark", self.th.c["side"], self.th.c["ink"])
        except (tk.TclError, AttributeError):
            pass

    def dump(self, key, addr=None, length=None):
        folder, fmt = self.dump_dir(), self.setting("Dumpers", "Format")
        if key in ("units", "state", "bonds"):
            if not self.state:
                raise ValueError(tr("Game State is not running, start the game first."))
            if key == "units":
                return dmp.dump_units(self.state, folder, fmt)
            if key == "bonds":
                if not self.state.get("game_bonds"):
                    raise ValueError(tr("Game State has no bond points now."))
                return dmp.dump_bonds(self.state, folder, fmt)
            return dmp.dump_state(self.state, folder)
        if key == "missions":
            return dmp.dump_missions(self.paths.gamestate, folder, fmt)
        if key == "hotkeys":
            return dmp.dump_hotkeys(self.actions, folder, fmt)
        if key == "plugins":
            if not self.paths.game:
                raise ValueError(tr("No game folder was found."))
            return dmp.dump_plugins(mods.plugin_rows(self.paths), mods.file_exports, folder)
        if key == "header":
            return dmp.write_header(self.paths.gamestate, folder)
        if key == "bundle":
            return dmp.support_bundle(self.paths, folder)
        if key == "memory":
            if not self.setting("Debug", "AllowMemoryReads"):
                raise ValueError(tr("Memory reads are off in Settings, Debug."))
            mem = self.services.memory()
            if not mem:
                raise ValueError(tr("The game is not running."))
            if not addr:
                raise ValueError(tr("Type an address first."))
            a = live.eval_address(addr, mem)
            return dmp.dump_memory(mem, a, int(length or 256), folder, addr)
        raise ValueError(tr("unknown dumper"))

    # ------------------------------------------------------------------ show and hide
    def hwnd(self):
        try:
            return win.user32.GetAncestor(self.root.winfo_id(), 2) if win.user32 else None
        except tk.TclError:
            return None

    def show(self, front=True):
        """Show the window without ever activating it. front=True (the player's key) also raises it above the game, front=False
        (OpenAtStart) leaves the z-order to Windows. Tk's deiconify, lift and wm attributes are never used (they can activate the
        window), and neither is SetForegroundWindow: the game keeps the keyboard and the player clicks the window to use it."""
        hwnd = self.hwnd()
        if self.visible:                                # a visible window is never moved, the player may have placed it
            if front and hwnd:
                win.raise_no_activate(hwnd, bool(self.setting("GUI", "AlwaysOnTop")))
            return
        if front:
            self.place_first_time()
            self.follow_game_monitor()                  # (OpenAtStart has just placed it beside the game)
        if not win.user32 or not hwnd:
            self.root.deiconify()                       # not Windows (a developer's machine): nothing to protect
        else:
            self.root.update_idletasks()
            win.set_no_activate(hwnd, True)             # for the moment of the show, so not even a stray message can activate it
            self.fit_to_work()                          # the whole window, frame included, inside the work area of its monitor
            win.show_no_activate(hwnd)
            win.set_topmost(hwnd, bool(self.setting("GUI", "AlwaysOnTop")))
            if front:
                win.raise_no_activate(hwnd, bool(self.setting("GUI", "AlwaysOnTop")))
            self.root.after(500, lambda: win.set_no_activate(self.hwnd(), False) if self.visible else None)   # then a click may use it
        self.visible = True
        self.health_now.set()
        self.dark_title(self.root)
        self.root.after(50, self.look_after_show)       # after the window has painted what it already holds
        self.log.write("window shown (%s)" % ("key" if front else "at start, without the focus"))

    def look_after_show(self):
        if self.visible:
            self.current.on_window_shown()

    def hide(self):
        if not self.visible:
            return
        self.save_ui_state()
        try:
            self._want = (win.parse_geometry(self.root.geometry()) or (None, None))[:2]    # mapped now, so Tk reports the real size
        except tk.TclError:
            pass
        if win.user32 and self.hwnd():
            win.hide_window(self.hwnd())                # SW_HIDE, Windows passes the focus on to the window below (the game)
        else:
            self.root.withdraw()
        self.visible = False
        self.note_game_monitor()                        # where the game is now: only a move after this one counts at the next show
        self.log.write("window hidden")

    def toggle(self):
        """By what is shown, not by who has the focus: a visible window is hidden, also when it is behind the game."""
        if self.visible:
            self.hide()
        else:
            self.show(True)

    # ------------------------------------------------------------------ OpenAtStart
    def open_at_start(self):
        """[GUI] OpenAtStart: wait until the game window exists, then show this window beside it, without the focus. The game
        window does not exist yet when the part starts (it appears about 15 s after the launch), so this looks once a second.
        The launcher can still move the game in its first seconds, so the window is placed only once the game has stayed where
        it is for settle_s (at most settle_max_s after it was first seen). A saved position does not count, the game decides it."""
        if self.stop.is_set() or self.visible:
            return
        if self.open_now:
            self.place_at_start(None, None)
            self.show(False)
            return
        game = win.find_game_window(self.target_title)
        if not game:
            self._game_seen = None
            self.root.after(self.game_wait_ms, self.open_at_start)
            return
        self._game_seen, ready = win.settle_step(self._game_seen, game[0], game[1], time.monotonic(), self.settle_s, self.settle_max_s)
        if not ready:
            self.root.after(self.settle_poll_ms, self.open_at_start)
            return
        self.place_at_start(game[0], game[1])
        self.show(False)

    def place_at_start(self, hwnd, rect):
        """Place the window beside the game, inside the work area (the screen without the taskbar) of the monitor that shows the
        game. The work area is read now, right before the show. The size is the one the player left the window at, else the default size."""
        if not win.user32:
            return                                      # not Windows (a developer's machine): nothing to place
        saved = str(self.ui_state.get("geometry") or "")
        if not hwnd and win.on_a_monitor(saved, win.monitors()):
            self.root.geometry(saved)                   # --open-now has no game window: a saved place that is still on a monitor
            return                                      # stays, so a test can pick its screen (DISPLAY9) and never lands on the player's
        work = (win.work_area_of_window(hwnd) if hwnd else None) or win.primary_work_area()
        if not work:
            return
        frame = self.frame_extra()
        try:
            w, h = (int(v) for v in str(self.ui_state.get("geometry") or "").split("+")[0].split("x"))
        except ValueError:
            w, h = self.default_size(work, frame)
        geo = win.place_beside(rect, work, (w, h), frame)
        self.apply_geometry(geo)
        self._game_work = work
        self._placed = True
        self.log.write("OpenAtStart placed the window at %s (game at %s)" % (geo, rect))

    def place_first_time(self):
        """The first show of a window that never had a place (nothing saved, or the saved place is on a monitor that is gone): beside the
        game, inside the work area of the game's monitor. With no game window it goes 40 px in from the top left of the main work
        area. Once the window has a place, the player's own place is kept and this does nothing."""
        if self._placed or not win.user32:
            return
        self._placed = True
        game = win.find_game_window(self.target_title)
        if game:
            self.place_at_start(game[0], game[1])
        else:
            self.place_at_start(None, None)

    def note_game_monitor(self):
        """Remember the work area of the monitor the game window is on now (when there is a game window)."""
        if not win.user32:
            return
        game = win.find_game_window(self.target_title)
        work = win.work_area_of_window(game[0]) if game else None
        if work:
            self._game_work = work

    def follow_game_monitor(self):
        """Called while the window is hidden, right before it is shown by its key. When the game window is on another monitor than
        when the window was last placed or hidden (it moved while the window was hidden), the window goes beside the game on its
        current monitor, at the size it has. When the game stayed on its monitor nothing moves, so the place the player gave the
        window is kept. A game window that does not exist now changes nothing. Never called for a visible window."""
        if not win.user32 or self.visible:
            return
        game = win.find_game_window(self.target_title)
        work = win.work_area_of_window(game[0]) if game else None
        if not work:
            return
        mine = win.work_area_of_window(self.hwnd())
        if (self._game_work is None and mine == work) or work == self._game_work:
            self._game_work = work                       # the same monitor as before: the player's place stays
            return
        frame = self.frame_extra()
        try:
            w, h = self._want if self._want[0] else (int(v) for v in self.root.geometry().split("+")[0].split("x"))
        except ValueError:
            w, h = self.default_size(work, frame)
        geo = win.place_beside(game[1], work, (w, h), frame)
        self.apply_geometry(geo)
        self._game_work = work
        self.log.write("the game is on another monitor now, the window goes beside it at %s (game at %s)" % (geo, game[1]))

    # ------------------------------------------------------------------ the event queue (background threads put, Tk takes)
    def request(self, what):
        self.q.put(("want", what))

    def release_hidden_foreground(self):
        """A hidden window of this process must never be the foreground one: Tk's real window can be, for a moment, when it is
        created by a process that Windows lets take the foreground (measured: the tool shell and its children, not the supervisor).
        Then the game would lose the keyboard. It is given back with ShowWindow only (win.release_foreground), no focus call."""
        if not win.user32 or self.visible:
            return
        fg = win.foreground()
        if fg and win.window_pid(fg) == os.getpid() and not win.user32.IsWindowVisible(fg):
            win.release_foreground(fg)
            self.log.write("the hidden window was in front, the foreground went back to the window below it")

    def drain(self):
        """Every 100 ms on the Tk thread. It must never stop rescheduling itself, whatever one message does."""
        try:
            while True:
                msg = self.q.get_nowait()
                try:
                    self.handle(msg)
                except Exception as exc:        # noqa: BLE001  one bad message must not end the loop
                    self.log.write("message %s failed: %s: %s" % (msg[0], type(exc).__name__, exc))
        except queue.Empty:
            pass
        self.release_hidden_foreground()
        self._hwnd_seen = self.hwnd()           # for the key watcher thread, which must not ask Tk itself
        try:
            if self.visible:
                self._geo, self._tab = self.root.geometry(), self.current.title     # what the exit hook saves without Tk
        except tk.TclError:
            pass
        if self.part_quit is not None and self.part_quit.is_set():
            self.log.write("the supervisor asked the window to quit")
            self.root.quit()
            return
        if not self.stop.is_set():
            self._drain_id = self.root.after(100 if self.visible else int(HIDDEN_LOOK_S * 1000), self.drain)

    def waker(self):
        """A key wakes a hidden window at once. A thread of its own, because the call waits until the Tk loop takes it."""
        while not self.stop.is_set():
            if self.key_there.wait(1.0):
                self.key_there.clear()
                try:
                    self.root.event_generate("<<AOT3Key>>", when="tail")
                except Exception:        # noqa: BLE001  the loop has ended or is about to: drain comes by itself
                    time.sleep(0.05)

    def key_came(self, event=None):
        self.root.after_cancel(self._drain_id)
        self.drain()

    def handle(self, msg):
        kind = msg[0]
        if kind == "key":
            name = msg[1]
            self.log.write("key %s" % name, debug=True)
            if name == "toggle":
                self.toggle()
            elif name == "show":
                self.show(True)
            elif name == "hide":
                self.hide()
            elif name == "restart_all":
                self.restart_all()
            elif name == "dump_units":
                try:
                    out = self.dump("units")
                    self.toast(tr("Wrote %s") % ", ".join(os.path.basename(p) for p in out))
                except Exception as exc:     # noqa: BLE001
                    self.toast(str(exc), bad=True)
        elif kind == "state":
            self.state, self.state_err = msg[1], msg[2]
            self.pages["Game data"].take(msg[1], msg[2])
        elif kind == "watches":
            if self.current is self.pages["Watches"]:
                self.pages["Watches"].render(msg[1])
        elif kind == "health":
            changed = msg[1] != self.health or msg[2] != self.game_pid
            self.health, self.game_pid, self.hotkeys_up = msg[1], msg[2], msg[1].get(HOTKEYS_PORT, False)
            if changed:
                self.update_header()
                if self.current in (self.pages["Mods"], self.pages["Overview"]):
                    self.current.render()
        elif kind == "actions":
            self.actions, self.actions_err = msg[1], msg[2]
            self.update_header()
            if self.current is self.pages["Keys"]:
                self.pages["Keys"].render()
        elif kind == "want" and msg[1] == "actions":
            threading.Thread(target=self.fetch_actions, daemon=True).start()

    def poll_console(self):
        if self.stop.is_set():
            return
        self.polls += 1
        if self.polls % 20 == 0:           # every 10 s (20 s while hidden): logs that appeared after the start (a part that started later)
            self.console.add_sources(con.discover(self.paths))
        new = self.console.poll()
        if self.current is self.pages["Log"] and self.visible or self.offscreen:
            self.pages["Log"].add(new)
        self.root.after(500 if self.visible else 1000, self.poll_console)

    # ------------------------------------------------------------------ background work
    def fetch_actions(self):
        rows, err = self.services.actions()
        self.q.put(("actions", rows, err))

    def health_interval(self):
        """Seconds until the next look at every part's /health. Twelve HTTP calls every 3 s were most of this hidden window's CPU
        (12 Dec 2026), so a hidden window with AOT3 Hotkeys up looks less often. show() asks for a look at once."""
        return HEALTH_S if (self.visible or not self.hotkeys_up) else HEALTH_HIDDEN_S

    def worker(self):
        next_state = next_watch = next_health = next_actions = next_mtime = 0.0
        while not self.stop.is_set():
            now = time.time()
            try:
                if now >= next_health or self.health_now.is_set():
                    self.health_now.clear()
                    next_health = now + self.health_interval()
                    table = self.part_table()
                    ports = {p["port"] for p in table.values()} | {GAMESTATE_PORT, HOTKEYS_PORT}
                    self.q.put(("health", {port: self.services.health(port) for port in ports}, self.services.game_pid()))
                if now >= next_actions:
                    next_actions = now + 10.0
                    self.fetch_actions()
                want_state = self.visible or any(w.enabled and w.source == "state" for w in self.watches.items)
                if want_state and now >= next_state:
                    next_state = now + self.setting("LiveView", "RefreshMs") / 1000.0
                    st, err = self.services.state()
                    self.q.put(("state", st, err))
                if self.watches.items and now >= next_watch:
                    next_watch = now + self.setting("Watches", "IntervalMs") / 1000.0
                    mem = None
                    if any(w.enabled and w.source == "memory" for w in self.watches.items) and self.setting("Debug", "AllowMemoryReads"):
                        mem = self.services.memory()
                    changed = self.watches.update(self.state, mem)
                    self.q.put(("watches", changed))
                if self.setting("General", "AutoRestartChangedParts") and now >= next_mtime:
                    next_mtime = now + 2.0
                    self.auto_restart()
            except Exception as exc:        # noqa: BLE001  the worker must never die
                self.log.write("worker: %s: %s" % (type(exc).__name__, exc))
            self.health_now.wait(0.1 if self.visible else HIDDEN_LOOK_S)

    def auto_restart(self):
        rows = mods.part_rows(self.paths, self.health, self.part_table())
        now = mods.changed_scripts(rows, self.mtimes)
        for name, m in now.items():
            if name in self.mtimes and m > self.mtimes[name] and name != "modloaderui":
                mods.ask(self.paths, "restart", name)
                self.log.write("%s changed on disk, restart asked" % name)
        self.mtimes = now

    def key_watcher(self):
        """The fallback key while AOT3 Hotkeys is not running: [GUI] ToggleKey, only while the game is in front. This window has its own (bind_toggle)."""
        # This is not the Tk thread: it never calls Tk (a Tk call from here waits for the Tk loop, 25 times a second). The window's
        # handle comes from drain, and whether the foreground window is the game is asked once per foreground window, not every look.
        was = False
        seen_fg, seen_ok = None, False
        while not self.stop.is_set():
            self.stop.wait(HIDDEN_LOOK_S if self.hotkeys_up else 0.04)
            if self.hotkeys_up:
                was = False
                continue
            b = keys.parse_binding(self.setting("GUI", "ToggleKey"))
            fg = win.foreground()
            if fg != seen_fg:
                seen_fg, seen_ok = fg, bool(fg) and fg != self._hwnd_seen and win.is_game_window(fg, self.target_title)
                was = True
            # A key held when the front window changes is an old press: the window hides itself with it in 1 to 9 ms, between two looks.
            down = bool(b) and win.binding_down(b)
            if down and not was and seen_ok:
                self.q.put(("key", "toggle"))
            was = down

    # ------------------------------------------------------------------ run
    def run(self, show=False):
        threading.Thread(target=self.worker, daemon=True, name="worker").start()
        threading.Thread(target=self.waker, daemon=True, name="waker").start()
        if not self.test:
            threading.Thread(target=self.key_watcher, daemon=True, name="keys").start()
        if show:
            self.root.after(300, lambda: self.show(True))
        elif self.open_now or (self.setting("GUI", "OpenAtStart") and not self.test):
            self.root.after(300 if self.open_now else 1500, self.open_at_start)
        if self.setting("CrashDump", "KeepDumps"):
            gone = dmp.prune_crashdumps(self.paths.crashdumps, self.setting("CrashDump", "KeepDumps"))
            if gone:
                self.log.write("deleted old crash dumps: %s" % ", ".join(gone))
        self.log.write("Mod Loader window %s up, game folder %s" % (VERSION, self.paths.game or "not found"))
        if not self.test:
            self.root.after(5000, self.tidy_at_start)
        atexit.register(self.exit_hook)
        try:
            self.root.mainloop()
        finally:
            self.main_done = True
            self.stop.set()
            self.finish(cached=False)

    def tidy_at_start(self):
        """Once per window start: a mod that was copied into the game folder with its zip's own folder around it (so nothing loads it)
        is moved into place. Files are only moved, never overwritten or deleted, and the move is written to aot3mods\\modloader\\tidy.json
        (python othermods.py --undo puts it back). The mod loads from the next game start, so one line says so."""
        if not self.paths.game or othermods is None:
            return
        try:
            result = othermods.tidy(self.paths.game)
        except Exception as exc:                # noqa: BLE001, a help that must never break the window
            self.log.write("tidy failed: %s" % exc)
            return
        for ln in result["lines"]:
            self.log.write(ln)
        if result["moved"]:
            count = len([f for f in result["folders"] if f["moves"]])
            self.toast(tr("Mod Loader moved the files of %d folders into place. They load from the next game start.") % count,
                       bad=bool(result["error"]))

    def finish(self, cached):
        """Save the window's state and close what it holds, once. cached=True is for the exit hook, which can run on another thread
        than Tk's (the quit wrapper ends the part by itself when the Tk loop did not leave in time) and so never asks Tk."""
        if self._saved:
            return
        self._saved = True
        self.save_ui_state(cached=cached)
        self.save_watches()
        try:
            self.services.close_memory()
        except Exception:                   # noqa: BLE001
            pass
        self.log.write("Mod Loader window ended")

    def exit_hook(self):
        if not self.main_done:
            self.log.write("the Tk loop did not leave within %.1f s of the quit request, the quit wrapper ended the window" % HARD_QUIT_S)
        self.stop.set()
        self.finish(cached=True)


# ====================================================================== the HTTP control server
def make_server(app, port):
    class Handler(BaseHTTPRequestHandler):
        def _ok_origin(self):
            host = (self.headers.get("Host") or "").lower()
            return not self.headers.get("Origin") and host in ("127.0.0.1:%d" % port, "localhost:%d" % port)

        def _send(self, code, doc):
            body = json.dumps(doc).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self._ok_origin():
                return self._send(403, {"ok": False, "error": "refused"})
            if self.path == "/health":
                return self._send(200, {"ok": True, "service": "modloader-ui", "version": VERSION, "visible": app.visible})
            self._send(404, {"ok": False, "error": "unknown path"})

        def do_POST(self):
            if not self._ok_origin():
                return self._send(403, {"ok": False, "error": "refused"})
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                self.rfile.read(min(n, 65536))
            names = {"/key/toggle": "toggle", "/key/restart_all": "restart_all", "/key/dump_units": "dump_units",
                     "/show": "show", "/hide": "hide"}
            if self.path in names:
                app.q.put(("key", names[self.path]))
                app.key_there.set()
                return self._send(200, {"ok": True})
            self._send(404, {"ok": False, "error": "unknown path"})

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    return srv


# ====================================================================== screenshots (off screen, never on a monitor)
# The file that says the invisible picture screen is switched off. Empty for a player, the developers' extension fills it.
VD_OFF = ""


def shot_screen(name="DISPLAY9"):
    """(left, top) of the invisible screen the pictures are drawn on, or None. Windows paints nothing that is off every
    screen, so the window must sit on a real one: DISPLAY9, which nobody sees. Never while it is switched off."""
    if VD_OFF and os.path.exists(VD_OFF):
        return None
    m = win.monitors().get(name)
    return (m[0], m[1]) if m else None


def shoot(app, out, size=(1600, 900), screen=None, only=None):
    """Draw every tab of a demo window and save one PNG per tab. The window is shown with Windows' SW_SHOWNOACTIVATE only (never Tk's
    deiconify or wm attributes, which take the focus), sits at the bottom of the z-order so it covers nothing, and has no taskbar
    button. screen is the (left, top) of the invisible screen DISPLAY9. Without it the window is a ghost on the primary screen (see
    win.ghost): nearly transparent, clicks go through it, never activated, and gone again when the pictures are done. only is a set
    of picture names to draw (None draws them all)."""
    r = app.root
    before = win.foreground()
    if screen:
        left, top = screen
    else:
        work = win.primary_work_area() or (0, 0, 1920, 1080)
        left, top = work[0], work[1]
    r.geometry("%dx%d+%d+%d" % (size[0], size[1], left + 40, top + 40))
    r.update_idletasks()
    hwnd = app.hwnd()
    win.tool_window(hwnd, True)
    if not screen:
        win.ghost(hwnd)
    win.title_bar_colors(hwnd, app.th.name == "dark", app.th.c["side"], app.th.c["ink"])
    win.to_bottom(hwnd)
    win.show_no_activate(hwnd)
    win.to_bottom(hwnd)
    app.visible = True
    threading.Thread(target=app.worker, daemon=True).start()
    os.makedirs(out, exist_ok=True)
    plan = [("overview", "Overview", None), ("mods", "Mods", "mods"), ("mods-open", "Mods", "mods-open"),
            ("mods-plugins", "Mods", "mods-plugins"), ("mods-others", "Mods", "mods-others"), ("log", "Log", None),
            ("settings", "Settings", None), ("keys", "Keys", None), ("gamedata", "Game data", "live"), ("watches", "Watches", None),
            ("export", "Export", None), ("howto", "Overview", "howto")]
    written = []
    step = {"now": "start"}

    def settle(ms):
        end = time.time() + ms / 1000.0
        while time.time() < end:
            r.update()
            if win.foreground() == hwnd:
                raise RuntimeError("the picture window became the foreground window (%s), stopped at once" % step["now"])
            time.sleep(0.02)

    settle(2500)
    for i, (name, title, prep) in enumerate(plan):
        if only and name not in only:
            continue
        step["now"] = title
        app.hide_howto()
        app.show_page(title)
        if prep in ("mods", "mods-open", "mods-plugins", "mods-others"):
            p = app.pages["Mods"]
            p.open.clear()
            if prep == "mods-open":
                p.open.add("m:aot3-ai-companions")
            if prep == "mods-plugins":
                p.open.add("p:plugins\\camera_tweaks.dll")
            p.render()
            settle(300)
            if prep in ("mods-plugins", "mods-others"):
                p.jump("Plugins" if prep == "mods-plugins" else "Other mods")
            else:
                p.sf.canvas.yview_moveto(0.0)
        if prep == "live":
            p = app.pages["Game data"]
            settle(800)
            target = next((path for path, n in p.nodes.items() if n.unit and "[unit=" in path and isinstance(n.value, dict) and
                           n.value.get("name") == "Mikasa"), None)
            if target:
                p.open_paths.add(target)
                p.render()
                if p.tree.exists(target + ".dist_m"):
                    p.tree.selection_set(target + ".dist_m")
                    p.tree.see(target + ".dist_m")
        if prep == "howto":
            app.show_howto()
        settle(1200)
        img = win.capture(hwnd)
        path = os.path.join(out, "%02d_%s.png" % (i + 1, name))
        img.save(path)
        written.append(path)
    win.user32.ShowWindow(hwnd, 0)
    if win.foreground() != before:
        print("note: the foreground window changed while the pictures were drawn, not to the picture window")
    return written


# ====================================================================== main
OPTIONS = {}            # start options the developers' extension sets (empty in a download)
SCALING_HOOK = None     # set by the developers' extension, see App.__init__


def load_extension(argv):
    """An optional module with this file's name plus an underscore and dev sits beside it in the developers' tree only (no download
    holds it). It is imported when the file exists and takes its own switches out of argv. Without the file nothing happens."""
    base = os.path.splitext(os.path.abspath(__file__))[0]
    if not os.path.isfile(base + "_dev.py"):
        return None
    import importlib
    return importlib.import_module(os.path.basename(base) + "_dev").install(sys.modules[__name__], argv)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    load_extension(argv)
    ap = argparse.ArgumentParser(description="The Mod Loader window for Attack on Titan 3.")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--target-title", default="AOT3")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--open-now", action="store_true", help="show the window the way OpenAtStart does, at once (for tests)")
    ap.add_argument("--demo")
    ap.add_argument("--shots")
    ap.add_argument("--game-dir")
    ap.add_argument("--mods-dir")
    ap.add_argument("--home")
    ap.add_argument("--theme")
    ap.add_argument("--anywhere", action="store_true", help="with --shots: draw as a nearly invisible, click through window on the primary screen when DISPLAY9 is not there")
    ap.add_argument("--dpi", type=float, help="with --shots: draw at this Windows scaling, 1.5 is 150 percent")
    ap.add_argument("--size", help="with --shots: the window size in pixels, such as 1600x900")
    ap.add_argument("--only", help="with --shots: comma separated picture names")
    a = ap.parse_args(argv)
    win.dpi_aware()
    paths = Paths(game=a.game_dir, mods=a.mods_dir, home=a.home)
    for stream in ("stdout", "stderr"):                 # pythonw has no console streams
        if getattr(sys, stream) is None:
            setattr(sys, stream, open(os.devnull, "w"))
    services = DemoServices(paths, a.demo) if a.demo else LiveServices(paths)
    if a.shots:
        screen = shot_screen()
        if not screen and not a.anywhere:
            print("no invisible screen (DISPLAY9 is off or missing), no pictures drawn (--anywhere draws a nearly invisible window instead)")
            return 3
        app = App(paths, services, test=True, offscreen=True, overrides={("GUI", "Theme"): a.theme} if a.theme else None, dpi=a.dpi)
        size = tuple(int(v) for v in a.size.lower().split("x")) if a.size else (1600, 900)
        for p in shoot(app, a.shots, size=size, screen=screen, only=set(a.only.split(",")) if a.only else None):
            print(p)
        app.stop.set()
        app.root.destroy()
        return 0
    probe = socket.socket()
    try:
        probe.bind(("127.0.0.1", a.port))
    except OSError:
        print("the Mod Loader window is already running on port %d" % a.port)
        return 0
    finally:
        probe.close()
    app = App(paths, services, test=bool(OPTIONS.get("test")), target_title=a.target_title, port=a.port)
    app.open_now = a.open_now
    srv = make_server(app, a.port)
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.05), daemon=True, name="http").start()
    try:
        app.run(show=a.show)
    finally:
        srv.shutdown()
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
