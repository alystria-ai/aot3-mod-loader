# Pause the world while the player talks: research, 8 Dec 2026

Goal: the game freezes while the player talks to a character and resumes when the talk ends. Full game build sha256 7025ed92 only.

## 1. The game's own pause menu (CHOSEN)

- An injected Esc (hook input block, `prototype\inject_key.py esc`) opens the pause menu with the game in the background. A second Esc (Back) closes it.
- Stillness, game window only, `prototype\dev\stillness.py` (mean absolute grey level difference between frames 0.5 s apart, and the share of pixels changing by more than 12 levels):

  | state | mean | changed |
  |---|---|---|
  | Trost wall, playing | 2.2 to 4.0 | 0.023 to 0.030 |
  | pause menu open | 0.03 to 0.12 | 0.0000 to 0.0034 |

  The remaining change under the menu is the menu's own particle shimmer. Clouds and idle animations stop. Pictures: `prototype\shots\full\pause_menu_*.png`, `pm1.png`.
- The menu blurs and darkens the scene and draws its ring of rows in the middle. The AOT3 Overlay is a separate topmost window, so subtitles and the text box draw on top of it (live check below).
- Risks and how they are handled (`mods\aot3-gamestate\talkpause.py`):
  - Esc is a toggle. The pause is only tried while Game State reads gameplay (fresh reading), never when the pause menu already shows, with one Esc and then a screen check. Resume reads the screen first and presses Esc only on the top level pause menu (three of its eight row words read by OCR, the highlighted row is often not read). If the player closed the menu or opened a page of it, nothing is pressed.
  - The player's own keys: while paused, the hook key block (v25) hides real Esc, Enter, numpad Enter, Up and Down from the game. Injected keys are never blocked, so the pause can still close the menu.
  - Crash safety: Game State runs a lease (beat twice a second from the talk service, resume after 2 s without one) and a 180 s cap. If Game State itself dies, the game is left in its normal pause menu, and the key block heartbeat runs out after 2 s, so the player's Esc closes it. Nothing in game memory is ever written.
  - While paused, Game State keeps its last gameplay reading (`talk_paused: true` in `/state`), so the brain and Events do not see a menu, and vision keeps the last gameplay picture.

## 2. A time scale or pause flag in memory (NOT FOUND, not usable)

- Strings in the full exe (`prototype\re\pause_strings_full.py`): no game speed, time scale, hit stop or slow motion names. Only shader and cloth names (`DeltaTimeReal`, `ShaderDeltaTimeScaler`, `FreezeAllCloth`...) and the two state names.
- Memory diff over three pause cycles (`prototype\re\pause_diff.py`, snapshots R1 P1 R2 P2 R3 P3 of all writable memory, 9.25 GB each, values equal in every running snapshot, equal in every paused one, and different between the two): 50,118 dwords. In the exe image only one: `exe+0x3f2e0e8` (0 running, 3 paused), written by six instructions in 0xd6eec0 to 0xd722a1 and never read RIP relative (a UI value). On the heap: UI fades, layer lists, menu tables. No float that is 1.0 while running and 0.0 when paused in any long lived object, no boolean in a game manager. Results in `scan\pause\diff_full.txt` (dev only, large).
- Static reading: pausing is a game state, not a value. Game states are classes with an id method and a name method:

  | class | vtable rva | id |
  |---|---|---|
  | CGameStatePause | 0x3c9f500 | 0x24 |
  | CGameStatePauseOnly | 0x3c9f3d8 | 0x25 |

  Their factories are registered by id in a table at `[manager + 0x38] + id * 8` (code at 0x3524cb0). The Pause state's enter method (0x34f31d0) only starts its menu sub state machine and saves `[exe+0x3F9AF98] + 0x1fc8`. The world stops because the state machine does not run the in game state under it, not because a flag is set. Freezing through memory would mean building a state object and pushing it by hand: far too invasive, and not "one value".
- `CGameStatePauseOnly` (id 0x25) looked like the same pause without the menu (its enter method 0x34f21d0 has no UI call, but its sub state calls the pause screen 0x2de04a0). That would be the ideal talk pause (tested in 2b below: it still draws a one row menu, and leaving it by Pop wedges the game). What requests it was not found (the id appears as an immediate in many unrelated UI switch calls). Lead for later: find the code that reads the factory table (`call [rax + rcx*8]` after `mov rax, [rcx + 0x38]`), then its caller's requested id field, then who writes 0x25 there (perhaps the Steam overlay or a controller disconnect). Open ended RE, Opus medium if ever started.
- The focus loss path patched by the hook (state 5 to 11 at 0x332FE8E) ends in 0x2de04a0, which opens the pause menu UI. So the original "pause on focus loss" is the same pause menu, not a separate freeze.

## 2b. CGameStatePauseOnly, the world pause function and a hook test (8 Dec evening): NOT usable, nothing shipped

Static reading of the two pause states, then two live tests on the Trost wall with a test build of the hook (v26, kept as research in `prototype\focusmod\v26-research\`, never shipped). Result: there is no menu free pause. The pause menu method above stays the only one.

What was found (static, exe sha256 7025ed92):

- `CGameStatePauseOnly` (vtable 0x3c9f3d8, constructor 0x34f2220) runs a sub state machine at +0x10 (handler vtable 0x3c9f420 slot 1, 0x34f2090). Entering sub state 1 calls `0x2de04a0([g + 0x1fc8])` and `SetWorldPause(1)`, leaving it calls `SetWorldPause(0)`. `CGameStatePause` calls the same `SetWorldPause` (0x34f308e) and adds its full menu.
- `SetWorldPause(bool)` at **rva 0x336a900** walks from the save root `[exe+0x3F675D8]`: `n = [root+0x16628]`, `arr = [root+0x16638]`, entry `arr + n*16 - 16` (valid when byte +9 is not 0), `p = [[[entry] + 0x10]]`, `w = [p + 0x50]`, and sets three bytes: `[[w+0x3e58] + 0x318]`, `[[p+0x80] + 0x39eba]`, `[[w+0x3e50] + 0xa0]`. Resume writes 0 and clears bit 0x10 of `+0xf0` in the animation component of the scene objects with flag 4 at `+0x1f4`.
- `0x2de04a0` is the pause screen itself (also called by the focus loss suspend path, 0x3329503 and 0x332feb1). It is what draws the blurred backdrop and the ring of rows.
- The **game state manager** is part of the root: `root + 0x578`. `+0x38` factory table (82 ids, id 0x24 factory 0x602640, id 0x25 factory 0x6026c0), `+0x48` stack depth, `+0x58` stack array, `+0x68` request queue count, `+0x78` queue (24 byte entries: op 0 push, 1 pop, 2 change, state pointer, flag), `+0x18` spin lock. Request functions with no callers in the exe (every real request is inlined): Push(manager, id, flag) 0x3525990, Pop(manager) 0x3525ad0, Change(manager, id) 0x3525bd0. A state's vtable slot 1 is `mov al, ID; ret`, slot 2 returns its name. Read only tool: `prototype\re\state_stack.py`.
- Live, read only: in town the stack is `[0x3 CGameStateIngame]`. Esc queues a push and the stack becomes `[Ingame, 0x24 CGameStatePause]`, Esc again pops it. The three world bytes read `[1, 1, 1]` while the pause menu is open (watcher `prototype\re\worldpause_watch.py` during the L7 round, 17:29, `prototype\state\worldpause_watch.log`).

Live test 1, `SetWorldPause(1)` alone (hook called it on the game's main thread, 18:09): the call took (three bytes 1, back to 0 on resume, no menu), but **the world did not stop**. Stillness during the "freeze" was 4.77 mean, 0.118 changed (before 3.76, 0.039). Characters, the sky and Pixis's face kept moving, the ground flickered. The bytes are only part of the pause. The real freeze comes from the pause state sitting on top of the in-game state, which is then not updated.

Live test 2, pushing `CGameStatePauseOnly` with Push(manager, 0x25, 0) on the main thread (18:20): the stack became `[Ingame, 0x25 CGameStatePauseOnly]` in about 50 ms and the world stopped (stillness 0.48 and 0.008, before 6.05 and 0.170). But:

1. **It is not menu free.** PauseOnly draws the pause screen with a single row, "Close Menu", and the Confirm and Back hints, over a darkened, blurred backdrop in which the characters were not drawn at first (pictures `prototype\shots\full\worldpause\frozen_*.png`). It is a reduced pause menu, not "no menu".
2. **Pop leaves the game wedged.** Pop(manager) removed the state from the stack, but its exit did not run: the one row pause screen stayed on screen, the world bytes stayed 1, the picture stayed still, and from then on Esc no longer opened the real pause menu (`after_*.png`, `wp_after_now.png`, `wp_rec*.png`). A real Esc and Back cleared the world bytes once but not the screen. The game had to be ended (it sat frozen on that screen, no save was being written, the save folders were not touched by it; the only save file written in this session is `COMMONSAVE` at 18:19:04, which the game writes itself while loading the save on Continue).

So the only clean way out of PauseOnly is its own "Close Menu" (an Enter while it is on top), which keeps a menu on screen during the talk. A real menu free freeze would need a code patch: push PauseOnly with its screen call (0x2de04a0 at 0x34f20a2) skipped, and leave through its own exit sub state instead of Pop. That is a game code patch in a state machine, too invasive for now. Lead for later, Opus high.

Thread facts learned (useful for any later hook work): the game reads DirectInput on a worker thread of its task pool (start `exe+0x17195e0`), not on the main thread. The main thread (start `exe+0x1706cfc`, about 167 s of CPU in 3 minutes) owns the window and runs the main loop. A hook can run code on it by subclassing the window (class "AOT3") and posting a registered message. Tool: `prototype\re\thread_info.py`.

## 3. Hook level frame delay (NOT TRIED)

Holding the game's update thread would also stop its window message loop (the window would turn "not responding") and its rendering, and gives no clean way to keep audio and the overlay right. Not needed, since method 1 works without touching code or memory.

## Result

Method 1, built: Game State `POST /pause`, `/pause/beat`, `/resume`, `GET /pause` (`talkpause.py`, tests `test_talkpause.py`), AI Companions setting `pause_world` "Pause the game while you talk" (off by default, page Replies and voice), keeper `aot3_pause.py` (tests `test_pause.py`), wired in `aot3_talk.py` (F6, F7, F10 and voice activation, never for speak up or street scenes). The hook was not rebuilt (v25 already has the input block and the key block).

## Live proof, 8 Dec 2026, Trost wall, DISPLAY9, Low, muted

| check | result |
|---|---|
| Game State `POST /pause` with beats | paused in 2.3 s, stillness 0.04 to 0.13 (before 2.6 to 4.2), `/state` kept `screen: gameplay` with `talk_paused: true` |
| `POST /resume` | menu closed in 1.3 s, stillness after 3.2 to 5.1 (motion back) |
| Watchdog (pause, no beats) | closed by itself 3.4 s after the pause (2.0 s lease plus the close), log `watchdog: no beat for 2.0 s` |
| Full talk, setting on, `POST 8798/type` to Armin | pause on 1 s after the reply (3.2 s after the call), held through Armin's voice and Mikasa's group line, off 2 s after the last voice (17.2 s). Stillness during the voice 0.06, after 4.4. The overlay answered all 65 health polls. Setting set back to off |
| Subtitle and text box over the menu | `prototype\shots\full\pause\sub_over_pause.png`, `prompt_over_pause.png` |
| Key block | hook log `key block on, 5 keys: 0x01 0x1c 0x9c 0xc8 0xd0` for the length of each pause, `off` after |

Found on the way and fixed: Windows OCR takes one recognition at a time per process, so the pause's own screen reads now share a lock with Game State's screen loop ("Another RecognizeAsync operation is already running"). Game State now also holds its last gameplay reading while a pause or resume is under way, not only while paused.

Dev tool caveat, not a player issue: `prototype\dev\grab_game.py` (PrintWindow on the AOT3 Overlay window) wedged the overlay twice while the game's pause menu was open (its Tk timers stopped, HTTP answered 503 "the overlay did not answer in time", restarting the overlay fixed it). Reproduced with the pause menu opened by a plain injected Esc, without Game State, so it is the grab, not the talk pause. Without grabs the same prompt round trip over the pause menu stayed healthy. For grabs during a pause use `stillness.py` (game window only) or one grab with no text box open.

Not tested live (the rules of this job allow input only through the hook): a real Esc or Enter during a pause. The key block itself was proven with real keys in live round L3.

## Tools added

- `prototype\re\pause_diff.py` snap, diff and peek of all writable memory.
- `prototype\re\rip_any.py` every RIP relative instruction that addresses an RVA (any opcode).
- `prototype\re\vt_of_method.py` vtables holding a method, with a short disassembly per slot.
- `prototype\re\state_requests.py` code that passes a given state id to a call, grouped by target.
- `prototype\re\pause_strings_full.py` time scale and pause strings in the exe.
- `prototype\dev\stillness.py` how much the game picture moves (PrintWindow, read only).
- `prototype\re\worldpause_probe.py` the three world pause bytes and the bond points (read only).
- `prototype\re\worldpause_watch.py` logs the world pause bytes and Game State's `/pause` on every change (read only).
- `prototype\re\state_stack.py` the game state stack, by id and name (read only).
- `prototype\re\thread_info.py` the game's threads with CPU time and start address (read only).
- `prototype\re\vt_static.py`, `factory_reader.py`, `table_calls.py`, `state_push_sites.py`, `disp_users.py` static search tools of this round.
- `prototype\dev\worldpause_live.py` and `worldpause_recover.py` drove the v26 research hook (need `prototype\focusmod\v26-research\dinput8_v26.dll` installed, never for players).

## 4. The engine stop mask (9 Dec 2026): FOUND statically, built, live proof pending

Following the Nioh 3 recipe (six request counters latched into stop flags) by structure, a static search found AOT3's version in `analysis\freeze-counters-aot3.md`: a 5 bit stop mask at `root+0x568` (`root = [exe+0x3F675D8]`), toggle requests at `root+0x56c`, latched once per frame in the root update (0x3371c80). While any bit is set, `GetGameDt` (0x3407fb0) and about 100 inlined copies return a game time step of 0. Bit 2 is the focus loss suspend, bit 3 the UI modal states (mission result, tutorial replay), bit 4 a gameplay stop. Bits 0 and 1 have no writer in the exe, and bit 1 has no reader of its own, so bit 1 is free for a mod. The pause menu does not use this mask, which fits the earlier memory diff (section 2).

Built (not yet proven in the game):

- The AOT3 AI plugin (`mods\aot3-ai-plugin`, `plugins\aot3_ai.dll` under AOT3 Mod Loader) sets and clears bit 1 on the game's main thread (window subclass, posted every 100 ms), only when the sha256 of AOT3.exe is the 7 Dec build, only while a tool's heartbeat in `Local\AOT3AI_Freeze` is at most 750 ms old. Rules in `src\freezectl.h`, tests with a fake mask in `src\test_freezectl.cpp` (`test_pause.py`): only bit 1 is ever written, never without the game root, the watchdog clears it within 850 ms, a bit lost to a game write is put back, and after a release it is kept clear for 2 s.
- `talkpause.py` tries the freeze first through `FreezePause` and falls back to the pause menu. It is off by default (`PREFER_FREEZE = False`) until the live check below passes. `AOT3_FREEZE_PAUSE=1` turns it on for Game State in that check.
- Live tool `prototype\dev\freeze_live.py`: `watch` (read only log of the mask), `hold SECONDS --shots PREFIX` (stillness before, during and after, then the heartbeat stops and the watchdog is timed).

Open (live, not run on 9 Dec): on the Trost wall, `freeze_live.py watch` through a load, gameplay, the pause menu and a focus loss (bit 1 must never be set by the game), then `freeze_live.py hold 10`. Pass means stillness near the pause menu values (mean under about 0.2) with no menu on screen, motion back after, and `released_after_s` under 1. If only timers stop and characters keep moving, this mask alone is not enough (see the freeze document, outcome b), and the pause menu stays the method.
