"""AOT3 Game State: the live save data root, read only.

The full game keeps its save data in memory behind one static pointer: [exe + 0x3F67588] is the address of the
root. Found and checked live on 8 Dec 2026 (analysis\\character-data-scan.md, prototype\\re\\charscan\\save_root.py).
Fields used here, as offsets from the root:

  +0x004c   f32     session timer, seconds
  +0x1e880  3 x f32 objective marker target position (cm, the same space as the unit pool)
  +0x2f3a0  f64     play time of the save, seconds
  +0x2f3ac  u16     current story mission id (65535 means none)
  +0x1df70  the 16 byte mission records, 0x910 bytes (the character quest index of the mission, see memstate.py)
  +0x94850  f32     time of day in hours (a phase that changes with the story or a rest, not a running clock)
  +0x4dba0  u16 x 81  the game's own bond (friendship) points per character index, 0 to 1000 (see "game bonds" below)

Two older copies of the block sit further on in memory. They are never read.

Rules: memory is only read, never written. Only a known build is read: the stock exe (the sha256 below) or a patched one whose PE
header and patch spots still match (exeguard.py, the "save" and "bonds" features of exe_sites.py).
A reading that does not look right gives None and the service carries on with the screen and the unit pool.
One read of a few small ranges per second at most, never the whole block.
"""
import json
import math
import os
import re
import struct
import sys
import time

# This file is also loaded by path from outside (the Mod Loader window dumps the mission table with it), so its folder must be importable
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import memstate  # noqa: E402

ROOT_PTR_RVA = 0x3F67588
OFF_SESSION = 0x4C
OFF_MARKER = 0x1E880
OFF_PLAY_TIME = 0x2F3A0
OFF_MISSION = 0x2F3AC
OFF_CLOCK = 0x94850
OFF_BONDS = 0x4DBA0
# The companion who follows the player (live round L60, 18 Dec 2026): the game's Team Up writes the companion index (the bond index, Bertolt 4) as one
# byte at root+0x39158 and Split Up clears it to 255. One companion at a time. Read only here: nothing in this mod ever writes it.
OFF_COMPANION = 0x39158
COMPANION_NONE = 255
BOND_SLOTS = 81          # one u16 per character index
# The chapter of the story (15 Dec 2026, from the decrypted save files, never from the live game): the save block SEBU holds the chapter
# index as the field A3B4C5D6, an index into the game's own ChapterNameString table (0 That Day, 1 Prelude, 2 Chapter 1 ... 10 Chapter 9,
# 11 The Final Chapter). It reads 2 in a save at mission 2030 (Chapter 1), 3 at mission 1028 (a Chapter 2 field mission) and 4 at mission
# 2500 (Corps HQ, Chapter 3), on the 7 Dec save, SAVE No. 1, SAVE No. 2 and the autosaves. Live round L35 read the running game (both saves,
# read only) and found the layout in memory: after the mission id (+0x2f3ac, 2 bytes) come 9F8E7D6C (2 bytes, 65535 in every save), then
# B8C9D0E1, C9D0E1F2 (always 255), D0E1F2A3 (always 2) and E1F2A3B4 as one byte each, F2A3B4C5 as 2 bytes, and the chapter A3B4C5D6 as one byte
# at +0x2f3b6 (3 on SAVE No. 1, 4 on SAVE No. 2). The 12 bytes from +0x2f3ae are read and the chapter counts only when the two constant
# fields are where they belong (chapter_from_layout).
OFF_LAYOUT = 0x2F3AE
LAYOUT_BYTES = 12
CHAPTER_AT = 8           # the chapter byte inside the 12 bytes read at OFF_LAYOUT (root+0x2f3b6)
CHAPTER_MAX = 11

NO_MISSION = 0xFFFF
READ_EVERY_S = 1.0       # the most often the root is read
HOLD_S = 5.0             # a failed read (a load) keeps the last good one this long
MAX_PLAY_S = 3.0e8       # about ten years: more than that is not a play time
MARKER_MAX_CM = 1.0e7    # a marker further out than this is not a position
MARKER_NEAR_M = 1.5      # a unit this close to the marker is what the marker points at

SAVE_ROOT_EXE = {  # sha256 of AOT3.exe builds where the root pointer above was checked
    "3882b93ad5047dcb2bf3f2c74914d35eb77ab0e505ce7372e7f38d2c9e2c6bd3": "full game (Steam, version 1.04 of 22 Dec 2026)",
}

HERE = os.path.dirname(os.path.abspath(__file__))
MISSION_TABLE = os.path.join(HERE, "mission_stages.json")


def supported(sha):
    """True when this exe hash is a build whose root pointer was checked."""
    return str(sha or "").lower() in SAVE_ROOT_EXE


# ---------------- reading ----------------
def _plausible_ptr(p):
    return 0x10000 <= p < 0x7FFFFFFFFFFF and p % 8 == 0


def chapter_from_layout(raw):
    """The chapter index (the game's own ChapterNameString index, 2 is Chapter 1) from the 12 bytes read at OFF_LAYOUT, or None.
    The bytes are 9F8E7D6C (2), B8C9D0E1, C9D0E1F2, D0E1F2A3, E1F2A3B4 (1 each), F2A3B4C5 (2), A3B4C5D6 (1, the chapter), as read in the
    running game (L35). The chapter counts only when C9D0E1F2 is 255, D0E1F2A3 is 2 and the chapter is 0 to 11, else None (then no chapter
    is told and the mission table decides alone)."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) < LAYOUT_BYTES:
        return None
    if raw[3] != 255 or raw[4] != 2 or raw[CHAPTER_AT] > CHAPTER_MAX:
        return None
    return raw[CHAPTER_AT]


def companion_from_byte(raw):
    """The bond index of the character who follows the player from the one byte at root+0x39158, or None for nobody (255), a byte that is
    not read, or an index the game's bond table has no name for."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) != 1:
        return None
    idx = raw[0]
    return idx if idx != COMPANION_NONE and idx in COMPANION_CAST else None


def parse(parts):
    """parts: dict of raw bytes {"session", "marker", "play", "mission", "clock"} and the optional "layout", "bonds" and "records". Returns the reading dict, or None
    when the values do not look like this save data (wrong build, or the data is being rebuilt)."""
    try:
        session = struct.unpack("<f", parts["session"])[0]
        play = struct.unpack("<d", parts["play"])[0]
        mission = struct.unpack("<H", parts["mission"])[0]
        clock = struct.unpack("<f", parts["clock"])[0]
        marker = struct.unpack("<3f", parts["marker"])
    except (KeyError, struct.error, TypeError):
        return None
    if not (math.isfinite(play) and 0.0 <= play < MAX_PLAY_S):
        return None
    out = {"game_bonds": parse_bonds(parts.get("bonds")), "chapter_index": chapter_from_layout(parts.get("layout")),
           "companion_index": companion_from_byte(parts.get("companion")), "companion_read": bool(parts.get("companion")),
           "play_time_s": round(play, 1),
           "session_s": round(session, 1) if math.isfinite(session) and 0.0 <= session < MAX_PLAY_S else None,
           "mission_id": None if mission == NO_MISSION else mission,
           # the character quest index of the mission (L39, one sample): only a mission of the character quest range with its own record
           "character_quest": memstate.character_quest_index(parts.get("records"), None if mission == NO_MISSION else mission),
           "hours": None, "marker_cm": None}
    if math.isfinite(clock) and 0.0 <= clock <= 24.0:
        out["hours"] = round(clock, 2)
    if all(math.isfinite(v) and abs(v) < MARKER_MAX_CM for v in marker) and any(abs(v) > 0.01 for v in marker):
        out["marker_cm"] = [round(float(v), 1) for v in marker]
    return out


class SaveRoot:
    """Reads the save root through `read(addr, size) -> bytes or None`, with `base` the exe base address.
    read_state() is cheap to call as often as you like: it reads memory at most once per READ_EVERY_S and
    otherwise returns the last answer. A read that fails keeps the last good answer for HOLD_S (a load), then None."""

    def __init__(self, read, base, clock=time.monotonic, every=READ_EVERY_S, hold=HOLD_S, bonds=True):
        self.read, self.base, self.clock, self.every, self.hold = read, base, clock, every, hold
        self.bonds = bonds   # False when the code that uses the bond table differs in a patched exe: the table is then not read
        self.last, self.last_ok, self.last_try = None, None, None
        self.reads = 0       # how many times memory was read (tests count it)

    def _fresh(self):
        raw = self.read(self.base + ROOT_PTR_RVA, 8)
        if not raw or len(raw) != 8:
            return None
        root = struct.unpack("<Q", raw)[0]
        if not _plausible_ptr(root):
            return None
        parts = {}
        for name, off, size in (("session", OFF_SESSION, 4), ("marker", OFF_MARKER, 12), ("play", OFF_PLAY_TIME, 8),
                                ("mission", OFF_MISSION, 2), ("clock", OFF_CLOCK, 4)):
            b = self.read(root + off, size)
            if not b or len(b) != size:
                return None
            parts[name] = b
        lay = self.read(root + OFF_LAYOUT, LAYOUT_BYTES)          # the chapter shape, one more small optional read
        if lay and len(lay) == LAYOUT_BYTES:
            parts["layout"] = lay
        recs = self.read(root + memstate.MISSION_RECS_OFF, memstate.MISSION_RECS_END - memstate.MISSION_RECS_OFF)   # the mission records, optional
        if recs and len(recs) == memstate.MISSION_RECS_END - memstate.MISSION_RECS_OFF:
            parts["records"] = recs
        comp = self.read(root + OFF_COMPANION, 1)               # who follows the player, one byte, optional
        if comp and len(comp) == 1:
            parts["companion"] = comp
        b = self.read(root + OFF_BONDS, BOND_SLOTS * 2) if self.bonds else None   # the bond table is one more small read, and optional
        if b and len(b) == BOND_SLOTS * 2:
            parts["bonds"] = b
        return parse(parts)

    def read_state(self, now=None):
        now = self.clock() if now is None else now
        if self.last_try is not None and 0 <= now - self.last_try < self.every:
            return self.last
        self.last_try = now
        self.reads += 1
        try:
            got = self._fresh()
        except Exception:
            got = None
        if got is not None:
            self.last, self.last_ok = got, now
        elif self.last_ok is None or now - self.last_ok > self.hold:
            self.last = None
        return self.last


# ---------------- the game's own bonds ----------------
# Bond points are 0 to 1000 per character index (AddBondPoints at rva 0x32dfb50 clamps to that). The level is the highest L
# in 0..10 whose threshold the points reach (BondLevel, rva 0x329a200). The thresholds below were read live from the game's
# data table on the build in SAVE_ROOT_EXE (analysis\character-data-scan.md), so they are constants for that one build.
BOND_MAX_POINTS = 1000
BOND_LEVEL_AT = (0, 40, 80, 140, 200, 300, 400, 550, 670, 800, 1000)
BOND_MAX_LEVEL = len(BOND_LEVEL_AT) - 1
# The game's character index (voice ids RVnnn) to the names the companions use. Krista is Historia. Only people the
# game's relationship system can hold are listed.
BOND_CAST = {0: "Eren", 1: "Mikasa", 2: "Armin", 3: "Reiner", 4: "Bertolt", 5: "Annie", 6: "Jean", 7: "Connie", 8: "Sasha",
             9: "Historia", 10: "Ymir", 11: "Levi", 12: "Hange", 13: "Erwin", 14: "Marco", 17: "Mike", 18: "Oluo",
             19: "Petra", 22: "Moblit", 27: "Marlowe", 28: "Hitch", 29: "Hannes", 30: "Pixis", 31: "Keith",
             34: "Nanaba", 35: "Gelgar", 38: "Zeke", 39: "Kenny", 41: "Floch", 47: "Galliard", 48: "Pieck",
             49: "Gabi", 50: "Falco"}


# People Team Up can bring along whose index the bond table holds no name for (live round L61, sweep over every index in the hub: the byte of
# the companion is the people record's companion index, +0x65). The names are the cast of the same record order (Oluo 18, Petra 19, then
# Gunther 20 and Eld 21 of Levi's squad, Moblit 22, and Zackly 33 between Keith and Nanaba, Nifa 37 before Zeke 38). Only the companion byte and
# the follows_player mark use this map, the bond table keeps BOND_CAST. Nifa's voice id in the actor table is 285, not 37, so her unit is
# matched by the cast name.
COMPANION_ONLY = {20: "Gunther", 21: "Eld", 33: "Zackly", 37: "Nifa"}
COMPANION_CAST = {**BOND_CAST, **COMPANION_ONLY}


def bond_level(points):
    """The game's bond level (0 to 10) of a number of bond points."""
    level = 0
    for i, need in enumerate(BOND_LEVEL_AT):
        if points >= need:
            level = i
    return level


def parse_bonds(raw):
    """{name: {"points", "level"}} in character index order from the 162 bytes of the bond table, or None when the bytes are
    not that table (wrong size, or a value above 1000, which the game never stores). A character with 0 points is left out:
    the game gives every character of its relationship system some points from the start, so 0 means the game has no bond
    for that person (yet), not a bond of level 0."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) != BOND_SLOTS * 2:
        return None
    points = struct.unpack("<%dH" % BOND_SLOTS, bytes(raw))
    if max(points) > BOND_MAX_POINTS:
        return None
    return {name: {"points": points[i], "level": bond_level(points[i])}
            for i, name in sorted(BOND_CAST.items()) if i < BOND_SLOTS and points[i] > 0}


def companion_info(index):
    """{"index", "name"} of the character who follows the player (the index the game saved and its name in COMPANION_CAST, the bond index for most of the cast), or None."""
    if isinstance(index, bool) or not isinstance(index, int) or index not in COMPANION_CAST:
        return None
    return {"index": index, "name": COMPANION_CAST[index]}


def follows_player(char, companion):
    """True when this unit of /state is the character who follows the player: a cast character whose voice id (the bond index) or cast name is
    the companion's. False for everyone else, also when nobody follows."""
    if not companion or not isinstance(char, dict) or not char.get("cast"):
        return False
    return char.get("voice_id") == companion["index"] or char.get("cast") == companion["name"]


# ---------------- time of day ----------------
# The game's six lighting presets (Envs_SB_TROST_Default and the others): dawn, morning, noon, afternoon, evening, night.
PHASES = ((4.0, 7.0, "dawn"), (7.0, 11.0, "morning"), (11.0, 14.0, "noon"), (14.0, 17.0, "afternoon"),
          (17.0, 20.0, "evening"))


def day_phase(hours):
    """The word for an hour of the day (0 to 24): dawn, morning, noon, afternoon, evening or night. None for no hour."""
    if hours is None:
        return None
    h = float(hours) % 24.0
    for lo, hi, word in PHASES:
        if lo <= h < hi:
            return word
    return "night"


def time_of_day(hours):
    return None if hours is None else {"hours": round(float(hours), 2), "phase": day_phase(hours)}


# ---------------- mission id to story stage ----------------
def load_table(path=MISSION_TABLE):
    """The mission table, or an empty one when the file is missing or damaged (then no stage is ever detected)."""
    try:
        with open(path, encoding="utf-8") as f:
            t = json.load(f)
        return t if isinstance(t, dict) and isinstance(t.get("ranges"), list) else {"ranges": []}
    except (OSError, ValueError):
        return {"ranges": []}


def stage_info_for_mission(mission_id, table=None):
    """{"stage", "verified"} of a mission id, or None when the id is not in the table (the player's own setting then wins).
    verified is True only for a range that a live sighting confirmed (mission_stages.json "verified": true). A range nobody has
    seen in the running game yet is a guess made from the game's own mission table: AI Companions uses its stage only when it
    is not later than the player's own Story stage (J11)."""
    if mission_id is None or isinstance(mission_id, bool) or not isinstance(mission_id, int):
        return None
    table = load_table() if table is None else table
    for r in table.get("ranges", []):
        try:
            if int(r["from"]) <= mission_id <= int(r["to"]):
                stage = r["stage"]
                if not isinstance(stage, str) or (table.get("stages") and stage not in table["stages"]):
                    continue         # a damaged row or a stage that does not exist is no detection at all
                return {"stage": stage, "verified": r.get("verified") is True}
        except (KeyError, TypeError, ValueError):
            continue
    return None


def chapter_info(index, table=None):
    """{"index", "name", "stage"} of a chapter index read from the game (savestate.chapter_from_layout), or None when the index is not in
    the chapters of mission_stages.json. stage is None for That Day and the Prelude (before the Battle of Trost)."""
    if index is None or isinstance(index, bool) or not isinstance(index, int):
        return None
    table = load_table() if table is None else table
    for r in table.get("chapters", []) or []:
        try:
            if int(r["index"]) == index:
                stage = r.get("stage")
                if stage is not None and (not isinstance(stage, str) or (table.get("stages") and stage not in table["stages"])):
                    return None
                return {"index": index, "name": str(r.get("name") or ""), "stage": stage}
        except (KeyError, TypeError, ValueError):
            continue
    return None


_HUB_CHAPTER = re.compile(r"^(?:Chapter (\d+)|Prelude|The Final Chapter)$")


def hub_chapter_index(mission_id, text=None):
    """The chapter index (the game's ChapterNameString index) of a story hub mission id by the chapter blocks of mission_text.json, or
    None when the id is not in a block. Prelude is 1, Chapter N is N + 1, The Final Chapter is 11."""
    if mission_id is None or isinstance(mission_id, bool) or not isinstance(mission_id, int):
        return None
    text = load_mission_text() if text is None else text
    r = _in_span(text.get("chapters"), mission_id)
    m = _HUB_CHAPTER.match(str((r or {}).get("name") or ""))
    if not m:
        return None
    if m.group(1):
        return int(m.group(1)) + 1
    return 1 if r["name"] == "Prelude" else 11


def stage_with_chapter(mission_stage, chapter, mission_id=None, text=None):
    """The detected stage once the chapter the game itself reports is taken into account: ({"stage", "verified", "source"} or None, chapter or None).
    chapter is chapter_info() of the chapter index in the save. The chapter is trusted only when it agrees with the chapter block of a story
    hub mission id (a game that says Chapter 9 on mission 2060 is a misread). A trusted chapter gives its stage as a verified one unless the mission
    range is itself verified, because a verified mission range is finer than a chapter. A chapter before the Battle of Trost (no stage) leaves the
    mission table alone. A stage from the chapter is never later than the chapter's own stage."""
    if not chapter:
        return mission_stage, None
    hub = hub_chapter_index(mission_id, text)
    if hub is not None and hub != chapter["index"]:
        return mission_stage, None
    if not chapter.get("stage"):
        return mission_stage, chapter
    if mission_stage and mission_stage.get("verified"):
        return mission_stage, chapter
    return {"stage": chapter["stage"], "verified": True, "source": "chapter"}, chapter


def stage_for_mission(mission_id, table=None):
    """The story stage of a mission id, or None when the id is not in the table (the player's own setting then wins)."""
    info = stage_info_for_mission(mission_id, table)
    return info["stage"] if info else None


# ---------------- mission id to mission text ----------------
MISSION_TEXT = os.path.join(HERE, "mission_text.json")
TEXT_MAX = 200           # no task, title or briefing sentence is longer than this


def _clean_text(v):
    """A line of game text as a single trimmed line, or None when it is not text."""
    if not isinstance(v, str):
        return None
    v = " ".join(v.split())
    return v[:TEXT_MAX] if v else None


def load_mission_text(path=MISSION_TEXT):
    """The mission text file (mission_text.json), or an empty one when it is missing or damaged (then no mission is told)."""
    try:
        with open(path, encoding="utf-8") as f:
            t = json.load(f)
        if isinstance(t, dict) and isinstance(t.get("missions"), dict):
            return t
    except (OSError, ValueError):
        pass
    return {"missions": {}}


def _in_span(spans, mission_id):
    for r in spans or []:
        try:
            if int(r["from"]) <= mission_id <= int(r["to"]):
                return r
        except (KeyError, TypeError, ValueError):
            continue
    return None


WHO_TOKEN = "{who}"      # a task that sends the player to a person the game fills in at run time ("Talk to {who}")
WHO_TEXT = "someone"


def character_quest_title(index, text=None):
    """The title of a character quest by the index the game keeps in the mission record (the game's quest title table, text table
    data1 143, in mission_text.json "character_quests"), or None for no index, an index outside the table or no table."""
    if index is None or isinstance(index, bool) or not isinstance(index, int) or index < 0:
        return None
    text = load_mission_text() if text is None else text
    titles = text.get("character_quests")
    if not isinstance(titles, list) or index >= len(titles):
        return None
    return _clean_text(titles[index])


def mission_info(mission_id, text=None, table=None, chapter=None, quest_index=None):
    """What the game says about a mission id: {"id", "task", "quest", "chapter", "stage"} plus "brief" when the game's briefing could be
    linked, or None when the id has no text in the file or may not be told.
    The story hub missions (2000 to 2499) have a stage: the story stage the mission belongs to (mission_stages.json, or the latest stage
    the text file allows for the few ids that file leaves out), or None for a mission before the Battle of Trost. A hub mission with no
    stage and no gate is not told at all: the brain only speaks of a mission that cannot be from a later part of the story.
    The battle steps, character quests and requests (the file's "floating" ranges, unless mission_stages.json maps the id) have no
    stage of their own, and no id range of them is true: the steps of different chapters interleave and a quest can be taken later than it
    first appears. They are told only when `chapter` (chapter_info of the chapter the game itself reports, see stage_with_chapter) is given,
    and their stage is that chapter's stage (None before the Battle of Trost), with "floating": true. So the brain, which tells a mission
    only when its stage is not later than the stage in use, never tells one the game has not reached, and the story_from_game off
    setting still holds it back at an earlier story stage. Without the chapter the mission is None.
    A task with a person the game fills in (Talk to {who}) says "someone"; the original text stays in "who_task".
    quest_index: the character quest index the game keeps in the mission record (memstate.py, read from memory). The mission table gives a
    character quest step no title of its own (its "quest" is the step's own task), the game's HUD shows the title of the quest ("Eren's
    Wishes"). When the index is given, the mission is in the character quest range and has no title of its own (the file's quest is the step
    itself), "quest" is that title and "quest_source" says "memory". An index the title table does not hold changes nothing."""
    if mission_id is None or isinstance(mission_id, bool) or not isinstance(mission_id, int):
        return None
    text = load_mission_text() if text is None else text
    row = (text.get("missions") or {}).get(str(mission_id))
    if not isinstance(row, list) or len(row) != 2:
        return None
    task = _clean_text(row[0])
    qid = row[1]
    qrow = (text.get("missions") or {}).get(str(qid))
    quest = _clean_text(qrow[0]) if isinstance(qrow, list) and qrow else None
    memory_title = None
    if quest_index is not None and memstate.CHARACTER_QUEST_FROM <= mission_id <= memstate.CHARACTER_QUEST_TO and (qid == mission_id or not quest):
        memory_title = character_quest_title(quest_index, text)
        if memory_title:
            quest = memory_title
    if not task or not quest:
        return None
    floating = False
    stage = stage_for_mission(mission_id, table)
    if stage is None:
        gate = _in_span(text.get("gates"), mission_id)
        if gate is not None:
            stage = None if gate.get("stage") == "pre" else gate.get("stage")
            if gate.get("stage") != "pre" and not isinstance(stage, str):
                return None
        elif _in_span(text.get("floating"), mission_id) is not None and isinstance(chapter, dict) \
                and (chapter.get("stage") is None or isinstance(chapter.get("stage"), str)):
            stage, floating = chapter.get("stage"), True
        else:
            return None
    hub = _in_span(text.get("chapters"), mission_id)
    chapter_name = _clean_text(hub.get("name")) if hub else (_clean_text(chapter.get("name")) if isinstance(chapter, dict) else None)
    info = {"id": mission_id, "task": task.replace(WHO_TOKEN, WHO_TEXT), "quest": quest.replace(WHO_TOKEN, WHO_TEXT),
            "chapter": chapter_name, "stage": stage}
    if memory_title:
        info["quest_source"] = "memory"
    if WHO_TOKEN in task:
        info["who_task"] = task
    if floating:
        info["floating"] = True
    brief = _clean_text((text.get("briefs") or {}).get(str(qid)))
    if brief:
        info["brief"] = brief
    return info


def fill_who(template, name):
    """The task text of a "Talk to {who}" mission with the person the marker points at ("Talk to Jean"), or the text with "someone"."""
    name = _clean_text(name)
    return _clean_text((template or "").replace(WHO_TOKEN, name or WHO_TEXT))


# ---------------- what the objective marker points at ----------------
# The cast the game's task texts name, as the short names the personas use.
# "Hans" is how the game's English text writes Hange, Krista is Historia, Shadis is Keith.
CAST = {"pixis": "Pixis", "mikasa": "Mikasa", "armin": "Armin", "eren": "Eren", "levi": "Levi", "erwin": "Erwin",
        "hange": "Hange", "hans": "Hange", "sasha": "Sasha", "connie": "Connie", "jean": "Jean", "historia": "Historia",
        "krista": "Historia", "ymir": "Ymir", "reiner": "Reiner", "bertolt": "Bertolt", "annie": "Annie", "marco": "Marco",
        "rico": "Rico", "hannes": "Hannes", "keith": "Keith", "shadis": "Keith", "mike": "Mike", "nanaba": "Nanaba",
        "gelgar": "Gelgar", "petra": "Petra", "oluo": "Oluo", "eld": "Eld", "gunther": "Gunther", "moblit": "Moblit",
        "nile": "Nile", "zeke": "Zeke"}
_WORD_RX = re.compile(r"[A-Za-z]+(?:'s)?")
# A task that sends the player TO a person: the marker sits on that person. "Report on Eren's transformation", "Rescue Eren"
# and "Go to the archives with Krista" name somebody too, but the marker is on somebody else or on a place.
_TO_PERSON_RX = re.compile(
    r"\b(?:talk\s+(?:with|to)|speak\s+(?:with|to)|report\s+to|consult\s+with|respond\s+to|locate|find|meet\s+with|meet|"
    r"see\s+what|check\s+up\s+on|make\s+contact\s+with|rendezvous\s+with|visit|ask|tell|instruct|go\s+to\s+where)\s+"
    r"(?:(?:commander|captain|instructor|squad\s+leader|sergeant|major|lieutenant|corporal)\s+)?([a-z]+)", re.I)


def task_person(text):
    """The cast member a task text sends the player to ("Talk with Commander Pixis" is "Pixis"), or None when the task names
    nobody, names two or more people, or names one in some other way ("Report on Eren's transformation")."""
    if not isinstance(text, str) or not text.strip():
        return None
    words = [w.lower().removesuffix("'s") for w in _WORD_RX.findall(text) if w[:1].isupper()]
    named = {CAST[w] for w in words if w in CAST}
    if len(named) != 1:
        return None
    for m in _TO_PERSON_RX.finditer(text):
        who = CAST.get(m.group(1).lower())
        if who:
            return who
    return None


def objective_target(marker_cm, characters, near_m=MARKER_NEAR_M, task=None):
    """The unit the objective marker sits on. marker_cm is the position from the save root (cm), characters is the
    Game State list (positions in metres, same space). Returns {"unit", "name", "dist_m", "match_m", "name_source",
    "vision_name"} for the nearest unit within near_m of the marker, or None. dist_m is how far the unit is from the player.

    The position is exact (2 cm in the L7 round), the name of the unit was not when pictures named units (it was Mikasa on the unit
    the task text said was Pixis). So when `task` sends the player to one named person and the unit's name is another or missing, the
    name is the person from the task, name_source is "task" and vision_name keeps the name the unit had. A unit named by hand ("manual") or
    by the game itself ("game", the unit's id_source) keeps that name whatever the task says. Otherwise name is the vision name and
    name_source is "vision" (or None when the unit has no name)."""
    if not marker_cm or not characters:
        return None
    mx, my, mz = (v / 100.0 for v in marker_cm)
    best, best_d = None, None
    for c in characters:
        p = c.get("pos")
        if not p or len(p) < 3:
            continue
        d = math.hypot(p[0] - mx, p[2] - mz)   # across the ground: the marker height is the chest or the feet, not always the unit's
        if d <= near_m and (best_d is None or d < best_d):
            best, best_d = c, d
    if best is None:
        return None
    seen = best.get("name")
    named = task_person(task)
    if best.get("manual"):
        # the player named this unit by hand (or cleared its name): that is firmer than the task text and than any picture
        name, source = seen, "manual" if seen else None
    elif best.get("id_source") == "game" and seen:
        # the game itself says who this is (identity.py): the task text and pictures cannot argue with that
        name, source = seen, "game"
    elif named and seen != named:
        name, source = named, "task"
    else:
        name, source = seen, "vision" if seen else None
    return {"unit": best.get("unit"), "name": name, "dist_m": best.get("dist_m"), "match_m": round(best_d, 2),
            "name_source": source, "vision_name": seen}


def marker_distance_m(marker_cm, player_pos_m):
    """How far the objective marker is from the player, in metres across the ground (one decimal), or None when there is no marker or no
    player. marker_cm is the marker position of the save root (cm), player_pos_m the player position of Game State (metres, x y z). This is
    the number the game shows beside the marker ("N m"), worked out from game memory."""
    if not marker_cm or not player_pos_m or len(marker_cm) < 3 or len(player_pos_m) < 3:
        return None
    try:
        d = math.hypot(player_pos_m[0] - marker_cm[0] / 100.0, player_pos_m[2] - marker_cm[2] / 100.0)
    except (TypeError, ValueError):
        return None
    return round(d, 1) if math.isfinite(d) else None
