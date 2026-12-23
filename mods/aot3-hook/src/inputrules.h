// AOT3 Hook: what it does with the game's own DirectInput keyboard and mouse (pure rules, no Windows calls, tested by
// test_input.cpp and test_input.py).
//
// The game creates both devices with the cooperative level 0x6 (DISCL_NONEXCLUSIVE | DISCL_FOREGROUND). Until v28 the hook forced
// every one of them to 0xA (nonexclusive, BACKGROUND) and hid every failure from the game. That is not how the unmodded game
// behaves, and it hid the "input lost" results the game uses to get its devices back after the player was in another window.
// The default is now the game's own level. Injected keys and mouse moves (Local\AOT3KeyInject) still reach the game while its
// window is not in front, because the hook answers Poll and Acquire with success, blanks the real data and answers S_OK then,
// whatever the device itself said.
// aot3hook.ini [hook] input_background=1 brings the old forced level back (test rigs that drive the game from the background).
#pragma once
#include <stdint.h>

#define DISCL_EXCLUSIVE_BIT 0x1
#define DISCL_NONEXCLUSIVE_BIT 0x2
#define DISCL_FOREGROUND_BIT 0x4
#define DISCL_BACKGROUND_BIT 0x8
#define DISCL_NOWINKEY_BIT 0x10

// The level to hand to the real SetCooperativeLevel. The game's own flags pass through untouched unless the old forced
// background level is switched on, and then only the Windows key bit is kept.
static inline uint32_t InputCoopLevel(uint32_t gameFlags, bool forceBackground) {
    if (!forceBackground) return gameFlags;
    return DISCL_NONEXCLUSIVE_BIT | DISCL_BACKGROUND_BIT | (gameFlags & DISCL_NOWINKEY_BIT);
}

// Whether the real data of a Get call is replaced by "nothing pressed, S_OK" before injected input is added.
//   failed          the real call returned a failure (device not acquired, input lost)
//   gameInFront     a window of the game process is the foreground window
//   forceBackground the old forced level is on
// Game not in front: always blank, the real keyboard and mouse must not reach a game that is in the background.
// Game in front: the real data stands. A failure is passed on to the game untouched (so it acquires the device again as it
// does without the mod), except in the old forced mode where it was always hidden.
static inline bool BlankRealData(bool failed, bool gameInFront, bool forceBackground) {
    if (!gameInFront) return true;
    return failed && forceBackground;
}

// Whether the Get call hands the failure on to the game as it is (nothing is injected into a failed call in front).
static inline bool PassFailureOn(bool failed, bool gameInFront, bool forceBackground) {
    return failed && !BlankRealData(failed, gameInFront, forceBackground);
}

// Acquire: while the game is in the background a foreground level device cannot be acquired. The game must not be told so, or it
// may drop its input for good. Only then the failure is answered with success. In front the real answer always stands.
static inline bool AcquireAnswerOk(bool failed, bool gameInFront, bool forceBackground) {
    return failed && !gameInFront && !forceBackground;
}

// Poll (slot 25). The game reads its keyboard (AOT3.exe rva 0xBB4B10) and mouse (rva 0xBB3C90, the same in 0x28D480 and 0x28E740)
// like this: hr = Poll(); if ((unsigned)hr > 1) { Acquire(); skip this frame; } and only then GetDeviceData or GetDeviceState.
// A foreground level device that lost the focus answers Poll with DIERR_NOTACQUIRED, so without this rule the game never reaches
// the Get calls in the background and the injected keys and mouse moves never arrive (live round L24). Same rule as Acquire:
// only a failure while the game is not in front, and only at the game's own level. In front the real answer always stands.
#define POLL_ANSWER_OK 1                 // DI_NOEFFECT, what a working keyboard or mouse answers to Poll
static inline bool PollAnswerOk(bool failed, bool gameInFront, bool forceBackground) {
    return AcquireAnswerOk(failed, gameInFront, forceBackground);
}

// ---------------- the cursor clip ----------------
// The game confines the mouse with ClipCursor(rect) about 32 times a second, in front and (without the mod) in the background too.
// While the game is NOT in front the hook must never touch a clip that belongs to someone else, so a background ClipCursor call is
// swallowed (the game is told TRUE, nothing happens). The one exception is the game's own leftover clip: the hook remembers the
// rect the game itself had set while it was in front, and when the game goes to the background with that clip still active, the
// real ClipCursor(NULL) is called, once, so the mouse can leave the game window. "Still active" means the current system clip
// (GetClipCursor) equals the remembered rect exactly. If another app has taken the clip over, it is a different rect and is left alone.
struct ClipBox { int32_t left, top, right, bottom; };

static inline bool ClipBoxEqual(const ClipBox& a, const ClipBox& b) {
    return a.left == b.left && a.top == b.top && a.right == b.right && a.bottom == b.bottom;
}

// haveStored   the game set a clip in front and has not released it since
// haveCurrent  GetClipCursor succeeded
static inline bool ClipIsGameLeftover(bool haveStored, const ClipBox& stored, bool haveCurrent, const ClipBox& current) {
    return haveStored && haveCurrent && ClipBoxEqual(stored, current);
}
