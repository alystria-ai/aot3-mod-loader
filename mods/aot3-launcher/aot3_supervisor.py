"""AOT3 supervisor, the part of AOT3 Launcher that starts the mods' helper programs (it ships with AOT3 Mod Loader).

A player never runs this by hand. AOT3 Launcher (a plugin of AOT3 Mod Loader) starts it hidden when the game starts, with
`run --game-pid N --game-start T`, and it stops every mod when that game process is gone. The commands below are for looking at the parts.

It starts the parts of the mods that are installed and nothing else, so the Mod Loader download works alone, with Menu Creation
and with AI Companions. A part belongs to a mod folder in <game>\\aot3mods\\mods: when the folder is not there the part
is not started and nothing is reported. The folder of another author's mod can list its own parts in a parts.json (below).

python aot3_supervisor.py start             start the supervisor in the background (hidden), no game watch
python aot3_supervisor.py stop             stop the supervisor and every part it started
python aot3_supervisor.py status           health of every part
python aot3_supervisor.py run [--game-pid N --game-start T]
                                           the supervisor itself (used by start and by AOT3 Launcher)
python aot3_supervisor.py --help           this text
(aot3-ai-companions\\aot3_companions.py is the old name of this file and takes the same commands.)

--game-pid N --game-start T make the supervisor follow one game process. T is the creation time of the process as a Windows
FILETIME number (100 ns steps since 1601), so a process id that Windows reused for another program is not mistaken for the game.
Every second the supervisor checks that the same process is alive. When it is gone the supervisor stops every part it started
(it asks every part to quit, waits up to STOP_GRACE seconds, then ends the rest with their child processes) and exits. Without
--game-pid it keeps running until `stop`, as before.

How a part is asked to quit: every part runs through `python aot3_supervisor.py part <script> [args]` (see run_part). That small
wrapper runs the part's own script unchanged and listens on its standard input, which is a pipe from the supervisor. The line
"quit" (or the end of the pipe, when the supervisor is gone) makes the wrapper end the part's main loop the way Ctrl+C would
(a window program gets its message loop stopped instead), so the part's own `finally` blocks and atexit handlers run, its
sockets close, and it exits with code 0. A part needs no code of its own for this. taskkill without /F cannot do it, because it
only sends WM_CLOSE to windows and a part without a window (nine of the eleven) answers "can only be terminated forcefully".
Only a part that is still there after STOP_GRACE seconds (hung) is ended with taskkill /T /F.

Which Python runs the parts: the one bundled in the download, <game>\\aot3mods\\runtime (its runtime.json holds paths relative
to itself, so nothing is set up). A developer tree has no bundle, and then the runtime.json in the data folder (AOT3_DATA or
%LOCALAPPDATA%\\AOT3Mods) names one. With neither, the Python that runs the supervisor is used instead (the dev tree also keeps
its venv-tts for the voice server then). With a runtime, PYTHONHOME, PYTHONPATH and
PYTHONSTARTUP, and the library folders of a Tcl of another program, are removed from the environment of every part, because they would override the runtime's own.

Parts, each a local service on 127.0.0.1 (a part that is already running is used, not restarted). The download that holds
the mod is in the last column. A part is "required" when its mod folder is installed and the mods cannot work without it:
  gamestate  AOT3 Game State        8797   required           Mod Loader
  hotkeys    AOT3 Hotkeys           8802   optional (rebindable keys)                 Mod Loader
  events     AOT3 Events            8803   optional (calm moments, area and objective changes)   Mod Loader
  overlay    AOT3 Overlay           8796   required for typed talk and subtitles      Menu Creation
  settings   AOT3 Settings          8801   optional (settings page and in game quick menu)   Menu Creation
  menu       AOT3 Menu              8804   optional (draws the F9 menu, Settings falls back to the Overlay without it)   Menu Creation
  gateway    AOT3 AI Gateway        8800   optional (the brain asks Gemini and Groq directly without it)   AI Companions
  brain      chat brain (Gemini)    8795   required           AI Companions
  tts        AOT3 Voice             8806   optional (replies are text only without it)   AI Companions (8766 before it had a parts.json, see voice_port)
  talk       keys F6, F7 and F8     8798   required. Also runs the speak up loop (aot3_speakup.py) as a thread, so speak up
                                           is no part of its own. It needs events and does nothing while speakup_on is off
  manager    Companion Manager page 8799   optional (F8 opens it in the browser)   AI Companions
  modloaderui  Mod Loader window    8805   optional (hidden until its key, F3)   Mod Loader
mods.txt in the mods folder switches parts off (`events : 0`), and supervisor.control in the logs folder asks a running
supervisor to restart, stop or start a part. Both are described in supervisor_control.py.
Another author's mod lists its parts in <its folder>/parts.json: {"format": 1, "parts": [{"name": "x", "script": "x.py", "port": 8900,
"args": ["--flag"], "optional": true}]}. The script runs in its own folder with the mods' Python. name is lower case letters, digits,
- and _, the port is 1024 to 65535 and must not be one of the ports above or another part's. A bad entry is logged and left out.
The supervisor checks every 5 s and restarts a part that died, with backoff (2, 5, 15, 30, 60 s).
A part that dies 5 times in 10 minutes is left down and logged. Only one supervisor runs at a time: a second one says so and exits.

When a required part (gamestate, overlay, brain, talk) is left down, or cannot start because a file is missing, the supervisor
writes setup-required.json into the data folder and shows a Windows balloon notification (no window, no focus) or, when the
Overlay is up, an Overlay toast. The format is in the README of AOT3 Launcher, section "When something is wrong". The file is
removed again when the supervisor starts and when the parts named in it are up.
"""
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request

if os.path.dirname(os.path.abspath(__file__)) not in [os.path.abspath(p) for p in sys.path if p]:
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))     # imported from another folder (tests, the Mod Loader window)
# Python's platform module asks Windows (WMI) through _wmi, which waits 0.1 s and then returns while its thread still uses the freed memory: on a
# busy PC that ends the process with 0xC0000005 (forced here with Python 3.12.10, very likely the gateway crash of 7 players, December 2026). Every part starts through
# this file, so without _wmi here platform reads the same facts from sys and the environment, in every part and in this supervisor.
sys.modules["_wmi"] = None


class LateHTTPSHandler(urllib.request.HTTPSHandler):
    """urllib reads every certificate of Windows (about 0.1 s of processor time) for each opener it builds, also for the many that only ever
    talk to this PC over plain http. Here an opener makes the same context when it is first asked for, at its first https request. One that
    is given a context or check_hostname works as always."""

    def __init__(self, debuglevel=None, context=None, check_hostname=None):
        super().__init__(debuglevel, False if context is None and check_hostname is None else context, check_hostname)

    @property
    def _context(self):
        if self._made is False:
            self._made = http.client._create_https_context(http.client.HTTPSConnection._http_vsn)
        return self._made

    @_context.setter
    def _context(self, value):
        self._made = value


urllib.request.HTTPSHandler = LateHTTPSHandler        # for every part, like _wmi above
import supervisor_control  # noqa: E402  mods.txt and supervisor.control, beside this file

HERE = os.path.dirname(os.path.abspath(__file__))     # <game>\aot3mods\mods\aot3-launcher
MODS = os.path.dirname(HERE)
ROOT = os.path.dirname(MODS)
AI = os.path.join(MODS, "aot3-ai-companions")          # the AI Companions download's folders, when installed
VOICE = os.path.join(MODS, "aot3-voice")
BUNDLE_DIR = os.path.join(ROOT, "runtime")          # <game>\aot3mods\runtime in the download, the Python of the mods
# The logs of the supervisor and of every part it starts. They stay in the AI Companions folder when that mod is installed (where
# they always were, so reports and notes that name that folder keep working), else they are in the launcher's own folder.
LOGS = os.path.join(AI if os.path.isdir(AI) else HERE, "logs")
PIDFILE = os.path.join(LOGS, "supervisor.json")
os.makedirs(LOGS, exist_ok=True)
TTS_PY = os.path.join(ROOT, "venv-tts", "Scripts", "python.exe")
NO_WINDOW = 0x08000000
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
NORMAL_PRIORITY_CLASS = 0x00000020
# Every part runs at below normal priority once it is up (see hurry_until_ready), so when the CPU is short the game's own threads win and the mods wait (a player with Game State,
# Hotkeys and Events saw a performance hit, 13 Dec 2026: the parts ran at the same priority as the game). A part whose table entry says
# "priority": "normal" keeps the normal one. That is the voice server only: it plays the audio itself and a starved audio thread crackles.
# TCL_LIBRARY and its sisters are left behind by other programs with a Tcl of their own: with one of them set no window opens.
CLEAR_ENV = ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "TCL_LIBRARY", "TK_LIBRARY", "TIX_LIBRARY")
# numpy's OpenBLAS starts one thread per CPU core (up to 24) with a 32 MB buffer each the moment numpy is imported. No part does
# big matrix maths, so one thread is enough: on a 32 thread PC that is 775 MB less committed memory and 23 fewer threads in every
# part that imports numpy (Game State, the voice server). A value the player set himself is kept.
# A part writes into its log through a pipe, which Python would encode in the code page of the PC: one line that names a folder with a
# letter the code page does not have (the Windows user name) then ends the part. UTF-8 holds every letter.
PART_ENV_DEFAULTS = {"OPENBLAS_NUM_THREADS": "1", "PYTHONIOENCODING": "utf-8:backslashreplace"}
BACKOFF = [2, 5, 15, 30, 60]
PART_POLL = 5.0          # seconds between looks at the parts
GAME_POLL = 1.0          # seconds between looks at the game (only with --game-pid), so a game exit is seen quickly
STOP_GRACE = 8.0         # seconds the parts get to quit by themselves before they are ended (a part that quits leaves at once)
STOP_FILE_NAME = "supervisor.stop"   # `stop` writes it into the logs folder, the supervisor sees it within a second and quits politely
SETUP_REQUIRED = "setup-required.json"
LOCK_NAME = "Local\\AOT3Mods_Supervisor"
PART_NAMES = {"gamestate": "AOT3 Game State", "overlay": "AOT3 Overlay", "brain": "the chat brain", "talk": "the talk service"}
# the download that holds each required part, for the one line fix of a notice
PART_DOWNLOADS = {"gamestate": "Mod Loader", "overlay": "Menu Creation", "brain": "AI Companions", "talk": "AI Companions"}
PARTS_JSON = "parts.json"
# the mod folders the table in parts() already knows, and the ports of all parts (also of mods that are not installed)
OWN_FOLDERS = ("aot3-gamestate", "aot3-overlay", "aot3-ai-gateway", "aot3-ai-companions", "aot3-voice", "aot3-hotkeys", "aot3-events",
               "aot3-settings", "aot3-menu", "aot3-modloader")
KNOWN_PORTS = (8766, 8795, 8796, 8797, 8798, 8799, 8800, 8801, 8802, 8803, 8804, 8805, 8806)
USAGE = """AOT3 supervisor. A player never runs this by hand, AOT3 Launcher starts it with the game.

python aot3_supervisor.py start             start the supervisor in the background (hidden), no game watch
python aot3_supervisor.py stop             stop the supervisor and every part it started
python aot3_supervisor.py status           health of every part
python aot3_supervisor.py run [--game-pid N --game-start T]
                                           the supervisor itself (used by start and by AOT3 Launcher)
python aot3_supervisor.py --help           this text

With --game-pid the supervisor follows that game process and stops every part when it is gone. Exit code 2 means an unknown
command or a bad option."""


# ---------------------------------------------------------------------- data folder and runtime
def data_dir():
    return os.environ.get("AOT3_DATA") or os.path.join(os.environ.get("LOCALAPPDATA") or HERE, "AOT3Mods")


def _runtime_from(folder, relative_ok):
    """{"python", "pythonw", "version"} from <folder>\\runtime.json, or None when the file is missing, is not a JSON object, or
    names a python.exe that is not there. A path in a bundled runtime.json is relative to the file, a path in the data folder's
    copy (a developer tree) must be absolute."""
    try:
        with open(os.path.join(folder, "runtime.json"), encoding="utf-8-sig") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None

    def resolve(value):
        if not isinstance(value, str) or not value:
            return None
        if not os.path.isabs(value):
            if not relative_ok:
                return None
            value = os.path.normpath(os.path.join(folder, value))
        return value if os.path.isfile(value) else None
    py, pyw = resolve(doc.get("python")), resolve(doc.get("pythonw"))
    if not py:
        return None
    return {"python": py, "pythonw": pyw, "version": doc.get("version")}


def read_runtime(data=None, bundle=None):
    """The Python of the mods, or None when there is no usable runtime. The download carries its own Python in
    <game>\\aot3mods\\runtime (found by relative path, never set up), so that one comes first. Without it (a developer tree) the
    runtime.json in the data folder names one."""
    return _runtime_from(bundle or BUNDLE_DIR, True) or _runtime_from(data or data_dir(), False)


def python_exe(runtime=None):
    """The Python for every part: the runtime's python.exe, else the one running this file (never pythonw)."""
    runtime = runtime if runtime is not None else read_runtime()
    return runtime["python"] if runtime else sys.executable.replace("pythonw.exe", "python.exe")


def child_env(extra=None, clean=False):
    """The environment of a part. clean removes the variables that would override a runtime's own library folders.
    PART_ENV_DEFAULTS are added unless the player's environment or the part already sets them."""
    env = dict(os.environ)
    if clean:
        for key in list(env):
            if key.upper() in CLEAR_ENV:
                del env[key]
    upper = {k.upper() for k in env}
    for key, value in PART_ENV_DEFAULTS.items():
        if key not in upper:
            env[key] = value
    env.update(extra or {})
    return env


EXTENSIONS = []     # modules of the developers' tree that adjust the part table (see load_extension), empty in a download


def voice_port(folder):
    """The port the installed AOT3 Voice listens on by itself, from its own parts.json. An AOT3 Voice without that file is an older one on 8766:
    its talk service looks for it there, so it is not told another port."""
    try:
        with open(os.path.join(folder, PARTS_JSON), encoding="utf-8-sig") as f:
            port = json.load(f)["parts"][0]["port"]
        return port if isinstance(port, int) and 1024 <= port <= 65535 else 8766
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return 8766


def parts(py=None, runtime=None, options=None):
    """The parts of the mods that are installed: a part is in the table only when the folder of its mod is in the mods folder.
    options is handed to the extensions (a dict, empty for a player)."""
    runtime = runtime if runtime is not None else read_runtime()
    PY = py or python_exe(runtime)
    ai = os.path.join(MODS, "aot3-ai-companions")
    voice = os.path.join(MODS, "aot3-voice")
    # The voice server is its own mod, AOT3 Voice (mods\aot3-voice). The dev tree runs it in the research folder's venv when
    # that exists and no runtime is set up. Every other install runs it with the same Python as the other parts.
    tts_py = TTS_PY if (runtime is None and py is None and os.path.exists(TTS_PY)) else PY
    tts = [tts_py, "aot3_voice.py", "--voice", "george",
           "--clips-dir", os.path.join(ai, "voices", "clips"), "--casting", os.path.join(ai, "voices", "casting.json"),
           "--characters-dir", os.path.join(ai, "characters"),
           "--default-clip", os.path.join(ai, "voices", "clips", "pool_male_1.wav")]
    overlay = [PY, "aot3_overlay.py", "--target-title", "AOT3", "--log", "overlay.log", "--allow-focus"]
    table = {
        # Game State keeps the normal class (branch gs-busy-stall): at below normal the whole part stood still for 2 to 9 s on a
        # PC whose cores were all busy, and every part that polls it timed out. It stays light by what it does (screen read on demand, scans only
        # when the pool is lost, two threads, resident pages), not by waiting for free cores.
        "gamestate": {"cmd": [PY, "aot3_gamestate.py"], "cwd": os.path.join(MODS, "aot3-gamestate"), "port": 8797, "priority": "normal"},
        "overlay": {"cmd": overlay, "cwd": os.path.join(MODS, "aot3-overlay"), "port": 8796},
        "gateway": {"cmd": [PY, "aot3_gateway.py", "--port", "8800"], "cwd": os.path.join(MODS, "aot3-ai-gateway"), "port": 8800,
                    "optional": True},
        "brain": {"cmd": [PY, "aot3_brain.py", "--port", "8795"], "cwd": ai, "port": 8795},
        "tts": {"cmd": tts, "cwd": voice, "port": voice_port(voice), "optional": True, "priority": "normal"},
        "talk": {"cmd": [PY, "aot3_talk.py"], "cwd": ai, "port": 8798},
        "manager": {"cmd": [PY, "aot3_manager.py"], "cwd": ai, "port": 8799, "optional": True},
        "hotkeys": {"cmd": [PY, "aot3_hotkeys.py", "--port", "8802"], "cwd": os.path.join(MODS, "aot3-hotkeys"), "port": 8802, "optional": True},
        "events": {"cmd": [PY, "aot3_events.py", "--port", "8803"], "cwd": os.path.join(MODS, "aot3-events"), "port": 8803, "optional": True},
        "settings": {"cmd": [PY, "aot3_settings.py", "--port", "8801"], "cwd": os.path.join(MODS, "aot3-settings"), "port": 8801, "optional": True},
        # AOT3 Menu draws the F9 menu.
        "menu": {"cmd": [PY, "aot3_menu.py", "--port", "8804", "--target-title", "AOT3"],
                 "cwd": os.path.join(MODS, "aot3-menu"), "port": 8804, "optional": True},
        # the Mod Loader window (like the UE4SS GUI). It waits hidden for its key.
        "modloaderui": {"cmd": [PY, "modloader_ui.py", "--port", "8805", "--target-title", "AOT3"],
                        "cwd": os.path.join(MODS, "aot3-modloader"), "port": 8805, "optional": True},
    }
    table = {name: p for name, p in table.items() if os.path.isdir(p["cwd"])}      # only the mods that are installed
    for ext in EXTENSIONS:
        ext.adjust(table, options or {})
    table.update(extra_parts(PY, table))
    return proof_table(table)


def extra_parts(py, known):
    """The parts other authors' mods list in <mod folder>/parts.json, for every folder of the mods folder that none of the parts above
    belongs to. {name: part}. A bad file or entry is logged and left out, one mod's mistake never stops the others."""
    out = {}
    try:
        folders = sorted(os.listdir(MODS))
    except OSError:
        return out
    taken_ports = {p["port"] for p in known.values()} | set(KNOWN_PORTS)
    for folder in folders:
        path = os.path.join(MODS, folder, PARTS_JSON)
        if folder in OWN_FOLDERS or not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8-sig") as f:
                doc = json.load(f)
            entries = doc["parts"] if isinstance(doc, dict) and doc.get("format") == 1 and isinstance(doc.get("parts"), list) else None
        except (OSError, ValueError, KeyError):
            entries = None
        if entries is None:
            log("%s/%s cannot be used (not format 1 with a parts list), its parts are not started" % (folder, PARTS_JSON))
            continue
        for e in entries:
            name, script, port, args = (e.get("name"), e.get("script"), e.get("port"), e.get("args", [])) if isinstance(e, dict) else (None,) * 4
            args = [] if args is None else args
            bad = ""
            if not isinstance(name, str) or not re.match(r"^[a-z0-9][a-z0-9_-]{0,39}$", name) or name in known or name in out:
                bad = "its name is missing, not lower case letters, digits, - and _, or already used"
            elif not isinstance(script, str) or not re.match(r"^[A-Za-z0-9_.-]+\.py$", script):
                bad = "script must be a file name ending in .py, in the mod folder"
            elif not isinstance(port, int) or isinstance(port, bool) or not 1024 <= port <= 65535 or port in taken_ports:
                bad = "port must be a number from 1024 to 65535 that no other part uses"
            elif not isinstance(args, list) or not all(isinstance(a, str) for a in args):
                bad = "args must be a list of text"
            if bad:
                log("%s/%s: part %r left out, %s" % (folder, PARTS_JSON, name, bad))
                continue
            taken_ports.add(port)
            out[name] = {"cmd": [py, script] + args, "cwd": os.path.join(MODS, folder), "port": port, "optional": True}
    return out


PROOF_SHIFT_ENV = "AOT3_INSTALL_PROOF_PORT_SHIFT"
PROOF_TITLE = "AOT3 install proof, no such window"


def proof_table(table):
    """The install proof (mods\\prove_install.py) runs the whole mod set from a freshly extracted download while a real game session
    may be running on the same PC. With AOT3_INSTALL_PROOF_PORT_SHIFT=N every part listens N ports higher and the Overlay and the
    Menu look for a window title that does not exist, so a proof never touches the real services or the real game window.
    Without the variable the table is returned as it is."""
    try:
        shift = int(os.environ.get(PROOF_SHIFT_ENV) or 0)
    except ValueError:
        shift = 0
    if not shift:
        return table
    for p in table.values():
        p["port"] += shift
        cmd = p["cmd"]
        if "--port" in cmd:
            cmd[cmd.index("--port") + 1] = str(p["port"])
        else:
            cmd += ["--port", str(p["port"])]
        for i, a in enumerate(cmd):
            if a == "AOT3" and cmd[i - 1] == "--target-title":
                cmd[i] = PROOF_TITLE
        while "--allow-focus" in cmd:
            cmd.remove("--allow-focus")
    return table


_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # the parts are local: never through a proxy of Windows


def healthy(port):
    # Windows takes about 2 s to give up on a connection to a port nobody listens on, so look with a short plain connect first.
    # Eleven parts that are not up yet would otherwise cost the supervisor 20 s per pass.
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.4).close()
    except OSError:
        return False
    try:
        with _LOCAL.open("http://127.0.0.1:%d/health" % port, timeout=2) as r:
            return json.loads(r.read()).get("ok", True)
    except Exception:
        return False


def healthy_ports(ports):
    """The ports of `ports` that answer, all asked at the same time: a closed port takes 0.4 s, one after the other that held the last part back 5 s."""
    up = []
    asks = [threading.Thread(target=lambda port=port: healthy(port) and up.append(port), daemon=True) for port in ports]
    for t in asks:
        t.start()
    for t in asks:
        t.join()
    return up


def stop_file():
    """The file `stop` writes to ask a running supervisor to quit its parts politely and exit (looked up at call time)."""
    return os.path.join(LOGS, STOP_FILE_NAME)


_pidfile_error = [""]


def write_pidfile(doc):
    """The pid file is only for `stop` and `status`: a full disk or a path Windows refuses must not end the mods. Said once in the log."""
    try:
        with open(PIDFILE, "w") as f:
            json.dump(doc, f)
        _pidfile_error[0] = ""
    except OSError as exc:
        if _pidfile_error[0] != str(exc.errno):
            _pidfile_error[0] = str(exc.errno)
            log("supervisor.json could not be written (error %s), the mods run on without it" % exc.errno)


def log(msg):
    try:
        with open(os.path.join(LOGS, "supervisor.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:                  # a full disk: the mods run on without a log
        pass


def part_command(cmd):
    """The command that really starts a part: the part's python and script run through the quit wrapper (run_part), so the part
    can be asked to quit. cmd is [python, script.py, args...]. A cmd that does not start with a .py script is left alone."""
    if len(cmd) >= 2 and str(cmd[1]).lower().endswith(".py"):
        return [cmd[0], os.path.abspath(__file__), "part"] + list(cmd[1:])
    return list(cmd)


def part_priority_flags(p):
    """The process creation flag for the priority of a part: below normal, unless the part's entry asks for "normal" (then the normal
    class is asked for by name, so it is not the below normal one the supervisor itself may have inherited)."""
    return NORMAL_PRIORITY_CLASS if p.get("priority") == "normal" else BELOW_NORMAL_PRIORITY_CLASS


def spawn(name, p, clean=False):
    try:
        out = open(os.path.join(LOGS, name + ".log"), "ab", buffering=0)
        out.write(b"\n--- start %s ---\n" % time.strftime("%H:%M:%S").encode())
    except OSError:                  # a full disk: the part runs without a log
        out = open(os.devnull, "ab")
    env = child_env(p.get("env"), clean)      # extra variables for this child only, and PART_ENV_DEFAULTS
    cmd, flags = part_command(p["cmd"]), part_priority_flags(p)
    if flags == BELOW_NORMAL_PRIORITY_CLASS and cmd != p["cmd"]:      # run_part lowers the class itself, see hurry_until_ready
        env[LOWER_ENV], flags = "1", NORMAL_PRIORITY_CLASS
    try:
        # stdin is the pipe the supervisor asks the part to quit through (run_part reads it)
        return subprocess.Popen(cmd, cwd=p["cwd"], env=env, stdin=subprocess.PIPE, stdout=out,
                                stderr=subprocess.STDOUT, creationflags=NO_WINDOW | flags)
    finally:
        out.close()           # the child has its own copy of the handle


# ---------------------------------------------------------------------- the quit wrapper (runs inside every part)
class PartQuit:
    """What the quit wrapper puts into `builtins.AOT3_PART_QUIT` for the part's script to find. `is_set()` becomes true when the
    supervisor asked the part to quit, so a part with its own main loop can look at it from its own thread and leave, without
    anybody calling into its loop from another thread. A part that wants a guaranteed end sets `hard_after` (seconds): when the part
    has not left that long after the request, the wrapper runs the exit hooks itself and ends the process with exit code 0. Without
    `hard_after` nothing is forced here, the supervisor's own grace time (STOP_GRACE) is the only limit."""

    def __init__(self):
        self.event = threading.Event()
        self.hard_after = None

    def is_set(self):
        return self.event.is_set()


def run_script(script):
    """Run the file as __main__. Not runpy.run_path: that compiles the source on every start, up to 5000 lines, and the process keeps some of the
    memory it took. The loader of `import` keeps the compiled file in __pycache__ and makes a new one when the source changed."""
    import types
    from importlib.machinery import SourceFileLoader
    main = types.ModuleType("__main__")
    main.__file__, main.__cached__, main.__builtins__ = script, None, __builtins__
    main.__loader__ = SourceFileLoader("__main__", script)
    sys.modules["__main__"] = main
    exec(main.__loader__.get_code("__main__"), main.__dict__)


LOWER_ENV = "AOT3_PART_BELOW_NORMAL"
START_HURRY_S = 60.0     # a part that opens no port goes below normal after this long
READY_S = 5.0            # and one that opened its port after this long: windows, word tables and the first answers come after the port


def hurry_until_ready():
    """The part runs at normal priority until shortly after it opened its port, then below normal. With everything below normal from the first
    moment, a part with 0.2 s of work to do needed over a minute to start on a PC whose cores the game kept busy. The whole process, not only
    its main thread: Python waits for every new thread to run. A program the part starts meanwhile is below normal from its first moment."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32")
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    listen, start = socket.socket.listen, subprocess.Popen.__init__

    def settle(after):
        t = threading.Timer(after, k.SetPriorityClass, (k.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS))
        t.daemon = True
        t.start()

    def first_listen(self, *args):
        socket.socket.listen = listen
        listen(self, *args)
        settle(READY_S)

    def start_below(self, *args, creationflags=0, **kw):
        any_class = 0x40 | 0x80 | 0x100 | BELOW_NORMAL_PRIORITY_CLASS | NORMAL_PRIORITY_CLASS | 0x8000
        start(self, *args, creationflags=creationflags if creationflags & any_class else creationflags | BELOW_NORMAL_PRIORITY_CLASS, **kw)
    socket.socket.listen, subprocess.Popen.__init__ = first_listen, start_below
    settle(START_HURRY_S)


def run_part(argv):
    """python aot3_supervisor.py part <script.py> [args]: run the part's script as `python script.py args` would (same __main__,
    same sys.argv, its folder first on sys.path) and quit cleanly when the supervisor asks. A thread reads the pipe on stdin.
    The line "quit", or the end of the pipe (the supervisor is gone), ends the part's main loop like Ctrl+C: _thread.interrupt_main,
    or, for a window program (Tk is loaded), the Tk main loop is stopped from inside. Then the part's own finally blocks run, atexit
    handlers run, logging is flushed and the process leaves with exit code 0, even when a thread that is not a daemon is left.
    A part that ends by itself, or with sys.exit(code), keeps its own exit code."""
    import atexit
    import faulthandler
    import logging
    import threading
    import _thread
    if not argv:
        print("aot3_supervisor.py part: needs a script", file=sys.stderr)
        return 2
    try:
        faulthandler.enable()        # a crash of native code leaves the Python lines it came from in the part's log
    except Exception:                # noqa: BLE001  no stderr
        pass
    script = os.path.abspath(argv[0])
    sys.argv = [script] + list(argv[1:])
    sys.path[0] = os.path.dirname(script)
    part_quit = PartQuit()
    quitting = part_quit.event
    import builtins
    builtins.AOT3_PART_QUIT = part_quit

    def ask_main_to_end():
        quitting.set()
        tk = sys.modules.get("tkinter")
        root = getattr(tk, "_default_root", None) if tk else None
        if root is not None:
            # A call into Tk from this thread waits until the Tk thread has run it, and that wait has no end when the Tk loop does
            # not run events (live round L16: 5 of 13 window parts needed the 8 s force end). So it goes from a thread of its own,
            # and the window also looks at part_quit itself from inside its loop. The hard end below is the last resort.
            def tk_quit():
                try:
                    root.after(0, root.quit)         # the Tk main loop returns, the part's finally blocks run
                except Exception:                    # noqa: BLE001  Tk not ready or already gone: the interrupt
                    _thread.interrupt_main()
            threading.Thread(target=tk_quit, name="aot3-tk-quit", daemon=True).start()
        else:
            _thread.interrupt_main()
        if part_quit.hard_after:
            def hard_end():
                time.sleep(part_quit.hard_after)
                leave(0)
            threading.Thread(target=hard_end, name="aot3-hard-end", daemon=True).start()

    def listen():
        try:
            while listen_fd >= 0:
                data = os.read(listen_fd, 64)
                if not data or b"quit" in data:      # "quit", or end of pipe: the supervisor is gone
                    return ask_main_to_end()
        except OSError:                              # no pipe to read (started by hand without one): never quit by itself
            return None
    listen_fd = 0
    try:                                             # move the pipe to a private handle, so the part cannot read it by mistake
        listen_fd = os.dup(0)
        devnull = os.open(os.devnull, os.O_RDONLY)
        os.dup2(devnull, 0)
        os.close(devnull)
        sys.stdin = open(os.devnull, "r")
    except OSError:
        listen_fd = -1                               # no standard input at all: the part is never asked, only ended by force
    threading.Thread(target=listen, name="aot3-quit-listener", daemon=True).start()

    def leave(code):
        """The ending of a quit: atexit handlers, logs, then exit at once (a stray non daemon thread must not keep the part alive)."""
        try:
            atexit._run_exitfuncs()
            logging.shutdown()
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:                            # noqa: BLE001
            pass
        os._exit(code)

    def code_of(exc):
        if exc.code is None:
            return 0
        if isinstance(exc.code, int):
            return exc.code
        print(exc.code, file=sys.stderr)
        return 1
    if os.environ.pop(LOWER_ENV, None):
        hurry_until_ready()
    try:
        try:
            run_script(script)
            code = 0
        except SystemExit as exc:
            code = code_of(exc)
    except KeyboardInterrupt:                        # our own interrupt (or Ctrl+C): a clean quit
        return leave(0)
    if quitting.is_set():
        return leave(code)
    return code


# ---------------------------------------------------------------------- Windows helpers (ctypes, loaded when needed)
def _k32():
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.GetProcessTimes.restype = wintypes.BOOL
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CreateMutexW.restype = wintypes.HANDLE
    k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.SetInformationJobObject.restype = wintypes.BOOL
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.AssignProcessToJobObject.restype = wintypes.BOOL
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.TerminateJobObject.restype = wintypes.BOOL
    k.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k.QueryInformationJobObject.restype = wintypes.BOOL
    k.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    return k


def _filetime(ft):
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def process_start(pid):
    """Creation time of a process as a FILETIME number, or 0 when it cannot be read (gone, or no access)."""
    import ctypes
    from ctypes import wintypes
    k = _k32()
    h = k.OpenProcess(0x1000, False, int(pid))                      # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return 0
    try:
        c, e, kt, u = (wintypes.FILETIME() for _ in range(4))
        if k.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt), ctypes.byref(u)):
            return _filetime(c)
        return 0
    finally:
        k.CloseHandle(h)


def game_alive(pid, start=0):
    """True while the process pid is running and, when start is given, was created at that time. A process id that Windows gave
    to another program after the game ended does not count. A process that cannot be opened for a reason other than being gone
    (access denied) is taken as alive, since nothing can be proven."""
    import ctypes
    from ctypes import wintypes
    k = _k32()
    h = k.OpenProcess(0x100000 | 0x1000, False, int(pid))          # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ctypes.get_last_error() == 5                         # ERROR_ACCESS_DENIED
    try:
        if k.WaitForSingleObject(h, 0) == 0:                        # signalled: the process has ended
            return False
        if start:
            c, e, kt, u = (wintypes.FILETIME() for _ in range(4))
            if k.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt), ctypes.byref(u)) and _filetime(c) != int(start):
                return False
        return True
    finally:
        k.CloseHandle(h)


def take_single_instance(name=LOCK_NAME):
    """The handle of the supervisor's named mutex, 0 when no mutex could be made (the mods are not blocked over that), or None
    when another supervisor already holds the name. The name is released when the handle is closed or the process ends."""
    import ctypes
    k = _k32()
    h = k.CreateMutexW(None, False, name)
    if not h:
        return 0
    if ctypes.get_last_error() == 183:                               # ERROR_ALREADY_EXISTS
        k.CloseHandle(h)
        return None
    return h


class KillJob:
    """A Windows job object that ends every process in it when the supervisor itself ends, however it ends. It is what stops
    a part's own children (the Gateway's llama-server, for example) when a part or the supervisor is killed."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.k = _k32()
        self.handle = self.k.CreateJobObjectW(None, None)

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        class Io(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOps", "WriteOps", "OtherOps", "ReadBytes", "WriteBytes", "OtherBytes")]

        class Extended(ctypes.Structure):
            _fields_ = [("Basic", Basic), ("Io", Io), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]
        info = Extended()
        info.Basic.LimitFlags = 0x2000                                # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        self.ok = bool(self.handle) and bool(self.k.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info)))

    def add(self, proc):
        if self.ok:
            try:
                return bool(self.k.AssignProcessToJobObject(self.handle, int(proc._handle)))
            except Exception:
                return False
        return False

    def pids(self):
        """The ids of the processes in the job right now (JobObjectBasicProcessIdList), at most 256."""
        import ctypes
        from ctypes import wintypes

        class IdList(ctypes.Structure):
            _fields_ = [("Assigned", wintypes.DWORD), ("InList", wintypes.DWORD), ("Ids", ctypes.c_size_t * 256)]
        info = IdList()
        if self.handle and self.k.QueryInformationJobObject(self.handle, 3, ctypes.byref(info), ctypes.sizeof(info), None):
            return [int(info.Ids[n]) for n in range(min(int(info.InList), 256))]
        return []

    def close(self, wait=5.0):
        """End whatever is still in the job (the children that a part left behind when it quit), wait until those processes are
        really gone (they are ended in the background by Windows), then let go of the job."""
        if self.handle:
            if self.ok:
                held = []
                for pid in self.pids():
                    h = self.k.OpenProcess(0x100000, False, pid)                 # SYNCHRONIZE
                    if h:
                        held.append(h)
                self.k.TerminateJobObject(self.handle, 1)
                end = time.time() + wait
                for h in held:
                    self.k.WaitForSingleObject(h, max(0, int((end - time.time()) * 1000)))
                    self.k.CloseHandle(h)
            self.k.CloseHandle(self.handle)
            self.handle = None


# ---------------------------------------------------------------------- stopping
def _taskkill(pid, force):
    args = ["taskkill", "/PID", str(pid), "/T"] + (["/F"] if force else [])
    return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)


def close_pipe(proc):
    """Close the supervisor's end of a part's quit pipe (for a part that has ended, or has been asked)."""
    try:
        if getattr(proc, "stdin", None) is not None:
            proc.stdin.close()
    except (OSError, ValueError):
        pass


def ask_to_quit(proc):
    """Ask one part to quit: the line "quit" down the pipe that run_part listens on. A process without that pipe (not started by
    spawn) is asked the old way, taskkill without /F (it closes windows only). Returns the taskkill process or None."""
    if getattr(proc, "stdin", None) is not None:
        try:
            proc.stdin.write(b"quit\n")
            proc.stdin.flush()
        except (OSError, ValueError):               # the part is already gone, or its end of the pipe is closed
            pass
        close_pipe(proc)
        return None
    try:
        return _taskkill(proc.pid, False)
    except OSError:
        return None


def stop_children(procs, grace=None):
    """Stop every process in procs {name: Popen}. First ask every part to quit (ask_to_quit), wait up to grace seconds for all of
    them (a part that quits leaves at once, the wait ends when the last one is gone), then end whatever is left together with its
    child processes. The log says which parts quit by themselves and which had to be ended."""
    grace = STOP_GRACE if grace is None else grace
    live = {n: p for n, p in procs.items() if p and p.poll() is None}
    if not live:
        return
    asks = [a for a in (ask_to_quit(p) for p in live.values()) if a is not None]
    for a in asks:
        try:
            a.wait(timeout=5)
        except subprocess.TimeoutExpired:
            a.kill()
    t0 = time.time()
    end = t0 + grace
    while time.time() < end and any(p.poll() is None for p in live.values()):
        time.sleep(0.05)
    forced = []
    for name, p in live.items():
        if p.poll() is None:
            log("%s did not quit within %.0f s, ending it" % (name, grace))
            try:
                forced.append(_taskkill(p.pid, True))
            except OSError:
                pass
    for a in forced:
        try:
            a.wait(timeout=10)
        except subprocess.TimeoutExpired:
            a.kill()
    for name, p in live.items():
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            log("%s is still running after the stop" % name)
    for p in live.values():
        close_pipe(p)
    log("stopped %d parts in %.1f s, exit codes %s" % (len(live), time.time() - t0,
                                                      ", ".join("%s %s" % (n, live[n].returncode) for n in sorted(live))))


# ---------------------------------------------------------------------- required parts that stay down
def log_tail(name, lines=12, width=300):
    """The last lines of a part's log, for setup-required.json."""
    try:
        with open(os.path.join(LOGS, name + ".log"), "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 16384))
            text = f.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    rows = [r.rstrip()[-width:] for r in text.splitlines() if r.strip() and not r.startswith("--- start")]
    return rows[-lines:]


def _retry(fn, *args, tries=10):
    """Call fn(*args), trying again for about half a second when Windows says the file is in use (a reader holds it for a moment).
    True when it worked, or when the file was not there to begin with."""
    for i in range(tries):
        try:
            fn(*args)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            time.sleep(0.05)
    return False


def write_setup_required(problems, data=None):
    """problems: {part: {"reason", "port"}}. Writes setup-required.json (format 1) atomically. An empty dict removes the file."""
    path = os.path.join(data or data_dir(), SETUP_REQUIRED)
    if not problems:
        _retry(os.remove, path)
        return None
    doc = {"format": 1, "written": time.strftime("%Y-%m-%dT%H:%M:%S"), "writer": "supervisor", "supervisor_pid": os.getpid(),
           "problems": [{"part": name, "name": PART_NAMES.get(name, name), "port": info.get("port"), "reason": info["reason"],
                         "log": os.path.join(LOGS, name + ".log"), "log_tail": log_tail(name)}
                        for name, info in problems.items()]}
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".new"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=1, ensure_ascii=False)
            f.write("\n")
        if not _retry(os.replace, tmp, path):
            raise OSError("replace failed")
    except OSError as exc:
        log("setup-required.json could not be written (%s)" % type(exc).__name__)
        return None
    return doc


def notice_text(name, reason):
    who = PART_NAMES.get(name, name)
    # A missing Python or program file means the download was not extracted completely. A part that keeps stopping usually
    # needs only a restart.
    if "missing" in (reason or "").lower():
        fix = "Close the game and extract the %s download over the game folder again." % PART_DOWNLOADS.get(name, "Mod Loader")
    else:
        fix = "Restart the game. If it happens again, run the setup check in AOT3 Support and send a report."
    return ("%s is not running (%s). The mods cannot work until it is fixed. %s"
            % (who[0].upper() + who[1:], reason, fix))[:250]


def notify_balloon(title, text):
    """A Windows balloon notification from a hidden PowerShell. It has no window of its own and takes no focus. The text
    reaches the script through the environment, so no quoting can break it."""
    import base64
    script = ("Add-Type -AssemblyName System.Windows.Forms, System.Drawing\n"
              "$n = New-Object System.Windows.Forms.NotifyIcon\n"
              "$n.Icon = [System.Drawing.SystemIcons]::Warning\n"
              "$n.Visible = $true\n"
              "$n.BalloonTipIcon = 'Warning'\n"
              "$n.BalloonTipTitle = $env:AOT3_NOTIFY_TITLE\n"
              "$n.BalloonTipText = $env:AOT3_NOTIFY_TEXT\n"
              "$n.ShowBalloonTip(15000)\n"
              "Start-Sleep -Seconds 16\n"
              "$n.Dispose()\n")
    ps = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    args = [ps, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass", "-EncodedCommand",
            base64.b64encode(script.encode("utf-16-le")).decode("ascii")]
    env = dict(os.environ, AOT3_NOTIFY_TITLE=title, AOT3_NOTIFY_TEXT=text)
    subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=NO_WINDOW)


def toast_overlay(port, text):
    body = json.dumps({"text": text, "seconds": 12}).encode()
    req = urllib.request.Request("http://127.0.0.1:%d/toast" % port, body, {"Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=2) as r:
            return 200 <= r.status < 300
    except Exception:
        return False


def surface_problem(name, reason, ps, notifier=None):
    """Tell the player that a required part is down: an Overlay toast when the Overlay answers, else a balloon."""
    text = notice_text(name, reason)
    overlay = ps.get("overlay")
    try:
        if name != "overlay" and overlay and healthy(overlay["port"]) and toast_overlay(overlay["port"], text):
            return "overlay"
        (notifier or notify_balloon)("AOT3 mods", text)
        return "balloon"
    except Exception as exc:
        log("could not show the notice for %s (%s)" % (name, type(exc).__name__))
        return None


# ---------------------------------------------------------------------- the supervisor
def start_telemetry():
    """The error reports and the daily usage stats of AOT3 Support (mods\\aot3-support\\aot3_telemetry.py), on by default, each with its
    own switch on the settings page. One copy, here, because the supervisor is the one program that sees every part exit and owns every
    part log. None when AOT3 Support is not installed or cannot start: the mods never depend on it."""
    try:
        folder = os.path.join(MODS, "aot3-support")
        if not os.path.isfile(os.path.join(folder, "aot3_telemetry.py")):
            return None
        if folder not in sys.path:
            sys.path.insert(0, folder)
        import aot3_telemetry
        return aot3_telemetry.Telemetry(data=data_dir(), mods_root=MODS, logs_dir=LOGS)
    except Exception as exc:
        log("telemetry not started: %s" % exc)
        return None


def telemetry_call(tel, name, *args, **kwargs):
    """tel.<name>(...) and never an error: a report must not be able to stop the supervisor."""
    if tel is not None:
        try:
            getattr(tel, name)(*args, **kwargs)
        except Exception:
            pass


def setup_notice(session=None):
    """Once, 30 s after start: run the AOT3 Support setup check and show the worst problem as one Overlay toast."""
    try:
        time.sleep(30)
        if not os.path.isdir(os.path.join(MODS, "aot3-support")):
            log("no AOT3 Support is installed (it comes with AI Companions), so no setup notice")
            return
        sys.path.insert(0, os.path.join(MODS, "aot3-support"))
        import aot3_support
        lines = aot3_support.run_checks()
        if aot3_support.notify_once(lines, session=session):
            log("setup notice shown: %s" % (aot3_support.first_notice(lines) or ""))
    except Exception as exc:
        log("setup check skipped (%s)" % type(exc).__name__)


def run(options=None, game=None, ps=None, lock_name=None, notice=True, notifier=None, runtime=None, stop=None):
    """The supervisor loop. game is None or (pid, creation time as a FILETIME number). ps, lock_name, notice, notifier and stop (an
    Event that ends the loop) are for tests. Returns 0 when it ends (the game is gone), 3 when another supervisor already runs."""
    for stream in ("stdout", "stderr"):                      # pythonw has no console streams
        if getattr(sys, stream) is None:
            setattr(sys, stream, open(os.devnull, "w"))
    runtime = runtime if runtime is not None else read_runtime()
    off = []
    if ps is None:
        ps, off = supervisor_control.without_switched_off(parts(options=options), MODS)
    # an install proof (proof_table) must not collide with a real supervisor that is running on the same PC
    lock = take_single_instance(lock_name or (LOCK_NAME + "_proof" + os.environ[PROOF_SHIFT_ENV] if os.environ.get(PROOF_SHIFT_ENV) else LOCK_NAME))
    if lock is None:
        log("another supervisor is already running, this one exits")
        return 3
    try:
        if off:
            log("switched off in mods.txt, not started: %s" % ", ".join(off))
        return _supervise(options or {}, game, ps, runtime, notice, notifier, stop, off)
    finally:
        if lock:
            _k32().CloseHandle(lock)


def control_requests(ps, procs, deaths, next_try, problems, stopped):
    """Do what supervisor.control asks (see supervisor_control.py). Returns True when a part should be looked at at once."""
    acted = False
    for action, name in supervisor_control.take_requests(LOGS):
        if action == "bad":
            log("supervisor.control: a line that is not an action and a part was skipped: %r" % name)
            continue
        names = sorted(ps) if name == "*" else [name]
        for n in names:
            if n not in ps:
                log("supervisor.control: %s %s, no such part here" % (action, n))
                continue
            if action in ("restart", "stop") and procs.get(n) and procs[n].poll() is None:
                stop_children({n: procs[n]})
            if action in ("restart", "stop"):
                procs[n] = None
            if action == "stop":
                next_try[n] = float("inf")
                stopped.add(n)
            else:
                next_try[n] = 0.0
                deaths[n] = []              # a part asked to (re)start begins with a clean count, it did not crash
                problems.pop(n, None)
                stopped.discard(n)
            log("supervisor.control: %s %s" % (action, n))
            acted = True
    return acted


def _supervise(options, game, ps, runtime, notice, notifier, stop, off=()):
    import threading
    if game and not game_alive(*game):
        log("the game process %s is not running (or is not the one that was named), nothing to supervise" % game[0])
        return 0
    clean = runtime is not None
    if notice:
        threading.Thread(target=setup_notice, args=(("game-%d-%d" % tuple(game)) if game else None,), daemon=True).start()
    procs, deaths, next_try = {}, {k: [] for k in ps}, {k: 0.0 for k in ps}
    problems, told = {}, set()
    write_setup_required({})                                # an old file belongs to an earlier run
    _retry(os.remove, stop_file())                          # so does an old stop request
    _retry(os.remove, os.path.join(LOGS, supervisor_control.CONTROL))     # and old restart, stop or start requests
    stopped = set()                                         # parts stopped by a request in supervisor.control
    job = KillJob()       # ends what a part leaves behind (its own children) once the parts have quit, or all of them if we die
    # creation times beside the ids, so `stop` never ends a process that got one of these ids after ours ended
    base = {"pid": os.getpid(), "pid_start": process_start(os.getpid()), "started": time.time(), "off": list(off)}
    starts, began = {}, {}
    for ext in EXTENSIONS:
        base.update(ext.state(options))
    if game:
        base["game"] = list(game)
    write_pidfile(base)
    # tests (notice=False) and the install proof never send anything and never write to the player's data folder
    tel = start_telemetry() if notice and not os.environ.get(PROOF_SHIFT_ENV) else None
    log("supervisor up pid %d%s%s%s" % (os.getpid(), "".join(ext.banner(options) for ext in EXTENSIONS),
                                        " following game pid %d" % game[0] if game else "",
                                        ", python %s" % python_exe(runtime) if runtime else ""))
    next_parts = 0.0
    try:
        while True:
            if game and not game_alive(*game):
                log("the game (pid %d) has ended, stopping the mods" % game[0])
                break
            if stop is not None and stop.is_set():
                log("asked to stop")
                break
            if os.path.exists(stop_file()):
                log("asked to stop by the stop command")
                _retry(os.remove, stop_file())
                break
            if control_requests(ps, procs, deaths, next_try, problems, stopped):
                next_parts = 0.0
            telemetry_call(tel, "tick")
            if time.time() >= next_parts:
                next_parts = time.time() + PART_POLL
                due = {n: p["port"] for n, p in ps.items() if not procs.get(n) and time.time() >= next_try[n]}
                elsewhere = healthy_ports(due.values())
                for name, p in ps.items():
                    proc = procs.get(name)
                    if proc and proc.poll() is None:
                        continue
                    if proc and proc.poll() is not None:
                        log("%s exited with %s" % (name, proc.returncode))
                        telemetry_call(tel, "note_exit", name, proc.pid, time.time() - began.get(name, time.time()))
                        telemetry_call(tel, "record_part_exit", name, proc.returncode,
                                       parts_up={k: bool(v and v.poll() is None) for k, v in procs.items()})
                        close_pipe(proc)
                        deaths[name] = [t for t in deaths[name] if time.time() - t < 600] + [time.time()]
                        procs[name] = None
                        if len(deaths[name]) >= 5:
                            log("%s died 5 times in 10 minutes, left down" % name)
                            telemetry_call(tel, "record_part_down", name, "it stopped 5 times in 10 minutes")
                            next_try[name] = float("inf")
                            if not p.get("optional"):
                                problems[name] = {"reason": "it stopped 5 times in 10 minutes", "port": p["port"]}
                            continue
                        next_try[name] = time.time() + BACKOFF[min(len(deaths[name]) - 1, len(BACKOFF) - 1)]
                    if name not in due:
                        continue
                    if p["port"] in elsewhere:
                        continue  # already running from somewhere else, use it
                    if not os.path.exists(p["cmd"][0]) or not os.path.exists(os.path.join(p["cwd"], p["cmd"][1])):
                        if not p.get("optional"):
                            log("%s missing, cannot start" % name)
                            what = "its Python" if not os.path.exists(p["cmd"][0]) else "its program file"
                            problems[name] = {"reason": "%s is missing" % what, "port": p["port"]}
                        next_try[name] = float("inf")
                        continue
                    try:
                        procs[name] = spawn(name, p, clean)
                    except OSError as exc:
                        log("%s could not start: %s" % (name, exc))
                        telemetry_call(tel, "record_start_failed", name, "Windows could not start it")
                        if not p.get("optional"):
                            problems[name] = {"reason": "Windows could not start it", "port": p["port"]}
                        next_try[name] = float("inf")
                        continue
                    starts[name], began[name] = process_start(procs[name].pid), time.time()
                    if job:
                        job.add(procs[name])
                    log("%s started pid %d" % (name, procs[name].pid))
                for name in [n for n in problems if healthy(ps[n]["port"])]:
                    log("%s is up now" % name)
                    del problems[name]
                if problems:
                    write_setup_required(problems)
                    for name, info in problems.items():
                        if name not in told:
                            told.add(name)
                            log("%s needs attention: %s (setup-required.json written, notice: %s)"
                                % (name, info["reason"], surface_problem(name, info["reason"], ps, notifier)))
                elif told:
                    told.clear()
                    write_setup_required({})
                write_pidfile({**base, "children": {k: v.pid for k, v in procs.items() if v},
                               "child_starts": {k: starts.get(k, 0) for k, v in procs.items() if v}, "stopped": sorted(stopped)})
            time.sleep(GAME_POLL)             # also the look at the stop file, so `stop` is answered within a second
    except Exception as exc:
        import traceback
        log("supervisor crashed: %s" % traceback.format_exc().strip().replace("\n", " | "))
        telemetry_call(tel, "record_exception", "supervisor", exc, kind="supervisor-crashed")
        raise
    finally:
        telemetry_call(tel, "close")          # before the parts are stopped, so their last totals can still be read
        stop_children(procs)
        if job:
            job.close()
        try:
            with open(PIDFILE) as f:
                mine = json.load(f).get("pid") == os.getpid()
            if mine:
                os.remove(PIDFILE)
        except (OSError, ValueError):
            pass
        log("supervisor ended, every part it started is stopped")
    return 0


def start(options=None):
    ps = parts()
    first = ps.get("talk") or ps.get("gamestate") or next(iter(ps.values()), None)       # the part that says a set is already up
    if first and healthy(first["port"]):
        print("already running")
        return
    args = [python_exe(), os.path.abspath(__file__), "run"]
    for ext in EXTENSIONS:
        args += ext.forward(options or {})
    subprocess.Popen(args, cwd=HERE, creationflags=NO_WINDOW | 0x00000200,  # CREATE_NEW_PROCESS_GROUP
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        time.sleep(1)
        if all(healthy(p["port"]) for p in parts().values() if not p.get("optional")):
            break
    status()


def stop(wait=None):
    """Stop the supervisor and its parts. First the polite way: the stop file makes the supervisor ask every part to quit, wait for
    them and exit (up to STOP_GRACE plus a few seconds). Only when that does not work, or no supervisor answers, end the processes."""
    try:
        with open(PIDFILE) as f:
            info = json.load(f)
    except Exception:
        info = {}
    sup = info.get("pid")
    starts = info.get("child_starts") or {}
    # (pid, creation time) pairs. A pid without a creation time (an older file, or one Windows would not tell) is never ended by
    # force: after a crash the id may belong to another program by now, and taskkill /T /F would end it with its whole tree.
    owned = [(sup, info.get("pid_start") or 0)] + [(pid, starts.get(name) or 0) for name, pid in (info.get("children") or {}).items()]
    pids = [p for p, _ in owned]
    if sup and game_alive(sup, info.get("pid_start") or 0):
        try:
            with open(stop_file(), "w") as f:
                f.write("stop\n")
        except OSError:
            pass
        end = time.time() + (STOP_GRACE + 6 if wait is None else wait)
        while time.time() < end and game_alive(sup, info.get("pid_start") or 0):
            time.sleep(0.2)
    _retry(os.remove, stop_file())
    for pid, start in owned:
        if pid and start and game_alive(pid, start):
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
    print("stopped", [p for p in pids if p])


def status():
    off = supervisor_control.switched_off(MODS)
    for name, p in parts().items():
        print("%-10s %-5d %s" % (name, p["port"], "up" if healthy(p["port"]) else "off (mods.txt)" if name in off else
                                 "DOWN" + (" (optional)" if p.get("optional") else "")))


def game_arg(argv):
    """(pid, start) from --game-pid and --game-start, or None. Raises ValueError for a missing or bad number."""
    if "--game-pid" not in argv:
        if "--game-start" in argv:
            raise ValueError("--game-start needs --game-pid")
        return None
    def number(flag, default=None):
        if flag not in argv:
            if default is None:
                raise ValueError("%s needs a number" % flag)
            return default
        at = argv.index(flag) + 1
        if at >= len(argv) or not argv[at].isdigit():
            raise ValueError("%s needs a number" % flag)
        return int(argv[at])
    pid = number("--game-pid")
    if pid <= 0:
        raise ValueError("--game-pid must be a process id")
    return pid, number("--game-start", 0)


def load_extension(argv, options):
    """An optional module with this file's name plus _dev sits beside it in the developers' tree only (no download holds it). It is
    imported when the file exists, adds itself to EXTENSIONS and takes its own switches out of argv into options. Without the file
    nothing happens."""
    base = os.path.splitext(os.path.abspath(__file__))[0]
    if not os.path.isfile(base + "_dev.py"):
        return None
    import importlib
    return importlib.import_module(os.path.basename(base) + "_dev").install(sys.modules[__name__], argv, options)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["part"]:                            # the quit wrapper every part runs through (see run_part), its args are the part's
        return run_part(argv[1:])
    if any(a in ("-h", "--help", "help", "/?") for a in argv):
        print(USAGE)
        return 0
    options = {}
    load_extension(argv, options)
    cmd = argv[0] if argv else "status"
    table = {"start": lambda: start(options), "stop": stop, "status": status}
    if cmd == "run":
        try:
            game = game_arg(argv)
        except ValueError as exc:
            print("aot3_companions.py run: %s" % exc, file=sys.stderr)
            return 2
        return run(options, game=game)
    if cmd not in table:
        print("aot3_companions.py: unknown command %r. Use start, stop, status or run, or --help." % cmd, file=sys.stderr)
        return 2
    table[cmd]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
