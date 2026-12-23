/* AOT3 Launcher 0.3.0, a plugin of AOT3 Mod Loader (dinput8.dll).

   AOT3 Mod Loader loads every DLL in <game>\plugins about 3 seconds after the game starts and calls the exported
   AOT3Plugin_Init(int loaderVersion) once. (Up to 0.1.0 AOT3 Hook did this from <game>\aot3mods\plugins.) This plugin uses that call to start the AOT3 mods hidden, so a player does not start
   anything by hand:

       <pythonw of the runtime> <mods_dir>\aot3-launcher\aot3_supervisor.py run --game-pid <pid> --game-start <time>

   The supervisor started this way watches the game by that pid and creation time and stops every mod when the game is gone.
   The game never waits for this code: all of it runs on one short lived thread of its own, and it ends after one
   CreateProcess call. The supervisor refuses to start twice, so a second game start or a manual start is harmless.

   The download is extracted into the game folder, so this DLL sits in <game>\plugins and everything else is found by
   relative path, with nothing to set up (the older layout with this DLL in <game>\aot3mods\plugins still works):
       <game>\aot3mods\mods\aot3-launcher\aot3_supervisor.py     the supervisor, it starts every mod that is installed
       <game>\aot3mods\runtime\python\pythonw.exe                  the Python of the mods, bundled in the download

   launcher.ini beside this DLL is optional (UTF-8, every key optional). The download does not ship it, so an update never
   overwrites a player's own copy:
       [launcher]
       enabled=1
       mods_dir=D:\Somewhere\mods
   enabled=0 turns the plugin off. A relative mods_dir counts from this folder. Without mods_dir the mods are in
   ..\aot3mods\mods (or ..\mods in the older layout).

   The Python is the bundled one. Only when that is missing (a developer tree) does the plugin read runtime.json in the data
   folder (AOT3_DATA, or %LOCALAPPDATA%\AOT3Mods). No Python at all means nothing is started, a line goes to the log and
   setup-required.json is written, so AOT3 Support can say what to do.

   Log: aot3_launcher.log beside this DLL (cut back when it grows past 200 KB).
   Build: build_launcher.bat (Visual Studio 2022). Plain C, the C runtime linked in (/MT), nothing but kernel32 at run time. */
#define WIN32_LEAN_AND_MEAN
#define UNICODE
#define _UNICODE
#include <windows.h>
#include <stdio.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#define LAUNCHER_VERSION L"0.3.0"
#define PATHN 2048
#define MAX_FILE (1024 * 1024)

/* AOT3Launcher_Status() values */
#define ST_IDLE 0
#define ST_RUNNING 1     /* the supervisor process was created */
#define ST_DISABLED 2    /* launcher.ini says enabled=0 */
#define ST_FAILED 3      /* nothing was started, the log says why */

static HMODULE g_module = NULL;
static volatile LONG g_started = 0;
static volatile LONG g_status = ST_IDLE;
static wchar_t g_dir[PATHN];       /* the folder of this DLL, with a trailing backslash */
static wchar_t g_logpath[PATHN];

/* ---------------------------------------------------------------- log */
static void logw(const wchar_t* fmt, ...) {
    wchar_t msg[PATHN * 2];
    va_list ap;
    va_start(ap, fmt);
    _vsnwprintf_s(msg, _countof(msg), _TRUNCATE, fmt, ap);
    va_end(ap);
    if (!g_logpath[0]) return;
    SYSTEMTIME t;
    GetLocalTime(&t);
    wchar_t line[PATHN * 2 + 64];
    int n = _snwprintf_s(line, _countof(line), _TRUNCATE, L"%04d-%02d-%02d %02d:%02d:%02d %ls\r\n",
                         t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond, msg);
    if (n <= 0) return;
    char utf8[PATHN * 6 + 64];
    int m = WideCharToMultiByte(CP_UTF8, 0, line, n, utf8, (int)sizeof(utf8), NULL, NULL);
    if (m <= 0) return;
    HANDLE f = CreateFileW(g_logpath, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_ALWAYS,
                           FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) return;
    DWORD w = 0;
    WriteFile(f, utf8, (DWORD)m, &w, NULL);
    CloseHandle(f);
}

static void trim_log(void) {
    WIN32_FILE_ATTRIBUTE_DATA a;
    if (GetFileAttributesExW(g_logpath, GetFileExInfoStandard, &a) && a.nFileSizeHigh == 0 && a.nFileSizeLow > 200 * 1024)
        DeleteFileW(g_logpath);
}

/* ---------------------------------------------------------------- files and text */
static char* read_file(const wchar_t* path, DWORD* len_out) {
    HANDLE f = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING,
                           FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) return NULL;
    DWORD size = GetFileSize(f, NULL);
    if (size == INVALID_FILE_SIZE || size > MAX_FILE) { CloseHandle(f); return NULL; }
    char* buf = (char*)malloc((size_t)size + 2);
    if (!buf) { CloseHandle(f); return NULL; }
    DWORD got = 0;
    if (!ReadFile(f, buf, size, &got, NULL) || got != size) { free(buf); CloseHandle(f); return NULL; }
    CloseHandle(f);
    buf[size] = 0;
    buf[size + 1] = 0;
    if (len_out) *len_out = size;
    return buf;
}

static int file_exists(const wchar_t* path) {
    DWORD a = GetFileAttributesW(path);
    return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY);
}

static int dir_exists(const wchar_t* path) {
    DWORD a = GetFileAttributesW(path);
    return a != INVALID_FILE_ATTRIBUTES && (a & FILE_ATTRIBUTE_DIRECTORY);
}

static int utf8_to_wide(const char* s, wchar_t* out, int n) {
    int r = MultiByteToWideChar(CP_UTF8, 0, s, -1, out, n);
    if (r <= 0) { out[0] = 0; return 0; }
    return 1;
}

/* A file that starts with a UTF-16 byte order mark is converted to UTF-8 first. Returns a new buffer or NULL. */
static char* as_utf8(char* raw, DWORD len) {
    if (len >= 2 && (unsigned char)raw[0] == 0xFF && (unsigned char)raw[1] == 0xFE) {
        int n = WideCharToMultiByte(CP_UTF8, 0, (const wchar_t*)(raw + 2), (int)((len - 2) / 2), NULL, 0, NULL, NULL);
        char* out = (char*)malloc((size_t)n + 1);
        if (!out) return NULL;
        WideCharToMultiByte(CP_UTF8, 0, (const wchar_t*)(raw + 2), (int)((len - 2) / 2), out, n, NULL, NULL);
        out[n] = 0;
        return out;
    }
    char* out = (char*)malloc((size_t)len + 1);
    if (!out) return NULL;
    memcpy(out, raw, len + 1);
    if (len >= 3 && (unsigned char)out[0] == 0xEF && (unsigned char)out[1] == 0xBB && (unsigned char)out[2] == 0xBF)
        memmove(out, out + 3, len - 2);
    return out;
}

/* ---------------------------------------------------------------- launcher.ini */
static int ieq_n(const char* a, const char* b, size_t n) {
    for (size_t i = 0; i < n; i++) {
        char x = a[i], y = b[i];
        if (x >= 'A' && x <= 'Z') x += 32;
        if (y >= 'A' && y <= 'Z') y += 32;
        if (x != y) return 0;
        if (!x) return 1;
    }
    return 1;
}

/* Value of key in [launcher] (a key before any section counts too). Text is UTF-8. Returns 1 when found. */
static int ini_value(const char* text, const char* key, char* out, size_t outn) {
    size_t klen = strlen(key);
    int in_launcher = 1;
    const char* p = text;
    while (*p) {
        const char* e = p;
        while (*e && *e != '\n' && *e != '\r') e++;
        const char* s = p;
        while (s < e && (*s == ' ' || *s == '\t')) s++;
        if (s < e && *s == '[') {
            const char* close = memchr(s, ']', (size_t)(e - s));
            in_launcher = close && (size_t)(close - s) == 9 && ieq_n(s + 1, "launcher", 8);
        } else if (in_launcher && s < e && *s != ';' && *s != '#') {
            if ((size_t)(e - s) > klen && ieq_n(s, key, klen)) {
                const char* q = s + klen;
                while (q < e && (*q == ' ' || *q == '\t')) q++;
                if (q < e && *q == '=') {
                    q++;
                    while (q < e && (*q == ' ' || *q == '\t')) q++;
                    const char* v = e;
                    while (v > q && (v[-1] == ' ' || v[-1] == '\t')) v--;
                    if (v - q >= 2 && q[0] == '"' && v[-1] == '"') { q++; v--; }
                    size_t n = (size_t)(v - q);
                    if (n >= outn) n = outn - 1;
                    memcpy(out, q, n);
                    out[n] = 0;
                    return 1;
                }
            }
        }
        p = e;
        while (*p == '\n' || *p == '\r') p++;
    }
    return 0;
}

/* ---------------------------------------------------------------- runtime.json */
static int hexval(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static int put_utf8(char* out, size_t* n, size_t cap, unsigned long cp) {
    char tmp[4];
    int k;
    if (cp < 0x80) { tmp[0] = (char)cp; k = 1; }
    else if (cp < 0x800) { tmp[0] = (char)(0xC0 | (cp >> 6)); tmp[1] = (char)(0x80 | (cp & 0x3F)); k = 2; }
    else if (cp < 0x10000) { tmp[0] = (char)(0xE0 | (cp >> 12)); tmp[1] = (char)(0x80 | ((cp >> 6) & 0x3F)); tmp[2] = (char)(0x80 | (cp & 0x3F)); k = 3; }
    else { tmp[0] = (char)(0xF0 | (cp >> 18)); tmp[1] = (char)(0x80 | ((cp >> 12) & 0x3F)); tmp[2] = (char)(0x80 | ((cp >> 6) & 0x3F)); tmp[3] = (char)(0x80 | (cp & 0x3F)); k = 4; }
    if (*n + (size_t)k >= cap) return 0;
    memcpy(out + *n, tmp, (size_t)k);
    *n += (size_t)k;
    return 1;
}

static int hex4(const char* p, unsigned long* v) {
    unsigned long r = 0;
    for (int i = 0; i < 4; i++) {
        int h = hexval(p[i]);
        if (h < 0) return 0;
        r = r * 16 + (unsigned long)h;
    }
    *v = r;
    return 1;
}

/* The string value of "key" in a flat JSON object, as UTF-8. The text must look like one object, {...}. Returns 1 when found. */
static int json_string(const char* text, const char* key, char* out, size_t cap) {
    const char* a = text;
    while (*a == ' ' || *a == '\t' || *a == '\r' || *a == '\n') a++;
    if (*a != '{') return 0;
    const char* z = text + strlen(text);
    while (z > a && (z[-1] == ' ' || z[-1] == '\t' || z[-1] == '\r' || z[-1] == '\n')) z--;
    if (z <= a || z[-1] != '}') return 0;
    char needle[64];
    _snprintf_s(needle, sizeof(needle), _TRUNCATE, "\"%s\"", key);
    const char* p = strstr(a, needle);
    while (p) {
        const char* q = p + strlen(needle);
        while (*q == ' ' || *q == '\t' || *q == '\r' || *q == '\n') q++;
        if (*q == ':') {
            q++;
            while (*q == ' ' || *q == '\t' || *q == '\r' || *q == '\n') q++;
            if (*q != '"') return 0;
            q++;
            size_t n = 0;
            while (*q && *q != '"') {
                if (*q == '\\') {
                    q++;
                    unsigned long cp;
                    switch (*q) {
                    case '"': case '\\': case '/': cp = (unsigned char)*q; q++; break;
                    case 'b': cp = 8; q++; break;
                    case 'f': cp = 12; q++; break;
                    case 'n': cp = 10; q++; break;
                    case 'r': cp = 13; q++; break;
                    case 't': cp = 9; q++; break;
                    case 'u':
                        if (!hex4(q + 1, &cp)) return 0;
                        q += 5;
                        if (cp >= 0xD800 && cp < 0xDC00 && q[0] == '\\' && q[1] == 'u') {
                            unsigned long lo;
                            if (hex4(q + 2, &lo) && lo >= 0xDC00 && lo < 0xE000) {
                                cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                                q += 6;
                            }
                        }
                        break;
                    default: return 0;
                    }
                    if (!put_utf8(out, &n, cap, cp)) return 0;
                } else {
                    if (n + 1 >= cap) return 0;
                    out[n++] = *q++;
                }
            }
            if (*q != '"') return 0;
            out[n] = 0;
            return 1;
        }
        p = strstr(p + 1, needle);
    }
    return 0;
}

/* ---------------------------------------------------------------- setup-required.json */
static void data_dir(wchar_t* out, size_t n) {
    DWORD got = GetEnvironmentVariableW(L"AOT3_DATA", out, (DWORD)n);
    if (got > 0 && got < n) return;
    wchar_t base[PATHN];
    got = GetEnvironmentVariableW(L"LOCALAPPDATA", base, PATHN);
    if (got > 0 && got < PATHN) _snwprintf_s(out, n, _TRUNCATE, L"%ls\\AOT3Mods", base);
    else out[0] = 0;
}

/* The reason is plain ASCII text of this file, never a path or anything a player typed, so it needs no escaping. */
static void write_problem(const char* reason) {
    wchar_t data[PATHN], path[PATHN], tmp[PATHN];
    data_dir(data, PATHN);
    if (!data[0]) return;
    CreateDirectoryW(data, NULL);
    _snwprintf_s(path, PATHN, _TRUNCATE, L"%ls\\setup-required.json", data);
    _snwprintf_s(tmp, PATHN, _TRUNCATE, L"%ls\\setup-required.json.new", data);
    SYSTEMTIME t;
    GetLocalTime(&t);
    char body[1024];
    int n = _snprintf_s(body, sizeof(body), _TRUNCATE,
        "{\"format\": 1, \"written\": \"%04d-%02d-%02dT%02d:%02d:%02d\", \"writer\": \"launcher\", \"problems\": ["
        "{\"part\": \"launcher\", \"reason\": \"%s\", \"log_tail\": []}]}\n",
        t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond, reason);
    if (n <= 0) return;
    HANDLE f = CreateFileW(tmp, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) return;
    DWORD w = 0;
    BOOL ok = WriteFile(f, body, (DWORD)n, &w, NULL) && w == (DWORD)n;
    CloseHandle(f);
    if (ok) MoveFileExW(tmp, path, MOVEFILE_REPLACE_EXISTING);
    else DeleteFileW(tmp);
}

/* ---------------------------------------------------------------- environment and process */
static int is_dropped(const wchar_t* entry) {
    static const wchar_t* names[] = { L"PYTHONHOME=", L"PYTHONPATH=", L"PYTHONSTARTUP=" };
    for (int i = 0; i < 3; i++) {
        size_t n = wcslen(names[i]);
        if (_wcsnicmp(entry, names[i], n) == 0) return 1;
    }
    return 0;
}

/* The game's environment without the three variables that would override the runtime's own library folders. */
static wchar_t* clean_environment(void) {
    wchar_t* env = GetEnvironmentStringsW();
    if (!env) return NULL;
    size_t total = 0;
    for (const wchar_t* p = env; *p; p += wcslen(p) + 1) total += wcslen(p) + 1;
    wchar_t* out = (wchar_t*)malloc((total + 2) * sizeof(wchar_t));
    if (out) {
        wchar_t* w = out;
        for (const wchar_t* p = env; *p; p += wcslen(p) + 1) {
            if (is_dropped(p)) continue;
            size_t n = wcslen(p) + 1;
            memcpy(w, p, n * sizeof(wchar_t));
            w += n;
        }
        *w = 0;
        if (w == out) { out[1] = 0; }    /* an environment block ends with two NULs */
    }
    FreeEnvironmentStringsW(env);
    return out;
}

static int absolute_path(const wchar_t* p) {
    return (p[0] && p[1] == L':') || (p[0] == L'\\' && p[1] == L'\\');
}

/* ---------------------------------------------------------------- the launch */
static void launch(void) {
    wchar_t ini_path[PATHN];
    _snwprintf_s(ini_path, PATHN, _TRUNCATE, L"%ls" L"launcher.ini", g_dir);
    char mods8[PATHN * 3] = "";
    int enabled = 1;
    DWORD len = 0;
    char* raw = read_file(ini_path, &len);
    if (raw) {
        char* text = as_utf8(raw, len);
        free(raw);
        if (text) {
            char v[64];
            if (ini_value(text, "enabled", v, sizeof(v))) {
                if (!_stricmp(v, "0") || !_stricmp(v, "false") || !_stricmp(v, "no") || !_stricmp(v, "off")) enabled = 0;
            }
            ini_value(text, "mods_dir", mods8, sizeof(mods8));
            free(text);
        }
    } else {
        logw(L"no launcher.ini beside the plugin, using the defaults (%ls)", ini_path);
    }
    if (!enabled) {
        logw(L"launcher.ini says enabled=0, the mods are not started");
        InterlockedExchange(&g_status, ST_DISABLED);
        return;
    }
    wchar_t mods[PATHN];
    if (!mods8[0]) {
        /* the layout of the download: <game>\plugins beside <game>\aot3mods\mods, or the older <game>\aot3mods\plugins */
        wchar_t probe[PATHN];
        _snwprintf_s(probe, PATHN, _TRUNCATE, L"%ls..\\aot3mods\\mods\\aot3-launcher\\aot3_supervisor.py", g_dir);
        strcpy_s(mods8, sizeof(mods8), file_exists(probe) ? "..\\aot3mods\\mods" : "..\\mods");
    }
    if (!utf8_to_wide(mods8, mods, PATHN)) {
        logw(L"mods_dir in launcher.ini cannot be read, nothing started");
        write_problem("The mods_dir line in launcher.ini cannot be read. Delete launcher.ini, or extract the Mod Loader download over the game folder again.");
        InterlockedExchange(&g_status, ST_FAILED);
        return;
    }
    if (!absolute_path(mods)) {
        wchar_t joined[PATHN];
        _snwprintf_s(joined, PATHN, _TRUNCATE, L"%ls%ls", g_dir, mods);
        wcscpy_s(mods, PATHN, joined);
    }
    size_t ml = wcslen(mods);
    while (ml > 3 && (mods[ml - 1] == L'\\' || mods[ml - 1] == L'/')) mods[--ml] = 0;
    wchar_t companions[PATHN], script[PATHN];
    _snwprintf_s(companions, PATHN, _TRUNCATE, L"%ls\\aot3-launcher", mods);       /* the supervisor lives in this mod's own folder */
    _snwprintf_s(script, PATHN, _TRUNCATE, L"%ls\\aot3_supervisor.py", companions);
    if (!file_exists(script)) {
        logw(L"the mods are not where launcher.ini says: %ls is missing", script);
        write_problem("The AOT3 mods folder is incomplete. Close the game and extract the Mod Loader download over the game folder again.");
        InterlockedExchange(&g_status, ST_FAILED);
        return;
    }

    /* the Python of the mods: the one bundled in the download, <game>\aot3mods\runtime\python, found by relative path */
    wchar_t data[PATHN], rt_path[PATHN], pyw[PATHN] = L"", py[PATHN] = L"", bundled_w[PATHN], bundled[PATHN];
    _snwprintf_s(bundled_w, PATHN, _TRUNCATE, L"%ls..\\aot3mods\\runtime\\python\\pythonw.exe", g_dir);
    _snwprintf_s(bundled, PATHN, _TRUNCATE, L"%ls..\\aot3mods\\runtime\\python\\python.exe", g_dir);
    if (!file_exists(bundled_w) && !file_exists(bundled)) {                  /* the older layout, this DLL in aot3mods\plugins */
        _snwprintf_s(bundled_w, PATHN, _TRUNCATE, L"%ls..\\runtime\\python\\pythonw.exe", g_dir);
        _snwprintf_s(bundled, PATHN, _TRUNCATE, L"%ls..\\runtime\\python\\python.exe", g_dir);
    }
    const wchar_t* exe = NULL;
    if (file_exists(bundled_w)) exe = bundled_w;
    else if (file_exists(bundled)) exe = bundled;
    rt_path[0] = 0;
    if (!exe) {
        /* a developer tree has no bundled runtime: runtime.json in the data folder may name one */
        data_dir(data, PATHN);
        _snwprintf_s(rt_path, PATHN, _TRUNCATE, L"%ls\\runtime.json", data);
        raw = data[0] ? read_file(rt_path, &len) : NULL;
        if (raw) {
            char* text = as_utf8(raw, len);
            free(raw);
            char v[PATHN * 3];
            if (text) {
                if (json_string(text, "pythonw", v, sizeof(v))) utf8_to_wide(v, pyw, PATHN);
                if (json_string(text, "python", v, sizeof(v))) utf8_to_wide(v, py, PATHN);
                free(text);
            }
        }
        if (pyw[0] && absolute_path(pyw) && file_exists(pyw)) exe = pyw;
        else if (py[0] && absolute_path(py) && file_exists(py)) exe = py;
    }
    if (!exe) {
        logw(L"no Python found: not %ls, and no usable runtime.json in %ls, nothing started", bundled_w, rt_path);
        write_problem("The mods have no Python. Close the game and extract the Mod Loader download over the game folder again.");
        InterlockedExchange(&g_status, ST_FAILED);
        return;
    }

    FILETIME created, exited, kernel, user;
    ULONGLONG start = 0;
    if (GetProcessTimes(GetCurrentProcess(), &created, &exited, &kernel, &user))
        start = ((ULONGLONG)created.dwHighDateTime << 32) | created.dwLowDateTime;
    DWORD pid = GetCurrentProcessId();

    wchar_t cmd[PATHN * 3];
    _snwprintf_s(cmd, _countof(cmd), _TRUNCATE, L"\"%ls\" \"%ls\" run --game-pid %lu --game-start %llu", exe, script,
                 (unsigned long)pid, (unsigned long long)start);
    wchar_t* env = clean_environment();
    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof(si));
    ZeroMemory(&pi, sizeof(pi));
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;
    DWORD flags = CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT;
    BOOL ok = CreateProcessW(exe, cmd, NULL, NULL, FALSE, flags, env, companions, &si, &pi);
    DWORD err = ok ? 0 : GetLastError();
    free(env);
    if (!ok) {
        logw(L"could not start the mods (error %lu): %ls", (unsigned long)err, cmd);
        write_problem("The mods could not be started from their Python. Close the game and extract the Mod Loader download over the game folder again.");
        InterlockedExchange(&g_status, ST_FAILED);
        return;
    }
    logw(L"started the mods, supervisor pid %lu, game pid %lu, game start %llu, python %ls", (unsigned long)pi.dwProcessId,
         (unsigned long)pid, (unsigned long long)start, exe);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    InterlockedExchange(&g_status, ST_RUNNING);
}

static DWORD WINAPI LauncherThread(LPVOID unused) {
    (void)unused;
    launch();
    return 0;
}

/* ---------------------------------------------------------------- exports */
__declspec(dllexport) void __cdecl AOT3Plugin_Init(int hookVersion) {
    if (InterlockedExchange(&g_started, 1)) return;
    wchar_t self[PATHN];
    DWORD n = GetModuleFileNameW(g_module, self, PATHN);
    if (n == 0 || n >= PATHN) return;
    wchar_t* slash = wcsrchr(self, L'\\');
    if (!slash) return;
    slash[1] = 0;
    wcscpy_s(g_dir, PATHN, self);
    _snwprintf_s(g_logpath, PATHN, _TRUNCATE, L"%ls" L"aot3_launcher.log", g_dir);
    trim_log();
    logw(L"AOT3 Launcher " LAUNCHER_VERSION L" loaded by AOT3 Mod Loader v%d", hookVersion);
    HANDLE t = CreateThread(NULL, 0, LauncherThread, NULL, 0, NULL);
    if (t) CloseHandle(t);
    else { logw(L"could not create the launcher thread"); InterlockedExchange(&g_status, ST_FAILED); }
}

__declspec(dllexport) int __cdecl AOT3Launcher_Status(void) { return (int)g_status; }
__declspec(dllexport) int __cdecl AOT3Launcher_Version(void) { return 1; }

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        g_module = inst;
        DisableThreadLibraryCalls(inst);
    }
    return TRUE;
}
