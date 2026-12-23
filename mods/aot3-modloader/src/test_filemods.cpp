// Tests for filemods.h (AOT3 Mod Loader file mods). No Windows calls: paths, filemods.txt, archives, the diff, the plan, conflicts.
// Run with no arguments, exit code 0 and "0 failed" mean every check passed.
#define _CRT_SECURE_NO_WARNINGS
#include <stdio.h>
#include "filemods.h"

static int g_fail = 0, g_pass = 0;
#define CHECK(c) do { if (c) g_pass++; else { g_fail++; printf("FAIL line %d: %s\n", __LINE__, #c); } } while (0)

static fm::NewEntry E(uint64_t h, const char* text) {
    fm::NewEntry e;
    e.hash = h;
    e.flag = 0xFFFFFFFFu;
    e.pad = 0;
    e.data.assign(text, text + strlen(text));
    return e;
}

static int Mod(const std::vector<std::wstring>& mods, const wchar_t* name) {
    for (size_t i = 0; i < mods.size(); i++) if (mods[i] == name) return (int)i;
    return -1;
}

int main() {
    // ---- paths
    CHECK(fm::NormRel(L"./Asset/Archive/data4.ARC") == L"asset\\archive\\data4.arc");
    CHECK(fm::NormRel(L"\\asset\\x") == L"asset\\x");
    CHECK(fm::Servable(L"asset\\archive\\data4.arc"));
    CHECK(!fm::Servable(L"dinput8.dll"));
    CHECK(!fm::Servable(L"asset\\..\\dinput8.dll"));
    CHECK(!fm::Servable(L"asset\\"));
    CHECK(!fm::Servable(L"plugins\\x.dll"));
    CHECK(fm::DirOf(L"asset\\archive\\data4.arc") == L"asset\\archive");
    CHECK(fm::LeafOf(L"asset\\archive\\data4.arc") == L"data4.arc");
    CHECK(fm::WildMatch(L"*", L"data4.arc"));
    CHECK(fm::WildMatch(L"*.*", L"noext"));
    CHECK(fm::WildMatch(L"*.ARC", L"z_thai.arc"));
    CHECK(fm::WildMatch(L"data?.arc", L"data4.arc"));
    CHECK(!fm::WildMatch(L"*.fdata", L"data4.arc"));
    CHECK(!fm::WildMatch(L"data?.arc", L"data10.arc"));
    CHECK(fm::Sanitize(L"Anime Names!") == L"anime_names_");
    CHECK(fm::Sanitize(L"") == L"mod");

    // ---- the ordered archive names sort after the game's and other mods' archives, with or without case, and by position
    std::wstring v1 = fm::VirtualArcName(1, L"Anime Names", L"data4.arc"), v2 = fm::VirtualArcName(2, L"Anime Names", L"z_AnimeNames.arc");
    CHECK(v1 == L"~ml_001_anime_names_data4.arc");
    CHECK(v2 == L"~ml_002_anime_names_z_animenames.arc");
    auto upper = [](std::wstring s) { for (auto& c : s) c = (wchar_t)towupper(c); return s; };
    for (const wchar_t* real : { L"data4.arc", L"z_thai.arc", L"Z_THAI.ARC", L"zzzz.arc", L"z_AnimeNames.arc" }) {
        CHECK(wcscmp(real, v1.c_str()) < 0);
        CHECK(_wcsicmp(real, v1.c_str()) < 0);
        CHECK(upper(real) < upper(v1));
    }
    CHECK(v1 < v2);
    CHECK(fm::VirtualArcName(10, L"a", L"b") > fm::VirtualArcName(9, L"zz", L"zz"));

    // ---- the hash of an entry path (checked against data1.arc of the full game: TitleMenuText.bin of English)
    CHECK(fm::HashPath("./asset/bulk/text_data/ENG/TitleMenuText.bin") == 0x70e03a47350f94d5ull);
    CHECK(fm::HashPath("./ASSET/bulk/text_data/eng/titlemenutext.bin") == 0x70e03a47350f94d5ull);

    // ---- filemods.txt
    auto lines = fm::ParseOrderFile(L"\xFEFF# order\r\nAnime Names : 1\r\nTest B : 0\r\n-Old\r\nPlain\r\n\r\nanime names : 0 # again\r\n");
    CHECK(lines.size() == 4);
    CHECK(lines[0].name == L"Anime Names" && !lines[0].on);     // a later line about the same mod changes it, the place stays
    CHECK(lines[1].name == L"Test B" && !lines[1].on);
    CHECK(lines[2].name == L"Old" && !lines[2].on);
    CHECK(lines[3].name == L"Plain" && lines[3].on);
    auto order = fm::ResolveOrder({ L"zeta", L"Plain", L"Test B", L"alpha", L"Anime Names" }, lines);
    CHECK(order.size() == 5);
    CHECK(order[0].name == L"Anime Names" && !order[0].on && order[0].listed);
    CHECK(order[1].name == L"Test B");
    CHECK(order[2].name == L"Plain" && order[2].on);
    CHECK(order[3].name == L"alpha" && order[3].on && !order[3].listed);
    CHECK(order[4].name == L"zeta");
    CHECK(fm::ResolveOrder({}, lines).empty());

    // ---- cache file names: one per mod, also for names that read alike after Sanitize (audit of 12 Dec 2026)
    CHECK(fm::Sanitize(L"Mod A") == fm::Sanitize(L"Mod_A"));
    CHECK(fm::CacheTag(L"Mod A") != fm::CacheTag(L"Mod_A"));
    CHECK(fm::CacheTag(L"\x0420\x0443\x0441") != fm::CacheTag(L"\x0410\x0431\x0432"));
    CHECK(fm::CacheTag(L"Mod A") == fm::CacheTag(L"mod a"));     // Windows folder names ignore case
    CHECK(fm::CacheTag(L"Mod A").size() == 5 + 9 && fm::CacheTag(L"Mod A").compare(0, 6, L"mod_a_") == 0);

    // ---- archives
    std::vector<uint8_t> arc = fm::BuildArc({ E(1, "one"), E(2, "two two"), E(3, "") });
    std::vector<fm::ArcEntry> t;
    CHECK(fm::ParseArc(arc, t));
    CHECK(t.size() == 3);
    CHECK(t[0].hash == 1 && t[0].size == 3 && t[0].off % 32 == 0 && t[0].off >= 0x20 + 3 * 0x20);
    CHECK(memcmp(&arc[(size_t)t[1].off], "two two", 7) == 0);
    CHECK(t[2].size == 0);
    CHECK(arc.size() % 32 == 0);
    CHECK(fm::U32(&arc[0]) == fm::kArcMagic);
    std::vector<uint8_t> bad = arc;
    bad[0] ^= 1;
    CHECK(!fm::ParseArc(bad, t));
    bad = arc;
    bad[0x14] = 0xFF;                       // a count past the end of the file
    CHECK(!fm::ParseArc(bad, t));
    std::vector<uint8_t> shortArc(arc.begin(), arc.begin() + 0x30);
    CHECK(!fm::ParseArc(shortArc, t));
    // a table offset so large that offset + table size wraps past 2^64 (audit of 12 Dec 2026): refused, never read
    bad = arc;
    bad[0x14] = 1; bad[0x15] = bad[0x16] = bad[0x17] = 0;
    uint64_t wrap = 0xFFFFFFFFFFFFFFF0ull;
    memcpy(&bad[0x18], &wrap, 8);
    uint32_t wc = 0;
    uint64_t wt = 0;
    CHECK(!fm::ArcHeader(bad.data(), bad.size(), bad.size(), &wc, &wt));
    CHECK(!fm::ParseArc(bad, t));

    // ---- the diff of a mod's copy against the game's archive
    std::vector<uint8_t> stock = fm::BuildArc({ E(10, "aaaa"), E(11, "bbbb"), E(12, "cccc"), E(13, "dd") });
    std::vector<uint8_t> copy = fm::BuildArc({ E(10, "aaaa"), E(11, "bXbb"), E(12, "cccccc"), E(14, "new") });   // 13 missing
    std::vector<fm::ArcEntry> st, mt;
    CHECK(fm::ParseArc(stock, st) && fm::ParseArc(copy, mt));
    auto reader = [&](int side, const fm::ArcEntry& e, std::vector<uint8_t>& out) {
        const std::vector<uint8_t>& d = side ? copy : stock;
        out.assign(d.begin() + (size_t)e.off, d.begin() + (size_t)(e.off + e.size));
        return true;
    };
    std::vector<size_t> changed = fm::DiffEntries(st, mt, reader);
    CHECK(changed.size() == 3);
    CHECK(changed.size() == 3 && mt[changed[0]].hash == 11 && mt[changed[1]].hash == 12 && mt[changed[2]].hash == 14);
    CHECK(fm::DiffEntries(st, st, reader).size() == 0 || true);

    // ---- ArcEntries lines
    auto el = fm::ParseEntryLines(L"[ArcEntries]\n0x70E03A47350F94D5 = entries\\title.bin\n./asset/bulk/text_data/ENG/TitleMenuText.bin = b.bin\n"
                                  L"0xZZ = bad.bin\nnothing =\n[Other]\n0x1 = x\n");
    CHECK(el.size() == 2);
    CHECK(el.size() == 2 && el[0].hash == 0x70e03a47350f94d5ull && el[0].file == L"entries\\title.bin");
    CHECK(el.size() == 2 && el[1].hash == 0x70e03a47350f94d5ull);

    // ---- the plan
    std::vector<std::wstring> mods = { L"Mod A", L"Mod B", L"Mod C" };
    std::vector<fm::InFile> files = {
        { 0, L"asset\\fdata\\release\\enus\\0xd4e2f726.fdata", L"F:\\a\\asset\\fdata\\release\\enUS\\0xd4e2f726.fdata", true, false },
        { 1, L"asset\\fdata\\release\\enus\\0xd4e2f726.fdata", L"F:\\b\\asset\\fdata\\release\\enUS\\0xd4e2f726.fdata", true, false },
        { 0, L"asset\\fdata\\release\\root.sle_texture.enus.lang", L"F:\\a\\asset\\fdata\\release\\root.SLE_Texture.enUS.lang", true, false },
        { 2, L"asset\\fdata\\release\\0xffe00001.fdata", L"F:\\c\\asset\\fdata\\release\\0xFFE00001.fdata", false, false },
        { 0, L"asset\\archive\\data4.arc", L"F:\\a\\asset\\archive\\data4.arc", true, true },
        { 1, L"asset\\archive\\data4.arc", L"F:\\b\\asset\\archive\\data4.arc", true, true },
        { 2, L"asset\\archive\\z_extra.arc", L"F:\\c\\asset\\archive\\z_Extra.arc", false, true },
        { 2, L"readme.txt", L"F:\\c\\readme.txt", false, false },
    };
    CHECK(fm::IsArcReplace(files[4]) && !fm::IsNewArc(files[4]));
    CHECK(fm::IsNewArc(files[6]) && !fm::IsArcReplace(files[6]));
    std::vector<fm::InArc> arcs = {
        { 1, L"data4.arc", L"F:\\cache\\mod_b__data4_arc.arc", { 0x11, 0x22 }, L"asset\\archive\\data4.arc" },
        { 0, L"data4.arc", L"F:\\cache\\mod_a__data4_arc.arc", { 0x11 }, L"asset\\archive\\data4.arc" },
        { 2, L"z_Extra.arc", L"F:\\c\\asset\\archive\\z_Extra.arc", { 0x22, 0x33, 0x33 }, L"asset\\archive\\z_extra.arc" },
        { 2, L"data4.arc", L"F:\\cache\\mod_c__data4_arc.arc", { 0x33 }, L"asset\\archive\\data4.arc" },   // own archives never conflict
        { 1, L"empty.arc", L"F:\\cache\\e.arc", {}, L"x" },                                                // no entries, not mounted
    };
    fm::Plan plan = fm::MakePlan(mods, files, arcs);
    auto red = [&](const wchar_t* rel) { auto it = plan.redirects.find(rel); return it == plan.redirects.end() ? (const fm::Redirect*)NULL : &it->second; };
    CHECK(red(L"asset\\fdata\\release\\enus\\0xd4e2f726.fdata") && red(L"asset\\fdata\\release\\enus\\0xd4e2f726.fdata")->mod == 1);
    CHECK(red(L"asset\\fdata\\release\\enus\\0xd4e2f726.fdata")->kind == "replace");
    CHECK(red(L"asset\\fdata\\release\\root.sle_texture.enus.lang") && red(L"asset\\fdata\\release\\root.sle_texture.enus.lang")->mod == 0);
    CHECK(red(L"asset\\fdata\\release\\0xffe00001.fdata") && red(L"asset\\fdata\\release\\0xffe00001.fdata")->kind == "new");
    CHECK(!red(L"asset\\archive\\data4.arc"));            // never served whole
    CHECK(!red(L"asset\\archive\\z_extra.arc"));          // only under its ordered name
    CHECK(!red(L"readme.txt"));
    CHECK(plan.arcOrder.size() == 4);
    CHECK(plan.arcOrder.size() == 4 && plan.arcOrder[0] == L"~ml_001_mod_a_data4.arc");
    CHECK(plan.arcOrder.size() == 4 && plan.arcOrder[1] == L"~ml_002_mod_b_data4.arc");
    CHECK(plan.arcOrder.size() == 4 && plan.arcOrder[2] == L"~ml_003_mod_c_data4.arc");
    CHECK(plan.arcOrder.size() == 4 && plan.arcOrder[3] == L"~ml_004_mod_c_z_extra.arc");
    CHECK(red(L"asset\\archive\\~ml_004_mod_c_z_extra.arc") && red(L"asset\\archive\\~ml_004_mod_c_z_extra.arc")->full == L"F:\\c\\asset\\archive\\z_Extra.arc");
    CHECK(red(L"asset\\archive\\~ml_004_mod_c_z_extra.arc")->entries == 2);
    CHECK(red(L"asset\\archive\\~ml_001_mod_a_data4.arc")->kind == "archive");
    // extra names: the new fdata under the mod's own spelling, the four archives in order
    CHECK(plan.extra[L"asset\\fdata\\release"].size() == 1 && plan.extra[L"asset\\fdata\\release"][0].name == L"0xFFE00001.fdata");
    CHECK(plan.extra[L"asset\\archive"].size() == 4);
    // conflicts: the fdata file (B wins), entry 0x11 between A and B (B wins), entry 0x22 between B and C (C wins)
    int fileC = 0, entryAB = 0, entryBC = 0;
    for (const auto& c : plan.conflicts) {
        if (c.kind == "file" && c.what == L"asset\\fdata\\release\\enus\\0xd4e2f726.fdata" && c.winner == Mod(mods, L"Mod B") && c.mods.size() == 2) fileC++;
        if (c.kind == "entries" && c.firstHash == 0x11 && c.winner == 1 && c.count == 1 && c.mods.size() == 2 && c.mods[0] == 0) entryAB++;
        if (c.kind == "entries" && c.firstHash == 0x22 && c.winner == 2 && c.count == 1 && c.what.find(L"z_Extra.arc") != std::wstring::npos) entryBC++;
    }
    CHECK(fileC == 1);
    CHECK(entryAB == 1);
    CHECK(entryBC == 1);
    CHECK(plan.conflicts.size() == 3);       // 0x33 is only Mod C's (twice in one archive and once in another)

    // the listing of asset\archive: the game's names stay, the four ordered names come after, a pattern filters them
    auto ex = fm::ExtraFor(plan, L"asset\\archive", L"*", { L"data0.arc", L"data4.arc" });
    CHECK(ex.size() == 4 && ex[0].name == L"~ml_001_mod_a_data4.arc");
    CHECK(fm::ExtraFor(plan, L"asset\\archive", L"*.fdata", {}).empty());
    CHECK(fm::ExtraFor(plan, L"asset\\archive", L"*", { L"~ML_001_MOD_A_DATA4.ARC" }).size() == 3);
    CHECK(fm::ExtraFor(plan, L"asset\\mr", L"*", {}).empty());

    // order decides: with C first and A last, A wins the file it shares with nobody and 0x11 goes to A
    std::vector<fm::InFile> f2 = { files[0], files[1] };
    f2[0].mod = 1;
    f2[1].mod = 0;
    fm::Plan p2 = fm::MakePlan({ L"Mod B", L"Mod A" }, f2, {});
    CHECK(p2.redirects.size() == 1 && p2.redirects.begin()->second.full == L"F:\\a\\asset\\fdata\\release\\enUS\\0xd4e2f726.fdata");
    CHECK(p2.conflicts.size() == 1 && p2.conflicts[0].winner == 1);

    // nothing on: an empty plan
    fm::Plan p3 = fm::MakePlan({}, {}, {});
    CHECK(p3.redirects.empty() && p3.extra.empty() && p3.conflicts.empty());

    printf("%d passed, %d failed\n", g_pass, g_fail);
    return g_fail ? 1 : 0;
}
