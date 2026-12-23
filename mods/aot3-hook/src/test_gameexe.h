// Never shipped. The test builds of AOT3 Hook and the AOT3 AI plugin get this file in the place of gameexe.h (compile_cpp in
// prototype\dev\unknown_build_kit.py): the exe file named in AOT3_TEST_IMAGE is mapped, no code of it runs, and stands in for the game.
#pragma once
#include <windows.h>

static HMODULE GameExe() {
    static HMODULE h = NULL;
    wchar_t p[MAX_PATH];
    if (!h && GetEnvironmentVariableW(L"AOT3_TEST_IMAGE", p, MAX_PATH)) h = LoadLibraryExW(p, NULL, DONT_RESOLVE_DLL_REFERENCES);
    return h;
}
