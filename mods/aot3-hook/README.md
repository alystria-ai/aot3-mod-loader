# AOT3 Hook

The general hook for Attack on Titan 3 (PC, Steam), a plugin of AOT3 Mod Loader. It is one file, `plugins\aot3_hook.dll`. Other mods build on it, it does nothing you can see by itself.

Version 30, made for the Steam build of December 2026 (AOT3.exe sha256 `7025ed92 3ee5561d ...`). Up to v27 AOT3 Hook was the `dinput8.dll` itself. From v28 AOT3 Mod Loader is the `dinput8.dll`, and the hook is one of its plugins.

## What it does

- **Keeps the game running in the background.** The game normally pauses and stops reading input when its window loses focus. The hook removes that pause, so you can alt tab to a guide or a chat window and the game keeps going. Four small code patches do this. Each one first checks the game build (PE time stamp, entry point, sections) and a 32 byte signature of the stock code around it (the "patch spot", bytes taken from the Steam build of 7 Dec 2026, the changed bytes themselves left out), then that the changed bytes are the original ones (or already ours). If anything differs it skips itself with a log line that names the spot, so a game update cannot be damaged by it. In a new game version the hook first looks for the same places (see "A new game version"). The check is per patch and not over the whole file: another mod that patches `AOT3.exe` in place (Infinite ODM Gas, the ultrawide patch) changes the file hash but usually not these places, so the patches keep working, and a mod that rewrote the code around one patch switches off only that patch. The hook exports `AOT3Plugin_EarlyLoad`, so AOT3 Mod Loader loads it before the game runs and the patches are in place in time.
- **Leaves your mouse and keyboard alone.** The game keeps its own mouse and keyboard settings and its own cursor handling. While the game window is in front, the mouse stays inside the game window exactly as in the unmodded game (the hook once switched the game's own cursor clip off, so the mouse could cross into a second monitor. That is fixed since the 12 Dec 2026 build). Only while the game is NOT in front does the hook act: it blanks the real keyboard and mouse for the game, tells the game its keyboard and mouse still answer (the game checks them every frame and would stop reading them otherwise), releases a cursor clip and ignores the game's cursor centring, so the game running in the background never holds your mouse.
- **Gives mods a safe input channel.** Mods can press game keys through a shared memory block (`Local\AOT3KeyInject`) or the exported `AOT3Hook_SetKey`, without moving windows or touching your mouse. The hook gets the game's DirectInput object from the loader (`AOT3Plugin_DirectInputCreated`) and wraps the keyboard and mouse.
- **Hides keys from the game on request (since v25).** While a mod menu or text prompt is open, a mod can ask the hook to hide Esc, Enter, Up and Down from the game, so pressing Esc to close a mod menu no longer opens the game's pause menu. See "Blocked keys" below.
- **Exports a tiny API** for plugins and tools:

| Export | Meaning |
|---|---|
| `int AOT3Hook_Version()` | 30 |
| `int AOT3Hook_IsGameForeground()` | 1 when the game window is in front |
| `int AOT3Hook_SetKey(int scanCode, int down)` | press (1) or release (0) a DirectInput scan code |
| `HWND AOT3Hook_GameWindow()` | the game window |
| `int AOT3Hook_KeyBlockActive()` | 1 while a tool holds a fresh key block (keys are being hidden), else 0 |

Moved out in v28: plugin loading (AOT3 Mod Loader does it, from `plugins\`, no longer `aot3mods\plugins\`) and lip movement (the AOT3 AI plugin, `plugins\aot3_ai.dll`, part of AI Companions, with the same `Local\AOT3Hook_Lip` block and `AOT3Hook_LipSupported` export).

## Install

1. Install Mod Loader (`dinput8.dll` beside `AOT3.exe`).
2. Close the game. Copy `aot3_hook.dll` into the `plugins` folder beside `AOT3.exe`.
3. Start the game as usual.

It writes a log, `aot_bg_mod.log`, and a status file, `aot3_hook.status.json` (build match and the state of each of the four patches, AOT3 Support reads it), beside the exe. The first line says `AOT3 Hook v29 loaded (plugin of AOT3 Mod Loader ...)`, and lines `key block ready` and, once the game asks for DirectInput, `CreateDevice wrapped` follow.

## Settings (optional)

Create `aot3hook.ini` beside the exe:

```ini
[hook]
background=1
```

`background=0` brings back the normal pause on focus loss. `input_background=1` forces the game's keyboard and mouse to the background level (the way v28 before the 12 Dec 2026 fix did it). Leave it off for normal play. A test rig that drives a game on a screen nobody looks at can use it. (`lips=1` in the same file is read by the AOT3 AI plugin. Plugin loading is switched in `plugins\aot3_modloader.ini`.)

## Blocked keys (hook API for other mods)

A tool hides real keyboard keys from the game through a named file mapping, `Local\AOT3Hook_KeyBlock`, 288 bytes, little endian:

| Offset | Size | Meaning |
|---|---|---|
| 0 | 256 bytes | the mask, one byte per DirectInput scan code, nonzero means hide this key from the game |
| 256 | int64 | heartbeat, Unix time in milliseconds, renewed by the tool every 250 ms or so |
| 264 | int32 | layout, must be 1 |
| 268 | 20 bytes | reserved, zero |

Rules:

- The mask only counts while the heartbeat is at most 2000 ms away from the current time. A tool that crashes or is killed therefore can never leave keys blocked. Heartbeat 0 means nobody is blocking.
- The hook applies the mask to the keyboard data it hands the game (`GetDeviceState` and `GetDeviceData`). Only real keys are hidden. Keys put in through `Local\AOT3KeyInject` or `AOT3Hook_SetKey` are never blocked, so test tools keep working.
- A key that was hidden when it went down stays hidden until it is released, even if the mask is cleared in between. Closing a menu with Esc therefore cannot let the game see the Esc that is still held. A key that went down before the mask turned on still gets its release, so the game never sees a stuck key.
- Scan codes: Esc `0x01`, Enter `0x1C`, numpad Enter `0x9C`, Up `0xC8`, Down `0xD0`.
- The mapping is created by the hook when the game starts, and by the first tool that asks for it if the game is not running yet. Both open the same one. Any tool may write it. A tool should add its keys to a fresh mask, put them back when another tool cleared them, and not clear a mask another tool still renews (the heartbeat changes without it). The AOT3 Overlay writes the five above while a menu or a text prompt is open, the AOT3 Menu adds Left, Right, Page Up and Page Down.

The AOT3 Overlay is the first user: it blocks the keys while a menu or prompt is open and clears the block 0.3 s after it closes.

Python writer, as the Overlay does it:

```python
import mmap, struct, time
m = mmap.mmap(-1, 288, tagname="Local\\AOT3Hook_KeyBlock")
m[0x01] = 1                                   # hide Esc
struct.pack_into("<i", m, 264, 1)             # layout
struct.pack_into("<q", m, 256, int(time.time() * 1000))   # heartbeat, repeat every 250 ms
# when done, clear the heartbeat and the mask:
struct.pack_into("<q", m, 256, 0)
m[0:256] = bytes(256)
```

## Uninstall

Delete `plugins\aot3_hook.dll` (and `aot3hook.ini` if you made it). Nothing else in the game is changed, and saves are never touched.

## For mod authors

The source is in `src\` (C++, built with Visual Studio 2022: run `src\build_hook.bat`, it leaves `aot3_hook.dll` in this folder). `src\hook_sites.h` (the patch spot table) is generated from the stock exe by `prototype\re\make_sites.py`, and `src\siteguard.h` is shared with the AOT3 AI plugin (the two copies are identical, a test checks it). Depend on the hook by checking that `AOT3Hook_Version()` returns 28 or more for the plugin form, 25 or more for the key block, or that the shared memory block exists.

Developer tests live in the source repository.

## A new game version

A small game update usually only moves code. When the exe is not the known build, the hook searches the game's code in memory for the known functions. It does this at every start and never takes an address from a file. It takes about 10 ms, and 50 to 80 ms at the first start after Windows started, when the exe still has to come from the disk. The result also goes into the data folder (`found-sites-<build>-<table>.txt`) for AOT3 Game State and AOT3 Voice, which check it against the running game. The AOT3 AI plugin does the same search for itself.

- A function counts only when its whole body is the same (addresses in it aside) and it exists exactly once. An address of game data counts only when several places in the code agree on it, and one contradiction switches off what depends on it.
- Everything that writes to the game or calls into it also needs two independent confirmations by its neighbours in the code, and at least nine of ten known functions found with no contradiction anywhere. A bigger update therefore switches those parts off until a mod update, as before.
- If the code cannot be read before the game runs (an encrypted exe), the hook looks once more a few seconds later.
- The log says in plain words that the mods adapted, how many functions were found and what stays off. `aot3_hook.status.json` has `adapted`, `functions_found` and `functions_known`.

The table (`src\find_table.h`) is generated by `prototype\re\make_sites.py`, the search is `src\sitefind.h`, the result file is `src\foundsites.h`. On the known build none of this runs.

## Known limits

- Windows only, the Steam build listed above. Another game build still loads (log line `build check: AOT3.exe is another game build`), and the patches whose places are found for certain in it are used, the others skip themselves. A patched exe of the same build keeps the patches whose spots are unchanged.
- Another mod's `dinput8.dll` goes into `plugins\` as it is, AOT3 Mod Loader runs it (see its README).
- The key block hides keys from DirectInput only. If the game ever reads Esc through window messages as well, those are not blocked (the game reads its keys through DirectInput, and live test L3 checks that Esc no longer reaches the pause menu).
