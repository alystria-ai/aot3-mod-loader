// AOT3 Mod Loader: runs the gate and the patch of a foreign dinput8.dll that only patches when the game itself loads it
// (the table is PatchProxies in loader_rules.h). Needs <windows.h> and loader_rules.h first. Used by aot3_modloader.cpp and by the
// test that applies the real Stutter Reduction file to a mapped copy of the game exe (test_patchproxy_real.cpp).
//
// What the file's own DllMain does when the game imports it (read from the disassembly of Stutter Reduction 1.0):
//     if (reason == DLL_PROCESS_ATTACH) { g_module = hinst; DisableThreadLibraryCalls(hinst);
//         if (lpReserved) { exe = GetModuleHandleW(NULL); if (gate(exe)) patch(exe); } }
// A dynamic LoadLibrary gives lpReserved NULL, so there the file loads, starts its C runtime and does nothing. We let the file load
// that way (its entry point runs exactly once, as for any DLL), then make the same two calls at base + rva.
#pragma once

namespace ml {

enum PatchOutcome {
    PP_APPLIED = 0,       // the gate said yes and the patch said it applied
    PP_REFUSED = 1,       // the gate said no: this exe is not the build the patch was written for, nothing was changed
    PP_FAILED = 2,        // the gate said yes, the patch said no (it undoes its own steps)
    PP_BAD_IMAGE = 3,     // the loaded file does not look like the file the table describes: nothing was called
    PP_CRASHED = 4,       // the gate or the patch raised an exception
};

inline const char* PatchOutcomeName(int o) {
    switch (o) {
    case PP_APPLIED: return "patched";
    case PP_REFUSED: return "refused";
    case PP_FAILED: return "failed";
    case PP_BAD_IMAGE: return "bad-image";
    default: return "crashed";
    }
}

struct PatchResult { int outcome; const char* step; };      // step: "gate" or "patch" for a crash

typedef int(*PatchFilter)(EXCEPTION_POINTERS* ep, void* ctx);     // returns EXCEPTION_EXECUTE_HANDLER to catch the exception
typedef unsigned char(*PFN_PatchBool)(void* exeModule);

// true when rva lies in a section of the loaded image that is executable
inline bool RvaIsCode(const uint8_t* base, uint32_t rva) {
    const IMAGE_DOS_HEADER* dos = (const IMAGE_DOS_HEADER*)base;
    if (dos->e_magic != IMAGE_DOS_SIGNATURE) return false;
    const IMAGE_NT_HEADERS64* nt = (const IMAGE_NT_HEADERS64*)(base + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE || nt->OptionalHeader.Magic != IMAGE_NT_OPTIONAL_HDR64_MAGIC) return false;
    if (rva >= nt->OptionalHeader.SizeOfImage) return false;
    const IMAGE_SECTION_HEADER* s = IMAGE_FIRST_SECTION(nt);
    for (unsigned i = 0; i < nt->FileHeader.NumberOfSections; i++, s++) {
        uint32_t span = s->Misc.VirtualSize ? s->Misc.VirtualSize : s->SizeOfRawData;
        if (rva >= s->VirtualAddress && rva < s->VirtualAddress + span) return (s->Characteristics & IMAGE_SCN_MEM_EXECUTE) != 0;
    }
    return false;
}

inline unsigned char CallPatchBool(PFN_PatchBool fn, void* exe, PatchFilter filter, void* ctx, bool* crashed) {
    __try { return fn(exe); }
    __except (filter(GetExceptionInformation(), ctx)) { *crashed = true; return 0; }
}

// mod: the loaded file (after LoadLibrary), exe: the game exe's module handle (GetModuleHandleW(NULL)).
inline PatchResult ApplyPatchProxy(HMODULE mod, const PatchProxy& pp, void* exe, PatchFilter filter, void* ctx) {
    const uint8_t* base = (const uint8_t*)mod;
    if (!mod || !exe || !RvaIsCode(base, pp.gateRva) || !RvaIsCode(base, pp.patchRva)) return { PP_BAD_IMAGE, "" };
    bool crashed = false;
    unsigned char gate = CallPatchBool((PFN_PatchBool)(base + pp.gateRva), exe, filter, ctx, &crashed);
    if (crashed) return { PP_CRASHED, "gate" };
    if (!gate) return { PP_REFUSED, "gate" };
    unsigned char patched = CallPatchBool((PFN_PatchBool)(base + pp.patchRva), exe, filter, ctx, &crashed);
    if (crashed) return { PP_CRASHED, "patch" };
    return { patched ? PP_APPLIED : PP_FAILED, "patch" };
}

}  // namespace ml
