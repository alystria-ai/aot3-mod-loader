// AOT3 Mod Loader, file mods: the rules, with no Windows calls in them (tested by test_filemods.cpp).
//
// A file mod is a folder aot3mods\files\<Mod name>\ that mirrors the game folder: aot3mods\files\Anime Names\asset\archive\data4.arc
// stands for <game>\asset\archive\data4.arc. Only files under asset\ count. The game files are never written. While the game runs the
// loader answers the game's own file calls (CreateFileW, CreateFileA, FindFirstFileW, FindNextFileW, GetFileAttributesW, MFCreateFile,
// hooked in AOT3.exe's import table by name, no game code address) so the game reads the mod's file instead of its own.
//
// Archives. AOT3 mounts every file in asset\archive that starts with the arc magic, in name order, and a later archive's entry wins
// over an earlier one with the same hash (that is how z_thai.arc and z_AnimeNames.arc work). Entries are AES-256-CBC with one fixed IV,
// so an entry's stored bytes do not depend on where they sit: they can be copied into another archive unchanged. So:
//   - a mod's own new archive (z_AnimeNames.arc) is added to the listing of asset\archive under an ordered name (~ml_001_...arc),
//   - a mod's copy of a game archive (Anime Names' data4.arc) is not served whole. The loader compares it with the game's archive
//     entry by entry and mounts only the entries that differ, as a small patch archive in aot3mods\cache\filemods, after the game's
//     archives. Two mods that change different entries of data4.arc then both work,
//   - filemod.ini [ArcEntries] can name single entries (as stored in an archive) by hash or by path.
// The order of mods is aot3mods\files\filemods.txt ("Name : 1" on, "Name : 0" off, a later line wins). Mods it does not name come
// after the named ones, in name order, and are on.
#pragma once
#include <string>
#include <vector>
#include <map>
#include <set>
#include <algorithm>
#include <stdint.h>
#include <string.h>
#include <wchar.h>
#include <wctype.h>
#include "loader_rules.h"

namespace fm {

static const uint32_t kArcMagic = 0x9186A482u;
static const wchar_t kVirtualPrefix[] = L"~ml_";        // '~' sorts after every letter, digit and '_' with or without case

// ---------------------------------------------------------------- names and paths
// A path relative to the game folder, the way the rules compare them: backslashes, lower case, no leading .\ or \.
inline std::wstring NormRel(const std::wstring& in) {
    std::wstring s;
    s.reserve(in.size());
    for (wchar_t c : in) s.push_back(c == L'/' ? L'\\' : (wchar_t)towlower(c));
    while (s.size() >= 2 && s[0] == L'.' && s[1] == L'\\') s.erase(0, 2);
    while (!s.empty() && s[0] == L'\\') s.erase(0, 1);
    return s;
}

// Only files under asset\ are ever served, and never a path with a .. part.
inline bool Servable(const std::wstring& rel) {
    if (rel.size() < 7 || rel.compare(0, 6, L"asset\\") != 0) return false;
    size_t p = 0;
    while (p <= rel.size()) {
        size_t q = rel.find(L'\\', p);
        if (q == std::wstring::npos) q = rel.size();
        std::wstring part = rel.substr(p, q - p);
        if (part.empty() || part == L"." || part == L"..") return false;
        p = q + 1;
    }
    return true;
}

inline std::wstring DirOf(const std::wstring& rel) {
    size_t s = rel.rfind(L'\\');
    return s == std::wstring::npos ? std::wstring() : rel.substr(0, s);
}
inline std::wstring LeafOf(const std::wstring& rel) {
    size_t s = rel.rfind(L'\\');
    return s == std::wstring::npos ? rel : rel.substr(s + 1);
}

// * and ? without case, the way FindFirstFileW matches long names (*.* matches every name).
inline bool WildMatch(const wchar_t* pat, const wchar_t* name) {
    if (!wcscmp(pat, L"*.*")) return true;
    const wchar_t* star = NULL;
    const wchar_t* back = NULL;
    while (*name) {
        if (*pat == L'*') { star = pat++; back = name; continue; }
        if (*pat == L'?' || towlower(*pat) == towlower(*name)) { pat++; name++; continue; }
        if (star) { pat = star + 1; name = ++back; continue; }
        return false;
    }
    while (*pat == L'*') pat++;
    return *pat == 0;
}

inline bool HasWild(const std::wstring& s) { return s.find_first_of(L"*?") != std::wstring::npos; }

// A part of a file name made from a mod name: a to z, 0 to 9, - and _, at most 40 characters.
inline std::wstring Sanitize(const std::wstring& s) {
    std::wstring o;
    for (wchar_t c : s) {
        wchar_t l = (wchar_t)towlower(c);
        o.push_back(((l >= L'a' && l <= L'z') || (l >= L'0' && l <= L'9') || l == L'-' || l == L'_') ? l : L'_');
        if (o.size() >= 40) break;
    }
    return o.empty() ? std::wstring(L"mod") : o;
}

// The part of a cache file name that stands for a mod: Sanitize(name) and 8 hex digits of a hash of the whole name (case folded,
// as Windows folder names are). Sanitize alone gave "Mod A" and "Mod_A", or two Cyrillic names of the same length, one cache file.
inline std::wstring CacheTag(const std::wstring& mod) {
    uint32_t h = 0x811C9DC5u;
    for (wchar_t c : mod) {
        uint32_t u = (uint32_t)towlower(c);
        h = (h ^ (u & 0xFF)) * 0x01000193u;
        h = (h ^ (u >> 8)) * 0x01000193u;
    }
    wchar_t hex[12];
    swprintf(hex, 12, L"_%08x", h);
    return Sanitize(mod) + hex;
}

// The name a mounted archive gets in the listing of asset\archive: ~ml_<position>_<mod>_<what>.arc
inline std::wstring VirtualArcName(int position, const std::wstring& mod, const std::wstring& label) {
    wchar_t num[16];
    swprintf(num, 16, L"%03d", position);
    std::wstring base = label;
    size_t dot = base.rfind(L'.');
    if (dot != std::wstring::npos) base = base.substr(0, dot);
    return std::wstring(kVirtualPrefix) + num + L"_" + Sanitize(mod) + L"_" + Sanitize(base) + L".arc";
}

// The 64 bit name hash of an archive entry: FNV-1a of the path ("./asset/bulk/..."), with . and / read as _ and A to Z as a to z.
inline uint64_t HashPath(const std::string& path) {
    uint64_t h = 0xCBF29CE484222325ull;
    for (unsigned char c : path) {
        if (c == '.' || c == '/') c = '_';
        else if (c >= 'A' && c <= 'Z') c = (unsigned char)(c + 32);
        h ^= (uint64_t)(int64_t)(signed char)c;
        h *= 0x100000001B3ull;
    }
    return h;
}

// ---------------------------------------------------------------- filemods.txt
struct OrderLine { std::wstring name; bool on; };

// "Name : 1" or "Name : 0" per line (a bare "Name" is on, "-Name" is off), # starts a comment.
inline std::vector<OrderLine> ParseOrderFile(const std::wstring& text) {
    std::vector<OrderLine> out;
    size_t p = 0;
    while (p <= text.size()) {
        size_t e = text.find_first_of(L"\r\n", p);
        if (e == std::wstring::npos) e = text.size();
        std::wstring line = text.substr(p, e - p);
        p = e + 1;
        size_t hash = line.find(L'#');
        if (hash != std::wstring::npos) line = line.substr(0, hash);
        if (!line.empty() && line[0] == 0xFEFF) line.erase(0, 1);
        line = ml::Trim(line);
        if (line.empty()) continue;
        bool on = true;
        if (line[0] == L'-') { on = false; line = ml::Trim(line.substr(1)); }
        size_t colon = line.rfind(L':');
        if (colon != std::wstring::npos) {
            std::wstring v = ml::Trim(line.substr(colon + 1));
            if (v == L"0" || v == L"1") { on = on && v == L"1"; line = ml::Trim(line.substr(0, colon)); }
        }
        if (line.empty()) continue;
        bool dup = false;
        for (auto& o : out) if (ml::Lower(o.name) == ml::Lower(line)) { o.on = on; dup = true; }
        if (!dup) out.push_back({ line, on });
    }
    return out;
}

struct ModRef { std::wstring name; bool on; bool listed; };

// The mods in load order: the folders filemods.txt names, in its order, then the others in name order (on). A name in the file
// with no folder is left out.
inline std::vector<ModRef> ResolveOrder(std::vector<std::wstring> folders, const std::vector<OrderLine>& lines) {
    std::sort(folders.begin(), folders.end(), [](const std::wstring& a, const std::wstring& b) { return ml::Lower(a) < ml::Lower(b); });
    std::vector<ModRef> out;
    std::vector<bool> used(folders.size(), false);
    for (const auto& l : lines) {
        for (size_t i = 0; i < folders.size(); i++) {
            if (used[i] || ml::Lower(folders[i]) != ml::Lower(l.name)) continue;
            used[i] = true;
            out.push_back({ folders[i], l.on, true });
            break;
        }
    }
    for (size_t i = 0; i < folders.size(); i++) if (!used[i]) out.push_back({ folders[i], true, false });
    return out;
}

// ---------------------------------------------------------------- archives
struct ArcEntry { uint64_t hash; uint32_t flag, pad; uint64_t size, off; };

inline uint32_t U32(const uint8_t* p) { uint32_t v; memcpy(&v, p, 4); return v; }
inline uint64_t U64(const uint8_t* p) { uint64_t v; memcpy(&v, p, 8); return v; }

// The 0x20 byte header: magic, version 1, u64 header size, u32 entry size 0x20, u32 count, u64 table offset.
inline bool ArcHeader(const uint8_t* h, size_t n, uint64_t fileSize, uint32_t* count, uint64_t* tableOff) {
    if (n < 0x20 || U32(h) != kArcMagic || U32(h + 4) != 1 || U32(h + 0x10) != 0x20) return false;
    *count = U32(h + 0x14);
    *tableOff = U64(h + 0x18);
    if (*count > 1000000) return false;
    // tableOff comes from the file: compared without an addition that could wrap past 2^64 (a huge offset passed before)
    return *tableOff >= 0x20 && *tableOff <= fileSize && (uint64_t)*count * 0x20 <= fileSize - *tableOff;
}

inline bool ArcTable(const uint8_t* t, size_t n, uint32_t count, uint64_t fileSize, std::vector<ArcEntry>& out) {
    out.clear();
    if (n < (size_t)count * 0x20) return false;
    for (uint32_t i = 0; i < count; i++) {
        const uint8_t* e = t + (size_t)i * 0x20;
        ArcEntry a = { U64(e), U32(e + 8), U32(e + 12), U64(e + 16), U64(e + 24) };
        if (a.off > fileSize || a.size > fileSize - a.off) return false;
        out.push_back(a);
    }
    return true;
}

// A whole archive in memory (tests and small files): its entries, or false when it is not an archive.
inline bool ParseArc(const std::vector<uint8_t>& d, std::vector<ArcEntry>& out) {
    uint32_t count = 0;
    uint64_t toff = 0;
    if (!ArcHeader(d.data(), d.size(), d.size(), &count, &toff)) return false;
    return ArcTable(d.data() + toff, d.size() - (size_t)toff, count, d.size(), out);
}

// An archive in the game's own layout (the one the AOT3 Russian translation's tools write): header, table, data at 0x20 steps.
// ArcLayout gives the header and table bytes and each entry's offset for entries of the given sizes (size and off are filled in),
// so a big archive can be written entry by entry.
inline std::vector<uint8_t> ArcLayout(std::vector<ArcEntry>& entries, uint64_t* total) {
    uint64_t count = entries.size();
    uint64_t dataStart = (0x20 + count * 0x20 + 0x1F) & ~0x1Full;
    std::vector<uint8_t> head((size_t)dataStart, 0);
    auto p32 = [&](size_t o, uint32_t v) { memcpy(&head[o], &v, 4); };
    auto p64 = [&](size_t o, uint64_t v) { memcpy(&head[o], &v, 8); };
    p32(0, kArcMagic); p32(4, 1); p64(8, 0x20); p32(0x10, 0x20); p32(0x14, (uint32_t)count); p64(0x18, 0x20);
    uint64_t cur = dataStart;
    for (size_t i = 0; i < entries.size(); i++) {
        entries[i].off = cur;
        size_t t = 0x20 + i * 0x20;
        p64(t, entries[i].hash); p32(t + 8, entries[i].flag); p32(t + 12, entries[i].pad);
        p64(t + 16, entries[i].size); p64(t + 24, cur);
        cur = (cur + entries[i].size + 0x1F) & ~0x1Full;
    }
    *total = cur;
    return head;
}

struct NewEntry { uint64_t hash; uint32_t flag, pad; std::vector<uint8_t> data; };
inline std::vector<uint8_t> BuildArc(const std::vector<NewEntry>& entries) {
    std::vector<ArcEntry> t;
    for (const auto& e : entries) t.push_back({ e.hash, e.flag, e.pad, (uint64_t)e.data.size(), 0 });
    uint64_t total = 0;
    std::vector<uint8_t> out = ArcLayout(t, &total);
    out.resize((size_t)total, 0);
    for (size_t i = 0; i < entries.size(); i++)
        if (!entries[i].data.empty()) memcpy(&out[(size_t)t[i].off], entries[i].data.data(), entries[i].data.size());
    return out;
}

// Which entries of a mod's copy of a game archive differ from the game's: new hashes, another size, or other bytes. read(side, entry)
// gives an entry's stored bytes (side 0 the game's, 1 the mod's). Returns the indices into modEntries.
template <class Reader>
inline std::vector<size_t> DiffEntries(const std::vector<ArcEntry>& stock, const std::vector<ArcEntry>& mod, Reader read) {
    std::map<uint64_t, size_t> byHash;
    for (size_t i = 0; i < stock.size(); i++) byHash[stock[i].hash] = i;
    std::vector<size_t> out;
    std::vector<uint8_t> a, b;
    for (size_t i = 0; i < mod.size(); i++) {
        auto it = byHash.find(mod[i].hash);
        if (it == byHash.end() || stock[it->second].size != mod[i].size) { out.push_back(i); continue; }
        if (!read(0, stock[it->second], a) || !read(1, mod[i], b) || a != b) out.push_back(i);
    }
    return out;
}

// filemod.ini [ArcEntries]: "<hash> = <file>" where hash is 0x and 16 hex digits, or a path such as ./asset/bulk/x.bin
// (its hash is taken), and file is relative to the mod folder and holds the entry as stored in an archive.
struct EntryLine { uint64_t hash; std::wstring file; std::wstring key; };
inline std::vector<EntryLine> ParseEntryLines(const std::wstring& ini) {
    std::vector<EntryLine> out;
    for (const auto& kv : ml::IniSection(ini, L"ArcEntries")) {
        std::wstring k = kv.key;
        for (auto& c : k) if (c == L'\\') c = L'/';     // IniSection turns / into \ in keys, a path needs its slashes back
        uint64_t h = 0;
        if (k.size() > 2 && k[0] == L'0' && (k[1] == L'x' || k[1] == L'X')) {
            wchar_t* end = NULL;
            h = wcstoull(k.c_str() + 2, &end, 16);
            if (!end || *end) continue;
        } else {
            std::string a;
            for (wchar_t c : k) { if (c > 0x7F) { a.clear(); break; } a.push_back((char)c); }
            if (a.empty()) continue;
            h = HashPath(a);
        }
        std::wstring f = kv.value;
        if (f.empty()) continue;
        out.push_back({ h, f, k });
    }
    return out;
}

// ---------------------------------------------------------------- the plan
// What the mods hold, ready for planning. Files are every file under a mod's asset\ folder. A mod archive is something the game
// mounts: the mod's own new archive, the patch archive made from its copy of a game archive, or the archive made from its
// [ArcEntries], with the hashes it holds.
struct InFile { int mod; std::wstring rel; std::wstring full; bool inGame; bool arcMagic; };
struct InArc { int mod; std::wstring label; std::wstring full; std::vector<uint64_t> hashes; std::wstring source; };

// kind: replace (a game file), new (a file the game does not have), archive (an ordered archive name). source says where an
// archive's entries come from, entries how many it holds.
struct Redirect { std::wstring rel; std::wstring full; int mod; std::string kind; std::wstring source; size_t entries = 0; };
struct Virtual { std::wstring dir; std::wstring name; std::wstring full; int mod; };
// kind "file": what is the path. kind "entries": what lists the archives (data4.arc, z_AnimeNames.arc), count entries, the first hash.
struct Conflict { std::string kind = "file"; std::wstring what; std::vector<int> mods; int winner = -1; size_t count = 1; uint64_t firstHash = 0; };
struct Plan {
    std::map<std::wstring, Redirect> redirects;         // key: rel (lower case), incl. the ordered archive names
    std::map<std::wstring, std::vector<Virtual>> extra; // key: dir rel, the names the folder listing gains, in order
    std::vector<Conflict> conflicts;
    std::vector<std::wstring> arcOrder;                 // the mounted archive names, in order
};

// A copy of a game archive (data0.arc to data4.arc and any other archive the game has) is handled by entries, never served whole.
inline bool IsArcReplace(const InFile& f) {
    return f.inGame && f.arcMagic && DirOf(f.rel) == L"asset\\archive";
}
inline bool IsNewArc(const InFile& f) {
    return !f.inGame && f.arcMagic && DirOf(f.rel) == L"asset\\archive";
}

inline std::wstring HexHash(uint64_t h) {
    wchar_t b[24];
    swprintf(b, 24, L"0x%016llx", (unsigned long long)h);
    return b;
}

// mods: names in load order (only the ones that are on). files and arcs from them. arcs must already hold the patch archives.
inline Plan MakePlan(const std::vector<std::wstring>& mods, const std::vector<InFile>& files, const std::vector<InArc>& arcs) {
    Plan plan;
    // whole files: replaced or new, the later mod wins
    std::map<std::wstring, std::vector<int>> byRel;
    for (const auto& f : files) {
        if (IsArcReplace(f) || IsNewArc(f) || !Servable(f.rel)) continue;
        auto& who = byRel[f.rel];
        if (std::find(who.begin(), who.end(), f.mod) == who.end()) who.push_back(f.mod);
        Redirect r;
        r.rel = f.rel;
        r.full = f.full;
        r.mod = f.mod;
        r.kind = f.inGame ? "replace" : "new";
        r.source = f.rel;
        auto it = plan.redirects.find(f.rel);
        if (it == plan.redirects.end() || it->second.mod <= f.mod) plan.redirects[f.rel] = r;
    }
    for (const auto& kv : byRel) {
        if (kv.second.size() < 2) continue;
        Conflict c;
        c.what = kv.first;
        c.mods = kv.second;
        std::sort(c.mods.begin(), c.mods.end());
        c.winner = c.mods.back();
        plan.conflicts.push_back(c);
    }
    // new loose files show in their folder's listing under their own name
    for (const auto& kv : plan.redirects) {
        if (kv.second.kind != "new") continue;
        std::wstring shown = LeafOf(kv.second.full);       // the mod's own spelling of the name
        for (auto& c : shown) if (c == L'/') c = L'\\';
        shown = LeafOf(shown);
        plan.extra[DirOf(kv.first)].push_back({ DirOf(kv.first), shown, kv.second.full, kv.second.mod });
    }
    // archives: mounted after the game's, in load order, each under an ordered name
    std::vector<const InArc*> sorted;
    for (const auto& a : arcs) sorted.push_back(&a);
    std::stable_sort(sorted.begin(), sorted.end(), [](const InArc* x, const InArc* y) {
        if (x->mod != y->mod) return x->mod < y->mod;
        return ml::Lower(x->label) < ml::Lower(y->label);
    });
    std::map<uint64_t, std::vector<std::pair<int, std::wstring>>> byHash;   // hash: (mod, archive label) in mount order
    int pos = 1;
    for (const InArc* a : sorted) {
        if (a->hashes.empty()) continue;
        std::wstring name = VirtualArcName(pos++, mods[a->mod], a->label);
        std::wstring rel = L"asset\\archive\\" + ml::Lower(name);
        std::set<uint64_t> seen;
        for (uint64_t h : a->hashes) {
            if (!seen.insert(h).second) continue;
            byHash[h].push_back({ a->mod, a->label });
        }
        Redirect r;
        r.rel = rel;
        r.full = a->full;
        r.mod = a->mod;
        r.kind = "archive";
        r.source = a->source;
        r.entries = seen.size();
        plan.redirects[rel] = r;
        plan.extra[L"asset\\archive"].push_back({ L"asset\\archive", name, a->full, a->mod });
        plan.arcOrder.push_back(name);
    }
    // an entry two mods change: the archive mounted last wins (one mod's own archives never count as a conflict). One conflict per
    // group of archives, with the number of entries and the first hash.
    std::map<std::wstring, Conflict> grouped;
    std::vector<std::wstring> keys;
    for (const auto& kv : byHash) {
        std::vector<int> mods_;
        for (const auto& w : kv.second) if (std::find(mods_.begin(), mods_.end(), w.first) == mods_.end()) mods_.push_back(w.first);
        if (mods_.size() < 2) continue;
        std::wstring key, labels;
        for (const auto& w : kv.second) {
            key += std::to_wstring(w.first) + L":" + ml::Lower(w.second) + L"|";
            if (labels.find(w.second) == std::wstring::npos) labels += (labels.empty() ? L"" : L", ") + w.second;
        }
        auto it = grouped.find(key);
        if (it == grouped.end()) {
            Conflict c;
            c.kind = "entries";
            c.what = labels;
            c.mods = mods_;
            c.winner = mods_.back();
            c.count = 0;
            c.firstHash = kv.first;
            it = grouped.emplace(key, c).first;
            keys.push_back(key);
        }
        it->second.count++;
    }
    for (const auto& k : keys) plan.conflicts.push_back(grouped[k]);
    return plan;
}

// The listing of a folder with the mods: names from the folder itself (keep), and the plan's extra names that match the pattern and
// are not there already. Used for FindFirstFileW with a wildcard.
inline std::vector<Virtual> ExtraFor(const Plan& plan, const std::wstring& dirRel, const std::wstring& pattern,
                                     const std::vector<std::wstring>& realNames) {
    std::vector<Virtual> out;
    auto it = plan.extra.find(dirRel);
    if (it == plan.extra.end()) return out;
    std::set<std::wstring> have;
    for (const auto& n : realNames) have.insert(ml::Lower(n));
    for (const auto& v : it->second) {
        if (have.count(ml::Lower(v.name))) continue;
        if (!WildMatch(pattern.c_str(), v.name.c_str())) continue;
        out.push_back(v);
    }
    return out;
}

}  // namespace fm
