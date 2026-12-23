// Test for keyblock.h (AOT3 Hook v25). No game, no DirectInput, no window.
//
//   test_keyblock.exe                 runs the self tests, exit code 0 when all pass
//   test_keyblock.exe --read NAME     opens the existing mapping NAME and prints one line:
//                                     "layout=1 active=1 heartbeat=<ms> blocked=01,1c,..."  (Python checks the layout with this)
//   test_keyblock.exe --hold NAME     creates the mapping NAME, blocks Esc (0x01) and Enter (0x1c) with a fresh heartbeat, prints
//                                     "ready", then waits for a line on stdin and exits (Python reads the mapping meanwhile)
#define WIN32_LEAN_AND_MEAN
#define _CRT_SECURE_NO_WARNINGS
#include <windows.h>
#include <stdio.h>
#include <string.h>
#include <initializer_list>
#include "keyblock.h"

static int g_fail = 0, g_checks = 0;
#define CHECK(cond) do { g_checks++; if (!(cond)) { g_fail++; printf("FAIL line %d: %s\n", __LINE__, #cond); } } while (0)

struct Rec { DWORD ofs, data, time, seq; };

static KeyBlock Fresh(LONGLONG now, std::initializer_list<int> scans) {
    KeyBlock kb;
    memset(&kb, 0, sizeof(kb));
    kb.layout = KB_LAYOUT;
    kb.heartbeatMs = now;
    for (int s : scans) kb.mask[s] = 1;
    return kb;
}

static void TestLayout() {
    CHECK(sizeof(KeyBlock) == 288);
    CHECK(offsetof(KeyBlock, heartbeatMs) == 256);
    CHECK(offsetof(KeyBlock, layout) == 264);
}

static void TestActive() {
    const LONGLONG now = 1800000000000LL;
    KeyBlock kb = Fresh(now, { 1 });
    CHECK(KbActive(&kb, now));
    CHECK(KbActive(&kb, now + 2000));
    CHECK(!KbActive(&kb, now + 2001));              // a crashed tool: the mask stops counting after 2 s
    kb.heartbeatMs = now + 1500;
    CHECK(KbActive(&kb, now));                      // a little ahead is fine (clock rounding)
    kb.heartbeatMs = now + 60000;
    CHECK(!KbActive(&kb, now));                     // a heartbeat far in the future is not trusted
    kb.heartbeatMs = 0;
    CHECK(!KbActive(&kb, now));                     // heartbeat 0 means nobody is blocking
    kb = Fresh(now, { 1 });
    kb.layout = 2;
    CHECK(!KbActive(&kb, now));                     // an unknown layout is ignored
    CHECK(!KbActive(NULL, now));
    LONGLONG real = KbNowMs();
    CHECK(real > 1700000000000LL && real < 4000000000000LL);   // a Unix time in ms
}

static void TestState() {
    const LONGLONG now = 1800000000000LL;
    KeyBlock kb = Fresh(now, { 0x01, 0x1C, 0xC8, 0xD0 });
    BYTE latch[256] = { 0 }, keys[256] = { 0 };
    keys[0x01] = 0x80; keys[0x1E] = 0x80;           // Esc (blocked) and A (not blocked)
    KbFilterState(&kb, now, keys, latch);
    CHECK(keys[0x01] == 0);
    CHECK(keys[0x1E] == 0x80);
    // the mask is cleared while Esc is still held: the game must not see the held Esc
    kb.heartbeatMs = 0;
    memset(keys, 0, sizeof(keys)); keys[0x01] = 0x80;
    KbFilterState(&kb, now, keys, latch);
    CHECK(keys[0x01] == 0);
    // released, then pressed again with no mask: now the game gets it
    memset(keys, 0, sizeof(keys));
    KbFilterState(&kb, now, keys, latch);
    CHECK(latch[0x01] == 0);
    keys[0x01] = 0x80;
    KbFilterState(&kb, now, keys, latch);
    CHECK(keys[0x01] == 0x80);
    // a stale heartbeat hides nothing
    kb = Fresh(now - 5000, { 0x01 });
    memset(latch, 0, sizeof(latch)); memset(keys, 0, sizeof(keys)); keys[0x01] = 0x80;
    KbFilterState(&kb, now, keys, latch);
    CHECK(keys[0x01] == 0x80);
    // a key that is held when the mask turns on reads as a new press here, so it is hidden too (the state call cannot know
    // whether the game saw it go down earlier)
    kb = Fresh(now, { 0x01 });
    memset(latch, 0, sizeof(latch)); memset(keys, 0, sizeof(keys)); keys[0x01] = 0x80;
    KbFilterState(&kb, now, keys, latch);          // this reads as a new down while blocked: hidden
    CHECK(keys[0x01] == 0);
}

static void TestEvents() {
    const LONGLONG now = 1800000000000LL;
    KeyBlock kb = Fresh(now, { 0x01, 0xC8 });
    BYTE latch[256] = { 0 };
    // Esc down and up are removed, A and Down keep their order
    Rec r[5] = { { 0x1E, 0x80, 1, 1 }, { 0x01, 0x80, 2, 2 }, { 0xD0, 0x80, 3, 3 }, { 0x01, 0x00, 4, 4 }, { 0x1E, 0x00, 5, 5 } };
    DWORD n = KbFilterEvents(&kb, now, (BYTE*)r, sizeof(Rec), 5, latch, false);
    CHECK(n == 3);
    CHECK(r[0].ofs == 0x1E && r[0].data == 0x80 && r[0].seq == 1);
    CHECK(r[1].ofs == 0xD0 && r[1].seq == 3);
    CHECK(r[2].ofs == 0x1E && r[2].data == 0 && r[2].seq == 5);
    CHECK(latch[0x01] == 0);
    // the mask is cleared between Esc down and Esc up: the up is still removed
    Rec a[1] = { { 0x01, 0x80, 1, 1 } };
    n = KbFilterEvents(&kb, now, (BYTE*)a, sizeof(Rec), 1, latch, false);
    CHECK(n == 0 && latch[0x01] == 1);
    kb.heartbeatMs = 0;
    Rec b[1] = { { 0x01, 0x00, 2, 2 } };
    n = KbFilterEvents(&kb, now, (BYTE*)b, sizeof(Rec), 1, latch, false);
    CHECK(n == 0 && latch[0x01] == 0);
    // Esc went down before the mask: its release must reach the game, or the game would hold Esc forever
    Rec c[1] = { { 0x01, 0x00, 3, 3 } };
    n = KbFilterEvents(&kb, now, (BYTE*)c, sizeof(Rec), 1, latch, false);
    CHECK(n == 1 && c[0].ofs == 0x01);
    // a press with no mask goes through
    Rec d[2] = { { 0x01, 0x80, 4, 4 }, { 0x01, 0x00, 5, 5 } };
    n = KbFilterEvents(&kb, now, (BYTE*)d, sizeof(Rec), 2, latch, false);
    CHECK(n == 2);
    // peek leaves the latch alone, so the same records can be filtered again
    kb = Fresh(now, { 0x01 });
    Rec e[1] = { { 0x01, 0x80, 6, 6 } };
    n = KbFilterEvents(&kb, now, (BYTE*)e, sizeof(Rec), 1, latch, true);
    CHECK(n == 0 && latch[0x01] == 0);
    Rec e2[1] = { { 0x01, 0x80, 6, 6 } };
    n = KbFilterEvents(&kb, now, (BYTE*)e2, sizeof(Rec), 1, latch, false);
    CHECK(n == 0 && latch[0x01] == 1);
    // a stale heartbeat hides nothing
    kb = Fresh(now - 9000, { 0x01 });
    memset(latch, 0, sizeof(latch));
    Rec f[1] = { { 0x01, 0x80, 7, 7 } };
    n = KbFilterEvents(&kb, now, (BYTE*)f, sizeof(Rec), 1, latch, false);
    CHECK(n == 1);
    // other record sizes (16 byte DIDEVICEOBJECTDATA, 20 byte with the app data field)
    struct Rec20 { DWORD ofs, data, time, seq; ULONG_PTR app; };
    kb = Fresh(now, { 0x1C });
    memset(latch, 0, sizeof(latch));
    Rec20 g[3] = { { 0x1C, 0x80, 1, 1, 7 }, { 0x2C, 0x80, 2, 2, 8 }, { 0x1C, 0x00, 3, 3, 9 } };
    n = KbFilterEvents(&kb, now, (BYTE*)g, sizeof(Rec20), 3, latch, false);
    CHECK(n == 1 && g[0].ofs == 0x2C && g[0].app == 8);
    // an empty or null buffer is returned as it is
    CHECK(KbFilterEvents(&kb, now, NULL, 16, 0, latch, false) == 0);
}

static int ReadMapping(const char* name) {
    HANDLE h = OpenFileMappingA(FILE_MAP_ALL_ACCESS, FALSE, name);
    if (!h) { printf("open failed %lu\n", GetLastError()); return 2; }
    KeyBlock* kb = (KeyBlock*)MapViewOfFile(h, FILE_MAP_ALL_ACCESS, 0, 0, KB_SIZE);
    if (!kb) { printf("map failed %lu\n", GetLastError()); return 3; }
    printf("layout=%ld active=%d heartbeat=%lld blocked=", (long)kb->layout, KbActive(kb, KbNowMs()) ? 1 : 0, (long long)kb->heartbeatMs);
    bool first = true;
    for (int i = 0; i < 256; i++) if (kb->mask[i]) { printf(first ? "%02x" : ",%02x", i); first = false; }
    printf("\n");
    return 0;
}

static int HoldMapping(const char* name) {
    HANDLE h = CreateFileMappingA(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, KB_SIZE, name);
    if (!h) { printf("create failed %lu\n", GetLastError()); return 2; }
    KeyBlock* kb = (KeyBlock*)MapViewOfFile(h, FILE_MAP_ALL_ACCESS, 0, 0, KB_SIZE);
    if (!kb) { printf("map failed %lu\n", GetLastError()); return 3; }
    kb->mask[0x01] = 1;
    kb->mask[0x1C] = 1;
    kb->layout = KB_LAYOUT;
    kb->heartbeatMs = KbNowMs();
    printf("ready\n");
    fflush(stdout);
    char buf[16];
    fgets(buf, sizeof(buf), stdin);
    return 0;
}

int main(int argc, char** argv) {
    if (argc == 3 && strcmp(argv[1], "--read") == 0) return ReadMapping(argv[2]);
    if (argc == 3 && strcmp(argv[1], "--hold") == 0) return HoldMapping(argv[2]);
    TestLayout();
    TestActive();
    TestState();
    TestEvents();
    printf("%d checks, %d failed\n", g_checks, g_fail);
    return g_fail ? 1 : 0;
}
