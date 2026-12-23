"""DEV ONLY. A fake controller for AOT3 Hotkeys, so the controller path can be tested with no pad and no driver.

Never ships: this file is not in release.json "include", and aot3_hotkeys_dev.py (also never shipped) only imports it when the
service was started with --dev or AOT3_DEV=1. Without the file, the readers stay real and /dev/pad answers 404.

POST /dev/pad {"buttons": ["Back", "X"], "ms": 300, "focus": "game"}   (needs the session token like every POST)
  buttons  one to four buttons, any spelling the hotkeys page accepts (BACK, back, View, LB, L1, DpadUp ...)
  ms       how long they are held, 20 to 10000, default 300
  focus    which window the engine is told is in front while the buttons are held:
             "game" (default) or "overlay": the focus gate is open, so the dispatch path runs although no game is
                              in front. The keyboard is read as "nothing held" meanwhile, and a real pad is ignored,
                              so only the fake buttons count.
             "real"           nothing is faked about the window: the buttons only count while a real window of ours is in
                              front (this is how to test the gate itself).
It answers when the buttons are released and the events are sent: {"ok", "buttons", "ms", "fired", "reads", "delivered", "delivery"}.
fired lists the actions the engine saw go down (mod/action). delivery says what each of those mods answered (ok false and a
message when the mod is not running). delivered only says the send queue is empty. A warning says when the engine never read the pad (no controller
binding exists, or with focus "real" no window of ours was in front).

The engine treats buttons that are already down when it first looks as held from before, which never fire. So the fake
state is held back until the engine has read the pad twice with nothing pressed, and kept for two more reads after the
release so a hold action sends its up event with the right time.
"""
import threading
import time

from hotkey_keys import PAD_ORDER

MIN_MS, MAX_MS, DEFAULT_MS = 20, 10000, 300
LEAD_TIMEOUT_S = 1.5


class DevBusy(Exception):
    pass


class DevPad:
    """Stands in for the XInputReader. buttons() is the fake state, plus a real pad when no test is running."""

    def __init__(self, real):
        self.real = real
        self.held = frozenset()
        self.forced = None          # None, "game" or "overlay"
        self.reads = 0
        self.cond = threading.Condition()
        self.running = threading.Lock()

    def buttons(self):
        with self.cond:
            self.reads += 1
            held, forced = self.held, self.forced
            self.cond.notify_all()
        if forced is not None:
            return held
        return frozenset(self.real.buttons()) | held

    def status(self):
        if hasattr(self.real, "status"):
            return self.real.status()
        return {"available": True, "connected": 0, "library": "fake", "message": ""}

    def _wait_reads(self, n, timeout):
        """True when the engine read the pad n more times within timeout seconds."""
        with self.cond:
            target = self.reads + n
            end = time.monotonic() + timeout
            while self.reads < target:
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self.cond.wait(left)
        return True

    def press(self, buttons, seconds, focus, engine, dispatcher, clock=time.monotonic, sleep=time.sleep):
        if not self.running.acquire(blocking=False):
            raise DevBusy("A fake button press is already running.")
        fired = set()
        try:
            with self.cond:
                self.forced = None if focus == "real" else focus
                self.held = frozenset()
            lead = self._wait_reads(2, LEAD_TIMEOUT_S)
            with self.cond:
                self.held = frozenset(buttons)
            end = clock() + seconds
            while True:
                fired.update("%s/%s" % key for key in engine.held_actions())
                left = end - clock()
                if left <= 0:
                    break
                sleep(min(0.01, left))
            with self.cond:
                self.held = frozenset()
            self._wait_reads(2, LEAD_TIMEOUT_S)
            reads = self.reads
        finally:
            with self.cond:
                self.held = frozenset()
                self.forced = None
            self.running.release()
        out = {"ok": True, "buttons": [b for b in PAD_ORDER if b in buttons], "ms": int(round(seconds * 1000)),
               "fired": sorted(fired), "reads": reads, "delivered": dispatcher.wait_idle(3.0)}
        out["delivery"] = {"%s/%s" % k: {"ok": v.get("ok"), "message": v.get("message")}
                           for k, v in dispatcher.last.items() if "%s/%s" % k in fired}      # what each mod answered
        if not lead:
            out["warning"] = ("The engine did not read the pad: no controller binding exists, or (with focus \"real\") none of "
                              "our windows was in front.")
        return out


class DevKeys:
    """The keyboard reader while a fake press runs: nothing is held, so a real key never mixes into the test."""

    def __init__(self, real, pad):
        self.real, self.pad = real, pad

    def is_down(self, vk):
        return False if self.pad.forced is not None else self.real.is_down(vk)


class DevFocus:
    """The focus reader while a fake press runs: the window the test asked for is in front."""

    def __init__(self, real, pad):
        self.real, self.pad = real, pad

    def state(self):
        forced = self.pad.forced
        return forced if forced is not None else self.real.state()


def wrap(keys, pad, focus):
    """(keys, pad, focus) readers for App when the dev test control is on, and the DevPad that drives them."""
    dev = DevPad(pad)
    return DevKeys(keys, dev), dev, DevFocus(focus, dev), dev
