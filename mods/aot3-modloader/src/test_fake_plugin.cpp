// Stand-in plugins for test_modloader.py. Never shipped. Each event is appended to events.txt beside the host exe as
// "<event> <own file name> <thread id>", so the test can see the order of DllMain, init, the DirectInput hand-off and the chain.
//   /DFAKE_EARLY        exports AOT3Plugin_EarlyLoad (loaded inside the loader's DllMain)
//   /DFAKE_PROXY        a foreign dinput8 proxy: exports DirectInput8Create, which fails with 0x777 (the loader must go on)
//   /DFAKE_PROXY /DFAKE_PROXY_PASS    a proxy like a patcher: forwards DirectInput8Create to Windows' own dinput8.dll by full path
//   /DFAKE_PROXY /DFAKE_PROXY_BARE    a careless proxy: loads "dinput8.dll" by bare name, which finds the loader itself
//   /DFAKE_PROXY /DFAKE_PROXY_CRASH   a proxy whose DirectInput8Create crashes
//   /DFAKE_PROXY /DFAKE_PATCHPROXY    a proxy shaped like Stutter Reduction: DllMain patches only when lpReserved is not NULL, through two
//                       functions FakeGate and FakePatch (exported only so the test can read their rvas). Each logs one event
//                       ("gate", "patch", plus "gate-arg-ok" or "patch-arg-ok" when rcx was the host exe). Files beside the host exe
//                       steer it: gate_no.txt (gate says no), patch_no.txt (patch says no), gate_crash.txt, patch_crash.txt.
//   /DFAKE_FAIL         an ordinary plugin whose DllMain returns FALSE (LoadLibrary fails with 1114)
//   /DFAKE_CRASH_MAIN   DllMain crashes (access violation)
//   /DFAKE_CRASH_INIT   AOT3Plugin_Init crashes
//   /DFAKE_THROW_INIT   AOT3Plugin_Init throws a C++ exception it does not catch itself
//   /DFAKE_SLOW_INIT    AOT3Plugin_Init takes 1.5 s and logs init-done at its end
//   /DFAKE_GFX          an ordinary plugin that needs dxgi.dll, like an overlay or a frame counter
//   default             an ordinary plugin with AOT3Plugin_Init
// The proxies also log "reserved-null" or "reserved-set" from DllMain: what Windows passed as lpReserved (the loader loads them
// dynamically, so it is NULL, which is why a mod that patches only when it is not NULL, like Nexus mod 17, cannot work).
#define WIN32_LEAN_AND_MEAN
#define _CRT_SECURE_NO_WARNINGS
#include <windows.h>
#include <unknwn.h>
#include <stdio.h>

static HMODULE g_mod = NULL;

#ifdef FAKE_GFX
#include <dxgi.h>
#pragma comment(lib, "dxgi.lib")
extern "C" __declspec(dllexport) void* g_needsDxgi = (void*)&CreateDXGIFactory1;
#endif

static void Event(const char* what) {
    char dir[MAX_PATH], self[MAX_PATH], path[MAX_PATH + 16];
    GetModuleFileNameA(NULL, dir, MAX_PATH);
    char* s = strrchr(dir, '\\');
    if (s) s[1] = 0;
    GetModuleFileNameA(g_mod, self, MAX_PATH);
    const char* name = strrchr(self, '\\');
    name = name ? name + 1 : self;
    sprintf_s(path, "%sevents.txt", dir);
    FILE* f = fopen(path, "a");
    if (!f) return;
    fprintf(f, "%s %s %lu\n", what, name, GetCurrentThreadId());
    fclose(f);
}

#ifdef FAKE_EARLY
extern "C" __declspec(dllexport) int __cdecl AOT3Plugin_EarlyLoad() { return 1; }
#endif

typedef HRESULT(WINAPI* PFN_Create)(HINSTANCE, DWORD, REFIID, LPVOID*, LPUNKNOWN);

#ifdef FAKE_PROXY
extern "C" __declspec(dllexport) HRESULT WINAPI DirectInput8Create(HINSTANCE h, DWORD ver, REFIID riid, LPVOID* o, LPUNKNOWN outer) {
    Event("proxy-create-called");
#if defined(FAKE_PROXY_CRASH)
    *(volatile int*)0 = 1;
    return E_FAIL;
#elif defined(FAKE_PROXY_PASS) || defined(FAKE_PROXY_BARE)
    HMODULE m = NULL;
#if defined(FAKE_PROXY_BARE)
    m = LoadLibraryW(L"dinput8.dll");        // the loader is already loaded under that name, so this is the loader itself
#else
    wchar_t sys[MAX_PATH];
    GetSystemDirectoryW(sys, MAX_PATH);
    wcscat_s(sys, L"\\dinput8.dll");
    m = LoadLibraryW(sys);
#endif
    PFN_Create fn = m ? (PFN_Create)GetProcAddress(m, "DirectInput8Create") : NULL;
    return fn ? fn(h, ver, riid, o, outer) : E_FAIL;
#else
    if (o) *o = NULL;
    return (HRESULT)0x777;
#endif
}
#else
extern "C" __declspec(dllexport) void __cdecl AOT3Plugin_Init(int loaderVersion) {
    char m[32];
    sprintf_s(m, "init-v%d", loaderVersion);
    Event(m);
#ifdef FAKE_CRASH_INIT
    *(volatile int*)0 = 1;
#endif
#ifdef FAKE_THROW_INIT
    if (loaderVersion > 0) throw 42;
#endif
#ifdef FAKE_SLOW_INIT
    Sleep(1500);
    Event("init-done");
#endif
}
extern "C" __declspec(dllexport) void __cdecl AOT3Plugin_DirectInputCreated(void* di, const GUID*) {
    Event(di ? "di" : "di-null");
}
#endif

#ifdef FAKE_PATCHPROXY
static bool Flag(const char* name) {
    char dir[MAX_PATH];
    GetModuleFileNameA(NULL, dir, MAX_PATH);
    char* s = strrchr(dir, '\\');
    if (s) s[1] = 0;
    strcat_s(dir, name);
    return GetFileAttributesA(dir) != INVALID_FILE_ATTRIBUTES;
}
#ifdef FAKE_OTHER_BUILD
extern "C" __declspec(dllexport) const char FakeOtherBuild[] = "another build of the same mod";     // makes the file differ, so its sha256 does too
#endif
extern "C" __declspec(dllexport) unsigned char FakeGate(void* exe) {
    Event("gate");
    if (exe == (void*)GetModuleHandleW(NULL)) Event("gate-arg-ok");
    if (Flag("gate_crash.txt")) *(volatile int*)0 = 1;
    return Flag("gate_no.txt") ? 0 : 1;
}
extern "C" __declspec(dllexport) unsigned char FakePatch(void* exe) {
    Event("patch");
    if (exe == (void*)GetModuleHandleW(NULL)) Event("patch-arg-ok");
    if (Flag("patch_crash.txt")) *(volatile int*)0 = 1;
    return Flag("patch_no.txt") ? 0 : 1;
}
#endif

BOOL WINAPI DllMain(HINSTANCE hinst, DWORD reason, LPVOID reserved) {
    if (reason == DLL_PROCESS_ATTACH) {
        g_mod = hinst;
        DisableThreadLibraryCalls(hinst);
        Event("attach");
#ifdef FAKE_PROXY
        Event(reserved ? "reserved-set" : "reserved-null");
#endif
#ifdef FAKE_PATCHPROXY
        if (reserved) {        // the shape of Stutter Reduction: only a DLL the game imports itself patches, a LoadLibrary does not
            void* exe = (void*)GetModuleHandleW(NULL);
            if (FakeGate(exe)) FakePatch(exe);
        }
#endif
#ifdef FAKE_CRASH_MAIN
        *(volatile int*)0 = 1;
#endif
#ifdef FAKE_FAIL
        return FALSE;
#endif
    }
    (void)reserved;
    return TRUE;
}
