# The world time scale in AOT3 (slow motion, hit stop, probably Focus Mode), 24 Dec 2026

Static reading only, nothing here was tested in the running game. Addresses are RVAs (add the exe base). "1.04" is the build with sha256 3882b93a, "1.02" the build with sha256 7025ed92 that `freeze-counters-aot3.md` and `pause-research.md` use. No text in the exe names Focus Mode, so the link to it is a guess from the shape of the code.

## Where the scale lives

- `GetWorldTimeScale()` returns a float: 1.0 is normal speed. The path is in the listing below. `w` is the world object.

```
root  = [exe + 0x3F67588]                 ; 1.04 (1.02: 0x3F675D8)
n     = [root + 0x16628]                  ; not 0
entry = [root + 0x16638] + n*16 - 16      ; valid when byte entry+9 is not 0
w     = [[[[entry] + 0x10]] + 0x50]
scale = float at w + 0x3E38
```

- The world time controller works the value out again every frame: it writes 1.0 at its start and the final value at its end. A value written to `w+0x3E38` from outside is gone one frame later.

| what | 1.04 | 1.02 |
|---|---|---|
| `GetWorldTimeScale()` | 0x34021F0 | 0x3402060 |
| `GetGameDt(bool scaled)`, frame time times the scale | 0x3408140 | 0x3407FB0 |
| world time controller, start | 0x2B2A310 | 0x2B2A9B0 |
| it writes 1.0 | 0x2B2A39C | 0x2B2AA3C |
| it writes the final value: `movss [r8+0xA8], xmm14` | 0x2B2B94B | 0x2B2BFEB |

## What the controller mixes in, in this order

1. **Timed slow effects, the lead for Focus Mode.** Events in a character's animation create them, see "The timed slow effects" below. Hit stop and the slow motion of attacks use the same system.
2. A player side slow. A log of Focus Mode on 1.02 shows it stays off there, so it is something else. While bit 0x40 of byte `w+0x1AC5B` is set, the factor is entry **857** (0x359) of a table of floats, and it replaces what step 1 gave. Checked at 0x2B2B7DD (1.02: 0x2B2BE7D).
3. A timed override: float `[exe+0x3F67550] + 0x7C318` (1.02: 0x3F675A0) while byte `+0x7C31C` is set, with its length at `+0x7C310` and the time left at `+0x7C314`. It replaces step 2. Checked at 0x2B2B82B (1.02: 0x2B2BECB).

A result above 0 is never lower than about 0.0000119.

The table of step 2 is read again every frame:

```
index = u32 [exe + 0x3F23C28]             ; 1.04 (1.02: 0x3F23C8C)
table = [root + index*8 + 0xA40]          ; count at +0x10, floats at [table + 0x20]
```

The code that sets bit 0x40 is at 0x2B28610 (1.02: 0x2B28CB0), in the function at 0x2B27090 (1.02: 0x2B27730). Just before it, entry **417** (0x1A1) of the same table goes into two floats, `w+0x43D0` and `w+0x43D4`, which look like a timer and its full length.

## The timed slow effects

Read from the code, not tested in the running game. The manager is `m = [w + 0x3E68]`. It keeps the running effects, and the controller takes the first one that exists, in this order:

| where | effect type | animation event that makes it |
|---|---|---|
| `[m + 0x40080]` | 0x36 | 0x57 |
| `[m + 0x40088]` | 0x3E | 0xCA |
| `[m + 0x40090]` | 0x22 | 0x56 |
| up to 3 pointers from `m + 0x40060`, count at `m + 0x40078` | 6, probably hit stop | 3 |

A running effect: type byte `+8`, **factor float `+0xC`**, owner character `+0x28`, full length `+0x48`, time left `+0x4C` (seconds). The controller reads the factor again every frame.

How one is made:

- The animation that plays has a list of events: `clip = [[character + 0x2D0] + 0x20]`, `list = [clip + 0x120]`, pointers to events from `[list + 8]` to `[list + 0x10]`. The player character is `[w + 0x3E80]`.
- An event: start `+4`, end `+8` (a length when bit 0 of `+0x38` is set), factor `+0x18`, condition `+0x40`, event type u16 `+0x56`. So these numbers come from the animation data. For event 0xCA the length of the effect is `+0x1C` in frames of 1/60 s.
- When an event starts, the game fills a request and calls `AddEffect(rcx = effect list of the character, rdx = request)`. Request: factor `+0`, type byte `+0x16`, length in seconds `+0x30`. Attacks and other code call the same function.

| what | 1.04 | 1.02 |
|---|---|---|
| `AddEffect` | 0x2B33050 | 0x2B336F0 |
| takes a free effect and files it by type | 0x29C49E0 | 0x29C4F90 |
| picks the effect that counts | 0x29C4730 | 0x29C4CE0 |
| fills the new effect from the request | 0x29C6790 | 0x29C6D40 |

## How to use it

- Reading it: AOT3 Game State has it as `time_scale` in `/state`, and AOT3 Events sends `slow_motion_started` and `slow_motion_ended`.

- To see which effect Focus Mode uses: log the four places above with type, factor, full length and time left while it runs. That only reads memory.
- Then hook `AddEffect` and change the factor in the request (`+0`) for that type, with a check of the factor and length so that attacks stay as they are. The effect keeps its factor until it ends.
- `scale` itself is written new every frame, so a value written there does not hold.
- Find the places by their bytes and not by these numbers: the update to 1.04 moved all of them.
