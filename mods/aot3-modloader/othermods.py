"""Other authors' mods that come with a dinput8.dll, and the repair for a Mod Loader that one of them replaced.

Only one file in the game folder can be called dinput8.dll. A mod whose zip holds a dinput8.dll and is extracted over the game
folder takes the place of AOT3 Mod Loader, and then no plugin loads. This module knows the mods that are on Nexus (recognised by
text inside their DLL, never by loading them), says where each one belongs next to Mod Loader, and can put things right:

    python othermods.py            repair (what the "Repair Mod Loader.bat" beside this file runs)
    python othermods.py --check    say what a repair would do and change nothing
    python othermods.py --undo     put back the files that the tidy step below moved

A repair only moves and copies. It never deletes a file. It moves the other mod's dinput8.dll to the place where Mod Loader runs
it (or parks it in aot3mods\\other-dinput8 when that mod cannot work next to Mod Loader, or when it is another loader for .asi
files such as Ultimate ASI Loader) and copies AOT3 Mod Loader back from aot3mods\\mods\\aot3-modloader.

Two more things for a player who should not have to do anything by hand:
    tidy      a mod copied into the game folder together with its zip's own folder (<game>\\<Zip name>\\plugins\\X.dll) is moved
              into place (plugins, scripts, aot3mods, next to AOT3.exe, or an asset folder as a file mod). Mod Loader runs it at
              window start, and the repair runs it too. It never overwrites, waits 30 seconds after the last write, and keeps a
              journal in aot3mods\\modloader\\tidy.json for --undo.
    overlaps  mods that change the same part of the game (the performance mods) get one plain line in the Mods tab.

Python standard library only. Every text here is read by players, so it has no dashes or semicolons.
"""
import hashlib
import json
import os
import shutil
import sys
import time

try:
    from modloader_strings import tr
except ImportError:                  # a bare copy of this file still works, in English
    def tr(text, data=None):
        return text


def N_(text):
    """Marks an English text that is shown later through tr, so test_texts finds it."""
    return text

LOADER_MARK = b"AOT3 Mod Loader v"
LOADER_EXPORT = b"AOT3Loader_Version"
OLD_HOOK_MARK = b"AOT3 Hook v"
READ_LIMIT = 16 * 1024 * 1024
PARKED = ("aot3mods", "other-dinput8")


def wide(text):
    return text.encode("utf-16-le")


PERF = "performance"        # the group of mods that overlap, see VRAM_POOL below

# sha256 of the files that Mod Loader runs the patch of (loader_rules.h PatchProxies must list the same files)
STUTTER_PINNED = ("907eed43c0eaceca8f4af4346897587c5a98783a0c0315f23baee10b14cabc42",      # version 1.0
                  "b9b581265a182a005deb2545bec1401e913ebd242e251472fed66a01b089cdf2")      # version 1.1


# The name that ReShade gets from its own setup for this game. From plugins\dinput8 it starts after the game made its first picture and shows nothing.
RESHADE = N_("ReShade runs as dxgi.dll next to AOT3.exe, with its ReShade.ini beside it.")
# One entry per known mod. "markers" is a list of alternatives, an alternative is a tuple of byte strings that must all be in the
# file. "where" is the path (as parts) where the file belongs next to Mod Loader, or None when it cannot run there and is parked.
# "works" is yes, no or unknown (unknown means the mod runs, but nobody has proven it beside Mod Loader in the game).
KNOWN = (
    {"id": "reshade", "name": "ReShade", "nexus": None, "markers": [(b"ReShadeVersion", b"crosire's ReShade")],
     "where": ("dxgi.dll",), "works": "yes", "line": RESHADE, "say": RESHADE},
    {"id": "titan-shift", "name": "Titan Shift", "nexus": 24, "markers": [(b"Aot3TitanTag",), (b"TitanShift.ini", b"Aot3Titan")],
     "where": ("plugins", "TitanShift.asi"), "works": "yes",
     "line": N_("Play as the shifters."),
     "say": N_("Titan Shift runs from plugins\\TitanShift.asi. Keep its TitanShift folder beside AOT3.exe.")},
    {"id": "enhanced-sliders", "name": "Enhanced Sliders", "nexus": 12, "markers": [(wide("aot3mod.ini"),), (b"aot3mod.ini", b"AOT3PAT1")],
     "where": ("enhanced_sliders.asi",), "works": "yes",
     "line": N_("Bigger body sliders and jiggle physics."),
     "say": N_("Enhanced Sliders runs as enhanced_sliders.asi in the game folder. It takes the folder it sits in as its home, so leave "
            "it there beside its aot3mod.ini and its mods folder. Do not move it into plugins.")},
    {"id": "first-person", "name": "First Person", "nexus": 64, "markers": [(wide("AoT3FirstPerson.ini"),), (b"AoT3 First Person",)],
     "where": ("AoT3FirstPerson.asi",), "works": "yes",
     "line": N_("See the game through your Scout's eyes."),
     "say": N_("First Person runs as AoT3FirstPerson.asi in the game folder, beside its AoT3FirstPerson.ini.")},
    {"id": "combat-uniform", "name": "Combat Uniform Early Unlock", "nexus": 26,
     "markers": [(wide("CombatUnlock.log"),), (b"Combat Uniform ID 1 unlocked",)],
     "where": ("plugins", "CombatUniformUnlock.asi"), "works": "yes",
     "line": N_("Unlocks the Season 4 combat uniform early."),
     "say": N_("Combat Uniform Early Unlock runs from plugins\\CombatUniformUnlock.asi.")},
    # the Mod Loader edition (plugins\SurveySquad.dll) holds the same text, it is told apart by its plugin export
    {"id": "survey-squad", "name": "Survey Squad (standalone)", "nexus": 60, "markers": [(wide("SurveySquad.ini"),)],
     "unless": (b"AOT3Plugin_Init", b"AOT3Plugin_EarlyLoad"),
     "where": None, "works": "no",
     "line": N_("Choose your expedition squad."),
     "say": N_("This is the standalone edition of Survey Squad. With Mod Loader use the Mod Loader edition from the same Nexus page "
            "(it goes into the plugins folder).")},
    # Versions 1.0 and 1.1 (the sha256 above) work from plugins\dinput8.dll: Mod Loader runs the gate and the patch that its DllMain would run
    # when the game itself loads it (src\patchproxy.h). Any other version is parked as before, its patch is not known to Mod Loader.
    {"id": "stutter-reduction", "name": "Stutter Reduction", "nexus": 17, "markers": [(wide("AoT3Loader"), wide("AoT3Physics.asi"))],
     "where": ("plugins", "dinput8.dll"), "works": "yes", "patches": True, "pinned": STUTTER_PINNED, "overlap": PERF,
     "line": N_("Fewer stutters. Mod Loader runs its patch."),
     "say": N_("Stutter Reduction runs from plugins\\dinput8.dll. Mod Loader runs its patch before the game starts, so the game is patched."),
     "other_where": None, "other_works": "no",
     "other_line": N_("Fewer stutters. Only works as the game's own dinput8.dll."),
     "other_say": N_("This version of Stutter Reduction only works as the game's own dinput8.dll, so it does nothing next to Mod Loader. "
                  "Mod Loader only knows how to run versions 1.0 and 1.1 of it. Use one or the other.")},
    {"id": "autododge", "name": "Auto Just-Dodge QoL Mod Menu", "nexus": 51, "markers": [(b"AOT3_AutoDodge",), (b"AOT3 Mod Menu",)],
     "where": ("plugins", "dinput8", "Auto Just-Dodge", "dinput8.dll"), "works": "unknown",
     "line": N_("Auto dodge, auto pickup and a menu on F5."),
     "say": N_("Auto Just-Dodge runs from plugins\\dinput8\\Auto Just-Dodge and starts a few seconds after the game. Nobody has proven "
            "its F5 menu beside Mod Loader yet. If it does not show, ask its author for an .asi edition.")},
    {"id": "no-intro", "name": "No-Intro", "nexus": 4, "markers": [(b"AOT3-No-Intro.ini",), (wide("AOT3-No-Intro.ini"),)],
     "where": ("scripts", "AOT3-No-Intro.asi"), "works": "yes",
     "line": N_("Skips the start up logos."),
     "say": N_("No-Intro runs from scripts\\AOT3-No-Intro.asi. You do not need its version.dll.")},
    # Added 19 Dec 2026 from the Nexus files of Dec 14 to 18. The first group are made for Mod Loader and load by what they export
    # (an early plugin loads before the game, the others a few seconds after it), so nothing has to be chosen by the player.
    {"id": "streaming-budget", "name": "StreamingBudget", "nexus": 75, "markers": [(b"StreamingBudget.dll", b"AOT3Plugin_EarlyLoad")],
     "where": ("plugins", "StreamingBudget.dll"), "works": "yes", "overlap": PERF,
     "line": N_("Tweaks loading and streaming to cut stalls."),
     "say": N_("Tweaks loading and streaming to cut stalls.")},
    {"id": "thunder-spear", "name": "Thunder Spear", "nexus": 73, "markers": [(b"aot3_linux_port.ini", b"AOT3Plugin_EarlyLoad")],
     "where": ("plugins", "aot3_linux_port.dll"), "works": "yes", "overlap": PERF,
     "line": N_("Faster loading and smoother frame pacing."),
     "say": N_("Faster loading and smoother frame pacing.")},
    {"id": "outfit-framework", "name": "Outfit Framework", "nexus": 80, "markers": [(b"outfit_framework.log", b"AOT3Plugin_EarlyLoad")],
     "where": ("plugins", "outfit_framework.dll"), "works": "yes",
     "line": N_("Adds new outfits for your character. Start the game twice after adding a pack."),
     "say": N_("Adds new outfits for your character. Start the game twice after adding a pack.")},
    {"id": "gallery-pitch", "name": "Character Angle Changer", "nexus": 92, "markers": [(b"aot3_gallery_pitch.dll", b"AOT3Plugin_Init")],
     "where": ("plugins", "aot3_gallery_pitch.dll"), "works": "yes",
     "line": N_("Lets the camera of the character viewer turn up and down."),
     "say": N_("Lets the camera of the character viewer turn up and down.")},
    {"id": "cloak-toggle", "name": "Combat Cloak Toggle", "nexus": 69, "markers": [(b"cloak_toggle.ini", b"AOT3Plugin_EarlyLoad")],
     "where": ("plugins", "cloak_toggle.dll"), "works": "yes",
     "line": N_("Switch the combat cloak on and off."),
     "say": N_("Switch the combat cloak on and off.")},
    {"id": "survey-squad-ml", "name": "Survey Squad", "nexus": 60, "markers": [(wide("SurveySquad.ini"), b"AOT3Plugin_Init")],
     "where": ("plugins", "SurveySquad.dll"), "works": "yes",
     "line": N_("Choose your expedition squad."),
     "say": N_("Choose your expedition squad.")},
    # The Titan Summoner family needs Titan Shift. They are .asi files for the plugins folder. Their guide tells the player to put
    # Ultimate ASI Loader in the game folder as dinput8.dll, which Mod Loader does not need (see the entry below).
    {"id": "titan-summoner", "name": "Titan Summoner", "nexus": 88, "markers": [(b"TitanSummoner.pdb", b"TitanShift.asi")],
     "where": ("plugins", "TitanSummoner.asi"), "works": "yes",
     "line": N_("Summon Titans as bosses. Needs Titan Shift."),
     "say": N_("Summon Titans as bosses. Needs Titan Shift.")},
    {"id": "eren-royal-power", "name": "Titan Summoner: Eren Founder Power", "nexus": 114, "markers": [(b"8 Colossal Titans summoned to march!",)],
     "where": ("plugins", "ErenRoyalPower.asi"), "works": "yes",
     "line": N_("Eren calls a march of Colossal Titans. Needs Titan Shift."),
     "say": N_("Eren calls a march of Colossal Titans. Needs Titan Shift.")},
    {"id": "zeke-royal-power", "name": "Titan Summoner: Zeke Royal Power", "nexus": 110, "markers": [(b"4 Pure Titans summoned around the Beast!",), (b"8 Pure Titans + Cart Titan summoned!",)],
     "where": ("plugins", "ZekeRegalPower.asi"), "works": "yes",
     "line": N_("Zeke calls Pure Titans around him. Needs Titan Shift."),
     "say": N_("Zeke calls Pure Titans around him. Needs Titan Shift.")},
    {"id": "annie-scream", "name": "Titan Summoner: Annie Survival Instinct", "nexus": 117, "markers": [(b"Pure Titans attracted to devour Annie!",)],
     "where": ("plugins", "AnnieSurviveScream.asi"), "works": "yes",
     "line": N_("Annie's scream draws Pure Titans to her. Needs Titan Shift."),
     "say": N_("Annie's scream draws Pure Titans to her. Needs Titan Shift.")},
    {"id": "scout-hunter", "name": "Titan Summoner: Fight the Scouts", "nexus": 124, "markers": [(b"F8 requires an active Titan Shift form",)],
     "where": ("plugins", "ScoutHunter.asi"), "works": "yes",
     "line": N_("The Scouts hunt you while you are a Titan. Needs Titan Shift."),
     "say": N_("The Scouts hunt you while you are a Titan. Needs Titan Shift.")},
    {"id": "titan-shift-fix", "name": "Titan Summoner: Fix For Shifts", "nexus": 123, "markers": [(b"TitanShift_UpdateFix", b"TitanShift.asi")],
     "where": ("plugins", "TitanShift_UpdateFix.asi"), "works": "yes",
     "line": N_("Makes Titan Shift 1.1.4 run on the newer game version."),
     "say": N_("Makes Titan Shift 1.1.4 run on the newer game version.")},
    # Not a Nexus mod, but the guide of Titan Summoner asks for it, and as dinput8.dll it takes the place of Mod Loader and then loads
    # every .asi a second time. Mod Loader loads .asi files itself, so it is parked.
    {"id": "ultimate-asi-loader", "name": "Ultimate ASI Loader", "nexus": None, "markers": [(b"IsUltimateASILoader", b"InitializeASI")],
     "where": None, "works": "no",
     "line": N_("Another loader for .asi mods."),
     "say": N_("Mod Loader already loads .asi files itself, so you do not need Ultimate ASI Loader. It is parked, because as dinput8.dll "
            "it would take the place of Mod Loader. Put .asi files in the plugins folder.")},
    # A loader with an interface of its own (AOT3Loader_GetSDK) that its mods look up in the module named dinput8.dll.
    {"id": "aot3se", "name": "AoT3SE", "nexus": 145, "markers": [(b"AoT3ModLoader_crash.txt", b"foreign dinput8 proxy (early, unchained)")],
     "where": None, "works": "no",
     "line": N_("Another loader for .asi mods."),
     "say": N_("AoT3SE is another loader. It is parked, because as dinput8.dll it would take the place of Mod Loader. "
            "Nape Focus and Choice Hint need AoT3SE and do nothing without it.")},
)

# Mods that change the loading threads, the streaming budget or the video memory of the game. Their authors say not to run them
# together (StreamingBudget and VRAM Pool Fix say so on their pages), and Stutter Reduction does its own patch of the same areas.
# VRAM Pool Fix has no text that can be read here (its Nexus file is held back for review), so it is told apart by its two files.
VRAM_POOL = {"id": "vram-pool-fix", "name": "VRAM Pool Fix", "nexus": 84, "where": None, "works": "unknown", "overlap": PERF,
             "files": ("XINPUT1_4.dll", "AOT3VRAMFix.exe"),
             "line": N_("Caps the video memory pool of the game."), "say": N_("Caps the video memory pool of the game.")}

# THAIMOD's dinput8.dll holds no text of its own. It is told apart by its Thai files beside it.
THAIMOD = {"id": "thaimod", "name": "THAIMOD", "nexus": 5, "where": ("plugins", "dinput8.dll"), "works": "yes",
           "line": N_("Thai translation."),
           "say": N_("THAIMOD's dinput8.dll goes into the plugins folder as it is. Mod Loader runs it for you.")}
THAI_FILES = (("asset", "archive", "z_thai.arc"), ("asset", "fdata", "release", "0xffe00001.fdata"))


def read_head(path, limit=READ_LIMIT):
    try:
        with open(path, "rb") as f:
            return f.read(limit)
    except OSError:
        return None


_CACHE = {}


def identify(path, game=None):
    """The known mod a DLL or ASI file is (a copy of its table entry), or None. Read from the file's own bytes, never loaded."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (os.path.abspath(path), st.st_size, st.st_mtime_ns, bool(game and thai_installed(game)))
    if key in _CACHE:
        found = _CACHE[key]
        return dict(found) if found else None
    found = None
    data = read_head(path)
    if data is not None:
        for entry in KNOWN:
            if any(m in data for m in entry.get("unless", ())):
                continue
            if any(all(m in data for m in alt) for alt in entry["markers"]):
                found = entry
                break
        if found is None and game and thai_installed(game) and len(data) < 64 * 1024 and b"DirectInput8Create" in data:
            found = THAIMOD
    if found is not None and found.get("pinned") and (data is None or hashlib.sha256(data).hexdigest() not in found["pinned"]):
        # a mod whose patch Mod Loader only knows for exact files: another version is an ordinary proxy that does nothing here
        found = dict(found, where=found["other_where"], works=found["other_works"], line=found["other_line"], say=found["other_say"],
                     patches=False, overlap=None)
    if len(_CACHE) > 256:
        _CACHE.clear()
    _CACHE[key] = found
    return dict(found) if found else None


def thai_installed(game):
    return any(os.path.isfile(os.path.join(game, *rel)) for rel in THAI_FILES)


def is_our_loader(data):
    """True for AOT3 Mod Loader. Its banner text alone is not enough, other mods name it in their own text (Cloak Toggle does),
    so its own export AOT3Loader_Version must be there too (every Mod Loader build has it)."""
    return data is not None and LOADER_MARK in data and LOADER_EXPORT in data and b"DirectInput8Create" in data


def sha8(data):
    return hashlib.sha256(data).hexdigest()[:8]


def unique(path):
    """path itself when free, else the same name with (2), (3) and so on before the extension."""
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    n = 2
    while os.path.exists("%s (%d)%s" % (base, n, ext)):
        n += 1
    return "%s (%d)%s" % (base, n, ext)


def rel_text(game, path):
    return os.path.relpath(path, game)


# The places Mod Loader loads files from (see Discover in src\aot3_modloader.cpp). A second copy of a mod in any of them is loaded
# a second time, so the repair never puts a copy there when the same mod is already in one of them.
LOADED_PLACES = ((("",), ".asi"), (("scripts",), ".asi"), (("plugins",), ".dll"), (("plugins",), ".asi"),
                 (("plugins", "asi"), ".asi"), (("plugins", "dinput8"), ".dll"))


def loaded_files(game):
    out = []
    for parts, ext in LOADED_PLACES:
        folder = os.path.join(game, *parts)
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for n in names:
            p = os.path.join(folder, n)
            if n.lower().endswith(ext) and os.path.isfile(p):
                out.append(p)
    sub = os.path.join(game, "plugins", "dinput8")
    try:
        folders = os.listdir(sub)
    except OSError:
        folders = []
    for d in folders:
        dp = os.path.join(sub, d)
        if not os.path.isdir(dp):
            continue
        try:
            names = os.listdir(dp)
        except OSError:
            continue
        out += [os.path.join(dp, n) for n in names if n.lower().endswith(".dll") and os.path.isfile(os.path.join(dp, n))]
    return out


def file_hash(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                h.update(block)
    except OSError:
        return None
    return h.hexdigest()


def loaded_copy(game, live):
    """A file in the places Mod Loader loads from with the same bytes as live, or None."""
    try:
        size = os.path.getsize(live)
    except OSError:
        return None
    mine = None
    for p in loaded_files(game):
        try:
            if os.path.getsize(p) != size:
                continue
        except OSError:
            continue
        mine = mine or file_hash(live)
        if mine and file_hash(p) == mine:
            return p
    return None


def plan(game):
    """What a repair would do for this game folder: {"state", "mod", "move", "copy", "lines"}.

    state is "ok" (Mod Loader is in place), "repair" (something to move or copy), "no-loader-copy" (the Mod Loader files that a
    repair copies from are missing), "unreadable" (the dinput8.dll there cannot be read, so it is left alone) or "no-game"
    (no AOT3.exe here)."""
    out = {"state": "ok", "mod": None, "move": None, "copy": None, "lines": []}
    if not game or not os.path.isfile(os.path.join(game, "AOT3.exe")):
        out.update(state="no-game", lines=[tr("AOT3.exe was not found here, so this is not the game folder.")])
        return out
    live = os.path.join(game, "dinput8.dll")
    spare = os.path.join(game, "aot3mods", "mods", "aot3-modloader", "dinput8.dll")
    there = os.path.lexists(live)
    data = read_head(live) if os.path.isfile(live) else None
    if there and data is None:
        # never treat a file that is there but cannot be read (in use, blocked by an antivirus, a folder) as missing
        out.update(state="unreadable", lines=[
            tr("The dinput8.dll in the game folder could not be read, so nothing was changed. It may be in use or blocked by an "
            "antivirus. Close the game and try again.")])
        return out
    if is_our_loader(data):
        out["lines"] = [tr("AOT3 Mod Loader is in place. Nothing to repair.")]
        return out
    have = is_our_loader(read_head(spare))
    if not have:
        out.update(state="no-loader-copy", lines=[
            tr("The copy of AOT3 Mod Loader that a repair puts back is missing (aot3mods\\mods\\aot3-modloader\\dinput8.dll)."),
            tr("Extract the Mod Loader download into the game folder again, then run the repair.")])
        return out
    out["state"] = "repair"
    out["copy"] = (spare, live)
    if data is None:
        out["lines"].append(tr("There is no dinput8.dll in the game folder, so Mod Loader will be put back."))
        return out
    if OLD_HOOK_MARK in data:
        dest = os.path.join(game, *PARKED, "old AOT3 Hook", "dinput8.dll")
        out["move"] = (live, unique(dest))
        out["lines"].append(tr("The dinput8.dll here is an old AOT3 Hook, which Mod Loader replaced. It is parked in %s.") % rel_text(game, os.path.dirname(dest)))
        return out
    mod = identify(live, game)
    out["mod"] = mod
    name = mod["name"] if mod else "Other mod %s" % sha8(data)
    park = os.path.join(game, *PARKED, name, "dinput8.dll")
    same = loaded_copy(game, live)
    if mod and mod["where"]:
        dest = os.path.join(game, *mod["where"])
    elif mod:
        dest = None
    else:
        dest = os.path.join(game, "plugins", "dinput8", name, "dinput8.dll")
    if same:
        # the same mod would load twice, and two copies of one hook mod can crash the game
        dest = park
        out["lines"].append(tr("The dinput8.dll here is %s. The same file is already in %s, where Mod Loader runs it, so this copy is "
                            "parked in %s.") % (mod["name"] if mod else tr("another mod"), rel_text(game, same), rel_text(game, os.path.dirname(park))))
    elif dest and os.path.lexists(dest):
        # another version of the mod is already in its place: keep both files, but only one where it loads
        out["lines"].append(tr("The dinput8.dll here is %s. Another file is already in %s, so this copy is parked in %s. Keep the "
                            "newer one in %s.") % (mod["name"] if mod else tr("another mod"), rel_text(game, dest),
                                                 rel_text(game, os.path.dirname(park)), rel_text(game, dest)))
        dest = park
    elif dest and mod:
        out["lines"].append(tr("The dinput8.dll here is %s. It is moved to %s.") % (mod["name"], rel_text(game, dest)))
    elif mod:
        dest = park
        out["lines"].append(tr("The dinput8.dll here is %s. It cannot run next to Mod Loader, so it is parked in %s.") % (
            mod["name"], rel_text(game, os.path.dirname(dest))))
    else:
        out["lines"].append(tr("The dinput8.dll here belongs to a mod this tool does not know. It is moved to %s, where Mod Loader "
                            "runs it a few seconds after the game starts.") % rel_text(game, os.path.dirname(dest)))
    out["move"] = (live, unique(dest))
    if mod:
        out["lines"].append(tr(mod["say"]))
    return out


def move_no_overwrite(src, dest):
    """Move src to dest, which must not exist. Never replaces a file: os.rename refuses an existing target on Windows (shutil.move
    would copy over it). Between drives (a junction) it copies to a new file and removes src only when the copy is whole."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.lexists(dest):
        raise FileExistsError(17, tr("the target is already there"), dest)
    try:
        os.rename(src, dest)
        return
    except OSError as e:
        if getattr(e, "winerror", None) != 17 and e.errno != 18:     # ERROR_NOT_SAME_DEVICE, EXDEV
            raise
    with open(src, "rb") as fi, open(dest, "xb") as fo:
        shutil.copyfileobj(fi, fo)
    if file_hash(src) != file_hash(dest):
        raise OSError(5, tr("the copy differs from the file"), dest)
    os.remove(src)


def repair(game, apply=True):
    """Do the plan (or only describe it with apply False). Returns the plan plus "done" (True when the folder is right now)
    and "error" (a sentence, when a file could not be moved or copied).

    Order: Mod Loader is first copied to a new file beside AOT3.exe (no name the game or the loader reads), then the other mod's
    file is moved, then the new file takes the name dinput8.dll. A failure at any step undoes the steps before it, so the game
    folder is never left without a dinput8.dll or with half a file, and no file is ever overwritten."""
    p = plan(game)
    p["done"] = p["state"] == "ok"
    p["error"] = ""
    if p["state"] != "repair" or not apply:
        return p
    spare, live = p["copy"]
    tmp = unique(live + ".repair-new")
    made = False
    moved = None
    try:
        with open(spare, "rb") as fi, open(tmp, "xb") as fo:
            made = True
            shutil.copyfileobj(fi, fo)
        if not is_our_loader(read_head(tmp)) or file_hash(tmp) != file_hash(spare):
            raise OSError(5, tr("the copy of Mod Loader is not whole"), tmp)
        if p["move"]:
            src, dest = p["move"]
            move_no_overwrite(src, dest)
            moved = (src, dest)
            p["lines"].append(tr("Moved the file."))
        os.rename(tmp, live)     # live is gone now, and os.rename never replaces a file that appeared meanwhile
        tmp = None
        p["lines"].append(tr("Put AOT3 Mod Loader back as dinput8.dll."))
        p["done"] = True
    except OSError as e:
        if moved:
            try:
                os.rename(moved[1], moved[0])
                p["lines"].append(tr("The move was undone."))
            except OSError:
                p["lines"].append(tr("The other mod's file stays in %s.") % rel_text(game, moved[1]))
        p["error"] = tr("A file could not be moved or copied (%s). Close the game and try again.") % (e.strerror or e)
        p["lines"].append(p["error"])
    finally:
        if made and tmp and os.path.isfile(tmp):
            try:
                os.remove(tmp)   # only our own new copy of Mod Loader, never a player's file
            except OSError:
                pass
    return p


# ---------------------------------------------------------------- mods made for an older game version
# A mod that works on fixed places in the game carries the link time stamp of the AOT3.exe it was made for, because it compares it
# with the running game. The stamps of the released game versions, oldest first. A file that holds one of the older stamps and not
# the one of the installed game does not know this game version. A file without any stamp says nothing, so it gets no line.
GAME_STAMPS = (0x6B06AA53, 0x6B220F44)       # up to 21 Dec 2026, and version 1.04 of 22 Dec 2026


def exe_stamp(path):
    """The link time stamp in the header of a Windows program, or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
        at = int.from_bytes(head[60:64], "little")
        if head[:2] != b"MZ" or head[at:at + 4] != b"PE\0\0" or len(head) < at + 12:
            return None
        return int.from_bytes(head[at + 8:at + 12], "little")
    except OSError:
        return None


_STAMPS = {}


def known_stamps(path):
    """The stamps of GAME_STAMPS that a file holds (read by bytes, kept until the file changes), or None when it cannot be read."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (os.path.abspath(path), st.st_size, st.st_mtime_ns)
    if key not in _STAMPS:
        data = read_head(path)
        if data is None:
            return None
        if len(_STAMPS) > 256:
            _STAMPS.clear()
        _STAMPS[key] = frozenset(s for s in GAME_STAMPS if s.to_bytes(4, "little") in data)
    return _STAMPS[key]


def made_for_older(path, game):
    """True when this file only knows game versions older than the installed one. Titan Shift counts as up to date while the
    Fix For Shifts mod is there, which makes it run on the newer game."""
    now = exe_stamp(os.path.join(game, "AOT3.exe")) if game else None
    if now is None:
        return False
    found = known_stamps(path)
    if not found or now in found:
        return False
    if now in GAME_STAMPS and max(GAME_STAMPS.index(s) for s in found) > GAME_STAMPS.index(now):
        return False                 # the mod is newer than the game, not older
    if now not in GAME_STAMPS and now.to_bytes(4, "little") in (read_head(path) or b""):
        return False                 # a game version this Mod Loader does not know yet, but the mod does
    mod = identify(path, game)
    return not (mod and mod["id"] == "titan-shift" and "titan-shift-fix" in present(game))


# Fix For Shifts has two files. The one that speaks of a drive.txt bypass is for the Titan Shift of GitHub: with the 1.1.4 file of
# Nexus it crashed the game at every transformation (2 of 2), the file called Nexus works.
FIX_FOR_OTHER_EDITION = b"with drive.txt bypass"
TITAN_SHIFT_NEXUS = ("acad8dccd30857a4e58816a1d984549bdc139a806a7636ef8a5f3daf40364e8f",)


def wrong_fix(path, game):
    """True for the Fix For Shifts file that crashes the game together with the Titan Shift file that is installed."""
    mod = identify(path, game)
    if not mod or mod["id"] != "titan-shift-fix" or FIX_FOR_OTHER_EDITION not in (read_head(path) or b""):
        return False
    titan = present(game).get("titan-shift")
    return bool(titan) and file_hash(titan["_path"]) in TITAN_SHIFT_NEXUS


def wrong_fix_line():
    """The one plain line of that file."""
    return tr("This file crashes the game when you transform, because it was made for another edition of Titan Shift. Replace it with the file TitanShift Universal Fix Nexus from the same Nexus page.")


def titan_shift_off(path, game):
    """The line for a Titan Shift that switched itself off at the last start, "" when it did not. Its own log ends with that sentence: a Titan
    Shift that runs writes on after it. A log from before the fix was put there says nothing about the fix."""
    if (identify(path, game) or {}).get("id") != "titan-shift":
        return ""
    logs = [os.path.join(d, "TitanShift", "TitanShift.log") for d in (game, os.path.dirname(path), os.environ.get("LOCALAPPDATA") or game)]
    logs = [p for p in logs if os.path.isfile(p)]
    if not logs:
        return ""
    newest = max(logs, key=os.path.getmtime)
    with open(newest, "rb") as f:
        f.seek(max(0, os.path.getsize(newest) - 4096))
        last = f.read().strip().rsplit(b"\n", 1)[-1]
    if b"The mod stays off" not in last:
        return ""
    fix = present(game).get("titan-shift-fix")
    if not fix:
        return tr('Titan Shift switched itself off, because it was made for another game version. Get the file TitanShift Universal Fix Nexus from the Nexus page of Fix For Shifts, put it in the plugins folder and restart the game.')
    return tr('Titan Shift switched itself off, because the fix did not reach it. TitanShift.asi and the file of TitanShift Universal Fix Nexus must both sit directly in the plugins folder. Then restart the game.') if os.path.getctime(fix["_path"]) < os.path.getmtime(newest) else ""


def older_line():
    """The one plain line of a mod that only knows an older game version."""
    return tr("It was made for an older version of the game, so it may do nothing or crash the game. Look for an update on its Nexus page, or switch it off.")


# ---------------------------------------------------------------- mods that overlap
def present(game):
    """The known mods that sit in the places Mod Loader loads from, {id: table entry with "_path"}. Read by bytes, nothing is loaded."""
    out = {}
    if not game:
        return out
    for path in loaded_files(game):
        mod = identify(path, game)
        if mod:
            mod["_path"] = path
            out.setdefault(mod["id"], mod)
    pool = [os.path.join(game, n) for n in VRAM_POOL["files"]]
    if all(os.path.isfile(p) for p in pool):
        out[VRAM_POOL["id"]] = dict(VRAM_POOL, _path=pool[0])
    return out


def overlaps(game, off=()):
    """{mod id: [names of the other mods of its group]} for each mod that shares its group with another one that is there and not
    switched off. off is a collection of rel paths (lower case, like plugins\\StreamingBudget.dll) that the player switched off."""
    off = set(off)
    groups = {}
    for mod in present(game).values():
        group = mod.get("overlap")
        if not group or rel_text(game, mod["_path"]).lower() in off:
            continue
        groups.setdefault(group, []).append(mod)
    out = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        for mod in members:
            out[mod["id"]] = sorted(m["name"] for m in members if m["id"] != mod["id"])
    return out


def overlap_line(names):
    """The one plain line a mod shows when others change the same part of the game."""
    return tr("It changes the same part of the game as %s. Running both can cause stutter or crashes, so use only one of them.") % ", ".join(names)


# ---------------------------------------------------------------- mods copied in with their zip's own folder
# A zip that is meant for the game folder has a plugins folder (or an .asi, or an aot3mods or asset folder) at its top. A player who
# copies the folder that "Extract all" made, instead of what is in it, ends up with <game>\<Zip name>\plugins\X.dll, where nothing
# loads it. tidy finds such folders and moves what is in them where it belongs. It only moves, it never overwrites or deletes (a
# file whose place is taken stays where it is), it leaves a folder alone that was written to in the last 30 seconds (an
# extraction still running), and it writes a journal, so that --undo can put every file back.
RESERVED_DIRS = ("asset", "plugins", "scripts", "aot3mods")
CONFIG_EXT = (".ini", ".json", ".cfg", ".toml")
QUIET_S = 30
JOURNAL = ("aot3mods", "modloader", "tidy.json")


def _walk_files(folder, limit=5000):
    """(path, parts relative to folder) of every file below folder, at most limit of them."""
    out = []
    for root, _dirs, files in os.walk(folder):
        for name in files:
            out.append((os.path.join(root, name), os.path.relpath(os.path.join(root, name), folder).split(os.sep)))
            if len(out) >= limit:
                return out
    return out


def _has_ext(files, *exts):
    return any(parts[-1].lower().endswith(exts) for _p, parts in files)


def _newest(folder, limit=400):
    """The newest modification time among the first files and folders below folder (an unfinished extraction is still writing)."""
    newest = 0.0
    seen = 0
    for root, dirs, files in os.walk(folder):
        for name in dirs + files:
            try:
                newest = max(newest, os.stat(os.path.join(root, name)).st_mtime)
            except OSError:
                pass
            seen += 1
            if seen >= limit:
                return newest
    try:
        return max(newest, os.stat(folder).st_mtime)
    except OSError:
        return newest


def _layout(game, root, name):
    """What this folder holds that belongs in the game folder: a list of (source, destination) pairs, a file each, or a folder for an
    asset folder (which becomes a file mod)."""
    moves = []
    plugins = os.path.join(root, "plugins")
    if os.path.isdir(plugins):
        files = _walk_files(plugins)
        if _has_ext(files, ".dll", ".asi"):
            moves += [(src, os.path.join(game, "plugins", *parts)) for src, parts in files]
    scripts = os.path.join(root, "scripts")
    if os.path.isdir(scripts):
        files = _walk_files(scripts)
        if _has_ext(files, ".asi"):
            moves += [(src, os.path.join(game, "scripts", *parts)) for src, parts in files]
    mods = os.path.join(root, "aot3mods")
    if os.path.isdir(mods):
        moves += [(src, os.path.join(game, "aot3mods", *parts)) for src, parts in _walk_files(mods)]
    try:
        top = sorted(os.listdir(root))
    except OSError:
        top = []
    asis = [n for n in top if n.lower().endswith(".asi") and os.path.isfile(os.path.join(root, n))]
    if asis:      # an .asi at the top of the zip belongs next to AOT3.exe together with the settings file beside it
        moves += [(os.path.join(root, n), os.path.join(game, n)) for n in top
                  if os.path.isfile(os.path.join(root, n)) and n.lower().endswith((".asi",) + CONFIG_EXT)]
    assets = os.path.join(root, "asset")
    if os.path.isdir(assets) and not moves:
        moves.append((assets, os.path.join(game, "aot3mods", "files", name, "asset")))
    return moves


def _layout_in_plugins(game, root, name):
    """The same for a folder inside plugins. Plugins keep their own data in such folders, so only a zip with a plugins folder of its own counts,
    or the file of a mod that is known to belong into plugins."""
    if os.path.isdir(os.path.join(root, "plugins")):
        return _layout(game, root, name)
    moves = []
    for n in sorted(os.listdir(root)):
        path = os.path.join(root, n)
        if n.lower().endswith((".asi", ".dll")) and os.path.isfile(path) and ((identify(path, game) or {}).get("where") or ("",))[0] == "plugins":
            moves.append((path, os.path.join(game, "plugins", n)))
    return moves


def tidy_plan(game, now=None):
    """The folders inside the game folder that hold a mod laid out for the game folder, and where their files would go:
    {"folders": [{"name", "root", "moves", "skipped"}], "lines": []}. Nothing is changed."""
    now = time.time() if now is None else now
    out = {"folders": [], "lines": []}
    if not game or not os.path.isdir(game):
        return out
    try:
        tops = [(n, os.path.join(game, n), _layout) for n in sorted(os.listdir(game))]
    except OSError:
        return out
    plugins = os.path.join(game, "plugins")
    if os.path.isdir(plugins):          # a zip folder put into plugins: nothing loads what is below it, but for the folders of LOADED_PLACES
        loads = {place[1] for place, _ext in LOADED_PLACES if place[0] == "plugins" and len(place) == 2}
        tops += [(n, os.path.join(plugins, n), _layout_in_plugins) for n in sorted(os.listdir(plugins)) if n.lower() not in loads]
    for name, top, layout in tops:
        if name.lower() in RESERVED_DIRS or name.startswith(".") or not os.path.isdir(top) or os.path.isfile(os.path.join(top, "AOT3.exe")):
            continue
        if now - _newest(top) < QUIET_S:
            continue
        candidates = [top]
        try:
            candidates += [os.path.join(top, n) for n in sorted(os.listdir(top)) if os.path.isdir(os.path.join(top, n))]
        except OSError:
            pass
        for root in candidates:
            if os.path.basename(root).lower() in RESERVED_DIRS and root != top:
                continue
            moves = layout(game, root, name)
            if not moves:
                continue
            free = [(s, d) for s, d in moves if not os.path.lexists(d)]
            skipped = [(s, d) for s, d in moves if os.path.lexists(d)]
            out["folders"].append({"name": name, "root": root, "moves": free, "skipped": skipped})
            break              # the folder that holds the layout is found, the ones below it are part of it
    return out


def _journal_path(game):
    return os.path.join(game, *JOURNAL)


def read_journal(game):
    try:
        with open(_journal_path(game), encoding="utf-8") as f:
            doc = json.load(f)
        return [m for m in doc.get("moves", []) if isinstance(m, dict) and m.get("from") and m.get("to")]
    except (OSError, ValueError, AttributeError):
        return []


def _write_journal(game, moves):
    path = _journal_path(game)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"moves": moves}, f, indent=1)
    except OSError:
        pass


def moved_from(game, rel):
    """Where Mod Loader moved the file now at rel (relative to the game folder) from, or None (the last 300 moves are kept)."""
    want = rel.lower()
    for m in read_journal(game):
        if m["to"].lower() == want or m["to"].lower().startswith(want + os.sep):
            return os.path.dirname(m["from"]) or m["from"]
    return None


def moved_line(game, rel):
    """The one plain line for a file that Mod Loader moved into place, or an empty text."""
    src = moved_from(game, rel)
    return tr("Mod Loader moved this mod here from %s. It loads from the next game start.") % src if src else ""


def tidy(game, apply=True, now=None):
    """Move the mods that were copied into the game folder with their zip's own folder into place. Returns the plan plus "lines",
    "moved" (how many files or folders were moved) and "error" (a sentence, when something could not be moved)."""
    p = tidy_plan(game, now)
    p["moved"] = 0
    p["error"] = ""
    done = []
    for folder in p["folders"]:
        name = folder["name"]
        for src, dest in folder["skipped"]:
            p["lines"].append(tr("%s is already there, so %s was left where it is.") % (rel_text(game, dest), rel_text(game, src)))
        moves = folder["moves"]
        if not moves:
            continue
        only_assets = len(moves) == 1 and os.path.isdir(moves[0][0])
        if only_assets:
            p["lines"].append((tr("%s changes game files. Its asset folder was moved to %s, so you can switch it on and off in the Mod Loader window.")
                               if apply else tr("%s changes game files. Its asset folder is moved to %s, so you can switch it on and off in the Mod Loader window."))
                              % (name, rel_text(game, os.path.dirname(moves[0][1]))))
        else:
            p["lines"].append((tr("The folder %s holds a mod that has to sit in the game folder itself. %d files were moved into place and load from the next game start.")
                               if apply else tr("The folder %s holds a mod that has to sit in the game folder itself. %d files are moved into place and load from the next game start."))
                              % (name, len(moves)))
        if not apply:
            continue
        for src, dest in moves:
            try:
                move_no_overwrite(src, dest)
            except OSError as e:
                p["error"] = tr("A file could not be moved or copied (%s). Close the game and try again.") % (e.strerror or e)
                p["lines"].append(p["error"])
                continue
            p["moved"] += 1
            done.append({"from": rel_text(game, src), "to": rel_text(game, dest), "when": time.strftime("%Y-%m-%dT%H:%M:%S")})
    if done:
        _write_journal(game, (read_journal(game) + done)[-300:])
    return p


def undo(game):
    """Put back what the last tidy moved. Returns {"lines": [...], "moved": n}. A file whose old place is taken stays where it is."""
    out = {"lines": [], "moved": 0}
    moves = read_journal(game)
    if not moves:
        out["lines"].append(tr("Nothing to undo."))
        return out
    left = []
    for m in reversed(moves):
        src, dest = os.path.join(game, m["to"]), os.path.join(game, m["from"])
        if not os.path.lexists(src):
            continue
        try:
            move_no_overwrite(src, dest)
            out["moved"] += 1
            out["lines"].append(tr("Put %s back in %s.") % (os.path.basename(src), rel_text(game, os.path.dirname(dest))))
        except OSError:
            left.append(m)
            out["lines"].append(tr("%s is already there, so %s was left where it is.") % (rel_text(game, dest), rel_text(game, src)))
    _write_journal(game, left)
    if not out["lines"]:
        out["lines"].append(tr("Nothing to undo."))
    return out


def game_folder_from_here():
    """The game folder when this file sits where the Mod Loader download puts it: <game>\\aot3mods\\mods\\aot3-modloader."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.dirname(os.path.dirname(os.path.dirname(here)))


def main(argv):
    try:
        sys.stdout.reconfigure(errors="replace")   # a game path with letters the console code page lacks must not end the run
    except (AttributeError, ValueError):
        pass
    check = "--check" in argv
    args = [a for a in argv if not a.startswith("--")]
    game = os.path.abspath(args[0]) if args else game_folder_from_here()
    if "--undo" in argv:
        for ln in undo(game)["lines"]:
            print(ln)
        return 0
    result = repair(game, apply=not check)
    for ln in result["lines"]:
        print(ln)
    tidied = tidy(game, apply=not check) if result["state"] != "no-game" else {"lines": [], "error": "", "folders": []}
    for ln in tidied["lines"]:
        print(ln)
    pending = result["state"] == "repair" or any(f["moves"] for f in tidied["folders"])
    if check and pending:
        print(tr("Nothing was changed. Run the repair without --check to do this."))
    ok = (result["done"] or (check and result["state"] == "repair")) and not tidied["error"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
