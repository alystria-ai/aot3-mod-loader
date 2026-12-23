// AOT3 patch spot guard (pure, no Windows calls, tested in test_siteguard.cpp with synthetic images and with the real exe on disk).
//
// Why: another mod may patch AOT3.exe (Infinite ODM Gas, the ultrawide patch). The sha256 of the whole file then changes, but the
// few places our plugin and hook read, call or patch usually do not. So instead of one whole file hash we keep a signature of
// 16 to 32 bytes per place (a "site", taken from the stock exe by prototype\re\make_sites.py) and compare it with the bytes in
// the running process before the code uses the place. A site that matches is used. A site that does not match switches off only
// the features that need it, and the caller logs the site's name. Two things are always checked first, so a real game update
// is noticed: the PE time stamp and entry point, and the section layout (so every rva we hold is valid). On another build nothing of
// this table is used. The search in sitefind.h then looks for the same places again and makes a table of this kind for that build.
//
// A site is either code (bytes, with an optional mask for bytes a patch of ours changes) or a table of pointers (vtables: the
// pointers in the image are absolute, so they are compared as rva = pointer - ptrBase, which is the image base the running
// process was loaded at).
//
// This file is shared by the AOT3 AI plugin and AOT3 Hook (an identical copy sits in both source folders, a test compares them).
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <stdio.h>

struct BuildSection { const char* name; uint32_t va; uint32_t vsize; };
struct BuildId { uint32_t stamp; uint32_t entry; int nsections; const BuildSection* sections; };

enum SiteKind { SITE_CODE = 0, SITE_PTRS = 1 };
struct SiteDef {
    const char* name;
    uint32_t features;       // bits of the features that need this site
    uint32_t rva;
    int len;                 // bytes (for SITE_PTRS: 8 per pointer)
    const uint8_t* bytes;    // SITE_PTRS: each 8 bytes hold the expected pointer minus the image base
    const uint8_t* mask;     // nullptr = compare every byte, else 0 marks a byte that is not compared
    SiteKind kind;
};

// The image as it sits in memory (headers at mem[0]). size bounds every read. ptrBase is the base the pointers inside it are
// relative to: the real image base of the process, or the preferred base for an unrelocated file in a test.
struct SiteImage { const uint8_t* mem; uint64_t size; uint64_t ptrBase; };

#define SITE_MAX 32
struct SiteReport {
    bool buildOk;
    char buildWhy[160];
    uint32_t enabled;          // features whose sites all match (0 when the build differs)
    int bad;                   // number of sites that do not match
    bool ok[SITE_MAX];
    char why[SITE_MAX][120];
};

static inline uint32_t SiteU32(const uint8_t* p) { uint32_t v; memcpy(&v, p, 4); return v; }
static inline uint16_t SiteU16(const uint8_t* p) { uint16_t v; memcpy(&v, p, 2); return v; }
static inline uint64_t SiteU64(const uint8_t* p) { uint64_t v; memcpy(&v, p, 8); return v; }

// Makes the image descriptor from the headers in memory (SizeOfImage bounds all later reads). False when it is not a 64 bit PE.
static inline bool SiteImageFromHeaders(const uint8_t* mem, uint64_t ptrBase, SiteImage* out) {
    if (!mem || mem[0] != 'M' || mem[1] != 'Z') return false;
    uint32_t nt = SiteU32(mem + 0x3C);
    if (nt < 0x40 || nt > 0x400) return false;
    if (memcmp(mem + nt, "PE\0\0", 4) != 0) return false;
    if (SiteU16(mem + nt + 24) != 0x20B) return false;
    out->mem = mem;
    out->size = SiteU32(mem + nt + 24 + 56);       // SizeOfImage
    out->ptrBase = ptrBase;
    return out->size >= 0x1000;
}

// The same game build as the table: PE time stamp, entry point, and the first sections (name, address, size) equal. More sections
// after those are allowed (a patcher may add one) and the file checksum is not compared (patchers often leave it stale).
static inline bool BuildMatches(const SiteImage& im, const BuildId& b, char* why, size_t whyLen) {
    if (!im.mem || im.size < 0x400) { snprintf(why, whyLen, "no image"); return false; }
    uint32_t nt = SiteU32(im.mem + 0x3C);
    if (nt < 0x40 || nt > 0x400 || memcmp(im.mem + nt, "PE\0\0", 4) != 0 || SiteU16(im.mem + nt + 24) != 0x20B) {
        snprintf(why, whyLen, "not a 64 bit PE image");
        return false;
    }
    uint32_t stamp = SiteU32(im.mem + nt + 8);
    uint32_t nsec = SiteU16(im.mem + nt + 6);
    uint32_t optSize = SiteU16(im.mem + nt + 20);
    uint32_t entry = SiteU32(im.mem + nt + 24 + 16);
    if (stamp != b.stamp) { snprintf(why, whyLen, "PE time stamp 0x%08x, expected 0x%08x", stamp, b.stamp); return false; }
    if (entry != b.entry) { snprintf(why, whyLen, "entry point 0x%x, expected 0x%x", entry, b.entry); return false; }
    if ((int)nsec < b.nsections) { snprintf(why, whyLen, "%u sections, expected at least %d", nsec, b.nsections); return false; }
    uint64_t table = (uint64_t)nt + 24 + optSize;
    if (table + (uint64_t)nsec * 40 > im.size) { snprintf(why, whyLen, "section table outside the image"); return false; }
    for (int i = 0; i < b.nsections; i++) {
        const uint8_t* s = im.mem + table + (uint64_t)i * 40;
        char name[9];
        memcpy(name, s, 8);
        name[8] = 0;
        uint32_t vsize = SiteU32(s + 8), va = SiteU32(s + 12);
        if (strncmp(name, b.sections[i].name, 8) != 0 || va != b.sections[i].va || vsize != b.sections[i].vsize) {
            snprintf(why, whyLen, "section %d is %s at 0x%x size 0x%x, expected %s at 0x%x size 0x%x", i, name, va, vsize,
                     b.sections[i].name, b.sections[i].va, b.sections[i].vsize);
            return false;
        }
    }
    return true;
}

// One site against the image. why (optional) names the first difference.
static inline bool SiteMatches(const SiteImage& im, const SiteDef& s, char* why, size_t whyLen) {
    if (why && whyLen) why[0] = 0;
    if (!s.rva) {                                    // only in a table made by the search after a game update (foundsites.h)
        if (why) snprintf(why, whyLen, "not found in this game version");
        return false;
    }
    if (!im.mem || s.len <= 0 || (uint64_t)s.rva + (uint64_t)s.len > im.size) {
        if (why) snprintf(why, whyLen, "rva 0x%x is outside the image", s.rva);
        return false;
    }
    const uint8_t* p = im.mem + s.rva;
    if (s.kind == SITE_PTRS) {
        for (int i = 0; i + 8 <= s.len; i += 8) {
            uint64_t found = SiteU64(p + i);
            uint64_t want = SiteU64(s.bytes + i);
            if (found < im.ptrBase || found - im.ptrBase != want) {
                if (why) snprintf(why, whyLen, "pointer %d is rva 0x%llx, expected 0x%llx", i / 8,
                                  (unsigned long long)(found - im.ptrBase), (unsigned long long)want);
                return false;
            }
        }
        return true;
    }
    for (int i = 0; i < s.len; i++) {
        if (s.mask && !s.mask[i]) continue;
        if (p[i] != s.bytes[i]) {
            if (why) snprintf(why, whyLen, "byte %d is 0x%02x, expected 0x%02x", i, p[i], s.bytes[i]);
            return false;
        }
    }
    return true;
}

// Every site on its own. enabled = `all` minus the features of every site that does not match.
static inline void SiteScanPlaces(const SiteImage& im, const SiteDef* defs, int n, uint32_t all, SiteReport* r) {
    r->enabled = all;
    r->bad = 0;
    for (int i = 0; i < n && i < SITE_MAX; i++) {
        r->ok[i] = SiteMatches(im, defs[i], r->why[i], sizeof(r->why[i]));
        if (!r->ok[i]) { r->bad++; r->enabled &= ~defs[i].features; }
    }
}

// Checks the build and every site. enabled = `all` minus the features of every site that does not match (0 when the build
// differs, then the sites are not looked at).
static inline void SiteScan(const SiteImage& im, const BuildId& build, const SiteDef* defs, int n, uint32_t all, SiteReport* r) {
    memset(r, 0, sizeof(*r));
    if (n > SITE_MAX) n = SITE_MAX;
    r->buildOk = BuildMatches(im, build, r->buildWhy, sizeof(r->buildWhy));
    if (!r->buildOk) { r->enabled = 0; r->bad = n; return; }
    SiteScanPlaces(im, defs, n, all, r);
}
