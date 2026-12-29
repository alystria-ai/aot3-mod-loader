# AOT3 Launcher

Starts the AOT3 mods by themselves when Attack on Titan 3 starts, and stops them when the game ends. You do not open a command prompt and you do not press any start button. It is a small plugin for AOT3 Mod Loader, one file, `plugins\aot3_launcher.dll`, plus the supervisor program `aot3_supervisor.py` in this folder. Both are part of the Mod Loader download, and they start the mods of whichever download is installed: with the Mod Loader alone the parts of Game State, Events and Hotkeys, with Menu Creation the Overlay, Settings and Menu as well, with AI Companions the rest.

## What the player does

Nothing. Extract Mod Loader into the game folder (it puts the plugin in place, with the supervisor, Game State and the Python of the mods), then the other downloads you want, then start the game from Steam. About ten seconds after the game window appears the mods are running, hidden. When you close the game they stop within a few seconds. If a mod that must run (Game State, Overlay, the chat brain or the talk service) cannot start, a Windows notification says so, see "When something is wrong".

## How it works

1. AOT3 Mod Loader (`dinput8.dll`) loads every DLL in `plugins` beside `AOT3.exe` about three seconds after the game starts and calls `AOT3Plugin_Init`.
2. The plugin finds everything by relative path from its own folder: the mods in `..\aot3mods\mods` and the mods' own Python in `..\aot3mods\runtime\python\pythonw.exe` (in the older layout, with the plugin in `aot3mods\plugins`, `..\mods` and `..\runtime`). It starts this with no window, from the folder `aot3mods\mods\aot3-launcher`:

   `pythonw.exe aot3_supervisor.py run --game-pid <game process id> --game-start <game creation time>`

3. That is the supervisor of the mod set. It starts the parts of every mod folder that is installed (a part whose mod is not installed is not started and not reported), restarts one that dies, and checks every second that the same game process is still alive (process id and creation time, so an id that Windows gave to another program later is not mistaken for the game). When the game is gone it asks every part to quit (a line down a pipe that a small wrapper in each part listens to, so even a part with no window can be asked), waits up to 8 seconds for them (a part that quits leaves at once, a stop takes about a second), ends only the ones that did not, and exits. A part quits the way Ctrl+C ends it: its own cleanup runs and it exits with code 0. Nothing in a part needs changing for this, another author's part listed in a parts.json gets the same quit path. A part with its own main loop can look at `builtins.AOT3_PART_QUIT` (`is_set()` is true once the part was asked to quit) and leave from its own thread, and can set `hard_after` (seconds) on it to be ended by the wrapper itself, exit hooks run and exit code 0, when it has not left that long after the request. The Mod Loader window does both with 0.8 s, because a Tk window can stop answering its own event loop (a PrintWindow of it from outside does that) and a call into Tk from the quit thread then never returns. `aot3_supervisor.py stop` asks the same way before it ends anything.

Every part runs at below normal process priority from 5 seconds after it opened its port (while it starts it has the normal one, otherwise a busy PC keeps it from starting for a minute and more), so when the CPU is short the game's own threads win and the mods wait. A part table entry with `"priority": "normal"` keeps the normal priority. Only the voice server has it, because it plays the audio itself and a starved audio thread crackles. Another author's part in a `parts.json` runs below normal like the rest.

The game never waits for the plugin. All of its work runs on one short thread that ends after one `CreateProcess` call. The plugin has no background loop and keeps no handle to the supervisor.

Only one supervisor runs at a time. Starting the game twice, or starting the mods by hand while the game is running, does nothing harmful: the second supervisor says so in `logs\supervisor.log` and exits.

## Files in the game folder

The Mod Loader download extracts this (the other downloads add their own mod folders next to it):

```
<game folder>\dinput8.dll                          AOT3 Mod Loader
<game folder>\plugins\aot3_launcher.dll            this plugin (beside aot3_hook.dll, and aot3_ai.dll when AI Companions is installed)
<game folder>\aot3mods\mods\aot3-launcher\         this readme and aot3_supervisor.py
<game folder>\aot3mods\mods\<every other mod>\     of the downloads that are installed
<game folder>\aot3mods\runtime\python\             the Python 3.12 of the mods, with its packages
```

The plugin writes `aot3_launcher.log` next to the DLL (cut back when it grows past 200 KB). To remove everything the downloads added, delete `dinput8.dll`, the `plugins` folder and the `aot3mods` folder.

## launcher.ini (optional)

The download ships no `launcher.ini`, so an update never overwrites a player's own copy. Make one in the plugin folder only to change a default. UTF-8 text:

```ini
[launcher]
enabled=1
mods_dir=D:\Somewhere\mods
```

| Key | Meaning |
|---|---|
| `enabled` | `0` (or `false`, `no`, `off`) turns the launcher off. The game then starts with no mods. Default 1. |
| `mods_dir` | The folder that holds `aot3-launcher` and the other mod folders. A relative path counts from the plugin folder. Default `..\aot3mods\mods` (or `..\mods` in the older layout). |

## The Python

The plugin uses the Python bundled in the download, `aot3mods\runtime\python\pythonw.exe` beside the `plugins` folder (or `python.exe` if only that one is there), found by relative path, so the folder works wherever the game is. Only when the bundled Python is missing (a developer tree) does the plugin read `runtime.json` in the data folder (`%LOCALAPPDATA%\AOT3Mods`, or the folder that the environment variable `AOT3_DATA` names) and use the absolute path it holds. If there is no Python at all, nothing is started. The plugin writes one line to its log and a `setup-required.json` (below) that says to extract the Mod Loader download again. It never guesses a Python.

PYTHONHOME, PYTHONPATH and PYTHONSTARTUP are removed from the environment of what it starts. They would override the mods' own Python.

## Updating while the mods run

An update is an extraction over the game folder, and the launcher does not take part in it. Close the game first: the mods stop within a few seconds, and then every file is free. This is how the Cyberpunk mod works too. The check in AOT3 Support notices a half finished update (a file that differs from the list of its mod, or a Python that is not the locked one) and tells the player to close the game and extract again.

## When something is wrong

Two files in the data folder (`%LOCALAPPDATA%\AOT3Mods`) are written when the mods cannot do their job. Both are removed again by themselves.

`setup-required.json`, format 1:

```json
{
 "format": 1,
 "written": "2026-12-09T20:15:00",
 "writer": "supervisor",
 "supervisor_pid": 12345,
 "problems": [
  {
   "part": "gamestate",
   "name": "AOT3 Game State",
   "port": 8797,
   "reason": "it stopped 5 times in 10 minutes",
   "log": "C:\\...\\aot3-ai-companions\\logs\\gamestate.log",
   "log_tail": ["last", "twelve", "lines", "of", "that", "log"]
  }
 ]
}
```

| Field | Meaning |
|---|---|
| `format` | 1 |
| `written` | local time |
| `writer` | `supervisor` (a required part stays down) or `launcher` (no runtime, or the mods folder is wrong) |
| `problems[].part` | `gamestate`, `overlay`, `brain` or `talk` from the supervisor, `launcher` from the plugin |
| `problems[].reason` | one plain sentence, safe to show to the player |
| `problems[].log_tail` | the last lines of that part's log, empty for the launcher |

The supervisor writes it when a required part died 5 times in 10 minutes, or cannot start because its Python or its program file is missing. It removes the file when it starts and when the parts named in it answer again. The supervisor also removes a file written by the launcher when it starts, because a supervisor that runs means the launcher's problem is gone. AOT3 Support can read it to say which part to look at.

The same moment the supervisor tells the player: an Overlay toast when the Overlay is up, otherwise a Windows balloon notification from a hidden helper (no window, no focus), once per part per game session.

## Turning it off, removing it

- Off: `enabled=0` in `launcher.ini`. Or `enabled=0` in `plugins\aot3_modloader.ini` (that switches off every plugin of AOT3 Mod Loader).
- Stop the mods now, without closing the game: there is no button for it, since the mods are meant to follow the game. A developer can run `python aot3_supervisor.py stop` in this folder (`aot3-ai-companions\aot3_companions.py` is the old name and does the same).
- Remove: delete `plugins\aot3_launcher.dll`. To remove the whole mod set, delete `dinput8.dll`, the `plugins` folder and the `aot3mods` folder.

## For mod authors

The plugin contract is AOT3 Mod Loader's: an exported `void __cdecl AOT3Plugin_Init(int loaderVersion)`. This plugin also exports `int AOT3Launcher_Status()` (0 not started yet, 1 started, 2 switched off, 3 could not start, see the log) and `int AOT3Launcher_Version()` (1). The source is `src\aot_launcher.c` (plain C, Visual Studio 2022, the build script in the source repository leaves `aot3_launcher.dll` in this folder). It links the C runtime statically and imports nothing but `kernel32.dll`, so it loads in the game with nothing else installed.

Developer tests live in the source repository.

## The supervisor and other authors' mods

`aot3_supervisor.py` takes `start`, `stop`, `status` and `run` (see `--help`). Its table knows the parts of the mods of this set (ports 8795 to 8806, and 8766 for an older AOT3 Voice). A mod of another author lists its own helper programs in `aot3mods\mods\<its folder>\parts.json`:

```json
{"format": 1, "parts": [{"name": "my-helper", "script": "my_helper.py", "port": 8910, "args": ["--quiet"]}]}
```

The script runs in that folder with the mods' Python and must answer `GET /health` with JSON on its port. The name is lower case letters, digits, `-` and `_`, the port is from 1024 to 65535 and must be free of the ports above, and such a part is always optional (it never raises the "needs attention" notice). A bad file or entry is logged to `logs\supervisor.log` and left out. The logs of the supervisor and of every part are in `aot3-ai-companions\logs` when that mod is installed, else in `aot3-launcher\logs`.
## Parts on or off, and requests to a running supervisor

`aot3mods\mods\mods.txt` switches parts off in the UE4SS format, one `name : 0` or `name : 1` per line (`;` and `#` start a comment). A part that is not listed is on. The supervisor reads it when it starts and logs which parts it left out. The Mods tab of the Mod Loader window writes it.

A running supervisor also takes requests from the file `supervisor.control` in the logs folder: one line per request, `restart <part>`, `stop <part>` or `start <part>`, with `*` for every part. It takes the file within a second and logs each request. A stopped part stays down until it is started again or the game restarts. The Mod Loader window uses this for its Restart, Stop, Start and Restart all buttons.

The Mod Loader window is a part of this set too: `modloaderui` on port 8805, in the `aot3-modloader` folder. It is optional.
