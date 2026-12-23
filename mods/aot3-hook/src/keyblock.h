// AOT3 Hook v25: the blocked keys mask ("key block").
//
// A tool (the AOT3 Overlay, while a menu or a text prompt is open) asks the hook to hide some REAL keyboard keys from the
// game. The hook applies the mask to the keyboard data it hands the game (GetDeviceState and GetDeviceData). Keys put in
// through the inject block (AOT3KeyInject, AOT3Hook_SetKey) are never blocked.
//
// Named file mapping "Local\AOT3Hook_KeyBlock", 288 bytes, little endian:
//   offset   0, 256 bytes  mask, one byte per DirectInput scan code, nonzero = hide this key from the game
//   offset 256,   8 bytes  heartbeat, int64, Unix time in milliseconds, written by the tool every 250 ms or so
//   offset 264,   4 bytes  layout, int32, must be 1
//   offset 268,  20 bytes  reserved, zero
// The mask counts only while the heartbeat is at most 2000 ms away from now. A crashed tool therefore can never leave keys
// blocked. Heartbeat 0 means "nobody is blocking".
//
// A key that was hidden while it went down stays hidden until it is released, even if the mask is cleared meanwhile (the
// "latch"), so letting go of Esc after a menu closed cannot make the game see a held Esc.
//
// This header holds only pure logic and no globals, so test_keyblock.cpp can test it with no game and no DirectInput.
#pragma once
#include <windows.h>
#include <stddef.h>
#include <string.h>

#define KB_NAME "Local\\AOT3Hook_KeyBlock"
#define KB_SIZE 288
#define KB_LAYOUT 1
#define KB_STALE_MS 2000

#pragma pack(push, 1)
struct KeyBlock {
    BYTE mask[256];
    volatile LONGLONG heartbeatMs;
    volatile LONG layout;
    BYTE reserved[20];
};
#pragma pack(pop)
static_assert(sizeof(KeyBlock) == KB_SIZE, "KeyBlock must be 288 bytes");
static_assert(offsetof(KeyBlock, heartbeatMs) == 256, "heartbeat offset");
static_assert(offsetof(KeyBlock, layout) == 264, "layout offset");

// Unix time in milliseconds (the same clock as Python time.time() * 1000).
inline LONGLONG KbNowMs() {
    FILETIME ft;
    GetSystemTimeAsFileTime(&ft);
    ULARGE_INTEGER u;
    u.LowPart = ft.dwLowDateTime;
    u.HighPart = ft.dwHighDateTime;
    return (LONGLONG)((u.QuadPart - 116444736000000000ULL) / 10000ULL);
}

// True when the mask counts right now.
inline bool KbActive(const KeyBlock* kb, LONGLONG nowMs) {
    if (!kb || kb->layout != KB_LAYOUT) return false;
    LONGLONG hb = kb->heartbeatMs;
    if (hb <= 0) return false;
    LONGLONG d = nowMs - hb;
    if (d < 0) d = -d;
    return d <= KB_STALE_MS;
}

// GetDeviceState: keys is the 256 byte array the game is about to get. latch is 256 bytes of state kept by the caller.
inline void KbFilterState(const KeyBlock* kb, LONGLONG nowMs, BYTE* keys, BYTE* latch) {
    bool active = KbActive(kb, nowMs);
    for (int sc = 0; sc < 256; sc++) {
        bool down = (keys[sc] & 0x80) != 0;
        if (active && kb->mask[sc] && down) latch[sc] = 1;
        if (latch[sc]) {
            if (down) keys[sc] = 0;
            else latch[sc] = 0;
        }
    }
}

// GetDeviceData: n records of cbObj bytes (dwOfs at +0, dwData at +4). Hidden records are removed and the rest stay in
// order. Returns the new count. With peek set the latch is left as it was (the same records come again).
inline DWORD KbFilterEvents(const KeyBlock* kb, LONGLONG nowMs, BYTE* rgdod, DWORD cbObj, DWORD n, BYTE* latch, bool peek) {
    if (!rgdod || cbObj < 8 || n == 0) return n;
    bool active = KbActive(kb, nowMs);
    BYTE tmp[256];
    memcpy(tmp, latch, 256);
    DWORD out = 0;
    for (DWORD i = 0; i < n; i++) {
        BYTE* rec = rgdod + (size_t)i * cbObj;
        DWORD ofs = ((DWORD*)rec)[0];
        DWORD data = ((DWORD*)rec)[1];
        bool drop = false;
        if (ofs < 256) {
            if (data & 0x80) {
                if (active && kb->mask[ofs]) { tmp[ofs] = 1; drop = true; }
                else tmp[ofs] = 0;                       // a new press while not blocked: the game gets it
            } else if (tmp[ofs]) {
                tmp[ofs] = 0;                            // the release of a key the game never saw go down
                drop = true;
            }
        }
        if (!drop) {
            if (out != i) memmove(rgdod + (size_t)out * cbObj, rec, cbObj);
            out++;
        }
    }
    if (!peek) memcpy(latch, tmp, 256);
    return out;
}
