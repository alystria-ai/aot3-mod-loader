"""Windows calls of the Mod Loader window: show without taking the focus, raise it above the game without activating it,
read the fallback key, find the game window, a dark title bar, and a picture of the window for the screenshots.

The window never takes the focus, not by itself and not on its key either: it is shown with SW_SHOWNOACTIVATE and raised with
SetWindowPos and SWP_NOACTIVATE. The player clicks it to use it (a click activates a window the normal way), and hiding it lets
Windows pass the focus on to the window below, the game. There is no SetForegroundWindow and no AttachThreadInput anywhere in
this code (a test reads the source and refuses both), they are what took the player's keyboard in earlier rounds.
"""
import ctypes
import os
from ctypes import wintypes

try:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
except (AttributeError, OSError):        # not Windows: the window still runs, without these
    user32 = kernel32 = None

SW_HIDE, SW_SHOWNOACTIVATE, SW_SHOW, SW_SHOWMINNOACTIVE, SW_RESTORE = 0, 4, 5, 7, 9
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_FRAMECHANGED = 0x1, 0x2, 0x4, 0x10, 0x20
HWND_NOTOPMOST, HWND_TOPMOST = -2, -1
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80, 0x08000000

if user32:
    HWND = wintypes.HWND
    user32.GetForegroundWindow.restype = HWND
    user32.IsIconic.argtypes = [HWND]
    user32.SetWindowPos.argtypes = [HWND, HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.IsWindow.argtypes = [HWND]
    user32.IsWindowVisible.argtypes = [HWND]
    user32.ShowWindow.argtypes = [HWND, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowTextW.argtypes = [HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.GetWindowLongW.argtypes = [HWND, ctypes.c_int]
    user32.SetWindowLongW.argtypes = [HWND, ctypes.c_int, ctypes.c_long]
    user32.GetAncestor.argtypes = [HWND, ctypes.c_uint]
    user32.GetAncestor.restype = HWND
    user32.PrintWindow.argtypes = [HWND, wintypes.HDC, ctypes.c_uint]
    user32.GetWindowDC.argtypes = [HWND]
    user32.GetWindowDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [HWND, wintypes.HDC]
    user32.GetWindowRect.argtypes = [HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetClientRect.argtypes = [HWND, ctypes.POINTER(wintypes.RECT)]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    user32.MonitorFromWindow.argtypes = [HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HMONITOR


def dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def foreground():
    return user32.GetForegroundWindow() if user32 else None


def window_title(hwnd):
    if not user32 or not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


def process_name(hwnd):
    """The exe file name of the process that owns hwnd (lower case), or ""."""
    if not user32 or not hwnd:
        return ""
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        n = wintypes.DWORD(520)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return os.path.basename(buf.value).lower()
    finally:
        kernel32.CloseHandle(h)
    return ""


def is_game_window(hwnd, title="AOT3"):
    if not hwnd:
        return False
    return process_name(hwnd) == "aot3.exe" or (bool(title) and window_title(hwnd) == title)


def window_pid(hwnd):
    """The process id that owns hwnd, or 0."""
    if not user32 or not hwnd:
        return 0
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def find_game_window(title="AOT3"):
    """(hwnd, (left, top, right, bottom)) of the game's window when it exists and is visible, else None. The game is the window
    of AOT3.exe or one with exactly the title."""
    if not user32:
        return None
    found = []
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and is_game_window(hwnd, title):
            r = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(r)) and r.right - r.left > 100 and r.bottom - r.top > 100:
                found.append((hwnd, (r.left, r.top, r.right, r.bottom)))
        return True
    user32.EnumWindows(proc_type(cb), 0)
    return found[0] if found else None


def is_minimized(hwnd):
    return bool(user32 and hwnd and user32.IsIconic(hwnd))


def set_no_activate(hwnd, on):
    """WS_EX_NOACTIVATE on or off (nothing else in the style changes: no tool window, so the title bar keeps its minimize,
    maximize and close buttons). The frame is redrawn without moving, sizing or activating the window."""
    if not user32 or not hwnd:
        return
    st = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    new = (st | WS_EX_NOACTIVATE) if on else (st & ~WS_EX_NOACTIVATE)
    if new != st:
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new)
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)


def raise_no_activate(hwnd, keep_on_top=False):
    """Put the window above the game in the z-order without activating it: top most for a moment, then back to an ordinary
    window (or left top most when the player asked for AlwaysOnTop). SWP_NOACTIVATE on both calls."""
    if not user32 or not hwnd:
        return
    flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)
    if not keep_on_top:
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, flags)


def set_topmost(hwnd, on):
    """Top most or an ordinary window, without activating it (Tk's wm attributes -topmost can activate the window)."""
    if user32 and hwnd:
        user32.SetWindowPos(hwnd, HWND_TOPMOST if on else HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


def on_a_monitor(geometry, monitors):
    """True when the top left corner of a Tk geometry string such as "1440x860+40+40" is on one of the monitors
    ({name: (left, top, width, height)}). No monitors known means yes."""
    import re
    m = re.match(r"^\d+x\d+\+(-?\d+)\+(-?\d+)$", str(geometry or ""))
    if not m:
        return False
    if not monitors:
        return True
    x, y = int(m.group(1)), int(m.group(2))
    return any(l <= x < l + w and t <= y < t + h for (l, t, w, h) in monitors.values())


def _clamp(v, lo, hi):
    return max(lo, min(v, hi))


def place_beside(game_rect, work, size, frame=(0, 0)):
    """A Tk geometry for a window of client size (w, h) beside the game window, inside work, the work area (left, top, width, height)
    of the game's monitor (the screen without the taskbar). To the right of the game when it fits, else to its left, else over
    the right part of the game, pushed in so the window stays inside the work area. Its top follows the game's top, also pushed
    in. Without a game rect: 40 px in from the top left of the work area.
    Tk's geometry sizes the client area, the title bar and borders come on top of it, so frame is the (width, height) they add
    (frame_extra). The whole outer window, frame included, is kept inside work: a client size too large for it shrinks."""
    l, t, mw, mh = work
    fw, fh = frame
    w, h = max(1, min(size[0], mw - fw)), max(1, min(size[1], mh - fh))
    ow, oh = w + fw, h + fh                              # the outer size is what has to fit
    if game_rect:
        gl, gt, gr = game_rect[0], game_rect[1], game_rect[2]
        x, y = gr - ow, gt                               # over the right part of the game
        if gr + ow <= l + mw:
            x = gr                                       # to the right of the game
        elif gl - ow >= l:
            x = gl - ow                                  # to the left of the game
    else:
        x, y = l + 40, t + 40
    x, y = _clamp(x, l, l + mw - ow), _clamp(y, t, t + mh - oh)
    return "%dx%d+%d+%d" % (w, h, x, y)       # Tk writes a negative left as "+-1920", a bare "-1920" would count from the right edge


def fit_outer(rect, work):
    """The outer window rect (left, top, width, height) pushed and shrunk until it lies inside work, the work area (left, top,
    width, height) of its monitor. Pure, no Windows calls."""
    l, t, mw, mh = work
    x, y, w, h = rect
    w, h = max(1, min(w, mw)), max(1, min(h, mh))
    return _clamp(x, l, l + mw - w), _clamp(y, t, t + mh - h), w, h


def parse_geometry(geo):
    """(w, h, x, y) of a Tk geometry string such as "1000x700+380+-20", or None. A geometry without a place gives x and y as None."""
    import re
    m = re.match(r"^(\d+)x(\d+)(?:\+(-?\d+)\+(-?\d+))?$", str(geo or ""))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), (int(m.group(3)) if m.group(3) else None), (int(m.group(4)) if m.group(4) else None)


def outer_rect(hwnd):
    """(left, top, width, height) of the whole window, title bar and borders included (GetWindowRect), or None."""
    if not user32 or not hwnd:
        return None
    r = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def frame_extra(hwnd):
    """(width, height) that the title bar and the borders add to the client area of the window, measured now (GetWindowRect minus
    GetClientRect), or None. It works while the window is hidden, and follows the Windows scaling of the monitor by itself."""
    rect = outer_rect(hwnd)
    if not rect:
        return None
    c = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(c)):
        return None
    return max(0, rect[2] - (c.right - c.left)), max(0, rect[3] - (c.bottom - c.top))


def set_outer_rect(hwnd, left, top, width, height):
    """Move and size the real window at once (outer rect), without activating it and without touching the z-order. Tk applies a
    new size to a hidden window only when it is mapped, this does not wait for that."""
    if user32 and hwnd:
        user32.SetWindowPos(hwnd, None, int(left), int(top), int(width), int(height), SWP_NOZORDER | SWP_NOACTIVATE)


def settle_step(state, hwnd, rect, now, settle=2.0, limit=20.0):
    """One look at the game window while OpenAtStart waits for it. state is the last look, (hwnd, rect, still since, first seen),
    or None. The window is ready once its rect has stayed the same for settle seconds, or limit seconds have passed since it was
    first seen. A move, or another window, starts the count again. Returns (new state, ready)."""
    if state is None or state[0] != hwnd:
        state = (hwnd, rect, now, now)
    elif state[1] != rect:
        state = (hwnd, rect, now, state[3])
    return state, (now - state[2] >= settle or now - state[3] >= limit)


WH_CBT, HCBT_ACTIVATE = 5, 5


class no_activation:
    """Use as `with no_activation() as guard:` around the creation of Tk's real window. While it is on, a CBT hook of this thread
    answers every "this window is about to be activated" (HCBT_ACTIVATE) with no, so Windows cannot make the new, still hidden
    window the foreground one.

    Why: Tk creates its real window (class TkTopLevel, hidden) the first time the idle tasks run, and a process that Windows lets
    take the foreground (the tool shell and everything it starts, the launcher at a game start) gets that hidden window activated
    and in front for a moment (measured 11 Dec 2026: the foreground changes to it 5 to 10 ms after Tk starts building it, also with
    withdraw, iconify, override redirect, tool window and disabled, which all still blip). The game would lose the keyboard for
    that moment. The veto stops it before it happens, with no focus call at all: the hook only says no, it never gives the focus
    to anyone. It is a hook on this one thread, it sees nothing of other programs, and it is removed on leaving the block.
    guard.blocked counts the vetoes. Without Windows it does nothing."""

    def __init__(self):
        self.blocked, self._hook, self._proc = 0, None, None

    def __enter__(self):
        if not user32:
            return self
        hookproc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

        def proc(code, wparam, lparam):
            if code == HCBT_ACTIVATE:
                self.blocked += 1
                return 1                                  # nonzero: do not activate
            return user32.CallNextHookEx(None, code, wparam, lparam)
        user32.SetWindowsHookExW.restype = wintypes.HANDLE
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, hookproc, wintypes.HINSTANCE, wintypes.DWORD]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
        self._proc = hookproc(proc)                       # kept on self: the hook calls it after this function returned
        self._hook = user32.SetWindowsHookExW(WH_CBT, self._proc, None, kernel32.GetCurrentThreadId())
        return self

    def __exit__(self, *exc):
        if self._hook:
            user32.UnhookWindowsHookEx(self._hook)
            self._hook = None
        return False


def release_foreground(hwnd):
    """Let go of the foreground with a hidden window of ours that Windows made the foreground one (Tk's wrapper can be, at its
    creation, when the starting process may take the foreground, measured 10 Dec 2026). Only ShowWindow: minimizing the active window
    makes Windows pass the foreground on to the window below it (the game), and the window is hidden again at once. No focus call
    and no thread input attach is used. Never call this on a window the player is using."""
    if user32 and hwnd:
        user32.ShowWindow(hwnd, SW_SHOWMINNOACTIVE)
        user32.ShowWindow(hwnd, SW_HIDE)


def hide_window(hwnd):
    if user32 and hwnd:
        user32.ShowWindow(hwnd, SW_HIDE)


def show_no_activate(hwnd):
    """Show the window without activating it. A minimized one is restored (Windows may activate that one, it only happens after
    the player minimized the window and pressed its key)."""
    if user32 and hwnd:
        user32.ShowWindow(hwnd, SW_RESTORE if user32.IsIconic(hwnd) else SW_SHOWNOACTIVATE)


def tool_window(hwnd, on=True):
    """No taskbar button and no activation by a click on it. For the off-screen screenshot window only: a tool window has a small
    title bar with just a close button, so the real window never gets this."""
    if not user32 or not hwnd:
        return
    st = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    st = (st | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) if on else (st & ~(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE))
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, st)


def ghost(hwnd, alpha=1):
    """For the screenshot window only: nearly invisible (alpha 1 of 255), mouse clicks go through it, no taskbar button, never activated.
    A window that is off every screen is not repainted by Windows, so the pictures need one on a real screen, and this is the way to
    have it there without anyone seeing it or touching it."""
    if not user32 or not hwnd:
        return
    st = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, st | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | 0x80000 | 0x20)     # layered and transparent
    ctypes.windll.user32.SetLayeredWindowAttributes(wintypes.HWND(hwnd), 0, alpha, 2)


def title_bar_colors(hwnd, dark, caption=None, text=None):
    """Windows 11 title bar in the theme (dark mode flag, caption and text colours as #rrggbb). Ignored on older Windows."""
    try:
        dwm = ctypes.windll.dwmapi
    except (AttributeError, OSError):
        return
    def colorref(h):
        h = h.lstrip("#")
        return ctypes.c_int(int(h[4:6] + h[2:4] + h[0:2], 16))
    v = ctypes.c_int(1 if dark else 0)
    dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 20, ctypes.byref(v), 4)
    if caption:
        c = colorref(caption)
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 35, ctypes.byref(c), 4)
    if text:
        c = colorref(text)
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 36, ctypes.byref(c), 4)


def key_down(vk):
    return bool(user32 and user32.GetAsyncKeyState(vk) & 0x8000)


def binding_down(binding):
    """True while the keys of a parsed binding ((mods), vk) are down with exactly those modifiers."""
    if not binding or not user32:
        return False
    mods, vk = binding
    want = {"Ctrl": 0x11, "Alt": 0x12, "Shift": 0x10}
    for name, code in want.items():
        if key_down(code) != (name in mods):
            return False
    return key_down(vk)


def virtual_screen():
    """(left, top, width, height) of all monitors together."""
    if not user32:
        return 0, 0, 1920, 1080
    return (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77), user32.GetSystemMetrics(78), user32.GetSystemMetrics(79))


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
                ("szDevice", ctypes.c_wchar * 32)]


def monitors():
    """{device name such as "DISPLAY9": (left, top, width, height)} of every monitor that is on now."""
    out = {}
    if not user32:
        return out
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(hmon, hdc, rect, data):
        mi = _MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(mi)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcMonitor
            out[mi.szDevice.split("\\")[-1].upper()] = (r.left, r.top, r.right - r.left, r.bottom - r.top)
        return True
    user32.EnumDisplayMonitors(None, None, proc_type(cb), 0)
    return out


def work_area_of_window(hwnd):
    """(left, top, width, height) of the work area (the screen without the taskbar) of the monitor that shows most of hwnd
    (MonitorFromWindow with MONITOR_DEFAULTTONEAREST, then GetMonitorInfoW), or None."""
    if not user32 or not hwnd:
        return None
    hmon = user32.MonitorFromWindow(hwnd, 2)
    if not hmon:
        return None
    mi = _MONITORINFOEXW()
    mi.cbSize = ctypes.sizeof(mi)
    if not user32.GetMonitorInfoW(hmon, ctypes.pointer(mi)):
        return None
    r = mi.rcWork
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


def primary_work_area():
    """(left, top, width, height) of the work area of the primary monitor, or None."""
    if not user32:
        return None
    r = wintypes.RECT()
    if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):      # SPI_GETWORKAREA
        return None
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


def to_bottom(hwnd):
    """Bottom of the z-order without activating, so the window never covers another window."""
    if user32 and hwnd:
        user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)


class _BIH(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


def capture(hwnd):
    """A PIL image of the window as Windows draws it (title bar included). The window has to be on a screen: Windows does not repaint one
    that is off every screen (see ghost for a window nobody can see)."""
    from PIL import Image
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    gdi.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi.CreateCompatibleDC.restype = wintypes.HDC
    gdi.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi.SelectObject.restype = wintypes.HGDIOBJ
    gdi.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
    gdi.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi.DeleteDC.argtypes = [wintypes.HDC]
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    frame = wintypes.RECT()
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(frame), ctypes.sizeof(frame))
    except (AttributeError, OSError):
        frame = rect
    w, h = rect.right - rect.left, rect.bottom - rect.top
    hdc = user32.GetWindowDC(hwnd)
    mdc = gdi.CreateCompatibleDC(hdc)
    bmp = gdi.CreateCompatibleBitmap(hdc, w, h)
    old = gdi.SelectObject(mdc, bmp)
    user32.PrintWindow(hwnd, mdc, 2)
    bi = _BIH(ctypes.sizeof(_BIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    gdi.SelectObject(mdc, old)
    gdi.DeleteObject(bmp)
    gdi.DeleteDC(mdc)
    user32.ReleaseDC(hwnd, hdc)
    img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
    left, top = frame.left - rect.left, frame.top - rect.top
    return img.crop((left, top, left + (frame.right - frame.left), top + (frame.bottom - frame.top)))
