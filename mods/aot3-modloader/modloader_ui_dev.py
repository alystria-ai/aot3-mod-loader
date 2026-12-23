"""Mod Loader window, developer controls. Not in any download: release.json never lists this file and the build refuses a *_dev.py file.

modloader_ui.py imports this file from main() (load_extension) when it sits beside it. It takes the switch below out of the command
line and fills the hooks that modloader_ui.py leaves empty, so a player's copy has none of them.

python modloader_ui.py --test
  for automated tests: the window never shows by itself and never watches keys. The supervisor's own test mode
  (aot3_supervisor_dev.py) starts the part with it.

Other things this file switches on:
- the environment variable AOT3_VD_OFF names the file that says the invisible test screen is switched off, then no pictures are drawn on it
- a picture at another Windows scaling (App dpi, --shots --dpi) also sets Tk's own scaling, so the fonts follow it

Tests and the picture tool call install(modloader_ui, []) to get the same hooks without a command line.
"""
import os


def install(module, argv=None, options=None):
    """Hook this file into modloader_ui (the module object). argv is the command line (--test is taken out of it), options is the
    dict modloader_ui reads its start options from (module.OPTIONS when omitted). Safe to call twice."""
    options = module.OPTIONS if options is None else options
    argv = [] if argv is None else argv
    if "--test" in argv:
        while "--test" in argv:
            argv.remove("--test")
        options["test"] = True
    module.VD_OFF = os.environ.get("AOT3_VD_OFF", "")
    module.SCALING_HOOK = set_scaling
    return options


def set_scaling(root, dpi):
    """Tk's scaling for a Windows scaling of dpi (1.5 is 150 percent), so a picture at another scaling gets the fonts that go with it."""
    root.tk.call("tk", "scaling", dpi * 96 / 72.0)
