"""AOT3 Game State, developer test control. Not in any download: release.json never lists it and the build refuses a *_dev.py file.

aot3_gamestate.py imports this file from main() when it sits beside it. Nothing happens unless the switch is given: `--dev` on the
command line or the environment variable AOT3_DEV=1 (the supervisor sets it for its test mode).

POST /dev/target {"name"}   /target returns that named unit (the nearest one with that name, first name or full name, any case) for
                            60 seconds, with "fallback": false and "dev_override": true. Its distance and bearing are the real ones.
                            An empty name clears it. /state then has "dev_target": {"name", "left_s"} while it holds.
GET  /health                the usual answer plus "dev": true
A request with an Origin header or a foreign Host gets 403, a name nobody carries right now gets 404 with the names that exist.
For live checks that need to talk to a chosen character without turning the player towards them.
"""
import importlib
import os
import time

DEV = False
DEV_TARGET_S = 60.0
dev_target = {"name": None, "until": 0.0}


def find_named(snap, name):
    """The nearest unit whose name is `name` ("Mikasa", "Mikasa Ackerman", any case), or None."""
    q = str(name or "").strip().lower()
    if not q:
        return None
    short_name = (_ag or importlib.import_module("aot3_gamestate")).short_name
    hits = [c for c in snap["characters"] if isinstance(c.get("name"), str)
            and q in (c["name"].lower(), short_name(c["name"]).lower())]
    return min(hits, key=lambda c: c["dist_m"]) if hits else None


def set_dev_target(snap, name, now=None):
    """Returns (ok, answer). An empty name clears the override. The unit must be in the list right now."""
    now = time.time() if now is None else now
    if not str(name or "").strip():
        dev_target.update(name=None, until=0.0)
        return True, {"ok": True, "cleared": True}
    c = find_named(snap, name)
    if not c:
        known = sorted({x["name"] for x in snap["characters"] if x.get("name")})
        return False, {"error": "no unit named %r right now" % str(name)[:40], "known": known}
    dev_target.update(name=str(name).strip()[:40], until=now + DEV_TARGET_S)
    return True, {"ok": True, "name": c["name"], "unit": c["unit"], "seconds": DEV_TARGET_S, "dist_m": c["dist_m"],
                  "bearing_deg": c["bearing_deg"]}


_ag = None


def _from_page(handler):
    host = (handler.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
    return handler.headers.get("Origin") is not None or host not in ("127.0.0.1", "localhost")


def route_target(handler, req):
    if not DEV:
        return 404, {"error": "unknown path"}
    if _from_page(handler):
        return 403, {"error": "a web page may not call this"}
    ok, out = set_dev_target(_ag.snapshot(), req.get("name"))
    return (200 if ok else 404), out


def route_health(handler, query):
    snap = _ag.snapshot()
    return 200, {"ok": True, "game": snap["game"], "version": _ag.VERSION, "build": snap.get("build"),
                 "exe": snap.get("exe"), "perf": snap.get("perf"), "dev": DEV}


def install(ag, argv=None, force=False):
    """Called by aot3_gamestate.load_extension. Returns True when the dev control is on. force=True is for tests."""
    global DEV, _ag
    _ag = ag
    argv = argv if argv is not None else []
    on = bool(force or "--dev" in argv or os.environ.get("AOT3_DEV") == "1")
    while "--dev" in argv:
        argv.remove("--dev")
    DEV = on
    if not on:
        return False
    ag.ROUTES[("POST", "/dev/target")] = route_target
    ag.ROUTES[("GET", "/health")] = route_health
    if not getattr(ag.pick_target, "dev_wrapped", False):
        plain_pick, plain_snapshot = ag.pick_target, ag.snapshot

        def pick_target(snap, max_m=8.0, max_deg=32.0, now=None, keeper=None):
            t = time.time() if now is None else now
            if DEV and dev_target["name"] and t < dev_target["until"]:
                c = find_named(snap, dev_target["name"])
                if c:
                    return dict(c, fallback=False, dev_override=True)
            return plain_pick(snap, max_m, max_deg, now, keeper)

        def snapshot():
            out = plain_snapshot()
            now = time.time()
            if DEV and dev_target["name"] and now < dev_target["until"]:
                out["dev_target"] = {"name": dev_target["name"], "left_s": round(dev_target["until"] - now, 1)}
            return out

        pick_target.dev_wrapped = snapshot.dev_wrapped = True
        pick_target.__doc__, pick_target.plain = plain_pick.__doc__, plain_pick
        ag.pick_target, ag.snapshot = pick_target, snapshot
    return True
