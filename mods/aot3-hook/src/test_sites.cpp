// Test for the patch spots of AOT3 Hook (siteguard.h, hook_sites.h, bytepatch.h). No game is started.
//
//   test_sites.exe                 synthetic tests: an image built from the table, then the build, the signature windows and the
//                                  patched bytes changed one by one (exit code 0 and "0 failed" when every check passes)
//   test_sites.exe --exe PATH      maps the exe file on disk and prints one line per patch: "NAME VERDICT why", VERDICT is
//                                  apply, already, site or bytes (what the hook would do with it), after "build=B"
#define WIN32_LEAN_AND_MEAN
#define _CRT_SECURE_NO_WARNINGS
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <vector>
#include "hook_sites.h"
#include "bytepatch.h"

static int g_pass = 0, g_fail = 0;
#define CHECK(c) do { if (c) g_pass++; else { g_fail++; printf("FAIL line %d: %s\n", __LINE__, #c); } } while (0)

static const uint64_t kPreferred = 0x140000000ULL;
struct Img {
    std::vector<uint8_t> mem;
    uint32_t nt = 0x80;
    SiteImage im() const { SiteImage i; i.mem = mem.data(); i.size = mem.size(); i.ptrBase = kPreferred; return i; }
    uint32_t& u32(uint64_t off) { return *(uint32_t*)(mem.data() + off); }
    uint16_t& u16(uint64_t off) { return *(uint16_t*)(mem.data() + off); }
};
static Img Stock() {
    Img g;
    uint32_t last = kBuild.sections[kBuild.nsections - 1].va + kBuild.sections[kBuild.nsections - 1].vsize;
    g.mem.assign(((size_t)last + 0x10000 + 0xFFF) & ~(size_t)0xFFF, 0xCC);
    memset(g.mem.data(), 0, 0x1000);
    uint8_t* m = g.mem.data();
    m[0] = 'M'; m[1] = 'Z';
    g.u32(0x3C) = g.nt;
    memcpy(m + g.nt, "PE\0\0", 4);
    g.u16(g.nt + 4) = 0x8664;
    g.u16(g.nt + 6) = (uint16_t)kBuild.nsections;
    g.u32(g.nt + 8) = kBuild.stamp;
    g.u16(g.nt + 20) = 240;
    g.u16(g.nt + 24) = 0x20B;
    g.u32(g.nt + 24 + 16) = kBuild.entry;
    g.u32(g.nt + 24 + 56) = (uint32_t)g.mem.size();
    uint32_t sec = g.nt + 24 + 240;
    for (int i = 0; i < kBuild.nsections; i++) {
        uint8_t* s = m + sec + i * 40;
        memset(s, 0, 40);
        strncpy((char*)s, kBuild.sections[i].name, 8);
        *(uint32_t*)(s + 8) = kBuild.sections[i].vsize;
        *(uint32_t*)(s + 12) = kBuild.sections[i].va;
    }
    for (int i = 0; i < kSiteCount; i++) {
        const SiteDef& d = kSites[i];
        for (int k = 0; k < d.len; k++) if (!d.mask || d.mask[k]) m[d.rva + k] = d.bytes[k];
    }
    for (int i = 0; i < kPatchCount; i++) memcpy(m + kPatches[i].rva, kPatches[i].expect, kPatches[i].len);   // stock bytes at the patch
    return g;
}

static int SiteOf(const BytePatch& p) {
    for (int i = 0; i < kSiteCount; i++) if (strcmp(kSites[i].name, p.site) == 0) return i;
    return -1;
}
static PatchVerdict Decide(const Img& g, int pi, char* why = nullptr, size_t n = 0) {
    const BytePatch& p = kPatches[pi];
    return PatchDecide(g.im(), kSites[SiteOf(p)], p.rva, p.len, p.expect, p.repl, why, n);
}

static void SyntheticTests() {
    CHECK(kPatchCount == 4 && kSiteCount == 4);
    for (int i = 0; i < kPatchCount; i++) {
        const BytePatch& p = kPatches[i];
        int si = SiteOf(p);
        CHECK(si >= 0);
        if (si < 0) continue;
        const SiteDef& d = kSites[si];
        CHECK(d.len >= 16 && d.len <= 32 && d.kind == SITE_CODE && d.features == (1u << i));
        // the signature window holds the patch, with exactly its bytes masked out
        CHECK(p.rva >= d.rva && p.rva + p.len <= d.rva + d.len && d.mask != nullptr);
        int masked = 0;
        for (int k = 0; k < d.len; k++) if (!d.mask[k]) { masked++; CHECK(d.rva + k >= p.rva && d.rva + k < p.rva + p.len); }
        CHECK(masked == p.len);
    }

    Img g = Stock();
    SiteReport r;
    SiteScan(g.im(), kBuild, kSites, kSiteCount, 0xF, &r);
    CHECK(r.buildOk && r.bad == 0 && r.enabled == 0xF);
    for (int i = 0; i < kPatchCount; i++) { char w[120]; CHECK(Decide(g, i, w, sizeof(w)) == PV_APPLY); }

    for (int i = 0; i < kPatchCount; i++) {
        const BytePatch& p = kPatches[i];
        const SiteDef& d = kSites[SiteOf(p)];
        char w[120];
        // already patched (ours, or the same patch from another mod): fine, nothing to write
        { Img x = Stock(); memcpy(x.mem.data() + p.rva, p.repl, p.len); CHECK(Decide(x, i) == PV_ALREADY); }
        // other bytes at the patch itself: the site still matches (masked) but the patch is refused
        { Img x = Stock(); x.mem[p.rva] ^= 0x5A; char w2[120]; CHECK(Decide(x, i, w2, sizeof(w2)) == PV_BYTES && strstr(w2, "patched bytes")); }
        // every byte of the window that is not masked: the site fails and only this patch is refused
        for (int k = 0; k < d.len; k++) {
            if (!d.mask[k]) continue;
            Img x = Stock();
            x.mem[d.rva + k] ^= 0x21;
            CHECK(Decide(x, i, w, sizeof(w)) == PV_SITE && strstr(w, "byte"));
            for (int j = 0; j < kPatchCount; j++) if (j != i) CHECK(Decide(x, j) == PV_APPLY);
        }
        // bytes just outside the window: nothing happens
        { Img x = Stock(); x.mem[d.rva - 1] ^= 0xFF; x.mem[d.rva + d.len] ^= 0xFF; CHECK(Decide(x, i) == PV_APPLY); }
    }

    // far away code (Infinite ODM Gas like) and the checksum: all four still apply
    { Img x = Stock(); for (int k = 0; k < 16; k++) x.mem[0x1200000 + k] = 0x90; x.u32(x.nt + 24 + 64) = 0xDEADBEEF;
      for (int i = 0; i < kPatchCount; i++) CHECK(Decide(x, i) == PV_APPLY); }

    // the build checks switch everything off (the hook checks the build before any patch)
    { Img x = Stock(); x.u32(x.nt + 8) ^= 1; char w[160]; CHECK(!BuildMatches(x.im(), kBuild, w, sizeof(w)) && strstr(w, "time stamp")); }
    { Img x = Stock(); x.u32(x.nt + 24 + 16) += 1; char w[160]; CHECK(!BuildMatches(x.im(), kBuild, w, sizeof(w)) && strstr(w, "entry point")); }
    { Img x = Stock(); x.u32(x.nt + 24 + 240 + 12) += 0x1000; char w[160]; CHECK(!BuildMatches(x.im(), kBuild, w, sizeof(w))); }
    { Img x = Stock(); char w[160]; CHECK(BuildMatches(x.im(), kBuild, w, sizeof(w))); }
}

static bool MapFile(const char* path, Img& g) {
    HANDLE f = CreateFileA(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, NULL);
    if (f == INVALID_HANDLE_VALUE) return false;
    uint8_t head[0x1000];
    DWORD got = 0;
    if (!ReadFile(f, head, sizeof(head), &got, NULL) || got < 0x400) { CloseHandle(f); return false; }
    uint32_t nt = SiteU32(head + 0x3C);
    uint32_t nsec = SiteU16(head + nt + 6), opt = SiteU16(head + nt + 20), sizeOfImage = SiteU32(head + nt + 24 + 56);
    g.mem.assign(sizeOfImage, 0);
    memcpy(g.mem.data(), head, got);
    for (uint32_t i = 0; i < nsec; i++) {
        const uint8_t* s = head + nt + 24 + opt + i * 40;
        uint32_t vsize = SiteU32(s + 8), va = SiteU32(s + 12), rawsize = SiteU32(s + 16), rawptr = SiteU32(s + 20);
        uint32_t n = rawsize < vsize ? rawsize : vsize;
        if (!n) continue;
        LARGE_INTEGER pos; pos.QuadPart = rawptr;
        SetFilePointerEx(f, pos, NULL, FILE_BEGIN);
        DWORD r2 = 0;
        if (!ReadFile(f, g.mem.data() + va, n, &r2, NULL) || r2 != n) { CloseHandle(f); return false; }
    }
    CloseHandle(f);
    return true;
}

int main(int argc, char** argv) {
    if (argc == 3 && strcmp(argv[1], "--exe") == 0) {
        Img g;
        if (!MapFile(argv[2], g)) { printf("cannot read %s\n", argv[2]); return 2; }
        char w[160];
        bool ok = BuildMatches(g.im(), kBuild, w, sizeof(w));
        printf("build=%d %s\n", ok ? 1 : 0, ok ? "" : w);
        if (!ok) return 0;
        static const char* names[] = { "apply", "already", "site", "bytes" };
        for (int i = 0; i < kPatchCount; i++) {
            w[0] = 0;
            PatchVerdict v = Decide(g, i, w, sizeof(w));
            printf("%s %s %s\n", kPatches[i].site, names[v], w);
        }
        return 0;
    }
    SyntheticTests();
    printf("%d passed, %d failed\n", g_pass, g_fail);
    return g_fail ? 1 : 0;
}
