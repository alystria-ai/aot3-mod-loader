// AOT3 Mod Loader: the rules, with no Windows loading in them (tested by test_loader.cpp).
//   - which files are plugins, in which order they load (alphabetical per folder, load_order.txt first)
//   - what kind each file is, from its own bytes (the PE export table and two marker texts), never by loading it
//   - when another mod's dinput8.dll runs: off, late (a normal plugin) or early (before the game, chained into DirectInput8Create)
#pragma once
#include <string>
#include <vector>
#include <algorithm>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>
#include <wctype.h>

namespace ml {

// The kinds a candidate file can be.
enum Kind {
    K_PLUGIN = 0,      // an ordinary plugin, loaded on the worker after the delay
    K_EARLY = 1,       // exports AOT3Plugin_EarlyLoad: loaded inside the loader's DllMain, before the game runs
    K_PROXY = 2,       // a foreign dinput8 proxy (exports DirectInput8Create): its DllMain runs early, DirectInput stays ours
    K_OUR_LOADER = 3,  // a copy of AOT3 Mod Loader itself: never loaded
    K_OLD_HOOK = 4,    // AOT3 Hook v27 or older (it was a dinput8.dll itself): never loaded, aot3_hook.dll replaces it
    K_NOT_PE = 5,      // not an x64 DLL: never loaded
};

inline const char* KindName(int k) {
    switch (k) {
    case K_PLUGIN: return "plugin";
    case K_EARLY: return "early";
    case K_PROXY: return "dinput8-proxy";
    case K_OUR_LOADER: return "loader-copy";
    case K_OLD_HOOK: return "old-hook";
    default: return "not-a-dll";
    }
}

inline bool Contains(const uint8_t* d, size_t n, const char* text) {
    size_t tl = strlen(text);
    if (!tl || n < tl) return false;
    for (size_t i = 0; i + tl <= n; i++) if (d[i] == (uint8_t)text[0] && memcmp(d + i, text, tl) == 0) return true;
    return false;
}

// Reads the export names of an x64 PE image held as FILE bytes (not mapped). Returns false when it is not a PE32+ DLL.
inline bool PeExportNames(const uint8_t* d, size_t n, std::vector<std::string>& names) {
    names.clear();
    auto u16 = [&](size_t o, uint16_t& v) { if (o + 2 > n) return false; memcpy(&v, d + o, 2); return true; };
    auto u32 = [&](size_t o, uint32_t& v) { if (o + 4 > n) return false; memcpy(&v, d + o, 4); return true; };
    uint16_t mz = 0;
    if (!u16(0, mz) || mz != 0x5A4D) return false;
    uint32_t pe = 0, sig = 0;
    if (!u32(0x3C, pe) || !u32(pe, sig) || sig != 0x00004550) return false;
    uint16_t machine = 0, nsec = 0, optSize = 0, magic = 0;
    if (!u16(pe + 4, machine) || !u16(pe + 6, nsec) || !u16(pe + 20, optSize)) return false;
    size_t opt = pe + 24;
    if (!u16(opt, magic) || magic != 0x20B || machine != 0x8664) return false;
    uint32_t expRva = 0, expSize = 0, ndirs = 0;
    if (!u32(opt + 108, ndirs) || ndirs < 1 || !u32(opt + 112, expRva) || !u32(opt + 116, expSize)) return false;
    size_t sec = opt + optSize;
    auto rvaToOff = [&](uint32_t rva, size_t& off) {
        for (uint16_t i = 0; i < nsec; i++) {
            size_t s = sec + (size_t)i * 40;
            uint32_t vsize = 0, va = 0, rawSize = 0, rawPtr = 0;
            if (!u32(s + 8, vsize) || !u32(s + 12, va) || !u32(s + 16, rawSize) || !u32(s + 20, rawPtr)) return false;
            uint32_t span = vsize > rawSize ? vsize : rawSize;
            if (rva >= va && rva < va + span) { off = (size_t)rawPtr + (rva - va); return off < n; }
        }
        return false;
    };
    if (!expRva) return true;                 // a DLL with no exports at all
    size_t eo = 0;
    if (!rvaToOff(expRva, eo)) return true;
    uint32_t count = 0, namesRva = 0;
    if (!u32(eo + 24, count) || !u32(eo + 32, namesRva)) return true;
    size_t no = 0;
    if (count > 65536 || !rvaToOff(namesRva, no)) return true;
    for (uint32_t i = 0; i < count; i++) {
        uint32_t nr = 0;
        size_t so = 0;
        if (!u32(no + (size_t)i * 4, nr) || !rvaToOff(nr, so)) continue;
        size_t e = so;
        while (e < n && d[e] && e - so < 256) e++;
        names.push_back(std::string((const char*)d + so, e - so));
    }
    return true;
}

inline bool HasExport(const std::vector<std::string>& names, const char* name) {
    return std::find(names.begin(), names.end(), std::string(name)) != names.end();
}

// What a file is, from its bytes. ourMarker is the text our loader carries ("AOT3 Mod Loader v"), oldHookMarker the text
// every AOT3 Hook carries ("AOT3 Hook v").
inline int Classify(const uint8_t* d, size_t n, const char* ourMarker, const char* oldHookMarker) {
    std::vector<std::string> names;
    if (!PeExportNames(d, n, names)) return K_NOT_PE;
    bool di = HasExport(names, "DirectInput8Create");
    if (Contains(d, n, ourMarker) && di) return K_OUR_LOADER;
    if (di && Contains(d, n, oldHookMarker)) return K_OLD_HOOK;
    if (di) return K_PROXY;
    if (HasExport(names, "AOT3Plugin_EarlyLoad")) return K_EARLY;
    return K_PLUGIN;
}

inline std::wstring Lower(std::wstring s) {
    for (auto& c : s) c = (wchar_t)towlower(c);
    return s;
}

inline std::wstring Trim(const std::wstring& s) {
    size_t a = 0, b = s.size();
    while (a < b && iswspace(s[a])) a++;
    while (b > a && iswspace(s[b - 1])) b--;
    return s.substr(a, b - a);
}

inline std::wstring BaseName(const std::wstring& rel) {
    size_t p = rel.find_last_of(L"\\/");
    return p == std::wstring::npos ? rel : rel.substr(p + 1);
}

// One load_order.txt rule: the name as written, whether it switches the file off ("-name"), and whether any file matched.
struct OrderRule { std::wstring name; bool off; };

// load_order.txt: one file per line, as a path relative to the game folder ("plugins\a.dll", "scripts\b.asi") or a bare
// file name. "#" starts a comment. A line "-name" switches that file off. Blank lines are ignored.
inline std::vector<OrderRule> ParseOrder(const std::wstring& text) {
    std::vector<OrderRule> out;
    size_t i = 0;
    while (i <= text.size()) {
        size_t e = text.find_first_of(L"\r\n", i);
        if (e == std::wstring::npos) e = text.size();
        std::wstring ln = text.substr(i, e - i);
        size_t hash = ln.find(L'#');
        if (hash != std::wstring::npos) ln = ln.substr(0, hash);
        ln = Trim(ln);
        if (!ln.empty() && ln[0] == 0xFEFF) ln = Trim(ln.substr(1));
        if (!ln.empty()) {
            bool off = ln[0] == L'-';
            if (off) ln = Trim(ln.substr(1));
            for (auto& c : ln) if (c == L'/') c = L'\\';
            if (!ln.empty()) out.push_back({ ln, off });
        }
        i = e + 1;
    }
    return out;
}

inline bool RuleMatches(const OrderRule& r, const std::wstring& rel) {
    std::wstring want = Lower(r.name), have = Lower(rel);
    if (want.find(L'\\') != std::wstring::npos) return want == have;
    return want == Lower(BaseName(rel));
}

// The number after a marker text in a file ("AOT3 Mod Loader v" then "1 loaded" gives 1), or -1 when the marker is not there.
inline int MarkerVersion(const uint8_t* d, size_t n, const char* marker) {
    size_t ml = strlen(marker);
    if (!ml || n < ml + 1) return -1;
    for (size_t i = 0; i + ml < n; i++) {
        if (d[i] != (uint8_t)marker[0] || memcmp(d + i, marker, ml) != 0) continue;
        int v = 0, digits = 0;
        for (size_t k = i + ml; k < n && d[k] >= '0' && d[k] <= '9' && digits < 6; k++, digits++) v = v * 10 + (d[k] - '0');
        if (digits) return v;
    }
    return -1;
}

// ---------------------------------------------------------------- other mods' dinput8.dll files
// A foreign dinput8 proxy (a file that exports DirectInput8Create and is not ours) runs in one of three ways:
//   early  loaded inside the loader's DllMain (before the game runs). When the player or the mod's manifest asked for early
//          ("elevated"), it is also chained: the loader's DirectInput8Create calls the proxy's DirectInput8Create as well, in the
//          load order. Without such a choice (a file the loader has always run early, a proxy directly in plugins\ or an .asi)
//          it keeps running as it always did: early, but DirectInput is not routed through it (THAIMOD patches from its DllMain).
//   late   loaded on the worker after the delay like an ordinary plugin. Its DllMain runs after the game started. Not chained.
//   off    not loaded.
// Who decides, strongest first: the player (plugins\outside_mods.ini, written by the Mod Loader window, "-name" in
// load_order.txt also means off), the mod's own manifest (a file <name>.aot3.ini beside the DLL with [AOT3Mod] Load=early or
// late), the default. The default is early without the chain for a file the loader has always run early, and late for a file
// in plugins\dinput8\, the folder made for other mods, so nothing runs before the game or inside DirectInput unless asked.
enum LoadMode { LM_DEFAULT = 0, LM_EARLY = 1, LM_LATE = 2, LM_OFF = 3 };

inline const char* ModeName(int m) {
    switch (m) {
    case LM_EARLY: return "early";
    case LM_LATE: return "late";
    case LM_OFF: return "off";
    default: return "";
    }
}

inline int ParseMode(const std::wstring& text) {
    std::wstring t = Lower(Trim(text));
    if (t == L"early" || t == L"elevated" || t == L"1") return LM_EARLY;
    if (t == L"late" || t == L"normal" || t == L"0") return LM_LATE;
    if (t == L"off" || t == L"no" || t == L"disabled") return LM_OFF;
    return LM_DEFAULT;
}

// "name = value" lines of one section of an ini text. ";" and "#" start a comment (a ";" inside a value too). Section and key
// names are compared without case. Returns every pair of the section in file order.
struct IniPair { std::wstring key, value; };
inline std::vector<IniPair> IniSection(const std::wstring& text, const wchar_t* section) {
    std::vector<IniPair> out;
    std::wstring want = Lower(section), cur;
    size_t i = 0;
    while (i <= text.size()) {
        size_t e = text.find_first_of(L"\r\n", i);
        if (e == std::wstring::npos) e = text.size();
        std::wstring ln = text.substr(i, e - i);
        i = e + 1;
        size_t c = ln.find_first_of(L";#");
        if (c != std::wstring::npos) ln = ln.substr(0, c);
        ln = Trim(ln);
        if (!ln.empty() && ln[0] == 0xFEFF) ln = Trim(ln.substr(1));
        if (ln.empty()) continue;
        if (ln[0] == L'[') {
            size_t r = ln.find(L']');
            cur = r == std::wstring::npos ? std::wstring() : Lower(Trim(ln.substr(1, r - 1)));
            continue;
        }
        if (cur != want) continue;
        size_t eq = ln.find(L'=');
        if (eq == std::wstring::npos) continue;
        std::wstring k = Trim(ln.substr(0, eq)), v = Trim(ln.substr(eq + 1));
        for (auto& ch : k) if (ch == L'/') ch = L'\\';
        if (!k.empty()) out.push_back({ k, v });
    }
    return out;
}

// The player's choices, plugins\outside_mods.ini:   [LoadMode]   name = early | late | off   (a path or a bare file name,
// the same rule as load_order.txt). The last line that matches a file wins.
struct ModeRule { std::wstring name; int mode; };
inline std::vector<ModeRule> ParseModes(const std::wstring& text) {
    std::vector<ModeRule> out;
    for (const auto& kv : IniSection(text, L"LoadMode")) {
        int m = ParseMode(kv.value);
        if (m != LM_DEFAULT) out.push_back({ kv.key, m });
    }
    return out;
}

inline int ModeFromRules(const std::vector<ModeRule>& rules, const std::wstring& rel) {
    int m = LM_DEFAULT;
    for (const auto& r : rules) if (RuleMatches(OrderRule{ r.name, false }, rel)) m = r.mode;
    return m;
}

// The manifest of a mod: its own text file <dll without extension>.aot3.ini beside the DLL. [AOT3Mod] Load=early or late.
inline std::wstring ManifestRel(const std::wstring& rel) {
    size_t slash = rel.find_last_of(L"\\/");
    size_t dot = rel.find_last_of(L'.');
    if (dot == std::wstring::npos || (slash != std::wstring::npos && dot < slash)) return rel + L".aot3.ini";
    return rel.substr(0, dot) + L".aot3.ini";
}

inline int ModeFromManifest(const std::wstring& text) {
    for (const auto& kv : IniSection(text, L"AOT3Mod")) if (Lower(kv.key) == L"load") return ParseMode(kv.value);
    return LM_DEFAULT;
}

inline bool InDinput8Folder(const std::wstring& rel) {
    static const wchar_t kFolder[] = L"plugins\\dinput8\\";
    return Lower(rel).compare(0, wcslen(kFolder), kFolder) == 0;
}

// What a foreign dinput8 file really does, and why. offByOrder: a "-name" line of load_order.txt names it.
struct Resolved { int mode; const char* source; bool chain; };
inline Resolved ResolveMode(const std::wstring& rel, bool offByOrder, int fromPlayer, int fromManifest) {
    if (offByOrder) return { LM_OFF, "load_order.txt", false };
    if (fromPlayer != LM_DEFAULT) return { fromPlayer, "outside_mods.ini", fromPlayer == LM_EARLY };
    if (fromManifest != LM_DEFAULT) return { fromManifest, "manifest", fromManifest == LM_EARLY };
    return { InDinput8Folder(rel) ? LM_LATE : LM_EARLY, "default", false };
}

// A candidate file and the decision about it.
struct Entry {
    std::wstring rel;     // relative to the game folder, "plugins\aot3_hook.dll"
    bool off = false;     // switched off by load_order.txt
};

// The default order: the groups in the order given (plugins\*.dll, then *.asi in the game folder, scripts\, plugins\), each
// sorted by name without case. Then every file named in load_order.txt moves to the front, in the order of the file.
// Files a "-name" line names are kept in place but switched off.
inline std::vector<Entry> Order(std::vector<std::vector<std::wstring>> groups, const std::vector<OrderRule>& rules) {
    std::vector<Entry> all;
    for (auto& g : groups) {
        std::sort(g.begin(), g.end(), [](const std::wstring& a, const std::wstring& b) { return Lower(a) < Lower(b); });
        for (auto& r : g) all.push_back({ r, false });
    }
    std::vector<Entry> front;
    for (const auto& rule : rules) {
        for (size_t i = 0; i < all.size(); i++) {
            if (!RuleMatches(rule, all[i].rel)) continue;
            if (rule.off) { all[i].off = true; continue; }
            front.push_back(all[i]);
            all.erase(all.begin() + i);
            i--;
        }
    }
    front.insert(front.end(), all.begin(), all.end());
    return front;
}

// ---------------------------------------------------------------- files that patch only when the game itself loads them
// A foreign dinput8.dll can patch the game from DllMain only when Windows passes a non NULL lpReserved, which it does for a DLL the
// process imports, never for LoadLibrary (Stutter Reduction, Nexus mod 17, is one). For exactly the files in this table the loader
// does what that DllMain would do: after the normal LoadLibrary it calls the file's own gate function and then its own patch
// function, both with the game exe's module handle in rcx, at module base + rva, once. The entry point is never called a second
// time. A file is only matched by its sha256 and its size, so every other file is loaded as before.
struct PatchProxy {
    const char* id;        // the Nexus mod, as othermods.py names it
    const char* name;      // for the log
    uint64_t size;         // file size in bytes, 0 = not checked
    const char* sha256;    // lower case hex
    uint32_t gateRva;      // bool gate(HMODULE exe): true when the exe is the build the patch was written for
    uint32_t patchRva;     // bool patch(HMODULE exe): applies the patch, undoes it itself when a step fails
};

inline const PatchProxy* PatchProxies(size_t* count) {
    static const PatchProxy kTable[] = {
        // Stutter Reduction 1.0 (Nexus mod 17 file 57), found from its disassembly: DllMain (rva 0x2230) tests lpReserved at 0x224e,
        // then calls GetModuleHandleW(NULL), the gate at 0x1da0 and the patch at 0x16c0 with that handle in rcx
        { "stutter-reduction", "Stutter Reduction 1.0", 154112,
          "907eed43c0eaceca8f4af4346897587c5a98783a0c0315f23baee10b14cabc42", 0x1da0, 0x16c0 },
        // Stutter Reduction 1.1 (file 500, 23 Dec 2026, for game version 1.04): the same layout, only DllMain moved to rva 0x22b0
        { "stutter-reduction", "Stutter Reduction 1.1", 154112,
          "b9b581265a182a005deb2545bec1401e913ebd242e251472fed66a01b089cdf2", 0x1da0, 0x16c0 },
    };
    *count = sizeof(kTable) / sizeof(kTable[0]);
    return kTable;
}

inline const PatchProxy* FindPatchProxy(const std::string& sha256, uint64_t size) {
    size_t n = 0;
    const PatchProxy* t = PatchProxies(&n);
    for (size_t i = 0; i < n; i++)
        if (sha256 == t[i].sha256 && (t[i].size == 0 || t[i].size == size)) return &t[i];
    return NULL;
}

// SHA-256 of a byte range as 64 lower case hex characters (FIPS 180-4, the loader needs no other library for it).
inline std::string Sha256Hex(const uint8_t* d, size_t n) {
    static const uint32_t K[64] = {
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be,
        0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa,
        0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85,
        0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3,
        0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f,
        0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2 };
    uint32_t h[8] = { 0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19 };
    auto rotr = [](uint32_t x, int k) { return (x >> k) | (x << (32 - k)); };
    auto block = [&](const uint8_t* p) {
        uint32_t w[64];
        for (int i = 0; i < 16; i++) w[i] = ((uint32_t)p[i * 4] << 24) | ((uint32_t)p[i * 4 + 1] << 16) | ((uint32_t)p[i * 4 + 2] << 8) | p[i * 4 + 3];
        for (int i = 16; i < 64; i++) {
            uint32_t s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
            uint32_t s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16] + s0 + w[i - 7] + s1;
        }
        uint32_t a = h[0], b = h[1], c = h[2], d2 = h[3], e = h[4], f = h[5], g = h[6], hh = h[7];
        for (int i = 0; i < 64; i++) {
            uint32_t S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
            uint32_t ch = (e & f) ^ (~e & g);
            uint32_t t1 = hh + S1 + ch + K[i] + w[i];
            uint32_t S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
            uint32_t mj = (a & b) ^ (a & c) ^ (b & c);
            uint32_t t2 = S0 + mj;
            hh = g; g = f; f = e; e = d2 + t1; d2 = c; c = b; b = a; a = t1 + t2;
        }
        h[0] += a; h[1] += b; h[2] += c; h[3] += d2; h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
    };
    size_t full = n / 64;
    for (size_t i = 0; i < full; i++) block(d + i * 64);
    uint8_t tail[128] = {};
    size_t rest = n - full * 64;
    if (rest) memcpy(tail, d + full * 64, rest);
    tail[rest] = 0x80;
    size_t tailLen = rest < 56 ? 64 : 128;
    uint64_t bits = (uint64_t)n * 8;
    for (int i = 0; i < 8; i++) tail[tailLen - 1 - i] = (uint8_t)(bits >> (8 * i));
    for (size_t o = 0; o < tailLen; o += 64) block(tail + o);
    char out[65];
    for (int i = 0; i < 8; i++) snprintf(out + i * 8, 9, "%08x", h[i]);
    return std::string(out, 64);
}

// JSON string body for a UTF-8 text (quotes, backslashes and control characters escaped).
inline std::string JsonEscape(const std::string& s) {
    std::string o;
    for (unsigned char c : s) {
        if (c == '"' || c == '\\') { o += '\\'; o += (char)c; }
        else if (c < 0x20) { char b[8]; snprintf(b, sizeof(b), "\\u%04x", c); o += b; }
        else o += (char)c;
    }
    return o;
}

}  // namespace ml
