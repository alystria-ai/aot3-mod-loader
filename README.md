# AOT3 Mod Loader

A mod loader and framework for Attack on Titan 3 (PC, Steam). It loads plugin DLLs, `.asi` mods and file mods, and gives mods the parts they would otherwise each build themselves: the state of the game, events, hotkeys and a hook. By itself it changes nothing in the game.

**[Download on Nexus Mods](https://www.nexusmods.com/attackontitan3/mods/13)**. Players need only that download, it has everything built and brings its own Python.

## What it gives mods

| Folder | What it does |
|---|---|
| [`mods/aot3-modloader`](mods/aot3-modloader) | The loader (`dinput8.dll`): plugins, `.asi` mods, file mods served over the game's own files, one more mod's `dinput8.dll`, and the Mod Loader window |
| [`mods/aot3-hook`](mods/aot3-hook) | The game keeps running in the background, keys can be sent to it and held back from it |
| [`mods/aot3-launcher`](mods/aot3-launcher) | Starts the mods' helper programs with the game and stops them when it ends |
| [`mods/aot3-gamestate`](mods/aot3-gamestate) | Reads the state of the game (mission, area, people, Titans, camera) and serves it over local HTTP |
| [`mods/aot3-events`](mods/aot3-events) | Turns changes of that state into events: calm moments, new areas, battles |
| [`mods/aot3-hotkeys`](mods/aot3-hotkeys) | Hotkeys and controller buttons that players can change, shared by all mods |
| [`analysis`](analysis) | Notes on the game itself: the world time scale, the stop flags, the pause menu |

## Making a mod for it

Start with [For mod authors](mods/aot3-modloader/README.md#for-mod-authors), then the README of the part you want to use. Settings, an in game menu and an overlay are in [AOT3 Menu Creation](https://github.com/alystria-ai/aot3-menu-creation).

## Building and contributing

See [BUILD.md](BUILD.md) and [CONTRIBUTING.md](CONTRIBUTING.md). Faults and ideas go into the [issues](https://github.com/alystria-ai/aot3-mod-loader/issues).

## Licence

You may read and study the code, change your own copy, and publish mods that require this one. Copying the code into other projects needs permission. The full text is in [LICENSE.txt](LICENSE.txt), the work of others in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

This is a fan project and has no connection to Koei Tecmo or the owners of Attack on Titan.
