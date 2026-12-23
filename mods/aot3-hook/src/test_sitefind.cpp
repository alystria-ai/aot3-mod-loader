// Test program for the search after a game update (sitefind.h, foundsites.h, find_table.h). No game is started, exe files are only read.
// Driven by mods\aot3-hook\test_sitefind.py, which also builds it with the table made from another build of the game.
//
//   test_sitefind.exe EXE [option ...]      maps the exe file as the loader would, changes the copy in memory as told, searches and prints
//                                           the result text (the same text the plugins write into the data folder)
//     poke=RVA:HEX          write bytes at an rva (hex), before the search
//     copy=FROM:LEN:TO      copy bytes inside the image
//     scramble=FROM:TO      encrypt a range (xor with a running key), what a copy protection wrapper does to code on disk
//     fn=FROM:TO            the function table entry that starts at FROM starts at TO instead, same length (keeps the order of the list)
//     dup=RVA:TO            copy the function at RVA to TO and give it the pieces of whatever functions are there in the function table
//     order                 swap two entries of the function table
//     header=OFFSET:HEX     write bytes into the PE header
//     base=HEX              pretend the image is loaded there (pointers in the constants are moved along with it)
//     times=N               search N times and print only the time
//   test_sitefind.exe --cold EXE COPY how   how long the first search takes when nothing of the exe is in memory: COPY is written past the
//                                           file cache, mapped as an exe and searched. how: plain, or prefetch as the plugins do. Deletes COPY
//   test_sitefind.exe --text                tests of the text form on its own: whole, cut, changed, for another exe, for another table
#define WIN32_LEAN_AND_MEAN
#define _CRT_SECURE_NO_WARNINGS
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <string>
#include <vector>
#include "find_table.h"
#include "foundsites.h"

static int g_pass = 0, g_fail = 0;
#define CHECK(c) do { if (c) g_pass++; else { g_fail++; printf("FAIL line %d: %s\n", __LINE__, #c); } } while (0)

struct Img { std::vector<uint8_t> mem; uint64_t base = 0; uint64_t size = 0; };

static bool MapFile(const char* path, Img& g) {
    HANDLE f = CreateFileA(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, NULL);
    if (f == INVALID_HANDLE_VALUE) return false;
    LARGE_INTEGER sz;
    GetFileSizeEx(f, &sz);
    g.size = (uint64_t)sz.QuadPart;
    std::vector<uint8_t> raw((size_t)sz.QuadPart);
    DWORD got = 0;
    BOOL ok = ReadFile(f, raw.data(), (DWORD)raw.size(), &got, NULL);
    CloseHandle(f);
    if (!ok || got != raw.size() || got < 0x400 || raw[0] != 'M') return false;
    uint32_t nt = SiteU32(&raw[0x3C]);
    if (nt + 264 > raw.size() || SiteU16(&raw[nt + 24]) != 0x20B) return false;
    uint32_t nsec = SiteU16(&raw[nt + 6]), opt = SiteU16(&raw[nt + 20]);
    g.base = SiteU64(&raw[nt + 24 + 24]);
    g.mem.assign(SiteU32(&raw[nt + 24 + 56]), 0);
    memcpy(g.mem.data(), raw.data(), raw.size() < 0x1000 ? raw.size() : 0x1000);
    for (uint32_t i = 0; i < nsec; i++) {
        const uint8_t* s = &raw[nt + 24 + opt + i * 40];
        uint32_t vsize = SiteU32(s + 8), va = SiteU32(s + 12), rawsize = SiteU32(s + 16), rawptr = SiteU32(s + 20);
        uint32_t n = rawsize < vsize ? rawsize : vsize;
        if ((uint64_t)va + n > g.mem.size() || (uint64_t)rawptr + n > raw.size()) return false;
        if (n) memcpy(g.mem.data() + va, &raw[rawptr], n);
    }
    return true;
}

static uint32_t Pdata(const Img& g, uint32_t* n) {
    SfSections s;
    char why[100];
    SiteImage im = { g.mem.data(), g.mem.size(), g.base };
    if (!SfFindSections(im, &s, why, sizeof(why))) return 0;
    *n = (s.pdataEnd - s.pdata) / 12;
    return s.pdata;
}

static bool Change(Img& g, const std::string& a) {
    uint8_t* m = g.mem.data();
    unsigned x = 0, y = 0, z = 0;
    int used = 0;
    if (sscanf(a.c_str(), "poke=%x:%n", &x, &used) == 1 || sscanf(a.c_str(), "header=%x:%n", &x, &used) == 1) {
        for (size_t i = (size_t)used, k = 0; i + 1 < a.size(); i += 2, k++) {
            if (x + k >= g.mem.size()) return false;
            m[x + k] = (uint8_t)strtoul(a.substr(i, 2).c_str(), NULL, 16);
        }
        return true;
    }
    if (sscanf(a.c_str(), "copy=%x:%x:%x", &x, &y, &z) == 3) { memmove(m + z, m + x, y); return true; }
    if (sscanf(a.c_str(), "scramble=%x:%x", &x, &y) == 2) {
        uint32_t key = 0x9E3779B9u;
        for (uint32_t i = x; i < y && i < g.mem.size(); i++) { key = key * 1664525u + 1013904223u; m[i] ^= (uint8_t)(key >> 24); }
        return true;
    }
    uint32_t n = 0, p = Pdata(g, &n);
    if (sscanf(a.c_str(), "fn=%x:%x", &x, &y) == 2) {
        for (uint32_t i = 0; i < n; i++) {
            uint8_t* e = m + p + i * 12;
            if (SiteU32(e) != x) continue;
            uint32_t end = y + SiteU32(e + 4) - x;
            memcpy(e, &y, 4);
            memcpy(e + 4, &end, 4);
            return true;
        }
        return false;
    }
    if (sscanf(a.c_str(), "dup=%x:%x", &x, &y) == 2) {
        // the pieces of the function at x, then the same pieces over the entries that start at or after y (their code is replaced too)
        const SfUnit* u = nullptr;
        for (int i = 0; i < kFindTable.nunits; i++) if (kFindTable.units[i].rva == x) u = &kFindTable.units[i];
        if (!u) return false;
        uint32_t i = 0;
        while (i < n && SiteU32(m + p + i * 12) < y) i++;
        uint32_t at = SiteU32(m + p + i * 12);
        memcpy(m + at, m + x, u->size);
        for (int k = 0; k < u->chunks; k++) {
            uint32_t end = at + kFindTable.chunks[u->chunk0 + k];
            memcpy(m + p + (i + k) * 12, &at, 4);
            memcpy(m + p + (i + k) * 12 + 4, &end, 4);
            at = end;
        }
        return true;
    }
    if (a == "order") { uint8_t t[12]; memcpy(t, m + p, 12); memcpy(m + p, m + p + 1200, 12); memcpy(m + p + 1200, t, 12); return true; }
    unsigned long long base = 0;
    if (sscanf(a.c_str(), "base=%llx", &base) == 1) {
        SfSections s;
        char why[100];
        SiteImage im = { m, g.mem.size(), g.base };
        if (!SfFindSections(im, &s, why, sizeof(why))) return false;
        for (uint32_t i = s.rdata; i + 8 <= s.rdataEnd; i += 8) {
            uint64_t v = SiteU64(m + i);
            if (v > g.base && v - g.base < g.mem.size()) { v += base - g.base; memcpy(m + i, &v, 8); }
        }
        g.base = base;
        return true;
    }
    return false;
}

static void TextTests() {
    static char text[FB_TEXT_MAX];
    static FoundBuild f;
    const char* id = "exe stamp=1 entry=2 image=3 sections=4 size=5 mtime=6";
    std::string body = "AOT3 found sites 1\ntable 00000000000000aa\n" + std::string(id) +
        "\nresult found=7 units=9 conflicts=0 disorder=0 move=1 on=1 features=2 functions=5\nfeature a.one on \nfeature a.two off the reason, in words\n"
        "addr x.ptr 0x1234 votes=3\nproof x.ptr 0x10 0x20\nsite s.one 0x2000 4 code 01020aff\nsite s.two 0x0 4 code \nsite s.vt 0x3000 8 ptrs 1122334455667788\nmissing 0x5 changed or gone\n";
    auto whole = [&](const std::string& b) { char e[40]; snprintf(e, sizeof(e), "end %016llx\n", (unsigned long long)FbHash(b.data(), b.size())); return b + e; };
    std::string good = whole(body);
    CHECK(FbRead(good.data(), good.size(), 0xaa, id, &f));
    CHECK(f.found == 7 && f.units == 9 && f.featuresOn == 1 && f.nfeatures == 2 && f.nsites == 3 && f.naddrs == 1);
    CHECK(FbFindFeature(f, "a.one")->on && !FbFindFeature(f, "a.two")->on && !strcmp(FbFindFeature(f, "a.two")->why, "the reason, in words") && !FbFindFeature(f, "a.three"));
    CHECK(FbAddrOf(f, "x.ptr") == 0x1234 && FbAddrOf(f, "y") == 0);
    CHECK(f.sites[0].bytes[3] == 0xff && f.sites[1].rva == 0 && f.sites[2].ptrs);
    CHECK(!FbRead(good.data(), good.size(), 0xab, id, &f) && !f.have);                                              // another table
    CHECK(!FbRead(good.data(), good.size(), 0xaa, "exe stamp=1 entry=2 image=3 sections=4 size=5 mtime=7", &f));    // another exe
    for (size_t cut = 0; cut < good.size(); cut++) if (FbRead(good.data(), cut, 0xaa, id, &f)) { CHECK(!"a cut file was read"); break; }
    int read = 0;
    for (size_t i = 0; i < good.size(); i++) { std::string b = good; b[i] ^= 1; if (FbRead(b.data(), b.size(), 0xaa, id, &f)) read++; }
    CHECK(read == 0);                                                                                               // any changed byte
    // whole but nonsense inside: refused or harmless, never a crash
    std::string junk[] = { "site s 0x10 97 code " + std::string(194, '0') + "\n", "site s 0x10 4 code 01\n", "site s 0x10 4 code 0102zz04\n", "site s 0x10 -4 code 01\n" };
    for (const std::string& j : junk) { std::string b = whole(body + j); CHECK(!FbRead(b.data(), b.size(), 0xaa, id, &f)); }
    { std::string b = body; for (int i = 0; i < 60; i++) b += "site s 0x0 4 code \n"; b = whole(b); CHECK(!FbRead(b.data(), b.size(), 0xaa, id, &f)); }
    { std::string b = whole(body + std::string(3000, 'x') + "\n"); CHECK(FbRead(b.data(), b.size(), 0xaa, id, &f)); }
    // a plugin's own table on top of it
    FbRead(good.data(), good.size(), 0xaa, id, &f);
    static const uint8_t old4[4] = { 9, 9, 9, 9 }, old8[8] = { 0 };
    SiteDef known[4] = { { "s.one", 1, 0x50, 4, old4, nullptr, SITE_CODE }, { "s.two", 2, 0x60, 4, old4, nullptr, SITE_CODE },
                         { "s.vt", 4, 0x70, 8, old8, nullptr, SITE_CODE }, { "s.none", 8, 0x80, 4, old4, nullptr, SITE_CODE } }, out[4];
    static const BuildSection parts[] = { { ".text", 0x40, 0x100 } };
    static const BuildId build = { 1, 0, 1, parts };
    known[3].rva = 0x300;                                                  // a constant in the data
    known[3].name = "s.data";
    known[3].len = 2;
    std::string more = whole(body + "site s.data 0x4000 2 code 0909\n");
    CHECK(FbRead(more.data(), more.size(), 0xaa, id, &f));
    FbSites(f, build, known, 4, out);
    CHECK(out[0].rva == 0x2000 && out[0].bytes[0] == 1 && out[0].features == 1);
    CHECK(out[1].rva == 0 && out[2].rva == 0);                             // not found, another kind
    CHECK(out[3].rva == 0x4000 && out[3].bytes == old4);                   // found, and compared with the bytes it always had
    // two results of one exe: less found is no contradiction, another address is
    static FoundBuild g;
    std::string other = body;
    other.replace(other.find("0x1234 votes"), 6, "0x0   ");
    other = whole(other);
    CHECK(FbRead(other.data(), other.size(), 0xaa, id, &g) && FbAgree(f, g) && FbAgree(g, f));
    other = body;
    other.replace(other.find("0x1234 votes"), 6, "0x1238");
    other = whole(other);
    CHECK(FbRead(other.data(), other.size(), 0xaa, id, &g) && !FbAgree(f, g) && !FbAgree(g, f));
    // the writer and the reader agree also when the text does not fit
    (void)text;
}

static int Cold(const char* from, const char* to, bool prefetch) {
    FILE* in = fopen(from, "rb");
    const DWORD step = 1 << 20;
    uint8_t* buf = (uint8_t*)VirtualAlloc(NULL, step, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    HANDLE out = CreateFileA(to, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_FLAG_NO_BUFFERING | FILE_FLAG_WRITE_THROUGH, NULL);
    if (!in || !buf || out == INVALID_HANDLE_VALUE) { printf("cannot copy\n"); return 2; }
    size_t got;
    DWORD put;
    while ((got = fread(buf, 1, step, in)) > 0) {
        memset(buf + got, 0, step - got);
        WriteFile(out, buf, (DWORD)((got + 4095) & ~(size_t)4095), &put, NULL);
    }
    fclose(in);
    CloseHandle(out);
    HMODULE h = LoadLibraryExA(to, NULL, DONT_RESOLVE_DLL_REFERENCES);
    SiteImage im;
    if (!h || !SiteImageFromHeaders((const uint8_t*)h, (uint64_t)h, &im)) { printf("cannot map\n"); return 2; }
    static SfWork w;
    static SfResult r;
    LARGE_INTEGER t0, t1, t2, t3, fq;
    QueryPerformanceFrequency(&fq);
    QueryPerformanceCounter(&t0);
    if (prefetch) FbPrefetch(im);
    QueryPerformanceCounter(&t1);
    SfFind(kFindTable, im, &w, &r);
    QueryPerformanceCounter(&t2);
    SfFind(kFindTable, im, &w, &r);
    QueryPerformanceCounter(&t3);
    auto ms = [&](LARGE_INTEGER a, LARGE_INTEGER b) { return 1000.0 * (double)(b.QuadPart - a.QuadPart) / (double)fq.QuadPart; };
    printf("%s: cold %.1f ms (asking for it %.1f, searching %.1f), again %.1f ms, %d of %d found\n", prefetch ? "prefetch" : "plain", ms(t0, t2), ms(t0, t1), ms(t1, t2), ms(t2, t3), r.found, kFindTable.nunits);
    FreeLibrary(h);
    DeleteFileA(to);
    return 0;
}

int main(int argc, char** argv) {
    if (argc == 5 && !strcmp(argv[1], "--cold")) return Cold(argv[2], argv[3], !strcmp(argv[4], "prefetch"));
    if (argc == 2 && !strcmp(argv[1], "--text")) {
        TextTests();
        printf("%d passed, %d failed\n", g_pass, g_fail);
        return g_fail ? 1 : 0;
    }
    if (argc < 2) return 2;
    Img g;
    if (!MapFile(argv[1], g)) { printf("cannot read %s\n", argv[1]); return 2; }
    int times = 0;
    for (int i = 2; i < argc; i++) {
        if (sscanf(argv[i], "times=%d", &times) == 1) continue;
        if (!Change(g, argv[i])) { printf("cannot do %s\n", argv[i]); return 2; }
    }
    static SfWork w;
    static SfResult r;
    static char text[FB_TEXT_MAX];
    static FoundBuild f;
    SiteImage im = { g.mem.data(), g.mem.size(), g.base };
    char id[240];
    uint32_t stamp = 0;
    if (!FbIdentity(im, g.size, 0, id, sizeof(id), &stamp)) { printf("no headers\n"); return 3; }
    LARGE_INTEGER t0, t1, fq;
    QueryPerformanceFrequency(&fq);
    QueryPerformanceCounter(&t0);
    for (int i = 0; i < (times ? times : 1); i++) SfFind(kFindTable, im, &w, &r);
    QueryPerformanceCounter(&t1);
    double ms = 1000.0 * (double)(t1.QuadPart - t0.QuadPart) / (double)fq.QuadPart / (times ? times : 1);
    if (times) { printf("%.1f ms\n", ms); return 0; }
    size_t n = FbWrite(kFindTable, im, r, id, text, sizeof(text));
    if (!n || !FbRead(text, n, kFindTable.id, id, &f)) { printf("the result could not be written and read back\n"); return 3; }
    fwrite(text, 1, n, stdout);
    return 0;
}
