"""Talk pause: freeze the game world while the player talks to a character, through the game's own pause menu.

Why the pause menu (analysis\\pause-research.md): the game has no time scale or pause flag that a mod can set. Pausing is a
game state (CGameStatePause, id 0x24) that the state machine pushes when Esc is pressed, and the world update simply does not
run under it. Writing game memory would mean building a state object by hand. Pressing Esc through the hook's input block is
the game's own, fully supported path, and its worst case is harmless: if anything here dies, the game sits in its normal
pause menu and the player closes it with Esc.

How a pause runs:
  pause(owner)   only on a known exe build, with AOT3 Hook loaded, while the game's state stack says gameplay. Taps Esc
                 through the hook, then reads the state stack until the pause menu shows (OPEN_WAIT_S). While paused the hook's key
                 block hides the player's Esc, Enter, Up and Down from the game, so the menu cannot be moved or closed by
                 accident while a talk is open (keys put in by tools are never hidden).
  beat(owner)    the talk service renews its lease about twice a second.
  resume(why)    reads the state stack. The top level pause menu: taps Esc (Back) and checks it closed. No pause menu (the player
                 closed it): nothing is pressed. Another page (the player opened Options with the mouse): nothing is pressed,
                 the answer says so.
  tick()         every TICK_S: keeps the key block fresh, and resumes when the lease ran out (LEASE_S without a beat, the
                 talk service died) or the pause is older than MAX_S.

Menu free method (9 Dec 2026, analysis\\freeze-counters-aot3.md): the AOT3 AI plugin (aot3_ai.dll) can set bit 1 of the game's
frame stop mask, which makes the game time step 0 with no menu on screen. When TalkPause gets a freeze adapter (FreezePause) it
tries that first and falls back to the pause menu when the plugin is missing, the build is unknown or the freeze does not take.
The freeze needs no Esc and no key block. Its heartbeat is renewed every tick, and the plugin releases the game by itself within
about a second when the heartbeat stops. PREFER_FREEZE says whether Game State passes the adapter by default: it is True since
live round L12 (9 Dec 2026), which ran real talks on the Trost wall with it: the world stood still for the whole talk, the pause
menu never showed, the mask cleared with the end of the talk, a second talk worked and a killed Game State was released in under a
second. AOT3_FREEZE_PAUSE=0 turns it off again (the pause menu is then used), =1 forces it on. Lips: the game's lip clips run on
the world clock. Since AOT3 AI plugin v2 the plugin moves our own lip clip by real time while its freeze holds the world, so mouths
move during a frozen talk (live round L13). The pause menu fallback stops the facial update itself: mouths stand still there.

Everything that touches the game comes in as functions, so the tests drive it with fakes.
"""
import mmap
import struct
import threading
import time

LEASE_S = 2.0          # no beat for this long: resume (the watchdog)
MAX_S = 180.0          # a talk pause never lasts longer than this
OPEN_WAIT_S = 2.5      # the pause menu must show this soon after the Esc
CLOSE_WAIT_S = 2.5     # ... and be gone this soon after the Esc of a resume
LOOK_EVERY_S = 0.3
TICK_S = 0.25
SCREEN_FRESH_S = 3.0   # the gameplay reading that allows a pause must be this new
PREFER_FREEZE = True   # pass the menu free freeze by default (live proof: round L12, 9 Dec 2026)
FREEZE_ON_WAIT_S = 1.0 # the plugin must report the freeze this soon
ESC = 0x01
BLOCK_KEYS = (0x01, 0x1C, 0x9C, 0xC8, 0xD0)     # Esc, Enter, numpad Enter, Up, Down (the AOT3 Overlay hides the same five)
INJECT_NAME = "Local\\AOT3KeyInject"
KEYBLOCK_NAME = "Local\\AOT3Hook_KeyBlock"
KEYBLOCK_SIZE = 288


def freeze_wanted(env_value=None, prefer=None):
    """True when Game State should pass the menu free freeze: the environment value AOT3_FREEZE_PAUSE wins ("1" on, "0" off),
    otherwise PREFER_FREEZE. env_value is the variable's text or None."""
    if env_value == "1":
        return True
    if env_value == "0":
        return False
    return PREFER_FREEZE if prefer is None else prefer


class TalkPause:
    def __init__(self, tap, look, keyblock, ready, screen_now, clock=time.time, sleep=time.sleep, log=lambda m: None, freeze=None,
                 freeze_ok=None, menu_ok=None):
        """tap(): one Esc tap through the hook, True when it went in. look(): 'pause' or 'other' from the game's state stack (memory).
        keyblock(on): hide (True) or stop hiding (False) the five keys, called again every tick to keep it fresh.
        ready(): (True, "") when a pause may be tried at all (known build, hook loaded), else (False, reason).
        screen_now(): (screen kind, age in seconds) of Game State's last reading.
        freeze: optional FreezePause style adapter, try_on() -> (ok, reason), beat(), off(). Tried before the pause menu.
        freeze_ok(), menu_ok(): optional, each (True, "") or (False, reason): whether the exe allows that method. A patched
        AOT3.exe may differ at the spots one method needs (exeguard.py), then only that method is skipped."""
        self.tap, self.look, self.keyblock, self.ready, self.screen_now = tap, look, keyblock, ready, screen_now
        self.freeze_ok, self.menu_ok = freeze_ok, menu_ok
        self.clock, self.sleep, self.log = clock, sleep, log
        self.lock = threading.RLock()
        self.freeze = freeze
        self.method = None           # "freeze" or "menu" while paused
        self.paused = False
        self.busy = False            # a pause or resume is under way (the screen shows the menu coming or going)
        self.owner = None
        self.since = 0.0
        self.last_beat = 0.0
        self.last = {"event": None, "reason": None, "at": None}
        self.counts = {"paused": 0, "refused": 0, "resumed": 0, "watchdog": 0, "time_cap": 0, "left_open": 0, "already_closed": 0,
                       "freeze": 0, "freeze_fallback": 0}

    def _note(self, event, reason=None):
        self.last = {"event": event, "reason": reason, "at": round(self.clock(), 1)}
        self.log("talk pause %s%s" % (event, ": " + reason if reason else ""))

    def _refuse(self, reason):
        self.counts["refused"] += 1
        self._note("refused", reason)
        return {"ok": False, "paused": False, "reason": reason}

    def _look(self):
        """look(), or 'error' when the state stack could not be read."""
        try:
            return self.look()
        except Exception as exc:
            self.log("talk pause look failed: %s" % exc)
            return "error"

    def _wait_for(self, want, seconds):
        end = self.clock() + seconds
        while True:
            kind = self._look()
            if kind == want:
                return True
            if self.clock() >= end:
                return False
            self.sleep(LOOK_EVERY_S)

    def pause(self, owner="talk"):
        with self.lock:
            self.busy = True
            try:
                return self._pause(owner)
            finally:
                self.busy = False

    def _pause(self, owner):
        now = self.clock()
        if self.paused:
            self.last_beat = now
            return {"ok": True, "paused": True, "already": True}
        ok, why = self.ready()
        if not ok:
            return self._refuse(why)
        kind, age = self.screen_now()
        if kind != "gameplay" or age is None or age > SCREEN_FRESH_S:
            return self._refuse("not in gameplay (screen %s)" % (kind or "unknown"))
        if self.freeze is not None:
            ok, why = self.freeze_ok() if self.freeze_ok else (True, "")
            if ok:
                ok, why = self.freeze.try_on()
            if ok:
                self.paused, self.owner, self.method = True, owner, "freeze"
                self.since = self.last_beat = self.clock()
                self.counts["paused"] += 1
                self.counts["freeze"] += 1
                self._note("on", owner + ", no menu")
                return {"ok": True, "paused": True, "method": "freeze"}
            self.counts["freeze_fallback"] += 1
            self.log("talk pause: no menu free freeze (%s), using the pause menu" % why)
        if self.menu_ok:
            ok, why = self.menu_ok()
            if not ok:
                return self._refuse(why)
        first = self._look()
        if first == "error":
            return self._refuse("the screen could not be read")
        if first == "pause":
            return self._refuse("the pause menu is already open")
        self.keyblock(True)
        if not self.tap():
            self.keyblock(False)
            return self._refuse("AOT3 Hook input block not there")
        if not self._wait_for("pause", OPEN_WAIT_S):
            self.keyblock(False)
            return self._refuse("the pause menu did not open")
        self.paused, self.owner, self.method = True, owner, "menu"
        self.since = self.last_beat = self.clock()
        self.counts["paused"] += 1
        self._note("on", owner)
        return {"ok": True, "paused": True, "method": "menu"}

    def beat(self, owner="talk"):
        with self.lock:
            if self.paused:
                self.last_beat = self.clock()
            return {"ok": True, "paused": self.paused}

    def resume(self, why="talk ended"):
        with self.lock:
            self.busy = True
            try:
                return self._resume(why)
            finally:
                self.busy = False

    def _resume(self, why):
        if not self.paused:
            return {"ok": True, "paused": False, "was_paused": False}
        self.paused = False
        if self.method == "freeze":
            self.method = None
            self.freeze.off()
            self.counts["resumed"] += 1
            self._note("off", why + ", no menu")
            return {"ok": True, "paused": False, "was_paused": True, "why": why, "method": "freeze"}
        self.method = None
        kind = self._look()
        end = self.clock() + CLOSE_WAIT_S
        while kind == "error" and self.clock() < end:
            self.sleep(LOOK_EVERY_S)
            kind = self._look()
        out = {"ok": True, "paused": False, "was_paused": True, "why": why}
        if kind == "error":
            out.update(ok=False, reason="the screen could not be read, nothing pressed")
        elif kind == "pause":
            self.tap()
            if not self._wait_for("other", CLOSE_WAIT_S):
                out.update(ok=False, reason="the pause menu did not close")
        else:
            # The menu is not at its top level: either the player closed it already, or opened a page of it. Pressing Esc
            # now could open the pause menu again or leave a page half way, so nothing is pressed.
            self.counts["already_closed"] += 1
            out["note"] = "no pause menu on screen, nothing pressed"
        self.keyblock(False)
        self.counts["resumed"] += 1
        self._note("off", why + ("" if out["ok"] else ", " + out["reason"]))
        return out

    def tick(self):
        """Call every TICK_S. Keeps the key block fresh and runs the watchdog and the time cap."""
        with self.lock:
            if not self.paused:
                return None
            now = self.clock()
            if now - self.last_beat > LEASE_S:
                self.counts["watchdog"] += 1
                return self.resume("watchdog: no beat for %.1f s" % (now - self.last_beat))
            if now - self.since > MAX_S:
                self.counts["time_cap"] += 1
                return self.resume("time cap %d s" % MAX_S)
            if self.method == "freeze":
                self.freeze.beat()
            else:
                self.keyblock(True)
            return None

    def holds_screen(self):
        """True while Game State should keep its last gameplay reading: paused, or a pause or resume under way."""
        return self.paused or self.busy

    def game_gone(self):
        """The game process ended or changed: forget the pause without pressing anything."""
        with self.lock:
            if self.paused:
                self.paused = False
                if self.method == "freeze":
                    self.freeze.off()
                else:
                    self.keyblock(False)
                self.method = None
                self._note("off", "game ended")

    def status(self):
        with self.lock:
            now = self.clock()
            return {"paused": self.paused, "owner": self.owner if self.paused else None,
                    "method": self.method if self.paused else None, "freeze_available": self.freeze is not None,
                    "seconds": round(now - self.since, 1) if self.paused else None,
                    "last": dict(self.last), "counts": dict(self.counts), "lease_s": LEASE_S, "max_s": MAX_S}


# ---------------- the real game side ----------------
def mapping_exists(name):
    """True when a named file mapping exists. Opens it read only, never creates it (Python's mmap would create it)."""
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenFileMappingW.restype = ctypes.c_void_p
    h = k32.OpenFileMappingW(0x0004, False, name)    # FILE_MAP_READ
    if not h:
        return False
    k32.CloseHandle(ctypes.c_void_p(h))
    return True


class HookInput:
    """Esc taps through the hook's input block and the key block, as AOT3 Hook README describes them."""

    def __init__(self, sleep=time.sleep):
        self.sleep = sleep
        self._inj = None
        self._kb = None

    def hook_loaded(self):
        return mapping_exists(INJECT_NAME) and mapping_exists(KEYBLOCK_NAME)

    def tap_esc(self):
        if not mapping_exists(INJECT_NAME):
            return False
        if self._inj is None:
            self._inj = mmap.mmap(-1, 512, tagname=INJECT_NAME)
        self._inj[ESC] = 1
        self.sleep(0.12)
        self._inj[ESC] = 0
        return True

    def keyblock(self, on):
        if self._kb is None:
            if not mapping_exists(KEYBLOCK_NAME):
                return
            self._kb = mmap.mmap(-1, KEYBLOCK_SIZE, tagname=KEYBLOCK_NAME)
        m = self._kb
        if on:
            for k in BLOCK_KEYS:
                m[k] = 1
            struct.pack_into("<i", m, 264, 1)
            struct.pack_into("<q", m, 256, int(time.time() * 1000))
        else:
            # Only clear a block that is ours (the same five keys). Another tool's block (the Overlay's prompt) renews itself.
            mask = bytes(m[0:256])
            if all(mask[i] == (1 if i in BLOCK_KEYS else 0) for i in range(256)):
                struct.pack_into("<q", m, 256, 0)
                m[0:256] = bytes(256)


FREEZE_NAME = "Local\\AOT3AI_Freeze"
FREEZE_SIZE = 64


class FreezeBlock:
    """The menu free pause of the AOT3 AI plugin (aot3_ai.dll): ask for bit 1 of the game's stop mask through the named mapping
    "Local\\AOT3AI_Freeze" (layout in mods\\aot3-ai-plugin\\src\\freezectl.h). The plugin holds the freeze only while the heartbeat
    is at most 750 ms old, so a Game State that dies releases the game within about a second."""

    def __init__(self, name=FREEZE_NAME, clock=time.time):
        self.name, self.clock = name, clock
        self.buf = None
        self.available = False
        try:
            self.buf = mmap.mmap(-1, FREEZE_SIZE, tagname=name)
            self.available = True
        except OSError:
            pass

    def want(self, on):
        if not self.buf:
            return False
        struct.pack_into("<i", self.buf, 8, 1)
        struct.pack_into("<i", self.buf, 12, 1 if on else 0)
        struct.pack_into("<q", self.buf, 0, int(self.clock() * 1000) if on else 0)
        return True

    def beat(self):
        if self.buf and struct.unpack_from("<i", self.buf, 12)[0]:
            struct.pack_into("<q", self.buf, 0, int(self.clock() * 1000))

    def read(self):
        """The plugin's side: state (0 idle, 1 frozen, -1 unknown build, -2 no game root), freezes, service age in ms, mask."""
        if not self.buf:
            return None
        state, freezes, service, mask, repairs = struct.unpack_from("<iiqIi", self.buf, 16)
        now = int(self.clock() * 1000)
        return {"state": state, "freezes": freezes, "service_age_ms": now - service if service else None, "mask": mask,
                "repairs": repairs}

    def close(self):
        if self.buf:
            self.buf.close()
            self.buf = None


class FreezePause:
    """The adapter TalkPause uses for the menu free freeze of the AOT3 AI plugin."""

    def __init__(self, block=None, clock=time.time, sleep=time.sleep, exists=None):
        self.clock, self.sleep = clock, sleep
        self.exists = exists or (lambda: mapping_exists(FREEZE_NAME))
        self.block = block

    def try_on(self):
        if self.block is None:
            if not self.exists():
                return False, "the AOT3 AI plugin pause block is not there"
            self.block = FreezeBlock(clock=self.clock)
        if not self.block.available:
            return False, "the pause block could not be opened"
        self.block.want(True)
        end = self.clock() + FREEZE_ON_WAIT_S
        while True:
            st = self.block.read() or {}
            if st.get("state") == 1:
                return True, ""
            if st.get("state") == -1 or self.clock() >= end:
                self.block.want(False)
                why = {-1: "the AOT3 AI plugin does not accept this exe: another game build, or a patch spot the freeze needs "
                           "differs (see aot3_ai.log)",
                       -2: "no game root"}.get(st.get("state"), "the plugin did not answer")
                return False, why
            self.block.beat()
            self.sleep(0.05)

    def beat(self):
        if self.block is not None:
            self.block.beat()

    def off(self):
        if self.block is not None:
            self.block.want(False)
