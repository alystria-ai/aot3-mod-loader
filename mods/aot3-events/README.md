# AOT3 Events

A small local service that turns what AOT3 Game State sees into events. Other mods subscribe to them instead of each watching the screen and the unit list on their own. It only reads. It never touches the game or your saves.

Version 0.1.0. Requires **AOT3 Game State 0.1.0** and Python 3.12 on Windows. No other packages.

## What you get

| Event | Sent when |
|---|---|
| `game_started` | Game State reports the game running for 2 seconds |
| `game_stopped` | the game has been closed for 4 seconds, or Game State has not answered for 4 seconds while the game process is gone (or for 120 seconds when Events cannot tell whether the game process runs). Game State that is slow or restarting while AOT3.exe runs is never a stop |
| `area_changed` | the stage number of the game (`stage_id` of Game State) reads the same new number for 1 second or longer. `area` is the stage name, or null for a stage nobody named yet (only 3 stages have names so far), and `stage_id` always says which stage it is. It works when the mods start after the load, and it fires on a fast travel too |
| `objective_changed` | the mission id of the game (`mission_id` of Game State) reads the same new number for 1.5 seconds. `objective` is the task text of the new mission (null when the mission text has none), with `previous`, `mission_id` and `previous_mission_id`. The first mission read after Events (or the game) starts only sets the baseline and sends nothing, so restarting Events is never a new task |
| `unit_appeared` | a named character comes within 40 m and stays for 3 seconds |
| `unit_left` | a named character is gone for 3 seconds |
| `squad_formed` | 2 or more named characters stay within 15 m of the player for 10 seconds |
| `calm_started` | the game screen is showing and nothing happened for 20 seconds (see below) |
| `calm_ended` | any of those things happens again, the event says which |
| `battle_started` | the fight signs add up to a score of 3 or more for 3 seconds, with confidence `low` or `high` |
| `battle_ended` | 20 seconds with no direct sign of a fight (see Battle), or the score under 2 for 20 seconds, or 3 seconds back in a hub, or the game stops |
| `moment_started` | the screen is one of the game's own moments for 1.5 seconds: `moment` is `gift` (the gift menu), `dining` (a meal) or `camping` (a camp). Not confirmed against the game yet, see Limits |
| `moment_ended` | the screen has left that moment for 1.5 seconds, with `duration_s` |
| `slow_motion_started` | the game world runs slower (a finisher, a part break, Focus Mode), sent within about 0.05 seconds with the `factor` of that moment (0.2 is a fifth of the speed) and the `area` |
| `slow_motion_ended` | the speed was normal again for 0.25 seconds, with `length_s` (real seconds, without that quarter), the `lowest` factor and the `area` |

Every event is `{"id", "type", "t", "data"}`. `id` rises by one for each event while the service runs. `t` is the time in seconds (Unix time).

### The exact rules

- **Names.** Only a proper name counts as a named character: Mikasa, Armin, Pixis. Descriptions such as "Garrison soldier", "Survey Corps soldier" or "Titan" do not. A character is tracked by name, so two units with the same name are one character, the nearest.
- **Debounce.** A unit must be seen for 3 seconds to appear and be missing for 3 seconds to leave, so a character who flickers in and out sends nothing. A unit that is up to 25 percent farther than the range still counts as present. While Game State has no player in memory (a load), unit tracking freezes and nobody "leaves".
- **Area** comes from the stage byte of the game, read from memory by Game State (`stage_id`, with the name `location` where it is known). A snapshot with no stage (a load, no save loaded) changes nothing. A new stage must be read as the same number for 1 second, so a single flicker is dropped.
- **Task** comes from the mission id of the save, read from memory by Game State (`mission_id`, with the game's own task text in `mission.task`). A new id must be read as the same number for 1.5 seconds. Ids and texts are only read on gameplay, dialogue and unknown screens, never on menus.
- **Squad.** Needs 2 or more named characters within 15 m of the player, each for 10 seconds. It ends after 15 seconds with fewer than 2 of its members near. A new `squad_formed` follows no sooner than 60 seconds after the last one. `/now` shows the current members.
- **Calm.** The screen is the gameplay screen (not a menu, title, cutscene or dialogue screen, held for 2 seconds so one bad read does nothing) and for `calm_seconds` (20) none of these happened: a battle or the start of one, a new task, a new area, a drop of the gas bar (0.15 of the bar), a subtitle on screen, or 3 units entering or leaving the 40 m ring within 10 seconds. `calm_ended` has a `reason`: `screen:menu` and similar, `battle`, `objective`, `area`, `gas_drop`, `subtitle`, `churn`, `game_stopped`.
- **Moments.** When Game State says the screen is the game's gift menu, a meal or a camp (`screen.kind` is `gift`, `dining` or `camping`) for 1.5 seconds, `moment_started` is sent, and `moment_ended` follows when the screen has been somewhere else for 1.5 seconds. `data.moment` says which. These menus are not calm and never a battle. Switch `moment_events`. Not confirmed against the game yet, see Limits.
- **Slow motion.** Hits close together and steps from one factor to another are one slow motion. A menu, a load or the talk pause ends it, and it starts again when the game goes on slowly. `factor` is what the first look saw, `time_scale` in Game State's `/state` is the speed now. It is only looked for while a webhook or a call of `/events` asks for these types (or for all types), so ask with a long `wait`.
- **Battle.** Game State has no real combat data and no player health yet, so this is a guess that says how sure it is. Only on the gameplay screen the score adds: a crowd of 5 or more unnamed units within 40 m 2, a unit the game named as a titan 2, an active Titan within 60 m from Game State's `titans` reading 2 (signal `titan_near`), fast unit change 1, a gas drop 1 (the gas bar fell by 0.15 within 8 seconds, for 10 seconds), a new subtitle that mentions titans 1 (for 15 seconds). One more point of context is added when there is any of those and the gas bar is read, or the task mentions titans. A battle starts at 3 for 3 seconds, and only when there is more than numbers: the gas bar, titan words in the task, a gas drop, a titan named by the game, a Titan near or a subtitle about titans. A crowd and fast unit change count for nothing in a hub (Game State's `stage_id` 1, 30 or 31) and for 20 seconds after a load (no player in memory, or a new stage), because units stream in around a new level and a town crowd moves around (live round L61 saw a false low confidence battle after every hub load). A gas drop, a unit the game names as a titan, a Titan near and titan words still count there. `/now` `battle.crowd_held` says `hub`, `load` or null. A town crowd that moves around is never a battle, and a gas drop alone (flying around town) is not one either. `confidence` is `high` when the score reached 5, otherwise `low`, and `/now` upgrades it while the battle runs. It ends after `battle_end_seconds` (20) with no direct sign (a gas drop, a titan named by the game, a Titan near, a subtitle or task that talks about titans) or under a score of 2. A crowd on its own, with or without the gas bar, never keeps a battle going, and a battle that ended that way does not start again on a crowd until a direct sign shows or the crowd was gone for `battle_end_seconds`. Menus and cutscenes hold it. The gas bar alone, or titan words in the task alone, never start a battle either. There is no hp signal any more: the game's player health is not found in memory, so `hp_drop` was removed.
- **Caps.** No more than 30 events of one type per minute. Extras are dropped and counted in `/health` under `dropped`.

## Run

```
python aot3_events.py [--port 8803] [--gamestate http://127.0.0.1:8797] [--data DIR] [--mods-dir DIR]
python aot3_events.py --replay snapshots.json
```

The AI Companions launcher can start it for you. Everything listens on 127.0.0.1 only. The log is `aot3-events.log` in the `logs` folder of the AOT3Mods data folder (`AOT3_DATA`, or `%LOCALAPPDATA%\AOT3Mods`).

It asks Game State for `/state` twice a second at most. After a minute with no change in the game state it slows to once every 2 seconds. If Game State is not reachable it tries again after 2, 4, 8, 16 and then every 30 seconds, and `/health` and `/now` say so. When it does not answer but AOT3.exe runs (a busy PC), it tries again every 4 seconds at most and `/health` says `"slow": true` under `gamestate`, with `"game_process": true`. A `/state` answer that Game State marks `"stale": true` counts as no answer. It never sends events while it cannot see the game, and it never reports the game stopped just because Game State is slow.

## API (127.0.0.1:8803, JSON)

| Method | Path | Result |
|---|---|---|
| GET | `/events?since=<id or now>&wait=<s>&types=a,b&limit=<n>` | events with an id above `since`. `wait` makes it a long poll, up to 25 seconds. `types` filters. `since=now` returns nothing and gives you the cursor |
| GET | `/now` | the current state: `game`, `screen`, `area`, `objective`, `calm`, `squad`, `battle` (with `confidence`, `score`, `signals`), `moment` (`active`, `moment`, `since`), `slow_motion` (`active`, `since`, `factor`), `units`, `gamestate`, `last_event_id` |
| GET | `/health` | service status, Game State status (`up`, `error`, `retry_in_s`), settings in use, subscribers and how many events were dropped |
| GET | `/status` | the same in a few plain text lines |

`/events` answers `{"events": [...], "last_id", "epoch", "missed", "reset", "gamestate_up"}`. Keep `last_id` and send it as `since` next time. The service keeps the last 500 events. `missed` is true when events you never saw were already pushed out. `reset` is true when your `since` is higher than anything the service has, which means it was restarted, and you get the events from the start.

## Example subscriber, polling

```python
import json, time, urllib.request

BASE = "http://127.0.0.1:8803"
since = "now"                      # start with events from this moment on
while True:
    url = "%s/events?since=%s&wait=25&types=calm_started,area_changed" % (BASE, since)
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            reply = json.load(r)
    except OSError:                # Events is not running yet, try again
        time.sleep(5)
        continue
    since = reply["last_id"]
    for ev in reply["events"]:
        print(ev["id"], ev["type"], ev["data"])
```

## Webhooks

Drop `events.subscribe.json` in your mod's own folder (next to the other mods):

```json
{"mod": "my-mod", "url": "http://127.0.0.1:8850/events", "types": ["calm_started", "battle_started"]}
```

`types` is optional, no list means every event. A file may also hold a list of such objects. The service looks for new and changed files every 5 seconds. Each event is posted as JSON, in the same shape as above. Only `http://127.0.0.1:<port>` and `http://localhost:<port>` are accepted. A post that does not finish in 2 seconds or fails is dropped (no retry) and logged once until the subscriber answers again. A slow subscriber never holds up the others. A receiver in 10 lines:

```python
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

class Hook(BaseHTTPRequestHandler):
    def do_POST(self):
        event = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        print(event["type"], event["data"])
        self.send_response(204)
        self.end_headers()

HTTPServer(("127.0.0.1", 8850), Hook).serve_forever()
```

## Settings

`settings.schema.json` describes the settings for AOT3 Settings (format in its SCHEMA.md). Values live in `aot3-events.json` in the data folder and are picked up within 5 seconds.

| Key | Default | Meaning |
|---|---|---|
| `poll_hz` | 2 | looks per second at Game State, 0.5 to 2 |
| `calm_seconds` | 20 | quiet needed for a calm moment, 5 to 300 |
| `unit_debounce_s` | 3 | seconds before a unit counts as arrived or gone, 1 to 10 |
| `unit_range_m` | 40 | how far a named character is noticed, 10 to 100 |
| `squad_radius_m` | 15 | squad distance, 5 to 40 |
| `squad_seconds` | 10 | seconds together before a squad forms, 3 to 60 |
| `battle_events` | on | switch the battle guess off |
| `moment_events` | on | switch the gift, meal and camp events off |
| `battle_end_seconds` | 20 | quiet before a battle ends, 5 to 120 |
| `webhooks` | on | post events to subscribers |

## Limits

- The area name is known for 3 stages only, so `area` is often null (the `stage_id` still changes). The task comes from the game's own mission text, so a battle step the table does not hold has a mission id but no task text. Both are read from memory and never guessed, and on a game build Game State does not know they are null and the events do not fire.
- Names come from the game itself, which Game State reads. Only the person at the task marker is named from the task text, and when the game cannot be read the other people are unnamed, so events about named characters arriving and leaving are rare. A character can be missing for the first seconds.
- There is no real combat data from the game and no player health. The only Titan data is Game State's `titans` reading (how many active Titans are near and how far the nearest is, from the game's actor table). Battle events are a guess, which is why each one says `low` or `high`. Treat `low` as a hint. Since 15 Dec 2026 flying around (gas use) no longer counts as a lost health signal, so a fight shows up later or not at all unless a crowd or titans are near.
- The moment events (`moment_started`, `moment_ended`) are built but not confirmed in the game. The game has the states Gift (29), Dining (14) and Camping (15), their ids come from the exe and Game State turns them into the screen kind `gift`, `dining` or `camping`, but no live round has yet seen one of them on top of the state stack. Until a live check shows it works, treat these events as a first version. The gift moment does not tell a gift given from a gift received.
- On a game build Game State does not know, memory reading is off, so there are no unit, squad or churn signals, only the screen kind, area and task events.
- Event ids start again at 1 when the service restarts. Use `epoch` and `reset` to notice.

## Tests

Developer tests live in the source repository.
