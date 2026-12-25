"""Writes the crash dump of the game. dinput8.dll starts it hidden when the game crashes and waits for it.

Written from inside the game, MiniDumpWriteDump stops every other thread and then waits for ever when one of them holds the Windows
loader lock or a heap lock. A process of its own needs no lock of the game.

crash_dump.py PID THREAD EXCEPTION_POINTERS FLAGS DEADLINE FILE: the pointers are an address in the game (hex), the flags a
MINIDUMP_TYPE (hex), the deadline a GetTickCount64 value. The exit code tells the loader how it went.
"""
import ctypes
import msvcrt
import os
import sys
import threading
import time
from ctypes import wintypes

WRITTEN, WITHOUT_EXCEPTION, TIMEOUT = 0x20A07001, 0x20A07002, 258       # the same numbers as in aot3_modloader.cpp, others are a Windows error
QUERY_READ_DUP = 0x0400 | 0x0010 | 0x0040                               # PROCESS_QUERY_INFORMATION, PROCESS_VM_READ, PROCESS_DUP_HANDLE
TRIES = 10

k = ctypes.WinDLL("kernel32", use_last_error=True)
k.GetTickCount64.restype = ctypes.c_ulonglong
k.GetCurrentProcess.restype = k.OpenProcess.restype = k.OpenThread.restype = k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
k.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
k.ResumeThread.argtypes = k.CloseHandle.argtypes = [wintypes.HANDLE]


class ExceptionInfo(ctypes.Structure):                                  # MINIDUMP_EXCEPTION_INFORMATION
    _pack_ = 4
    _fields_ = [("ThreadId", wintypes.DWORD), ("ExceptionPointers", ctypes.c_void_p), ("ClientPointers", wintypes.BOOL)]


class ThreadEntry(ctypes.Structure):                                    # THREADENTRY32
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ThreadID", wintypes.DWORD),
                ("th32OwnerProcessID", wintypes.DWORD), ("tpBasePri", wintypes.LONG), ("tpDeltaPri", wintypes.LONG), ("dwFlags", wintypes.DWORD)]


k.Thread32First.argtypes = k.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(ThreadEntry)]


def end(code):
    k.TerminateProcess(k.GetCurrentProcess(), code & 0xFFFFFFFF)


def stop_at(deadline, pid):
    """The game's threads are stopped while the dump is written and ending this process would leave them stopped: let them go first."""
    time.sleep(max(0, deadline - k.GetTickCount64()) / 1000)
    snap = k.CreateToolhelp32Snapshot(4, 0)                             # TH32CS_SNAPTHREAD
    entry = ThreadEntry(dwSize=ctypes.sizeof(ThreadEntry))
    more = k.Thread32First(snap, ctypes.byref(entry))
    while more:
        thread = k.OpenThread(2, False, entry.th32ThreadID) if entry.th32OwnerProcessID == pid else None     # THREAD_SUSPEND_RESUME
        if thread:
            k.ResumeThread(thread)
            k.CloseHandle(thread)
        more = k.Thread32Next(snap, ctypes.byref(entry))
    end(TIMEOUT)


def write(pid, tid, pointers, flags, path):
    dbghelp = ctypes.WinDLL(os.path.join(os.environ["SystemRoot"], "System32", "dbghelp.dll"), use_last_error=True)
    dump = dbghelp.MiniDumpWriteDump
    dump.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    game = k.OpenProcess(QUERY_READ_DUP, False, pid)
    if not game:
        return ctypes.get_last_error()
    info = ExceptionInfo(tid, pointers, True)
    with open(path, "wb", 0) as f:
        # It fails (0x80070018) when the threads were stopped in the middle of a DLL load or unload: a moment later it works. The last
        # try goes without the exception, because that thread may have ended since and a dump of the process is still worth having.
        for n in range(1, TRIES + 1):
            f.seek(0)
            f.truncate()
            last = n == TRIES
            if dump(game, pid, msvcrt.get_osfhandle(f.fileno()), flags, None if last else ctypes.byref(info), None, None):
                return WITHOUT_EXCEPTION if last else WRITTEN
            error = ctypes.get_last_error()
            time.sleep(0.05)
    return error


if __name__ == "__main__":
    game_pid, thread_id, limit = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[5])
    threading.Thread(target=stop_at, args=(limit, game_pid), daemon=True).start()
    try:
        end(write(game_pid, thread_id, int(sys.argv[3], 16), int(sys.argv[4], 16), sys.argv[6]))
    except OSError as e:
        end(e.winerror or 1)
