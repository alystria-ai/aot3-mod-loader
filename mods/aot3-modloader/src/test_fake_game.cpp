// A stand-in for AOT3.exe in the XAudio2_9.dll entry tests (test_modloader.py). Like the game it imports DirectInput8Create from
// dinput8.dll by name and XAudio2 from xaudio2_9.dll, so a copy of the loader named XAudio2_9.dll beside it is found by the same
// import. It calls both, waits for the loader's worker and prints one line of JSON. Not part of any release.
#define WIN32_LEAN_AND_MEAN
#define DIRECTINPUT_VERSION 0x0800
#include <windows.h>
#include <dinput.h>
#include <stdio.h>
#include <string>

// By ordinal, like AOT3.exe (see test_fake_game_xaudio2.def, which test_modloader.py turns into the import library)
extern "C" __declspec(dllimport) HRESULT WINAPI XAudio2Create(void** pp, UINT32 flags, UINT32 proc);
extern "C" __declspec(dllimport) HRESULT WINAPI CreateAudioReverb(IUnknown** pp);

static std::wstring ModulePath(const wchar_t* name) {
    HMODULE h = GetModuleHandleW(name);
    wchar_t buf[MAX_PATH] = L"";
    if (h) GetModuleFileNameW(h, buf, MAX_PATH);
    return buf;
}

int main() {
    CoInitializeEx(NULL, COINIT_MULTITHREADED);
    IDirectInput8W* di = NULL;
    HRESULT hrDi = DirectInput8Create(GetModuleHandleW(NULL), DIRECTINPUT_VERSION, IID_IDirectInput8W, (void**)&di, NULL);
    void* xa = NULL;
    HRESULT hrXa = XAudio2Create(&xa, 0, 1);                 // ordinal 1
    IUnknown* rv = NULL;
    HRESULT hrRv = CreateAudioReverb(&rv);                   // ordinal 2, the one AOT3.exe imports
    if (rv) rv->Release();
    if (xa) ((IUnknown*)xa)->Release();
    if (di) di->Release();
    wchar_t dir[MAX_PATH];
    GetModuleFileNameW(NULL, dir, MAX_PATH);
    wchar_t* slash = wcsrchr(dir, L'\\');
    if (slash) slash[1] = 0;
    std::wstring status = std::wstring(dir) + L"aot3_modloader.status.json";
    for (int i = 0; i < 100; i++) {
        FILE* f = _wfopen(status.c_str(), L"rb");
        if (f) {
            char buf[8192] = "";
            size_t n = fread(buf, 1, sizeof(buf) - 1, f);
            buf[n] = 0;
            fclose(f);
            if (strstr(buf, "\"phase\": \"done\"")) break;
        }
        Sleep(100);
    }
    Sleep(300);
    std::wstring xp = ModulePath(L"XAudio2_9.dll");
    printf("{\"hr_di\": %lu, \"hr_xa\": %lu, \"hr_reverb\": %lu, \"xaudio2_9_is_in_game_folder\": %d}\n", (unsigned long)hrDi, (unsigned long)hrXa,
           (unsigned long)hrRv, _wcsnicmp(xp.c_str(), dir, wcslen(dir)) == 0 ? 1 : 0);
    fflush(stdout);
    return 0;
}
