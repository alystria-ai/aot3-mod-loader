// Test tool, never shipped. Runs the REAL Stutter Reduction dinput8.dll (Nexus mod 17) against a COPY of AOT3.exe that is mapped as an
// image into this process, with the same code the loader uses (patchproxy.h, loader_rules.h). The game is never started and the
// copy on disk is never written (the view is copy on write, only this process sees the patched bytes).
//   test_patchproxy_real.exe <the mod's dinput8.dll> <copy of AOT3.exe>
// Prints one line per fact: "table <id>", "outcome <name> <step>", "bytes before|after <rva> <hex>" for the three patch spots.
#define WIN32_LEAN_AND_MEAN
#define _CRT_SECURE_NO_WARNINGS
#include <windows.h>
#include <stdio.h>
#include <stdint.h>
#include <string>
#include <vector>
#include "loader_rules.h"
#include "patchproxy.h"

static int Bridge(EXCEPTION_POINTERS* ep, void*) { printf("exception 0x%08lx at %p\n", ep->ExceptionRecord->ExceptionCode, ep->ExceptionRecord->ExceptionAddress); return EXCEPTION_EXECUTE_HANDLER; }

static std::string Hex(const uint8_t* p, size_t n) {
    std::string s;
    char b[4];
    for (size_t i = 0; i < n; i++) { snprintf(b, sizeof(b), "%02x", p[i]); s += b; }
    return s;
}

// the three spots Stutter Reduction changes: rva, length of the line to print
struct Spot { uint32_t rva; size_t len; };
static const Spot kSpots[] = { { 0xb6b98d, 7 }, { 0x34c283b, 1 }, { 0x363af10, 0x60 } };

static void Dump(const char* when, const uint8_t* exe) {
    for (const Spot& s : kSpots) printf("bytes %s %x %s\n", when, s.rva, Hex(exe + s.rva, s.len).c_str());
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 3) { printf("usage: test_patchproxy_real <dll> <exe copy>\n"); return 2; }
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
    // the file as the loader sees it
    HANDLE f = CreateFileW(argv[1], GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    if (f == INVALID_HANDLE_VALUE) { printf("cannot open the dll\n"); return 2; }
    LARGE_INTEGER sz;
    GetFileSizeEx(f, &sz);
    std::vector<uint8_t> bytes((size_t)sz.QuadPart);
    DWORD got = 0;
    ReadFile(f, bytes.data(), (DWORD)bytes.size(), &got, NULL);
    CloseHandle(f);
    std::string sha = ml::Sha256Hex(bytes.data(), bytes.size());
    const ml::PatchProxy* pp = ml::FindPatchProxy(sha, bytes.size());
    printf("sha256 %s\n", sha.c_str());
    if (!pp) { printf("table none\n"); return 3; }
    printf("table %s\n", pp->id);

    // the exe copy as an image, copy on write
    HANDLE ef = CreateFileW(argv[2], GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    if (ef == INVALID_HANDLE_VALUE) { printf("cannot open the exe copy, error %lu\n", GetLastError()); return 2; }
    HANDLE map = CreateFileMappingW(ef, NULL, PAGE_READONLY | SEC_IMAGE, 0, 0, NULL);
    if (!map) { printf("cannot map the exe copy as an image, error %lu\n", GetLastError()); return 2; }
    uint8_t* exe = (uint8_t*)MapViewOfFile(map, FILE_MAP_COPY, 0, 0, 0);
    if (!exe) { printf("MapViewOfFile failed, error %lu\n", GetLastError()); return 2; }
    printf("exe copy mapped\n");
    Dump("before", exe);
    size_t imageSize = ((IMAGE_NT_HEADERS64*)(exe + ((IMAGE_DOS_HEADER*)exe)->e_lfanew))->OptionalHeader.SizeOfImage;
    std::vector<uint8_t> stock(exe, exe + imageSize);

    // the file loaded the way the loader loads it: a normal LoadLibrary, so its C runtime starts once and its DllMain sees lpReserved NULL
    HMODULE mod = LoadLibraryExW(argv[1], NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!mod) { printf("LoadLibrary failed, error %lu\n", GetLastError()); return 2; }
    Dump("afterload", exe);          // DllMain did nothing: lpReserved was NULL
    ml::PatchResult r = ml::ApplyPatchProxy(mod, *pp, exe, Bridge, NULL);
    printf("outcome %s %s\n", ml::PatchOutcomeName(r.outcome), r.step);
    Dump("after", exe);
    for (size_t i = 0; i < imageSize; i++) {             // every byte that differs from the stock image, as runs
        if (exe[i] == stock[i]) continue;
        size_t e = i + 1;
        while (e < imageSize && exe[e] != stock[e]) e++;
        printf("changed %zx %s %s\n", i, Hex(&stock[i], e - i).c_str(), Hex(exe + i, e - i).c_str());
        i = e;
    }
    return 0;
}
