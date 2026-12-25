// AOT3 Mod Loader, file mods: the Windows side (rules in filemods.h). Included once by aot3_modloader.cpp, after Log, Utf8, ReadText
// and Setting. Everything here runs in DllMain, before the game's own code:
//   1. list aot3mods\files\<mod>\asset\..., read aot3mods\files\filemods.txt, keep the mods that are on,
//   2. for a mod's copy of a game archive: compare it with the game's archive entry by entry and write the entries that differ to
//      a patch archive in aot3mods\cache\filemods (kept while neither file changes), for [ArcEntries]: write them to one archive,
//   3. make the plan (filemods.h MakePlan), then hook seven imports of AOT3.exe by name (and MFCreateFile when imported), and
//   4. write aot3_filemods.status.json beside AOT3.exe. A served file is logged the first time the game opens it.
// With no aot3mods\files folder, no mod that is on, [FileMods] Enable=0 or --disable-modloader nothing is hooked.
// The hooks touch only paths under <game>\asset\ and only opens for reading. Any other call goes straight to Windows.
#pragma once
#include "filemods.h"

namespace fmw {

typedef HANDLE(WINAPI* PFN_CreateFileW)(LPCWSTR, DWORD, DWORD, LPSECURITY_ATTRIBUTES, DWORD, DWORD, HANDLE);
typedef HANDLE(WINAPI* PFN_CreateFileA)(LPCSTR, DWORD, DWORD, LPSECURITY_ATTRIBUTES, DWORD, DWORD, HANDLE);
typedef HANDLE(WINAPI* PFN_FindFirstFileW)(LPCWSTR, LPWIN32_FIND_DATAW);
typedef HANDLE(WINAPI* PFN_FindFirstFileExW)(LPCWSTR, FINDEX_INFO_LEVELS, LPVOID, FINDEX_SEARCH_OPS, LPVOID, DWORD);
typedef BOOL(WINAPI* PFN_FindNextFileW)(HANDLE, LPWIN32_FIND_DATAW);
typedef BOOL(WINAPI* PFN_FindClose)(HANDLE);
typedef DWORD(WINAPI* PFN_GetFileAttributesW)(LPCWSTR);
typedef HRESULT(WINAPI* PFN_MFCreateFile)(int, int, int, LPCWSTR, void**);

static PFN_CreateFileW g_CreateFileW = CreateFileW;
static PFN_CreateFileA g_CreateFileA = CreateFileA;
static PFN_FindFirstFileW g_FindFirstFileW = FindFirstFileW;
static PFN_FindFirstFileExW g_FindFirstFileExW = FindFirstFileExW;
static PFN_FindNextFileW g_FindNextFileW = FindNextFileW;
static PFN_FindClose g_FindClose = FindClose;
static PFN_GetFileAttributesW g_GetFileAttributesW = GetFileAttributesW;
static PFN_MFCreateFile g_MFCreateFile = NULL;

struct ModInfo {
    std::wstring name;
    bool on = true;
    bool listed = false;
    int planIndex = -1;           // index into the plan's mod list when on
    size_t files = 0;             // files under its asset\ folder
    size_t entryLines = 0;        // [ArcEntries] lines
    std::string state = "on";     // on, off, empty, failed
    std::string note;
};

static std::vector<ModInfo> g_mods;
static std::vector<std::wstring> g_onNames;
static fm::Plan g_plan;
static std::map<std::wstring, volatile LONG> g_served;    // one flag per redirect, made before the hooks, never resized
static std::set<std::wstring> g_dirs;                       // folders whose listing changes (a redirect or an extra name in it)
static std::vector<std::string> g_hooked;
static std::vector<std::string> g_notes;                    // things the status file and Support should know
static bool g_enabled = false, g_active = false;
static size_t g_gameLen = 0;
static CRITICAL_SECTION g_fmLock;                            // g_fresh only, held for a moment
static CRITICAL_SECTION g_writeLock;                        // one writer of the log lines and the status file at a time
static bool g_fmLockReady = false;
static HANDLE g_freshEvent = NULL;
struct Fresh { const fm::Redirect* r; SYSTEMTIME at; };
static std::vector<Fresh> g_fresh;                          // files the game opened for the first time, not yet in the log and status
static SRWLOCK g_findLock = SRWLOCK_INIT;
static std::set<void*> g_finds;                             // our own find handles (a listing with extra names)

static std::wstring GameRel(const std::wstring& rel) { return std::wstring(g_gameDir) + rel; }
static std::wstring FilesDir() { return std::wstring(g_gameDir) + L"aot3mods\\files\\"; }
static std::wstring CacheDir() { return std::wstring(g_gameDir) + L"aot3mods\\cache\\filemods\\"; }

static bool IsFile(const std::wstring& p) {
    DWORD a = GetFileAttributesW(p.c_str());
    return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY);
}

static std::wstring Stamp(const std::wstring& p) {
    WIN32_FILE_ATTRIBUTE_DATA a;
    if (!GetFileAttributesExW(p.c_str(), GetFileExInfoStandard, &a)) return L"missing";
    wchar_t b[96];
    swprintf_s(b, L"%lu:%lu:%lu:%lu", a.nFileSizeHigh, a.nFileSizeLow, a.ftLastWriteTime.dwHighDateTime, a.ftLastWriteTime.dwLowDateTime);
    return b;
}

// ---------------------------------------------------------------- reading files at an offset
struct RFile {
    HANDLE h = INVALID_HANDLE_VALUE;
    uint64_t size = 0;
    bool Open(const std::wstring& p) {
        h = CreateFileW(p.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, NULL);
        if (h == INVALID_HANDLE_VALUE) return false;
        LARGE_INTEGER s;
        if (!GetFileSizeEx(h, &s)) return false;
        size = (uint64_t)s.QuadPart;
        return true;
    }
    bool Read(uint64_t off, size_t n, std::vector<uint8_t>& out) {
        out.resize(n);
        if (n == 0) return true;
        if (off > size || n > size - off) return false;
        size_t done = 0;
        while (done < n) {
            OVERLAPPED ov = {};
            uint64_t at = off + done;
            ov.Offset = (DWORD)at;
            ov.OffsetHigh = (DWORD)(at >> 32);
            DWORD want = (DWORD)std::min<size_t>(n - done, 64u * 1024 * 1024), got = 0;
            if (!ReadFile(h, out.data() + done, want, &got, &ov) || got == 0) return false;
            done += got;
        }
        return true;
    }
    ~RFile() { if (h != INVALID_HANDLE_VALUE) CloseHandle(h); }
};

static bool ReadArcTable(RFile& f, std::vector<fm::ArcEntry>& out) {
    std::vector<uint8_t> h, t;
    uint32_t count = 0;
    uint64_t toff = 0;
    if (!f.Read(0, 0x20, h) || !fm::ArcHeader(h.data(), h.size(), f.size, &count, &toff)) return false;
    if (!f.Read(toff, (size_t)count * 0x20, t)) return false;
    return fm::ArcTable(t.data(), t.size(), count, f.size, out);
}

static bool HasArcMagic(const std::wstring& p) {
    RFile f;
    std::vector<uint8_t> h;
    return f.Open(p) && f.Read(0, 4, h) && fm::U32(h.data()) == fm::kArcMagic;
}

// ---------------------------------------------------------------- writing an archive into the cache
struct WFile {
    HANDLE h = INVALID_HANDLE_VALUE;
    std::wstring tmp, path;
    bool Create(const std::wstring& p) {
        path = p;
        tmp = p + L".part";
        h = CreateFileW(tmp.c_str(), GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
        return h != INVALID_HANDLE_VALUE;
    }
    bool Put(const void* d, size_t n) {
        const uint8_t* p = (const uint8_t*)d;
        while (n) {
            DWORD put = 0, want = (DWORD)std::min<size_t>(n, 64u * 1024 * 1024);
            if (!WriteFile(h, p, want, &put, NULL) || put == 0) return false;
            p += put;
            n -= put;
        }
        return true;
    }
    bool Pad(uint64_t at) {
        static const uint8_t zero[32] = {};
        size_t r = (size_t)(at & 0x1F);
        return r == 0 || Put(zero, 32 - r);
    }
    bool Finish() {
        CloseHandle(h);
        h = INVALID_HANDLE_VALUE;
        return MoveFileExW(tmp.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING) != 0;
    }
    ~WFile() { if (h != INVALID_HANDLE_VALUE) { CloseHandle(h); DeleteFileW(tmp.c_str()); } }
};

static bool EnsureCacheDir() {
    std::wstring a = std::wstring(g_gameDir) + L"aot3mods\\cache\\";
    CreateDirectoryW(a.c_str(), NULL);
    CreateDirectoryW(CacheDir().c_str(), NULL);
    DWORD at = GetFileAttributesW(CacheDir().c_str());
    return at != INVALID_FILE_ATTRIBUTES && (at & FILE_ATTRIBUTE_DIRECTORY);
}

static bool CachedHashes(const std::wstring& arc, const std::wstring& stampFile, const std::wstring& stamp, std::vector<uint64_t>& hashes) {
    if (ReadText(stampFile) != stamp) return false;
    RFile f;
    std::vector<fm::ArcEntry> t;
    if (!f.Open(arc) || !ReadArcTable(f, t)) return false;
    hashes.clear();
    for (auto& e : t) hashes.push_back(e.hash);
    return true;
}

static bool WriteStampFile(const std::wstring& p, const std::wstring& stamp) {
    std::string s = Utf8(stamp);
    WFile w;
    return w.Create(p) && w.Put(s.data(), s.size()) && w.Finish();
}

// The entries of a mod's copy of a game archive that differ from the game's archive, written as a patch archive. Returns false
// when the files cannot be read as archives (the caller then serves the copy whole).
static bool PatchArc(const std::wstring& modName, const fm::InFile& f, fm::InArc& out, std::string& why) {
    std::wstring stock = GameRel(f.rel);
    std::wstring name = fm::CacheTag(modName) + L"__" + fm::Sanitize(fm::LeafOf(f.rel)) + L".arc";
    std::wstring arc = CacheDir() + name, stampFile = arc + L".stamp";
    std::wstring stamp = L"filemods 1|" + Stamp(stock) + L"|" + Stamp(f.full);
    out.mod = f.mod;
    out.label = fm::LeafOf(f.full);
    out.full = arc;
    out.source = f.rel;
    if (CachedHashes(arc, stampFile, stamp, out.hashes)) return true;
    RFile s, m;
    std::vector<fm::ArcEntry> st, mt;
    if (!s.Open(stock) || !ReadArcTable(s, st)) { why = "the game's own archive could not be read"; return false; }
    if (!m.Open(f.full) || !ReadArcTable(m, mt)) { why = "the mod's archive could not be read as an archive"; return false; }
    DWORD t0 = GetTickCount();
    auto reader = [&](int side, const fm::ArcEntry& e, std::vector<uint8_t>& buf) { return (side ? m : s).Read(e.off, (size_t)e.size, buf); };
    std::vector<size_t> changed = fm::DiffEntries(st, mt, reader);
    std::vector<fm::ArcEntry> outT;
    for (size_t i : changed) outT.push_back({ mt[i].hash, mt[i].flag, mt[i].pad, mt[i].size, 0 });
    out.hashes.clear();
    for (auto& e : outT) out.hashes.push_back(e.hash);
    if (!EnsureCacheDir()) { why = "aot3mods\\cache\\filemods could not be made"; return false; }
    uint64_t total = 0;
    std::vector<uint8_t> head = fm::ArcLayout(outT, &total);
    WFile w;
    if (!w.Create(arc) || !w.Put(head.data(), head.size())) { why = "the patch archive could not be written"; return false; }
    std::vector<uint8_t> buf;
    for (size_t k = 0; k < changed.size(); k++) {
        const fm::ArcEntry& e = mt[changed[k]];
        if (!m.Read(e.off, (size_t)e.size, buf) || !w.Put(buf.data(), buf.size()) || !w.Pad(outT[k].off + e.size)) {
            why = "the patch archive could not be written";
            return false;
        }
    }
    if (!w.Finish() || !WriteStampFile(stampFile, stamp)) { why = "the patch archive could not be written"; return false; }
    size_t missing = 0;
    std::set<uint64_t> have;
    for (auto& e : mt) have.insert(e.hash);
    for (auto& e : st) if (!have.count(e.hash)) missing++;
    Log("file mods: %s: %s differs from the game's in %u of %u entries, patch archive %s made in %lu ms%s", Utf8(modName).c_str(),
        Utf8(f.rel).c_str(), (unsigned)changed.size(), (unsigned)mt.size(), Utf8(name).c_str(), GetTickCount() - t0,
        missing ? " (entries the mod's copy lacks stay as the game has them)" : "");
    return true;
}

// filemod.ini [ArcEntries]: single entries, as stored in an archive, into one archive in the cache.
static bool EntriesArc(const std::wstring& modName, int mod, const std::wstring& folder, const std::vector<fm::EntryLine>& lines,
                       fm::InArc& out, std::string& why) {
    std::wstring arc = CacheDir() + fm::CacheTag(modName) + L"__entries.arc", stampFile = arc + L".stamp";
    std::wstring stamp = L"filemods 1";
    std::vector<fm::ArcEntry> t;
    std::vector<std::wstring> paths;
    for (const auto& l : lines) {
        std::wstring p = folder + l.file;
        for (auto& c : p) if (c == L'/') c = L'\\';
        if (!IsFile(p) || l.file.find(L"..") != std::wstring::npos) { why = "an [ArcEntries] file is missing: " + Utf8(l.file); return false; }
        stamp += L"|" + fm::HexHash(l.hash) + L"=" + Stamp(p);
        paths.push_back(p);
        t.push_back({ l.hash, 0xFFFFFFFFu, 0, 0, 0 });
    }
    out.mod = mod;
    out.label = L"filemod.ini";
    out.full = arc;
    out.source = L"filemod.ini [ArcEntries]";
    if (CachedHashes(arc, stampFile, stamp, out.hashes)) return true;
    std::vector<std::vector<uint8_t>> data(paths.size());
    for (size_t i = 0; i < paths.size(); i++) {
        RFile r;
        if (!r.Open(paths[i]) || r.size > 512u * 1024 * 1024 || !r.Read(0, (size_t)r.size, data[i])) { why = "an [ArcEntries] file could not be read"; return false; }
        t[i].size = data[i].size();
    }
    if (!EnsureCacheDir()) { why = "aot3mods\\cache\\filemods could not be made"; return false; }
    uint64_t total = 0;
    std::vector<uint8_t> head = fm::ArcLayout(t, &total);
    WFile w;
    if (!w.Create(arc) || !w.Put(head.data(), head.size())) { why = "the entries archive could not be written"; return false; }
    for (size_t i = 0; i < data.size(); i++)
        if (!w.Put(data[i].data(), data[i].size()) || !w.Pad(t[i].off + t[i].size)) { why = "the entries archive could not be written"; return false; }
    if (!w.Finish() || !WriteStampFile(stampFile, stamp)) { why = "the entries archive could not be written"; return false; }
    out.hashes.clear();
    for (auto& e : t) out.hashes.push_back(e.hash);
    return true;
}

// ---------------------------------------------------------------- listing the mods
static void ListTree(const std::wstring& root, const std::wstring& sub, int depth, std::vector<std::wstring>& out) {
    if (depth > 16 || out.size() > 100000) return;
    WIN32_FIND_DATAW fd;
    HANDLE h = FindFirstFileW((root + sub + L"*").c_str(), &fd);
    if (h == INVALID_HANDLE_VALUE) return;
    do {
        if (!wcscmp(fd.cFileName, L".") || !wcscmp(fd.cFileName, L"..")) continue;
        if (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) ListTree(root, sub + fd.cFileName + L"\\", depth + 1, out);
        else out.push_back(sub + fd.cFileName);
    } while (FindNextFileW(h, &fd));
    FindClose(h);
}

static std::vector<std::wstring> ModFolders() {
    std::vector<std::wstring> out;
    WIN32_FIND_DATAW fd;
    HANDLE h = FindFirstFileW((FilesDir() + L"*").c_str(), &fd);
    if (h == INVALID_HANDLE_VALUE) return out;
    do {
        if (!(fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) || fd.cFileName[0] == L'.') continue;
        out.push_back(fd.cFileName);
    } while (FindNextFileW(h, &fd));
    FindClose(h);
    return out;
}

// ---------------------------------------------------------------- the hooks
static bool RelOf(const wchar_t* path, std::wstring& rel) {
    if (!path || !path[0] || !g_gameLen) return false;
    const wchar_t* p = path;
    if (!wcsncmp(p, L"\\\\?\\", 4) && p[4] && p[5] == L':') p += 4;
    wchar_t buf[1024];
    DWORD n = GetFullPathNameW(p, 1024, buf, NULL);
    if (n == 0 || n >= 1024 || n <= g_gameLen || _wcsnicmp(buf, g_gameDir, g_gameLen) != 0) return false;
    rel = fm::NormRel(buf + g_gameLen);
    return rel.compare(0, 6, L"asset\\") == 0;
}

static const fm::Redirect* FindRedirect(const std::wstring& rel) {
    auto it = g_plan.redirects.find(rel);
    return it == g_plan.redirects.end() ? NULL : &it->second;
}

static std::string ModName(int planIndex) {
    return planIndex >= 0 && planIndex < (int)g_onNames.size() ? Utf8(g_onNames[planIndex]) : std::string("?");
}

static void WriteFileModsStatus();

// On the game's own thread: a first open is only noted. A load can open thousands of files, so the log and the status file are
// written by ServedThread, four times a second at most.
static void Served(const fm::Redirect& r) {
    auto it = g_served.find(r.rel);
    if (it == g_served.end() || InterlockedExchange(&it->second, 1) != 0) return;
    Fresh f = { &r };
    GetLocalTime(&f.at);
    EnterCriticalSection(&g_fmLock);
    g_fresh.push_back(f);
    LeaveCriticalSection(&g_fmLock);
    SetEvent(g_freshEvent);
}

static void WriteServed(const std::vector<Fresh>& fresh) {
    std::string lines;
    for (const Fresh& f : fresh) {
        const fm::Redirect& r = *f.r;
        lines += LogTime(f.at) + "file mods: the game ";
        if (r.kind == "archive")
            lines += "mounts " + Utf8(fm::LeafOf(r.rel)) + ", " + std::to_string(r.entries) + (r.entries == 1 ? " entry" : " entries") +
                     " from " + ModName(r.mod) + " (" + Utf8(r.source) + ")\n";
        else
            lines += "reads " + Utf8(r.rel) + " from " + ModName(r.mod) +
                     (r.kind == "replace" ? " (in place of its own file)\n" : " (a file the game does not have)\n");
    }
    LogLines(lines.c_str());
    WriteFileModsStatus();
}

// Also called when the game crashes or ends, for the last moment. leaving: the other threads are gone and one may have held a lock, so
// nothing waits. An entry leaves the list only once it is written: a thread that ends in the middle loses none.
static void FlushServed(bool leaving) {
    if (!g_fmLockReady) return;
    bool mine = true;
    if (leaving) mine = TryEnterCriticalSection(&g_writeLock) != 0;
    else EnterCriticalSection(&g_writeLock);
    std::vector<Fresh> fresh;
    if (!leaving) EnterCriticalSection(&g_fmLock);
    if (!leaving || TryEnterCriticalSection(&g_fmLock)) {
        fresh = g_fresh;
        LeaveCriticalSection(&g_fmLock);
    }
    if (!fresh.empty()) {
        WriteServed(fresh);
        if (!leaving) {
            EnterCriticalSection(&g_fmLock);
            g_fresh.erase(g_fresh.begin(), g_fresh.begin() + fresh.size());
            LeaveCriticalSection(&g_fmLock);
        }
    }
    if (mine) LeaveCriticalSection(&g_writeLock);
}

static DWORD WINAPI ServedThread(LPVOID) {
    while (WaitForSingleObject(g_freshEvent, INFINITE) == WAIT_OBJECT_0) {
        Sleep(250);
        FlushServed(false);
    }
    return 0;
}

static bool ReadOnlyOpen(DWORD access, DWORD disp) {
    const DWORD writes = GENERIC_WRITE | GENERIC_ALL | FILE_WRITE_DATA | FILE_APPEND_DATA | FILE_WRITE_EA | FILE_WRITE_ATTRIBUTES |
                         DELETE | WRITE_DAC | WRITE_OWNER;
    return !(access & writes) && (disp == OPEN_EXISTING || disp == OPEN_ALWAYS);
}

// The plan's answer for a path, or NULL. Guarded: a fault in our code means "no override", never a crash of the game.
static const fm::Redirect* LookupInner(const wchar_t* path) {
    std::wstring rel;
    if (!RelOf(path, rel)) return NULL;
    return FindRedirect(rel);
}
static const fm::Redirect* Lookup(const wchar_t* path) {
    __try { return LookupInner(path); }
    __except (EXCEPTION_EXECUTE_HANDLER) { return NULL; }
}

static HANDLE WINAPI H_CreateFileW(LPCWSTR name, DWORD access, DWORD share, LPSECURITY_ATTRIBUTES sa, DWORD disp, DWORD flags, HANDLE tmpl) {
    const fm::Redirect* r = ReadOnlyOpen(access, disp) ? Lookup(name) : NULL;
    if (r) {
        HANDLE h = g_CreateFileW(r->full.c_str(), access, share, sa, disp, flags, tmpl);
        if (h != INVALID_HANDLE_VALUE) { Served(*r); return h; }
        Log("file mods: %s could not be opened (error %lu), the game reads its own file", Utf8(r->full).c_str(), GetLastError());
    }
    return g_CreateFileW(name, access, share, sa, disp, flags, tmpl);
}

static HANDLE WINAPI H_CreateFileA(LPCSTR name, DWORD access, DWORD share, LPSECURITY_ATTRIBUTES sa, DWORD disp, DWORD flags, HANDLE tmpl) {
    if (name && ReadOnlyOpen(access, disp)) {
        wchar_t w[1024];
        int n = MultiByteToWideChar(CP_ACP, 0, name, -1, w, 1024);
        const fm::Redirect* r = n > 0 ? Lookup(w) : NULL;
        if (r) {
            HANDLE h = g_CreateFileW(r->full.c_str(), access, share, sa, disp, flags, tmpl);
            if (h != INVALID_HANDLE_VALUE) { Served(*r); return h; }
        }
    }
    return g_CreateFileA(name, access, share, sa, disp, flags, tmpl);
}

static DWORD WINAPI H_GetFileAttributesW(LPCWSTR name) {
    const fm::Redirect* r = Lookup(name);
    if (r) {
        DWORD a = g_GetFileAttributesW(r->full.c_str());
        if (a != INVALID_FILE_ATTRIBUTES) return a;
    }
    return g_GetFileAttributesW(name);
}

static HRESULT WINAPI H_MFCreateFile(int access, int openMode, int flags, LPCWSTR url, void** out) {
    const fm::Redirect* r = (access == 1 && openMode == 0) ? Lookup(url) : NULL;     // MF_ACCESSMODE_READ, MF_OPENMODE_FAIL_IF_NOT_EXIST
    if (r) {
        HRESULT hr = g_MFCreateFile(access, openMode, flags, r->full.c_str(), out);
        if (SUCCEEDED(hr)) { Served(*r); return hr; }
    }
    return g_MFCreateFile(access, openMode, flags, url, out);
}

static void FillFromFile(WIN32_FIND_DATAW& fd, const std::wstring& full) {
    WIN32_FILE_ATTRIBUTE_DATA a;
    if (!GetFileAttributesExW(full.c_str(), GetFileExInfoStandard, &a)) return;
    fd.dwFileAttributes = a.dwFileAttributes;
    fd.ftCreationTime = a.ftCreationTime;
    fd.ftLastAccessTime = a.ftLastAccessTime;
    fd.ftLastWriteTime = a.ftLastWriteTime;
    fd.nFileSizeHigh = a.nFileSizeHigh;
    fd.nFileSizeLow = a.nFileSizeLow;
}

struct FindState { std::vector<WIN32_FIND_DATAW> items; size_t next = 1; };

// FindFirstFileW and FindFirstFileExW. An exact name with an override answers with the mod's file under the asked name. A
// wildcard in a folder the mods change lists the folder (Windows' answer), puts the mods' sizes on replaced files and adds the
// extra names, then hands the list out from our own handle. Returns false to let Windows answer.
static bool FindInner(const wchar_t* pat, bool ex, FINDEX_INFO_LEVELS level, FINDEX_SEARCH_OPS op, DWORD exFlags, WIN32_FIND_DATAW* fd, HANDLE* out) {
    std::wstring rel;
    if (!RelOf(pat, rel) || (ex && op != FindExSearchNameMatch)) return false;
    std::wstring leafPat = pat;                 // the leaf as the game wrote it, for the name we answer with
    size_t slash = leafPat.find_last_of(L"\\/");
    if (slash != std::wstring::npos) leafPat = leafPat.substr(slash + 1);
    if (!fm::HasWild(leafPat)) {
        const fm::Redirect* r = FindRedirect(rel);
        if (!r) return false;
        HANDLE h = ex ? g_FindFirstFileExW(r->full.c_str(), level, fd, op, NULL, exFlags) : g_FindFirstFileW(r->full.c_str(), fd);
        if (h == INVALID_HANDLE_VALUE) return false;
        wcsncpy_s(fd->cFileName, leafPat.c_str(), _TRUNCATE);
        fd->cAlternateFileName[0] = 0;
        *out = h;
        return true;
    }
    std::wstring dir = fm::DirOf(rel);
    if (!g_dirs.count(dir)) return false;
    FindState* st = new FindState();
    WIN32_FIND_DATAW one;
    HANDLE h = ex ? g_FindFirstFileExW(pat, level, &one, op, NULL, exFlags) : g_FindFirstFileW(pat, &one);
    DWORD err = h == INVALID_HANDLE_VALUE ? GetLastError() : 0;
    if (h != INVALID_HANDLE_VALUE) {
        do st->items.push_back(one); while (g_FindNextFileW(h, &one));
        g_FindClose(h);
    }
    std::vector<std::wstring> names;
    for (auto& it : st->items) {
        names.push_back(it.cFileName);
        const fm::Redirect* r = FindRedirect(dir + L"\\" + ml::Lower(it.cFileName));
        if (r && !(it.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) FillFromFile(it, r->full);
    }
    for (const auto& v : fm::ExtraFor(g_plan, dir, leafPat, names)) {
        WIN32_FIND_DATAW e = {};
        e.dwFileAttributes = FILE_ATTRIBUTE_ARCHIVE;
        FillFromFile(e, v.full);
        wcsncpy_s(e.cFileName, v.name.c_str(), _TRUNCATE);
        st->items.push_back(e);
    }
    if (st->items.empty()) {
        delete st;
        if (err) SetLastError(err);
        else SetLastError(ERROR_FILE_NOT_FOUND);
        *out = INVALID_HANDLE_VALUE;
        return true;
    }
    *fd = st->items[0];
    AcquireSRWLockExclusive(&g_findLock);
    g_finds.insert(st);
    ReleaseSRWLockExclusive(&g_findLock);
    *out = (HANDLE)st;
    return true;
}

static bool FindGuard(const wchar_t* pat, bool ex, FINDEX_INFO_LEVELS level, FINDEX_SEARCH_OPS op, DWORD exFlags, WIN32_FIND_DATAW* fd, HANDLE* out) {
    __try { return FindInner(pat, ex, level, op, exFlags, fd, out); }
    __except (EXCEPTION_EXECUTE_HANDLER) { return false; }
}

static HANDLE WINAPI H_FindFirstFileW(LPCWSTR pat, LPWIN32_FIND_DATAW fd) {
    HANDLE h;
    if (fd && FindGuard(pat, false, FindExInfoStandard, FindExSearchNameMatch, 0, fd, &h)) return h;
    return g_FindFirstFileW(pat, fd);
}

static HANDLE WINAPI H_FindFirstFileExW(LPCWSTR pat, FINDEX_INFO_LEVELS level, LPVOID data, FINDEX_SEARCH_OPS op, LPVOID filter, DWORD flags) {
    HANDLE h;
    if (data && !filter && (level == FindExInfoStandard || level == FindExInfoBasic) &&
        FindGuard(pat, true, level, op, flags, (WIN32_FIND_DATAW*)data, &h)) return h;
    return g_FindFirstFileExW(pat, level, data, op, filter, flags);
}

static FindState* OurFind(HANDLE h) {
    AcquireSRWLockShared(&g_findLock);
    bool ours = g_finds.count((void*)h) != 0;
    ReleaseSRWLockShared(&g_findLock);
    return ours ? (FindState*)h : NULL;
}

static BOOL WINAPI H_FindNextFileW(HANDLE h, LPWIN32_FIND_DATAW fd) {
    FindState* st = OurFind(h);
    if (!st) return g_FindNextFileW(h, fd);
    if (st->next >= st->items.size()) { SetLastError(ERROR_NO_MORE_FILES); return FALSE; }
    *fd = st->items[st->next++];
    return TRUE;
}

static BOOL WINAPI H_FindClose(HANDLE h) {
    AcquireSRWLockExclusive(&g_findLock);
    bool ours = g_finds.erase((void*)h) != 0;
    ReleaseSRWLockExclusive(&g_findLock);
    if (!ours) return g_FindClose(h);
    delete (FindState*)h;
    return TRUE;
}

// ---------------------------------------------------------------- import table
struct ImportHook { const char* dll; const char* name; void* hook; void** real; };

static int HookImports(HMODULE exe, ImportHook* hooks, int count) {
    BYTE* base = (BYTE*)exe;
    if (!base || *(WORD*)base != 0x5A4D) return 0;
    BYTE* nt = base + *(LONG*)(base + 0x3C);
    BYTE* opt = nt + 24;
    if (*(DWORD*)nt != 0x4550 || *(WORD*)opt != 0x20B) return 0;
    DWORD importRva = *(DWORD*)(opt + 112 + 8);
    if (!importRva) return 0;
    int done = 0;
    BYTE* desc = base + importRva;
    for (int d = 0; d < 512; d++) {
        DWORD origThunk = *(DWORD*)(desc + d * 20), nameRva = *(DWORD*)(desc + d * 20 + 12), firstThunk = *(DWORD*)(desc + d * 20 + 16);
        if (!origThunk && !nameRva && !firstThunk) break;
        if (!nameRva || !firstThunk) continue;
        const char* dll = (const char*)(base + nameRva);
        DWORD thunkRva = origThunk ? origThunk : firstThunk;
        for (int i = 0; i < 8192; i++) {
            ULONGLONG thunk = *(ULONGLONG*)(base + thunkRva + i * 8);
            if (!thunk) break;
            if (thunk & 0x8000000000000000ULL) continue;
            const char* fname = (const char*)(base + (DWORD)thunk + 2);
            for (int k = 0; k < count; k++) {
                if (_stricmp(dll, hooks[k].dll) || strcmp(fname, hooks[k].name)) continue;
                ULONGLONG* iat = (ULONGLONG*)(base + firstThunk + i * 8);
                if (*iat == (ULONGLONG)hooks[k].hook) break;
                DWORD old = 0, dummy = 0;
                if (!VirtualProtect(iat, 8, PAGE_READWRITE, &old)) break;
                *hooks[k].real = (void*)*iat;
                *iat = (ULONGLONG)hooks[k].hook;
                VirtualProtect(iat, 8, old, &dummy);
                g_hooked.push_back(hooks[k].name);
                done++;
                break;
            }
        }
    }
    return done;
}

// ---------------------------------------------------------------- status
static void WriteFileModsStatus() {
    std::string s = "{\n \"loader\": \"AOT3 Mod Loader\",\n \"what\": \"file mods\",\n \"version\": " + std::to_string(LOADER_VERSION) +
                    ",\n \"pid\": " + std::to_string(GetCurrentProcessId());
    SYSTEMTIME st;
    GetLocalTime(&st);
    char when[40];
    sprintf_s(when, "%04d-%02d-%02dT%02d:%02d:%02d", st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond);
    s += std::string(",\n \"written\": \"") + when + "\",\n \"enabled\": " + (g_enabled ? "true" : "false") +
         ",\n \"active\": " + (g_active ? "true" : "false") + ",\n \"hooked\": [";
    for (size_t i = 0; i < g_hooked.size(); i++) s += (i ? ", \"" : "\"") + g_hooked[i] + "\"";
    s += "],\n \"notes\": [";
    for (size_t i = 0; i < g_notes.size(); i++) s += (i ? ", \"" : "\"") + ml::JsonEscape(g_notes[i]) + "\"";
    s += "],\n \"mods\": [";
    for (size_t i = 0; i < g_mods.size(); i++) {
        const ModInfo& m = g_mods[i];
        s += std::string(i ? ",\n" : "\n") + "  {\"name\": \"" + ml::JsonEscape(Utf8(m.name)) + "\", \"on\": " + (m.on ? "true" : "false") +
             ", \"listed\": " + (m.listed ? "true" : "false") + ", \"position\": " + std::to_string(i + 1) + ", \"files\": " +
             std::to_string(m.files) + ", \"entry_lines\": " + std::to_string(m.entryLines) + ", \"state\": \"" + m.state +
             "\", \"note\": \"" + ml::JsonEscape(m.note) + "\"}";
    }
    s += g_mods.empty() ? "],\n \"overrides\": [" : "\n ],\n \"overrides\": [";
    bool first = true;
    for (const auto& kv : g_plan.redirects) {
        const fm::Redirect& r = kv.second;
        auto it = g_served.find(r.rel);
        bool served = it != g_served.end() && it->second;
        s += std::string(first ? "\n" : ",\n") + "  {\"path\": \"" + ml::JsonEscape(Utf8(r.rel)) + "\", \"mod\": \"" +
             ml::JsonEscape(ModName(r.mod)) + "\", \"kind\": \"" + r.kind + "\", \"source\": \"" + ml::JsonEscape(Utf8(r.source)) +
             "\", \"entries\": " + std::to_string(r.entries) + ", \"target\": \"" + ml::JsonEscape(Utf8(r.full)) + "\", \"served\": " +
             (served ? "true" : "false") + "}";
        first = false;
    }
    s += first ? "],\n \"archives\": [" : "\n ],\n \"archives\": [";
    for (size_t i = 0; i < g_plan.arcOrder.size(); i++) s += (i ? ", \"" : "\"") + ml::JsonEscape(Utf8(g_plan.arcOrder[i])) + "\"";
    s += "],\n \"conflicts\": [";
    for (size_t i = 0; i < g_plan.conflicts.size(); i++) {
        const fm::Conflict& c = g_plan.conflicts[i];
        s += std::string(i ? ",\n" : "\n") + "  {\"kind\": \"" + c.kind + "\", \"what\": \"" + ml::JsonEscape(Utf8(c.what)) + "\", \"count\": " +
             std::to_string(c.count) + ", \"first\": \"" + (c.kind == "entries" ? Utf8(fm::HexHash(c.firstHash)) : std::string()) +
             "\", \"mods\": [";
        for (size_t k = 0; k < c.mods.size(); k++) s += (k ? ", \"" : "\"") + ml::JsonEscape(ModName(c.mods[k])) + "\"";
        s += "], \"winner\": \"" + ml::JsonEscape(ModName(c.winner)) + "\"}";
    }
    s += g_plan.conflicts.empty() ? "]\n}\n" : "\n ]\n}\n";
    std::wstring path = std::wstring(g_gameDir) + L"aot3_filemods.status.json";
    std::wstring tmp = path + L".part";
    // shared: when the game ends in the middle of a write, the file is still open and the last write goes over it
    HANDLE f = CreateFileW(tmp.c_str(), GENERIC_WRITE, FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, CREATE_ALWAYS, 0, NULL);
    if (f == INVALID_HANDLE_VALUE) return;
    DWORD put = 0;
    BOOL ok = WriteFile(f, s.data(), (DWORD)s.size(), &put, NULL);
    CloseHandle(f);
    if (ok) MoveFileExW(tmp.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING);
}

// ---------------------------------------------------------------- start
static void PrepareInner() {
    std::vector<fm::OrderLine> lines = fm::ParseOrderFile(ReadText(FilesDir() + L"filemods.txt"));
    std::vector<fm::ModRef> order = fm::ResolveOrder(ModFolders(), lines);
    std::vector<fm::InFile> files;
    std::vector<fm::InArc> arcs;
    for (const auto& mr : order) {
        ModInfo mi;
        mi.name = mr.name;
        mi.on = mr.on;
        mi.listed = mr.listed;
        std::wstring folder = FilesDir() + mr.name + L"\\";
        std::vector<std::wstring> rels;
        ListTree(folder, L"", 0, rels);
        std::vector<std::wstring> served;
        for (const auto& r : rels) if (fm::Servable(fm::NormRel(r))) served.push_back(r);
        std::vector<fm::EntryLine> entryLines = fm::ParseEntryLines(ReadText(folder + L"filemod.ini"));
        mi.files = served.size();
        mi.entryLines = entryLines.size();
        if (!mr.on) { mi.state = "off"; mi.note = "switched off in filemods.txt"; g_mods.push_back(mi); continue; }
        if (served.empty() && entryLines.empty()) {
            mi.state = "empty";
            mi.note = "no file under an asset folder and no [ArcEntries], nothing to serve";
            g_mods.push_back(mi);
            continue;
        }
        int idx = (int)g_onNames.size();
        mi.planIndex = idx;
        g_onNames.push_back(mr.name);
        for (const auto& r : served) {
            fm::InFile f;
            f.mod = idx;
            f.rel = fm::NormRel(r);
            f.full = folder + r;
            f.inGame = IsFile(GameRel(f.rel));
            f.arcMagic = fm::DirOf(f.rel) == L"asset\\archive" && HasArcMagic(f.full);
            if (fm::IsArcReplace(f)) {
                fm::InArc a;
                std::string why;
                if (PatchArc(mr.name, f, a, why)) {
                    if (a.hashes.empty()) Log("file mods: %s: %s is the same as the game's, nothing to mount", Utf8(mr.name).c_str(), Utf8(f.rel).c_str());
                    arcs.push_back(a);
                    files.push_back(f);
                    continue;
                }
                Log("file mods: %s: %s is served whole (%s)", Utf8(mr.name).c_str(), Utf8(f.rel).c_str(), why.c_str());
                g_notes.push_back(Utf8(mr.name) + ": " + Utf8(f.rel) + " is served whole, " + why);
                f.arcMagic = false;
            } else if (fm::IsNewArc(f)) {
                RFile rf;
                fm::InArc a;
                a.mod = idx;
                a.label = fm::LeafOf(f.full);
                a.full = f.full;
                a.source = f.rel;
                std::vector<fm::ArcEntry> t;
                if (rf.Open(f.full) && ReadArcTable(rf, t)) {
                    for (auto& e : t) a.hashes.push_back(e.hash);
                    arcs.push_back(a);
                } else {
                    Log("file mods: %s: %s starts like an archive but its table cannot be read, left out", Utf8(mr.name).c_str(), Utf8(f.rel).c_str());
                    g_notes.push_back(Utf8(mr.name) + ": " + Utf8(f.rel) + " is not a readable archive, left out");
                }
            }
            files.push_back(f);
        }
        if (!entryLines.empty()) {
            fm::InArc a;
            std::string why;
            if (EntriesArc(mr.name, idx, folder, entryLines, a, why)) arcs.push_back(a);
            else {
                mi.state = "failed";
                mi.note = why;
                Log("file mods: %s: [ArcEntries] left out, %s", Utf8(mr.name).c_str(), why.c_str());
            }
        }
        g_mods.push_back(mi);
    }
    g_plan = fm::MakePlan(g_onNames, files, arcs);
    for (const auto& kv : g_plan.redirects) {
        g_served[kv.first] = 0;
        g_dirs.insert(fm::DirOf(kv.first));
    }
    for (const auto& kv : g_plan.extra) g_dirs.insert(kv.first);
    for (const auto& c : g_plan.conflicts) {
        std::string who;
        for (size_t k = 0; k < c.mods.size(); k++) who += (k ? ", " : "") + ModName(c.mods[k]);
        if (c.kind == "file") Log("file mods: conflict on %s between %s, %s wins (later in the load order)", Utf8(c.what).c_str(), who.c_str(), ModName(c.winner).c_str());
        else Log("file mods: conflict on %u archive entr%s (%s, first %s) between %s, %s wins (later in the load order)", (unsigned)c.count,
                 c.count == 1 ? "y" : "ies", Utf8(c.what).c_str(), Utf8(fm::HexHash(c.firstHash)).c_str(), who.c_str(), ModName(c.winner).c_str());
    }
}

static bool PrepareGuard() {
    __try { PrepareInner(); return true; }
    __except (EXCEPTION_EXECUTE_HANDLER) { return false; }
}

// Called from DllMain. off: --disable-modloader was given.
static void Install(bool off) {
    InitializeCriticalSection(&g_fmLock);
    InitializeCriticalSection(&g_writeLock);
    g_fmLockReady = true;
    g_freshEvent = CreateEventW(NULL, FALSE, FALSE, NULL);
    g_gameLen = wcslen(g_gameDir);
    DWORD at = GetFileAttributesW(FilesDir().c_str());
    bool folder = at != INVALID_FILE_ATTRIBUTES && (at & FILE_ATTRIBUTE_DIRECTORY);
    if (!folder) return;                                  // no aot3mods\files: no file mods, no status file, nothing hooked
    g_enabled = !off && Setting(L"FileMods", L"Enable", NULL, 1) != 0;
    if (!g_enabled) {
        Log("file mods: off (%s), the game reads only its own files", off ? "--disable-modloader" : "[FileMods] Enable=0");
        WriteFileModsStatus();
        return;
    }
    DWORD t0 = GetTickCount();
    if (!PrepareGuard()) {
        Log("file mods: preparing them failed, the game reads only its own files");
        g_notes.push_back("preparing the file mods failed, nothing is served");
        g_plan = fm::Plan();
        g_served.clear();
        g_dirs.clear();
        WriteFileModsStatus();
        return;
    }
    if (g_plan.redirects.empty()) {
        Log("file mods: %u mod folder%s, none on with files to serve, nothing hooked", (unsigned)g_mods.size(), g_mods.size() == 1 ? "" : "s");
        WriteFileModsStatus();
        return;
    }
    ImportHook hooks[] = {
        { "kernel32.dll", "CreateFileW", (void*)H_CreateFileW, (void**)&g_CreateFileW },
        { "kernel32.dll", "CreateFileA", (void*)H_CreateFileA, (void**)&g_CreateFileA },
        { "kernel32.dll", "FindFirstFileW", (void*)H_FindFirstFileW, (void**)&g_FindFirstFileW },
        { "kernel32.dll", "FindFirstFileExW", (void*)H_FindFirstFileExW, (void**)&g_FindFirstFileExW },
        { "kernel32.dll", "FindNextFileW", (void*)H_FindNextFileW, (void**)&g_FindNextFileW },
        { "kernel32.dll", "FindClose", (void*)H_FindClose, (void**)&g_FindClose },
        { "kernel32.dll", "GetFileAttributesW", (void*)H_GetFileAttributesW, (void**)&g_GetFileAttributesW },
        { "mfplat.dll", "MFCreateFile", (void*)H_MFCreateFile, (void**)&g_MFCreateFile },
    };
    int n = HookImports(GetModuleHandleW(NULL), hooks, (int)(sizeof(hooks) / sizeof(hooks[0])));
    g_active = n > 0;
    std::string names;
    for (auto& h : g_hooked) names += (names.empty() ? "" : " ") + h;
    size_t on = 0;
    for (auto& m : g_mods) if (m.state == "on") on++;
    Log("file mods: %u of %u mod%s on, %u override%s, %u archive%s mounted after the game's, %u conflict%s, ready in %lu ms. Hooked: %s",
        (unsigned)on, (unsigned)g_mods.size(), g_mods.size() == 1 ? "" : "s", (unsigned)g_plan.redirects.size(),
        g_plan.redirects.size() == 1 ? "" : "s", (unsigned)g_plan.arcOrder.size(), g_plan.arcOrder.size() == 1 ? "" : "s",
        (unsigned)g_plan.conflicts.size(), g_plan.conflicts.size() == 1 ? "" : "s", GetTickCount() - t0, names.empty() ? "nothing" : names.c_str());
    if (!g_active) g_notes.push_back("no file import of the game could be hooked, nothing is served");
    WriteFileModsStatus();
    HANDLE t = g_active ? CreateThread(NULL, 0, ServedThread, NULL, 0, NULL) : NULL;     // runs once the game's DLLs are loaded
    if (t) CloseHandle(t);
}

}  // namespace fmw
