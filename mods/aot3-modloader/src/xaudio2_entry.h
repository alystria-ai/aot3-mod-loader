// AOT3 Mod Loader: the second way in, for players whose game folder may hold no dinput8.dll (Project Liberio refuses to start an
// edition while one is there). The same loader file, copied into the game folder as XAudio2_9.dll, is loaded by the game's own
// import of XAudio2_9.dll (AOT3.exe imports it by ordinal 2, from System32, so a copy beside AOT3.exe is found first).
//
//   - The ten exports below pass every call on to Windows' own xaudio2_9.dll, loaded by full path from System32 on the first call
//     (never in DllMain). The ordinals are the ones of Windows' file, because AOT3.exe imports by ordinal.
//   - The game's DirectInput import is then pointed at Fwd_DirectInput8Create inside the loader (aot3_modloader.cpp,
//     HookDirectInputImport), so plugins still get the DirectInput objects they wrap, exactly as with dinput8.dll.
//   - Whichever of the two files is loaded first runs the loader, a second copy in the same process only forwards (one
//     Local\ mutex per process).
// A file named dinput8.dll never touches any of this, and the export names below are never called from it.
#pragma once
#include <windows.h>

static volatile HMODULE g_xaudio = NULL;

static FARPROC XaProc(const char* name) {
    HMODULE h = g_xaudio;
    if (!h) {
        wchar_t sys[MAX_PATH];
        UINT n = GetSystemDirectoryW(sys, MAX_PATH);
        if (n == 0 || n >= MAX_PATH - 20) return NULL;
        wcscat_s(sys, L"\\xaudio2_9.dll");
        h = LoadLibraryW(sys);
        if (!h) return NULL;
        g_xaudio = h;
    }
    return GetProcAddress(h, name);
}

#define XA_FAIL ((HRESULT)0x80004005L)

extern "C" {
HRESULT WINAPI Fwd_XAudio2Create(void** pp, UINT32 flags, UINT32 proc) {
    FARPROC f = XaProc("XAudio2Create");
    return f ? ((HRESULT(WINAPI*)(void**, UINT32, UINT32))f)(pp, flags, proc) : XA_FAIL;
}
HRESULT WINAPI Fwd_CreateAudioReverb(void** pp) {
    FARPROC f = XaProc("CreateAudioReverb");
    return f ? ((HRESULT(WINAPI*)(void**))f)(pp) : XA_FAIL;
}
HRESULT WINAPI Fwd_CreateAudioVolumeMeter(void** pp) {
    FARPROC f = XaProc("CreateAudioVolumeMeter");
    return f ? ((HRESULT(WINAPI*)(void**))f)(pp) : XA_FAIL;
}
HRESULT WINAPI Fwd_CreateFX(REFCLSID clsid, void** pp, const void* init, UINT32 size) {
    FARPROC f = XaProc("CreateFX");
    return f ? ((HRESULT(WINAPI*)(REFCLSID, void**, const void*, UINT32))f)(clsid, pp, init, size) : XA_FAIL;
}
void WINAPI Fwd_X3DAudioCalculate(const void* instance, const void* listener, const void* emitter, UINT32 flags, void* dsp) {
    FARPROC f = XaProc("X3DAudioCalculate");
    if (f) ((void(WINAPI*)(const void*, const void*, const void*, UINT32, void*))f)(instance, listener, emitter, flags, dsp);
}
HRESULT WINAPI Fwd_X3DAudioInitialize(UINT32 mask, float speedOfSound, void* instance) {     // the float travels in xmm1
    FARPROC f = XaProc("X3DAudioInitialize");
    return f ? ((HRESULT(WINAPI*)(UINT32, float, void*))f)(mask, speedOfSound, instance) : XA_FAIL;
}
HRESULT WINAPI Fwd_CreateAudioReverbV2_8(void** pp) {
    FARPROC f = XaProc("CreateAudioReverbV2_8");
    return f ? ((HRESULT(WINAPI*)(void**))f)(pp) : XA_FAIL;
}
HRESULT WINAPI Fwd_XAudio2CreateV2_9(void** pp, UINT32 flags, UINT32 proc) {
    FARPROC f = XaProc("XAudio2CreateV2_9");
    return f ? ((HRESULT(WINAPI*)(void**, UINT32, UINT32))f)(pp, flags, proc) : XA_FAIL;
}
HRESULT WINAPI Fwd_XAudio2CreateWithVersionInfo(void** pp, UINT32 flags, UINT32 proc, DWORD version) {
    FARPROC f = XaProc("XAudio2CreateWithVersionInfo");
    return f ? ((HRESULT(WINAPI*)(void**, UINT32, UINT32, DWORD))f)(pp, flags, proc, version) : XA_FAIL;
}
// Not documented. Eight pointer sized arguments carry whatever the caller put in the first eight slots (extra slots only read the
// caller's stack, which is always mapped), so the call goes through unchanged.
HRESULT WINAPI Fwd_XAudio2CreateWithSharedContexts(void* a, void* b, void* c, void* d, void* e, void* f8, void* g, void* h) {
    FARPROC f = XaProc("XAudio2CreateWithSharedContexts");
    return f ? ((HRESULT(WINAPI*)(void*, void*, void*, void*, void*, void*, void*, void*))f)(a, b, c, d, e, f8, g, h) : XA_FAIL;
}
}
