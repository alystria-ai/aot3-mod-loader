// AOT3 Mod Loader: the dinput8.dll in the game folder. It forwards DirectInput to Windows' own dinput8.dll and loads plugins.
// It patches nothing in the game itself (one exception: it runs the patch of the Nexus mods named in ml::PatchProxies, see
// patchproxy.h) and has no input logic of its own. Rules for modders are in ..\README.md.
//
//   1. In DllMain (before the game runs): read ModLoader-settings.ini (or the older plugins\aot3_modloader.ini) and
//      plugins\load_order.txt, list the candidates,
//      read each file's export table from disk, then load the "early" ones: plugins that export AOT3Plugin_EarlyLoad and
//      foreign dinput8 proxies (other mods' dinput8.dll placed in plugins\, which expect to run at this moment).
//   2. On a worker thread, after delay_ms (default 3000): load every other plugin and .asi file in order and call
//      AOT3Plugin_Init(loaderVersion) where exported.
//   3. DirectInput8Create goes to System32. Another mod's dinput8.dll that is set to run "early" is called first, in the load
//      order, and the first object that comes back is the game's (see Fwd_DirectInput8Create). The created object is handed to
//      every loaded plugin that exports AOT3Plugin_DirectInputCreated, and to plugins that load later, so a plugin can wrap the
//      devices.
//   4. A crash inside another mod's code that we call (its DllMain, its AOT3Plugin_Init, its DirectInput8Create) is caught, logged
//      with a small crash dump, and that file is left out from then on. With no plugin file and no aot3mods folder the loader is a
//      plain dinput8.dll: it only forwards, installs no crash filter and starts no thread.
//   5. File mods (filemods.h, filemods_win.h): with mods in aot3mods\files the game reads their files in place of its own (or as
//      extra files) through hooks on AOT3.exe's file imports, set in DllMain. The game's files are never written.
//   6. The same file copied into the game folder as XAudio2_9.dll is a second way in (xaudio2_entry.h) for a game folder that may hold
//      no dinput8.dll, as Project Liberio asks. It forwards XAudio2 to Windows and points the game's DirectInput import at this file.
// Every step is logged to aot3_modloader.log beside AOT3.exe, and aot3_modloader.status.json says what loaded.
#define WIN32_LEAN_AND_MEAN
#define _CRT_SECURE_NO_WARNINGS
#include <windows.h>
#include <unknwn.h>
#include <stdio.h>
#include <string>
#include <vector>
#include <ctype.h>
#include "loader_rules.h"
#include "patchproxy.h"

#define LOADER_VERSION 1
#define LOADER_MARKER "AOT3 Mod Loader v"
#define OLD_HOOK_MARKER "AOT3 Hook v"
static const char kBanner[] = LOADER_MARKER "1 loaded";      // Support reads the number after the marker
static const DWORD kMaxPluginBytes = 64u * 1024 * 1024;

static HMODULE g_self = NULL;
static wchar_t g_gameDir[MAX_PATH] = L"";     // with a trailing backslash
static CRITICAL_SECTION g_lock;
static bool g_lockReady = false;
static bool g_viaXaudio = false;              // this file was loaded as XAudio2_9.dll (the second entry), not as dinput8.dll
static bool g_diHooked = false;               // the game's DirectInput import points at Fwd_DirectInput8Create (second entry only)

// ---------------------------------------------------------------- log
// Whole lines, each with its time in front (LogTime).
static void LogLines(const char* lines) {
    if (!g_gameDir[0]) return;
    wchar_t path[MAX_PATH + 32];
    swprintf_s(path, L"%ls%ls", g_gameDir, L"aot3_modloader.log");
    FILE* f = _wfopen(path, L"a");
    if (!f) return;
    setvbuf(f, NULL, _IOFBF, strlen(lines) * 2 + 512);          // one write, so lines of two threads do not mix
    fputs(lines, f);
    fclose(f);
}

static std::string LogTime(const SYSTEMTIME& st) {
    char b[24];
    sprintf_s(b, "%02d:%02d:%02d.%03d ", st.wHour, st.wMinute, st.wSecond, st.wMilliseconds);
    return b;
}

static void Log(const char* fmt, ...) {
    char text[1024];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(text, sizeof(text), fmt, ap);
    va_end(ap);
    SYSTEMTIME st;
    GetLocalTime(&st);
    LogLines((LogTime(st) + text + "\n").c_str());
}

static std::string Utf8(const std::wstring& w) {
    if (w.empty()) return std::string();
    int n = WideCharToMultiByte(CP_UTF8, 0, w.c_str(), (int)w.size(), NULL, 0, NULL, NULL);
    std::string s(n, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.c_str(), (int)w.size(), &s[0], n, NULL, NULL);
    return s;
}

static void TrimLog() {
    wchar_t path[MAX_PATH + 32];
    swprintf_s(path, L"%ls%ls", g_gameDir, L"aot3_modloader.log");
    WIN32_FILE_ATTRIBUTE_DATA a;
    if (GetFileAttributesExW(path, GetFileExInfoStandard, &a) && (a.nFileSizeHigh || a.nFileSizeLow > 512 * 1024)) {
        wchar_t old[MAX_PATH + 40];
        swprintf_s(old, L"%ls.old", path);
        MoveFileExW(path, old, MOVEFILE_REPLACE_EXISTING);
    }
}

// ---------------------------------------------------------------- settings
// ModLoader-settings.ini beside AOT3.exe holds every setting (the Mod Loader window edits it, like UE4SS-settings.ini). The
// loader itself reads five keys of it. The older plugins\aot3_modloader.ini [loader] keys still count when the new file does
// not name the key, so an old install keeps its choices.
static std::wstring PluginsDir() { return std::wstring(g_gameDir) + L"plugins\\"; }
static std::wstring SettingsFile() { return std::wstring(g_gameDir) + L"ModLoader-settings.ini"; }
static std::wstring OldIniFile() { return PluginsDir() + L"aot3_modloader.ini"; }
static const char* g_settingsFrom = "defaults";

static bool IniText(const std::wstring& file, const wchar_t* section, const wchar_t* key, int* out) {
    wchar_t buf[64];
    DWORD n = GetPrivateProfileStringW(section, key, L"\x01", buf, 64, file.c_str());
    if (n == 0 || buf[0] == 0x01) return false;
    const wchar_t* p = buf;
    while (*p == L' ' || *p == L'\t') p++;
    if (!_wcsnicmp(p, L"true", 4) || !_wcsnicmp(p, L"yes", 3) || (!_wcsnicmp(p, L"on", 2) && (p[2] < L'a' || p[2] > L'z'))) { *out = 1; return true; }
    if (!_wcsnicmp(p, L"false", 5) || !_wcsnicmp(p, L"no", 2) || !_wcsnicmp(p, L"off", 3)) { *out = 0; return true; }
    wchar_t* end = NULL;
    long v = wcstol(p, &end, 10);
    if (end == p) return false;              // not a number: the default stays
    *out = (int)v;
    return true;
}

// section and key of ModLoader-settings.ini, then [loader] oldKey of plugins\aot3_modloader.ini (oldKey may be NULL), then def
static int Setting(const wchar_t* section, const wchar_t* key, const wchar_t* oldKey, int def) {
    int v = def;
    if (IniText(SettingsFile(), section, key, &v)) { g_settingsFrom = "ModLoader-settings.ini"; return v; }
    if (oldKey && IniText(OldIniFile(), L"loader", oldKey, &v)) {
        if (strcmp(g_settingsFrom, "ModLoader-settings.ini") != 0) g_settingsFrom = "plugins\\aot3_modloader.ini";
        return v;
    }
    return def;
}

// --disable-modloader on the game's command line (Steam: Properties, Launch options) loads no plugin for that one start
static bool DisabledByCommandLine() {
    const wchar_t* cmd = GetCommandLineW();
    if (!cmd) return false;
    std::wstring low = ml::Lower(cmd);
    return low.find(L"--disable-modloader") != std::wstring::npos;
}

// ---------------------------------------------------------------- crash dumps ([CrashDump] in ModLoader-settings.ini)
typedef BOOL(WINAPI* PFN_MiniDumpWriteDump)(HANDLE, DWORD, HANDLE, int, PVOID, PVOID, PVOID);
#pragma pack(push, 4)        // MINIDUMP_EXCEPTION_INFORMATION is 4 byte packed in dbghelp.h, the dump fails with error 998 otherwise
struct DumpExceptionInfo { DWORD ThreadId; EXCEPTION_POINTERS* ExceptionPointers; BOOL ClientPointers; };
#pragma pack(pop)
static PFN_MiniDumpWriteDump g_writeDump = NULL;   // for a dump from inside the game, when the helper cannot be started
static bool g_dumpsReady = false;     // set by the worker: a dump can be written now
static int g_crashDumps = 0;          // [CrashDump] EnableDumping, read in DllMain
static LPTOP_LEVEL_EXCEPTION_FILTER g_prevFilter = NULL;
static volatile LONG g_dumped = 0;
static int g_fullDump = 0;

// The dump is written by a process of its own: crash_dump.py, run by the Python of the mods. Written from inside the game,
// MiniDumpWriteDump stopped every other thread and then waited for ever when one of them held the Windows loader lock or a heap lock.
// The helper needs no lock of the game. Both sides stop at the deadline.
enum { DUMP_WRITTEN = 0x20A07001, DUMP_WITHOUT_EXCEPTION = 0x20A07002 };     // exit codes of crash_dump.py, anything else is a Windows error
static const DWORD kSmallDumpMs = 20000, kFullDumpMs = 300000;

// Starts the helper and waits for it. False when it could not be started (no Python in aot3mods), else code is its exit code.
static bool RunDumpHelper(EXCEPTION_POINTERS* ep, DWORD tid, int flags, const std::wstring& path, DWORD* code) {
    const std::wstring mods = std::wstring(g_gameDir) + L"aot3mods\\", script = mods + L"mods\\aot3-modloader\\crash_dump.py";
    std::wstring exe = mods + L"runtime\\python\\pythonw.exe";
    if (GetFileAttributesW(exe.c_str()) == INVALID_FILE_ATTRIBUTES) exe = mods + L"runtime\\python\\python.exe";
    if (GetFileAttributesW(exe.c_str()) == INVALID_FILE_ATTRIBUTES || GetFileAttributesW(script.c_str()) == INVALID_FILE_ATTRIBUTES) return false;
    ULONGLONG deadline = GetTickCount64() + (g_fullDump ? kFullDumpMs : kSmallDumpMs);
    wchar_t numbers[128];
    swprintf_s(numbers, L"%lu %lu %llx %x %llu", GetCurrentProcessId(), tid, (unsigned long long)ep, flags, deadline);
    // -I -S -B: no settings of the player's own Python, no packages, no cache files
    std::wstring cmd = L"\"" + exe + L"\" -I -S -B \"" + script + L"\" " + numbers + L" \"" + path + L"\"";
    STARTUPINFOW si = { sizeof(si) };
    si.dwFlags = STARTF_USESHOWWINDOW | STARTF_FORCEOFFFEEDBACK;
    si.wShowWindow = SW_HIDE;
    PROCESS_INFORMATION pi = {};
    // above normal: the game stands still while the dump is written, also on a busy PC
    if (!CreateProcessW(exe.c_str(), &cmd[0], NULL, NULL, FALSE, CREATE_NO_WINDOW | ABOVE_NORMAL_PRIORITY_CLASS, NULL, mods.c_str(), &si, &pi)) return false;
    CloseHandle(pi.hThread);
    *code = WAIT_TIMEOUT;
    ULONGLONG now = GetTickCount64();
    // 5 s more than the helper gives itself, so it can let our threads go and end by itself
    if (WaitForSingleObject(pi.hProcess, (DWORD)((deadline > now ? deadline - now : 0) + 5000)) == WAIT_OBJECT_0) GetExitCodeProcess(pi.hProcess, code);
    else { TerminateProcess(pi.hProcess, WAIT_TIMEOUT); WaitForSingleObject(pi.hProcess, 2000); }
    CloseHandle(pi.hProcess);
    return true;
}

// The way without the Python of the mods: from inside the game, with no time limit.
static DWORD WriteDumpHere(EXCEPTION_POINTERS* ep, DWORD tid, int flags, const std::wstring& path) {
    if (!g_writeDump) return ERROR_PROC_NOT_FOUND;
    HANDLE f = CreateFileW(path.c_str(), GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) return GetLastError();
    DumpExceptionInfo info = { tid, ep, FALSE };
    DWORD code = DUMP_WRITTEN;
    if (!g_writeDump(GetCurrentProcess(), GetCurrentProcessId(), f, flags, &info, NULL, NULL)) {
        // that thread may have ended since: a dump of the process without the exception record is still worth having
        SetFilePointer(f, 0, NULL, FILE_BEGIN);
        SetEndOfFile(f);
        code = g_writeDump(GetCurrentProcess(), GetCurrentProcessId(), f, flags, NULL, NULL, NULL) ? DUMP_WITHOUT_EXCEPTION : GetLastError();
    }
    CloseHandle(f);
    return code;
}

// Writes a dump for an exception. tag (may be NULL) is added to the file name. tid is the thread the exception happened on (0: this
// one). Returns the path, or an empty string.
static std::string WriteCrashDump(EXCEPTION_POINTERS* ep, const char* tag, DWORD tid = 0) {
    if (!g_dumpsReady || !g_gameDir[0]) return std::string();
    std::wstring dir = std::wstring(g_gameDir) + L"aot3mods\\";
    CreateDirectoryW(dir.c_str(), NULL);
    dir += L"crashdumps\\";
    CreateDirectoryW(dir.c_str(), NULL);
    SYSTEMTIME st;
    GetLocalTime(&st);
    wchar_t name[96], suffix[48] = L"";
    for (int i = 0; tag && tag[i] && i < 40; i++) suffix[i] = (wchar_t)(isalnum((unsigned char)tag[i]) ? tag[i] : '_'), suffix[i + 1] = 0;
    swprintf_s(name, L"crash_%04d_%02d_%02d_%02d_%02d_%02d%ls%ls.dmp", st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond,
               suffix[0] ? L"_" : L"", suffix);
    std::wstring path = dir + name;
    // The registers in ep belong to the thread the exception happened on, so the dump files them under that thread. A dump written
    // later by the worker (a crash in an early plugin's DllMain) gave the worker's own id here: the dump then failed now and then
    // with 0x80070018 (the registers' stack is not the worker's) and a written one showed them under the wrong thread.
    if (!tid) tid = GetCurrentThreadId();
    // MiniDumpNormal plus thread info, unloaded modules and the memory the stacks point at (small, enough for a stack trace),
    // or a full memory dump with handles (large, everything)
    const int smallFlags = 0x00000040 | 0x00000020 | 0x00001000 | 0x00000001;   // IndirectlyReferencedMemory, UnloadedModules, ThreadInfo, DataSegs
    const int fullFlags = 0x00000002 | 0x00000004 | 0x00000020 | 0x00001000;    // FullMemory, HandleData, UnloadedModules, ThreadInfo
    const int flags = g_fullDump ? fullFlags : smallFlags;
    DWORD code = 0;
    if (!RunDumpHelper(ep, tid, flags, path, &code)) {
        Log("crash: the dump is written from inside the game, the Python of the mods could not be started");
        code = WriteDumpHere(ep, tid, flags, path);
    }
    if (code == DUMP_WITHOUT_EXCEPTION) Log("crash: the dump with the exception could not be written, written without it");
    if (code == DUMP_WRITTEN || code == DUMP_WITHOUT_EXCEPTION) {
        Log("crash: exception 0x%08lx, %s dump written to %s", ep->ExceptionRecord->ExceptionCode,
            g_fullDump ? "full" : "small", Utf8(path).c_str());
        return Utf8(path);
    }
    // half a dump is no use. A virus scanner may hold the file for a moment
    for (int i = 0; i < 20 && !DeleteFileW(path.c_str()) && GetLastError() != ERROR_FILE_NOT_FOUND; i++) Sleep(100);
    Log("crash: the dump could not be written, error %lu%s", code, code == WAIT_TIMEOUT ? " (it took too long)" : "");
    return std::string();
}

// ---------------------------------------------------------------- crashes inside other mods' code that we call
// Everything of another mod that the loader calls (LoadLibrary and so its DllMain, AOT3Plugin_Init, DirectInput8Create, the
// DirectInput hand-off) runs inside __try. The exception is copied (the record and the register context), the call returns a
// failure, and the file is switched off for the rest of this run. The dump is written from the copy. DllMain of an early plugin
// runs under the loader lock, where no process is started and waited for, so those dumps wait in g_pending and the worker writes them.
struct Caught { DWORD code; EXCEPTION_RECORD er; CONTEXT ctx; DWORD tid; };   // tid: the thread the exception happened on
struct Pending { bool used; char who[160]; Caught c; };
static Pending g_pending[4];

// A C++ exception (0xE06D7363) counts too: this filter only sees one that the other mod did not catch itself, and letting it go
// on ends the game (the C++ runtime terminates the process). Breakpoints, single steps and debug prints are left to a debugger.
static int CaptureException(EXCEPTION_POINTERS* ep, Caught* c) {
    DWORD code = ep->ExceptionRecord->ExceptionCode;
    if (code == 0x80000003 || code == 0x80000004 || code == 0x40010006) return EXCEPTION_CONTINUE_SEARCH;   // breakpoint, single step, debug print
    c->code = code;
    c->er = *ep->ExceptionRecord;
    c->ctx = *ep->ContextRecord;
    c->tid = GetCurrentThreadId();
    return EXCEPTION_EXECUTE_HANDLER;
}

static void DumpCaught(const char* who, const Caught& c) {
    EXCEPTION_POINTERS ep;
    Caught copy = c;
    ep.ExceptionRecord = &copy.er;
    ep.ContextRecord = &copy.ctx;
    WriteCrashDump(&ep, who, copy.tid);
}

static void ReportCaught(const char* who, const char* where, const Caught& c) {
    Log("%s crashed in %s (exception 0x%08lx at %p), the loader goes on without it", who, where, c.code, c.er.ExceptionAddress);
    if (g_dumpsReady) { DumpCaught(who, c); return; }
    if (!g_crashDumps) return;            // dumps are off: the worker never writes one, so none is promised
    for (auto& pd : g_pending) {
        if (pd.used) continue;
        pd.used = true;
        strncpy_s(pd.who, who, _TRUNCATE);
        pd.c = c;
        Log("crash dump of %s follows once the loader has started its worker (crash dumps are prepared outside the loader lock)", who);
        return;
    }
}

static void FlushPendingDumps() {
    for (auto& pd : g_pending) {
        if (!pd.used) continue;
        pd.used = false;
        DumpCaught(pd.who, pd.c);
    }
}

typedef HRESULT(WINAPI* PFN_DirectInput8Create)(HINSTANCE, DWORD, REFIID, LPVOID*, LPUNKNOWN);
// Windows catches an exception inside a DllMain by itself and fails the LoadLibrary with ERROR_DLL_INIT_FAILED, so the crash itself
// would leave no trace. For the length of one LoadLibrary a vectored handler on this thread copies the first serious exception
// (it never handles one, the search goes on), and a load that fails with 1114 and saw one is reported as a crash with a dump.
static volatile DWORD g_vehThread = 0;
static volatile LONG g_vehHit = 0;
static Caught g_vehCaught;
static LONG CALLBACK LoadVeh(EXCEPTION_POINTERS* ep) {
    DWORD code = ep->ExceptionRecord->ExceptionCode;
    bool serious = code == 0xC0000005 || code == 0xC000001D || code == 0xC0000094 || code == 0xC0000096 || code == 0xC00000FD ||
                   code == 0xC0000374 || code == 0xC0000409 || code == 0xC0000025;
    if (serious && GetCurrentThreadId() == g_vehThread && InterlockedExchange(&g_vehHit, 1) == 0) {
        g_vehCaught.code = code;
        g_vehCaught.er = *ep->ExceptionRecord;
        g_vehCaught.ctx = *ep->ContextRecord;
        g_vehCaught.tid = GetCurrentThreadId();
    }
    return EXCEPTION_CONTINUE_SEARCH;
}

// A DLL that a plugin needs is looked for in the plugin's folder, then in the game's, then in Windows. The altered search path leaves the
// game's folder out: a plugin that needs dxgi.dll then brought the one of Windows in, and a dxgi.dll beside the game (ReShade) was never
// loaded. It stays as the second try, for a DLL that is only found through PATH.
static HMODULE SafeLoadLibrary(const wchar_t* path, Caught* c, bool* crashed) {
    __try {
        HMODULE m = LoadLibraryExW(path, NULL, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
        return m || GetLastError() != ERROR_MOD_NOT_FOUND ? m : LoadLibraryExW(path, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    }
    __except (CaptureException(GetExceptionInformation(), c)) { *crashed = true; return NULL; }
}
static void SafeInit(void(__cdecl* init)(int), int version, Caught* c, bool* crashed) {
    __try { init(version); }
    __except (CaptureException(GetExceptionInformation(), c)) { *crashed = true; }
}
static void SafeDICreated(void(__cdecl* cb)(void*, const GUID*), void* obj, const GUID* iid, Caught* c, bool* crashed) {
    __try { cb(obj, iid); }
    __except (CaptureException(GetExceptionInformation(), c)) { *crashed = true; }
}
static HRESULT SafeCreate(PFN_DirectInput8Create fn, HINSTANCE hinst, DWORD ver, REFIID riid, LPVOID* out, LPUNKNOWN outer, Caught* c, bool* crashed) {
    __try { return fn(hinst, ver, riid, out, outer); }
    __except (CaptureException(GetExceptionInformation(), c)) { *crashed = true; return E_FAIL; }
}
static void SafeRelease(void* obj, Caught* c, bool* crashed) {
    __try { ((IUnknown*)obj)->Release(); }
    __except (CaptureException(GetExceptionInformation(), c)) { *crashed = true; }
}

namespace fmw { static void FlushServed(bool leaving); }       // filemods_win.h
static LONG WINAPI CrashFilter(EXCEPTION_POINTERS* ep) {
    static volatile LONG owner = 0;                                       // the thread whose crash is being dumped
    const LONG me = (LONG)GetCurrentThreadId();
    if (InterlockedExchange(&g_dumped, 1) == 0) {
        InterlockedExchange(&owner, me);
        WriteCrashDump(ep, NULL);
        InterlockedExchange(&g_dumped, 2);
    } else {
        // a second thread that crashes meanwhile must not end the game under the helper (WriteCrashDump always comes back)
        while (g_dumped == 1 && owner != me) Sleep(20);
    }
    fmw::FlushServed(false);                                             // the last files the game opened
    return g_prevFilter ? g_prevFilter(ep) : EXCEPTION_CONTINUE_SEARCH;   // the game's own crash handling goes on as before
}

// dbghelp is loaded on the worker (never under the loader lock, never inside the crash itself), from System32 by full path
static void PrepareCrashDumps() {
    wchar_t sys[MAX_PATH];
    UINT n = GetSystemDirectoryW(sys, MAX_PATH);
    if (n && n < MAX_PATH - 16) {
        wcscat_s(sys, L"\\dbghelp.dll");
        HMODULE h = LoadLibraryW(sys);
        g_writeDump = h ? (PFN_MiniDumpWriteDump)GetProcAddress(h, "MiniDumpWriteDump") : NULL;
    }
    g_dumpsReady = true;
    g_prevFilter = SetUnhandledExceptionFilter(CrashFilter);
    Log("crash dumps on (%s), written to aot3mods\\crashdumps", g_fullDump ? "full memory" : "small");
}

static int IniInt(const wchar_t* key, int def) {
    // the three old keys, now read from ModLoader-settings.ini first
    if (!wcscmp(key, L"enabled")) return Setting(L"General", L"EnablePlugins", L"enabled", def);
    if (!wcscmp(key, L"delay_ms")) return Setting(L"Plugins", L"DelayMs", L"delay_ms", def);
    if (!wcscmp(key, L"asi")) return Setting(L"Plugins", L"LoadAsi", L"asi", def);
    return def;
}

static bool ReadAll(const std::wstring& path, std::vector<uint8_t>& out, DWORD cap) {
    out.clear();
    HANDLE f = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, 0, NULL);
    if (f == INVALID_HANDLE_VALUE) return false;
    LARGE_INTEGER sz;
    bool ok = GetFileSizeEx(f, &sz) && sz.QuadPart <= cap;
    if (ok) {
        out.resize((size_t)sz.QuadPart);
        DWORD got = 0;
        ok = out.empty() || (ReadFile(f, out.data(), (DWORD)out.size(), &got, NULL) && got == out.size());
    }
    CloseHandle(f);
    return ok;
}

static std::wstring ReadText(const std::wstring& path) {
    std::vector<uint8_t> b;
    if (!ReadAll(path, b, 1024 * 1024) || b.empty()) return std::wstring();
    size_t skip = (b.size() >= 3 && b[0] == 0xEF && b[1] == 0xBB && b[2] == 0xBF) ? 3 : 0;
    int n = MultiByteToWideChar(CP_UTF8, 0, (const char*)b.data() + skip, (int)(b.size() - skip), NULL, 0);
    std::wstring w(n, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, (const char*)b.data() + skip, (int)(b.size() - skip), &w[0], n);
    return w;
}

static std::vector<std::wstring> ListFiles(const std::wstring& subdir, const wchar_t* pattern) {
    std::vector<std::wstring> out;
    std::wstring find = std::wstring(g_gameDir) + subdir + pattern;
    WIN32_FIND_DATAW fd;
    HANDLE h = FindFirstFileW(find.c_str(), &fd);
    if (h == INVALID_HANDLE_VALUE) return out;
    do {
        if (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) continue;
        std::wstring name = fd.cFileName;
        size_t dot = name.find_last_of(L'.');
        std::wstring ext = dot == std::wstring::npos ? L"" : ml::Lower(name.substr(dot));
        std::wstring want = ml::Lower(std::wstring(pattern).substr(1));     // "*.dll" -> ".dll", no 8.3 name matches
        if (ext != want) continue;
        out.push_back(subdir + name);
    } while (FindNextFileW(h, &fd));
    FindClose(h);
    return out;
}

// the files one folder level below subdir (subdir\*\pattern), for plugins\dinput8\<mod>\dinput8.dll
static std::vector<std::wstring> ListSubFolderFiles(const std::wstring& subdir, const wchar_t* pattern) {
    std::vector<std::wstring> out;
    std::wstring find = std::wstring(g_gameDir) + subdir + L"*";
    WIN32_FIND_DATAW fd;
    HANDLE h = FindFirstFileW(find.c_str(), &fd);
    if (h == INVALID_HANDLE_VALUE) return out;
    do {
        if (!(fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) || !wcscmp(fd.cFileName, L".") || !wcscmp(fd.cFileName, L"..")) continue;
        std::vector<std::wstring> in = ListFiles(subdir + fd.cFileName + L"\\", pattern);
        out.insert(out.end(), in.begin(), in.end());
    } while (FindNextFileW(h, &fd));
    FindClose(h);
    return out;
}

// ---------------------------------------------------------------- plugins
struct Plugin {
    std::wstring rel;
    int kind = ml::K_PLUGIN;
    std::string state = "pending";   // pending, loaded, failed, skipped, off
    DWORD error = 0;
    std::string note;
    HMODULE mod = NULL;
    bool initCalled = false;
    int mode = ml::LM_DEFAULT;        // another mod's dinput8.dll only: early, late or off
    bool wantChain = false;           // early because the player or the manifest asked: DirectInput8Create is chained through it
    const char* modeSource = "";     // who decided it: load_order.txt, outside_mods.ini, manifest, default
    bool chained = false;             // called by DirectInput8Create (early foreign proxies that loaded)
    bool crashed = false;
    const ml::PatchProxy* patchProxy = NULL;   // a foreign dinput8.dll that patches only when the game imports it (matched by sha256)
    std::string effect;               // what its patch did: patched, refused, failed, crashed, bad-image, needs-early. Empty for every other file
};
static std::vector<Plugin> g_plugins;
static volatile LONG g_phase = 0;          // 0 starting, 1 early done, 2 all done
static volatile LONG g_loaded = 0, g_failed = 0;

typedef void(__cdecl* PFN_Init)(int);
typedef void(__cdecl* PFN_DICreated)(void* directInput8, const GUID* riid);

// DirectInput objects created so far, handed to plugins that load later (AddRef'd so the pointer stays valid).
struct DIObj { void* obj; GUID iid; };
static DIObj g_di[8];
static int g_diCount = 0;

static void HandDI(Plugin& p) {
    if (!p.mod) return;
    PFN_DICreated cb = (PFN_DICreated)GetProcAddress(p.mod, "AOT3Plugin_DirectInputCreated");
    if (!cb) return;
    for (int i = 0; i < g_diCount && !p.crashed; i++) {
        Caught caught = {};
        bool crashed = false;
        SafeDICreated(cb, g_di[i].obj, &g_di[i].iid, &caught, &crashed);
        if (crashed) {
            p.crashed = true;
            p.note = "crashed in AOT3Plugin_DirectInputCreated, it gets no more calls";
            ReportCaught(Utf8(p.rel).c_str(), "AOT3Plugin_DirectInputCreated", caught);
        }
    }
}

static void WriteStatus() {
    std::string s = "{\n \"loader\": \"AOT3 Mod Loader\",\n \"version\": " + std::to_string(LOADER_VERSION) +
                    ",\n \"pid\": " + std::to_string(GetCurrentProcessId());
    SYSTEMTIME st;
    GetLocalTime(&st);
    char when[40];
    sprintf_s(when, "%04d-%02d-%02dT%02d:%02d:%02d", st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond);
    s += std::string(",\n \"written\": \"") + when + "\",\n \"entry\": \"" + (g_viaXaudio ? "XAudio2_9.dll" : "dinput8.dll") + "\",\n \"direct_input_hooked\": " +
         (g_diHooked ? "true" : "false") + ",\n \"phase\": \"" +
         (g_phase >= 2 ? "done" : g_phase == 1 ? "early" : "starting") + "\",\n \"settings\": \"" + ml::JsonEscape(g_settingsFrom) +
         "\",\n \"crash_dumps\": " + (g_dumpsReady ? "true" : "false") + ",\n \"plugins\": [";
    for (size_t i = 0; i < g_plugins.size(); i++) {
        const Plugin& p = g_plugins[i];
        s += std::string(i ? ",\n" : "\n") + "  {\"file\": \"" + ml::JsonEscape(Utf8(p.rel)) + "\", \"kind\": \"" + ml::KindName(p.kind) +
             "\", \"state\": \"" + p.state + "\", \"error\": " + std::to_string(p.error) + ", \"init\": " + (p.initCalled ? "true" : "false") +
             ", \"mode\": \"" + ml::ModeName(p.mode) + "\", \"mode_source\": \"" + p.modeSource + "\", \"chained\": " +
             (p.chained ? "true" : "false") + ", \"crashed\": " + (p.crashed ? "true" : "false") +
             ", \"effect\": \"" + p.effect + "\", \"note\": \"" + ml::JsonEscape(p.note) + "\"}";
    }
    s += g_plugins.empty() ? "]\n}\n" : "\n ]\n}\n";
    std::wstring path = std::wstring(g_gameDir) + L"aot3_modloader.status.json";
    std::wstring tmp = path + L".part";
    // A reader or a virus scanner may hold either file for a moment. Up to 200 ms, else the Mods tab keeps showing the old state.
    for (int tries = 0; tries < 10; tries++) {
        if (tries) Sleep(20);
        HANDLE f = CreateFileW(tmp.c_str(), GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL);
        if (f == INVALID_HANDLE_VALUE) continue;
        DWORD put = 0;
        BOOL ok = WriteFile(f, s.data(), (DWORD)s.size(), &put, NULL);
        CloseHandle(f);
        if (ok && MoveFileExW(tmp.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING)) return;
    }
    Log("the status file could not be written, error %lu", GetLastError());
}

// Foreign dinput8.dll files that run early: Fwd_DirectInput8Create calls them in this order. Filled in DllMain only, so the game's
// thread reads it without a lock. A file that crashed is marked and skipped from then on.
struct ChainEntry { size_t index; PFN_DirectInput8Create fn; volatile LONG crashed; };
static ChainEntry g_chain[16];
static int g_chainCount = 0;
static DWORD g_chainTls = TLS_OUT_OF_INDEXES;      // set while this thread is inside the chain: a proxy that reaches us again goes straight to System32

static int PatchFilterBridge(EXCEPTION_POINTERS* ep, void* c) { return CaptureException(ep, (Caught*)c); }

// A file that is in the table of ml::PatchProxies (matched by sha256 in Discover) loaded normally, so its C runtime started once and
// its DllMain, called with lpReserved NULL, did nothing. Now the two calls that DllMain would have made are made here: the gate of
// the file, then its patch, both with the game exe in rcx. Only while the loader is still in its own DllMain, because that is the
// moment the file's own DllMain would have run (before any other code of the game uses the bytes it changes).
static void RunPatchProxy(Plugin& p, HMODULE h) {
    const ml::PatchProxy& pp = *p.patchProxy;
    std::string name = Utf8(p.rel);
    if (p.mode != ml::LM_EARLY || g_phase != 0) {
        p.effect = "needs-early";
        p.note += std::string(p.note.empty() ? "" : ". ") + pp.name + " patches the game only when it runs before the game does. Put it directly in plugins or set it to early in the Mod Loader window";
        Log("patch proxy: %s (%s) loaded late, so its patch was not applied. It must load early, before the game runs", name.c_str(), pp.name);
        return;
    }
    Caught caught = {};
    ml::PatchResult r = ml::ApplyPatchProxy(h, pp, GetModuleHandleW(NULL), PatchFilterBridge, &caught);
    p.effect = ml::PatchOutcomeName(r.outcome);
    switch (r.outcome) {
    case ml::PP_APPLIED:
        Log("patch proxy: %s (%s) gate said yes, patch applied to the game", name.c_str(), pp.name);
        p.note += std::string(p.note.empty() ? "" : ". ") + "Mod Loader ran its patch and the game is patched";
        break;
    case ml::PP_REFUSED:
        Log("patch proxy: %s (%s) gate said no, this game file is not the build the patch was written for, nothing was changed", name.c_str(), pp.name);
        p.note += std::string(p.note.empty() ? "" : ". ") + "its check refused this game file, so nothing was changed";
        break;
    case ml::PP_FAILED:
        Log("patch proxy: %s (%s) gate said yes but the patch reported failure, it undoes its own steps", name.c_str(), pp.name);
        p.note += std::string(p.note.empty() ? "" : ". ") + "its patch reported a failure, so nothing was changed";
        break;
    case ml::PP_BAD_IMAGE:
        Log("patch proxy: %s (%s) does not look like the file that was checked, nothing was called", name.c_str(), pp.name);
        p.note += std::string(p.note.empty() ? "" : ". ") + "the loaded file is not the one that was checked, so its patch was not run";
        break;
    default:
        p.crashed = true;
        p.note = std::string("crashed in its ") + r.step + " while Mod Loader ran its patch, it gets no more calls";
        Log("patch proxy: %s (%s) crashed in its %s", name.c_str(), pp.name, r.step);
        ReportCaught(name.c_str(), r.step, caught);
        break;
    }
}

static void LoadOne(Plugin& p) {
    std::wstring full = std::wstring(g_gameDir) + p.rel;
    std::string name = Utf8(p.rel);
    // LOAD_WITH_ALTERED_SEARCH_PATH lets a plugin find DLLs that sit beside it. A plugin named dinput8.dll is loaded by full
    // path, so Windows keeps it apart from this loader, which has the same file name.
    Caught caught = {};
    bool crashed = false;
    InterlockedExchange(&g_vehHit, 0);
    g_vehThread = GetCurrentThreadId();
    PVOID veh = AddVectoredExceptionHandler(1, LoadVeh);
    HMODULE h = SafeLoadLibrary(full.c_str(), &caught, &crashed);
    DWORD loadError = h ? 0 : GetLastError();
    if (veh) RemoveVectoredExceptionHandler(veh);
    g_vehThread = 0;
    if (!h && !crashed && loadError == ERROR_DLL_INIT_FAILED && g_vehHit) { caught = g_vehCaught; crashed = true; }
    if (crashed) {
        p.state = "failed";
        p.crashed = true;
        p.error = loadError;
        char t[120];
        sprintf_s(t, "crashed while loading (exception 0x%08lx), left out for this start", caught.code);
        p.note = t;
        InterlockedIncrement(&g_failed);
        ReportCaught(name.c_str(), "its DllMain", caught);
        return;
    }
    if (!h) {
        p.state = "failed";
        p.error = loadError;
        InterlockedIncrement(&g_failed);
        Log("plugin failed to load: %s (%s), error %lu, going on", name.c_str(), ml::KindName(p.kind), p.error);
        return;
    }
    // p.mod is what the game's thread (Fwd_DirectInput8Create) looks at to hand a new DirectInput object to a plugin. It is set
    // under g_lock together with HandDI below, after AOT3Plugin_Init: before that a DirectInput object made meanwhile reached the
    // plugin during its init and then a second time from HandDI. Early plugins are set at once (DllMain, no DirectInput yet).
    if (p.kind == ml::K_EARLY) {
        EnterCriticalSection(&g_lock);
        p.mod = h;
        LeaveCriticalSection(&g_lock);
    }
    p.state = "loaded";
    InterlockedIncrement(&g_loaded);
    if (p.kind == ml::K_PROXY && p.patchProxy) RunPatchProxy(p, h);
    if (p.kind != ml::K_PROXY) {
        PFN_Init init = (PFN_Init)GetProcAddress(h, "AOT3Plugin_Init");
        if (init && p.kind != ml::K_EARLY) {
            SafeInit(init, LOADER_VERSION, &caught, &crashed);
            p.initCalled = !crashed;
            if (crashed) {
                p.crashed = true;
                p.note = "crashed in AOT3Plugin_Init, it stays loaded but gets no more calls";
                ReportCaught(name.c_str(), "AOT3Plugin_Init", caught);
            }
        }
    } else if (p.mode == ml::LM_EARLY && p.wantChain && !p.crashed && g_chainCount < 16) {
        PFN_DirectInput8Create create = (PFN_DirectInput8Create)GetProcAddress(h, "DirectInput8Create");
        if (create) {
            g_chain[g_chainCount].index = (size_t)(&p - &g_plugins[0]);
            g_chain[g_chainCount].fn = create;
            g_chain[g_chainCount].crashed = 0;
            g_chainCount++;
            p.chained = true;
        }
    }
    Log("plugin loaded: %s (%s)%s%s", name.c_str(), ml::KindName(p.kind), p.initCalled ? " (init called)" : "",
        p.chained ? " (chained into DirectInput8Create)" : "");
    EnterCriticalSection(&g_lock);
    p.mod = h;
    if (p.kind != ml::K_PROXY && !p.crashed) HandDI(p);
    LeaveCriticalSection(&g_lock);
}

static void Discover() {
    std::wstring orderText = ReadText(PluginsDir() + L"load_order.txt");
    std::vector<ml::OrderRule> rules = ml::ParseOrder(orderText);
    std::vector<ml::ModeRule> modes = ml::ParseModes(ReadText(PluginsDir() + L"outside_mods.ini"));
    std::vector<std::vector<std::wstring>> groups;
    groups.push_back(ListFiles(L"plugins\\", L"*.dll"));
    {   // plugins\dinput8\*.dll and plugins\dinput8\<mod>\*.dll: the folder for other mods' dinput8.dll files, any file name
        std::vector<std::wstring> d = ListFiles(L"plugins\\dinput8\\", L"*.dll");
        std::vector<std::wstring> sub = ListSubFolderFiles(L"plugins\\dinput8\\", L"*.dll");
        d.insert(d.end(), sub.begin(), sub.end());
        groups.push_back(d);
    }
    if (IniInt(L"asi", 1)) {
        groups.push_back(ListFiles(L"", L"*.asi"));
        groups.push_back(ListFiles(L"scripts\\", L"*.asi"));
        groups.push_back(ListFiles(L"plugins\\", L"*.asi"));
        groups.push_back(ListFiles(L"plugins\\asi\\", L"*.asi"));
    }
    std::vector<ml::Entry> order = ml::Order(groups, rules);
    for (const auto& r : rules) {
        bool hit = false;
        for (const auto& e : order) if (ml::RuleMatches(r, e.rel)) { hit = true; break; }
        if (!hit) Log("load_order.txt names %s%s, which is not in the plugin folders", r.off ? "-" : "", Utf8(r.name).c_str());
    }
    std::vector<uint8_t> bytes;
    for (const auto& e : order) {
        Plugin p;
        p.rel = e.rel;
        if (e.off) {
            p.state = "off";
            p.note = "switched off in load_order.txt";
            p.modeSource = "load_order.txt";
            // the kind is still read for the window and Support (a file that is off is not loaded)
            if (ReadAll(std::wstring(g_gameDir) + e.rel, bytes, kMaxPluginBytes)) {
                p.kind = ml::Classify(bytes.data(), bytes.size(), LOADER_MARKER, OLD_HOOK_MARKER);
                if (p.kind == ml::K_PROXY) p.mode = ml::LM_OFF;
            }
        } else if (!ReadAll(std::wstring(g_gameDir) + e.rel, bytes, kMaxPluginBytes)) {
            p.kind = ml::K_NOT_PE;
            p.state = "skipped";
            p.note = "could not be read, or larger than 64 MB";
        } else {
            p.kind = ml::Classify(bytes.data(), bytes.size(), LOADER_MARKER, OLD_HOOK_MARKER);
            if (p.kind == ml::K_OUR_LOADER) {
                int v = ml::MarkerVersion(bytes.data(), bytes.size(), LOADER_MARKER);
                p.state = "skipped";
                p.note = std::string("another copy of AOT3 Mod Loader") + (v >= 0 ? " (v" + std::to_string(v) + ")" : std::string()) +
                         ", skipped. Only the dinput8.dll beside AOT3.exe is the loader, delete this copy";
            }
            else if (p.kind == ml::K_OLD_HOOK) { p.state = "skipped"; p.note = "an old AOT3 Hook dinput8.dll, aot3_hook.dll replaces it"; }
            else if (p.kind == ml::K_NOT_PE) { p.state = "skipped"; p.note = "not a 64 bit DLL"; }
            else if (p.kind == ml::K_PROXY) {
                if (bytes.size() <= 4u * 1024 * 1024)       // the files the table knows are small, a big proxy costs no hashing time
                    p.patchProxy = ml::FindPatchProxy(ml::Sha256Hex(bytes.data(), bytes.size()), bytes.size());
                int fromPlayer = ml::ModeFromRules(modes, e.rel);
                int fromManifest = ml::ModeFromManifest(ReadText(std::wstring(g_gameDir) + ml::ManifestRel(e.rel)));
                ml::Resolved r = ml::ResolveMode(e.rel, false, fromPlayer, fromManifest);
                p.mode = r.mode;
                p.modeSource = r.source;
                p.wantChain = r.chain;
                if (r.mode == ml::LM_OFF) {
                    p.state = "off";
                    p.note = std::string("switched off in ") + r.source;
                } else if (r.mode == ml::LM_EARLY) {
                    p.note = r.chain ? "another mod's dinput8.dll: loaded before the game and called by DirectInput8Create, in the load order"
                                     : "another mod's dinput8.dll: loaded before the game as it always was (early by default), DirectInput is not routed through it. Choose \"Loads early (hooked into input)\" in the Mod Loader window to route it";
                } else {
                    p.note = "another mod's dinput8.dll: loaded late like a plugin (its DllMain runs after the game started, DirectInput is not "
                             "chained). Set it to early in the Mod Loader window if the mod must run before the game";
                }
            }
        }
        g_plugins.push_back(p);
    }
    Log("%u candidate files, load_order.txt %s", (unsigned)g_plugins.size(), orderText.empty() ? "absent" : "read");
    for (const auto& p : g_plugins)
        if (p.state != "pending") Log("not loaded: %s (%s), %s", Utf8(p.rel).c_str(), ml::KindName(p.kind), p.note.c_str());
    for (const auto& p : g_plugins)
        if (p.kind == ml::K_PROXY && p.state == "pending") Log("other mod's dinput8.dll: %s runs %s%s (decided by %s)", Utf8(p.rel).c_str(), ml::ModeName(p.mode), p.wantChain ? " and is chained into DirectInput8Create" : "", p.modeSource);
}

static DWORD WINAPI Worker(LPVOID) {
    if (g_crashDumps) { PrepareCrashDumps(); FlushPendingDumps(); }
    int delay = IniInt(L"delay_ms", 3000);
    if (delay < 0) delay = 0;
    if (delay > 60000) delay = 60000;
    Sleep((DWORD)delay);
    // early plugins get their init call here, outside the loader lock, before the rest load
    for (auto& p : g_plugins) {
        if (p.state != "loaded" || p.kind != ml::K_EARLY) continue;
        PFN_Init init = (PFN_Init)GetProcAddress(p.mod, "AOT3Plugin_Init");
        if (!init) continue;
        Caught caught = {};
        bool crashed = false;
        SafeInit(init, LOADER_VERSION, &caught, &crashed);
        if (crashed) {
            p.crashed = true;
            p.note = "crashed in AOT3Plugin_Init, it stays loaded but gets no more calls";
            ReportCaught(Utf8(p.rel).c_str(), "AOT3Plugin_Init", caught);
        } else { p.initCalled = true; Log("init called: %s", Utf8(p.rel).c_str()); }
    }
    for (auto& p : g_plugins) if (p.state == "pending") LoadOne(p);
    EnterCriticalSection(&g_lock);          // a chain crash on the game's thread marks its record under this lock (MarkChainCrash)
    InterlockedExchange(&g_phase, 2);
    WriteStatus();
    LeaveCriticalSection(&g_lock);
    Log("plugins done: %ld loaded, %ld failed", g_loaded, g_failed);
    return 0;
}

// ---------------------------------------------------------------- dinput8 forwarding
static HMODULE g_sys = NULL;

static FARPROC SysProc(const char* name) {
    if (!g_sys) {
        wchar_t sys[MAX_PATH];
        UINT n = GetSystemDirectoryW(sys, MAX_PATH);
        if (n == 0 || n >= MAX_PATH - 16) return NULL;
        wcscat_s(sys, L"\\dinput8.dll");
        g_sys = LoadLibraryW(sys);
        if (!g_sys) { Log("System32 dinput8.dll could not be loaded, error %lu", GetLastError()); return NULL; }
    }
    return GetProcAddress(g_sys, name);
}

// A chained file that crashed is "failed" and "crashed" in the status file, so the Mods tab shows it as failed (live round L24
// found it still "loaded"). Before the worker is done only the record changes, the worker's last write (under the same lock)
// picks it up. After that the file is written again here. Called before the dump is written, which takes a moment.
static void MarkChainCrash(size_t index, const char* why) {
    if (g_lockReady) EnterCriticalSection(&g_lock);
    Plugin& p = g_plugins[index];
    if (!p.crashed) {
        p.crashed = true;
        p.note = why;
        if (p.state == "loaded") { p.state = "failed"; InterlockedDecrement(&g_loaded); InterlockedIncrement(&g_failed); }
    }
    if (g_phase >= 2) WriteStatus();
    if (g_lockReady) LeaveCriticalSection(&g_lock);
}

// The chain. Every foreign dinput8.dll that runs early gets the game's DirectInput8Create call, in the load order. Such a file
// forwards to Windows' own dinput8.dll by itself (a patcher) or wraps what it gets (an input remapper), and it cannot be
// told about the next file, so the loader calls each one with the game's arguments:
//   - the first object that comes back is the game's (a file earlier in the order is outermost, and the loader's plugins
//     hook the object it returns),
//   - every later file is called as well so its hooks are in place (a mod that patches Windows' class tables works that
//     way), and the object it made is released,
//   - when the game passes an outer object (aggregation) only the first file is used,
//   - a file that crashes or fails is skipped, nothing comes back when all of them do and System32 answers as usual,
//   - a file that reaches this export again from inside its own call (it loaded "dinput8.dll" by bare name and got us)
//     goes straight to System32, so it cannot loop.
static HRESULT ChainCreate(HINSTANCE hinst, DWORD ver, REFIID riid, LPVOID* out, LPUNKNOWN outer, LONG call, bool* got) {
    void* first = NULL;
    HRESULT firstHr = E_FAIL;
    std::string summary;
    auto note = [&](const std::string& name, const char* what, unsigned long hr = 0) {
        if (call > 3) return;
        char t[64] = "";
        if (hr) sprintf_s(t, " 0x%lx", hr);
        summary += " " + name + " " + what + t + ",";
    };
    for (int i = 0; i < g_chainCount; i++) {
        ChainEntry& ce = g_chain[i];
        std::string name = Utf8(g_plugins[ce.index].rel);
        if (ce.crashed) continue;
        if (outer && first) break;
        void* obj = NULL;
        Caught caught = {};
        bool crashed = false;
        HRESULT hr = SafeCreate(ce.fn, hinst, ver, riid, &obj, outer, &caught, &crashed);
        if (crashed) {
            InterlockedExchange(&ce.crashed, 1);
            MarkChainCrash(ce.index, "crashed in DirectInput8Create, left out for the rest of this start");
            ReportCaught(name.c_str(), "DirectInput8Create", caught);
            summary += " " + name + " crashed,";
            continue;
        }
        if (FAILED(hr) || !obj) { note(name, "failed", (unsigned long)hr); continue; }
        if (!first) {
            first = obj;
            firstHr = hr;
            note(name, "gave the object");
        } else {
            bool relCrashed = false;
            SafeRelease(obj, &caught, &relCrashed);
            if (relCrashed) {
                InterlockedExchange(&ce.crashed, 1);
                MarkChainCrash(ce.index, "crashed in the Release of its DirectInput object, left out for the rest of this start");
                ReportCaught(name.c_str(), "Release of its DirectInput object", caught);
            }
            else note(name, "hooked in");
        }
    }
    if (!summary.empty()) Log("DirectInput8Create chain:%s", summary.c_str());
    if (!first) return E_FAIL;
    *out = first;
    *got = true;
    return firstHr;
}

extern "C" HRESULT WINAPI Fwd_DirectInput8Create(HINSTANCE hinst, DWORD ver, REFIID riid, LPVOID* out, LPUNKNOWN outer) {
    static volatile LONG calls = 0;
    LONG n = InterlockedIncrement(&calls);
    HRESULT hr = E_FAIL;
    bool got = false;
    if (g_chainCount > 0 && out && g_chainTls != TLS_OUT_OF_INDEXES && !TlsGetValue(g_chainTls)) {
        TlsSetValue(g_chainTls, (LPVOID)1);
        hr = ChainCreate(hinst, ver, riid, out, outer, n, &got);
        TlsSetValue(g_chainTls, NULL);
    }
    if (!got) {
        PFN_DirectInput8Create real = (PFN_DirectInput8Create)SysProc("DirectInput8Create");
        if (!real) return E_FAIL;
        hr = real(hinst, ver, riid, out, outer);
        if (n <= 3) Log("DirectInput8Create ver 0x%lx hr 0x%lx (System32)", ver, (unsigned long)hr);
    } else if (n <= 3) {
        Log("DirectInput8Create ver 0x%lx hr 0x%lx (through %d other mod%s)", ver, (unsigned long)hr, g_chainCount, g_chainCount == 1 ? "" : "s");
    }
    if (SUCCEEDED(hr) && out && *out && g_lockReady) {
        EnterCriticalSection(&g_lock);
        bool known = false;
        for (int i = 0; i < g_diCount; i++) if (g_di[i].obj == *out) known = true;
        if (!known && g_diCount < 8) {
            ((IUnknown*)*out)->AddRef();
            g_di[g_diCount].obj = *out;
            g_di[g_diCount].iid = riid;
            g_diCount++;
            for (auto& p : g_plugins) {
                if (!p.mod || p.kind == ml::K_PROXY || p.crashed) continue;
                PFN_DICreated cb = (PFN_DICreated)GetProcAddress(p.mod, "AOT3Plugin_DirectInputCreated");
                if (!cb) continue;
                Caught caught = {};
                bool crashed = false;
                SafeDICreated(cb, *out, &riid, &caught, &crashed);
                if (crashed) {
                    p.crashed = true;
                    p.note = "crashed in AOT3Plugin_DirectInputCreated, it gets no more calls";
                    if (g_phase >= 2) WriteStatus();      // before that the worker's last write has it
                    ReportCaught(Utf8(p.rel).c_str(), "AOT3Plugin_DirectInputCreated", caught);
                }
            }
        }
        LeaveCriticalSection(&g_lock);
    }
    return hr;
}

extern "C" HRESULT WINAPI Fwd_DllCanUnloadNow() { FARPROC f = SysProc("DllCanUnloadNow"); return f ? ((HRESULT(WINAPI*)())f)() : S_FALSE; }
extern "C" HRESULT WINAPI Fwd_DllGetClassObject(REFCLSID c, REFIID i, LPVOID* o) {
    FARPROC f = SysProc("DllGetClassObject");
    return f ? ((HRESULT(WINAPI*)(REFCLSID, REFIID, LPVOID*))f)(c, i, o) : E_FAIL;
}
extern "C" HRESULT WINAPI Fwd_DllRegisterServer() { FARPROC f = SysProc("DllRegisterServer"); return f ? ((HRESULT(WINAPI*)())f)() : E_FAIL; }
extern "C" HRESULT WINAPI Fwd_DllUnregisterServer() { FARPROC f = SysProc("DllUnregisterServer"); return f ? ((HRESULT(WINAPI*)())f)() : E_FAIL; }
extern "C" void* WINAPI Fwd_GetdfDIJoystick() { FARPROC f = SysProc("GetdfDIJoystick"); return f ? ((void*(WINAPI*)())f)() : NULL; }

// ---------------------------------------------------------------- API for plugins
extern "C" __declspec(dllexport) int __cdecl AOT3Loader_Version() { return LOADER_VERSION; }
extern "C" __declspec(dllexport) const wchar_t* __cdecl AOT3Loader_GameDir() { return g_gameDir; }
// state of a plugin by file name (relative "plugins\x.dll" or bare "x.dll"): 1 loaded, 0 not yet, -1 failed or skipped, -2 unknown
extern "C" __declspec(dllexport) int __cdecl AOT3Loader_PluginState(const wchar_t* name) {
    if (!name) return -2;
    ml::OrderRule r{ name, false };
    for (const auto& p : g_plugins) {
        if (!ml::RuleMatches(r, p.rel)) continue;
        return p.state == "loaded" ? 1 : p.state == "pending" ? 0 : -1;
    }
    return -2;
}

// ---------------------------------------------------------------- file mods (aot3mods\files, see filemods.h)
#include "filemods_win.h"
#include "xaudio2_entry.h"

static bool DirExists(const std::wstring& path) {
    DWORD a = GetFileAttributesW(path.c_str());
    return a != INVALID_FILE_ATTRIBUTES && (a & FILE_ATTRIBUTE_DIRECTORY);
}

// The second entry (loaded as XAudio2_9.dll): the game imports DirectInput8Create from Windows' dinput8.dll by name, so the loader
// points that one import at its own Fwd_DirectInput8Create. Plugins then get the DirectInput objects as with dinput8.dll.
static void HookDirectInputImport() {
    static void* realCreate = NULL;
    fmw::ImportHook hook = { "dinput8.dll", "DirectInput8Create", (void*)&Fwd_DirectInput8Create, &realCreate };
    int n = fmw::HookImports(GetModuleHandleW(NULL), &hook, 1);
    g_diHooked = n > 0;
    if (g_diHooked) Log("XAudio2_9.dll entry: the game's DirectInput8Create import now goes through the loader");
    else Log("XAudio2_9.dll entry: the game's DirectInput8Create import was not found, plugins that wrap DirectInput get nothing");
}

// base name of this DLL file, lower case
static std::wstring OwnBaseName(HINSTANCE hinst) {
    wchar_t own[MAX_PATH];
    DWORD n = GetModuleFileNameW(hinst, own, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) return std::wstring();
    const wchar_t* slash = wcsrchr(own, L'\\');
    return ml::Lower(std::wstring(slash ? slash + 1 : own));
}

BOOL WINAPI DllMain(HINSTANCE hinst, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_DETACH) fmw::FlushServed(true);
    if (reason != DLL_PROCESS_ATTACH) return TRUE;
    g_self = hinst;
    DisableThreadLibraryCalls(hinst);
    InitializeCriticalSection(&g_lock);
    g_lockReady = true;
    g_chainTls = TlsAlloc();
    DWORD n = GetModuleFileNameW(NULL, g_gameDir, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) { g_gameDir[0] = 0; return TRUE; }
    wchar_t* slash = wcsrchr(g_gameDir, L'\\');
    if (slash) slash[1] = 0;
    g_viaXaudio = OwnBaseName(hinst) == L"xaudio2_9.dll";
    // dinput8.dll and XAudio2_9.dll can both be the loader (the player or the repair tool may leave both): the first one in this
    // process does the work, the other only forwards. The mutex lives as long as the process.
    {
        wchar_t mname[64];
        swprintf_s(mname, L"Local\\AOT3ModLoader_%lu", GetCurrentProcessId());
        HANDLE once = CreateMutexW(NULL, FALSE, mname);
        bool second = once && GetLastError() == ERROR_ALREADY_EXISTS;
        if (second) {
            Log("%s: another copy of the loader already runs in this game, this one (%s) only forwards", kBanner,
                g_viaXaudio ? "XAudio2_9.dll" : "dinput8.dll");
            return TRUE;
        }
    }
    TrimLog();
    Log("%s (plugins in %s), entry %s", kBanner, Utf8(PluginsDir()).c_str(), g_viaXaudio ? "XAudio2_9.dll" : "dinput8.dll");
    g_crashDumps = Setting(L"CrashDump", L"EnableDumping", NULL, 1);
    g_fullDump = Setting(L"CrashDump", L"FullMemoryDump", NULL, 0);
    bool byCommand = DisabledByCommandLine();
    // file mods first: the game's import table is hooked here, before any of its own code runs (plugins do not matter for them)
    fmw::Install(byCommand);
    if (byCommand || !IniInt(L"enabled", 1)) {
        if (byCommand) Log("--disable-modloader on the command line: no plugin is loaded this time, DirectInput still works");
        else Log("EnablePlugins=0 (%s): no plugin is loaded, DirectInput still works", g_settingsFrom);
        InterlockedExchange(&g_phase, 2);
        WriteStatus();
        return TRUE;
    }
    Discover();
    // Nothing to load and no aot3mods folder: this is only a dinput8.dll that forwards DirectInput. No crash filter, no thread.
    if (g_plugins.empty() && !DirExists(std::wstring(g_gameDir) + L"aot3mods")) {
        Log("no plugin file and no aot3mods folder: only forwarding DirectInput to Windows, no crash filter and no thread");
        InterlockedExchange(&g_phase, 2);
        WriteStatus();
        return TRUE;
    }
    if (g_viaXaudio) HookDirectInputImport();
    for (auto& p : g_plugins)
        if (p.state == "pending" && (p.kind == ml::K_EARLY || (p.kind == ml::K_PROXY && p.mode == ml::LM_EARLY))) LoadOne(p);
    InterlockedExchange(&g_phase, 1);
    WriteStatus();
    // the thread starts running once Windows has finished loading the game's DLLs (the loader lock is free then)
    HANDLE t = CreateThread(NULL, 0, Worker, NULL, 0, NULL);
    if (t) CloseHandle(t);
    else { Log("could not start the plugin thread, error %lu", GetLastError()); InterlockedExchange(&g_phase, 2); WriteStatus(); }
    return TRUE;
}
