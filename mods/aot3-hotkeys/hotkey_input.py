"""AOT3 Hotkeys: the Windows side. Reading only, nothing here sends or blocks a key.

  KeyboardReader  GetAsyncKeyState, one call per key asked for
  XInputReader    XInputGetState on the four pad slots (xinput1_4.dll, else xinput9_1_0.dll)
  FocusReader     which of our windows is in front: the game, the overlay or the hotkeys page

The engine only uses the small interfaces (is_down, buttons, state), so tests give it fakes.
"""
import ctypes
import ctypes.wintypes as wt
import os
import time

from hotkey_keys import PAD_BITS

TRIGGER_THRESHOLD = 30  # XINPUT_GAMEPAD_TRIGGER_THRESHOLD, of 255


class KeyboardReader:
    def __init__(self):
        self.user32 = ctypes.WinDLL("user32")
        self.user32.GetAsyncKeyState.restype = ctypes.c_short
        self.user32.GetAsyncKeyState.argtypes = [ctypes.c_int]

    def is_down(self, vk):
        return bool(self.user32.GetAsyncKeyState(vk) & 0x8000)


class _Gamepad(ctypes.Structure):
    _fields_ = [("wButtons", wt.WORD), ("bLeftTrigger", ctypes.c_ubyte), ("bRightTrigger", ctypes.c_ubyte),
                ("sThumbLX", ctypes.c_short), ("sThumbLY", ctypes.c_short), ("sThumbRX", ctypes.c_short), ("sThumbRY", ctypes.c_short)]


class _State(ctypes.Structure):
    _fields_ = [("dwPacketNumber", wt.DWORD), ("Gamepad", _Gamepad)]


class XInputReader:
    """buttons() is the set of button names held on any connected pad. When XInput cannot be loaded, available is
    False and buttons() is always empty: the keyboard keeps working and the page says there is no controller support."""

    def __init__(self, dll_names=("xinput1_4", "xinput9_1_0"), rescan_s=2.0, clock=time.monotonic):
        self.dll, self.dll_name, self.error = None, None, None
        self.clock, self.rescan_s = clock, rescan_s
        self.slots = [0, 1, 2, 3]
        self.connected = set()
        self._next_scan = 0.0
        for name in dll_names:
            try:
                dll = ctypes.WinDLL(name)
                fn = dll.XInputGetState
                fn.argtypes = [wt.DWORD, ctypes.POINTER(_State)]
                fn.restype = wt.DWORD
                self.dll, self.dll_name = dll, name
                break
            except (OSError, AttributeError) as exc:
                self.error = "%s: %s" % (name, exc)
        if self.dll is None:
            self.error = self.error or "no XInput library"

    @property
    def available(self):
        return self.dll is not None

    def buttons(self):
        if self.dll is None:
            return frozenset()
        now = self.clock()
        scan = now >= self._next_scan
        if scan:
            self._next_scan = now + self.rescan_s
        held = set()
        for slot in self.slots:
            # a slot with no pad is only asked again every rescan_s, XInput is slow to say "not connected"
            if slot not in self.connected and not scan:
                continue
            st = _State()
            try:
                rc = self.dll.XInputGetState(slot, ctypes.byref(st))
            except OSError:
                self.dll, self.error = None, "XInput failed while reading"
                return frozenset()
            if rc != 0:
                self.connected.discard(slot)
                continue
            self.connected.add(slot)
            g = st.Gamepad
            for name, bit in PAD_BITS.items():
                if g.wButtons & bit:
                    held.add(name)
            if g.bLeftTrigger > TRIGGER_THRESHOLD:
                held.add("LT")
            if g.bRightTrigger > TRIGGER_THRESHOLD:
                held.add("RT")
        return frozenset(held)

    def status(self):
        if not self.available:
            return {"available": False, "connected": 0, "library": None,
                    "message": "Controller buttons cannot be read here (%s). Keyboard hotkeys still work." % (self.error or "no XInput")}
        n = len(self.connected)
        return {"available": True, "connected": n, "library": self.dll_name,
                "message": ("%d controller%s connected." % (n, "" if n == 1 else "s")) if n else
                           "No controller found. Connect one in XInput mode (see the note about Steam Input)."}


class FocusReader:
    """state() is "game" while the game window is in front, "overlay" for our overlay, "page" for the hotkeys page
    in a browser, else None. The game window is the one titled game_title that belongs to game_exe. When Windows
    will not tell which program owns the window, the title alone is trusted. A title that only begins with game_title (Titan Shift
    adds text to it) counts when the window is known to belong to game_exe."""

    def __init__(self, game_title="AOT3", game_exe="AOT3.exe", overlay_title="AOT3 Overlay", page_title="AOT3 Hotkeys"):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.user32.GetForegroundWindow.restype = wt.HWND
        self.user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        self.user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        self.kernel32.OpenProcess.restype = wt.HANDLE
        self.kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        self.kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        self.kernel32.CloseHandle.argtypes = [wt.HANDLE]
        self.game_title, self.game_exe = game_title, game_exe.lower()
        self.overlay_title, self.page_title = overlay_title, page_title
        self._cache = (None, None, 0.0)  # (hwnd, ok, until)

    def _title(self, hwnd):
        buf = ctypes.create_unicode_buffer(256)
        self.user32.GetWindowTextW(hwnd, buf, 256)
        return buf.value

    def _is_game_process(self, hwnd):
        cached = self._cache
        now = time.monotonic()
        if cached[0] == hwnd and now < cached[2]:
            return cached[1]
        ok = None  # unknown owner
        pid = wt.DWORD(0)
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = self.kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if h:
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = wt.DWORD(1024)
                if self.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    ok = os.path.basename(buf.value).lower() == self.game_exe
            finally:
                self.kernel32.CloseHandle(h)
        self._cache = (hwnd, ok, now + 5.0)
        return ok

    def state(self):
        hwnd = self.user32.GetForegroundWindow()
        if not hwnd:
            return None
        title = self._title(hwnd)
        if title == self.game_title:
            return "game" if self._is_game_process(hwnd) is not False else None      # unknown owner: trust the title
        if title == self.overlay_title:
            return "overlay"
        if self.page_title and self.page_title in title:
            return "page"
        if self.game_title and title.startswith(self.game_title) and self._is_game_process(hwnd) is True:
            return "game"
        return None
