# Engine stop flag block in AOT3 (Nioh 3 "frame stop flags" analog), 9 Dec 2026

Static reading only, full game exe `fullgame\AOT3.exe` (sha256 7025ed92...). No game was run. All addresses are RVAs (add the exe base).

## Verdict

**Found, with a different shape from Nioh 3.** AOT3 has the same idea (per frame latched stop flags that zero the game time step), but:

- it is a **5 bit mask** (one dword), not six bytes,
- the requests are **toggle bits** in a second dword, not six counters, so there is nothing to `InterlockedIncrement`,
- the game time step is not zeroed in one place. A getter `GetGameDt(bool)` and about 100 inlined copies of the same test return 0 while any flag is set. Each subsystem checks for itself.

Confidence: high for the layout, the latch and the meaning "dt becomes 0 while any bit is set". **Unknown** (needs the live test below) whether that stops characters, animation and physics, or only the mission, event, timer and UI layer that most readers belong to. The pause menu does not use this block (it stops the world through the game state stack, see `pause-research.md`). That fits the earlier memory diff, which found no flag change under the pause menu.

## The block

`root = [exe + 0x3F675D8]` (the same pointer as the save root and the game state manager at `root+0x578`. It is AOT3's GameMain, the object Nioh calls G.)

| field | type | meaning | confidence |
|---|---|---|---|
| `root+0x568` | dword, bits 0..4 | **stop flags** (latched) | high |
| `root+0x56c` | dword, bits 0..4 | **toggle requests**, applied and cleared once per frame | high |
| `root+0x571` | byte | when set, bit 0 no longer counts as "stopped" (table at `0x364D55C` = 1,0,0,0,0). Written only at init (0) | high |
| `root+0x68` | float | frame dt in seconds, real time clamped to the tier's max (1/15 s) | high |
| `root+0x6c` | float | real dt clamped to 1.0 | high |
| `root+0x60` | qword | last timestamp (QPC or tick count) | medium |
| `root+0x4c` | float | accumulated time (capped at FLT_MAX) | medium |
| `root+0x50` / `+0x51` | byte | fps tier in use / requested tier (latched like the flags, 0xFF = none). Tier table at `0x364D570`, 12 byte entries {int fps, float 1/fps, float max dt 1/15}: 60, 30, 60, 120, 144, 240, 360, 20 | high |

There is **no tick counter** next to the flags like Nioh's `G+0x610`. Nothing in the root update counts frames.

### Latch (the Nioh 0x89B6EC analog), inlined in the root update `0x3371c80`

`0x3371c80` is the root's per frame update (one caller, `0x34c0ead`). It holds the game state stack update (`0x3525050(root+0x578)` at `0x3372215`) and passes `xmm6 = root+0x68` to the subsystem updates. Near its start:

```
0x3371d50  mov  r9d, [rbp+0x56c]        ; requests
0x3371d5b  mov  r8d, 5                  ; five bits
0x3371d61  test r9, rcx                 ; rcx = 1 << i
0x3371d64  je   next
0x3371d66  mov  eax, [rbp+0x568]
0x3371d6c  test rax, rcx
0x3371d6f  je   set
0x3371d71  btr  rax, rdx                ; requested and on: turn off
0x3371d75  jmp  store
0x3371d77  bts  rax, rdx                ; requested and off: turn on
0x3371d7b  mov  [rbp+0x568], eax
...
0x3371d8c  mov  [rbp+0x56c], esi        ; requests cleared (esi = 0)
0x3371d92  movzx eax, byte [rbp+0x51]   ; then the fps tier request
```

Signature (starts at `0x3371d47`): `41 BC 01 00 00 00 41 8B CC 44 8B 8D 6C 05 00 00 33 F6 8B D6 41 B8 05 00 00 00 49 85 C9 74 1B 8B 85 68 05 00 00`

Init `0x3370c10` (root Initialize, references "SoundWorkerThread") clears both dwords with one store: `0x3370c70 mov qword [rsi+0x568], rbx` and `0x3370c77 mov byte [rsi+0x571], bl`.

### The game time getter (the Nioh FrameDtSetup zeroing analog)

`GetGameDt(bool scaled)` at **`0x3407fb0`**, 28 direct callers:

```
0x3407fb4  mov  rdx, [rip+...]          ; root
0x3407fbb  movss xmm1, [rdx+0x68]       ; dt
0x3407fc0  test cl, cl
0x3407fc2  je   return_dt                ; unscaled: real dt
0x3407fc4  mov  r8d, [rdx+0x568]        ; loop i = 0..4 over the flags
...                                      ; bit set (and not "bit 0 while +0x571") -> return 0.0
0x3407ffb  call 0x3402060               ; GetWorldTimeScale
0x3408000  mulss xmm1, xmm0             ; dt * world time scale
0x340800c  xorps xmm0, xmm0             ; stopped: 0
```

The same loop is inlined in about 100 more places (tool `prototype\re\stop_flag_consumers.py`, 90 functions). Typical use, `0x3430d40` (timers of `root+0x2bf80`, called from the root update): `t -= stopped ? 0 : root.dt * GetWorldTimeScale()`.

`GetWorldTimeScale` at `0x3402060` (70 callers) walks `root+0x16628 / +0x16638` to `w = [p+0x50]` (the same world object as `SetWorldPause` in `pause-research.md`) and returns the float `w+0x3e38`, or 1.0. That float is recomputed **every frame** by the world time controller `0x2b2a9b0` (sets `[w+0x3d90+0xa8] = 1.0` at `0x2b2aa3c` and writes the final slow motion or hit stop value at `0x2b2bfeb`), so writing it from outside does not hold. A variant `0x336ba00` returns 0 while byte `w+0x1ac64` is set. Not a usable lever, just context.

## Which bits the game uses

Every setter is an inlined "SetStop(bit, on)": it reads both dwords and flips the request bit only when the wanted state differs from the flag after the pending toggle. No setter function exists to call.

| bit | mask | set or cleared by | meaning (my reading) | confidence |
|---|---|---|---|---|
| 0 | 0x1 | **no writer found** | the "full" stop: also stops the system `0x347b4f0` (`root+0x165f8`, gated only by bits 0 and 1 through table `0x3bfa748`), and has its own `test 1` readers (`0x30ab7b6`, `0x33b2a54`, `0x343f73a`). Ignored while `root+0x571` is set | medium |
| 1 | 0x2 | **no writer found**, no single bit reader | like bit 0 but never ignored. **Free for us** | medium |
| 2 | 0x4 | system suspend and focus loss: `0x3329220`, `0x33293a0`, `0x332ef40`, `0x3334b30`, `0x33350d0`, `0x33358a0`, `0x33365e0`, `0x2d073e0`, `0x2d074f0`, `0x2d095d0`. Each "on" path also calls the pause screen `0x2de04a0` | the engine suspend pause | high |
| 3 | 0x8 | game state handlers (vtable slot owner in brackets): `0x34ec200` (CGameStateLostItem), `0x34fc4f0` (CGameStateTutorialReplayPause), `0x34ed480` (CGameStateExploreResult), `0x350c5a0` (CGameStateMirrorAccess), `0x34eb6e0` (CGameStateMissionResult), `0x34f6ff0` (CGameStateHandleFlow), plus `0x314db40`, `0x3153f30`, `0x3155260`, `0x3158a00`, `0x315a980` | "UI modal stops game time" | high |
| 4 | 0x10 | `0x29c6da0`, `0x29c8ee0` (vtable `0x3b20890` area), `0x2b2a160` (player side, called from the world time code) | a gameplay side stop | medium |

The handler to state mapping uses the vtable order in `.rdata`: each state vtable (slot 1 `mov al, ID; ret`, slot 2 returns the name) is followed by its handler vtable, and the setter functions sit in slot 3 or 5 of those handler vtables (pointers at `0x3c9e118`, `0x3c9e328`, `0x3c9e5e8`, `0x3c9e698`, `0x3c9f188`, `0x3c9f5a8`). `stop_flag_consumers.py` prints these pointers.

## How a DLL would freeze game time

Use **bit 1** (mask 2). The game never sets it, no reader tests it alone, every generic "stopped" test counts it, and the game's own toggles never touch it.

- Freeze: on the game's main thread (the hook's window subclass message, as for the v26 research), `if (!(flags & 2) && !(req & 2)) req |= 2`. The next root update turns the flag on.
- Release: the same toggle when the flag is on: `if ((flags & 2) && !(req & 2)) req |= 2`.
- Simpler and also safe from the main thread: set or clear bit 1 of `root+0x568` directly. The latch only flips bits that have a request, so a direct write sticks.
- Not from another thread with plain stores: the game's setters and the latch do non atomic read, modify, write on both dwords. From a worker thread use `InterlockedOr` / `InterlockedAnd` on `root+0x568` and accept a tiny race with the latch's store (only when the game flips another bit in the same frame).
- Crash safety: unlike a counter there is nothing to "take back". The hook must clear bit 1 on lease loss, on unload and on any save or load screen.

## Proposed live test

Read only first, a watcher like `worldpause_watch.py`:

1. Log on every change: `root+0x568`, `root+0x56c`, byte `root+0x571`, byte `root+0x50`, floats `root+0x68`, `root+0x6c`, the world scale `w+0x3e38` and byte `w+0x1ac64` (`w` by the `SetWorldPause` chain), and the game state stack (`state_stack.py`).
2. Go through: the save load from the title, Trost wall gameplay, the pause menu (expect no change), a focus loss of the game window (expect bit 2), a tutorial popup or replay, a mission result screen (expect bit 3), a cutscene and a talk scene (does anything set bits 0, 1 or 4?).
3. If bit 1 is ever seen set by the game, stop and report: then it is not free.

Then the write test (needs a hook build that runs code on the main thread, like the v26 research hook):

4. Set bit 1 on the Trost wall in gameplay. Measure `prototype\dev\stillness.py` before, during 10 s, and after clearing. Watch what still moves: characters, idle animation, cloth, sky, particles, the HUD clock and quest timers.
5. Also try bit 3 in the same way (the "UI modal" stop the game itself uses), and compare.
6. Expected outcomes: (a) the world freezes fully, then this is the menu free talk pause. (b) Only timers and events stop while characters keep moving, then this block alone is not enough and the next lever is `0x3407fb0` callers versus the unit update's own dt (find what the unit and animation update takes as dt). Either result goes into this file.

## What was tried and did not match (for the record)

- Nioh byte signatures (latch `48 8D 51 08 41 B8 06 00 00 00`, StopFlagSet `48 83 EC 28 8B C1 48 8B 0D ...`) and loose variants with any offsets and counts: 0 hits. The block is coded differently in this build.
- The way in that worked: the focus loss code at `0x332FC80` reads `[root+0x568]` with a five step bit loop (`0x332fed7`), which led to the writers of `+0x56c` and to the latch in the root update.

## Tools written this round (all static, read only, in `prototype\re\`)

- `root_field_users.py` every read and write of `root+lo..hi` through a register loaded from the root global, per offset.
- `disp_writers.py` every instruction with a given disp32 (any base), writes only by default.
- `multi_dis.py` several disassembly ranges or whole functions in one run (loads the exe once).
- `stop_flag_consumers.py` every reader of `root+0x568` with its function, callers and vtable slots.
