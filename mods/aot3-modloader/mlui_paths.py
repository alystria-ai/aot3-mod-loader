"""Where the Mod Loader window finds things. One object, so tests can point every path at a temp folder.

Installed layout (the Mod Loader download):

    <game>\\AOT3.exe, dinput8.dll, ModLoader-settings.ini, aot3_modloader.log, aot3_modloader.status.json, aot_bg_mod.log
    <game>\\plugins\\                     plugin DLLs, load_order.txt, aot3_launcher.log, the older aot3_modloader.ini
    <game>\\aot3mods\\mods\\<mod>\\         the mods, mods.txt switches their parts
    <game>\\aot3mods\\modloader\\           what this window keeps: ui_state.json, watches.json
    <game>\\aot3mods\\dumps\\, watches\\, crashdumps\\

A developer tree has no game folder beside the mods. Then AOT3_GAME_DIR names one, or the game tabs show that none was found.
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))          # <game>\aot3mods\mods\aot3-modloader
SETTINGS_NAME = "ModLoader-settings.ini"


def data_dir():
    return os.environ.get("AOT3_DATA") or os.path.join(os.environ.get("LOCALAPPDATA") or HERE, "AOT3Mods")


class Paths:
    def __init__(self, game=None, mods=None, home=None):
        self.mods = os.path.abspath(mods or os.path.dirname(HERE))
        self.aot3mods = os.path.dirname(self.mods)
        if game is None:
            game = os.environ.get("AOT3_GAME_DIR") or None
            beside = os.path.dirname(self.aot3mods)
            if not game and os.path.isfile(os.path.join(beside, "AOT3.exe")):
                game = beside
        self.game = os.path.abspath(game) if game else None
        # what the window writes: inside the game's aot3mods folder when installed, else in the data folder
        if home:
            self.home = os.path.abspath(home)
        elif self.game:
            self.home = os.path.join(self.game, "aot3mods")
        else:
            self.home = data_dir()
        ai = os.path.join(self.mods, "aot3-ai-companions")
        self.launcher = os.path.join(self.mods, "aot3-launcher")
        self.logs = os.path.join(ai if os.path.isdir(ai) else self.launcher, "logs")
        self.gamestate = os.path.join(self.mods, "aot3-gamestate")
        self.ui = os.path.join(self.home, "modloader")
        self.dumps = os.path.join(self.home, "dumps")
        self.watch_logs = os.path.join(self.home, "watches")
        self.crashdumps = os.path.join(self.game, "aot3mods", "crashdumps") if self.game else os.path.join(self.home, "crashdumps")

    def in_game(self, *parts):
        return os.path.join(self.game, *parts) if self.game else None

    @property
    def settings_ini(self):
        return self.in_game(SETTINGS_NAME)

    @property
    def old_ini(self):
        return self.in_game("plugins", "aot3_modloader.ini")

    @property
    def hook_ini(self):
        return self.in_game("aot3hook.ini")

    @property
    def load_order(self):
        return self.in_game("plugins", "load_order.txt")

    @property
    def outside_ini(self):
        return self.in_game("plugins", "outside_mods.ini")

    @property
    def status_json(self):
        return self.in_game("aot3_modloader.status.json")

    @property
    def plugins(self):
        return self.in_game("plugins")

    def ui_file(self, name):
        return os.path.join(self.ui, name)


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)
    return path
