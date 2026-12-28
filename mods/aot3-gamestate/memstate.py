"""AOT3 Game State: what the screen shows and what the HUD says, read from the game's memory (read only). No picture of the game is taken.

Found in live rounds L39, L40, L41 (15 Dec 2026) and L44 (full game exe sha256 7025ed92, agent-reports\\live-round-l39.md to l41.md and l44.md).
root = [exe + 0x3F67588], the same live save root savestate.py reads.

1. The screen kind. The game keeps a stack of game states at root + 0x578 (+0x48 the count, +0x58 the array of state pointers). A state
   object's vtable slot 1 is the code `mov al, ID; ret` (bytes B0 ID C3), so the id of a state is read from the exe's code without any
   name. The top state says what the player sees, except for the state Ingame (id 3), which is the level itself: there the stop mask
   (u32 at root + 0x568, bit 3 = value 8) says the level is loading, and the scene count (u64 at root + 0x16628) says whether the
   "Next" card shows (1) or the load is still running (0). The mask is cleared at the first gameplay frame after Next.
   L44 (16 Dec 2026): a field load ends on a tips card with its own "Next" button, and there the mask is already clear. The control byte
   (u8 at root + 0x24d33) tells it from gameplay: 0xE4 while the player has control (HQ and field), 0 on that tips card, in the cutscene
   after a failed sortie and after a title load until the first gameplay frame. Right after a load it is the tips card ("card" for the other
   mods), otherwise a cutscene. Ingame with the mask clear and no scene loaded is a short blink between two load cards ("loading"), and
   gameplay after a load or a cutscene is reported only once it held for 0.6 s (a one read blink was seen between the report and the load),
   a cutscene after gameplay only once it held for 0.5 s (opening the pause menu clears the byte one read before the menu shows).
   The byte is read only with Ingame on top: during the load after the sortie report it kept 0xE4, the mask says loading there.
2. The character quest of the mission. The mission id (u16 at root + 0x2f3ac) is looked up in the 16 byte mission records from
   root + 0x1df70 (u32 0, u16 mission, u16 battle, u8 state, u8 daily, u8 character quest, u8 sub quest). The character quest byte is an
   index into the game's quest title table (text table data1 143, 51 titles, in mission_text.json "character_quests"). One mission was
   proven (2500, index 0, "Eren's Wishes"), so it is used only for a mission id in the character quest range and only with its own record.
3. The area. The stage byte (u8 at root + 0x2f3b0, the stage field of the live save header) is 30 at Corps Headquarters, 31 at the Training
   Area and 40 outside the walls in the field. These three names were seen in the game's own Load list (STAGE_NAMES). The
   game's area name table (text table data1 737, in mission_text.json "stage_names") names stage k with its record k, which matches all
   three, so 76 stages from 1 to 88 have a name (STAGE_TABLE), any other stage is a number with no name. The byte is read only while a level is loaded (Ingame at the
   bottom of the stack and no load going on): on the opening and title screens it holds the header of the newest or the selected save.
   L46 (16 Dec 2026): the byte is the stage of the save header. It changes on a save, a save load and a load across stages, not on a map
   fast travel inside the hub (HQ to the Training Area kept 30). The u32 at root + 0x2d450 is the hub area the player stands in now
   (2 Trost District, 3 Corps Headquarters, 4 Training Area), set at the start of every load. live_stage() uses it for the hub stages only.
4. The subtitle log. [exe + 0x3F9AEC8] is a block B of the game's own subtitle log: the u32 at B + 0x19648 counts the lines shown since
   the last load (a load sets it to 0 and leaves the old entries where they are), line k is the 0x410 byte entry at B + 8 + (k % 100) * 0x410:
   u16 byte length, UTF-8 text (0x400 byte buffer), u32 sound id at + 0x404, u16 a at + 0x408, u32 b at + 0x40c. (a, b) is (0, 0) for the
   follower's ambient lines, (1, 1) for a companion chat line and (61, 0x01000056) for field mission lines. Not in the log: the dialogue
   of the sortie screen and the portrait chatter of the field squad.
5. The gas of the player. A f32 from 0 to 1 at [[player unit + 0x3b0] + 0x68] + 0xd4. The player unit is the one the unit scan marks as
   the player (+ 0x3c0 is 1). The hp of the player is NOT proven (the candidate at + 0xc4 and + 0xc8 read 1000 of 1000 and never changed),
   so it is not read.

Nothing here writes game memory. A reading that does not look right gives the kind "unknown" (never "gameplay"), and a build whose root
pointer was not checked is not read at all (the caller passes no reader).

Not found (so not read here): the room inside the HQ, the sortie screen and portrait lines, the player's hp (L44: the candidate stayed
1000 of 1000 through a whole field fight up to the player's death), the title sub screens and the tab of the info menu.
"""
import json
import struct
import time

ROOT_PTR_RVA = 0x3F67588
STACK_OFF = 0x578          # the state manager inside the root
STACK_COUNT_OFF = STACK_OFF + 0x48
STACK_ARRAY_OFF = STACK_OFF + 0x58
STACK_MAX = 32
MASK_OFF = 0x568
MASK_LOADING = 0x8
SCENES_OFF = 0x16628
CONTROL_OFF = 0x24D33      # u8, 0xE4 while the player has control of the level (HQ and field), 0 on the tips card, in a cutscene and in dialogue
CONTROL_NONE = 0x00        # only this value is taken to mean "no control": any other value leaves the reading as it was
GAMEPLAY_HOLD_S = 0.6      # after a load or a cutscene, gameplay must read this long before it is reported (a blink under 0.5 s seen in L44)
HOLD_FROM = ("loading", "loading_card", "tips_card", "cutscene", "return_scene", "boot")   # the kinds after which the hold applies
CUTSCENE_HOLD_S = 0.5      # a cutscene after gameplay must read this long (opening the pause menu drops the control byte one read before the menu shows, L44)
AFTER_LOAD_FROM = ("loading", "loading_card", "boot", "opening", "title")   # a kind that means a load runs or will run: the next no control screen is the tips card
MISSION_OFF = 0x2F3AC
MISSION_RECS_OFF = 0x1DF70
MISSION_RECS_END = 0x1E880   # the objective marker record starts here (savestate.OFF_MARKER)
NO_MISSION = 0xFFFF
CHARACTER_QUEST_FROM, CHARACTER_QUEST_TO = 2500, 2799   # the mission ids of the character quests in the game's mission table

STAGE_OFF = 0x2F3B0        # u8, the stage of the live save header (30 Corps Headquarters, 31 Training Area, 40 South Wall Maria Territory)
NO_STAGE = (0, 0xFF)       # a stage byte with no stage (a title screen, a fresh process)
# The hub area the player stands in now (u32). A map fast travel inside the hub (Corps HQ to the Training Area and back) does not
# touch the stage byte, which is the stage of the save header (it changes on a save, a save load and a load across stages, Trost to HQ),
# but it sets this value at the start of the load. Seen live in two sessions, after every fast travel and after a save load of each place.
HUB_AREA_OFF = 0x2D450
HUB_AREA_STAGE = {2: 1, 3: 30, 4: 31}   # hub area value -> stage: 2 Trost District, 3 Corps Headquarters, 4 Training Area
# The hub area value counts the places open in the chapter, so in Chapter 7 it reads 2 at Corps HQ and 1 in the Training Area. The place
# value (u32, behind its id 193 in a list of id and value pairs) reads the same in Chapter 3 and Chapter 7. It is stale in a battle.
PLACE_OFF, PLACE_ID = 0x16318, 193      # the id, its value is the next u32
PLACE_STAGE = {2: 30, 3: 31}            # place value -> stage inside the hub (7 Trost District and 6 Stohess set the stage byte themselves)
TROST_STAGE = 1            # a trip to Trost is a load across stages, so the stage byte itself always reads 1 there
HUB_STAGES = (1, 30, 31)   # the stages of the hub: only a stage byte among them is corrected by the hub area (a field stage never is)
# The stage names that were seen in the game's own Load list. They always win over the table below.
STAGE_NAMES = {30: "Corps Headquarters", 31: "Training Area", 40: "South Wall Maria Territory"}
# mission_text.json beside this file (no os module here: the module must not even be able to write, see the tests)
STAGE_TEXT = __file__[:max(__file__.rfind("\\"), __file__.rfind("/")) + 1] + "mission_text.json"


def load_stage_names(path=STAGE_TEXT):
    """The area name of every stage that has one: "stage_names" of mission_text.json (L44: record k of the game's Load list area table,
    data1 entry 737, names stage k, which holds for all three stages seen live) with STAGE_NAMES on top. A missing or broken file gives
    STAGE_NAMES alone, so a stage outside it then has a number and no name. A name is never guessed."""
    names = {}
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f).get("stage_names") or {}
        for k, v in raw.items():
            if str(k).isdigit() and 0 < int(k) < 256 and isinstance(v, str) and v.strip():
                names[int(k)] = v.strip()
    except Exception:
        names = {}
    names.update(STAGE_NAMES)
    return names


STAGE_TABLE = load_stage_names()

SUBLOG_RVA = 0x3F9AEC8     # [exe + this] is the block of the subtitle log
SUBLOG_COUNT_OFF = 0x19648
SUBLOG_ENTRY = 0x410
SUBLOG_CAP = 100           # entries the log holds, the oldest are written over
SUBLOG_COUNT_MAX = 10_000_000   # a count above this is not a subtitle count (the pointer is not the log)
SUBLOG_KINDS = {(0, 0): "ambient", (1, 1): "chat", (61, 0x01000056): "field"}   # (a, b) pairs seen live in L41
SUBLOG_BACKLOG = 3         # lines already in the log when Game State first looks are kept as context (old), never reported as new
SUBLOG_RETRIES = 3         # an entry that reads empty (the log is being written) is tried this often before it is skipped

UNIT_BARS_PTR = 0x3B0      # [[unit + 0x3b0] + 0x68] is the bar block of a unit
BARS_BLOCK_PTR = 0x68
GAS_OFF = 0xD4             # f32 0 to 1 inside the bar block

READ_EVERY_S = 0.2         # the most often the state stack is read, a read costs a dozen small memory reads

# Every state of the game by id, from the exe (see below), for the log and the docs.
STATE_NAMES = {
    1: "Opening", 2: "Title", 3: "Ingame", 4: "DailyAreaChange", 5: "DailyProhibitArea", 6: "DailyLeaveRestrictArea", 7: "Dialog",
    8: "ScoutDialog", 9: "SupplyDialog", 10: "Shop", 11: "EquipForge", 12: "Training", 13: "TutorialReplayPause", 14: "Dining",
    15: "Camping", 16: "ReadMaterials", 17: "SquadManagement", 18: "ExteriorSquadManagement", 19: "Receiving", 20: "PracticeReception",
    21: "HorseManagement", 22: "SelectExplore", 23: "ExteriorCampSelectMove", 24: "SelectAreaChange", 25: "SelectReturnToCamp",
    26: "RoomTalk", 27: "RoomTalkMemory", 28: "RoomTalkAreaChange", 29: "Gift", 30: "DailyStartFollow", 31: "HandleEscortWarp",
    32: "MirrorAccess", 33: "FirstPersonViewInteract", 36: "Pause", 37: "PauseOnly", 38: "InfoMenu", 39: "ChaseMaterial",
    40: "ItemShortcut", 41: "Tutorial", 42: "MessageWindow", 43: "GameOver", 44: "CharacterCreation", 45: "NameInput", 46: "HandleFlow",
    47: "Result", 48: "AreaChange", 49: "QuestAchievement", 50: "TalkLog", 51: "ObservationTower", 52: "BattleReplay", 53: "Option",
    54: "ExploreResult", 55: "WantedEnemyList", 56: "TutorialList", 57: "Notebook", 58: "RegretItem", 59: "MissionStart",
    60: "UnlockCampQuestStart", 61: "FirstSetting", 62: "CharacterQuestStillBig", 63: "LostItem", 64: "DeadSquadMemberList",
    65: "PastDaily", 66: "RoadTraces", 67: "MessageTransitionByUnit", 68: "NpcDeploySelect", 69: "FailExploreReturn", 70: "MissionResult",
    71: "WantedEnemyTutorial", 72: "Gallery", 73: "ChangeCostume", 74: "SystemCheck", 75: "ClearSave", 76: "PreAlphaOpening",
    77: "PreAlphaTitle", 78: "PreAlphaEnding", 79: "TrialBattle", 80: "TrialTitle"}   # id -> class name without the CGameState prefix, all 78 states of the exe (see above)
INGAME = 3
TOP_KIND = {1: "opening", 74: "opening", 2: "title", 53: "options", 42: "message_box", 36: "pause_menu", 38: "info_menu",
            7: "dialogue", 46: "loading", 4: "loading", 22: "sortie_menu",   # 22: the sortie talk and deploy screen
            54: "mission_report", 47: "mission_report", 70: "mission_report", 69: "return_scene", 41: "tutorial"}   # The report after a sortie (47 Result and 70 MissionResult by their names), the return after a failed one, a tutorial popup

# The game's own moments: the exe has the states Gift, Dining and Camping. Their ids were read OFFLINE from the exe,
# not seen on the stack: every state class has a function returning its name (lea rax, "CGameStateGift"; ret) and sits in a vtable whose slot 1
# is the id function (mov al, ID; ret), the same code state_id() reads at run time. The method was checked against the 15 ids seen live
# (Opening 1, Title 2, Ingame 3, DailyAreaChange 4, Dialog 7, SelectExplore 22, Pause 36, InfoMenu 38, Tutorial 41, MessageWindow 42,
# HandleFlow 46, Option 53, ExploreResult 54, FailExploreReturn 69, SystemCheck 74): all 15 match, so the whole table of 78 states below comes
# from the exe (full game, sha256 7025ed92) and is as sure as those 15. STATE_NAMES is that table.
# UNCONFIRMED live: that these three states really are on top of the stack while the player gives a gift, shares a meal or camps (live check G1
# of agent-reports\gap-game.md). Receiving (19), RoomTalk (26) and ExteriorCampSelectMove (23) may belong to the same moments, they are not mapped.
MOMENT_IDS = {14: "dining", 15: "camping", 29: "gift"}     # state id -> screen kind
MOMENT_KINDS = ("gift", "dining", "camping")
TOP_KIND.update(MOMENT_IDS)

# The memory kind and the names the other mods already know (screen.screen of /state). The older reader named the kinds from the
# picture: gameplay, dialogue, menu (with "menu": "save_list" or "status"), title, options, card, story_card and unknown.
# Menus and the message box keep the name "menu" (Events and the talk pause treat them as "not the game itself"), the loading card
# is "card" (it starts the unit scan of a new level, as before), a load that has no card yet is "loading" (a new name, nothing waits
# for it), and everything that cannot be told is "unknown", which no mod takes for gameplay.
LEGACY = {"gameplay": ("gameplay", None), "dialogue": ("dialogue", None), "pause_menu": ("menu", "pause"),
          "info_menu": ("menu", "status"), "sortie_menu": ("menu", "sortie"), "message_box": ("menu", "message_box"), "options": ("options", None),
          "title": ("title", None), "opening": ("title", None), "loading": ("loading", None), "loading_card": ("card", None),
          "tips_card": ("card", None), "cutscene": ("cutscene", None), "return_scene": ("cutscene", None),
          "mission_report": ("menu", "report"), "tutorial": ("menu", "tutorial"),
          "gift": ("menu", "gift"), "dining": ("menu", "dining"), "camping": ("menu", "camping"),   # the game's own moments, see MOMENT_IDS
          "boot": ("unknown", None), "unknown": ("unknown", None)}
LEVEL_SCREENS = ("gameplay", "dialogue")   # the screens that show the level itself: the task, the gas and the subtitles mean something there (menus, loads and the title do not)
LOAD_KINDS = ("card", "story_card")        # the "Next" cards that end a level load (the unit pool is born by then). "card" is what the kind map gives, "story_card" is kept for older callers
LOADING_KINDS = ("loading", "loading_card", "tips_card", "boot", "unknown", "opening", "title")   # memory kinds where the stage byte does not say where the player is


def legacy_screen(kind):
    """(screen, menu) of a memory kind: screen is the name /state has always used, menu names the kind of menu or is None.
    A kind this map does not know is "unknown"."""
    return LEGACY.get(kind, ("unknown", None))


def screen_kind(stack_ids, mask, scenes, control=None, after_load=False):
    """The screen the player sees, from the state stack ids (bottom first, None for a state whose id could not be read), the stop
    mask (None when it could not be read), the scene count (None likewise), the control byte (CONTROL_OFF, None when not read) and
    whether a load was seen since the last gameplay screen.
    An empty stack is 'boot'. The top state decides, and an id that is not known or not readable gives 'unknown' (a new state of
    the game is never taken for the game itself). The state Ingame alone is 'loading_card' while the loading bit of the mask is set and
    one scene is loaded, 'loading' while it is set and none is, and 'unknown' when the mask could not be read. With the bit clear it is
    'loading' while no scene is loaded (the short blink between two load cards, L44), 'tips_card' (the "Next" tips card at the end of a
    field load) or 'cutscene' while the control byte says the player has no control, and 'gameplay' otherwise."""
    if not stack_ids:
        return "boot"
    top = stack_ids[-1]
    if top is None:
        return "unknown"
    if top == INGAME:
        if mask is None:
            return "unknown"
        if mask & MASK_LOADING:
            return "loading" if not scenes else "loading_card"
        if scenes == 0:
            return "loading"
        if control == CONTROL_NONE and scenes:
            return "tips_card" if after_load else "cutscene"
        return "gameplay"
    return TOP_KIND.get(top, "unknown")


def screen_fields(reading):
    """The /state screen fields of one ScreenMemory reading: {"screen", "kind", "source"} plus "menu" for a menu. screen is the name
    the other mods read (legacy_screen), kind the finer memory kind (pause_menu, info_menu, message_box, loading_card, opening ...)."""
    kind = (reading or {}).get("kind") or "unknown"
    screen, menu = legacy_screen(kind)
    out = {"screen": screen, "kind": kind, "source": "memory" if reading else "none"}
    if menu:
        out["menu"] = menu
    return out


def mission_record(recs, mission):
    """The record of a mission in the raw bytes of root + MISSION_RECS_OFF .. MISSION_RECS_END, as a dict, or None. 0xffff and None
    (no mission, a story part) give None, and so does a mission that has no record."""
    if mission is None or isinstance(mission, bool) or not isinstance(mission, int) or mission == NO_MISSION:
        return None
    if not isinstance(recs, (bytes, bytearray)):
        return None
    for o in range(0, len(recs) - 15, 16):
        r = bytes(recs[o:o + 16])
        if r[0:4] == b"\0\0\0\0" and struct.unpack_from("<H", r, 4)[0] == mission:
            cq = r[10]
            return {"mission": mission, "battle": struct.unpack_from("<H", r, 6)[0], "state": r[8], "daily": r[9],
                    "character_quest": None if cq == 0xFF else cq, "sub_quest": None if r[11] == 0xFF else r[11]}
    return None


def character_quest_index(recs, mission, titles=None):
    """The index of the character quest of a mission (into the quest title table), or None. Used only when the mission id is in the
    character quest range, the mission has its own record in `recs` and the index is inside the title table (`titles` is the list of
    titles, or None to check the range only). One live sample proves this, so every doubt gives None."""
    if mission is None or isinstance(mission, bool) or not isinstance(mission, int):
        return None
    if not (CHARACTER_QUEST_FROM <= mission <= CHARACTER_QUEST_TO):
        return None
    rec = mission_record(recs, mission)
    if not rec or rec["mission"] != mission:
        return None
    idx = rec["character_quest"]
    if idx is None or (titles is not None and not (0 <= idx < len(titles))):
        return None
    return idx


def area(stage, names=None):
    """The area of a stage byte: {"stage": n, "name": text or None}, or None for no stage (0, 255 or unreadable). The name comes from
    `names` (stage to name, default STAGE_TABLE: the game's own area table plus the three names seen live), a stage without a name in it
    has a number and no name."""
    if stage is None or isinstance(stage, bool) or not isinstance(stage, int) or stage in NO_STAGE or not 0 < stage < 256:
        return None
    return {"stage": stage, "name": (STAGE_TABLE if names is None else names).get(stage)}


def live_stage(stage_byte, hub_area, place=None):
    """The stage the player stands in: the stage byte, corrected by the hub area value when both say the hub. The stage byte keeps
    the stage of the last save, save load or load across stages, so after a map fast travel between Corps HQ and the Training Area it
    names the place the player left. The hub area value follows every fast travel. It is used only when the stage byte is a hub stage
    (HUB_STAGES) and the value is one seen live (HUB_AREA_STAGE): a field stage, an unknown value (0 shows at the start of a load) or an
    unreadable one leave the stage byte as it is. So does the Trost value beside another byte: a real arrival in Trost sets the byte to
    1, and late in the story (Chapter 7, L66) the value reads 2 at Corps Headquarters."""
    if stage_byte not in HUB_STAGES:
        return stage_byte
    if stage_byte != TROST_STAGE and place in PLACE_STAGE:
        return PLACE_STAGE[place]        # the same in every chapter seen, so it goes before the hub area value
    there = HUB_AREA_STAGE.get(hub_area, stage_byte)
    return stage_byte if there == TROST_STAGE else there


def stage_counts(kind, stack_ids):
    """Whether the stage byte says where the player is: a level is loaded (Ingame is the bottom of the state stack) and the screen is not
    a load, the opening, the title or something unreadable. On the title screens the byte holds the header of the newest or of the selected
    save, which is not a place the player stands in."""
    return bool(stack_ids) and stack_ids[0] == INGAME and kind not in LOADING_KINDS


def sub_entry(raw):
    """One 0x410 byte subtitle log entry: {"text", "sound" (8 hex digits), "a", "b", "kind"} (kind: "ambient", "chat", "field" or None).
    None when the entry is short, empty or its length is not one a line can have."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) < SUBLOG_ENTRY:
        return None
    ln = struct.unpack_from("<H", raw, 0)[0]
    if not 0 < ln <= 0x400:
        return None
    text = bytes(raw[2:2 + ln]).decode("utf-8", "replace").replace("\x00", "").strip()
    if not text:
        return None
    a = struct.unpack_from("<H", raw, 0x408)[0]
    b = struct.unpack_from("<I", raw, 0x40C)[0]
    return {"text": text, "sound": "%08x" % struct.unpack_from("<I", raw, 0x404)[0], "a": a, "b": b, "kind": SUBLOG_KINDS.get((a, b))}


def sub_slots(first, count):
    """The entry slots of the lines first .. count - 1 (oldest first). Only the last SUBLOG_CAP lines are still in the log."""
    if first is None or count is None or count <= first:
        return []
    return [k % SUBLOG_CAP for k in range(max(first, count - SUBLOG_CAP), count)]


def gas_from_bytes(raw):
    """The gas fraction (0 to 1) from the 4 bytes at the bar block + GAS_OFF, or None when they are not a number from 0 to 1."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) < 4:
        return None
    g = struct.unpack_from("<f", raw, 0)[0]
    return round(g, 4) if g == g and 0.0 <= g <= 1.0 else None


def _plausible_ptr(p):
    return 0x10000 <= p < 0x7FFFFFFFFFFF and p % 8 == 0


class ScreenMemory:
    """Reads the screen kind through `read(addr, size) -> bytes or None`, with `base` the exe base address. read_state() is cheap to
    call as often as you like: it reads memory at most once per `every` seconds and otherwise returns the last answer. It never raises
    and never gives "gameplay" for something it could not read: root pointer null or unreadable is 'boot' (no game state yet) or
    'unknown' (a read that failed)."""

    def __init__(self, read, base, clock=time.monotonic, every=READ_EVERY_S):
        self.read, self.base, self.clock, self.every = read, base, clock, every
        self.last, self.last_try = None, None
        self.reads = 0           # how many times memory was read (tests count it)
        self.after_load = False  # a load was seen since the last gameplay screen (the next no control screen is the tips card)
        self.shown = None        # the kind read_state last reported
        self.pending, self.pending_since = None, None   # a kind that is read but not reported yet (the hold) and since when
        self._ids = {}           # state vtable address -> state id (a vtable never changes while the game runs)
        self.log = SubtitleLog(read, base)   # the game's subtitle log, polled by poll_lines (it has its own state)

    def _q(self, addr):
        b = self.read(addr, 8) if addr else None
        return struct.unpack("<Q", b)[0] if b and len(b) == 8 else None

    def _u32(self, addr):
        b = self.read(addr, 4)
        return struct.unpack("<I", b)[0] if b and len(b) == 4 else None

    def state_id(self, state_ptr):
        """The id of a state object (the byte its vtable's slot 1 loads), or None when it cannot be read."""
        if not state_ptr or not _plausible_ptr(state_ptr):
            return None
        vt = self._q(state_ptr)
        if vt is None or not _plausible_ptr(vt):
            return None
        if vt in self._ids:
            return self._ids[vt]
        fn = self._q(vt + 8)
        code = self.read(fn, 3) if fn and _plausible_ptr(fn) else None
        if code and len(code) == 3 and code[0] == 0xB0 and code[2] == 0xC3:
            self._ids[vt] = code[1]
            return code[1]
        return None

    def _fresh(self):
        root = self._q(self.base + ROOT_PTR_RVA)
        if root is None:
            return {"kind": "unknown", "why": "the save root pointer could not be read"}
        if not root:
            return {"kind": "boot", "stack": [], "why": "no save root yet"}
        if not _plausible_ptr(root):
            return {"kind": "unknown", "why": "the save root pointer is not an address"}
        n = self._q(root + STACK_COUNT_OFF)
        arr = self._q(root + STACK_ARRAY_OFF)
        if n is None or arr is None:
            return {"kind": "unknown", "why": "the state stack could not be read"}
        if n == 0:
            return {"kind": "boot", "stack": [], "why": "no game state yet"}
        if n > STACK_MAX or not _plausible_ptr(arr):
            return {"kind": "unknown", "why": "the state stack does not look like one (count %d)" % n}
        raw = self.read(arr, 8 * n)
        if not raw or len(raw) != 8 * n:
            return {"kind": "unknown", "why": "the state array could not be read"}
        ptrs = struct.unpack("<%dQ" % n, raw)
        ids = [self.state_id(p) for p in ptrs]
        mask = self._u32(root + MASK_OFF)
        scenes = self._q(root + SCENES_OFF)
        cb = self.read(root + CONTROL_OFF, 1) if ids and ids[-1] == INGAME else None
        control = cb[0] if cb and len(cb) == 1 else None
        kind = screen_kind(ids, mask, scenes, control, self.after_load)
        if kind in AFTER_LOAD_FROM:
            self.after_load = True
        elif kind == "gameplay":
            self.after_load = False
        out = {"kind": kind, "stack": ids, "mask": mask, "scenes": scenes, "control": control, "stage": None}
        if stage_counts(kind, ids):
            sb = self.read(root + STAGE_OFF, 1)
            byte = sb[0] if sb and len(sb) == 1 and sb[0] not in NO_STAGE else None
            hub = self._u32(root + HUB_AREA_OFF) if byte in HUB_STAGES else None
            place = self._u32(root + PLACE_OFF + 4) if byte in HUB_STAGES and self._u32(root + PLACE_OFF) == PLACE_ID else None
            out["stage"] = live_stage(byte, hub, place)
            if byte in HUB_STAGES:
                out["stage_byte"], out["hub_area"], out["place"] = byte, hub, place
        if kind == "unknown":
            out["why"] = "a state id or the stop mask could not be read" if None in ids or mask is None else \
                "a state the game has that was not seen before (id %s%s)" % (ids[-1], ", " + STATE_NAMES[ids[-1]] if ids[-1] in STATE_NAMES else "")
        return out

    def poll_lines(self):
        """What the subtitle log did since the last call (SubtitleLog.poll), or None when it cannot be read. Never raises."""
        return self.log.poll()

    def read_state(self, now=None):
        now = self.clock() if now is None else now
        if self.last is not None and self.last_try is not None and 0 <= now - self.last_try < self.every:
            return self.last
        self.last_try = now
        self.reads += 1
        try:
            got = self._fresh()
        except Exception as exc:
            got = {"kind": "unknown", "why": "the state stack read failed (%s)" % type(exc).__name__}
        got["at"] = now
        self._hold(got, now)
        self.last = got
        return got

    def _hold(self, got, now):
        """Gameplay after a load or a cutscene (HOLD_FROM) is reported only once it read gameplay for GAMEPLAY_HOLD_S, a cutscene after
        gameplay only once it read so for CUTSCENE_HOLD_S: until then the reading keeps the kind shown before, with "raw_kind" the fresh one
        and "held" True. The first reading ever, and every other change (a menu, the dialogue, a load), are reported at once."""
        kind = got.get("kind")
        need = 0.0
        if kind == "gameplay" and self.shown in HOLD_FROM:
            need = GAMEPLAY_HOLD_S
        elif kind == "cutscene" and self.shown == "gameplay":
            need = CUTSCENE_HOLD_S
        if need:
            if self.pending != kind:
                self.pending, self.pending_since = kind, now
            if now - self.pending_since < need:
                got["raw_kind"], got["kind"], got["held"] = kind, self.shown, True
                return
        self.pending, self.pending_since = None, None
        self.shown = kind


class SubtitleLog:
    """The game's own subtitle log, read through `read(addr, size) -> bytes or None` with `base` the exe base address.

    poll() says what happened since the last call: {"count": lines since the last load, "new": [entries that were not seen before, oldest first],
    "old": [lines that were already in the log when Game State first looked, kept as context only], "reset": True when a load started the
    count over}, or None when the log could not be read (the last good state is kept). An entry is {"text", "sound", "a", "b", "kind"}.
    Rules: the first look never reports a line as new (a restart of Game State is not a new line), a count that falls is a load, and the old
    entries stay in memory after it: an entry is taken only when its bytes differ from what that place held when it was last looked at
    (so a line the game has not written yet, or written in the same place the old one stood, is never reported twice), an entry that reads
    empty or unchanged is tried again for a few polls before it is given up. It never raises and never writes."""

    def __init__(self, read, base):
        self.read, self.base = read, base
        self.seen = None         # the count up to which lines were taken, None before the first look
        self.prev = {}           # slot -> the bytes the slot held when it was last looked at (a line in it is old until its bytes change)
        self.retries = 0
        self.polls = 0

    def _q(self, addr):
        b = self.read(addr, 8)
        return struct.unpack("<Q", b)[0] if b and len(b) == 8 else None

    def _snapshot(self, blk):
        raw = self.read(blk + 8, SUBLOG_CAP * SUBLOG_ENTRY)
        if raw and len(raw) == SUBLOG_CAP * SUBLOG_ENTRY:
            self.prev = {i: bytes(raw[i * SUBLOG_ENTRY:(i + 1) * SUBLOG_ENTRY]) for i in range(SUBLOG_CAP)}
        else:
            self.prev = {}

    def poll(self):
        self.polls += 1
        try:
            if SUBLOG_RVA is None:                                  # another game version, and the log was not found in it
                return None
            blk = self._q(self.base + SUBLOG_RVA)
            if blk is None or not _plausible_ptr(blk):
                return None
            raw = self.read(blk + SUBLOG_COUNT_OFF, 4)
            if not raw or len(raw) != 4:
                return None
            count = struct.unpack("<I", raw)[0]
            if count > SUBLOG_COUNT_MAX:
                return None
            out = {"count": count, "new": [], "old": [], "reset": False}
            if self.seen is None:
                self._snapshot(blk)
                self.seen = count
                for slot in sub_slots(max(0, count - SUBLOG_BACKLOG), count):
                    e = sub_entry(self.prev.get(slot))
                    if e:
                        out["old"].append(e)
                return out
            if count < self.seen:
                self.seen, self.retries, out["reset"] = 0, 0, True      # a load: the count starts over, what the places hold now is old
            first = self.seen
            if count - first > SUBLOG_CAP:
                first = count - SUBLOG_CAP                          # more lines than the log holds: the oldest are gone
            took = first
            for k in range(first, count):
                slot = k % SUBLOG_CAP
                one = self.read(blk + 8 + slot * SUBLOG_ENTRY, SUBLOG_ENTRY)
                if not one or len(one) != SUBLOG_ENTRY:
                    break
                one = bytes(one)
                e = sub_entry(one)
                if e is None or one == self.prev.get(slot):
                    self.retries += 1                               # empty, or the old line still stands there: the game writes it just now
                    if self.retries < SUBLOG_RETRIES:
                        break                                       # the same entry is tried again at the next poll
                    self.retries = 0                                # given up: skipped
                else:
                    self.retries = 0
                    out["new"].append(e)
                self.prev[slot] = one
                took = k + 1
            self.seen = took
            return out
        except Exception:
            return None


def read_gas(read, unit):
    """The gas of the player unit at address `unit`: a fraction from 0 to 1, or None (no unit, a pointer that is not one, a value that is not a
    fraction). Three small reads."""
    try:
        if not unit:
            return None
        b = read(unit + UNIT_BARS_PTR, 8)
        p1 = struct.unpack("<Q", b)[0] if b and len(b) == 8 else 0
        if not _plausible_ptr(p1):
            return None
        b = read(p1 + BARS_BLOCK_PTR, 8)
        blk = struct.unpack("<Q", b)[0] if b and len(b) == 8 else 0
        if not _plausible_ptr(blk):
            return None
        return gas_from_bytes(read(blk + GAS_OFF, 4))
    except Exception:
        return None


# ---------------------------------------------------------------- Titans near the player
# The game's actor table (identity.Chain: 700 slots, actor +0x44 kind id, +0x60 position in cm) is read once per call. A kind is a Titan
# when its record in the game's character kind table (data0 entry 164) has a scale in (0, 1] at +4 (people have 0 there): titan_kinds.json,
# built by prototype\re\titans\kind_titans.py (203 of 1150 kinds, all 30 named Titan forms among them, no person).
# PROVEN LIVE (round 629, 19 Dec 2026, the 57th Expedition story battle of `lc.py scenario fight`): the actor table held 18 actors of Titan
# kinds (510, 520, 544, 600, 620, 640, 720 the Female Titan, 820, 1076) while the unit pool Game State scans held only the player and
# two others. The three Titans in front of the player stood 9 to 33 m away and moved 9 to 26 m in 3 s. The other 15 sat on their round
# spawn numbers 86 m to 1.1 km away and did not move: those have f32 1.0 at actor +0xd4 only when active (the three near ones and the
# player 1.0, the far Titans 0). So a Titan counts when its kind is a Titan kind, it is active and it stands within the radius.
# Kind 490 (50 actors on round numbers 370 m and more away, scale 0) is not a Titan.
# Also seen, NOT proven, not read: actor +0xc4, +0xc8 and +0xd0 i32 look like hp (people 1000, the L40 candidate, Titans 75, 125, 300,
# 600), +0x00 the spawn point, +0x10 a live copy of the position on active actors only.
TITANS_ON = True           # Game State publishes "titans" in /state (False: never read)
TITAN_RADIUS_M = 80.0      # a Titan further away than this does not count as "near"
TITAN_HP_OFF = 0xC8        # i32, the health now, 12 bytes before TITAN_ACTIVE_OFF
TITAN_ACTIVE_OFF = 0xD4    # f32, 1.0 while the actor is active (spawned and moving), 0 on a Titan that waits at its spawn point
TITAN_KINDS_FILE = "titan_kinds.json"


def load_titan_kinds(path=None):
    """The set of Titan kind ids, or an empty set when the file is missing or broken (then nothing is ever a Titan)."""
    if not path:   # next to this file (no os module here: the test that keeps this module read only forbids it)
        here = __file__.replace("\\", "/").rsplit("/", 1)
        path = (here[0] + "/" if len(here) == 2 else "") + TITAN_KINDS_FILE
    try:
        with open(path, encoding="utf-8") as f:
            return {int(k) for k in json.load(f).get("titan_kinds") or [] if isinstance(k, int)}
    except Exception:
        return set()


def titans_near(actors, player_cm, kinds, radius_m=TITAN_RADIUS_M):
    """actors: [{"kind_id", "pos"}] (pos in cm, x y z, z with the same offset for everybody), an actor with "active": False is left out.
    Returns {"count", "nearest_m", "within_m"}: how many Titan actors stand within radius_m of the player on the ground plane (x, z), and
    the distance of the nearest one in metres (None when none is near). A position that is not finite or is zero is skipped (an actor
    being set up)."""
    if not player_cm:
        return {"count": 0, "nearest_m": None, "within_m": radius_m}
    px, pz = float(player_cm[0]), float(player_cm[2])
    near = []
    for a in actors:
        if a is None or a.get("kind_id") not in kinds or a.get("active") is False:
            continue
        x, _y, z = (float(v) for v in a["pos"])
        if not (abs(x) < 1e7 and abs(z) < 1e7) or (x == 0.0 and z == 0.0):
            continue
        d = ((x - px) ** 2 + (z - pz) ** 2) ** 0.5 / 100.0
        if d <= radius_m:
            near.append(d)
    return {"count": len(near), "nearest_m": round(min(near), 1) if near else None, "within_m": radius_m}


class TitanReader:
    """Titans near the player from the actor table. chain: an identity.Chain (or anything with table(), slots(table), actor(addr)).
    read(player_cm) gives the titans_near dict, or None when no level is loaded or the table cannot be read. One read of the 700 slots,
    one small read per filled slot (135 in the story battle) and one 4 byte read per Titan, so call it at most once a second."""

    def __init__(self, chain, kinds=None, radius_m=TITAN_RADIUS_M):
        self.chain = chain
        self.kinds = load_titan_kinds() if kinds is None else set(kinds)
        self.radius_m = radius_m
        self.level, self.alive, self.downed = None, set(), 0

    def health(self, table, actor, now):
        """Counts a Titan whose health falls to 1, that is what the game leaves a killed one with until its body is gone (about 17 s)."""
        if table != self.level:
            self.level, self.alive, self.downed = table, set(), 0
        if now > 1:
            self.alive.add(actor)
        elif actor in self.alive:
            self.alive.discard(actor)
            self.downed += 1

    def read(self, player_cm):
        try:
            if not self.kinds:
                return None
            table = self.chain.table()
            slots = self.chain.slots(table) if table else None
            if not slots:
                return None
            acts = []
            for p in slots:
                a = self.chain.actor(p) if p else None
                if a is None or a["kind_id"] not in self.kinds:
                    continue
                b = self.chain.read(p + TITAN_HP_OFF, 16)       # one more small read, for Titan kinds only
                now, active = (struct.unpack_from("<i", b)[0], struct.unpack_from("<f", b, 12)[0]) if b and len(b) == 16 else (0, 0.0)
                self.health(table, p, now)
                a["active"] = active == 1.0 and now != 1
                acts.append(a)
            return dict(titans_near(acts, player_cm, self.kinds, self.radius_m), downed=self.downed)
        except Exception:
            return None
