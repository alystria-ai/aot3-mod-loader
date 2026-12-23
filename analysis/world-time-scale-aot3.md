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

1. Timed records in a list (start at +4, length at +8, factor at +0x18). This looks like the hit stop and slow motion of attacks.
2. **A player side slow, the best lead for Focus Mode.** While bit 0x40 of byte `w+0x1AC5B` is set, the factor is entry **857** (0x359) of a table of floats, and it replaces what step 1 gave. Checked at 0x2B2B7DD (1.02: 0x2B2BE7D).
3. A timed override: float `[exe+0x3F67550] + 0x7C318` (1.02: 0x3F675A0) while byte `+0x7C31C` is set, with its length at `+0x7C310` and the time left at `+0x7C314`. It replaces step 2. Checked at 0x2B2B82B (1.02: 0x2B2BECB).

A result above 0 is never lower than about 0.0000119.

The table of step 2 is read again every frame:

```
index = u32 [exe + 0x3F23C28]             ; 1.04 (1.02: 0x3F23C8C)
table = [root + index*8 + 0xA40]          ; count at +0x10, floats at [table + 0x20]
```

The code that sets bit 0x40 is at 0x2B28610 (1.02: 0x2B28CB0), in the function at 0x2B27090 (1.02: 0x2B27730). Just before it, entry **417** (0x1A1) of the same table goes into two floats, `w+0x43D0` and `w+0x43D4`, which look like a timer and its full length.

## How to use it

- To see which step Focus Mode uses: log `scale`, bit 0x40 of `w+0x1AC5B`, the override of step 3 and table entries 417 and 857 while Focus Mode runs. That only reads memory.
- If it is step 2: change table entry 857. The game reads it every frame, so the change should hold, and hit stop stays as it is.
- If one constant factor is wanted over the whole effect: hook the final write and swap the value only while the effect runs. Without that check, hit stop and other slow motion change too.
- Find the places by their bytes and not by these numbers: the update to 1.04 moved all of them.
