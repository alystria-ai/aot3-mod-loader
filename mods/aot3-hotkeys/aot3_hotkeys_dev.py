"""AOT3 Hotkeys, developer test control. Not in any download: release.json never lists it and the build refuses a *_dev.py file.

aot3_hotkeys.py imports this file from main() when it sits beside it. Nothing happens unless the switch is given: `--dev` on the
command line or the environment variable AOT3_DEV=1 (the supervisor sets both for its test mode).

POST /dev/pad feeds a fake controller state to the engine (see dev\\aot3_dev_pad.py, which holds the fake pad and its documentation).
GET /health also says "dev": true. No browser page may use the path, not even this service's own page.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_hk = None


def owns(path):
    return path.startswith("/dev/")


def wrap_readers(app, keys, pad, focus):
    """The readers a fake controller can drive. Without the fake pad file the readers stay as they are."""
    app.devpad, app.dev_pad = None, (lambda body: dev_pad(app, body))
    try:
        dev_dir = os.path.join(HERE, "dev")
        if dev_dir not in sys.path:
            sys.path.append(dev_dir)
        import aot3_dev_pad
        keys, pad, focus, app.devpad = aot3_dev_pad.wrap(keys, pad, focus)
    except ImportError:
        pass
    return keys, pad, focus


def health(app, out):
    if getattr(app, "devpad", None) is not None:
        out["dev"] = True


def route(app, method, path, query, body):
    if method == "POST" and path == "/dev/pad" and getattr(app, "devpad", None) is not None:
        return dev_pad(app, body)
    return None


def dev_pad(app, body):
    import aot3_dev_pad as D
    hk = _hk or __import__("aot3_hotkeys")
    K, ApiError = hk.K, hk.ApiError
    if not isinstance(body, dict) or not isinstance(body.get("buttons"), list) or not body["buttons"] \
            or not all(isinstance(b, str) for b in body["buttons"]):
        raise ApiError(400, "bad_body", "Send {\"buttons\": [\"Back\", \"X\"], \"ms\": 300}.")
    try:
        buttons = K.parse_pad("+".join(body["buttons"]))
    except K.BindingError as exc:
        raise ApiError(400, "bad_button", str(exc))
    try:
        ms = float(body.get("ms", D.DEFAULT_MS))
    except (TypeError, ValueError):
        raise ApiError(400, "bad_ms", "ms must be a number.")
    if not (D.MIN_MS <= ms <= D.MAX_MS):
        raise ApiError(400, "bad_ms", "ms must be between %d and %d." % (D.MIN_MS, D.MAX_MS))
    focus = body.get("focus", "game")
    if focus not in ("game", "overlay", "real"):
        raise ApiError(400, "bad_focus", "focus must be \"game\", \"overlay\" or \"real\".")
    try:
        return app.devpad.press(buttons, ms / 1000.0, focus, app.engine, app.dispatcher)
    except D.DevBusy as exc:
        raise ApiError(409, "busy", str(exc))


def install(hk, argv=None, force=False):
    """Called by aot3_hotkeys.load_extension. Returns True when the dev control is on. force=True is for tests."""
    global _hk
    _hk = hk
    argv = argv if argv is not None else []
    on = bool(force or "--dev" in argv or os.environ.get("AOT3_DEV") == "1")
    while "--dev" in argv:
        argv.remove("--dev")
    if not on:
        return False
    me = sys.modules[__name__]
    if me not in hk.EXTENSIONS:
        hk.EXTENSIONS.append(me)
    return True
