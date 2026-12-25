// AOT3 Hook v29, the aot3_hook.dll plugin of AOT3 Mod Loader (plugins\aot3_hook.dll). Up to v27 it was the dinput8.dll itself.
// It keeps the game running in the background, wraps the keyboard and mouse for injected keys and the key block, and exports
// a small API. The notes that follow are the v18 history.
// Goal: the demo keeps running and accepts posted key messages while it is NOT
// the foreground window (on the invisible screen), and it never holds the
// player's mouse.
//
// Kept from v9 (the only version that stopped the pause): byte patches (five then, four now),
// each applied only when the original bytes match this demo build.
// New in v18: the exe imports SetCursorPos and ClipCursor from user32. v9 kept
// the game's internal active flag on, so the game kept re-centring and
// clipping the cursor while in the background, which held the player's mouse.
// v18 hooks both imports: while no window of this process is in front they do
// nothing. ClipCursor calls are swallowed, except that the game's own leftover clip (the exact rect it set in front) is freed once
// (since the 13 Dec 2026 fix, it used to turn every call into ClipCursor(NULL) and so freed other apps' clips).
// Dropped from v10 to v17: pad pipe, XInput, DirectInput wrapping, GetProcAddress.
// Since the 12 Dec 2026 fix: the game's own cursor clip (the clip gate byte patch is gone, so the mouse stays in the game window
// in front again) and the game's own cooperative level (inputrules.h) are left alone. Only the import hooks below act, and only
// while no window of the game is in front.
#define WIN32_LEAN_AND_MEAN
#define _CRT_SECURE_NO_WARNINGS
#include <windows.h>
#include <unknwn.h>
#include <stdio.h>
#include <string.h>
#include "gameexe.h"
#include "gamefront.h"
#include "keyblock.h"
#include "hook_sites.h"
#include "bytepatch.h"

#define AOT3HOOK_VERSION 29      // AOT3Hook_Version(), the status file and the first log line
#include "find_table.h"
#include "foundsites.h"
#include "inputrules.h"

// The exe folder with a trailing backslash, set first in DllMain. Wide, like every path of the hook: with the ANSI calls a game
// folder with a character outside the Windows code page (a Cyrillic folder name on an English Windows) got no log, no status file
// and no aot3hook.ini settings.
static wchar_t g_gameDir[MAX_PATH] = { 0 };
static int IniInt(const wchar_t* key, int def);

static void LogLine(const char* text) {
    if (!g_gameDir[0]) return;
    wchar_t path[MAX_PATH + 32];
    swprintf_s(path, L"%lsaot_bg_mod.log", g_gameDir);
    FILE* f = _wfopen(path, L"a");
    if (!f) return;
    SYSTEMTIME st;
    GetLocalTime(&st);
    fprintf(f, "%02d:%02d:%02d.%03d %s\n", st.wHour, st.wMinute, st.wSecond, st.wMilliseconds, text);
    fclose(f);
}

static bool GameIsForeground();

// ---------------- keyboard injection (v19) ----------------
// Shared memory "Local\AOT3KeyInject": 256 bytes, one per DirectInput scan code,
// nonzero = held. Written by prototype\inject_key.py.
// IDirectInput8 vtable: 3 CreateDevice (v16 wrongly used 4, which is EnumDevices).
// IDirectInputDevice8 vtable: 7 Acquire, 9 GetDeviceState, 10 GetDeviceData, 11 SetDataFormat, 13 SetCooperativeLevel, 25 Poll.
static volatile BYTE* g_inject = NULL;
static void* volatile g_kbd[4] = { 0 };
static BYTE g_lastSent[256];
static DWORD g_seq = 1;

static const GUID kSysKeyboard = { 0x6F1D2B61, 0xD5A0, 0x11CF, { 0xBF, 0xC7, 0x44, 0x45, 0x53, 0x54, 0x00, 0x00 } };
static const GUID kSysMouse = { 0x6F1D2B60, 0xD5A0, 0x11CF, { 0xBF, 0xC7, 0x44, 0x45, 0x53, 0x54, 0x00, 0x00 } };

// ---------------- mouse injection (v20) ----------------
// Block bytes 256..: LONG seq, LONG dx, LONG dy, LONG dz, BYTE buttons[8].
// dx/dy/dz are applied once each time seq changes; buttons are held while nonzero.
#define INJ_SIZE 512
struct MouseInj { volatile LONG seq, dx, dy, dz; volatile BYTE buttons[8]; };
static void* volatile g_mouse[4] = { 0 };
static LONG g_mouseSeqState = 0, g_mouseSeqBuf = 0;
static BYTE g_mouseBtnSent[8];
static MouseInj* MInj() { return g_inject ? (MouseInj*)(g_inject + 256) : NULL; }
static bool IsMouse(void* dev) {
    for (int i = 0; i < 4; i++) if (g_mouse[i] == dev) return true;
    return false;
}
// The game destroys and recreates its keyboard and mouse on screen changes, and the heap
// reuses addresses: a new keyboard can land where an old mouse was. v21 lists filled up with
// stale pointers and keys went down the mouse path. Each Add now evicts the pointer from the
// other list and replaces the oldest slot when full.
static int g_mouseNext = 0, g_kbdNext = 0;
static void AddMouse(void* dev) {
    for (int i = 0; i < 4; i++) if (g_kbd[i] == dev) g_kbd[i] = NULL;
    for (int i = 0; i < 4; i++) if (g_mouse[i] == dev) return;
    for (int i = 0; i < 4; i++) if (!g_mouse[i]) { g_mouse[i] = dev; return; }
    g_mouse[g_mouseNext] = dev; g_mouseNext = (g_mouseNext + 1) % 4;
}

static bool IsKbd(void* dev) {
    for (int i = 0; i < 4; i++) if (g_kbd[i] == dev) return true;
    return false;
}
static void AddKbd(void* dev) {
    for (int i = 0; i < 4; i++) if (g_mouse[i] == dev) g_mouse[i] = NULL;
    for (int i = 0; i < 4; i++) if (g_kbd[i] == dev) return;
    for (int i = 0; i < 4; i++) if (!g_kbd[i]) { g_kbd[i] = dev; return; }
    g_kbd[g_kbdNext] = dev; g_kbdNext = (g_kbdNext + 1) % 4;
}

typedef HRESULT(WINAPI* PFN_CreateDevice)(void*, REFGUID, void**, IUnknown*);
typedef HRESULT(WINAPI* PFN_GetDeviceState)(void*, DWORD, void*);
typedef HRESULT(WINAPI* PFN_GetDeviceData)(void*, DWORD, void*, DWORD*, DWORD);
typedef HRESULT(WINAPI* PFN_SetCoop)(void*, HWND, DWORD);
// v21 diagnostics: how the game reads the mouse (data format, poll sizes, real button events).
typedef HRESULT(WINAPI* PFN_SetDataFormat)(void*, const void*);
static LONG g_mStateCalls = 0, g_mDataCalls = 0;
// aot3hook.ini [hook] input_background=1: the old behaviour (every keyboard and mouse forced to nonexclusive background, every
// failure hidden). Default 0: the game's own cooperative level, see inputrules.h.
static volatile LONG g_forceBackground = 0;
typedef HRESULT(WINAPI* PFN_Acquire)(void*);   // also Poll (slot 25), same signature

// The real function behind every slot we patched, kept per vtable. Up to v28 there was one "real" pointer per slot for all
// vtables. But IDirectInput8A and IDirectInput8W have vtables of their own with their own CreateDevice (dinput8.dll of Windows 11),
// and another mod's wrapper can give a device a vtable of its own: the second vtable overwrote the pointer and a call through the
// first one then ran the other vtable's function on the wrong object (a crash). And a slot that another mod hooked after us was
// taken as the "real" function the next time the game made a device, so its hook and ours called each other without end.
// Now each vtable keeps its own real functions, and a slot once patched keeps the real function it had then.
#define VT_MAX 16
#define VT_SLOTS 32
struct VtReal { void** vt; void* real[VT_SLOTS]; };
static VtReal g_vtReal[VT_MAX];
static volatile LONG g_vtCount = 0;          // entries below it are complete (written before the count moves)
static SRWLOCK g_vtLock = SRWLOCK_INIT;

static VtReal* VtFind(void** vt) {
    LONG n = g_vtCount;
    for (LONG i = 0; i < n && i < VT_MAX; i++) if (g_vtReal[i].vt == vt) return &g_vtReal[i];
    return NULL;
}

// The real function of `slot` for the vtable of obj. An object whose vtable we never patched (a wrapper that copied our hook into
// a vtable of its own) gets the first real function known for that slot, as before.
static void* RealFn(void* obj, int slot) {
    VtReal* r = obj ? VtFind(*(void***)obj) : NULL;
    if (r && r->real[slot]) return r->real[slot];
    LONG n = g_vtCount;
    for (LONG i = 0; i < n && i < VT_MAX; i++) if (g_vtReal[i].real[slot]) return g_vtReal[i].real[slot];
    return NULL;
}

static void PatchSlot(void** vtbl, int slot, void* hook) {
    if (!vtbl || slot < 0 || slot >= VT_SLOTS) return;
    AcquireSRWLockExclusive(&g_vtLock);
    VtReal* r = VtFind(vtbl);
    if (!r && g_vtCount < VT_MAX) {
        r = &g_vtReal[g_vtCount];
        memset(r, 0, sizeof(*r));
        r->vt = vtbl;
        InterlockedIncrement(&g_vtCount);
    }
    if (!r) {
        static volatile LONG full = 0;
        if (InterlockedExchange(&full, 1) == 0) LogLine("more DirectInput vtables than the hook keeps, the rest are left alone");
    } else if (!r->real[slot] && vtbl[slot] != hook) {
        DWORD oldProtect = 0, dummy = 0;
        if (VirtualProtect(&vtbl[slot], sizeof(void*), PAGE_READWRITE, &oldProtect)) {
            r->real[slot] = vtbl[slot];          // set before the slot points at the hook
            InterlockedExchangePointer(&vtbl[slot], hook);
            VirtualProtect(&vtbl[slot], sizeof(void*), oldProtect, &dummy);
        }
    }
    ReleaseSRWLockExclusive(&g_vtLock);
}

static HRESULT WINAPI HookSetCoop(void* dev, HWND hwnd, DWORD flags) {
    if (IsKbd(dev) || IsMouse(dev)) {
        DWORD level = InputCoopLevel(flags, g_forceBackground != 0);
        char m[128];
        if (level != flags) sprintf_s(m, "%s SetCooperativeLevel 0x%lx forced to 0x%lx (input_background=1)", IsKbd(dev) ? "keyboard" : "mouse", flags, level);
        else sprintf_s(m, "%s SetCooperativeLevel 0x%lx left as the game set it", IsKbd(dev) ? "keyboard" : "mouse", flags);
        LogLine(m);
        flags = level;
    }
    return ((PFN_SetCoop)RealFn(dev, 13))(dev, hwnd, flags);
}

// Acquire (slot 7). A foreground level device cannot be acquired while the game is in the background, and the game is kept running
// there. Without this the game would be told every frame that its input is gone. In front the real answer always stands.
static HRESULT WINAPI HookAcquire(void* dev) {
    HRESULT hr = ((PFN_Acquire)RealFn(dev, 7))(dev);
    if ((IsKbd(dev) || IsMouse(dev)) && AcquireAnswerOk(FAILED(hr), GameIsForeground(), g_forceBackground != 0)) {
        static volatile LONG logged = 0;
        if (InterlockedIncrement(&logged) == 1) { char m[96]; sprintf_s(m, "Acquire failed with 0x%lx while the game is in the background, answered ok", (DWORD)hr); LogLine(m); }
        return S_OK;
    }
    return hr;
}

// Poll (slot 25). The game calls Poll first every frame and skips the read when it fails (rules and the game's code in
// inputrules.h, PollAnswerOk). While the game is not in front its foreground level devices are not acquired, so the answer is
// DI_NOEFFECT then and the game goes on to GetDeviceState and GetDeviceData, which hand it the injected input. In front the real
// answer always stands, so the game gets its devices back exactly as without the mod.
static HRESULT WINAPI HookPoll(void* dev) {
    HRESULT hr = ((PFN_Acquire)RealFn(dev, 25))(dev);
    if ((IsKbd(dev) || IsMouse(dev)) && PollAnswerOk(FAILED(hr), GameIsForeground(), g_forceBackground != 0)) {
        static volatile LONG logged = 0;
        if (InterlockedIncrement(&logged) == 1) { char m[96]; sprintf_s(m, "Poll failed with 0x%lx while the game is in the background, answered ok", (DWORD)hr); LogLine(m); }
        return POLL_ANSWER_OK;
    }
    return hr;
}

static HRESULT WINAPI HookSetDataFormat(void* dev, const void* fmt) {
    if (fmt) {
        const BYTE* f = (const BYTE*)fmt;
        DWORD dataSize = *(const DWORD*)(f + 12), num = *(const DWORD*)(f + 16);
        const BYTE* objs = *(const BYTE* const*)(f + 24);
        if (dataSize == 256) AddKbd(dev);                         // the data format is the ground truth
        else if (dataSize == 16 || dataSize == 20) AddMouse(dev);  // for which device this is
        char m[160]; sprintf_s(m, "%s SetDataFormat dataSize %lu objs %lu", IsKbd(dev) ? "keyboard" : (IsMouse(dev) ? "mouse" : "other"), dataSize, num); LogLine(m);
        if (IsMouse(dev) && objs) for (DWORD i = 0; i < num && i < 16; i++) {
            const BYTE* o = objs + (size_t)i * 24;
            sprintf_s(m, "  obj %lu ofs %lu type 0x%lx flags 0x%lx", i, *(const DWORD*)(o + 8), *(const DWORD*)(o + 12), *(const DWORD*)(o + 16)); LogLine(m);
        }
    }
    return ((PFN_SetDataFormat)RealFn(dev, 11))(dev, fmt);
}

// ---------------- blocked keys (v25) ----------------
// Mapping "Local\AOT3Hook_KeyBlock", layout and rules in keyblock.h. Applied to REAL keyboard data only: the keys of the
// inject block are added after the filter, so they are never blocked.
static KeyBlock* g_kb = NULL;
static BYTE g_latchState[256];
static BYTE g_latchData[256];
static volatile LONG g_kbWasActive = 0;

static void KbNote(bool active) {
    LONG now = active ? 1 : 0;
    if (InterlockedExchange(&g_kbWasActive, now) == now) return;
    if (!active) { LogLine("key block off"); return; }
    char m[160];
    int n = 0, first[8], shown = 0;
    for (int i = 0; i < 256; i++) if (g_kb->mask[i]) { n++; if (shown < 8) first[shown++] = i; }
    int len = sprintf_s(m, "key block on, %d keys:", n);
    for (int i = 0; i < shown && len > 0 && len < 140; i++) len += sprintf_s(m + len, sizeof(m) - len, " 0x%02x", first[i]);
    LogLine(m);
}

static HRESULT WINAPI HookGetDeviceState(void* dev, DWORD cb, void* data) {
    HRESULT hr = ((PFN_GetDeviceState)RealFn(dev, 9))(dev, cb, data);
    if (IsMouse(dev)) {
        LONG n = InterlockedIncrement(&g_mStateCalls);
        if (n == 1 || n % 3000 == 0) { char m[96]; sprintf_s(m, "mouse GetDeviceState call %ld cb %lu hr 0x%lx", n, cb, (DWORD)hr); LogLine(m); }
    }
    if (IsMouse(dev) && data && cb >= 16) {
        LONG* axes = (LONG*)data;
        BYTE* btn = (BYTE*)data + 12;
        DWORD nb = cb - 12 > 8 ? 8 : cb - 12;
        bool front = GameIsForeground();
        if (PassFailureOn(FAILED(hr), front, g_forceBackground != 0)) return hr;      // in front: the game sees the real failure
        if (BlankRealData(FAILED(hr), front, g_forceBackground != 0)) { memset(data, 0, cb); hr = S_OK; }
        MouseInj* mi = MInj();
        if (mi) {
            LONG seq = mi->seq;
            if (seq != g_mouseSeqState) { axes[0] += mi->dx; axes[1] += mi->dy; axes[2] += mi->dz; g_mouseSeqState = seq; }
            for (DWORD i = 0; i < nb; i++) if (mi->buttons[i]) btn[i] = 0x80;
        }
        return hr;
    }
    if (!IsKbd(dev) || !data || cb < 256) return hr;
    BYTE* keys = (BYTE*)data;
    bool kfront = GameIsForeground();
    if (PassFailureOn(FAILED(hr), kfront, g_forceBackground != 0)) return hr;
    if (BlankRealData(FAILED(hr), kfront, g_forceBackground != 0)) { memset(keys, 0, cb); hr = S_OK; }
    if (g_kb) {
        LONGLONG now = KbNowMs();
        KbNote(KbActive(g_kb, now));
        KbFilterState(g_kb, now, keys, g_latchState);
    }
    if (g_inject) for (int i = 0; i < 256; i++) if (g_inject[i]) keys[i] = 0x80;
    return hr;
}

static HRESULT WINAPI HookGetDeviceData(void* dev, DWORD cbObj, void* rgdod, DWORD* inOut, DWORD flags) {
    if (IsMouse(dev)) {
        DWORD mcap = inOut ? *inOut : 0;
        HRESULT mhr = ((PFN_GetDeviceData)RealFn(dev, 10))(dev, cbObj, rgdod, inOut, flags);
        DWORD mgot = (SUCCEEDED(mhr) && inOut) ? *inOut : 0;
        {
            LONG n = InterlockedIncrement(&g_mDataCalls);
            if (n == 1 || n % 3000 == 0) { char m[128]; sprintf_s(m, "mouse GetDeviceData call %ld cbObj %lu cap %lu flags 0x%lx hr 0x%lx", n, cbObj, mcap, flags, (DWORD)mhr); LogLine(m); }
            for (DWORD k = 0; rgdod && k < mgot && cbObj >= 16; k++) {
                DWORD ofs = *(DWORD*)((BYTE*)rgdod + (size_t)k * cbObj);
                if (ofs >= 12) { char m[96]; sprintf_s(m, "real mouse event ofs %lu data 0x%lx", ofs, ((DWORD*)((BYTE*)rgdod + (size_t)k * cbObj))[1]); LogLine(m); }
            }
        }
        bool mfront = GameIsForeground();
        if (PassFailureOn(FAILED(mhr), mfront, g_forceBackground != 0)) return mhr;
        if (BlankRealData(FAILED(mhr), mfront, g_forceBackground != 0)) { mgot = 0; mhr = S_OK; }
        bool mpeek = (flags & 1) != 0;
        MouseInj* mi = MInj();
        if (mi && rgdod && cbObj >= 16) {
            auto add = [&](DWORD ofs, DWORD val) {
                if (mgot >= mcap) return;
                BYTE* rec = (BYTE*)rgdod + (size_t)mgot * cbObj;
                memset(rec, 0, cbObj);
                ((DWORD*)rec)[0] = ofs; ((DWORD*)rec)[1] = val; ((DWORD*)rec)[2] = GetTickCount(); ((DWORD*)rec)[3] = g_seq++;
                mgot++;
            };
            LONG seq = mi->seq;
            if (seq != g_mouseSeqBuf) {
                if (mi->dx) add(0, (DWORD)mi->dx);
                if (mi->dy) add(4, (DWORD)mi->dy);
                if (mi->dz) add(8, (DWORD)mi->dz);
                if (!mpeek) g_mouseSeqBuf = seq;
            }
            for (int i = 0; i < 8; i++) {
                BYTE want = mi->buttons[i] ? 0x80 : 0;
                if (want == g_mouseBtnSent[i]) continue;
                add(12 + i, want);
                if (!mpeek) g_mouseBtnSent[i] = want;
            }
        }
        if (inOut) *inOut = mgot;
        return mhr;
    }
    if (!IsKbd(dev)) return ((PFN_GetDeviceData)RealFn(dev, 10))(dev, cbObj, rgdod, inOut, flags);
    DWORD cap = inOut ? *inOut : 0;
    HRESULT hr = ((PFN_GetDeviceData)RealFn(dev, 10))(dev, cbObj, rgdod, inOut, flags);
    DWORD got = (SUCCEEDED(hr) && inOut) ? *inOut : 0;
    bool dfront = GameIsForeground();
    if (PassFailureOn(FAILED(hr), dfront, g_forceBackground != 0)) return hr;
    if (BlankRealData(FAILED(hr), dfront, g_forceBackground != 0)) { got = 0; hr = S_OK; }
    bool peek = (flags & 1) != 0;  // DIGDD_PEEK
    if (g_kb) {
        LONGLONG now = KbNowMs();
        KbNote(KbActive(g_kb, now));
        if (got > 0 && rgdod && cbObj >= 8) got = KbFilterEvents(g_kb, now, (BYTE*)rgdod, cbObj, got, g_latchData, peek);
    }
    if (g_inject && rgdod && cbObj >= 16) {
        for (int sc = 0; sc < 256 && got < cap; sc++) {
            BYTE want = g_inject[sc] ? 0x80 : 0;
            if (want == g_lastSent[sc]) continue;
            BYTE* rec = (BYTE*)rgdod + (size_t)got * cbObj;
            memset(rec, 0, cbObj);
            ((DWORD*)rec)[0] = (DWORD)sc;
            ((DWORD*)rec)[1] = want;
            ((DWORD*)rec)[2] = GetTickCount();
            ((DWORD*)rec)[3] = g_seq++;
            if (!peek) g_lastSent[sc] = want;
            got++;
        }
    }
    if (inOut) *inOut = got;
    return hr;
}

static HRESULT WINAPI HookCreateDevice(void* di, REFGUID guid, void** out, IUnknown* outer) {
    HRESULT hr = ((PFN_CreateDevice)RealFn(di, 3))(di, guid, out, outer);
    if (SUCCEEDED(hr) && out && *out && memcmp(&guid, &kSysKeyboard, sizeof(GUID)) == 0) {
        AddKbd(*out);
        void** vt = *(void***)(*out);
        PatchSlot(vt, 9, (void*)HookGetDeviceState);
        PatchSlot(vt, 10, (void*)HookGetDeviceData);
        PatchSlot(vt, 13, (void*)HookSetCoop);
        PatchSlot(vt, 7, (void*)HookAcquire);
        PatchSlot(vt, 25, (void*)HookPoll);
        char m[96]; sprintf_s(m, "keyboard device %p hooked", *out); LogLine(m);
    } else if (SUCCEEDED(hr) && out && *out && memcmp(&guid, &kSysMouse, sizeof(GUID)) == 0) {
        AddMouse(*out);
        void** vt = *(void***)(*out);
        PatchSlot(vt, 9, (void*)HookGetDeviceState);
        PatchSlot(vt, 10, (void*)HookGetDeviceData);
        PatchSlot(vt, 13, (void*)HookSetCoop);
        PatchSlot(vt, 7, (void*)HookAcquire);
        PatchSlot(vt, 25, (void*)HookPoll);
        PatchSlot(vt, 11, (void*)HookSetDataFormat);
        char m[96]; sprintf_s(m, "mouse device %p hooked", *out); LogLine(m);
    } else if (SUCCEEDED(hr)) {
        LogLine("CreateDevice other device (left alone)");
    }
    return hr;
}

static void OpenInjectBlock() {
    HANDLE h = CreateFileMappingA(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, INJ_SIZE, "Local\\AOT3KeyInject");
    if (!h) { LogLine("inject block create failed"); return; }
    g_inject = (volatile BYTE*)MapViewOfFile(h, FILE_MAP_ALL_ACCESS, 0, 0, INJ_SIZE);
    LogLine(g_inject ? "inject block ready" : "inject block map failed");
}

static void OpenKeyBlock() {
    HANDLE h = CreateFileMappingA(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, KB_SIZE, KB_NAME);
    if (!h) { LogLine("key block create failed"); return; }
    g_kb = (KeyBlock*)MapViewOfFile(h, FILE_MAP_ALL_ACCESS, 0, 0, KB_SIZE);
    if (g_kb && g_kb->layout == 0) g_kb->layout = KB_LAYOUT;
    LogLine(g_kb ? "key block ready" : "key block map failed");
}

// ---------------- DirectInput from AOT3 Mod Loader (v28) ----------------
// The loader is the dinput8.dll now. It hands every IDirectInput8 the game creates to plugins that export this, also the ones
// created before a plugin loaded. Slot 3 (CreateDevice) is wrapped as before, so the keyboard and mouse get our filters.
extern "C" __declspec(dllexport) void __cdecl AOT3Plugin_DirectInputCreated(void* directInput8, const GUID* riid) {
    (void)riid;
    if (!directInput8) return;
    void** vt = *(void***)directInput8;
    PatchSlot(vt, 3, (void*)HookCreateDevice);
    static volatile LONG logged = 0;
    if (InterlockedExchange(&logged, 1) == 0) { char m[96]; sprintf_s(m, "DirectInput object %p from the loader, CreateDevice wrapped", directInput8); LogLine(m); }
}

// Exported so AOT3 Mod Loader loads this plugin inside its DllMain, before the game runs: the four byte patches and the cursor
// import hooks must be in place before the game's code does.
extern "C" __declspec(dllexport) int __cdecl AOT3Plugin_EarlyLoad() { return 1; }

// ---------------- cursor hooks ----------------
typedef BOOL(WINAPI* PFN_SetCursorPos)(int, int);
typedef BOOL(WINAPI* PFN_ClipCursor)(const RECT*);
static PFN_SetCursorPos g_realSetCursorPos = NULL;
static PFN_ClipCursor g_realClipCursor = NULL;
static volatile LONG g_blockedSet = 0;
static volatile LONG g_blockedClip = 0;

static BOOL WINAPI HookSetCursorPos(int x, int y) {
    if (!GameIsForeground()) {
        LONG c = InterlockedIncrement(&g_blockedSet);
        if (c == 1 || c % 1000 == 0) { char m[96]; sprintf_s(m, "blocked SetCursorPos total %ld", c); LogLine(m); }
        return TRUE;
    }
    return g_realSetCursorPos(x, y);
}

// The rect the game itself set while it was in front, as the system reports it right after (GetClipCursor). Only used to free the
// game's own leftover clip when it goes to the background. One lock covers the stored rect and the decision, the game's render
// thread and a window thread may both call ClipCursor.
static SRWLOCK g_clipLock = SRWLOCK_INIT;
static bool g_haveGameClip = false;
static ClipBox g_gameClip = { 0, 0, 0, 0 };

static BOOL WINAPI HookClipCursor(const RECT* rc) {
    if (GameIsForeground()) {
        // In front: exactly the game's own call. Only remember what the game clipped to (or that it released).
        BOOL ok = g_realClipCursor(rc);
        if (ok) {
            AcquireSRWLockExclusive(&g_clipLock);
            if (!rc) g_haveGameClip = false;
            else {
                RECT now;
                if (GetClipCursor(&now)) { g_gameClip.left = now.left; g_gameClip.top = now.top; g_gameClip.right = now.right; g_gameClip.bottom = now.bottom; }
                else { g_gameClip.left = rc->left; g_gameClip.top = rc->top; g_gameClip.right = rc->right; g_gameClip.bottom = rc->bottom; }
                g_haveGameClip = true;
            }
            ReleaseSRWLockExclusive(&g_clipLock);
        }
        return ok;
    }
    // Not in front: the game never sets or frees a clip that is not its own. Its own leftover clip is freed once, any other clip
    // (another app's) is never touched. The caller is told TRUE either way.
    LONG c = InterlockedIncrement(&g_blockedClip);
    if (c == 1 || c % 1000 == 0) { char m[96]; sprintf_s(m, "blocked ClipCursor total %ld", c); LogLine(m); }
    bool freed = false;
    AcquireSRWLockExclusive(&g_clipLock);
    if (g_haveGameClip) {
        RECT now;
        bool have = GetClipCursor(&now) != 0;
        ClipBox cur = { now.left, now.top, now.right, now.bottom };
        if (ClipIsGameLeftover(true, g_gameClip, have, cur)) { g_realClipCursor(NULL); freed = true; }
        g_haveGameClip = false;                // freed, or someone else owns the clip now: either way it is no longer the game's
    }
    ReleaseSRWLockExclusive(&g_clipLock);
    if (freed) LogLine("freed the game's own leftover cursor clip");
    return TRUE;
}

static int PatchCursorImports() {
    BYTE* base = (BYTE*)GetModuleHandleA(NULL);
    if (!base) return 0;
    BYTE* nt = base + *(LONG*)(base + 0x3C);
    BYTE* opt = nt + 24;
    if (*(WORD*)opt != 0x20B) { LogLine("main exe is not PE32 plus"); return 0; }
    DWORD importRva = ((DWORD*)(opt + 112 + 8))[0];
    if (!importRva) return 0;
    int patched = 0;
    BYTE* desc = base + importRva;
    for (int d = 0; d < 256; d++) {
        DWORD origThunkRva = *(DWORD*)(desc + d * 20 + 0);
        DWORD nameRva = *(DWORD*)(desc + d * 20 + 12);
        DWORD firstThunkRva = *(DWORD*)(desc + d * 20 + 16);
        if (!origThunkRva && !nameRva && !firstThunkRva) break;
        if (!nameRva || !firstThunkRva) continue;
        if (_stricmp((const char*)(base + nameRva), "user32.dll") != 0) continue;
        DWORD thunkRva = origThunkRva ? origThunkRva : firstThunkRva;
        for (int i = 0; i < 4096; i++) {
            ULONGLONG thunk = *(ULONGLONG*)(base + thunkRva + i * 8);
            if (thunk == 0) break;
            if (thunk & 0x8000000000000000ULL) continue;
            const char* fname = (const char*)(base + (DWORD)thunk + 2);
            void* hookFn = NULL;
            void** slot = NULL;
            if (strcmp(fname, "SetCursorPos") == 0) { hookFn = (void*)HookSetCursorPos; slot = (void**)&g_realSetCursorPos; }
            else if (strcmp(fname, "ClipCursor") == 0) { hookFn = (void*)HookClipCursor; slot = (void**)&g_realClipCursor; }
            else continue;
            ULONGLONG* iat = (ULONGLONG*)(base + firstThunkRva + i * 8);
            if (*iat == (ULONGLONG)hookFn) continue;
            *slot = (void*)(*iat);
            DWORD oldProtect = 0, dummy = 0;
            if (!VirtualProtect(iat, 8, PAGE_READWRITE, &oldProtect)) continue;
            *iat = (ULONGLONG)hookFn;
            VirtualProtect(iat, 8, oldProtect, &dummy);
            patched++;
            char m[160];
            sprintf_s(m, "hooked import %s real %p", fname, *slot);
            LogLine(m);
        }
    }
    return patched;
}

// ---------------- background byte patches (four since the 12 Dec 2026 cursor fix) ----------------
// Each patch has a patch spot signature (hook_sites.h, rules in siteguard.h): 32 bytes around the patch, taken from the stock exe,
// with the bytes the patch changes masked out. The old rule (only the 1 or 2 bytes themselves) accepted any build that happened to
// carry the same bytes there. Now a patch is applied only when (1) the game build is the one the table was made for (PE time stamp,
// entry point, sections) or, after a game update, the search (sitefind.h) found the place again beyond doubt, (2) the signature around it matches the running process (so a
// mod that rewrote that code, Infinite ODM Gas or the ultrawide patch for example, switches off only the patch that sits in it),
// and (3) the changed bytes are the original ones (or already our values). A skipped patch is logged with the site's name.
static int g_patchApplied = 0, g_patchSkipped = 0;
static char g_patchState[8][40];                  // per patch for the status file: applied, already, site, bytes, memory
static char g_patchWhy[8][120];
static char g_buildWhy[160] = "";
static int g_buildOk = -1;
// Another game build than the one the table was made for: the places the search found in it (foundsites.h).
static FoundBuild g_found;
static SiteDef g_foundSites[kSiteCount];
static bool g_lateSearch = false;                 // something was not found before the game ran, look again from the loader's worker

static int SiteIndexByName(const char* name) {
    for (int i = 0; i < kSiteCount; i++) if (strcmp(kSites[i].name, name) == 0) return i;
    return -1;
}

// Where patch i is in the running game: the fixed address of the known build, or the found one (0 when it was not found).
static uint32_t PatchRva(int i) {
    if (g_buildOk == 1) return kPatches[i].rva;
    int si = SiteIndexByName(kPatches[i].site);
    if (!g_found.have || si < 0 || !g_foundSites[si].rva || !kSites[si].mask) return 0;
    int k = 0;
    while (k < kSites[si].len && kSites[si].mask[k]) k++;      // the bytes left out of the window are the patch
    return k < kSites[si].len ? g_foundSites[si].rva + k : 0;
}

static void WriteHookStatus() {
    if (!g_gameDir[0]) return;
    wchar_t path[MAX_PATH + 32];
    swprintf_s(path, L"%lsaot3_hook.status.json", g_gameDir);
    wchar_t exe[MAX_PATH];
    DWORD n = GetModuleFileNameW(NULL, exe, MAX_PATH);
    unsigned long long size = 0, mtime = 0;
    WIN32_FILE_ATTRIBUTE_DATA fa;
    if (n && n < MAX_PATH && GetFileAttributesExW(exe, GetFileExInfoStandard, &fa)) {
        size = ((unsigned long long)fa.nFileSizeHigh << 32) | fa.nFileSizeLow;
        mtime = ((unsigned long long)fa.ftLastWriteTime.dwHighDateTime << 32) | fa.ftLastWriteTime.dwLowDateTime;
    }
    FILE* f = _wfopen(path, L"w");
    if (!f) return;
    char why[200];
    size_t j = 0;
    for (size_t i = 0; g_buildWhy[i] && j + 1 < sizeof(why); i++) why[j++] = (g_buildWhy[i] == '"' || g_buildWhy[i] == '\\' || (unsigned char)g_buildWhy[i] < 0x20) ? ' ' : g_buildWhy[i];
    why[j] = 0;
    fprintf(f, "{\n \"plugin\": \"AOT3 Hook\",\n \"version\": %d,\n \"exe_size\": %llu,\n \"exe_mtime\": %llu,\n", AOT3HOOK_VERSION, size, mtime);
    // adapted: not the build these plugins were made for, the places were found again by the search (AOT3 Support tells the player)
    bool adapted = g_buildOk != 1 && g_found.have && g_patchApplied > 0;
    fprintf(f, " \"build_match\": %s,\n \"adapted\": %s,\n \"functions_found\": %d,\n \"functions_known\": %d,\n \"build_why\": \"%s\",\n \"patches\": [",
            g_buildOk == 1 || adapted ? "true" : "false", adapted ? "true" : "false", g_found.found, g_found.units, why);
    for (int i = 0; i < kPatchCount; i++) {
        char w2[200];
        size_t k = 0;
        for (size_t q = 0; g_patchWhy[i][q] && k + 1 < sizeof(w2); q++) w2[k++] = (g_patchWhy[i][q] == '"' || g_patchWhy[i][q] == '\\' || (unsigned char)g_patchWhy[i][q] < 0x20) ? ' ' : g_patchWhy[i][q];
        w2[k] = 0;
        fprintf(f, "%s\n  { \"site\": \"%s\", \"rva\": \"0x%x\", \"state\": \"%s\", \"why\": \"%s\" }", i ? "," : "", kPatches[i].site, PatchRva(i), g_patchState[i], w2);
    }
    fprintf(f, "\n ]\n}\n");
    fclose(f);
}

// The two bytes of a patch. Before the game runs a plain copy will do. Later the game may be running that very code, so then both bytes
// change in one step (one write that does not cross a cache line is one step for every core), or the patch is left out.
static bool WritePatch(BYTE* t, const uint8_t* repl, int len, bool running) {
    if (!running) { memcpy(t, repl, len); return true; }
    if (len != 2 || ((uintptr_t)t & 63) == 63) return false;
    short v;
    memcpy(&v, repl, 2);
    InterlockedExchange16((volatile short*)t, v);
    return true;
}

static void ApplyBytePatches(bool late) {
    BYTE* base = (BYTE*)GameExe();
    if (!base) return;
    if (!late) for (int i = 0; i < kPatchCount; i++) { strcpy_s(g_patchState[i], "off, build differs"); g_patchWhy[i][0] = 0; }
    SiteImage im;
    memset(&im, 0, sizeof(im));
    bool imOk = false;
    __try {
        imOk = SiteImageFromHeaders(base, (uint64_t)base, &im);
        g_buildOk = imOk && BuildMatches(im, kBuild, g_buildWhy, sizeof(g_buildWhy)) ? 1 : 0;
    }
    __except (EXCEPTION_EXECUTE_HANDLER) { imOk = false; g_buildOk = 0; strcpy_s(g_buildWhy, "the process image could not be read"); }
    char m[600];
    const SiteDef* sites = kSites;
    if (g_buildOk != 1) {
        if (!g_buildWhy[0]) strcpy_s(g_buildWhy, "not a 64 bit PE image");
        char say[300] = "";
        bool have = imOk && FbGet(kFindTable, (HMODULE)base, late, &g_found, say, sizeof(say));
        if (!late) { sprintf_s(m, "build check: AOT3.exe is another game build (%s), looking for the same places in it", g_buildWhy); LogLine(m); }
        if (say[0]) LogLine(say);
        g_lateSearch = !late && imOk && !FbComplete(g_found);
        if (!have || !g_found.found) {
            sprintf_s(m, "nothing of the game version this plugin knows was found, all four background patches off%s", g_lateSearch ? ", one more look follows when the game runs" : "");
            LogLine(m);
            WriteHookStatus();
            return;
        }
        FbSites(g_found, kBuild, kSites, kSiteCount, g_foundSites);
        sites = g_foundSites;
    } else {
        LogLine("build check: AOT3.exe is the game build the patch spots were taken from (PE stamp, entry point and sections match)");
    }
    g_patchApplied = g_patchSkipped = 0;
    for (int pi = 0; pi < kPatchCount; pi++) {
        const BytePatch& p = kPatches[pi];
        if (!strncmp(g_patchState[pi], "on", 2)) { g_patchApplied++; continue; }           // done before the game ran
        MEMORY_BASIC_INFORMATION mbi;
        int si = SiteIndexByName(p.site);
        if (si < 0) { sprintf_s(m, "patch %s: no patch spot table entry, skipped", p.name); LogLine(m); strcpy_s(g_patchState[pi], "off, no site"); g_patchSkipped++; continue; }
        uint32_t rva = PatchRva(pi);
        if (g_buildOk != 1) {
            char fname[64];
            sprintf_s(fname, "hook.%s", p.site);
            const FbFeature* f = FbFindFeature(g_found, fname);
            if (!f || !f->on || !rva) {
                sprintf_s(m, "patch %s skipped: %s", p.name, f && f->why[0] ? f->why : "not found in this game version");
                LogLine(m);
                strcpy_s(g_patchState[pi], "off, not found in this game version");
                snprintf(g_patchWhy[pi], sizeof(g_patchWhy[pi]), "%s", f ? f->why : "");
                g_patchSkipped++;
                continue;
            }
        }
        BYTE* t = base + rva;
        char why[120] = "";
        PatchVerdict pv = PV_SITE;
        __try { pv = PatchDecide(im, sites[si], rva, p.len, p.expect, p.repl, why, sizeof(why)); }
        __except (EXCEPTION_EXECUTE_HANDLER) { pv = PV_SITE; strcpy_s(why, "the bytes could not be read"); }
        if (pv == PV_SITE) {
            sprintf_s(m, "patch %s skipped: site %s (rva 0x%x, %d bytes) does not match: %s", p.name, sites[si].name, sites[si].rva, sites[si].len, why);
            LogLine(m);
            strcpy_s(g_patchState[pi], "off, site differs");
            strcpy_s(g_patchWhy[pi], why);
            g_patchSkipped++;
            continue;
        }
        if (pv == PV_ALREADY) { strcpy_s(g_patchState[pi], "on, already applied"); g_patchApplied++; continue; }
        if (pv == PV_BYTES) {
            sprintf_s(m, "patch %s skipped: site %s matches but %s", p.name, sites[si].name, why); LogLine(m);
            strcpy_s(g_patchWhy[pi], why);
            strcpy_s(g_patchState[pi], "off, bytes differ");
            g_patchSkipped++;
            continue;
        }
        if (!VirtualQuery(t, &mbi, sizeof(mbi)) || mbi.State != MEM_COMMIT || (BYTE*)mbi.AllocationBase != base) {
            sprintf_s(m, "patch %s: address not in exe", p.name); LogLine(m); strcpy_s(g_patchState[pi], "off, address"); g_patchSkipped++; continue;
        }
        DWORD oldProtect = 0, dummy = 0;
        if (!VirtualProtect(t, p.len, PAGE_EXECUTE_READWRITE, &oldProtect)) { strcpy_s(g_patchState[pi], "off, protect"); g_patchSkipped++; continue; }
        bool put = WritePatch(t, p.repl, p.len, late);
        VirtualProtect(t, p.len, oldProtect, &dummy);
        if (!put) { sprintf_s(m, "patch %s skipped: it cannot be changed in one step while the game runs", p.name); LogLine(m); strcpy_s(g_patchState[pi], "off, game running"); g_patchSkipped++; continue; }
        FlushInstructionCache(GetCurrentProcess(), t, p.len);
        strcpy_s(g_patchState[pi], "on");
        g_patchApplied++;
        sprintf_s(m, "patch applied: %s at rva 0x%x%s", p.name, rva, g_buildOk == 1 ? "" : " (found again in this game version)"); LogLine(m);
    }
    sprintf_s(m, "patch spot check: %d of %d background patches on, %d off%s", g_patchApplied, kPatchCount, g_patchSkipped,
              g_buildOk == 1 ? "" : g_patchApplied ? ". This plugin adapted to a game version it does not know, a mod update may still come" : "");
    LogLine(m);
    // the places are known but the code there is not the game's yet (still encrypted): look again when the game runs
    if (g_buildOk != 1 && !late && g_patchSkipped) g_lateSearch = true;
    WriteHookStatus();
}

// On another game build something was not found before the game ran (its code may still have been encrypted on disk, or another mod had
// changed it for a moment): look again now that it runs, twice at most. On the known build this thread is never made.
static DWORD WINAPI LateSearchThread(LPVOID) {
    for (int i = 0; i < 2 && (!FbComplete(g_found) || g_patchApplied < kPatchCount); i++) {
        if (i) Sleep(10000);
        ApplyBytePatches(true);
    }
    return 0;
}

// Called by AOT3 Mod Loader on its worker about 3 s after the game started.
extern "C" __declspec(dllexport) void __cdecl AOT3Plugin_Init(int loaderVersion) {
    (void)loaderVersion;
    if (!g_lateSearch) return;
    g_lateSearch = false;
    HANDLE t = CreateThread(NULL, 0, LateSearchThread, NULL, 0, NULL);
    if (t) CloseHandle(t);
}

// ---------------- AOT3 Hook v25 to v29: settings and exported API ----------------
// Optional aot3hook.ini beside the exe (all keys optional, defaults shown):
//   [hook]
//   background=1     keep the game running and taking injected input while not in front
// Plugins are loaded by AOT3 Mod Loader now (v28). Lip movement moved to the AOT3 AI plugin (aot3_ai.dll).

static void InitGameDir() {
    DWORD n = GetModuleFileNameW(NULL, g_gameDir, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) { g_gameDir[0] = 0; return; }
    wchar_t* slash = wcsrchr(g_gameDir, L'\\');
    if (slash) *(slash + 1) = 0;
}

// Cut back at start like the loader's log: over 512 KB aot_bg_mod.log becomes aot_bg_mod.log.old. Until now it was never cut
// and grew with every start (the SetDataFormat lines of every keyboard and mouse the game makes).
static void TrimLog() {
    if (!g_gameDir[0]) return;
    wchar_t path[MAX_PATH + 32], old[MAX_PATH + 40];
    swprintf_s(path, L"%lsaot_bg_mod.log", g_gameDir);
    WIN32_FILE_ATTRIBUTE_DATA a;
    if (GetFileAttributesExW(path, GetFileExInfoStandard, &a) && (a.nFileSizeHigh || a.nFileSizeLow > 512 * 1024)) {
        swprintf_s(old, L"%ls.old", path);
        MoveFileExW(path, old, MOVEFILE_REPLACE_EXISTING);
    }
}

static int IniInt(const wchar_t* key, int def) {
    if (!g_gameDir[0]) return def;
    wchar_t ini[MAX_PATH + 32];
    swprintf_s(ini, L"%lsaot3hook.ini", g_gameDir);
    return (int)GetPrivateProfileIntW(L"hook", key, def, ini);
}

extern "C" __declspec(dllexport) int __cdecl AOT3Hook_Version() { return AOT3HOOK_VERSION; }
extern "C" __declspec(dllexport) int __cdecl AOT3Hook_IsGameForeground() { return GameIsForeground() ? 1 : 0; }
// Hold or release a DirectInput scan code through the same path as inject_key.py.
extern "C" __declspec(dllexport) int __cdecl AOT3Hook_SetKey(int scanCode, int down) {
    if (!g_inject || scanCode < 0 || scanCode > 255) return 0;
    g_inject[scanCode] = down ? 1 : 0;
    return 1;
}
// 1 while a tool holds a fresh key block (keys are being hidden from the game), else 0. Same rule as the hook itself.
extern "C" __declspec(dllexport) int __cdecl AOT3Hook_KeyBlockActive() {
    return KbActive(g_kb, KbNowMs()) ? 1 : 0;
}
static BOOL CALLBACK FindGameWindowCb(HWND hwnd, LPARAM lp) {
    DWORD pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    if (pid == GetCurrentProcessId() && IsWindowVisible(hwnd) && GetWindow(hwnd, GW_OWNER) == NULL) {
        *(HWND*)lp = hwnd;
        return FALSE;
    }
    return TRUE;
}
extern "C" __declspec(dllexport) HWND __cdecl AOT3Hook_GameWindow() {
    HWND found = NULL;
    EnumWindows(FindGameWindowCb, (LPARAM)&found);
    return found;
}

BOOL WINAPI DllMain(HINSTANCE hinst, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(hinst);
        InitGameDir();
        TrimLog();
        LogLine("AOT3 Hook v29 loaded (plugin of AOT3 Mod Loader, full game build of 22 Dec 2026)");
        OpenInjectBlock();
        OpenKeyBlock();
        g_forceBackground = IniInt(L"input_background", 0) ? 1 : 0;
        LogLine(g_forceBackground ? "input_background=1: keyboard and mouse are forced to the background level" : "keyboard and mouse keep the game's own cooperative level");
        if (IniInt(L"background", 1)) {
            ApplyBytePatches(false);
            char m[64];
            sprintf_s(m, "cursor imports hooked %d", PatchCursorImports());
            LogLine(m);
        } else {
            LogLine("background mode off (aot3hook.ini)");
        }
    }
    return TRUE;
}
