# AOT3 Mod Loader

The source of [AOT3 Mod Loader](https://www.nexusmods.com/attackontitan3/mods/13), the base the AOT3 mods stand on, for Attack on Titan 3 (PC, Steam). Version 1.0.34.

To play, take the download from Nexus Mods. It has everything built and brings its own Python. This repository is for reading, for mod authors, and for reporting faults.

| Folder | What it is |
|---|---|
| `mods/aot3-modloader` | the loader (`dinput8.dll`, C++ in `src`): plugin DLLs, .asi mods, file mods, and the Mod Loader window. **Mod authors start with its README** |
| `mods/aot3-hook` | the general hook: the game keeps running in the background, keys can be sent and blocked |
| `mods/aot3-launcher` | starts the mods' helper programs with the game and stops them when it ends |
| `mods/aot3-gamestate` | reads the state of the game and serves it over local HTTP |
| `mods/aot3-events` | turns changes of that state into events |
| `mods/aot3-hotkeys` | hotkeys, shared by all mods |
| `analysis` | notes on how the game keeps time: the world time scale, the stop flags, the pause menu |

**Left out:** tables taken from the game's own data (mission, name, person and Titan tables that `aot3-gamestate` reads) and the bundled Python. Both are in the Nexus download.

**Building:** Visual Studio 2022 with the C++ tools, then the `build_*.bat` in each `src` folder.

The menu, settings and overlay are in [aot3-menu-creation](https://github.com/alystria-ai/aot3-menu-creation).

**Licence:** you may read and study the code, change your own copy, and make mods that require this one. It is not open source, copying it into other projects needs permission. See `LICENSE.txt`, and `THIRD_PARTY_NOTICES.md` for the work of others.

This is a fan project and has no connection to Koei Tecmo or the owners of Attack on Titan.
