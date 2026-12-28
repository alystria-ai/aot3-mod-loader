# Building

## The three DLLs

You need Windows and Visual Studio 2022 Community with the C++ tools. With another edition, change the path of `vcvars64.bat` in the `.bat` files. Each DLL gets its name and its version from `aot3-modloader\src\version.rc` and the mod's `release.json`, so rebuild a DLL after its mod's version changed. The same sources and the same Visual Studio give the same bytes. Then run:

| Run | Makes |
|---|---|
| `mods\aot3-modloader\src\build_modloader.bat` | `mods\aot3-modloader\dinput8.dll` |
| `mods\aot3-hook\src\build_hook.bat` | `mods\aot3-hook\aot3_hook.dll` |
| `mods\aot3-launcher\src\build_launcher.bat` | `mods\aot3-launcher\aot3_launcher.dll` |

Everything else is Python 3.12 and needs no build. The packages are in the `python` line of each mod's `release.json` (numpy and Pillow).

## Trying your change in the game

1. Install [the Nexus download](https://www.nexusmods.com/attackontitan3/mods/13). It brings the Python runtime and the tables below.
2. Close the game and copy your files over the installed ones: Python files to `aot3mods\mods\<mod>\`, `dinput8.dll` beside `AOT3.exe`, the two other DLLs to `plugins\`.
3. Start the game. `aot3_modloader.log` beside `AOT3.exe` says what was loaded.

## What is not in this repository

- `kind_genders.json`, `mission_stages.json`, `mission_text.json`, `name_ids.json` and `titan_kinds.json` of `aot3-gamestate`. They are made from the game's own data. Take them from the download (`aot3mods\mods\aot3-gamestate`).
- The bundled Python runtime.
- `exe_sites.py`, `found_proofs.py`, `hook_sites.h` and `find_table.h` are here, but the tool that makes them from the game's exe is not.

## Tests

`python run_tests.py` runs all of them, `python run_tests.py overlay focus` the files with these words in their path. Tests that need the game's exe, its tables or a built DLL are skipped or fail without them.

[AOT3 Menu Creation](https://github.com/alystria-ai/aot3-menu-creation) uses the test helpers of this repository: clone both next to each other.
