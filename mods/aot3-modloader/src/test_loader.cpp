// Tests for loader_rules.h (AOT3 Mod Loader). No Windows loading: order, load_order.txt, classification, JSON.
// Run with no arguments, exit code 0 and "0 failed" mean every check passed.
// With "--classify <file>" it prints the kind of a real file (used by test_modloader.py on built DLLs).
#define _CRT_SECURE_NO_WARNINGS
#include <stdio.h>
#include <vector>
#include <string>
#include "loader_rules.h"

static int g_fail = 0, g_pass = 0;
#define CHECK(c) do { if (c) g_pass++; else { g_fail++; printf("FAIL line %d: %s\n", __LINE__, #c); } } while (0)

static std::wstring Join(const std::vector<ml::Entry>& v) {
    std::wstring s;
    for (auto& e : v) { if (!s.empty()) s += L"|"; s += e.rel; if (e.off) s += L"(off)"; }
    return s;
}

// A tiny PE32+ file with an export table holding the given names (enough for PeExportNames).
static std::vector<uint8_t> MakePe(const std::vector<std::string>& exports, const char* extraText = "", uint16_t machine = 0x8664) {
    std::vector<uint8_t> d(0x1000, 0);
    auto p16 = [&](size_t o, uint16_t v) { memcpy(&d[o], &v, 2); };
    auto p32 = [&](size_t o, uint32_t v) { memcpy(&d[o], &v, 4); };
    p16(0, 0x5A4D); p32(0x3C, 0x80); p32(0x80, 0x4550);
    p16(0x84, machine); p16(0x86, 1); p16(0x94, 240);          // one section, optional header 240 bytes
    size_t opt = 0x98;
    p16(opt, 0x20B); p32(opt + 108, 16);
    p32(opt + 112, 0x1000 + 0x100); p32(opt + 116, 0x200);     // export directory at rva 0x1100
    size_t sec = opt + 240;
    memcpy(&d[sec], ".rdata", 6); p32(sec + 8, 0x800); p32(sec + 12, 0x1000); p32(sec + 16, 0x800); p32(sec + 20, 0x400);
    // file offset of rva r is 0x400 + (r - 0x1000)
    size_t ed = 0x400 + 0x100;
    p32(ed + 24, (uint32_t)exports.size()); p32(ed + 32, 0x1000 + 0x200);
    size_t namesTable = 0x400 + 0x200, str = 0x400 + 0x300;
    for (size_t i = 0; i < exports.size(); i++) {
        p32(namesTable + i * 4, (uint32_t)(0x1000 + (str - 0x400)));
        memcpy(&d[str], exports[i].c_str(), exports[i].size() + 1);
        str += exports[i].size() + 1;
    }
    size_t tl = strlen(extraText);
    memcpy(&d[0xC00], extraText, tl);
    return d;
}

static int Kind(const std::vector<uint8_t>& d) { return ml::Classify(d.data(), d.size(), "AOT3 Mod Loader v", "AOT3 Hook v"); }

int main(int argc, char** argv) {
    if (argc == 3 && strcmp(argv[1], "--classify") == 0) {
        FILE* f = fopen(argv[2], "rb");
        if (!f) return 2;
        std::vector<uint8_t> d;
        int c;
        while ((c = fgetc(f)) != EOF) d.push_back((uint8_t)c);
        fclose(f);
        printf("%s\n", ml::KindName(Kind(d)));
        return 0;
    }
    // ---- order
    std::vector<std::vector<std::wstring>> g = {
        { L"plugins\\b.dll", L"plugins\\A.dll", L"plugins\\aot3_hook.dll" },
        { L"Zed.asi", L"alpha.asi" },
        { L"scripts\\AOT3-No-Intro.asi" },
        {},
    };
    CHECK(Join(ml::Order(g, {})) == L"plugins\\A.dll|plugins\\aot3_hook.dll|plugins\\b.dll|alpha.asi|Zed.asi|scripts\\AOT3-No-Intro.asi");
    auto rules = ml::ParseOrder(L"\xFEFF# first the hook\r\n  aot3_hook.dll  \r\n\r\nscripts/AOT3-No-Intro.asi # by path\n-b.dll\nmissing.dll\n");
    CHECK(rules.size() == 4);
    CHECK(rules[0].name == L"aot3_hook.dll" && !rules[0].off);
    CHECK(rules[1].name == L"scripts\\AOT3-No-Intro.asi");
    CHECK(rules[2].name == L"b.dll" && rules[2].off);
    CHECK(Join(ml::Order(g, rules)) == L"plugins\\aot3_hook.dll|scripts\\AOT3-No-Intro.asi|plugins\\A.dll|plugins\\b.dll(off)|alpha.asi|Zed.asi");
    // a bare name matches in every folder, a path only its own file, case does not matter
    auto r2 = ml::ParseOrder(L"ALPHA.ASI\nplugins\\zed.asi\n");
    CHECK(Join(ml::Order(g, r2)) == L"alpha.asi|plugins\\A.dll|plugins\\aot3_hook.dll|plugins\\b.dll|Zed.asi|scripts\\AOT3-No-Intro.asi");
    CHECK(ml::ParseOrder(L"").empty());
    CHECK(ml::ParseOrder(L"#only a comment\n  \n-\n").empty());

    // ---- classification
    CHECK(Kind(MakePe({ "AOT3Plugin_Init" })) == ml::K_PLUGIN);
    CHECK(Kind(MakePe({})) == ml::K_PLUGIN);
    CHECK(Kind(MakePe({ "AOT3Plugin_EarlyLoad", "AOT3Hook_Version" }, "AOT3 Hook v29 loaded")) == ml::K_EARLY);
    CHECK(Kind(MakePe({ "DirectInput8Create", "DllCanUnloadNow" }, "\\dinput8.dll")) == ml::K_PROXY);
    CHECK(Kind(MakePe({ "DirectInput8Create", "AOT3Hook_Version" }, "AOT3 Hook v27 loaded")) == ml::K_OLD_HOOK);
    CHECK(Kind(MakePe({ "DirectInput8Create", "AOT3Loader_Version" }, "AOT3 Mod Loader v1 loaded AOT3 Hook v")) == ml::K_OUR_LOADER);
    CHECK(Kind(MakePe({ "DirectInput8Create" }, "", 0x14c)) == ml::K_NOT_PE);     // a 32 bit DLL
    // the export sets of the Nexus mods (read from their files on 14 Dec 2026, nothing was loaded)
    CHECK(Kind(MakePe({ "Aot3TitanTag", "DirectInput8Create" }, "TitanShift.ini")) == ml::K_PROXY);       // Titan Shift, dll and asi
    CHECK(Kind(MakePe({ "DirectInput8Create", "DllCanUnloadNow", "DllGetClassObject", "DllRegisterServer", "DllUnregisterServer" })) == ml::K_PROXY);   // a plain forwarder asi (Sliders, First Person, Combat Uniform)
    CHECK(Kind(MakePe({ "DirectInput8Create", "DllCanUnloadNow", "GetFileVersionInfoA", "GetFileVersionInfoW", "VerQueryValueW" })) == ml::K_PROXY);   // Ultimate ASI Loader named version.dll
    CHECK(Kind(MakePe({ "AOT3Plugin_Init" }, "SurveySquad.ini")) == ml::K_PLUGIN);                       // Survey Squad, Mod Loader edition
    CHECK(Kind(MakePe({ "AOT3Plugin_EarlyLoad", "AOT3Plugin_Init" }, "Combat Cloak Toggle")) == ml::K_EARLY);   // Cloak Toggle, Mod Loader edition
    CHECK(Kind(MakePe({ "AOT3Plugin_EarlyLoad" }, "linux")) == ml::K_EARLY);                              // Thunder Spear Linux port
    CHECK(Kind(MakePe({ "XInputGetState", "XInputSetState", "XInputGetCapabilities" }, "Combat Cloak Toggle")) == ml::K_PLUGIN);   // Cloak Toggle standalone xinput1_4.dll is not a proxy we chain
    std::vector<uint8_t> junk(300, 'x');
    CHECK(Kind(junk) == ml::K_NOT_PE);
    std::vector<uint8_t> tiny = { 'M', 'Z' };
    CHECK(Kind(tiny) == ml::K_NOT_PE);
    auto trunc = MakePe({ "DirectInput8Create" });
    trunc.resize(0x500);                                                          // export names cut off: still a DLL, no names
    CHECK(Kind(trunc) == ml::K_PLUGIN);
    std::vector<std::string> names;
    CHECK(ml::PeExportNames(MakePe({ "a", "bb", "ccc" }).data(), 0x1000, names) && names.size() == 3 && names[2] == "ccc");

    // ---- the version of a loader copy
    {
        auto v1 = MakePe({ "DirectInput8Create" }, "AOT3 Mod Loader v1 loaded");
        auto v12 = MakePe({ "DirectInput8Create" }, "xx AOT3 Mod Loader v12 loaded");
        auto none = MakePe({ "DirectInput8Create" }, "AOT3 Mod Loader v loaded");
        CHECK(ml::MarkerVersion(v1.data(), v1.size(), "AOT3 Mod Loader v") == 1);
        CHECK(ml::MarkerVersion(v12.data(), v12.size(), "AOT3 Mod Loader v") == 12);
        CHECK(ml::MarkerVersion(none.data(), none.size(), "AOT3 Mod Loader v") == -1);
        CHECK(ml::MarkerVersion(v1.data(), v1.size(), "no such marker") == -1);
        CHECK(Kind(none) == ml::K_OUR_LOADER);               // a copy without a number is still a copy of the loader
    }

    // ---- other mods' dinput8.dll: ini text, modes, manifest, the decision
    {
        std::wstring text = L"\xFEFF; the player's choices\r\n[LoadMode]\r\nthaimod.dll = EARLY ; first\r\nplugins\\dinput8\\Foo\\dinput8.dll = late\r\n"
                            L"Bar\\dinput8.dll=off\r\nbroken line\r\nnothing = maybe\r\n[Other]\r\nignored.dll = early\r\n";
        auto modes = ml::ParseModes(text);
        CHECK(modes.size() == 3);
        CHECK(modes[0].name == L"thaimod.dll" && modes[0].mode == ml::LM_EARLY);
        CHECK(modes[1].name == L"plugins\\dinput8\\Foo\\dinput8.dll" && modes[1].mode == ml::LM_LATE);
        CHECK(modes[2].mode == ml::LM_OFF);
        CHECK(ml::ModeFromRules(modes, L"plugins\\THAIMOD.dll") == ml::LM_EARLY);                       // a bare name matches in every folder
        CHECK(ml::ModeFromRules(modes, L"plugins\\dinput8\\foo\\dinput8.dll") == ml::LM_LATE);          // a path only its own file
        CHECK(ml::ModeFromRules(modes, L"plugins\\dinput8\\Other\\dinput8.dll") == ml::LM_DEFAULT);
        CHECK(ml::ModeFromRules(modes, L"plugins\\ignored.dll") == ml::LM_DEFAULT);                     // another section
        auto twice = ml::ParseModes(L"[LoadMode]\nx.dll=early\nx.dll=late\n");
        CHECK(ml::ModeFromRules(twice, L"plugins\\x.dll") == ml::LM_LATE);                              // the last line wins
        CHECK(ml::ParseModes(L"").empty());
        CHECK(ml::ParseMode(L" Elevated ") == ml::LM_EARLY && ml::ParseMode(L"normal") == ml::LM_LATE && ml::ParseMode(L"x") == ml::LM_DEFAULT);

        CHECK(ml::ManifestRel(L"plugins\\dinput8\\Foo\\dinput8.dll") == L"plugins\\dinput8\\Foo\\dinput8.aot3.ini");
        CHECK(ml::ManifestRel(L"plugins\\dinput8\\thai.mod\\noext") == L"plugins\\dinput8\\thai.mod\\noext.aot3.ini");
        CHECK(ml::ModeFromManifest(L"[AOT3Mod]\nName=Foo\nLoad = early\n") == ml::LM_EARLY);
        CHECK(ml::ModeFromManifest(L"[aot3mod]\nload=late\n") == ml::LM_LATE);
        CHECK(ml::ModeFromManifest(L"[Other]\nLoad=early\n") == ml::LM_DEFAULT);
        CHECK(ml::ModeFromManifest(L"") == ml::LM_DEFAULT);

        // the decision: load_order.txt off, then the player, then the manifest, then the default of the place
        ml::Resolved r = ml::ResolveMode(L"plugins\\dinput8\\Foo\\dinput8.dll", true, ml::LM_EARLY, ml::LM_EARLY);
        CHECK(r.mode == ml::LM_OFF && !r.chain && strcmp(r.source, "load_order.txt") == 0);
        r = ml::ResolveMode(L"plugins\\dinput8\\Foo\\dinput8.dll", false, ml::LM_LATE, ml::LM_EARLY);
        CHECK(r.mode == ml::LM_LATE && !r.chain && strcmp(r.source, "outside_mods.ini") == 0);
        r = ml::ResolveMode(L"plugins\\dinput8\\Foo\\dinput8.dll", false, ml::LM_EARLY, ml::LM_LATE);
        CHECK(r.mode == ml::LM_EARLY && r.chain);
        r = ml::ResolveMode(L"plugins\\dinput8\\Foo\\dinput8.dll", false, ml::LM_DEFAULT, ml::LM_EARLY);
        CHECK(r.mode == ml::LM_EARLY && r.chain && strcmp(r.source, "manifest") == 0);
        r = ml::ResolveMode(L"plugins\\dinput8\\Foo\\dinput8.dll", false, ml::LM_DEFAULT, ml::LM_DEFAULT);
        CHECK(r.mode == ml::LM_LATE && !r.chain && strcmp(r.source, "default") == 0);           // the new folder: late unless asked
        r = ml::ResolveMode(L"PLUGINS\\DINPUT8\\x.dll", false, ml::LM_DEFAULT, ml::LM_DEFAULT);
        CHECK(r.mode == ml::LM_LATE);
        r = ml::ResolveMode(L"plugins\\dinput8.dll", false, ml::LM_DEFAULT, ml::LM_DEFAULT);
        CHECK(r.mode == ml::LM_EARLY && !r.chain && strcmp(r.source, "default") == 0);          // always run early, not chained, as before
        r = ml::ResolveMode(L"bodysliders.asi", false, ml::LM_DEFAULT, ml::LM_DEFAULT);
        CHECK(r.mode == ml::LM_EARLY && !r.chain);
        CHECK(!ml::InDinput8Folder(L"plugins\\dinput8x\\a.dll") && ml::InDinput8Folder(L"plugins\\dinput8\\a.dll"));
    }

    // ---- the new folders in the default order: plugins\*.dll, plugins\dinput8, then the .asi groups, plugins\asi last
    {
        std::vector<std::vector<std::wstring>> g = {
            { L"plugins\\b.dll" },
            { L"plugins\\dinput8\\Zed\\dinput8.dll", L"plugins\\dinput8\\a.dll", L"plugins\\dinput8\\Alpha\\dinput8.dll" },
            { L"root.asi" }, { L"scripts\\s.asi" }, { L"plugins\\p.asi" }, { L"plugins\\asi\\q.asi" },
        };
        CHECK(Join(ml::Order(g, {})) == L"plugins\\b.dll|plugins\\dinput8\\a.dll|plugins\\dinput8\\Alpha\\dinput8.dll|plugins\\dinput8\\Zed\\dinput8.dll|"
                                         L"root.asi|scripts\\s.asi|plugins\\p.asi|plugins\\asi\\q.asi");
        // load_order.txt moves one of them first, and the chain order follows the list
        auto rules = ml::ParseOrder(L"plugins\\dinput8\\Zed\\dinput8.dll\n-plugins\\dinput8\\a.dll\n");
        CHECK(Join(ml::Order(g, rules)) == L"plugins\\dinput8\\Zed\\dinput8.dll|plugins\\b.dll|plugins\\dinput8\\a.dll(off)|plugins\\dinput8\\Alpha\\dinput8.dll|"
                                            L"root.asi|scripts\\s.asi|plugins\\p.asi|plugins\\asi\\q.asi");
    }

    // ---- json
    CHECK(ml::JsonEscape("plugins\\a \"b\"\n") == "plugins\\\\a \\\"b\\\"\\u000a");
    CHECK(std::string(ml::KindName(ml::K_PROXY)) == "dinput8-proxy");

    // ---- sha256 (FIPS 180-4 vectors) and the table of files that patch only when the game imports them
    {
        auto H = [](const std::string& s) { return ml::Sha256Hex((const uint8_t*)s.data(), s.size()); };
        CHECK(H("") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
        CHECK(H("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
        CHECK(H("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq") == "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1");
        CHECK(H(std::string(1000000, 'a')) == "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0");
        CHECK(H(std::string(55, 'x')).size() == 64 && H(std::string(56, 'x')) != H(std::string(55, 'x')) && H(std::string(64, 'x')) != H(std::string(63, 'x')));
        const char* stutter = "907eed43c0eaceca8f4af4346897587c5a98783a0c0315f23baee10b14cabc42";
        const ml::PatchProxy* pp = ml::FindPatchProxy(stutter, 154112);
        CHECK(pp != NULL && std::string(pp->id) == "stutter-reduction" && pp->gateRva == 0x1da0 && pp->patchRva == 0x16c0);
        const ml::PatchProxy* p11 = ml::FindPatchProxy("b9b581265a182a005deb2545bec1401e913ebd242e251472fed66a01b089cdf2", 154112);
        CHECK(p11 != NULL && std::string(p11->id) == "stutter-reduction" && p11->gateRva == 0x1da0 && p11->patchRva == 0x16c0);
        CHECK(ml::FindPatchProxy(stutter, 154113) == NULL);                      // the size must match as well
        CHECK(ml::FindPatchProxy(std::string(64, '0'), 154112) == NULL);         // another file is never matched
        CHECK(ml::FindPatchProxy("", 0) == NULL);
    }

    printf("%d passed, %d failed\n", g_pass, g_fail);
    return g_fail ? 1 : 0;
}
