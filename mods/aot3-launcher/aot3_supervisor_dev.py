"""AOT3 supervisor, developer test mode. Not in any download: release.json never lists it and the build refuses a *_dev.py file.

aot3_supervisor.py imports this file from main() when it sits beside it. The switches below are taken out of the command line, and
without `--test` nothing about the parts changes.

python aot3_supervisor.py start [--test [--duck] [--focus] [--sim-play]]
python aot3_supervisor.py run [--test [--duck] [--focus] [--sim-play]] [--game-pid N --game-start T]

--test is for automated tests on a hidden screen: the overlay never takes keyboard focus (typed lines only arrive through the API) and
voice lines go to WAV files instead of the speakers. It also starts the talk service and AOT3 Hotkeys with --dev, which switches on
their test control (see aot3_talk_dev.py, aot3_hotkeys_dev.py and prototype/dev/README.md), AOT3 Game State with the environment
variable AOT3_DEV=1 (its child only), and the Mod Loader window with its --test (it never shows by itself and never watches keys).
--voice-files is the old name of --test.
--duck (only together with --test) starts the voice server with its --duck-wav switch, so a line that is rendered to a WAV file
still lowers the game's entry in the Windows volume mixer while it plays, and a live round can check the ducking without starting
the voice server by hand. Without --test the voice server plays through the speakers and ducks by itself, so --duck alone does nothing.
--focus (only together with --test) starts the overlay with --allow-focus, so its text box can take the keyboard focus. It is for
live rounds where a test types real keys (F6, then letters) and the box must receive them. The overlay then takes the foreground
while a box is open, so the game window loses focus for that moment. Without --test the overlay always has --allow-focus, so --focus
alone does nothing.
--sim-play (only together with --test) starts the voice server with its --sim-play switch. Each line is still rendered to a WAV file,
and it is also played in real time to a simulated sound card that nothing hears. The pre-roll, the underrun logic and the lip block
then run as they do for a player, so a live round can check the mouth movement through the supervisor. Without --test the voice
server plays through the speakers already, so --sim-play alone does nothing.

The options dict that the supervisor hands around is {"test": True, "duck", "focus", "sim_play"} in test mode and {} otherwise
(options["dev"] overrides the dev follows test rule, for the tests of this file).
"""
import os
import sys

FLAGS = ("--test", "--voice-files", "--duck", "--focus", "--sim-play")
_sup = None


def modes(argv):
    """(test, duck, focus) from the command line. --duck and --focus only mean something with --test."""
    test_mode = "--test" in argv or "--voice-files" in argv
    return test_mode, test_mode and "--duck" in argv, test_mode and "--focus" in argv


def sim_play_mode(argv):
    """--sim-play from the command line. It only means something with --test, like --duck and --focus."""
    return modes(argv)[0] and "--sim-play" in argv


def make_options(test=False, dev=None, duck=False, focus=False, sim_play=False):
    if not test:
        return {}
    return {"test": True, "dev": test if dev is None else dev, "duck": bool(duck), "focus": bool(focus), "sim_play": bool(sim_play)}


def adjust(table, options):
    """Change the part table for test mode (called by aot3_supervisor.parts after it built the table of the installed mods)."""
    if not options.get("test"):
        return
    ai = os.path.join(_sup.MODS, "aot3-ai-companions")
    if "tts" in table:
        cmd = table["tts"]["cmd"]
        cmd += ["--wav-dir", os.path.join(ai, "voice_tests", "server")]
        if options.get("duck"):
            cmd += ["--duck-wav"]       # duck the game mixer entry while a WAV render plays
        if options.get("sim_play"):
            cmd += ["--sim-play"]       # with --wav-dir: play each WAV line in real time to nobody (lip blocks are sent)
    if "overlay" in table and not options.get("focus"):
        cmd = table["overlay"]["cmd"]
        while "--allow-focus" in cmd:
            cmd.remove("--allow-focus")
    if "menu" in table and not options.get("focus"):
        table["menu"]["cmd"] += ["--no-focus"]
    if "modloaderui" in table:
        table["modloaderui"]["cmd"] += ["--test"]
    if options.get("dev", True):
        if "gamestate" in table:
            table["gamestate"]["env"] = {"AOT3_DEV": "1"}      # for this child only, the other two take --dev (they read the variable too)
        for name in ("talk", "hotkeys"):
            if name in table:
                table[name]["cmd"] += ["--dev"]


def forward(options):
    """The switches the background supervisor (the `run` that `start` launches) must be given again."""
    if not options.get("test"):
        return []
    return ["--test"] + (["--duck"] if options.get("duck") else []) + (["--focus"] if options.get("focus") else []) \
        + (["--sim-play"] if options.get("sim_play") else [])


def banner(options):
    return " (test mode)" if options.get("test") else ""


def state(options):
    return {"test": bool(options.get("test"))}


# ---- the old call shapes, for the tests and the live round tools of the developers' tree
def parts(test=False, dev=None, duck=False, focus=False, py=None, runtime=None, sim_play=False):
    return _sup.parts(py=py, runtime=runtime, options=make_options(test, dev, duck, focus, sim_play))


def start(test, duck=False, focus=False, sim_play=False):
    return _sup.start(make_options(test, None, duck, focus, sim_play))


def run(test=False, duck=False, focus=False, game=None, sim_play=False, **kw):
    return _sup.run(make_options(test, None, duck, focus, sim_play), game=game, **kw)


def install(sup, argv=None, options=None):
    """Called by aot3_supervisor.load_extension: registers the hooks and takes the switches out of argv into options."""
    global _sup
    _sup = sup
    me = sys.modules[__name__]
    if me not in sup.EXTENSIONS:
        sup.EXTENSIONS.append(me)
    if argv is None:
        return me
    test, duck, focus = modes(argv)
    sim = sim_play_mode(argv)
    for flag in FLAGS:
        while flag in argv:
            argv.remove(flag)
    if options is not None:
        options.update(make_options(test, None, duck, focus, sim))
    return me
