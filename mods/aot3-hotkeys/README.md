# AOT3 Hotkeys

AOT3 Hotkeys is the one place where keys and controller buttons are chosen for every AOT3 mod. A mod declares its actions in a small file. The player changes the keys on a web page, with capture ("press the key now"), combinations, and plain refusals for keys that would clash. When the player presses a key, the service tells the mod with one local HTTP call.

- Rebindable keys, with Shift, Ctrl and Alt combinations such as `Ctrl+F9`
- Controller buttons through XInput, with combinations such as `Back+A`
- Tap actions and hold actions (down when pressed, up with the time held when let go)
- Refuses keys the game uses, Windows and Steam keys, and a key another action already has, each with a sentence
- Bindings are saved per mod and action, atomically
- It only READS keys. Nothing is blocked, sent or changed, so the game and every other program still see every key

There is nothing AI specific in it. AI Companions is the first user, see `mods\aot3-ai-companions\hotkeys.json`.

## Requirements

- Windows 11 and Python 3.12. Only the standard library is used (ctypes for `GetAsyncKeyState` and XInput).
- Optional: AOT3 Settings, which then shows a Hotkeys page (`settings.schema.json` of this mod) with an Open button.

## Run it

```
python aot3_hotkeys.py
```

For a real session start it hidden with `pythonw aot3_hotkeys.py`. Options: `--port 8802`, `--data <folder>`, `--game-title AOT3`, `--game-exe AOT3.exe`, `--open` (opens the page in the browser).

It listens on `127.0.0.1:8802` only. The address of the page, with a random session token, is written to `hotkeys-url.txt` in the data folder (`AOT3_DATA`, or `%LOCALAPPDATA%\AOT3Mods`). Open that address, or start with `--open`, or press Open in AOT3 Settings.

## When keys are read

Keys and buttons are polled about 40 times a second, and only while one of these windows is in front:

- the game: a window titled `AOT3` that belongs to `AOT3.exe`
- the AOT3 Overlay (title `AOT3 Overlay`)
- the hotkeys page in a browser (title `AOT3 Hotkeys`), and then only while a Change is waiting

With any other window in front nothing is read at all, and a hold that was running ends at once with an `up` event. A key that is already held when the game comes to the front does nothing until it has been let go and pressed again.

## Declare your actions

Put a `hotkeys.json` in your mod's folder (next to the other mods, `mods\<your mod>\hotkeys.json`), or put any `*.json` file in `%LOCALAPPDATA%\AOT3Mods\hotkeys\` for a mod that has no folder. Both places are rescanned about once a second, so there is no restart.

```json
{
  "mod": "squad-notes",
  "title": "Squad Notes",
  "description": "Show and hide the squad notes.",
  "actions": [
    {"id": "toggle", "label": "Show notes", "help": "Press to show or hide the notes.",
     "default": "F5", "pad": "LT+Y", "kind": "press", "url": "http://127.0.0.1:8810/key/toggle"},
    {"id": "dictate", "label": "Dictate a note", "default": "Ctrl+F7", "kind": "hold",
     "url": "http://127.0.0.1:8810/key/dictate"}
  ]
}
```

| Field | Required | Meaning |
|---|---|---|
| `mod` | yes | Your mod's id. Lower case letters, numbers, hyphen and underscore, up to 40 characters. Unique, the first file found wins and the other is listed as a problem. |
| `title` | no | Name on the page (up to 80 characters). Defaults to `mod`. |
| `description` | no | One sentence under the title. |
| `actions` | yes | 1 to 60 actions. |

Each action:

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | Letters, numbers, underscore, dot, hyphen, up to 64 characters. Unique in the mod. |
| `label` | yes | What the player reads (up to 80 characters). |
| `label_i18n` | no | The label in other menu languages, such as `{"de": "Notizen zeigen", "ja": "メモを表示"}`. The page and the Hotkeys row of the in game menu show it. |
| `help` | no | One sentence under the label (up to 300 characters). |
| `help_i18n` | no | The help in other menu languages. |
| `kind` | yes | `press` (a tap) or `hold`. |
| `url` | yes | Where events go. Must be `http://127.0.0.1:<port>/...`, never `localhost` and never this service. |
| `default` | no | Default keyboard binding, for example `F6` or `Shift+F5`. Empty means no default key. |
| `pad` | no | Default controller binding, for example `Back+A`. Empty means none. An action with neither a key nor a button stands below the others, under "More keys". |

A file with a mistake is not loaded and is listed on the page and in `GET /actions` under `problems`. A default that is not allowed (for example the game's `E` key) only loses that default, with the reason in the mod's `warnings`. Two actions that start with the same default never share it: the player's own choices win, then the mods in alphabetical order, and the loser shows "no key" with a note until the player picks one.

## What your mod receives

On a press, a `POST` with `Content-Type: application/json` goes to the action's `url`:

```json
{"action": "voice", "mod": "squad-notes", "event": "down", "source": "keyboard", "binding": "Ctrl+F7"}
```

A `hold` action also gets an `up` when the key (or any button of the pad combination) is let go, or when the game loses the front:

```json
{"action": "voice", "mod": "squad-notes", "event": "up", "source": "keyboard", "binding": "Ctrl+F7", "held_ms": 1840}
```

- `source` is `keyboard` or `controller`. `binding` is the canonical text of what was pressed.
- A `press` action gets only `down`. It fires on the key going down, not coming up.
- Answer with any `2xx` status as soon as you have taken the event, and do your work on another thread. The service waits at most 2 seconds, does not retry and does not follow redirects. A failure is shown on the page ("The mod did not take the last press").
- Events of one action arrive in order (down before up). Different actions are independent.
- If the same action is bound to a key and a pad button, holding both gives one `down` and one `up`, when the last one is let go.
- `held_ms` is the time between the first `down` and the `up`. A short tap of a hold action is yours to ignore (talk uses 250 ms).

## How a binding is matched

- Keyboard text is the modifiers in the order `Ctrl`, `Alt`, `Shift`, then one key, joined with `+`. Parsing ignores case and accepts aliases such as `Control`, `Escape`, `PgUp` and `Del`.
- A key counts when it goes down, with exactly the modifiers of the binding held at that moment. So `F5` and `Shift+F5` are two bindings that never fire together, and `F5` does not fire while Shift is held. A modifier pressed after the key changes nothing.
- A hold ends when its key comes up, whatever the modifiers do.
- Controller text is one to four buttons in a fixed order (`Back`, `Start`, `LB`, `RB`, `LT`, `RT`, `L3`, `R3`, `A`, `B`, `X`, `Y`, `DpadUp`, `DpadDown`, `DpadLeft`, `DpadRight`), for example `Back+A`. A combination fires when exactly those buttons are down. When a bigger combination starts with the same buttons, the smaller one waits 60 ms to see whether more buttons follow. Once a button of a combination has been let go, nothing fires until every button is up, so letting go of A first does not trigger a leftover `Back`.
- Triggers count as pressed past 30 of 255.

## Refusals

Capture and `/bind` refuse, with a plain sentence the page shows as it is:

- a binding another action already has, naming that action ("F7 is already used for Talk by voice (AI Companions). Clear that one first, or pick another key.")
- keys the game and the overlay use. The list is `game_keys.json` (WASD, Space, Shift and Ctrl as the main key, E, Q, R, F, Tab, Esc, Enter, the arrows, the whole number row, the mouse buttons and the keys of the game's own Keyboard/Mouse page). Edit that file to change it. A modifier is allowed in a combination, with a caution from the same file.
- Windows and Steam keys: any combination with the Windows key, Alt+F4, Alt+Tab, Alt+Esc, Alt+Space, Ctrl+Esc, Ctrl+Shift+Esc, Ctrl+Alt+Del, F12 (Steam screenshots) and Shift+Tab (Steam overlay)
- on the controller, single face buttons, bumpers, triggers and Start, because the game uses them. Hold Back with them instead. The directional pad is allowed on its own, because the game uses it only in fights. This list is a cautious guess until the game's controller page has been read, it is `pad_single` in `game_keys.json`.
- a bare modifier, a name that is not a key, and a combination with two keys

A Change also ignores keys that were already held when it started (a held Enter from pressing the button), and anything pressed in the first quarter of a second. Esc on the keyboard and B on the pad cancel. Nothing is saved on a refusal.

## The page

`/` (with the token) lists every mod's actions with the keyboard and controller binding, Change, Clear, Default per action and Restore defaults per mod, in the dark steel blue look of AOT3 Settings. While a Change waits the page keeps every key to itself, so F5 does not reload it. The page also shows whether a controller is seen and lists the refused keys.

## HTTP API

Base address `http://127.0.0.1:8802`. JSON in and out. Errors look like `{"ok": false, "error": "<code>", "message": "<sentence>"}`, a refusal also has `reason` (`conflict`, `game_key`, `windows`, `bad_text`).

| Call | Token | What it does |
|---|---|---|
| `GET /health` | no | `{"ok", "service": "aot3-hotkeys", "version", "mods", "actions", "gate", "controller", "problems"}`. `gate` is `game`, `overlay`, `page` or `none`. |
| `GET /actions[?mod=]` | no | Every mod with its actions: `id`, `label`, `kind`, `held`, and for `key` and `pad` the `binding`, `default`, `source` (`default`, `you`, `cleared`, `none`) and a `note`. Also `problems`, `rev`, `gate`, `pad`. |
| `GET /binding?mod=&action=` | no | One action. |
| `GET /rev` | no | A number that changes when a declaration or a choice changes. |
| `GET /rules` | no | The refused keys, as sentences. |
| `GET /summary` | no | Plain text, one line per action. Used by the AOT3 Settings info row. |
| `POST /capture?mod=&action=[&device=key\|pad][&timeout=]` | yes | Waits up to 10 seconds for the next key, combination or pad chord, checks it and saves it. `200` with `binding`, `warnings` and the action. `{"cancelled": true}` on Esc or B. `400` refused, `408` nothing pressed, `409` another Change is waiting. |
| `POST /capture/cancel` | yes | Ends a waiting Change. |
| `POST /bind?mod=&action=&device=key\|pad` | yes | Body `{"binding": "Ctrl+F9"}`. Same checks as capture. |
| `POST /clear?mod=&action=[&device=]` | yes | Leaves the action without a key and without a button (or just the one device). It stays clear even when it has a default. |
| `POST /defaults?[mod=][&action=][&device=]` | yes | Puts the declared defaults back for one action, one mod, or everything. |
| `POST /open` | no | Opens the page in the browser. It cannot do anything else. |

## Where things are saved

- The player's choices: `%LOCALAPPDATA%\AOT3Mods\hotkeys.json`, `{"version": 1, "bindings": {"<mod>": {"<action>": {"key": "F6", "pad": "DpadUp"}}}}`. Only what the player changed is in it. An empty text means cleared. It is written through a temporary file and a rename. A file that is not valid JSON is kept as `hotkeys.json.bad-<time>` and the defaults show.
- The session address: `hotkeys-url.txt`. The log: `hotkeys.log`. All in the same folder.

## Controller and Steam Input

The game may take its controller input through Steam Input. AOT3 Hotkeys reads the pad through XInput (`xinput1_4.dll`, else `xinput9_1_0.dll`). Reading works while the pad is connected in XInput mode, for example a wired or wireless Xbox style pad, or with Steam Input off for AOT3 or set to Xbox configuration support. If Steam turns the pad into another kind of device, the buttons may not be seen. If XInput cannot be loaded, keyboard hotkeys still work and the page says so. Reading a pad never changes what the game receives.

## Security

Same rules as AOT3 Settings and the Companion Manager.

- Only 127.0.0.1. The `Host` header must be exactly `127.0.0.1:<port>`, which stops DNS rebinding.
- A call that carries an `Origin` header must come from this server's own page. Other sites are refused.
- Every `POST` must be `application/json` and at most 128 KiB.
- The page and every call that changes anything or reads keys (`/capture`) need the session token, taken from `hotkeys-url.txt` (the part after `?t=`) and sent as the header `X-Hotkeys-Token`. Only `/open` needs none, and it can only open the page.
- The page has a strict Content-Security-Policy (script and style by nonce, no outside files) and puts all text on the screen as text, never as markup.
- Events only go to `http://127.0.0.1:<port>/...` addresses, never to this service, never through a redirect.
- Keys are only read while the game, the overlay or the page is in front, and only a Change on the page reads keys outside the game.

## Contract for AI Companions (talk)

`aot3_talk.py` serves small endpoints on its existing port 8798. Each one answers `200` at once and does its work on a thread.

| Action id | Kind | URL | What talk does |
|---|---|---|---|
| `type` | press | `POST /key/type` | The same as the F6 key does today (`typed_flow`) |
| `voice` | hold | `POST /key/voice` | `down`: start recording like F7 pressed. `up`: stop, and send the line, unless `held_ms` is under 250 |
| `manager` | press | `POST /key/manager` | `open_manager()` |

The body is the one shown above under "What your mod receives". Talk should read `event` (`down` or `up`) and `held_ms` and ignore the rest. While AOT3 Hotkeys is running talk must stop its own `GetAsyncKeyState` loop, or each key would act twice. A simple rule: at start and every 5 seconds, call `GET http://127.0.0.1:8802/health`, and poll keys itself only while that fails. The 8798 server has no Host or Origin checks yet, so these endpoints should get the same checks as the other services.

## Files

| File | What |
|---|---|
| `aot3_hotkeys.py` | The service: declarations, choices, the key engine, capture, delivery, HTTP. |
| `hotkey_keys.py` | Key and button names, parsing, canonical text and the refusal rules. No Windows calls. |
| `hotkey_input.py` | `GetAsyncKeyState`, XInput and the window in front. Read only. |
| `hotkeys_page.html` | The web page. |
| `game_keys.json` | The keys and buttons the game uses, with reasons. |
| `settings.schema.json` | A page for AOT3 Settings with an info row and an Open button. |

## Tests

Developer tests live in the source repository.

## Limits

- Key state comes from `GetAsyncKeyState`, so a key pressed and let go between two polls (25 ms) can be missed. A real tap lasts much longer.
- AltGr on some keyboard layouts is reported by Windows as Ctrl and Alt together, so a combination with AltGr is read as `Ctrl+Alt`.
- Mouse buttons cannot be bound, the game uses them.
- The controller refusal list and the game key list are written from the game's own help page, not from a live test. Adjust `game_keys.json` when the controller page has been read.
