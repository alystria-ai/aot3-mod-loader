"""What the Mod Loader window (and a developer) can ask of a running supervisor, and which parts are switched off.

Two small files, both plain text:

mods.txt in the mods folder (<game>\\aot3mods\\mods\\mods.txt), in the format of UE4SS's mods.txt. One part per line, its name, a
colon and 1 (on) or 0 (off). A part that is not listed is on. `;` and `#` start a comment. The supervisor reads it when it
starts, so a change counts from the next game start (or the next supervisor start):

    ; parts of the installed mods, 0 switches one off
    events : 1
    hotkeys : 0

supervisor.control in the supervisor's logs folder. Each line is an action and a part name, or * for every part:

    restart events
    stop hotkeys
    start hotkeys

The supervisor takes the file within a second, removes it and does what it says: restart asks the part to quit the polite way
and starts it again at once (it is not counted as a crash), stop asks it to quit and leaves it down until a start or the next
game, start starts a part that was stopped or left down. A name the supervisor does not know is logged and skipped. The
supervisor writes the parts it stopped by request into supervisor.json under "stopped" and the ones mods.txt switched off
under "off".
"""
import os
import re

MODS_TXT = "mods.txt"
CONTROL = "supervisor.control"
ACTIONS = ("restart", "stop", "start")
_LINE = re.compile(r"^\s*([A-Za-z0-9_.\-]+)\s*[:=]\s*([01])\s*(?:[;#].*)?$")
_NAME = re.compile(r"^[a-z0-9_\-]{1,40}$|^\*$")


def read_mods_txt(mods_dir):
    """{part name: True or False} from mods.txt, in file order. A missing or unreadable file is {}. Bad lines are skipped."""
    out = {}
    try:
        with open(os.path.join(mods_dir, MODS_TXT), encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return out
    for line in lines:
        m = _LINE.match(line)
        if m:
            out[m.group(1).lower()] = m.group(2) == "1"
    return out


def write_mods_txt(mods_dir, states):
    """Set the parts in states {name: bool} in mods.txt. Comments, other lines and their order stay, new names go at the end."""
    path = os.path.join(mods_dir, MODS_TXT)
    try:
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except (OSError, UnicodeDecodeError):
        lines = ["; Parts of the installed mods. 1 is on, 0 is off. A part that is not listed is on.",
                 "; The Mod Loader window writes this file, a change counts from the next game start."]
    left = {k.lower(): bool(v) for k, v in states.items()}
    for i, line in enumerate(lines):
        m = _LINE.match(line)
        if m and m.group(1).lower() in left:
            lines[i] = "%s : %d" % (m.group(1), 1 if left.pop(m.group(1).lower()) else 0)
    for name, on in left.items():
        lines.append("%s : %d" % (name, 1 if on else 0))
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)
    return path


def switched_off(mods_dir):
    """The part names mods.txt switches off."""
    return {name for name, on in read_mods_txt(mods_dir).items() if not on}


def without_switched_off(table, mods_dir):
    """(table without the parts mods.txt switches off, sorted names that were left out)."""
    off = switched_off(mods_dir)
    return {k: v for k, v in table.items() if k not in off}, sorted(k for k in table if k in off)


def request(logs_dir, action, name):
    """Ask a running supervisor to restart, stop or start a part (name, or * for every part). Returns the file written to."""
    if action not in ACTIONS:
        raise ValueError("action must be one of %s" % ", ".join(ACTIONS))
    if not _NAME.match(name or ""):
        raise ValueError("not a part name: %r" % name)
    path = os.path.join(logs_dir, CONTROL)
    with open(path, "a", encoding="utf-8") as f:
        f.write("%s %s\n" % (action, name))
    return path


def take_requests(logs_dir):
    """The requests waiting in supervisor.control as [(action, name)], and the file is removed. A bad line is returned as
    ("bad", line text) so the supervisor can log it."""
    path = os.path.join(logs_dir, CONTROL)
    if not os.path.exists(path):
        return []
    taken = path + ".taken"
    try:
        os.replace(path, taken)          # a request written while we read goes into a new file and is taken next time
        with open(taken, encoding="utf-8", errors="replace") as f:
            text = f.read()
        os.remove(taken)
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        words = line.split()
        if not words:
            continue
        if len(words) == 2 and words[0] in ACTIONS and _NAME.match(words[1]):
            out.append((words[0], words[1]))
        else:
            out.append(("bad", line.strip()[:80]))
    return out
