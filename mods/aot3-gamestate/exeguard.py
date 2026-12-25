"""AOT3 Game State: is the running AOT3.exe one we can read, place by place.

Why: another mod may change AOT3.exe in place (Infinite ODM Gas, the ultrawide patch). The sha256 of the whole file then differs
from the stock one, yet the few places Game State depends on (the unit class, the code that uses the save root, the bond table, the
pause states) usually do not. So instead of one whole file hash, Game State keeps a signature per place (a "site", table in
exe_sites.py, taken from the stock exe by prototype\\re\\make_sites.py) and compares it with the bytes of the running game. A site
that matches is used, a site that does not match switches off only the features that need it, and the answer names the site.
It is the same idea as siteguard.h in the AI plugin and AOT3 Hook (C++), kept in step by make_sites.py.

Two things are checked: the PE header (time stamp, entry point, the first sections with their address and size, extra sections after
those are allowed and the file checksum is not compared) and, per site, the bytes. After a game update the header differs and nothing of
this table is used. AOT3 Hook then looks for the same places in the new exe (foundsites.py reads its result), and check_found compares
the bytes at the places it found and works every address out again from the code of the running game: the build is then "adapted". What was
not found beyond doubt stays off, with the reason. liveproof.py does the rest while a level runs. The stock file (whole file sha256 known to Game State) is the fast path: all features on, no signature is read.

Everything that touches the game comes in as a function `read(rva, n) -> bytes or None`, so tests drive it with a file on disk.
Nothing is written anywhere.
"""
import struct

import exe_sites
import found_proofs
import foundsites

HEAD_BYTES = 0x1000          # enough for the headers of this exe (section table ends before 0x500)
FEATURE_BITS = {name: bit for name, bit, _ in exe_sites.FEATURES}
FEATURE_TEXT = {name: text for name, _, text in exe_sites.FEATURES}
FEATURE_ORDER = [name for name, _, _ in exe_sites.FEATURES]
ALL_BITS = 0
for _bit in FEATURE_BITS.values():
    ALL_BITS |= _bit


def _u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def _u64(b, o):
    return struct.unpack_from("<Q", b, o)[0]


class Header:
    """The parts of a 64 bit PE header the checks need."""

    def __init__(self, head):
        self.ok, self.why = False, "no image"
        if not head or len(head) < 0x400:
            return
        if head[:2] != b"MZ":
            self.why = "not a PE image"
            return
        nt = _u32(head, 0x3C)
        if nt < 0x40 or nt > 0x400 or head[nt:nt + 4] != b"PE\0\0" or _u16(head, nt + 24) != 0x20B:
            self.why = "not a 64 bit PE image"
            return
        self.stamp = _u32(head, nt + 8)
        self.nsec = _u16(head, nt + 6)
        opt_size = _u16(head, nt + 20)
        opt = nt + 24
        self.entry = _u32(head, opt + 16)
        self.image_base = _u64(head, opt + 24)
        self.size_of_image = _u32(head, opt + 56)
        self.size_of_headers = _u32(head, opt + 60)
        table = opt + opt_size
        self.sections = []
        if table + self.nsec * 40 > len(head):
            self.why = "section table outside the image"
            return
        for i in range(self.nsec):
            o = table + i * 40
            name = head[o:o + 8].rstrip(b"\0").decode("ascii", "replace")
            vsize, va, rawsize, rawptr = struct.unpack_from("<IIII", head, o + 8)
            self.sections.append((name, va, vsize, rawptr, rawsize))
        self.ok, self.why = True, ""

    def matches_build(self):
        """(True, "") when this is the game build the tables were made from. Mirrors BuildMatches in siteguard.h."""
        if not self.ok:
            return False, self.why
        if self.stamp != exe_sites.BUILD_STAMP:
            return False, "PE time stamp 0x%08x, expected 0x%08x" % (self.stamp, exe_sites.BUILD_STAMP)
        if self.entry != exe_sites.BUILD_ENTRY:
            return False, "entry point 0x%x, expected 0x%x" % (self.entry, exe_sites.BUILD_ENTRY)
        want = exe_sites.BUILD_SECTIONS
        if self.nsec < len(want):
            return False, "%d sections, expected at least %d" % (self.nsec, len(want))
        for i, (wname, wva, wvsize) in enumerate(want):
            name, va, vsize, _, _ = self.sections[i]
            if name != wname or va != wva or vsize != wvsize:
                return False, "section %d is %s at 0x%x size 0x%x, expected %s at 0x%x size 0x%x" % (i, name, va, vsize, wname, wva, wvsize)
        return True, ""


# what needs each address that is not a site, or is a class table (worked out again from the code before it is used)
ADDR_NEEDS = {"save.root.ptr": ("units", "camera", "aim", "save", "bonds", "pause", "freeze", "identity", "speed"), "subtitle.log.ptr": (),
              "units.vtable": ("units", "camera", "aim", "identity"), "pause.vtable": ("pause",)}
LIVE_FEATURES = ("units", "camera", "aim", "identity")       # confirmed in the running game (liveproof.py)
ADAPTED_NOTE = "AOT3.exe is a game version these mods were not made for, they found their places in it by themselves. A mod update may still come"


class Report:
    """What a check found. build: "ok" (the PE header is the known game build), "adapted" (another game version in which AOT3 Hook
    found the places again), "differs" (another build or not a game exe) or "unreadable" (the image could not be read, try again later)."""

    def __init__(self, build="unreadable", why="", source=None):
        self.build, self.why, self.source = build, why, source
        self.stock = False
        self.enabled = 0
        self.bad = []            # [(name, rva, why)]
        self.checked = 0
        self.sha256 = None
        self.label = None
        self.found = None        # the foundsites.Found of an adapted build
        self.proved = {}         # adapted build: {address name: rva} the code of the running game confirmed
        self.doubt = {}          # {address name: why it was not confirmed}
        self.live = None         # adapted build: the liveproof.UnitProof of this game process
        self.waiting = False     # another build, and the search of AOT3 Hook has left no result (yet)

    @property
    def retry(self):
        """True when it is worth looking again soon: the image was not readable, the search is not done, or it wrote a newer result."""
        return self.build == "unreadable" or self.waiting or bool(self.found and self.found.changed())

    def addr(self, name, known):
        """The rva of an address of the game: the known one, or on an adapted build the one that was found (None when it was not)."""
        if self.build != "adapted":
            return known
        if name == "subtitle.log.ptr" and not self.found.on("gs.subtitles"):
            return None
        return self.proved.get(name)

    def has(self, feature):
        """True when every site the feature needs matched (False for a name that is not a feature)."""
        bit = FEATURE_BITS.get(feature)
        return bool(bit) and bool(self.enabled & bit)

    @property
    def build_ok(self):
        return self.build in ("ok", "adapted")

    def why_off(self, feature):
        """Why a feature is off, in words: the build difference, or the names and differences of the sites that need it."""
        if self.build == "unreadable":
            return self.why or "the exe could not be read"
        if not self.build_ok:
            return self.why or "another game build"
        if self.found is not None and not self.found.on("gs." + feature):
            return self.found.features.get("gs." + feature, (False, ""))[1] or "not found in this game version"
        if self.live_off(feature):
            return self.live.why
        bit = FEATURE_BITS.get(feature, 0)
        doubt = [w for n, w in self.doubt.items() if feature in ADDR_NEEDS.get(n, ())]
        if doubt:
            return doubt[0]
        feats = {s[0]: s[1] for s in exe_sites.SITES}
        rows = ["%s: %s" % (n, w) for n, _, w in self.bad if feats.get(n, 0) & bit]
        return " and ".join(rows) or "no spot differs"

    def live_off(self, feature):
        """True when the running game contradicts what this feature reads (not while it is only waiting for a level)."""
        return self.live is not None and self.live.state == "off" and feature in LIVE_FEATURES

    def features_off(self):
        return [n for n in FEATURE_ORDER if not self.enabled & FEATURE_BITS[n] or self.live_off(n)]

    def as_dict(self):
        """The answer for /state and /health: {"build", "stock", "features_off", ...}."""
        out = {"build": self.build, "stock": self.stock, "source": self.source, "features_off": self.features_off(),
               "sites": exe_sites_count(), "sites_bad": [{"name": n, "rva": "0x%x" % r, "why": w} for n, r, w in self.bad]}
        if self.why:
            out["why"] = self.why
        if self.build == "adapted":
            out.update(functions_found=self.found.found, functions_known=self.found.known, note=ADAPTED_NOTE,
                       off_why={n: self.why_off(n) for n in self.features_off()})
            if self.addr("subtitle.log.ptr", None) is None:          # no feature of its own: the subtitles in /state
                out["off_why"]["subtitles"] = self.found.features.get("gs.subtitles", (False, ""))[1] or self.doubt.get("subtitle.log.ptr") or "not found in this game version"
            if self.live is not None:
                out["live_checks"] = self.live.as_dict()
        return out

    def summary(self):
        """One line for the log."""
        if self.stock:
            return "exe is the stock file (sha256 known), every feature on"
        if self.build == "unreadable":
            return "exe could not be read (%s), will try again" % self.why
        if self.build == "differs":
            return "exe is another game build (%s), memory reading off" % self.why
        n = exe_sites_count()
        if self.build == "adapted":
            return "%s (%s). %d of %d known functions found, off: %s" % (
                ADAPTED_NOTE, self.why, self.found.found, self.found.known, ", ".join(self.features_off()) or "nothing")
        if not self.bad:
            return "exe is patched by another mod, build ok, patch spot check: %d of %d sites match, every feature on" % (n - len(self.bad), n)
        return "exe is patched by another mod, build ok, patch spot check: %d of %d sites match, off: %s" % (
            n - len(self.bad), n, ", ".join(self.features_off()))


def exe_sites_count():
    return len(exe_sites.SITES)


def stock_report(sha=None, label=None):
    """The fast path: the whole file is the known stock file, so every feature is on and no signature is read."""
    r = Report("ok", "", "sha256")
    r.stock, r.enabled, r.sha256, r.label = True, ALL_BITS, sha, label
    return r


def _site_matches(read, ptr_base, size, site, left_out=()):
    """(True, "") or (False, why) for one site row of exe_sites.SITES. left_out: (offset, count) of code bytes that are not compared."""
    name, feats, rva, n, kind, hexbytes = site
    want = bytes.fromhex(hexbytes)
    if size and rva + n > size:
        return False, "rva 0x%x is outside the image" % rva
    got = read(rva, n)
    if not got or len(got) != n:
        return False, "the bytes at rva 0x%x could not be read" % rva
    if kind == "ptrs":
        for i in range(0, n, 8):
            found, expect = _u64(got, i), _u64(want, i)
            if found < ptr_base or found - ptr_base != expect:
                return False, "pointer %d is rva 0x%x, expected 0x%x" % (i // 8, found - ptr_base if found >= ptr_base else found, expect)
        return True, ""
    skip = {o + k for o, c in left_out for k in range(c)}
    for i in range(n):
        if got[i] != want[i] and i not in skip:
            return False, "byte %d is 0x%02x, expected 0x%02x" % (i, got[i], want[i])
    return True, ""


def scan(read, ptr_base, source):
    """Checks the build, then every site. read(rva, n) gives bytes of the image (None when it cannot), ptr_base is the base the
    pointers inside the image are relative to (the real base of the running process, or the preferred base for a file).
    enabled = every feature minus the features of each site that does not match (0 when the build differs)."""
    head = read(0, HEAD_BYTES)
    if not head or len(head) < 0x400:
        return Report("unreadable", "the PE header could not be read", source)
    hdr = Header(head)
    ok, why = hdr.matches_build()
    if not ok:
        return Report("differs", why, source)
    rep = Report("ok", "", source)
    rep.enabled = ALL_BITS
    for site in exe_sites.SITES:
        rep.checked += 1
        good, why = _site_matches(read, ptr_base, hdr.size_of_image, site)
        if not good:
            rep.bad.append((site[0], site[2], why))
            rep.enabled &= ~site[1]
    return rep


def check_found(read, ptr_base, found, why):
    """The Report for another game version, from the result of the search (a foundsites.Found) and the running game. A feature is on when the
    search proved it, every site of it matches (code: the bytes of the known build wherever they hold no address, a class table: the pointers
    the search saw) and the code of the game names every address of it where the result has it. The result alone switches nothing on."""
    rep = Report("adapted", why, "search")
    rep.found = found
    for name, bit in FEATURE_BITS.items():
        if found.on("gs." + name):
            rep.enabled |= bit
    for name, feats, _, n, kind, hexbytes in exe_sites.SITES:
        rep.checked += 1
        rva, size, fkind, raw = found.sites.get(name, (0, 0, "", b""))
        good, text = False, "not found in this game version"
        if rva and size == n and fkind == kind:
            left_out = found_proofs.SITE_OPERANDS.get(name, ()) if kind == "code" else ()
            good, text = _site_matches(read, ptr_base, 0, (name, feats, rva, n, kind, hexbytes if kind == "code" else raw.hex()), left_out)
        if not good:
            rep.bad.append((name, rva, text))
            rep.enabled &= ~feats
    for name, needs in ADDR_NEEDS.items():
        at, text = found.proved(read, name)
        if at and name in found.sites and found.sites[name][0] != at:
            at, text = None, "the result does not agree with itself where %s is" % name
        if at:
            rep.proved[name] = at
            continue
        rep.doubt[name] = text
        for f in needs:
            rep.enabled &= ~FEATURE_BITS[f]
    return rep


def check_other_build(read, ptr_base, exe_path, folder, why):
    """The Report for an exe whose header is not the known one: "adapted" when AOT3 Hook left a result for exactly this exe with anything
    of ours in it, else "differs" (waiting: there is no result yet, look again)."""
    found = foundsites.load(folder, read(0, HEAD_BYTES), exe_path, exe_sites.FIND_TABLE_ID) if exe_path else None
    if found is None:
        left = exe_path and foundsites.left_for(folder, read(0, HEAD_BYTES))
        rep = Report("differs", "%s, and %s" % (why, "the search result AOT3 Hook left could not be used, it is damaged or belongs to another copy of the game"
                                                if left else "AOT3 Hook has left no search result for it"), "memory")
        rep.waiting = True
        return rep
    rep = check_found(read, ptr_base, found, why)
    if rep.enabled:
        return rep
    off = Report("differs", "%s, and the search in it found nothing that can be used: %s" % (why, found.why or rep.why_off("units")), "search")
    off.found = found
    return off


# ---------------- sources ----------------
class ImageFile:
    """The image of an exe file on disk: read(rva, n) maps the rva through the section table (headers map to themselves)."""

    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.head = f.read(HEAD_BYTES)
        self.hdr = Header(self.head)

    def read(self, rva, n):
        if rva == 0 and n <= len(self.head):
            return self.head[:n]
        h = self.hdr
        if not h.ok:
            return None
        if rva + n <= h.size_of_headers:
            off = rva
        else:
            off = None
            for _, va, vsize, rawptr, rawsize in h.sections:
                if va <= rva and rva + n <= va + min(vsize, rawsize):
                    off = rawptr + rva - va
                    break
            if off is None:
                return None
        try:
            with open(self.path, "rb") as f:
                f.seek(off)
                data = f.read(n)
            return data if len(data) == n else None
        except OSError:
            return None


def check_file(path):
    """Scan an exe file on disk (the bytes the game was started from)."""
    try:
        img = ImageFile(path)
    except OSError as exc:
        return Report("unreadable", "the exe file could not be read (%s)" % type(exc).__name__, "file")
    if not img.hdr.ok:
        return Report("differs" if img.head else "unreadable", img.hdr.why, "file")
    return scan(img.read, img.hdr.image_base, "file")


def check_memory(read_at, base):
    """Scan the exe as it sits in a running process. read_at(address, n) reads the process, base is the exe's load address."""
    return scan(lambda rva, n: read_at(base + rva, n), base, "memory")
