// Tests for the input rules of AOT3 Hook (inputrules.h) and a stand-in game for aot3_hook.dll. Never shipped.
//
//   test_input.exe --rules          the pure rules: cooperative level, blank or pass on, Acquire. Exit code 0 and "0 failed".
//   test_input.exe <aot3_hook.dll>  acts as the game process. It loads the hook, hands it a fake IDirectInput8 the way AOT3 Mod
//                                   Loader does, creates a fake keyboard and mouse through it and prints what the fake devices
//                                   saw. No window of this process is ever in front, so this is the "game in the background" case.
//
// The fake devices never touch real input. The program never calls ClipCursor or SetCursorPos itself.
#define WIN32_LEAN_AND_MEAN
#define _CRT_SECURE_NO_WARNINGS
#include <windows.h>
#include <unknwn.h>
#include <stdio.h>
#include <string.h>
#include "inputrules.h"

static int g_fail = 0, g_pass = 0;
#define CHECK(c) do { if (c) g_pass++; else { g_fail++; printf("FAIL line %d: %s\n", __LINE__, #c); } } while (0)

static int Rules() {
    // cooperative level: the game's own flags pass through, the forced level keeps only the Windows key bit
    CHECK(InputCoopLevel(0x6, false) == 0x6);
    CHECK(InputCoopLevel(0x16, false) == 0x16);
    CHECK(InputCoopLevel(0x5, false) == 0x5);          // an exclusive foreground level of another build stays exclusive
    CHECK(InputCoopLevel(0x6, true) == 0xA);
    CHECK(InputCoopLevel(0x16, true) == 0x1A);
    CHECK(InputCoopLevel(0x5, true) == 0xA);

    // Get calls. gameInFront false: the real data never reaches the game, failed or not, in both modes
    for (int force = 0; force < 2; force++) {
        CHECK(BlankRealData(false, false, force != 0));
        CHECK(BlankRealData(true, false, force != 0));
        CHECK(!PassFailureOn(true, false, force != 0));
        CHECK(!PassFailureOn(false, false, force != 0));
    }
    // game in front, default mode: real data stands, a failure goes to the game untouched so it can acquire again
    CHECK(!BlankRealData(false, true, false));
    CHECK(!BlankRealData(true, true, false));
    CHECK(PassFailureOn(true, true, false));
    CHECK(!PassFailureOn(false, true, false));
    // game in front, old forced mode: a failure is hidden as before
    CHECK(!BlankRealData(false, true, true));
    CHECK(BlankRealData(true, true, true));
    CHECK(!PassFailureOn(true, true, true));

    // Acquire: only a failure in the background in the default mode is answered ok
    CHECK(AcquireAnswerOk(true, false, false));
    CHECK(!AcquireAnswerOk(true, true, false));       // in front the game sees the real answer
    CHECK(!AcquireAnswerOk(false, false, false));
    CHECK(!AcquireAnswerOk(true, false, true));       // the forced level acquires in the background itself

    // Poll: the game skips its read when Poll fails, so a failure in the background is answered DI_NOEFFECT, never in front
    CHECK(PollAnswerOk(true, false, false));
    CHECK(!PollAnswerOk(true, true, false));          // in front the game sees the real answer and acquires again as unmodded
    CHECK(!PollAnswerOk(false, false, false));        // a working device keeps its own answer
    CHECK(!PollAnswerOk(false, true, false));
    CHECK(!PollAnswerOk(true, false, true));          // the forced level is acquired in the background, its Poll works by itself
    CHECK(POLL_ANSWER_OK == 1);                       // passes the game's own test: (unsigned)hr <= 1

    // Cursor clip: the game's own leftover is freed only while the system clip equals the rect the game set in front
    ClipBox game = { 100, 50, 1466, 818 };
    CHECK(ClipBoxEqual(game, game));
    CHECK(ClipIsGameLeftover(true, game, true, game));                           // the game's clip is still active
    ClipBox other = { 0, 0, 800, 600 };                                          // another app took the clip over
    CHECK(!ClipIsGameLeftover(true, game, true, other));
    ClipBox off = { 100, 50, 1466, 819 };                                        // one pixel off is another clip
    CHECK(!ClipIsGameLeftover(true, game, true, off));
    CHECK(!ClipIsGameLeftover(false, game, true, game));                         // the game has no clip of its own (never set, or released)
    CHECK(!ClipIsGameLeftover(true, game, false, game));                         // GetClipCursor failed: do not touch anything
    CHECK(!ClipIsGameLeftover(false, game, false, game));
    printf("%d passed, %d failed\n", g_pass, g_fail);
    return g_fail ? 1 : 0;
}

// ---------------------------------------------------------------- the stand-in game
static const GUID kSysKeyboard = { 0x6F1D2B61, 0xD5A0, 0x11CF, { 0xBF, 0xC7, 0x44, 0x45, 0x53, 0x54, 0x00, 0x00 } };
static const GUID kSysMouse = { 0x6F1D2B60, 0xD5A0, 0x11CF, { 0xBF, 0xC7, 0x44, 0x45, 0x53, 0x54, 0x00, 0x00 } };

// The fake devices behave like DirectInput's own: a device at a FOREGROUND level (the game's 0x6) cannot be acquired while the
// game is not in front (Acquire answers 0x80070005), and an unacquired device answers Poll, GetDeviceState and GetDeviceData with
// DIERR_NOTACQUIRED. A BACKGROUND level (0xA) device acquires anywhere. "In front" is g_front, set by FAKE_FRONT=1 (only with the
// test build of the hook, which takes it from AOT3HookTest_SetFront, the real process is never in front).
static bool g_deviceFails = false;               // FAKE_FAIL: the device answers NOTACQUIRED and Acquire answers ACCESSDENIED, always
static bool g_front = false;
struct FakeDevice { void** vtbl; DWORD coop; int acquireCalls; bool acquired; };
struct FakeDI { void** vtbl; };

static bool Usable(FakeDevice* d) { return !g_deviceFails && d->acquired && !((d->coop & DISCL_FOREGROUND_BIT) && !g_front); }
static HRESULT WINAPI DevSetCoop(void* self, HWND, DWORD flags) { ((FakeDevice*)self)->coop = flags; return S_OK; }
static HRESULT WINAPI DevAcquire(void* self) {
    FakeDevice* d = (FakeDevice*)self;
    d->acquireCalls++;
    if (g_deviceFails || ((d->coop & DISCL_FOREGROUND_BIT) && !g_front)) { d->acquired = false; return (HRESULT)0x80070005; }
    d->acquired = true;
    return S_OK;
}
static HRESULT WINAPI DevPoll(void* self) { return Usable((FakeDevice*)self) ? 1 : (HRESULT)0x8007000C; }   // DI_NOEFFECT or DIERR_NOTACQUIRED
static HRESULT WINAPI DevGetState(void* self, DWORD cb, void* data) {
    if (!Usable((FakeDevice*)self)) return (HRESULT)0x8007000C;
    memset(data, 0x55, cb);                                    // "real" input: every key and button looks pressed
    return S_OK;
}
static HRESULT WINAPI DevGetData(void* self, DWORD cbObj, void* rgdod, DWORD* inOut, DWORD) {
    if (!Usable((FakeDevice*)self)) return (HRESULT)0x8007000C;
    if (rgdod && inOut && *inOut >= 1) { memset(rgdod, 0, cbObj); ((DWORD*)rgdod)[0] = 0x30; ((DWORD*)rgdod)[1] = 0x80; *inOut = 1; }   // a real B key event
    else if (inOut) *inOut = 0;
    return S_OK;
}
static HRESULT WINAPI DevSetFormat(void*, const void*) { return S_OK; }
static HRESULT WINAPI DevUnused() { return S_OK; }

static void* g_devVtbl[32];                      // IDirectInputDevice8 has 32 slots, Poll is 25
static FakeDevice g_kbd, g_mouse;
static HRESULT WINAPI DICreateDevice(void*, REFGUID guid, void** out, IUnknown*) {
    FakeDevice* d = memcmp(&guid, &kSysKeyboard, sizeof(GUID)) == 0 ? &g_kbd : &g_mouse;
    d->vtbl = g_devVtbl;
    *out = d;
    return S_OK;
}
static void* g_diVtbl[16];

// The slot of this program's own import table for a user32 function: the hook replaces these two entries (ClipCursor, SetCursorPos).
static void** FindIat(const char* fn) {
    BYTE* base = (BYTE*)GetModuleHandleA(NULL);
    BYTE* nt = base + *(LONG*)(base + 0x3C);
    DWORD importRva = ((DWORD*)(nt + 24 + 112 + 8))[0];
    for (BYTE* d = base + importRva; ((DWORD*)d)[3]; d += 20) {
        if (_stricmp((const char*)(base + ((DWORD*)d)[3]), "user32.dll") != 0) continue;
        DWORD orig = ((DWORD*)d)[0], first = ((DWORD*)d)[4];
        for (int i = 0; i < 4096; i++) {
            ULONGLONG t = *(ULONGLONG*)(base + (orig ? orig : first) + i * 8);
            if (!t) break;
            if (t >> 63) continue;
            if (strcmp((const char*)(base + (DWORD)t + 2), fn) == 0) return (void**)(base + first + i * 8);
        }
    }
    return NULL;
}

typedef HRESULT(WINAPI* Fn0)(void*);
typedef HRESULT(WINAPI* FnState)(void*, DWORD, void*);
typedef HRESULT(WINAPI* FnData)(void*, DWORD, void*, DWORD*, DWORD);
typedef HRESULT(WINAPI* FnCoop)(void*, HWND, DWORD);
typedef HRESULT(WINAPI* FnCreate)(void*, REFGUID, void**, IUnknown*);

static void Describe(const char* what, FakeDevice* d, DWORD gameLevel) {
    void** vt = d->vtbl;
    FnCoop setcoop = (FnCoop)vt[13];
    setcoop(d, NULL, gameLevel);
    printf("%s_coop=0x%lx\n", what, d->coop);
    BYTE keys[256];
    memset(keys, 0x11, sizeof(keys));
    HRESULT hr = ((FnState)vt[9])(d, 256, keys);
    printf("%s_state hr=0x%08lx k01=0x%02x k1e=0x%02x k30=0x%02x\n", what, (unsigned long)hr, keys[1], keys[0x1E], keys[0x30]);
    DWORD cap = 8;
    BYTE recs[8 * 16];
    memset(recs, 0, sizeof(recs));
    hr = ((FnData)vt[10])(d, 16, recs, &cap, 0);
    printf("%s_data hr=0x%08lx n=%lu first_ofs=0x%lx\n", what, (unsigned long)hr, cap, cap ? ((DWORD*)recs)[0] : 0);
    printf("%s_acquire hr=0x%08lx\n", what, (unsigned long)((Fn0)vt[7])(d));
}

// The game's own per frame read, as in AOT3.exe (full game build of 7 Dec 2026):
//   mouse, rva 0xBB3C90: hr = Poll(); if ((unsigned)hr > 1) { Acquire(); return; }  GetDeviceState(0x14, ...)
//   keyboard, rva 0xBB4B10: hr = Poll(); if ((unsigned)hr > 1) { Acquire(); return; }  hr = GetDeviceData(0x18, ..., 0x3E, 0);
//                           if ((unsigned)hr > 1) { Acquire(); return; }
// What the game got over the frames is printed as one line per device.
struct LoopResult { HRESULT firstPoll; int reads; int injected; int real; LONG x0; BYTE b1; HRESULT lastAcquire; int acquires; };
static void GameFrames(FakeDevice* kbd, FakeDevice* mouse, int frames, BYTE injectKey, LoopResult* k, LoopResult* m) {
    for (int f = 0; f < frames; f++) {
        HRESULT hr = ((Fn0)mouse->vtbl[25])(mouse);
        if (f == 0) m->firstPoll = hr;
        if ((unsigned long)hr > 1) { m->lastAcquire = ((Fn0)mouse->vtbl[7])(mouse); m->acquires++; }
        else {
            BYTE st[0x14];
            memset(st, 0, sizeof(st));
            hr = ((FnState)mouse->vtbl[9])(mouse, 0x14, st);
            if (hr == S_OK) {
                if (m->reads == 0) { m->x0 = ((LONG*)st)[0]; m->b1 = st[12 + 1]; }
                m->reads++;
            }
        }
        hr = ((Fn0)kbd->vtbl[25])(kbd);
        if (f == 0) k->firstPoll = hr;
        if ((unsigned long)hr > 1) { k->lastAcquire = ((Fn0)kbd->vtbl[7])(kbd); k->acquires++; continue; }
        BYTE recs[0x3E * 0x18];
        DWORD n = 0x3E;
        hr = ((FnData)kbd->vtbl[10])(kbd, 0x18, recs, &n, 0);
        if ((unsigned long)hr > 1) { k->lastAcquire = ((Fn0)kbd->vtbl[7])(kbd); k->acquires++; continue; }
        k->reads++;
        for (DWORD i = 0; i < n; i++) {
            DWORD ofs = *(DWORD*)(recs + (size_t)i * 0x18), val = ((DWORD*)(recs + (size_t)i * 0x18))[1];
            if (ofs == injectKey && val == 0x80) k->injected++;
            if (ofs == 0x30) k->real++;
        }
    }
}
static void PrintLoop(const char* what, const LoopResult& k, const LoopResult& m) {
    printf("%s_kbd poll=0x%08lx reads=%d injected=%d real=%d acquires=%d acquire_hr=0x%08lx\n", what, (unsigned long)k.firstPoll, k.reads,
           k.injected, k.real, k.acquires, (unsigned long)k.lastAcquire);
    printf("%s_mouse poll=0x%08lx reads=%d x0=%ld b1=0x%02x acquires=%d acquire_hr=0x%08lx\n", what, (unsigned long)m.firstPoll, m.reads,
           m.x0, m.b1, m.acquires, (unsigned long)m.lastAcquire);
}

static int Game(const char* dll) {
    g_deviceFails = getenv("FAKE_FAIL") != NULL;
    bool wantFront = getenv("FAKE_FRONT") != NULL;
    bool wantSwitch = getenv("FAKE_SWITCH") != NULL;    // background frames, then the game comes to the front
    // never true: only makes the two functions show up in this program's import table (the program never moves or clips the cursor)
    if (getenv("AOT3_TEST_NEVER_SET")) { ClipCursor(NULL); SetCursorPos(0, 0); }
    bool wantClip = getenv("FAKE_CLIP") != NULL;     // background ClipCursor calls through the hook (never reach the real API)
    void** clipSlot = FindIat("ClipCursor");
    void** setSlot = FindIat("SetCursorPos");
    if (!clipSlot || !setSlot) { printf("import slots missing\n"); return 2; }
    void* clipBefore = *clipSlot;
    void* setBefore = *setSlot;
    HMODULE h = LoadLibraryA(dll);
    if (!h) { printf("load failed %lu\n", GetLastError()); return 2; }
    printf("clip_hooked=%d setpos_hooked=%d\n", *clipSlot != clipBefore ? 1 : 0, *setSlot != setBefore ? 1 : 0);
    typedef void(__cdecl* PFN_Created)(void*, const GUID*);
    PFN_Created created = (PFN_Created)GetProcAddress(h, "AOT3Plugin_DirectInputCreated");
    typedef int(__cdecl* PFN_Fg)();
    PFN_Fg fg = (PFN_Fg)GetProcAddress(h, "AOT3Hook_IsGameForeground");
    if (!created || !fg) { printf("exports missing\n"); return 2; }
    typedef void(__cdecl* PFN_SetFront)(int);
    PFN_SetFront setFront = (PFN_SetFront)GetProcAddress(h, "AOT3HookTest_SetFront");
    if ((wantFront || wantSwitch) && !setFront) { printf("front_unsupported=1\n"); return 3; }
    if (wantFront) { g_front = true; setFront(1); }
    printf("foreground=%d\n", fg());
    if (wantClip) {
        // Not in front: the hook swallows every ClipCursor call. This program never has a clip of its own and never clips the real
        // cursor, so the system clip must read the same before and after (it would change if the call went through).
        RECT before = {}, after = {}, game = { 200, 200, 400, 400 };
        GetClipCursor(&before);
        BOOL a = ClipCursor(&game), b = ClipCursor(NULL), c = ClipCursor(&game);
        GetClipCursor(&after);
        printf("clip_calls a=%d b=%d c=%d unchanged=%d\n", a ? 1 : 0, b ? 1 : 0, c ? 1 : 0, memcmp(&before, &after, sizeof(RECT)) == 0 ? 1 : 0);
    }
    for (int i = 0; i < 32; i++) g_devVtbl[i] = (void*)DevUnused;
    g_devVtbl[25] = (void*)DevPoll;
    g_devVtbl[7] = (void*)DevAcquire;
    g_devVtbl[9] = (void*)DevGetState;
    g_devVtbl[10] = (void*)DevGetData;
    g_devVtbl[11] = (void*)DevSetFormat;
    g_devVtbl[13] = (void*)DevSetCoop;
    for (int i = 0; i < 16; i++) g_diVtbl[i] = (void*)DevUnused;
    g_diVtbl[3] = (void*)DICreateDevice;
    FakeDI di = { g_diVtbl };
    GUID iid = {};
    created(&di, &iid);
    printf("create_wrapped=%d\n", g_diVtbl[3] != (void*)DICreateDevice ? 1 : 0);
    void* kbd = NULL;
    void* mouse = NULL;
    ((FnCreate)g_diVtbl[3])(&di, kSysKeyboard, &kbd, NULL);
    ((FnCreate)g_diVtbl[3])(&di, kSysMouse, &mouse, NULL);
    // the player's mod tools press a key through the inject block (Local\AOT3KeyInject), the real input is blanked
    HANDLE m = OpenFileMappingA(FILE_MAP_ALL_ACCESS, FALSE, "Local\\AOT3KeyInject");
    BYTE* inj = m ? (BYTE*)MapViewOfFile(m, FILE_MAP_ALL_ACCESS, 0, 0, 512) : NULL;
    if (inj) inj[0x1E] = 1;
    printf("inject_block=%d\n", inj ? 1 : 0);
    Describe("kbd", (FakeDevice*)kbd, 0x6);
    Describe("mouse", (FakeDevice*)mouse, 0x6);
    ((FnCoop)((FakeDevice*)kbd)->vtbl[13])(kbd, NULL, 0x16);
    printf("kbd_coop_nowinkey=0x%lx\n", ((FakeDevice*)kbd)->coop);
    ((FnCoop)((FakeDevice*)kbd)->vtbl[13])(kbd, NULL, 0x6);
    // a mod presses D (0x20) and moves the mouse 250 counts to the right, then the game runs three frames of its own read
    if (inj) {
        volatile LONG* mi = (volatile LONG*)(inj + 256);
        inj[0x20] = 1;
        mi[1] = 250;
        mi[0] = 1;
    }
    LoopResult k = {}, mo = {};
    GameFrames((FakeDevice*)kbd, (FakeDevice*)mouse, 3, 0x20, &k, &mo);
    PrintLoop("loop", k, mo);
    if (wantSwitch) {                                   // the player alt tabs back: from now on the game is in front
        g_front = true;
        setFront(1);
        LoopResult k2 = {}, m2 = {};
        GameFrames((FakeDevice*)kbd, (FakeDevice*)mouse, 3, 0x20, &k2, &m2);
        PrintLoop("front", k2, m2);
    }
    return 0;
}

// ---------------------------------------------------------------- two vtables (audit of 12 Dec 2026)
// dinput8.dll gives IDirectInput8A and IDirectInput8W objects vtables of their own with their own CreateDevice, and another mod's
// wrapper can give a device a vtable of its own. The hook must call the real function of the vtable the call came through. Each
// fake function prints a line when it is reached with an object that is not its own. A third mod that hooks a slot after us must
// not end in its hook and ours calling each other forever (the fake stops after 50 rounds and says so).
static FakeDI g_diA, g_diW;
static FakeDevice g_devA, g_devW;
static void* g_devVtA[32];
static void* g_devVtW[32];
static void* g_diVtA[16];
static void* g_diVtW[16];
static int g_wrongThis = 0, g_calledA = 0, g_calledW = 0, g_otherDepth = 0, g_otherLoop = 0;
static HRESULT WINAPI CreateA(void* self, REFGUID, void** out, IUnknown*) {
    if (self != &g_diA) { g_wrongThis++; printf("wrong_object CreateDevice of A got %p\n", self); }
    g_calledA++;
    g_devA.vtbl = g_devVtA;
    *out = &g_devA;
    return S_OK;
}
static HRESULT WINAPI CreateW(void* self, REFGUID, void** out, IUnknown*) {
    if (self != &g_diW) { g_wrongThis++; printf("wrong_object CreateDevice of W got %p\n", self); }
    g_calledW++;
    g_devW.vtbl = g_devVtW;
    *out = &g_devW;
    return S_OK;
}
static HRESULT WINAPI StateA(void* self, DWORD cb, void* data) {
    if (self != &g_devA) { g_wrongThis++; printf("wrong_object GetDeviceState of A got %p\n", self); }
    memset(data, 0, cb);
    return S_OK;
}
static HRESULT WINAPI StateW(void* self, DWORD cb, void* data) {
    if (self != &g_devW) { g_wrongThis++; printf("wrong_object GetDeviceState of W got %p\n", self); }
    memset(data, 0, cb);
    return S_OK;
}
static FnState g_otherNext = NULL;
static HRESULT WINAPI OtherModState(void* self, DWORD cb, void* data) {   // another mod's vtable hook over ours
    if (++g_otherDepth > 50) { g_otherLoop = 1; g_otherDepth--; return E_FAIL; }
    HRESULT hr = g_otherNext(self, cb, data);
    g_otherDepth--;
    return hr;
}

static int Vtables(const char* dll) {
    HMODULE h = LoadLibraryA(dll);
    if (!h) { printf("load failed %lu\n", GetLastError()); return 2; }
    typedef void(__cdecl* PFN_Created)(void*, const GUID*);
    PFN_Created created = (PFN_Created)GetProcAddress(h, "AOT3Plugin_DirectInputCreated");
    if (!created) { printf("exports missing\n"); return 2; }
    for (int i = 0; i < 32; i++) g_devVtA[i] = g_devVtW[i] = (void*)DevUnused;
    g_devVtA[9] = (void*)StateA;
    g_devVtW[9] = (void*)StateW;
    g_devVtA[13] = g_devVtW[13] = (void*)DevSetCoop;
    g_devVtA[7] = g_devVtW[7] = (void*)DevAcquire;
    g_devVtA[25] = g_devVtW[25] = (void*)DevPoll;
    g_devVtA[10] = g_devVtW[10] = (void*)DevGetData;
    for (int i = 0; i < 16; i++) g_diVtA[i] = g_diVtW[i] = (void*)DevUnused;
    g_diVtA[3] = (void*)CreateA;
    g_diVtW[3] = (void*)CreateW;
    g_diA.vtbl = g_diVtA;
    g_diW.vtbl = g_diVtW;
    GUID iid = {};
    created(&g_diA, &iid);          // the game's object
    created(&g_diW, &iid);          // another mod asks DirectInput for the other kind later
    void* kbdA = NULL;
    void* kbdW = NULL;
    ((FnCreate)g_diVtA[3])(&g_diA, kSysKeyboard, &kbdA, NULL);
    ((FnCreate)g_diVtW[3])(&g_diW, kSysKeyboard, &kbdW, NULL);
    printf("create_a=%d create_w=%d\n", g_calledA, g_calledW);
    BYTE keys[256];
    if (kbdA) ((FnState)g_devVtA[9])(kbdA, 256, keys);
    if (kbdW) ((FnState)g_devVtW[9])(kbdW, 256, keys);
    // another mod hooks GetDeviceState of vtable A over ours, then the game makes its keyboard again
    g_otherNext = (FnState)g_devVtA[9];
    DWORD old = 0;
    VirtualProtect(&g_devVtA[9], sizeof(void*), PAGE_READWRITE, &old);
    g_devVtA[9] = (void*)OtherModState;
    ((FnCreate)g_diVtA[3])(&g_diA, kSysKeyboard, &kbdA, NULL);
    HRESULT hr = ((FnState)g_devVtA[9])(kbdA, 256, keys);
    printf("other_mod_hr=0x%08lx loop=%d\n", (unsigned long)hr, g_otherLoop);
    printf("wrong_object=%d\n", g_wrongThis);
    return 0;
}

int main(int argc, char** argv) {
    if (argc == 2 && strcmp(argv[1], "--rules") == 0) return Rules();
    if (argc == 3 && strcmp(argv[1], "--vtables") == 0) return Vtables(argv[2]);
    if (argc == 2) return Game(argv[1]);
    printf("usage: test_input --rules | test_input <aot3_hook.dll>\n");
    return 2;
}
