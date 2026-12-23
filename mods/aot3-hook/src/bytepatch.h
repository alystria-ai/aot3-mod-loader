// AOT3 Hook: the decision for one byte patch (pure, no Windows calls, tested in test_sites.cpp).
// A patch is applied only when the patch spot signature around it matches (siteguard.h: 32 bytes of stock code with the changed
// bytes masked out) AND the changed bytes themselves are the stock ones. Already our values counts as done. Anything else is
// refused with a reason, and only that patch is skipped.
#pragma once
#include "siteguard.h"

// The four background patches of AOT3 Hook v29 (v9 to v27 had a fifth, see below): rva, bytes changed, stock bytes, our bytes.
// `site` names the patch spot signature in hook_sites.h (generated from the same list in prototype\re\make_sites.py, a test compares them).
struct BytePatch { uint32_t rva; int len; uint8_t expect[2]; uint8_t repl[2]; const char* name; const char* site; };
static const BytePatch kPatches[] = {
    // full game build of 7 Dec 2026 (sha256 7025ed92...). Demo values are in aot_bg_mod_v22_demo.cpp.
    { 0x332F80E, 2, {0x75, 0x41}, {0xEB, 0x41}, "pause transition state 5 jne to jmp", "patch.pause_state5" },
    { 0x3328E60, 2, {0x75, 0x3A}, {0xEB, 0x3A}, "suspend guard jne to jmp", "patch.suspend_guard" },
    { 0x05FEDB6, 2, {0x74, 0x6A}, {0x90, 0x90}, "dispatch activate je to nops", "patch.dispatch_activate" },
    { 0x34E7B9D, 2, {0x32, 0xC0}, {0xB0, 0x01}, "flag store xor al to mov al 1", "patch.flag_store" },
    // There used to be a fifth patch here, "clip gate imm 0 to 1" at rva 0x34E8A5B (the immediate of `cmp byte [active], 0` at the
    // top of the game's cursor clip function 0x34E8A40). With the active flag forced on by flag_store above it made that function
    // take its release path (ClipCursor(NULL)) every time, so the game never confined the mouse to its window and never centred
    // it, even in front: the mouse crossed to the second monitor (player report, 12 Dec 2026). The function is stock again.
    // While the game is in the background the ClipCursor and SetCursorPos import hooks in aot_bg_mod.cpp do what the patch was for.
};
static const int kPatchCount = (int)(sizeof(kPatches) / sizeof(kPatches[0]));


enum PatchVerdict {
    PV_APPLY = 0,      // site and bytes are stock: write the replacement
    PV_ALREADY = 1,    // the replacement is already there (another copy of the patch ran): nothing to do
    PV_SITE = 2,       // the code around the patch is not the stock code (another mod rewrote it): skip
    PV_BYTES = 3,      // the code around is stock but the patched bytes are neither stock nor ours: skip
};

static inline PatchVerdict PatchDecide(const SiteImage& im, const SiteDef& site, uint32_t rva, int len, const uint8_t* expect,
                                       const uint8_t* repl, char* why, size_t whyLen) {
    if (why && whyLen) why[0] = 0;
    if (!SiteMatches(im, site, why, whyLen)) return PV_SITE;
    if ((uint64_t)rva + (uint64_t)len > im.size) { if (why) snprintf(why, whyLen, "rva 0x%x is outside the image", rva); return PV_SITE; }
    const uint8_t* t = im.mem + rva;
    if (memcmp(t, repl, (size_t)len) == 0) return PV_ALREADY;
    if (memcmp(t, expect, (size_t)len) != 0) {
        if (why) snprintf(why, whyLen, "the patched bytes at rva 0x%x are %02x %02x", rva, t[0], len > 1 ? t[1] : 0);
        return PV_BYTES;
    }
    return PV_APPLY;
}
