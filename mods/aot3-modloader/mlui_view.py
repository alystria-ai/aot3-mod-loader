"""Plain words for the Overview and Mods tabs of the Mod Loader window. No Tk and no Windows calls in here, so tests can read it.

It turns the rows of mlui_mods (plugins, parts, outside dinput8.dll files) into what a player who never modded needs to see:
one sentence on whether everything works, one card per mod with what it is and whether it runs, and for each problem a
plain sentence with what to do. Every text here is shown to the player, so it has no dashes and no semicolons.
"""
import json
import os
import re
import time

from modloader_strings import tr

try:
    import othermods          # names the Nexus mods that ship a dinput8.dll, from their bytes
except ImportError:           # a copy of the Mod Loader files without it still works
    othermods = None

def N_(text):
    """Marks an English text that is shown later through tr (a table, a sink), so test_texts finds it."""
    return text


# what each of our own mods and plugins is, in one line (a manifest "description" wins, then these, then the readme)
MOD_BLURBS = {
    "aot3-modloader": N_("This window. Loads plugins and other mods, and shows what is running."),
    "aot3-gamestate": N_("Reads where you are in the game and who is near you, so other mods can use it."),
    "aot3-overlay": N_("Draws text and menus on top of the game."),
    "aot3-ai-gateway": N_("Connects the mods to the AI services for talking and listening."),
    "aot3-ai-companions": N_("Lets you talk with the game's characters, with AI."),
    "aot3-voice": N_("Gives the characters a spoken voice."),
    "aot3-hotkeys": N_("Lets you change the keys and controller buttons of every mod."),
    "aot3-events": N_("Notices calm moments and story changes, so mods can react."),
    "aot3-settings": N_("The settings pages of the mods, opened from the in game menu or a browser."),
    "aot3-menu": N_("The in game menu for the settings of the mods."),
    "aot3-support": N_("Collects a report you can send when something goes wrong."),
    "aot3-launcher": N_("Starts the helper programs of your mods with the game and stops them when it ends."),
}
PLUGIN_BLURBS = {
    "aot3_hook.dll": ("AOT3 Hook", N_("Keeps the game running in the background and lets mods send keys.")),
    "aot3_launcher.dll": ("AOT3 Launcher", N_("Starts the helper programs of your mods with the game and stops them when it ends.")),
    "aot3_ai.dll": ("AOT3 AI Plugin", N_("Lets AI Companions pause the game and move the characters' mouths.")),
}
KIND_BLURBS = {
    "early": N_("A plugin that loads before the game starts."),
    "plugin": N_("A plugin, loaded a few seconds after the game starts."),
    "dinput8-proxy": N_("A mod that comes with its own dinput8.dll."),
    "loader-copy": N_("A copy of the Mod Loader. Only one is used."),
    "old-hook": N_("An old version of AOT3 Hook that is no longer used."),
    "not-a-dll": N_("Not a 64 bit DLL, so it cannot be loaded."),
}

ERROR_ADVICE = {
    126: N_("Install what the mod's page lists as required (often the Visual C++ runtime), then start the game again."),
    127: N_("Update Windows and the Visual C++ runtime, or get a newer version of the mod."),
    193: N_("This mod is not a 64 bit one. Get the 64 bit version."),
    1114: N_("The mod refused to start. The loader log has details, or ask the mod's author."),
    5: N_("Windows blocked the file. Right click it, choose Properties, tick Unblock, or move it out of a protected folder."),
    2: N_("The file is gone. Put it back or remove its entry."),
}
DEFAULT_ADVICE = N_("The loader log says more, or ask the mod's author.")

LOAD_NORMAL, LOAD_EARLY = N_("Loads normally"), N_("Loads early (hooked into input)")
LOAD_HELP = (N_("Normally is the safe choice. Pick early only when the mod says it must be the game's own dinput8.dll. "
             "A change counts from the next game start."))

HOW_TO_ADD = [
    ("1", N_("Close the game."), N_("Mods are read when the game starts.")),
    ("2", N_("Find the mod's files."), N_("A mod download is a zip. Look inside for a folder, a dll or an asi file, and read its page for any special step.")),
    ("3", N_("Put them in the right place."),
     N_("A plain plugin dll goes in the plugins folder. A mod with its own dinput8.dll goes in its own folder inside plugins\\dinput8. "
     "An asi file goes in plugins\\asi. A helper program mod goes in aot3mods\\mods.")),
    ("4", N_("Start the game."), N_("The mod shows up on the Mods tab. Switch it off there if you want to stop using it.")),
]


# ---------------------------------------------------------------- small helpers
MONTHS = (N_("Jan"), N_("Feb"), N_("Mar"), N_("Apr"), N_("May"), N_("Jun"), N_("Jul"), N_("Aug"), N_("Sep"), N_("Oct"), N_("Nov"),
          N_("Dec"))


def month_text(t):
    """The short month name of a time struct, in the language of the window."""
    return tr(MONTHS[t.tm_mon - 1])


def when_text(ts, now=None):
    """'11 Dec at 23:14' for a time stamp, 'today at 09:05' for today."""
    now = now or time.time()
    t, n = time.localtime(ts), time.localtime(now)
    clock = time.strftime("%H:%M", t)
    if (t.tm_year, t.tm_yday) == (n.tm_year, n.tm_yday):
        return tr("today at %s") % clock
    return tr("%d %s at %s") % (t.tm_mday, month_text(t), clock)


def download_version(game, fallback):
    """The Mod Loader download version a player knows from Nexus (aot3mods\\downloads\\aot3-mod-loader\\download.json),
    else the fallback."""
    try:
        with open(os.path.join(game or "", "aot3mods", "downloads", "aot3-mod-loader", "download.json"), encoding="utf-8") as f:
            version = json.load(f).get("version")
        return str(version) if version else fallback
    except (OSError, ValueError, AttributeError):
        return fallback


def plural(n, one, many=None):
    return "%d %s" % (n, one if n == 1 else (many or one + "s"))


def mods_count(n):
    return tr("1 mod") if n == 1 else tr("%d mods") % n


def plugins_count(n):
    return tr("1 plugin") if n == 1 else tr("%d plugins") % n


def initial(name):
    """The letter on a mod's round badge: the first letter or digit of its name, after the AOT3 prefix."""
    words = [w for w in re.split(r"[^A-Za-z0-9]+", name or "") if w]
    if len(words) > 1 and words[0].upper() == "AOT3":
        words = words[1:]
    return (words[0][0] if words else "?").upper()


def friendly_mod_name(r):
    """The name of another mod's dinput8.dll row: its folder under plugins\\dinput8 when it has one, else its file name."""
    parts = r["rel"].split("\\")
    if len(parts) >= 4 and parts[0].lower() == "plugins" and parts[1].lower() == "dinput8":
        return parts[2]
    return friendly_file(r["name"])


def friendly_file(name):
    base = os.path.splitext(name or "")[0]
    text = re.sub(r"[_\-]+", " ", base).strip() or name
    return text[:1].upper() + text[1:]


def first_sentence(text, limit=120):
    text = " ".join((text or "").split())
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    out = m.group(1) if m else text
    if len(out) > limit:
        out = out[:limit].rsplit(" ", 1)[0].rstrip(",.:") + "..."
    return out


def read_description(folder):
    """One plain line about the mod in this folder: "description" of release.json, else the first sentence of README.md."""
    try:
        with open(os.path.join(folder, "release.json"), encoding="utf-8-sig") as f:
            doc = json.load(f)
        if isinstance(doc, dict) and isinstance(doc.get("description"), str) and doc["description"].strip():
            return first_sentence(doc["description"])
    except (OSError, ValueError):
        pass
    try:
        with open(os.path.join(folder, "README.md"), encoding="utf-8-sig") as f:
            for ln in f:
                s = ln.strip()
                if s and s[0] not in "#|`>-*!<[" and not s.startswith("```") and len(s) > 20:
                    return first_sentence(s)
    except OSError:
        pass
    return ""


_DESC = {}


def forget_descriptions():
    """The descriptions are read once per run of the window, a Refresh reads them again."""
    _DESC.clear()


def mod_description(mods_dir, folder):
    key = (mods_dir, folder)
    if key not in _DESC:
        _DESC[key] = _read_mod_description(mods_dir, folder)
    return _DESC[key]


def _read_mod_description(mods_dir, folder):
    manifest = ""
    try:
        with open(os.path.join(mods_dir, folder, "release.json"), encoding="utf-8-sig") as f:
            doc = json.load(f)
        if isinstance(doc, dict) and isinstance(doc.get("description"), str):
            manifest = first_sentence(doc["description"])
    except (OSError, ValueError):
        pass
    return manifest or tr(MOD_BLURBS.get(folder)) or read_description(os.path.join(mods_dir, folder)) or tr("A mod made for Attack on Titan 3.")


# ---------------------------------------------------------------- plugins
def known_mod(r):
    """The table entry of othermods.py when this row is a file of a Nexus mod it knows (read by its bytes), else None."""
    path = r.get("path")
    if not path or othermods is None or r.get("kind") in ("loader-copy", "old-hook", "not-a-dll"):
        return None
    try:
        return othermods.identify(path)
    except Exception:
        return None


def plugin_title(r):
    known = PLUGIN_BLURBS.get(r["name"].lower())
    if known:
        return known[0]
    mod = known_mod(r)
    return mod["name"] if mod else friendly_file(r["name"])


def mod_title(r):
    """The name to show for any plugin row anywhere (Overview, Mods tab, toasts). Another mod's dinput8.dll is called dinput8.dll
    in every folder, so it gets the name of the Nexus mod when othermods.py knows its bytes, else its folder under plugins\\dinput8."""
    if r.get("outside"):
        mod = known_mod(r)
        return mod["name"] if mod else friendly_mod_name(r)
    return plugin_title(r)


def plugin_blurb(r):
    known = PLUGIN_BLURBS.get(r["name"].lower())
    if known:
        return tr(known[1])
    mod = known_mod(r)
    if mod:
        return tr(mod["line"])
    if r["name"].lower().endswith(".asi"):
        return tr("An ASI mod, loaded like a plugin.")
    return tr(KIND_BLURBS.get(r["kind"], N_("A plugin file.")))


def error_advice(code):
    return tr(ERROR_ADVICE.get(code, DEFAULT_ADVICE))


def plugin_problem(r):
    """(what happened, what to do) for a plugin that failed to load or crashed."""
    if r.get("crashed"):
        return (tr("It crashed inside its own code, so it was left out for the rest of that session. The game and the other mods went on."),
                tr("Update the mod, or switch it off."))
    return r["reason"] or tr("Windows gave no reason."), error_advice(r["error"])


# What to tell the player when a mod that Mod Loader patches for (Stutter Reduction) loaded but its patch did not apply. The loader
# writes the word in the status file ("effect"), an older loader writes none.
PATCH_EFFECT_SAY = {
    "refused": N_("The mod checked the game file and refused it, so nothing was changed. The game may have been updated, or another mod changed it."),
    "failed": N_("The mod started its patch and it failed, so nothing was changed."),
    "needs-early": N_("The mod loads after the game started, which is too late for its patch. Put its dinput8.dll directly in the plugins folder, "
                   "or choose Loads early for it."),
    "bad-image": N_("The file that loaded is not the one Mod Loader checked, so its patch was not run."),
    "": N_("Mod Loader did not report that it ran this mod's patch, so the game is not patched. Update Mod Loader, then start the game again."),
}


def plugin_status(r):
    """(chip text, tone, sentence) of a plugin row. The sentence is empty when there is nothing to add."""
    st = r["state"]
    if r.get("crashed"):
        return tr("Crashed"), "bad", " ".join(plugin_problem(r))
    if st == "failed":
        return tr("Failed"), "bad", tr("Could not start.") + " " + " ".join(plugin_problem(r))
    if st == "skipped":
        note = (r["note"] or "").strip()
        note = note[:1].upper() + note[1:]
        return tr("Skipped"), "warn", (note if note[-1:] in ".!?" else note + ".") if note else tr("The loader skipped this file.")
    if st == "gone":
        return tr("Missing"), "warn", tr("It loaded last time, but the file is gone now.")
    if not r["enabled"]:
        if st == "loaded":
            return tr("Turns off at next start"), "warn", tr("It is switched off. It stays loaded until the game closes.")
        return tr("Off"), "muted", ""
    if st == "loaded":
        mod = known_mod(r)
        # mods that change the same part of the game as another mod that is there (the performance mods): one plain line
        overlap = othermods.overlap_line(r["overlap"]) if othermods is not None and r.get("overlap") else ""
        if mod and mod.get("patches"):
            # a mod that only patches the game when Mod Loader runs its patch (Stutter Reduction): the loader says what happened
            effect = r.get("effect") or ""
            if effect == "patched":
                return tr("Loaded, patched"), "warn" if overlap else "ok", (tr(mod["say"]) + " " + overlap).strip()
            return tr("Loaded, no effect"), "warn", tr(PATCH_EFFECT_SAY.get(effect, PATCH_EFFECT_SAY[""]))
        if mod and mod["works"] == "no":
            return tr("Loaded, no effect"), "warn", tr(mod["say"])
        if othermods is not None and r.get("wrong_fix"):
            return tr("Wrong file"), "bad", othermods.wrong_fix_line()
        if r.get("self_off"):
            return tr("Loaded, no effect"), "warn", r["self_off"]
        if othermods is not None and r.get("older"):
            return tr("For an older game version"), "warn", (othermods.older_line() + " " + overlap).strip()
        if overlap:
            return tr("Loaded"), "warn", overlap
        return tr("Loaded"), "ok", ""
    if st == "off":
        return tr("Turns on at next start"), "accent", tr("It was off at the last start and is switched on now.")
    if st == "new":
        return tr("New"), "accent", (tr("It is new since the last game start and loads at the next one.") + " " + (r.get("moved") or "")).strip()
    if st == "pending":
        return tr("Waiting"), "warn", tr("The game has not loaded it yet.")
    return tr(st.capitalize()), "muted", ""


def outside_choice(r):
    """Which of the two load choices is picked: 'late', 'early' (chained), or None (the old way, early and not chained)."""
    if r["mode"] == "late":
        return "late"
    if r["mode"] == "early" and r["chain"]:
        return "early"
    return None


def outside_line(r):
    if r["mode"] == "off":
        return tr("Switched off. It is not loaded.")
    if r["mode"] == "late":
        return tr("Loads a few seconds after the game starts, like a normal plugin.")
    if r["chain"]:
        return tr("Loads before the game runs, and the game's input goes through it.")
    return tr("Loads early, the way it always did. The game's input is not routed through it.")


# ---------------------------------------------------------------- parts, grouped into mods
PART_STATUS = {"up": (N_("Running"), "ok"), "down": (N_("Not responding"), "bad"), "off": (N_("Off"), "muted"), "stopped": (N_("Stopped"), "warn"),
               "starting": (N_("Starting"), "warn"), "not running": (N_("Waiting for the game"), "muted")}


def part_status(p):
    text, tone = PART_STATUS.get(p["status"], (p["status"].capitalize(), "muted"))
    text = tr(text)
    if not p["enabled"] and p["status"] in ("up", "starting", "down"):
        return tr("Turns off at next start"), "warn"
    if not p["enabled"]:
        return tr("Off"), "muted"
    return text, tone


def mod_cards(parts, folders, mods_dir):
    """One dict per mod folder, in the order the parts come: name, version, desc, parts, enabled (any part is on), status text and
    tone, a sentence (empty when all is well), up and total (parts counted as on)."""
    order, by = [], {}
    for p in parts:
        by.setdefault(p["folder"], []).append(p)
        if p["folder"] not in order:
            order.append(p["folder"])
    cards = []
    for folder in order:
        ps = by[folder]
        info = folders.get(folder, {})
        active = [p for p in ps if p["enabled"]]
        running = [p for p in ps if p["status"] == "up"]
        down = [p for p in active if p["status"] == "down"]
        sentence = ""
        if not active and not running:
            text, tone = tr("Off"), "muted"
        elif not active:
            text, tone = tr("Turns off at next start"), "warn"
        elif len(active) < len(ps) and running and any(p["status"] == "up" for p in ps if not p["enabled"]):
            text, tone = tr("Turns off at next start"), "warn"
        elif down:
            text, tone = tr("Not responding"), "bad"
            names = ", ".join(p["name"] for p in down)
            sentence = (tr("Its helper program %s is not answering. Open its log to see why, then press Restart.") % names if len(down) == 1
                        else tr("%d of its helper programs are not answering (%s). Open the log to see why, then press Restart all.") % (
                            len(down), names))
        elif all(p["status"] == "up" for p in active):
            text, tone = tr("Running"), "ok"
        elif any(p["status"] == "stopped" for p in active):
            text, tone = tr("Stopped"), "warn"
            sentence = tr("You stopped it. Press Start to run it again.")
        elif any(p["status"] == "starting" for p in active):
            text, tone = tr("Starting"), "warn"
        elif all(p["status"] == "not running" for p in active):
            text, tone = tr("Waiting for the game"), "muted"
        else:
            text, tone = tr("Partly running"), "warn"
        cards.append({"folder": folder, "name": info.get("name") or folder, "version": info.get("version") or "",
                      "desc": mod_description(mods_dir, folder), "parts": ps, "enabled": bool(active), "status": text, "tone": tone,
                      "sentence": sentence, "up": len(running), "total": len(active)})
    return cards


def matches(text, query):
    q = (query or "").strip().lower()
    return not q or q in (text or "").lower()


# ---------------------------------------------------------------- crash dumps
def crash_dumps(folder):
    """[(path, mtime, size)] of the crash dump files, newest first."""
    out = []
    try:
        for n in os.listdir(folder):
            p = os.path.join(folder, n)
            if n.lower().endswith(".dmp") and os.path.isfile(p):
                st = os.stat(p)
                out.append((p, st.st_mtime, st.st_size))
    except OSError:
        pass
    return sorted(out, key=lambda t: -t[1])


def size_text(n):
    if n >= 1 << 30:
        return "%.1f GB" % (n / (1 << 30))
    if n >= 1 << 20:
        return "%.1f MB" % (n / (1 << 20))
    return "%d KB" % max(1, n // 1024)


# ---------------------------------------------------------------- the overview
RECENT_CRASH_S = 7 * 24 * 3600


def loader_state(game, dinput8_kind, status):
    """'missing', 'other' (another mod's file sits where the loader should), 'new' (ours, never ran) or 'ok'."""
    if not game or dinput8_kind is None:
        return "missing"
    if dinput8_kind != "loader-copy":
        return "other"
    return "ok" if status else "new"


def overview(game, game_exe, dinput8_kind, status, plugins, parts, cards, game_running, dumps, now=None):
    """What the Overview tab shows. Returns a dict:
        level     ok, warn, bad or idle
        headline  one short sentence
        sub       one line under it
        checks    [(title, tone, text)] for the checklist, tone ok, warn, bad or muted
        problems  [{"title", "text", "fix", "button": (label, action) or None, "tone"}]
        stats     {"mods_on", "mods_total", "plugins_loaded", "plugins_total", "problems"}
    Actions are names the window maps to something to do: open_game, open_plugins, open_dinput8, open_mods, open_logs, open_dumps,
    tab:<name> or log:<source>."""
    now = now or time.time()
    problems, checks = [], []
    state = loader_state(game, dinput8_kind, status)

    # the game
    if not game or not game_exe:
        checks.append((N_("Game"), "bad", tr("The game folder was not found.")))
        problems.append({"title": tr("The game folder was not found"), "tone": "bad",
                         "text": tr("The Mod Loader has to sit in the game folder, next to AOT3.exe."),
                         "fix": tr("Unzip the Mod Loader download into the folder that holds AOT3.exe, then start the game."),
                         "button": None})
    else:
        checks.append((N_("Game"), "ok", tr("Found in %s") % game))

    # the loader
    if state == "missing":
        checks.append((N_("Mod Loader"), "bad", tr("dinput8.dll is not beside AOT3.exe, so no mods load.")))
        if game:
            problems.append({"title": tr("The Mod Loader is not installed"), "tone": "bad",
                             "text": tr("dinput8.dll is missing from the game folder, so no mod can load."),
                             "fix": tr("Unzip the Mod Loader download into the game folder, then start the game."),
                             "button": (tr("Open the game folder"), "open_game")})
    elif state == "other":
        checks.append((N_("Mod Loader"), "bad", tr("Another mod's dinput8.dll took its place, so no mods load.")))
        problems.append({"title": tr("Another mod replaced the Mod Loader's dinput8.dll"), "tone": "bad",
                         "text": tr("The file in the game folder is not the Mod Loader's, so the AOT3 mods cannot start."),
                         "fix": tr("Close the game, then double click Repair Mod Loader.bat in the folder this button opens. It puts the Mod Loader "
                                   "back and keeps the other mod where Mod Loader can run it."),
                         "button": (tr("Open the Mod Loader folder"), "open_self")})
    elif state == "new":
        checks.append((N_("Mod Loader"), "warn" if game_running else "muted",
                       tr("Installed. It writes its status when the game starts.") if not game_running else
                       tr("Installed, but it has not reported yet. Look in the log.")))
        if game_running:
            problems.append({"title": tr("The Mod Loader has not reported"), "tone": "warn",
                             "text": tr("The game is running, but the loader wrote no status file."),
                             "fix": tr("Open the log and look for lines from the loader."), "button": (tr("Open the log"), "tab:Log")})
    else:
        checks.append((N_("Mod Loader"), "ok", tr("Installed and started with the game (version %s).") % status.get("version", "1")))

    # plugins
    failed = [r for r in plugins if r["state"] == "failed" or r.get("crashed")]
    skipped = [r for r in plugins if r["state"] == "skipped"]
    loaded = [r for r in plugins if r["state"] == "loaded"]
    for r in failed:
        text, fix = plugin_problem(r)
        problems.append({"title": (tr("%s crashed") if r.get("crashed") else tr("%s could not start")) % mod_title(r), "tone": "bad",
                         "text": text, "fix": fix, "button": (tr("Show it on the Mods tab"), "tab:Mods")})
    for r in skipped:
        problems.append({"title": tr("%s was skipped") % mod_title(r), "tone": "warn", "text": plugin_status(r)[2], "fix": "",
                         "button": (tr("Open the plugins folder"), "open_plugins")})
    wrong = [r for r in loaded if r.get("wrong_fix") and r["enabled"] and othermods is not None and r not in failed]
    for r in wrong:                # it loads fine and crashes the game later (the wrong Fix For Shifts file)
        problems.append({"title": "%s: %s" % (mod_title(r), tr("Wrong file")), "tone": "bad", "text": othermods.wrong_fix_line(), "fix": "",
                         "button": (tr("Show it on the Mods tab"), "tab:Mods")})
    for r in loaded:
        if r.get("self_off") and r["enabled"] and r not in failed:
            problems.append({"title": "%s: %s" % (mod_title(r), tr("Loaded, no effect")), "tone": "warn", "text": r["self_off"], "fix": "",
                             "button": (tr("Show it on the Mods tab"), "tab:Mods")})
    if failed:
        checks.append((N_("Plugins"), "bad", tr("%d loaded, %d failed.") % (len(loaded), len(failed))))
    elif skipped:
        checks.append((N_("Plugins"), "warn", tr("%d loaded, %d skipped.") % (len(loaded), len(skipped))))
    elif plugins:
        checks.append((N_("Plugins"), "ok" if loaded else "muted",
                       (tr("1 plugin loaded.") if len(loaded) == 1 else tr("%d plugins loaded.") % len(loaded)) if loaded else
                       tr("None loaded yet. They load when the game starts.")))
    else:
        checks.append((N_("Plugins"), "muted", tr("No plugin files yet.")))

    # mods (helper programs)
    on = [c for c in cards if c["enabled"]]
    up = [c for c in on if c["tone"] == "ok"]
    bad = [c for c in on if c["tone"] == "bad"]
    for c in bad:
        problems.append({"title": tr("%s is not responding") % c["name"], "tone": "bad", "text": c["sentence"], "fix": "",
                         "button": (tr("Show it on the Mods tab"), "tab:Mods")})
    if bad:
        checks.append((N_("Mods"), "bad", tr("%d of %d running, %d not responding.") % (len(up), len(on), len(bad))))
    elif not cards:
        checks.append((N_("Mods"), "muted", tr("No mods found yet.")))
    elif game_running:
        checks.append((N_("Mods"), "ok" if len(up) == len(on) else "warn", tr("%d of %d running.") % (len(up), len(on))))
    else:
        checks.append((N_("Mods"), "muted", tr("1 mod on. They start with the game.") if len(on) == 1 else
                       tr("%d mods on. They start with the game.") % len(on)))

    # the game process
    checks.append((N_("Game running"), "ok" if game_running else "muted",
                   tr("Yes.") if game_running else tr("No. The mods start and stop with the game.")))

    # crash dumps
    fresh = [d for d in dumps if now - d[1] < RECENT_CRASH_S]
    if fresh:
        when = when_text(fresh[0][1], now)
        checks.append((N_("Crash files"), "warn", tr("The game crashed %s.") % when))
        problems.append({"title": tr("The game crashed %s") % when, "tone": "warn",
                         "text": tr("A crash file was saved (%s). The Mod Loader catches the crash only to save it, then the game ends as usual.")
                                 % size_text(fresh[0][2]),
                         "fix": tr("If you report a bug, attach the newest file from the crash folder."),
                         "button": (tr("Open the crash folder"), "open_dumps")})
    elif dumps:
        checks.append((N_("Crash files"), "muted", tr("1 old crash file kept, none recent.") if len(dumps) == 1 else
                       tr("%d old crash files kept, none recent.") % len(dumps)))
    else:
        checks.append((N_("Crash files"), "ok", tr("None. The game has not crashed.")))

    bads = [p for p in problems if p["tone"] == "bad"]
    warns = [p for p in problems if p["tone"] == "warn"]
    if bads:
        level, headline = "bad", tr("%d problems to fix") % len(bads) if len(bads) > 1 else tr("One problem to fix")
        sub = bads[0]["title"] + "." if len(bads) == 1 else tr("Start with: %s.") % bads[0]["title"]
    elif warns:
        level, headline = "warn", tr("Working, with something to look at")
        sub = warns[0]["title"] + "."
    elif game_running:
        level, headline = "ok", tr("Everything is working")
        sub = tr("The game is running with %s on and %s loaded.") % (mods_count(len(on)), plugins_count(len(loaded)))
    else:
        level, headline = "idle", tr("Ready, the game is not running")
        sub = tr("Everything is in place. The mods start when you start the game.")
    stats = {"mods_on": len(up) if game_running else len(on), "mods_total": len(cards), "plugins_loaded": len(loaded),
             "plugins_total": len(plugins), "problems": len(bads), "to_look_at": len(warns)}
    return {"level": level, "headline": headline, "sub": sub, "checks": checks, "problems": problems, "stats": stats}
