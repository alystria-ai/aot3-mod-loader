# AOT3 Mod Loader

A small, general mod loader for Attack on Titan 3 (PC, Steam). It is one file, `dinput8.dll`, placed beside `AOT3.exe`, plus a `plugins` folder. It loads DLL plugins and `.asi` mods, and it can run another mod's `dinput8.dll` for it, so mods that all want that one file name can live together. By itself it changes nothing in the game.

Version 1. It works with any build of the game, because it patches nothing.

## For players

Install: close the game, extract the download into the game folder (the folder that holds `AOT3.exe`), start the game as usual.

```
<game>\dinput8.dll        AOT3 Mod Loader
<game>\plugins\           plugin DLLs go here
```

Uninstall: delete `dinput8.dll` and the plugin files you no longer want in the `plugins` folder (all of the `aot3_*.dll` files to remove the AOT3 mods, and the `aot3mods` folder with them).

### What the Mod Loader download holds

The Nexus download is the loader plus the general parts the AOT3 mods stand on, the way a script extender is a base for other mods. By itself it changes nothing in the game.

```
<game>\dinput8.dll                      AOT3 Mod Loader (this readme)
<game>\plugins\aot3_hook.dll            AOT3 Hook: the game keeps running in the background, keys can be injected and blocked
<game>\plugins\aot3_launcher.dll        AOT3 Launcher: starts the helper programs of the installed mods with the game, stops them when it ends
<game>\aot3mods\mods\                   aot3-modloader, aot3-hook, aot3-launcher, aot3-gamestate, aot3-events, aot3-hotkeys
<game>\aot3mods\runtime\                the Python 3.12 that the mods run on
```

Game State (where the player is, who is near), Events (calm moments, area and task changes) and Hotkeys (rebindable keys and buttons) are services any mod can use. Two other downloads need this one: Menu Creation (a general menu, settings and overlay for mods) and AI Companions. A mod of your own that uses any of this lists Mod Loader under Requirements on its Nexus page. A mod that wants a helper program started with the game puts a `parts.json` into its folder under `aot3mods\mods` (see the readme of AOT3 Launcher).

### Another mod also ships a dinput8.dll

Only one file in the game folder can be called `dinput8.dll`. If another mod (for example THAIMOD, the Thai translation) comes with its own `dinput8.dll`, **put that file into its own folder under `plugins\dinput8\`** (see "Add other mods" above), or directly into the `plugins` folder as it is, without renaming it. AOT3 Mod Loader sees that it is another mod's dinput8 file and runs it at the moment it expects, so that mod keeps working. The other files of that mod go where its own instructions say.

Some mods take the folder of their own DLL as their home and look for their settings and data files there. A mod like that does not work from `plugins`, because its files sit beside `AOT3.exe`. Enhanced Sliders (Jiggle physics) is one (its log, `aot3mod.log`, then appears in `plugins`, with the line "there is no mods folder next to the game"). Use the file "for Mod Loader" on that mod's Nexus page, `enhanced_sliders.asi`, and leave it in the game folder with its other files. The loader decides the kind of a file from its exports, not from its name, so it is run as a foreign dinput8 proxy just the same.

If you install such a mod after AOT3 Mod Loader and let it overwrite our `dinput8.dll`, the other mod works but no AOT3 plugin loads (for the AI Companions that means no mods start with the game and the game pauses when it loses focus). AOT3 Support says so in one line, now with the name of the mod when it knows it: "Titan Shift replaced the dinput8.dll of AOT3 Mod Loader". The fix is the same as above: move that `dinput8.dll` into `plugins`, then extract the Mod Loader download again. Or close the game and double click **`Repair Mod Loader.bat`** in `aot3mods\mods\aot3-modloader`. It moves the other mod's `dinput8.dll` to where Mod Loader can run it (or parks it in `aot3mods\other-dinput8` when that mod cannot work beside the loader, or when a copy of it is already in a folder Mod Loader loads from, so it never loads twice) and copies Mod Loader back. It never deletes or overwrites a file, and adding `--check` only says what it would do. A `dinput8.dll` that is another loader for `.asi` files (Ultimate ASI Loader) is parked, because Mod Loader already loads `.asi` files itself. The Overview tab of the Mod Loader window shows this as a problem with a button that opens the folder that has the file.

The same file also tidies the game folder: a mod that was copied in together with its zip's own folder (`<game>\<Zip name>\plugins\X.dll`) is moved into place (plugins, scripts, aot3mods, next to `AOT3.exe`, or an `asset` folder as a file mod under `aot3mods\files`). Mod Loader does this a few seconds after its window opens too, and the Mods tab says "Mod Loader moved this mod here". It waits 30 seconds after the last write, never overwrites, and writes a journal (`aot3mods\modloader\tidy.json`) so that `Repair Mod Loader.bat --undo` can put the files back. Mods that change the same part of the game (StreamingBudget, Thunder Spear, VRAM Pool Fix and the pinned Stutter Reduction) get one warning line on their cards when two of them are there.

**Mods from Nexus and where they go** (checked on 14 Dec 2026 by reading their files, not by playing)

| Mod | Use this file | Where |
|---|---|---|
| Titan Shift (24) | the optional `.asi` file made for Mod Loader | `plugins\TitanShift.asi`, with its `TitanShift` folder beside `AOT3.exe` |
| First Person (64) | the zip as it is | `AoT3FirstPerson.asi` and its `.ini` in the game folder, next to `AOT3.exe` |
| Enhanced Sliders (12) | "for Mod Loader" | `enhanced_sliders.asi` in the game folder |
| Combat Uniform Early Unlock (26) | the optional `.asi` | `plugins\CombatUniformUnlock.asi` |
| Survey Squad (60), Combat Cloak Toggle (69) | the "Mod Loader" edition | the plugin DLL goes in `plugins` |
| THAIMOD (5) | as its page says | its `dinput8.dll` into `plugins`, its `asset` files stay in the game folder |
| Auto Just-Dodge (51) | the only file there | `plugins\dinput8\Auto Just-Dodge\dinput8.dll`, loads late, not yet proven in the game |
| Stutter Reduction (17) | the only file, version 1.0 | its `dinput8.dll` into `plugins`, Mod Loader runs its patch, see "Files that patch only when the game loads them" below |
| Opening, music and subtitle mods (movies) | the zip | the `.webm` files into `aot3mods\files\<Mod>\asset\mr\`, same names as the zip |

With a mod manager: if Vortex reports a file conflict on `dinput8.dll`, set AOT3 Mod Loader to load after the other mod, so our file wins, and copy the other mod's `dinput8.dll` into `plugins` by hand. Mod Organizer 2 does not place files in the game folder itself without its Root Builder plugin, so install the loader by hand there.

### Project Liberio (the Liberio Edition launcher)

Project Liberio (a free launcher for fan made editions, not on Nexus) looks into the game folder before it starts the A.O.T. 3 edition. Up to 1.2.9 it refuses to start, and since 1.2.10 it starts the game without any other mod loader on purpose, when it finds a file called `dinput8.dll` (or `dinput.dll`, `d3d9`, `d3d10`, `d3d11`, `d3d12`, `dxgi`, `ddraw`, `dsound`, `winmm`, `version`, `wininet`, `winhttp`, `xinput1_3`, `xinput1_4`, `xinput9_1_0`, `msacm32`, `msvfw32`, `binkw64`, `vorbisfile`) that is not from Microsoft, or an `.asi` file directly in the game folder, in `scripts` or in `plugins`. It only reads file names, so our `dinput8.dll` is enough for that. Our mods still work when you start the normal game.

The same Mod Loader file works under a second name that the game also loads and Liberio does not look at: `XAudio2_9.dll`. Close the game and double click **`Liberio Mode ON.bat`** in `aot3mods\mods\aot3-modloader`. It copies Mod Loader to `XAudio2_9.dll`, moves our `dinput8.dll` to `aot3mods\liberio-mode`, and moves the `.asi` files of `scripts` and `plugins` into `plugins\asi` (Mod Loader loads that folder too and Liberio does not look into it). Nothing is deleted. Another mod's `dinput8.dll` goes to where Mod Loader runs it. **`Liberio Mode OFF.bat`** puts everything back. Add the word `check` to the ON file to only see what it would do.

What it leaves alone and names: an `.asi` file directly in the game folder (First Person and Enhanced Sliders must sit there) and any other proxy such as a ReShade `dxgi.dll`. With one of those there, Liberio refuses (up to 1.2.9) or leaves Mod Loader out too (since 1.2.10), so take that file out while you play the Liberio Edition, or choose between the two. The ON file names it. Liberio leaves other mod loaders out on purpose, so an update of Liberio may stop this mode at any time. After you extract a Mod Loader or mod zip over the game folder, run the ON file again (an extracted zip brings `dinput8.dll` back, setup keeps updating `XAudio2_9.dll` while the mode is on). Status: `aot3_modloader.status.json` says `"entry": "XAudio2_9.dll"`. Liberio and our mods patch the same game, so a clash is possible. This was tested with Liberio 1.2.7 and not yet with 1.2.10 or newer, so tell us what you see.

### Add other mods

Several mods want the file name `dinput8.dll`, and only one such file can sit beside `AOT3.exe`. Keep the Mod Loader's `dinput8.dll` there, and let the Mod Loader run the other mods for you. You never need to copy another mod's `dinput8.dll` over ours. If you did, see "Another mod also ships a dinput8.dll" below.

**Where to put which file**

| File | Where | Notes |
|---|---|---|
| Another mod's `dinput8.dll` (any other name works too) | its own folder `plugins\dinput8\<ModName>\` (so two files called `dinput8.dll` never meet), or straight into `plugins\dinput8\` after renaming it | The mod's other files go where its own instructions say. |
| An `.asi` mod | `plugins\asi\`, `plugins\`, `scripts\` or the game folder | Loaded like a plugin. No `version.dll` ASI loader is needed. |
| A plain `dinput8.dll` put directly in `plugins\` | as before | Keeps running exactly as it always did: early, DirectInput not routed through it. THAIMOD works this way. |

**Switches.** Each outside mod shows in the Mods tab of the Mod Loader window (Ctrl+F10) as "other mod's dinput8.dll", with these choices. They count from the next game start.

| Switch | What it does |
|---|---|
| Switch off | The file is not loaded. The row says it is off and why. |
| Run late | The default for files in `plugins\dinput8\`. Loaded like a normal plugin a few seconds after the game started. Safe, but a mod that has to patch the game before it runs will not work this way. |
| Run early, chained | "Elevated" loading. The file is loaded before the game runs (inside the Mod Loader's own start) and the game's `DirectInput8Create` call is passed through it as well. Use it only for a mod that says it needs to be the game's `dinput8.dll`. |
| Default | Removes your choice. |

Your choice is written to `plugins\outside_mods.ini`, which you can also edit by hand:

```ini
[LoadMode]
plugins\dinput8\ThaiMod\dinput8.dll = early
plugins\dinput8\SomeFixer\dinput8.dll = late
```

A mod's author can ask for early loading without any action from you by shipping a manifest beside the DLL, named like the DLL with `.aot3.ini` (`dinput8.aot3.ini` beside `dinput8.dll`):

```ini
[AOT3Mod]
Name=My Mod
Load=early
```

Who decides, strongest first: a `-name` line in `load_order.txt` (off), your choice in `outside_mods.ini`, the manifest, the default of the place.

**Order.** Files are listed in this order: `plugins\*.dll`, then `plugins\dinput8\` (files, then one folder level below it), then the `.asi` files. Each group is sorted by name, and `load_order.txt` moves named files to the front (the Mods tab has Load earlier and Load later). Early chained files are called in that order. The first object that comes back is the one the game gets, so a mod that wraps DirectInput should come first. Every later chained file is called as well so its hooks are in place, and the extra object it makes is released. If one fails, the next one is used, and when all fail Windows answers as usual.

**Safety.**

- A crash inside another mod's code that the Mod Loader calls (its start code, its init call, its `DirectInput8Create`) is caught. The log says which file crashed and where, a small crash dump goes to `aot3mods\crashdumps\` (its name ends with the file name), and that file is left out for the rest of the session. The Mods tab shows it as failed. The game and the AOT3 mods go on.
- A second copy of the Mod Loader (an older version in `plugins\` or in `plugins\dinput8\`) is never loaded. The log and the Mods tab say "another copy of AOT3 Mod Loader (v1), skipped" and name the file to delete.
- A mod that loads `dinput8.dll` by a bare name and so reaches the Mod Loader again cannot loop. Its inner call goes straight to Windows.

**Files that patch only when the game loads them.** A mod whose `dinput8.dll` patches the game only when Windows loads it as the game's own import (Stutter Reduction, Nexus mod 17, is one) does nothing when a loader loads it, because its `DllMain` tests `lpReserved`, which Windows sets to NULL for every `LoadLibrary`. The Mod Loader runs the patch of exactly one such file, Stutter Reduction 1.0 (sha256 `907eed43...cabc42`, 154,112 bytes, listed in `PatchProxies` in `src\loader_rules.h`). It loads the file as any other (its C runtime starts once and its `DllMain` does nothing), then calls the two functions that `DllMain` would have called, at the file's base plus a fixed offset and with the game exe in `rcx`: first its gate (rva `0x1da0`, true only for the exact game build the patch was written for), then its patch (rva `0x16c0`), once, while the loader is still in its own `DllMain`. This only happens when the file runs early, which is the default for a file directly in `plugins`. In `plugins\dinput8\` it loads late and the status file says `needs-early`. The log line is `patch proxy: plugins\dinput8.dll (Stutter Reduction 1.0) gate said yes, patch applied to the game`, and `aot3_modloader.status.json` has `"effect": "patched"` (or `refused`, `failed`, `crashed`, `bad-image`, `needs-early`). A gate that says no changes nothing, as when another mod patched `AOT3.exe` first. Any other file or version of that mod is loaded as before and does nothing. Never put it next to `AOT3.exe`: it would replace the Mod Loader.

**The Mod Loader alone.** With no `plugins` folder (or one with no plugin files) and no `aot3mods` folder, `dinput8.dll` is only a pass-through to Windows' own DirectInput. It starts no thread and installs no crash handler, and it writes nothing but its small log and status file beside `AOT3.exe`.

### .asi mods

`.asi` mods (made for the Ultimate ASI Loader) are loaded from the game folder, from `scripts\` and from `plugins\`. You do not need a `version.dll` ASI loader as well. If one is there, delete it, otherwise every `.asi` mod loads twice. AOT3 Support warns about it.

### File mods

Some mods are not code but changed game files: a renamed cast, a texture, a language file, a movie. Mod Loader serves those without touching the game's own files. The game folder stays byte for byte stock, so there is nothing to back up and no need for Steam "Verify integrity of game files" to remove a mod.

**Install.** Close the game and extract the mod's zip into the game folder (the one with `AOT3.exe`). Its files land in `aot3mods\files\<Mod name>\`, for example:

```
<game>\aot3mods\files\Anime Names\asset\archive\data4.arc
<game>\aot3mods\files\Anime Names\asset\archive\z_AnimeNames.arc
```

If you installed the mod the old way before (by copying files over the game's files), run Steam "Verify integrity of game files" once first to get the stock files back, then install it again as above.

**Switch.** Open the Mod Loader window (Ctrl+F10) and go to the Mods tab. The section "File mods" has one card per mod. Each card has an on and off switch, a line that says what the mod does (replaces N game files, adds N files, changes N archive entries), Load earlier and Load later buttons and an open folder button. A change counts from the next game start.

**Order and conflicts.** `aot3mods\files\filemods.txt` holds one line per mod, `Name : 1` (on) or `Name : 0` (off). A mod lower in the list wins when two mods change the same file or the same archive entry. Mods that are not listed come after the listed ones, in name order, and are on. The window writes this file for you, and you can edit it by hand too. A card says when there is a conflict: "wins over X on <file>", or "X wins on N archive entries of data4.arc".

**Remove.** Switch the mod off, or delete its folder under `aot3mods\files`. Nothing else is left behind.

**What is served.** Only files under `asset\` (archives, fdata, language files, movies in `asset\mr`). Other files in the mod's folder, such as a readme or pictures, are ignored. DLLs and the exe are never served. For code use `plugins` as before.

**Turn it off.** Set `Enable = 0` in the `[FileMods]` group of `ModLoader-settings.ini`. The launch option `--disable-modloader` switches it off for one start too.

**Limits.**

- Changes count from the next game start.
- A whole file that is not an archive conflicts file by file, and the later mod wins.
- A mod's copy of an archive that lacks some entries leaves those entries as the game has them. A mod cannot remove an entry.
- Old style installs in the game folder still work. File mods are mounted after them.

### The Mod Loader window

Press **Ctrl+F10** in the game to open or close the Mod Loader window (title "Mod Loader for Attack on Titan 3"). It is a separate window beside the game, in the spirit of the UE4SS window, and it is part of this download: it needs neither Menu Creation nor AI Companions. The same key closes it again, from the game and with the window in front, and so does Esc. The window never takes the focus: it is shown without being activated, so the game keeps the keyboard until you click the window yourself. The key is an action of AOT3 Hotkeys, so it can be rebound there. To open the window with every game start, turn on Open at game start on its Settings tab: it waits until the game window exists, then opens beside it, still without taking the focus. The title bar has the normal minimize, maximize and close buttons. The very first time it opens (nothing saved yet, or the saved place is on a screen that is gone) it goes beside the game window, inside the work area of the game's screen, and not over the left part of the game. After that it opens where you left it.

**It answers "is it working?" first.** The top of every tab shows one status word (Everything is working, One problem to fix, Ready, the game is not running), whether the game runs, and how many mods are on. A click on the status opens the Overview, which says the same in a sentence, lists each problem in plain words with what to do and a button for it (open the crash folder, show the plugin that failed), and keeps a checklist: game found, Mod Loader installed, plugins loaded, mods running, crash files. The Help button, or F1, opens "How to add a mod" in four steps with buttons that open the right folders.

The look is the one of Menu Creation: a dark slate panel, the ice blue accent, serif titles and small caps section labels. Sizes follow the Windows scaling of the screen (100 percent on a 1366 by 768 laptop, 150 or 200 percent on a 4K screen) and the FontScale setting. A new window is never larger than the screen.

| Tab | What it shows |
|---|---|
| Overview | The answer to "is it working?", the problems with what to do, the checklist, and buttons that open the game, plugins, mods, log and crash folders |
| Mods | One card per mod, plugin and other mod: a round badge, its name and version, one line about what it is, a status (Running, Off, Failed with the reason), an on and off switch, and a drawer with the details (click the card). Other mods that bring their own `dinput8.dll` get two buttons, "Loads normally" and "Loads early (hooked into input)". A filter box, jump buttons for the three sections (click a section header to fold it), Restart all, New mod, and empty states that say how to add one with a button for the folder |
| Log | The logs of the loader, the hook, the Launcher and every mod part in one view. Search (plain or regex), level filter (error, warning, info, debug), one source or all, pause, copy, clear |
| Settings | Every key of `ModLoader-settings.ini` with its help text, checked before it is saved |
| Keys | Every key and controller button of every mod, and the window's own keys |
| Game data | For modders. Everything Game State knows as a tree: player, characters near you, camera, mission, bonds, clock. Search with regex or by address, back and forward, give a unit a name, add a value to Watches |
| Watches | For modders. Values that update live, from Game data or from a raw address like `AOT3.exe+0x3F67588` with a type. Each can be logged to a CSV file. Read only |
| Export | For modders. The dumpers: units near you, the whole live state, the mission table, bond points, plugins with their exports, hotkeys of every mod, a C and C++ plugin header, a memory region, a support bundle |

The first five tabs are for everyone, the last three (after "For modders" in the tab bar) are tools for people who make mods. Older names still work in `StartTab` and in a saved window state: Console is now Log, Live View is Game data, Dumpers is Export and Keybinds is Keys.

**Mods tab details.**

- A mod with helper programs (a card in the first section) switches all its helper programs on or off together, from the next game start. Open the drawer to see each helper program with its port and process, and to restart, stop, start or switch off one of them, open the mod's folder or read its log.
- A plugin card (second section) switches the plugin off or on from the next game start. Its drawer holds the file, its load order (Load earlier, Load later), what it exports and the Windows error when it failed.
- Another mod's `dinput8.dll` (third section) keeps its own card with the load choice described in "Add other mods" above: normally (a few seconds after the game starts, the safe choice) or early and hooked into input (before the game runs, only for a mod that says it must be the game's own `dinput8.dll`). "Use the default" removes your choice.
- A failure shows as a sentence on the card, for example "Could not start. A DLL it needs is missing. Install what the mod's page lists as required (often the Visual C++ runtime), then start the game again."
- A mod's one line comes from `description` in its `release.json`, else from a short list the Mod Loader keeps for the AOT3 mods, else from the first sentence of its own `README.md`. A mod author who wants a line there adds a `description` to `release.json`.

The window's own keys: Ctrl+1 to Ctrl+8 pick a tab (in the order of the table), Ctrl+F searches (the filter box on the Mods tab), F5 refreshes, F1 opens the help, Ctrl+L clears the log view, Ctrl+P pauses it, Ctrl+R restarts all parts, Ctrl+S saves the settings, Esc closes the help or hides the window.

The window is the Launcher part `modloaderui` (port 8805). What it keeps goes to `aot3mods\modloader` (window state, watches), `aot3mods\dumps` and `aot3mods\watches`. The help is a card inside the window, never a second window, so nothing can take the focus.

### Settings (optional)

`ModLoader-settings.ini` beside `AOT3.exe`. The Settings tab of the window writes it with a comment for every key. You can also edit it by hand, a missing key keeps its default.

| Group | Keys |
|---|---|
| `[General]` | `EnablePlugins` (0 loads no plugin at all, DirectInput still works), `AutoRestartChangedParts` |
| `[Plugins]` | `DelayMs` (how long after the game starts the ordinary plugins load, 0 to 60000), `LoadAsi` (0 skips .asi files) |
| `[Console]` | `MaxLines`, `HistoryKB`, `ShowDebug`, `FollowOutput` |
| `[GUI]` | `OpenAtStart`, `ToggleKey`, `FontScale`, `AlwaysOnTop`, `StartTab`, `Theme` |
| `[LiveView]` | `RefreshMs`, `ItemsPerGroup`, `ShowAddresses` |
| `[Watches]` | `IntervalMs`, `SaveWatches` |
| `[Dumpers]` | `Format` (json, csv or both), `Folder` |
| `[Hooks]` | `BackgroundPlay` (kept in `aot3hook.ini` as `background`) |
| `[Debug]` | `AllowMemoryReads`, `VerboseLog` |
| `[CrashDump]` | `EnableDumping`, `FullMemoryDump`, `KeepDumps` |
| `[FileMods]` | `Enable` (1 is the default, 0 serves no file mods, see "File mods") |

The loader itself reads `[General] EnablePlugins`, `[Plugins] DelayMs`, `[Plugins] LoadAsi`, the `[CrashDump]` keys and `[FileMods] Enable`. The older file `plugins\aot3_modloader.ini` (`[loader]` with `enabled`, `delay_ms`, `asi`) still works, and `ModLoader-settings.ini` wins when both have a key.

**Crash dumps.** When the game crashes, the loader writes `aot3mods\crashdumps\crash_<date and time>.dmp` (a small dump, a few MB) and then lets the crash go on as before. The dump is written by a hidden helper process, `crash_dump.py` run by the mods' own Python, because writing it from inside the game could freeze the game. It gets 20 seconds (5 minutes for a full dump). Without that Python the loader writes the dump from inside the game. `FullMemoryDump=1` writes the whole memory instead (several GB). `EnableDumping=0` turns it off. Attach the newest dump to a bug report.

**Start without plugins.** Add `--disable-modloader` to the launch options of the game in Steam. No plugin loads that time and DirectInput still works.

**Parts of mods on or off.** `aot3mods\mods\mods.txt` lists helper parts in the UE4SS format, one `name : 1` or `name : 0` per line. A part that is not listed is on. The Mods tab writes it.

`plugins\load_order.txt` (optional): one file per line. Listed files load first, in that order. A bare name (`aot3_launcher.dll`) matches that file in any plugin folder, a path (`scripts\AOT3-No-Intro.asi`) only that one. A line `-name.dll` switches that file off. `#` starts a comment.

### What it writes

- `aot3_modloader.log` beside `AOT3.exe` (moved to `.log.old` when it passes 512 KB).
- `aot3_modloader.status.json` beside `AOT3.exe`: every candidate file, its kind, whether it loaded, and the Windows error when it did not. AOT3 Support reads it. It also says where each setting came from (`settings`) and whether crash dumps are on (`crash_dumps`).
- `aot3mods\crashdumps\` only after a crash.
- `aot3_filemods.status.json` beside `AOT3.exe`: the file mods, their overrides, the archives that were mounted, the conflicts and which files the game read.
- Lines that start with `file mods:` in `aot3_modloader.log`: one the first time the game reads each override, one for each conflict.
- `aot3mods\cache\filemods\` holds the small patch archives made from a mod's copy of a game archive. It is safe to delete, the files are made again.
- `plugins\outside_mods.ini` only when you make a choice in the window. The status file also lists, for each other mod's `dinput8.dll`, how it ran (`mode`, `mode_source`, `chained`, `crashed`).

## The rules (exact)

At every game start, inside the loader's own `DllMain` (before any game code runs):

1. Candidates are listed in this order: `plugins\*.dll`, then `plugins\dinput8\*.dll` and `plugins\dinput8\<folder>\*.dll`, then `*.asi` in the game folder, `scripts\*.asi`, `plugins\*.asi`, `plugins\asi\*.asi`. Each group is sorted by name, ignoring case. Files named in `load_order.txt` then move to the front, in the order of that file. Files a `-name` line names stay where they are and are switched off.
2. Every candidate is read from disk (never loaded) to decide its kind from its export table:

   | Kind | How it is recognised | What happens |
   |---|---|---|
   | `dinput8-proxy` | exports `DirectInput8Create`, and is not one of ours | runs the way "Add other mods" above says: early (now, in the loader's `DllMain`, chained into `DirectInput8Create` when you or its manifest asked for early), late (on the worker like a plugin) or off. No init call |
   | `early` | exports `AOT3Plugin_EarlyLoad` | loaded now |
   | `plugin` | any other 64 bit DLL | loaded later, on the worker |
   | `old-hook` | exports `DirectInput8Create` and carries "AOT3 Hook v" (AOT3 Hook v27 and older were a `dinput8.dll`) | never loaded |
   | `loader-copy` | a copy of AOT3 Mod Loader, of any version | never loaded, the note names its version |
   | `not-a-dll` | not a 64 bit PE file, or larger than 64 MB | never loaded |

3. `early` plugins and `dinput8-proxy` files set to early load in list order, right away.
4. A worker thread starts. It runs once Windows has finished loading the game's DLLs, waits `delay_ms`, calls `AOT3Plugin_Init` on the early plugins, then loads every remaining candidate in list order and calls its `AOT3Plugin_Init` if it has one.
5. A plugin that fails to load (missing dependency, `DllMain` returned FALSE) is logged with its Windows error and the loader goes on with the next one.
6. When the game calls `DirectInput8Create`, the loader first calls the chained early files (see "Add other mods"), and when none gives an object it forwards the call to `%WINDIR%\System32\dinput8.dll`. Every loaded plugin that exports `AOT3Plugin_DirectInputCreated` gets the new object. A plugin that loads later gets every object created before it, at its load.

Why `plugins\`: it is the folder name the Ultimate ASI Loader and the Nioh 3 plugin loader also read, so modders of this engine family already know it, and it keeps the game folder to one file and one folder.

Why a foreign proxy keeps its timing: a translation proxy such as THAIMOD's patches the game's text code from its `DllMain`. That must run before the game does, so it runs inside ours. DirectInput is passed through such a file only when you or its manifest ask for early, since a patcher gains nothing from it. A proxy that changes DirectInput itself (an input remapper) is chained that way.

## For mod authors

A plugin is a 64 bit DLL in `plugins\`. Everything below is optional, a plain DLL with only `DllMain` works.

```c
// called once on the loader's worker thread, outside the loader lock, after the delay
__declspec(dllexport) void __cdecl AOT3Plugin_Init(int loaderVersion);

// export it to be loaded inside the loader's DllMain, before the game runs (only for code that must patch the game first).
// Your DllMain then runs under the Windows loader lock: no waiting on threads, no LoadLibrary of your own dependencies there.
__declspec(dllexport) int __cdecl AOT3Plugin_EarlyLoad(void);

// every IDirectInput8 the game creates, also the ones created before your plugin loaded (the object stays valid)
__declspec(dllexport) void __cdecl AOT3Plugin_DirectInputCreated(void* directInput8, const GUID* riid);
```

The loader exports, for plugins that look it up with `GetModuleHandleW(L"dinput8.dll")` from inside the game:

| Export | Meaning |
|---|---|
| `int AOT3Loader_Version()` | 1 |
| `const wchar_t* AOT3Loader_GameDir()` | the game folder, with a trailing backslash |
| `int AOT3Loader_PluginState(const wchar_t* name)` | 1 loaded, 0 not yet, -1 failed or skipped, -2 unknown. `name` as in `load_order.txt` |

It also forwards the five other `dinput8.dll` exports (`DllCanUnloadNow`, `DllGetClassObject`, `DllRegisterServer`, `DllUnregisterServer`, `GetdfDIJoystick`) to Windows.

The `.asi` files are loaded like plugins and get `AOT3Plugin_Init` if they export it.

### File mods

A mod that only changes game files needs no code. Put the files in a folder that mirrors the game folder, and Mod Loader serves them while the game runs. No game file is changed, no game code address is patched, so a game update does not break it.

**Layout.** Each mod is one folder `<game>\aot3mods\files\<Your Mod>\`, with the files below it at the same path as in the game folder. Ship a zip with the path `aot3mods\files\<Your Mod>\asset\...` and list Mod Loader as a requirement on your Nexus page. The Anime Names mod looks like this:

```
aot3mods\files\Anime Names\asset\archive\data4.arc
aot3mods\files\Anime Names\asset\archive\z_AnimeNames.arc
aot3mods\files\Anime Names\asset\fdata\release\root.SLE_Texture.enUS.lang
aot3mods\files\Anime Names\asset\fdata\release\enUS\0xd4e2f726.fdata
```

Only files under `asset\` are served. Other files in the folder are ignored, and DLLs and the exe are never served.

**How it works.** While the game runs, `dinput8.dll` hooks the file imports of `AOT3.exe` by name (`CreateFileW`, `CreateFileA`, `FindFirstFileW`, `FindFirstFileExW`, `FindNextFileW`, `FindClose`, `GetFileAttributesW`, and `MFCreateFile` for movies). The game then reads your file instead of its own, or sees a file that is new. Only opens for reading are redirected, and writes go to the game as always.

**Archives.** The game mounts every archive in `asset\archive` in name order, and an entry in a later archive wins. Mod Loader uses that:

- A new archive of your own (like `z_AnimeNames.arc`) is mounted after the game's archives, in load order.
- A full copy of a game archive (like `data4.arc` above) is not served whole. Mod Loader compares it with the game's archive entry by entry and mounts only the entries that differ, as a small patch archive in `aot3mods\cache\filemods`. It is made once and kept while neither file changes. So two mods that change different entries of the same archive both work.
- To list single entries without shipping a whole archive, add a `filemod.ini` to your folder.

**filemod.ini** (optional) sits in the root of your mod folder:

```ini
[FileMod]
Name=Anime Names
Version=1.0
Author=Your name
Description=Anime names for the cast.

[ArcEntries]
0x0123456789abcdef = entries\one.bin
./asset/bulk/text_data/ENG/TitleMenuText.bin = entries\TitleMenuText.bin
```

The `[FileMod]` keys are shown on the mod's card in the Mod Loader window. In `[ArcEntries]` the left side is the entry's hash (`0x` and 16 hex digits) or its path as in the archive, the right side is a file relative to the mod folder. That file holds the entry exactly as it is stored in an archive (encrypted, the way an arc tool extracts it raw).

**Order.** Players order mods in `aot3mods\files\filemods.txt` (`Name : 1` or `Name : 0`, a mod lower in the list wins). You do not need to ship this file. Two mods that change the same whole file conflict file by file, and two that change the same archive entry conflict on that entry. The window shows both.

**Limits.** A copy of an archive that lacks some entries leaves those entries as the game has them, an overlay cannot remove an entry. Changes count from the next game start. Old style installs that copy over the game's files still work, file mods are mounted after them.

## Building

`src\build_modloader.bat` (Visual Studio 2022) builds `dinput8.dll` with the C runtime linked in, so it needs nothing but Windows. `src\loader_rules.h` holds the rules with no Windows calls.

Developer tests live in the source repository.
