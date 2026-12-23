// AOT3 found sites: what the search (sitefind.h) found, for the plugin that searched and as a text file for AOT3 Game State and AOT3 Voice.
// Used only when AOT3.exe is NOT the game build the tables were made from. Identical copy in both source folders, like siteguard.h.
//
// AOT3 Hook (before the game's own code runs) and the AOT3 AI plugin each search for themselves, every start. The file is output only: no
// plugin ever takes an address from it, because nothing in the running game would tell a wrong one from a right one. It goes into the data
// folder (AOT3_DATA or %LOCALAPPDATA%\AOT3Mods) as found-sites-<PE stamp>-<table id>.txt, names the exe it was made for (headers, file size
// and write time) and ends with a hash of itself. The Python side reads it, but works out every global again from the code of the running
// game before it uses one: the "proof" lines say which functions name the global and where they are now, found_proofs.py what they look like.
#pragma once
#include "sitefind.h"

#define FB_MAX_SITES 48
#define FB_MAX_ADDRS 24
#define FB_MAX_BYTES 96
#define FB_TEXT_MAX (64 * 1024)
#define FB_PROOFS 8               // functions written for each address, make_sites.py takes the same ones

struct FbSite { char name[32]; uint32_t rva; int len; bool ptrs; uint8_t bytes[FB_MAX_BYTES]; };
struct FbAddr { char name[32]; uint32_t rva; };
struct FbFeature { char name[40]; bool on; char why[200]; };
struct FoundBuild {
    bool have;                       // a result is here (which may still say that everything is off)
    int found, units, featuresOn, features;
    char why[160];                   // when the search could not run at all
    int nsites; FbSite sites[FB_MAX_SITES];
    int naddrs; FbAddr addrs[FB_MAX_ADDRS];
    int nfeatures; FbFeature feature[SF_MAX_FEATURES];
};

static inline uint64_t FbHash(const void* data, size_t n, uint64_t h = 0xCBF29CE484222325ull) {
    const uint8_t* p = (const uint8_t*)data;
    for (size_t i = 0; i < n; i++) h = (h ^ p[i]) * 0x100000001B3ull;
    return h;
}

struct FbText { char* at; size_t len, cap; bool ok; };
static inline void FbPut(FbText* t, const char* fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(t->at + t->len, t->cap - t->len, fmt, ap);
    va_end(ap);
    if (n < 0 || (size_t)n >= t->cap - t->len) { t->ok = false; return; }
    t->len += (size_t)n;
}

// "exe ..." line: which exe a result belongs to. The headers come from memory, size and write time from the file on disk (a patcher that
// changes the file starts a new search). False when the image has no readable headers.
static inline bool FbIdentity(const SiteImage& im, uint64_t fileSize, uint64_t fileTime, char* out, size_t n, uint32_t* stamp) {
    if (!im.mem || im.size < 0x1000 || im.mem[0] != 'M' || im.mem[1] != 'Z') return false;
    uint32_t nt = SiteU32(im.mem + 0x3C);
    if (nt < 0x40 || nt > 0x400 || memcmp(im.mem + nt, "PE\0\0", 4) != 0) return false;
    uint32_t nsec = SiteU16(im.mem + nt + 6);
    uint64_t table = (uint64_t)nt + 24 + SiteU16(im.mem + nt + 20);
    if (nsec > 96 || table + (uint64_t)nsec * 40 > 0x1000) return false;
    uint64_t h = 0xCBF29CE484222325ull;
    for (uint32_t i = 0; i < nsec; i++) h = FbHash(im.mem + table + i * 40, 16, h);          // name, size and address of each section
    *stamp = SiteU32(im.mem + nt + 8);
    snprintf(out, n, "exe stamp=%08x entry=%x image=%x sections=%016llx size=%llu mtime=%llu", *stamp, SiteU32(im.mem + nt + 40),
             SiteU32(im.mem + nt + 80), (unsigned long long)h, (unsigned long long)fileSize, (unsigned long long)fileTime);
    return true;
}

// The result as text, the same for the same exe whoever searched. Returns the length, 0 when it does not fit.
static inline size_t FbWrite(const SfTable& t, const SiteImage& im, const SfResult& r, const char* identity, char* out, size_t cap) {
    FbText x = { out, 0, cap, true };
    char b[24];
    FbPut(&x, "AOT3 found sites 1\ntable %016llx\n%s\n", (unsigned long long)t.id, identity);
    FbPut(&x, "result found=%d units=%d conflicts=%d disorder=%d move=%d on=%d features=%d functions=%u\n", r.found, t.nunits, r.conflicts, r.disorder,
          r.plainMove ? 1 : 0, r.featuresOn, t.nfeatures, r.functions);
    if (r.why[0]) FbPut(&x, "why %s\n", r.why);
    for (int i = 0; i < t.nfeatures; i++) FbPut(&x, "feature %s %s %s\n", t.features[i].name, r.features[i].on ? "on" : "off", r.features[i].on ? "" : r.ran ? r.features[i].why : r.why);
    for (int i = 0; i < t.naddrs; i++) {
        const SfTargetResult& v = r.targets[t.addrs[i].target];
        FbPut(&x, "addr %s 0x%x votes=%d\n", t.addrs[i].name, v.conflict || v.votes < t.targets[t.addrs[i].target].need ? 0 : v.rva, v.votes);
        int shown = 0;
        for (int k = 0; k < t.nunits && shown < FB_PROOFS; k++) {
            const SfUnit& u = t.units[k];
            bool names = false;
            for (int q = 0; q < u.ops && !names; q++) names = t.ops[u.op0 + q].kind != SF_WILD && t.ops[u.op0 + q].target == t.addrs[i].target;
            if (!names) continue;
            shown++;
            if (r.units[k].state == SFU_FOUND) FbPut(&x, "proof %s 0x%x 0x%x\n", t.addrs[i].name, u.rva, r.units[k].rva);
        }
    }
    for (int i = 0; i < t.nsites; i++) {
        const SfSite& s = t.sites[i];
        uint32_t rva = SfSiteRva(t, r, s);
        if (rva && (uint64_t)rva + s.len > im.size) rva = 0;
        FbPut(&x, "site %s 0x%x %d %s ", s.name, rva, s.len, s.ptrs ? "ptrs" : "code");
        for (int k = 0; rva && k < s.len; k++) {
            uint8_t v = im.mem[rva + k];
            const SfUnit* u = s.inUnit ? &t.units[s.index] : nullptr;
            for (int q = 0; u && q < u->ops; q++) {         // the bytes our own patches change are left out: they differ with who looks first
                const SfOp& o = t.ops[u->op0 + q];
                if (o.kind == SF_WILD && s.off + k >= o.off && s.off + k < o.off + o.tail) v = 0;
            }
            if (s.ptrs) { uint64_t p = SiteU64(im.mem + rva + k / 8 * 8) - im.ptrBase; v = (uint8_t)(p >> (8 * (k % 8))); }
            FbPut(&x, "%02x", v);
        }
        FbPut(&x, "\n");
    }
    // for whoever reads the file after a real update: which functions are not the ones they were
    int shown = 0;
    for (int i = 0; i < t.nunits && r.ran && shown < 40; i++) {
        if (r.units[i].state == SFU_FOUND) continue;
        FbPut(&x, "missing %s %s\n", SfUnitName(t, i, b, sizeof(b)), SfUnitWhy(r.units[i]));
        shown++;
    }
    for (int i = 0; i < t.ntargets && shown < 40; i++) {
        if (!r.targets[i].conflict) continue;
        FbPut(&x, "contradiction %s\n", SfTargetName(t, i, b, sizeof(b)));
        shown++;
    }
    if (!x.ok) return 0;
    FbPut(&x, "end %016llx\n", (unsigned long long)FbHash(out, x.len));
    return x.ok ? x.len : 0;
}

static inline int FbHex(char c) { return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1; }

// Reads a result. False (nothing usable) when it is not whole, or was made by another table or for another exe.
static inline bool FbRead(const char* text, size_t len, uint64_t tableId, const char* identity, FoundBuild* out) {
    memset(out, 0, sizeof(*out));
    if (len < 60 || len > FB_TEXT_MAX || text[len - 1] != '\n') return false;
    size_t last = len - 1;
    while (last > 0 && text[last - 1] != '\n') last--;
    char want[40];
    snprintf(want, sizeof(want), "end %016llx\n", (unsigned long long)FbHash(text, last));
    if (len - last != strlen(want) || memcmp(text + last, want, len - last) != 0) return false;
    char head[400];
    int hn = snprintf(head, sizeof(head), "AOT3 found sites 1\ntable %016llx\n%s\n", (unsigned long long)tableId, identity);
    if (hn <= 0 || (size_t)hn >= sizeof(head) || (size_t)hn > last || memcmp(text, head, (size_t)hn) != 0) return false;
    size_t at = (size_t)hn;
    while (at < last) {
        char ln[700];
        size_t n = 0;
        while (at + n < last && text[at + n] != '\n') n++;
        size_t c = n < sizeof(ln) - 1 ? n : sizeof(ln) - 1;
        memcpy(ln, text + at, c);
        ln[c] = 0;
        at += n + 1;
        char name[40], word[8];
        unsigned rva = 0;
        int used = 0, size = 0;
        if (!strncmp(ln, "result ", 7)) {
            if (sscanf(ln, "result found=%d units=%d conflicts=%*d disorder=%*d move=%*d on=%d features=%d", &out->found, &out->units, &out->featuresOn, &out->features) != 4) return false;
        } else if (!strncmp(ln, "why ", 4)) {
            snprintf(out->why, sizeof(out->why), "%.150s", ln + 4);
        } else if (sscanf(ln, "feature %39s %7s %n", name, word, &used) == 2) {
            if (out->nfeatures >= SF_MAX_FEATURES) return false;
            FbFeature& f = out->feature[out->nfeatures++];
            strcpy(f.name, name);
            f.on = !strcmp(word, "on");
            snprintf(f.why, sizeof(f.why), "%.190s", used ? ln + used : "");
        } else if (sscanf(ln, "addr %31s 0x%x", name, &rva) == 2) {
            if (out->naddrs >= FB_MAX_ADDRS) return false;
            FbAddr& a = out->addrs[out->naddrs++];
            strcpy(a.name, name);
            a.rva = rva;
        } else if (sscanf(ln, "site %31s 0x%x %d %7s %n", name, &rva, &size, word, &used) == 4) {
            if (out->nsites >= FB_MAX_SITES || size <= 0 || size > FB_MAX_BYTES) return false;
            FbSite& s = out->sites[out->nsites++];
            strcpy(s.name, name);
            s.rva = rva;
            s.len = size;
            s.ptrs = !strcmp(word, "ptrs");
            if (rva) {
                if (!used || strlen(ln + used) != (size_t)size * 2) return false;
                for (int k = 0; k < size; k++) {
                    int hi = FbHex(ln[used + 2 * k]), lo = FbHex(ln[used + 2 * k + 1]);
                    if (hi < 0 || lo < 0) return false;
                    s.bytes[k] = (uint8_t)(hi << 4 | lo);
                }
            }
        }
    }
    out->have = out->features > 0 && out->nfeatures == out->features;
    return out->have;
}

static inline const FbFeature* FbFindFeature(const FoundBuild& f, const char* name) {
    for (int i = 0; i < f.nfeatures; i++) if (!strcmp(f.feature[i].name, name)) return &f.feature[i];
    return nullptr;
}
static inline uint32_t FbAddrOf(const FoundBuild& f, const char* name) {
    for (int i = 0; i < f.naddrs; i++) if (!strcmp(f.addrs[i].name, name)) return f.addrs[i].rva;
    return 0;
}
// True when no address of one result contradicts the other (one of them may have found less).
static inline bool FbAgree(const FoundBuild& a, const FoundBuild& b) {
    for (int i = 0; i < a.naddrs; i++) { uint32_t v = FbAddrOf(b, a.addrs[i].name); if (v && a.addrs[i].rva && v != a.addrs[i].rva) return false; }
    for (int i = 0; i < a.nsites; i++)
        for (int k = 0; k < b.nsites; k++)
            if (!strcmp(a.sites[i].name, b.sites[k].name) && a.sites[i].rva && b.sites[k].rva &&
                (a.sites[i].rva != b.sites[k].rva || memcmp(a.sites[i].bytes, b.sites[k].bytes, sizeof(a.sites[i].bytes)) != 0)) return false;
    return true;
}
// The table of a plugin (names, features, masks) with the places and bytes of the found build. Code and class tables get the bytes that are
// there now: the search proved the whole function. A constant in the data keeps the KNOWN bytes, nothing else says that it is still the same.
// A site that was not found keeps rva 0, which SiteMatches never accepts: the bytes at the start of an exe are its header.
static inline void FbSites(const FoundBuild& f, const BuildId& b, const SiteDef* known, int n, SiteDef* out) {
    for (int i = 0; i < n; i++) {
        out[i] = known[i];
        out[i].rva = 0;
        for (int k = 0; k < f.nsites; k++) {
            const FbSite& s = f.sites[k];
            if (strcmp(s.name, known[i].name) != 0 || !s.rva || s.len != known[i].len || s.ptrs != (known[i].kind == SITE_PTRS)) continue;
            out[i].rva = s.rva;
            if (s.ptrs || SfPartKnown(b, known[i].rva) == 1) out[i].bytes = s.bytes;
        }
    }
}

// ---------------- the Windows side ----------------
#ifdef _WINDOWS_
struct FbWork { SfWork w; SfResult r; char text[FB_TEXT_MAX]; char old[FB_TEXT_MAX]; };

// At the first start after a boot most of the exe is still on the disk, and the search would fetch it in thousands of small pieces. So
// Windows is asked for the function table and the code in one go (Windows 8 and later, without it the search is only slower).
static void FbPrefetch(const SiteImage& im) {
    typedef BOOL(WINAPI* PFN)(HANDLE, ULONG_PTR, void*, ULONG);
    HMODULE k = GetModuleHandleA("kernel32.dll");
    PFN fn = k ? (PFN)GetProcAddress(k, "PrefetchVirtualMemory") : NULL;
    SfSections s;
    char why[100];
    if (!fn || !SfFindSections(im, &s, why, sizeof(why))) return;
    struct { void* at; SIZE_T size; } part[2] = { { (void*)(im.mem + s.pdata), s.pdataEnd - s.pdata }, { (void*)(im.mem + s.text), s.textEnd - s.text } };
    fn(GetCurrentProcess(), 2, part, 0);
}

// The search itself, on memory that another program could change or take away at any moment.
static size_t FbSearchGuarded(const SfTable& t, const SiteImage& im, const char* identity, FbWork* k, DWORD* ms) {
    __try {
        ULONGLONG t0 = GetTickCount64();
        FbPrefetch(im);
        SfFind(t, im, &k->w, &k->r);
        *ms = (DWORD)(GetTickCount64() - t0);
        return FbWrite(t, im, k->r, identity, k->text, sizeof(k->text));
    }
    __except (EXCEPTION_EXECUTE_HANDLER) { return 0; }
}

static bool FbDataFolder(wchar_t* out, size_t n) {
    wchar_t base[MAX_PATH];
    DWORD got = GetEnvironmentVariableW(L"AOT3_DATA", base, MAX_PATH);
    if (got > 0 && got < MAX_PATH) { _snwprintf_s(out, n, _TRUNCATE, L"%ls", base); return true; }
    got = GetEnvironmentVariableW(L"LOCALAPPDATA", base, MAX_PATH);
    if (got == 0 || got >= MAX_PATH) return false;
    _snwprintf_s(out, n, _TRUNCATE, L"%ls\\AOT3Mods", base);
    return true;
}

static size_t FbLoadFile(const wchar_t* path, char* buf, size_t cap) {
    HANDLE f = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, 0, NULL);
    if (f == INVALID_HANDLE_VALUE) return 0;
    DWORD got = 0;
    BOOL ok = ReadFile(f, buf, (DWORD)cap, &got, NULL);
    CloseHandle(f);
    return ok && got < cap ? got : 0;
}

// Written beside the target first, so a reader never sees half a file.
static bool FbSaveFile(const wchar_t* folder, const wchar_t* path, const char* text, size_t len) {
    CreateDirectoryW(folder, NULL);
    wchar_t tmp[MAX_PATH + 32];
    _snwprintf_s(tmp, MAX_PATH + 32, _TRUNCATE, L"%ls.%lu.%lu.tmp", path, GetCurrentProcessId(), GetCurrentThreadId());      // both plugins may be writing at once
    HANDLE f = CreateFileW(tmp, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL);
    if (f == INVALID_HANDLE_VALUE) return false;
    DWORD put = 0;
    BOOL ok = WriteFile(f, text, (DWORD)len, &put, NULL) && put == len;
    CloseHandle(f);
    if (ok) ok = MoveFileExW(tmp, path, MOVEFILE_REPLACE_EXISTING);
    if (!ok) DeleteFileW(tmp);
    return ok != 0;
}

static inline bool FbComplete(const FoundBuild& f) { return f.have && f.featuresOn == f.features; }

// The result for the running AOT3.exe: always searched here and now. `final`: this result stands. Not final (the game's own code has not
// run yet, a copy protection wrapper may still have to decrypt it) only a complete one is written to the file. Never written: a result
// with less in it than the file's (another mod may have changed a place since), the same one again, or one with fewer than one in ten
// functions (that exe is not the game, or not readable). Takes a few milliseconds. Safe in DllMain: it only reads memory and files and
// writes one. `say` gets one line for the caller's log.
static bool FbGet(const SfTable& t, HMODULE exe, bool final, FoundBuild* out, char* say, size_t sayLen) {
    out->have = false;
    say[0] = 0;
    SiteImage im;
    bool ok = false;
    char identity[240];
    uint32_t stamp = 0;
    wchar_t exePath[MAX_PATH], folder[MAX_PATH] = L"", path[MAX_PATH + 64] = L"";
    WIN32_FILE_ATTRIBUTE_DATA fa;
    unsigned long long size = 0, mtime = 0;
    DWORD n = GetModuleFileNameW(exe, exePath, MAX_PATH);
    if (n && n < MAX_PATH && GetFileAttributesExW(exePath, GetFileExInfoStandard, &fa)) {
        size = ((unsigned long long)fa.nFileSizeHigh << 32) | fa.nFileSizeLow;
        mtime = ((unsigned long long)fa.ftLastWriteTime.dwHighDateTime << 32) | fa.ftLastWriteTime.dwLowDateTime;
    }
    __try { ok = SiteImageFromHeaders((const uint8_t*)exe, (uint64_t)exe, &im) && FbIdentity(im, size, mtime, identity, sizeof(identity), &stamp); }
    __except (EXCEPTION_EXECUTE_HANDLER) { ok = false; }
    if (!ok) { snprintf(say, sayLen, "the headers of the game exe could not be read"); return false; }
    FbWork* k = (FbWork*)VirtualAlloc(NULL, sizeof(FbWork), MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    FoundBuild* old = (FoundBuild*)VirtualAlloc(NULL, sizeof(FoundBuild), MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (!k || !old) {
        if (k) VirtualFree(k, 0, MEM_RELEASE);
        if (old) VirtualFree(old, 0, MEM_RELEASE);
        snprintf(say, sayLen, "no memory for the search");
        return false;
    }
    DWORD ms = 0;
    size_t len = FbSearchGuarded(t, im, identity, k, &ms);
    if (len && FbRead(k->text, len, t.id, identity, out)) {
        snprintf(say, sayLen, "searched this game version in %lu ms: %d of %d functions found, %d of %d features on%s%s", ms, out->found, out->units, out->featuresOn, out->features,
                 out->why[0] ? ", " : "", out->why);
        if (out->found * 10 >= out->units && (final || FbComplete(*out)) && FbDataFolder(folder, MAX_PATH)) {
            _snwprintf_s(path, MAX_PATH + 64, _TRUNCATE, L"%ls\\found-sites-%08x-%016llx.txt", folder, stamp, (unsigned long long)t.id);
            size_t had = FbLoadFile(path, k->old, sizeof(k->old));
            bool same = had == len && memcmp(k->old, k->text, len) == 0;
            bool better = FbRead(k->old, had, t.id, identity, old) && old->featuresOn > out->featuresOn && FbAgree(*old, *out);
            if (!same && !better && !FbSaveFile(folder, path, k->text, len)) strncat(say, ", the result could not be written to the data folder", sayLen - strlen(say) - 1);
        }
    } else {
        out->have = false;
        snprintf(say, sayLen, "the search in this game version failed");
    }
    VirtualFree(k, 0, MEM_RELEASE);
    VirtualFree(old, 0, MEM_RELEASE);
    return out->have;
}
#endif
