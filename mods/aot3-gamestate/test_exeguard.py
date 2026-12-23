"""Tests for the patch spot check of AOT3 Game State (exeguard.py, the generated exe_sites.py), with no game running.

A game exe patched by another mod (Infinite ODM Gas, the ultrawide patch) keeps Game State's memory reading as long as the few
places it depends on are unchanged, and a changed place switches off only the features that need it.

1. exe_sites.py equals what prototype\\re\\make_sites.py makes from the stock exe (when fullgame\\AOT3.exe is there).
2. A COPY of fullgame\\AOT3.exe in a temp folder, patched in place and put back after each case:
   - the stock copy matches everywhere,
   - bytes changed far from every site (what Infinite ODM Gas does to the gas code) and a stale file checksum are accepted,
   - bytes changed inside one site (every site in turn) switch off only the features of that site,
   - another PE time stamp, entry point or section layout (a game update) switches everything off, an extra section is allowed,
   - the same check through a fake process memory (the image placed at another base, vtable pointers relocated) agrees.
3. Game State around it (fakes for the process): the stock file is the fast path and reads no memory, the build gate and the
   pause gates follow the report, the save reader follows the "save" and "bonds" features, /state and /health carry "exe".

Nothing here starts the game or touches E:\\SteamLibrary, the saves or %LOCALAPPDATA%.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
import json
import shutil
import struct
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
FULL_EXE = os.path.join(ROOT, "fullgame", "AOT3.exe")
sys.path.insert(0, HERE)
import aot3_gamestate as ag  # noqa: E402  (also puts the helpers folder on sys.path)
import exe_sites  # noqa: E402
import exeguard as eg  # noqa: E402
import found_proofs  # noqa: E402
import foundsites as fs  # noqa: E402
import savestate as ss  # noqa: E402

_TEST_LOG_DIR = tempfile.mkdtemp(prefix="aot3-gs-exe-test-logs-")
ag.LOG = os.path.join(_TEST_LOG_DIR, "gamestate.log")

have_exe = unittest.skipUnless(os.path.exists(FULL_EXE), "fullgame\\AOT3.exe is not in this install")
BIT = eg.FEATURE_BITS
SITES = {s[0]: s for s in exe_sites.SITES}
FAR_RVAS = (0x200000, 0x1234567, 0x2000000, 0x34f0000)     # code of the gas, the camera and the like, far from every site


def sites_features(name):
    return SITES[name][1]


def far_from_sites(rva, n=8):
    return all(rva + n <= s[2] - 64 or rva >= s[2] + s[3] + 64 for s in exe_sites.SITES)


class TableTests(unittest.TestCase):

    def test_what_game_state_reads_is_covered(self):
        # the unit pool vtable, the code that uses the save root, the bond table and the pause and freeze spots
        self.assertEqual(SITES["units.vtable"][2], 0x3CBEA98)
        self.assertEqual(SITES["units.vtable"][2], ag.aot_mem.FULL_UNIT_VT_RVA)
        self.assertTrue(sites_features("units.vtable") & BIT["units"] and sites_features("units.vtable") & BIT["camera"]
                        and sites_features("units.vtable") & BIT["aim"])
        self.assertTrue(sites_features("save.root") & BIT["save"] and sites_features("save.root") & BIT["bonds"])
        self.assertEqual(sites_features("bonds.level.entry"), BIT["bonds"])
        self.assertEqual(sites_features("freeze.getdt"), BIT["freeze"])
        self.assertEqual(sites_features("pause.setworld"), BIT["pause"])
        # the names from the game: the actor by slot function (rva 0x3403610, found in the talk code) plus the pool and the save root accessor
        self.assertEqual(SITES["identity.actor"][2], 0x3403610)
        self.assertEqual(sites_features("identity.actor"), BIT["identity"])
        self.assertTrue(sites_features("units.vtable") & BIT["identity"] and sites_features("save.root") & BIT["identity"])
        self.assertEqual(SITES["identity.actor"][3], 96)
        self.assertEqual(bytes.fromhex(SITES["identity.actor"][5])[:3], bytes.fromhex("488b05"))   # mov rax, [rip+disp]: the save root global

    def test_the_build_matches_the_hooks_and_plugins(self):
        # the same game build as the C++ tables (aot3_sites.h), one source: make_sites.py
        header = os.path.join(ROOT, "mods", "aot3-ai-plugin", "src", "aot3_sites.h")
        if not os.path.exists(header):
            self.skipTest("the AI plugin source is not in this install")
        with open(header, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("{ 0x%08x, 0x%x, %d, kBuildSections }" % (exe_sites.BUILD_STAMP, exe_sites.BUILD_ENTRY, len(exe_sites.BUILD_SECTIONS)), text)
        for name, va, vsize in exe_sites.BUILD_SECTIONS:
            self.assertIn('{ "%s", 0x%x, 0x%x }' % (name, va, vsize), text)
        for name in ("freeze.getdt", "freeze.latch"):
            rva = SITES[name][2]
            self.assertIn('"%s", 0x' % name, text)
            self.assertIn("rva 0x%x" % rva, text)


@aot3_testguard.here
@have_exe
class GeneratedTableTests(unittest.TestCase):
    def test_exe_sites_is_what_make_sites_makes_from_the_stock_exe(self):
        sys.path.insert(0, os.path.join(ROOT, "prototype", "re"))
        import make_sites
        text = make_sites.gamestate_module(make_sites.Exe(FULL_EXE))
        with open(os.path.join(HERE, "exe_sites.py"), encoding="utf-8", newline="") as f:
            have = f.read()
        self.assertEqual(have.replace("\r\n", "\n"), text)


@aot3_testguard.here
@have_exe
class CopyOfTheGameExeTests(unittest.TestCase):
    """One scratch copy of fullgame\\AOT3.exe, patched in place for a case and put back afterwards."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="aot3 gs exe ")
        cls.copy = os.path.join(cls.tmp, "AOT3.exe")
        shutil.copyfile(FULL_EXE, cls.copy)
        img = eg.ImageFile(cls.copy)
        cls.hdr = img.hdr
        cls.head = img.head
        cls.nt = struct.unpack_from("<I", cls.head, 0x3C)[0]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ---- helpers ----
    def offset(self, rva):
        for _, va, vsize, rawptr, rawsize in self.hdr.sections:
            if va <= rva < va + min(vsize, rawsize):
                return rawptr + rva - va
        raise ValueError(hex(rva))

    def poke_at(self, offset, data):
        with open(self.copy, "r+b") as f:
            f.seek(offset)
            old = f.read(len(data))
            f.seek(offset)
            f.write(data)
        return old

    def poke(self, rva, data):
        return self.poke_at(self.offset(rva), data)

    def with_patch(self, patches, check=None):
        """patches: [(rva, bytes)] or [("file", offset, bytes)]. Runs check (default: scan the file) and puts everything back."""
        olds = []
        for p in patches:
            if p[0] == "file":
                olds.append(("file", p[1], self.poke_at(p[1], p[2])))
            else:
                olds.append((p[0], self.poke(p[0], p[1])))
        try:
            return (check or (lambda: eg.check_file(self.copy)))()
        finally:
            for p in reversed(olds):
                if p[0] == "file":
                    self.poke_at(p[1], p[2])
                else:
                    self.poke(p[0], p[1])

    # ---- tests ----
    def test_the_stock_copy_matches_everywhere(self):
        r = eg.check_file(self.copy)
        self.assertEqual((r.build, r.bad, r.enabled), ("ok", [], eg.ALL_BITS))
        self.assertFalse(r.stock)             # the signature path, not the hash fast path
        self.assertEqual(r.features_off(), [])
        self.assertEqual(r.checked, len(exe_sites.SITES))

    def test_bytes_changed_far_from_every_site_are_accepted_like_infinite_gas(self):
        for rva in FAR_RVAS:
            self.assertTrue(far_from_sites(rva, 16), hex(rva))
        r = self.with_patch([(rva, b"\x90" * 8) for rva in FAR_RVAS])
        self.assertEqual((r.build, r.bad, r.enabled), ("ok", [], eg.ALL_BITS))
        self.assertEqual(r.as_dict()["features_off"], [])

    def test_a_changed_byte_in_every_site_switches_off_only_its_features(self):
        for name, feats, rva, n, kind, hexbytes in exe_sites.SITES:
            # first, middle and last byte of a code site, the first and last pointer of a vtable
            for where in ((0, n // 2, n - 1) if kind == "code" else (0, 8 * (n // 8 - 1))):
                first = self.poke(rva + where, b"\x00")
                self.poke(rva + where, first)
                bad = b"\xff" if first == b"\x00" else b"\x00"
                r = self.with_patch([(rva + where, bad)])
                self.assertEqual(r.build, "ok", name)
                self.assertEqual([b[0] for b in r.bad], [name], "%s byte %d" % (name, where))
                self.assertEqual(r.enabled, eg.ALL_BITS & ~feats, name)
                self.assertEqual(set(r.features_off()), {f for f in BIT if BIT[f] & feats}, name)
                self.assertTrue(r.bad[0][2], name)
                self.assertEqual(r.bad[0][1], rva)

    def test_another_game_build_switches_everything_off(self):
        for what, at, data in (("time stamp", self.nt + 8, struct.pack("<I", exe_sites.BUILD_STAMP + 86400)),
                               ("entry point", self.nt + 24 + 16, struct.pack("<I", exe_sites.BUILD_ENTRY + 0x40)),
                               ("section", self.nt + 24 + struct.unpack_from("<H", self.head, self.nt + 20)[0] + 12,
                                struct.pack("<I", 0x2000))):
            r = self.with_patch([("file", at, data)])
            self.assertEqual((r.build, r.enabled), ("differs", 0), what)
            self.assertEqual(r.features_off(), eg.FEATURE_ORDER, what)
            self.assertTrue(r.why, what)
            self.assertEqual(r.bad, [], "no site is looked at when the build differs")
        r = self.with_patch([("file", self.nt + 8, struct.pack("<I", exe_sites.BUILD_STAMP + 1))])
        self.assertIn("time stamp", r.why)

    def test_the_memory_path_agrees_with_the_file_path_at_another_base(self):
        base = 0x7FF600000000
        ptr_sites = [(s[2], s[3]) for s in exe_sites.SITES if s[4] == "ptrs"]
        delta = base - self.hdr.image_base
        img = eg.ImageFile(self.copy)

        def read_at(addr, n):
            rva = addr - base
            data = img.read(rva, n)
            if data is None:
                return None
            if any(rva == r and n == ln for r, ln in ptr_sites):        # a loaded image holds relocated pointers
                data = b"".join(struct.pack("<Q", struct.unpack_from("<Q", data, i)[0] + delta) for i in range(0, n, 8))
            return data
        r = eg.check_memory(read_at, base)
        self.assertEqual((r.build, r.bad, r.enabled, r.source), ("ok", [], eg.ALL_BITS, "memory"))
        # one pointer that does not follow the base: the unit pool is off
        r2 = eg.check_memory(lambda a, n: (read_at(a, n) if a - base != SITES["units.vtable"][2] else img.read(a - base, n)), base)
        self.assertEqual(r2.features_off(), ["units", "camera", "aim", "identity"])
        # the process cannot be read
        r3 = eg.check_memory(lambda a, n: None, base)
        self.assertEqual((r3.build, r3.enabled), ("unreadable", 0))
        r4 = eg.check_memory(lambda a, n: (read_at(a, n) if a - base < 0x1000 else None), base)    # header yes, sites no
        self.assertEqual(r4.build, "ok")
        self.assertEqual(r4.enabled, 0)
        self.assertEqual(len(r4.bad), len(exe_sites.SITES))


class ReportTests(unittest.TestCase):
    def test_stock_fast_path_report(self):
        r = eg.stock_report("ab" * 32, "full game")
        d = r.as_dict()
        self.assertEqual((d["build"], d["stock"], d["features_off"], d["sites_bad"]), ("ok", True, [], []))
        self.assertTrue(all(r.has(f) for f in BIT))
        self.assertIn("stock", r.summary())

    def test_summary_names_what_is_off(self):
        r = eg.Report("ok", "", "memory")
        r.enabled = eg.ALL_BITS & ~BIT["bonds"]
        r.bad = [("bonds.level.slot", 0x329a240, "byte 3 is 0x00, expected 0x9c")]
        self.assertIn("off: bonds", r.summary())
        self.assertIn("bonds.level.slot", r.why_off("bonds"))
        self.assertEqual(r.why_off("save"), "no spot differs")
        d = r.as_dict()
        self.assertEqual(d["sites_bad"][0], {"name": "bonds.level.slot", "rva": "0x329a240", "why": "byte 3 is 0x00, expected 0x9c"})
        self.assertEqual(d["features_off"], ["bonds"])
        json.dumps(d)
        self.assertIn("another game build", eg.Report("differs", "PE time stamp 0x1", "file").summary())
        self.assertIn("could not be read", eg.Report("unreadable", "x", "file").summary())


# ---------------- Game State around it ----------------
class FakeProcess:
    """The memory of a game process: an exe file image at a base, plus a tiny save root."""

    def __init__(self, path, base=0x7FF600000000):
        self.path, self.base = path, base
        self.reads = 0

    def read(self, h, addr, size):
        self.reads += 1
        rva = addr - self.base
        img = eg.ImageFile(self.path)       # a new look at the file each time: a patch made between two reads is seen
        data = img.read(rva, size)
        if data is not None and any(rva == s[2] and size == s[3] for s in exe_sites.SITES if s[4] == "ptrs"):
            delta = self.base - img.hdr.image_base
            data = b"".join(struct.pack("<Q", struct.unpack_from("<Q", data, i)[0] + delta) for i in range(0, size, 8))
        return data


STOCK_SHA = next(iter(ag.SUPPORTED_EXE))

# Another game version: 1.02, where everything was until 22 Dec 2026. The search itself is AOT3 Hook's (mods\\aot3-hook\\test_sitefind.py),
# here its result file is written by hand from the known addresses.
OLD_EXE = os.path.join(ROOT, "fullgame", "AOT3-1.02-7025ed92.exe")
OLD_AT = {"units.vtable": 0x3cbeb18, "save.root": 0x33cae10, "bonds.level.entry": 0x329a880, "bonds.level.slot": 0x329a8c0, "pause.setworld": 0x336a900,
          "pause.enter": 0x34f31d0, "pause.vtable": 0x3c9f500, "identity.actor": 0x3403480, "freeze.getdt": 0x3407fb0, "freeze.latch": 0x3371d50}
OLD_ROOT, OLD_LOG = 0x3F675D8, 0x3F9AF18
OLD_PROOFS = {}


def old_proofs(img):
    """{address name: {rva of a function in the known build: its rva in 1.02}}, found the slow way: by size and hash in the function table."""
    if OLD_PROOFS:
        return OLD_PROOFS
    rva, size = next((va, vsize) for name, va, vsize, _, _ in img.hdr.sections if name == ".pdata")
    with open(img.path, "rb") as f:
        whole = f.read()
    where = lambda r: next(ptr + r - va for _, va, vsize, ptr, _ in img.hdr.sections if va <= r < va + vsize)
    want = {}
    for name, rows in found_proofs.PROOFS.items():
        for old, row in rows.items():
            want.setdefault(row[0], []).append((name, old, row))
    begins = [struct.unpack_from("<II", whole, where(rva) + i) for i in range(0, size // 12 * 12, 12)]
    ends = {b: e for b, e in begins}
    for b, _ in begins:
        e, n = b, 0
        while e in ends and n < 12:              # a function may have several pieces
            e, n = ends[e], n + 1
            for name, old, (fsize, known, left, _, _, _) in want.get(e - b, ()):
                code = bytearray(whole[where(b):where(b) + fsize])
                if code[:1] == b"\x00":
                    continue
                for o, k in left:
                    code[o:o + k] = bytes(k)
                if fs.fnv(code) == known:
                    OLD_PROOFS.setdefault(name, {})[old] = b
    return OLD_PROOFS


def result_text(img, line, off=(), at=None, table=None, found=219, root=OLD_ROOT, proofs=True):
    """A result file as AOT3 Hook writes it. off: {feature: reason}."""
    rows = ["AOT3 found sites 1", "table %016x" % (exe_sites.FIND_TABLE_ID if table is None else table), line,
            "result found=%d units=219 conflicts=0 disorder=0 move=1 on=%d features=%d functions=5" % (found, 9 - len(off), 9)]
    for n in list(BIT) + ["subtitles"]:
        rows.append("feature gs.%s off %s" % (n, off[n]) if n in off else "feature gs.%s on " % n)
    where = {"save.root.ptr": root, "subtitle.log.ptr": OLD_LOG, "units.vtable": (at or OLD_AT)["units.vtable"], "pause.vtable": (at or OLD_AT)["pause.vtable"]}
    for name, rva in where.items():
        rows.append("addr %s 0x%x votes=9" % (name, rva))
        rows += ["proof %s 0x%x 0x%x" % (name, a, b) for a, b in old_proofs(img)[name].items() if proofs]
    for name, _, _, n, kind, _ in exe_sites.SITES:
        rva = (at or OLD_AT)[name]
        raw = img.read(rva, n) if rva else b""
        if kind == "ptrs" and rva:
            raw = b"".join(struct.pack("<Q", v[0] - img.hdr.image_base) for v in struct.iter_unpack("<Q", raw))
        rows.append("site %s 0x%x %d %s %s" % (name, rva, n, kind, raw.hex()))
    body = ("\n".join(rows) + "\n").encode("ascii")
    return body + b"end %016x\n" % fs.fnv(body)


@aot3_testguard.here
@unittest.skipUnless(os.path.exists(FULL_EXE) and os.path.exists(OLD_EXE), "the two game exes are not in fullgame")
class AnotherGameVersionTests(unittest.TestCase):
    BASE = 0x7FF600000000

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aot3 gs adapt ")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.img = eg.ImageFile(OLD_EXE)
        self.pokes = {}
        self.status = os.path.join(self.tmp, "gamestate-exe.json")
        self.logged = []
        for target, name, value in ((ag.ms, "read", self.read), (ag.aot_mem, "_exe_base", lambda h: self.BASE), (ag.aot_mem, "is_full_game", lambda h: True),
                                    (ag, "exe_path", lambda pid: OLD_EXE), (ag, "process_key", lambda pid: "1:2"), (ag, "EXE_STATUS_FILE", self.status),
                                    (ag, "DATA", self.tmp), (ag, "log", self.logged.append), (ag, "exe_build", lambda pid: ("7" * 64, None))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

        def back():
            ag.exe_state.update(rep=None)
            ag.S.pop("exe", None)
            ag.S.pop("build", None)
            ag.use_addrs(eg.stock_report())
        self.addCleanup(back)
        ag.proc.update(h=None, pid=None)

    def read(self, h, addr, size):
        data = self.img.read(addr - self.BASE, size)
        if data and addr - self.BASE in (OLD_AT["units.vtable"], OLD_AT["pause.vtable"]):
            data = b"".join(struct.pack("<Q", v[0] - self.img.hdr.image_base + self.BASE) for v in struct.iter_unpack("<Q", data))
        for rva, b in self.pokes.items():
            i = rva + self.BASE - addr
            if data and 0 <= i < size:
                data = data[:i] + b + data[i + len(b):]
        return data

    def leave(self, **kw):
        """AOT3 Hook leaves its result."""
        stamp, line = fs.identity(self.img.head, OLD_EXE)
        path = os.path.join(self.tmp, "found-sites-%08x-%016x.txt" % (stamp, exe_sites.FIND_TABLE_ID))
        with open(path, "wb") as f:
            f.write(result_text(self.img, line, **kw))
        return path

    def test_everything_is_read_at_the_found_places(self):
        self.leave()
        mem_ok, saver, rep = ag.start_game("h", 4242)
        self.assertTrue(mem_ok and rep.build_ok and saver.bonds and not rep.stock)
        self.assertEqual((rep.build, rep.features_off(), rep.bad, rep.retry), ("adapted", [], [], False))
        self.assertEqual((ag.aot_mem.FULL_UNIT_VT_RVA, ss.ROOT_PTR_RVA, ag.memstate.ROOT_PTR_RVA, ag.identity.ROOT_RVA, ag.memstate.SUBLOG_RVA),
                         (OLD_AT["units.vtable"], OLD_ROOT, OLD_ROOT, OLD_ROOT, OLD_LOG))
        self.assertIsNotNone(ag.game_ids["reader"])
        exe = ag.S["exe"]
        self.assertEqual((exe["build"], exe["stock"], exe["features_off"], exe["functions_found"], exe["functions_known"]), ("adapted", False, [], 219, 219))
        self.assertIn("A mod update may still come", exe["note"])
        self.assertEqual(exe["off_why"], {})
        self.assertEqual(ag.S["build"]["label"], ag.ADAPTED_LABEL)
        with open(self.status, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["build"], "adapted")
        self.assertTrue(any("found their places in it by themselves" in x for x in self.logged))
        # the save root is really read there
        reads = []
        with mock.patch.object(ag.ms, "read", lambda h, a, n: reads.append(a)):
            saver.read_state(now=1e9)
        self.assertEqual(reads, [self.BASE + OLD_ROOT])
        # the next game process is the known build again: the fixed numbers are back
        with mock.patch.object(ag, "exe_build", lambda pid: (STOCK_SHA, "x")):
            ag.start_game("h", 4243)
        self.assertEqual((ag.aot_mem.FULL_UNIT_VT_RVA, ss.ROOT_PTR_RVA, ag.memstate.SUBLOG_RVA), ag.KNOWN_ADDRS[:2] + ag.KNOWN_ADDRS[4:])

    def test_without_a_result_everything_is_off_and_it_looks_again_quietly(self):
        mem_ok, saver, rep = ag.start_game("h", 4242)
        self.assertEqual((mem_ok, saver, rep.build, rep.enabled, rep.retry), (False, None, "differs", 0, True))
        self.assertIn("AOT3 Hook has left no search result", ag.S["exe"]["why"])
        n = len(self.logged)
        ag.start_game("h", 4242, first=False)
        self.assertEqual(len(self.logged), n)
        self.leave()                                                # the hook is done
        mem_ok, _, rep = ag.start_game("h", 4242, first=False)
        self.assertTrue(mem_ok and rep.build == "adapted")
        self.assertGreater(len(self.logged), n)

    def test_what_the_search_did_not_prove_stays_off_with_its_reason(self):
        self.leave(off={"bonds": "the game function bonds.level.slot is changed or gone", "subtitles": "the code does not agree where it is"},
                   at=dict(OLD_AT, **{"bonds.level.slot": 0, "bonds.level.entry": 0}))
        mem_ok, saver, rep = ag.start_game("h", 4242)
        self.assertTrue(mem_ok and not saver.bonds)
        self.assertEqual(rep.features_off(), ["bonds"])
        self.assertIn("bonds.level.slot is changed", ag.S["exe"]["off_why"]["bonds"])
        self.assertIn("does not agree", ag.S["exe"]["off_why"]["subtitles"])
        self.assertTrue(any(x.startswith("bonds is off in this game version: the game function") for x in self.logged))
        self.assertIsNone(ag.memstate.SUBLOG_RVA)
        log = ag.memstate.SubtitleLog(lambda a, n: self.fail("nothing is read"), self.BASE)
        self.assertIsNone(log.poll())

    def test_the_bytes_in_the_game_are_compared_before_a_place_is_used(self):
        self.leave()
        self.pokes[OLD_AT["save.root"] + 30] = b"\xee"               # another mod changed the place after the search
        mem_ok, saver, rep = ag.start_game("h", 4242)
        self.assertEqual((mem_ok, saver, rep.features_off()), (True, None, ["save", "bonds", "identity"]))
        self.assertIn("byte 30 is 0xee", rep.why_off("save"))

    def test_a_result_that_points_somewhere_else_is_refused(self):
        self.leave(at=dict(OLD_AT, **{"save.root": 0x2000000}))       # whole and for this exe, but the code there is not the known code
        _, saver, rep = ag.start_game("h", 4242)
        self.assertIsNone(saver)
        self.assertIn("expected 0x", rep.why_off("save"))
        off = ["units", "camera", "aim", "save", "bonds", "pause", "freeze", "identity"]
        self.leave(root=0)
        _, saver, rep = ag.start_game("h", 4242)
        self.assertIsNone(saver)
        self.assertEqual((rep.build, rep.features_off()), ("differs", off))

    def test_an_address_is_used_only_when_the_code_of_the_game_names_it(self):
        everything = ["units", "camera", "aim", "save", "bonds", "pause", "freeze", "identity"]
        # the result is whole and for this exe and table, only the save root is 8 bytes further: nothing else would notice
        self.leave(root=OLD_ROOT + 8)
        mem_ok, saver, rep = ag.start_game("h", 4242)
        self.assertEqual((mem_ok, saver, rep.features_off()), (False, None, everything))
        self.assertIn("the code of the game does not say that save.root.ptr is where", rep.why)
        # the class table somewhere else: a table with other functions, and the result agrees with itself
        self.leave(at=dict(OLD_AT, **{"units.vtable": OLD_AT["pause.vtable"]}))
        mem_ok, saver, rep = ag.start_game("h", 4242)
        self.assertEqual((mem_ok, rep.features_off()), (False, ["units", "camera", "aim", "identity"]))
        self.assertIsNotNone(saver)
        self.assertIn("units.vtable", rep.why_off("units"))
        # a result of a mod version that names no functions
        self.leave(proofs=False)
        rep = ag.start_game("h", 4242)[2]
        self.assertEqual((rep.build, rep.features_off()), ("differs", everything))
        self.assertIn("only 0 of the 2 functions needed", rep.why)
        # another mod changed some of the functions that name the save root: two are left, then one
        self.leave()
        rows = list(old_proofs(self.img)["save.root.ptr"].values())
        for at in rows[:-2]:
            self.pokes[at] = b"\xe9"
        self.assertEqual(ag.start_game("h", 4242)[2].features_off(), [])
        self.pokes[rows[-2]] = b"\xe9"
        self.assertEqual(ag.start_game("h", 4242)[2].build, "differs")

    def test_results_for_another_exe_or_table_and_broken_ones_do_not_count(self):
        path = self.leave()
        with open(path, "rb") as f:
            good = f.read()
        stamp, line = fs.identity(self.img.head, OLD_EXE)
        other = result_text(self.img, line.replace("size=6", "size=7"))
        for bad in (b"", good[:-1], good[:200], good.replace(b"0x33cae10", b"0x33cae11"), other, result_text(self.img, line, table=5), b"x" * 70000):
            with open(path, "wb") as f:
                f.write(bad)
            self.assertEqual(ag.start_game("h", 4242)[2].build, "differs")

    def test_a_better_result_that_comes_later_is_picked_up(self):
        path = self.leave(off={"identity": "not proven"})
        rep = ag.start_game("h", 4242)[2]
        self.assertFalse(rep.retry)
        self.leave()
        os.utime(path, ns=(1, 1))
        self.assertTrue(rep.retry)
        self.assertEqual(ag.start_game("h", 4242, first=False)[2].features_off(), [])


@aot3_testguard.here
@have_exe
class GameStateIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="aot3 gs exe it ")
        cls.copy = os.path.join(cls.tmp, "AOT3.exe")
        shutil.copyfile(FULL_EXE, cls.copy)
        cls.hdr = eg.ImageFile(cls.copy).hdr

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.proc = FakeProcess(self.copy)
        self.status = os.path.join(self.tmp, "gamestate-exe.json")
        if os.path.exists(self.status):
            os.remove(self.status)
        patches = [mock.patch.object(ag.ms, "read", self.proc.read),
                   mock.patch.object(ag.aot_mem, "_exe_base", lambda h: self.proc.base),
                   mock.patch.object(ag.aot_mem, "is_full_game", lambda h: True),
                   mock.patch.object(ag, "exe_path", lambda pid: self.copy),
                   mock.patch.object(ag, "process_key", lambda pid: "1:2"),
                   mock.patch.object(ag, "EXE_STATUS_FILE", self.status)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: (ag.exe_state.update(rep=None), ag.S.pop("exe", None), ag.S.pop("build", None)))
        ag.proc.update(h=None, pid=None)

    def offset(self, rva):
        for _, va, vsize, rawptr, rawsize in self.hdr.sections:
            if va <= rva < va + min(vsize, rawsize):
                return rawptr + rva - va

    def poke(self, rva, data):
        with open(self.copy, "r+b") as f:
            f.seek(self.offset(rva))
            old = f.read(len(data))
            f.seek(self.offset(rva))
            f.write(data)
        # the fake process reads the file through ImageFile (no cache), so the change is seen at once
        return old

    def start(self, sha):
        with mock.patch.object(ag, "exe_build", lambda pid: (sha, ag.SUPPORTED_EXE.get(sha))):
            return ag.start_game("h", 4242)

    def test_the_stock_file_is_the_fast_path_and_reads_no_process_memory(self):
        mem_ok, saver, rep = self.start(STOCK_SHA)
        self.assertEqual(self.proc.reads, 0)
        self.assertTrue(mem_ok and rep.stock and rep.build_ok and rep.features_off() == [])
        self.assertIsInstance(saver, ss.SaveRoot)
        self.assertTrue(saver.bonds)
        self.assertEqual((ag.S["exe"]["build"], ag.S["exe"]["stock"], ag.S["exe"]["features_off"]), ("ok", True, []))
        self.assertTrue(ag.S["build"]["supported"] and ag.S["build"]["stock"] and ag.S["build"]["label"])
        self.assertEqual(ag.proc["pid"], 4242)

    def test_another_game_build_turns_everything_off(self):
        stamp_at = struct.unpack_from("<I", eg.ImageFile(self.copy).head, 0x3C)[0] + 8
        with open(self.copy, "r+b") as f:
            f.seek(stamp_at)
            old = f.read(4)
            f.seek(stamp_at)
            f.write(struct.pack("<I", exe_sites.BUILD_STAMP + 5))
        try:
            mem_ok, saver, rep = self.start("e" * 64)
        finally:
            with open(self.copy, "r+b") as f:
                f.seek(stamp_at)
                f.write(old)
        self.assertFalse(mem_ok)
        self.assertIsNone(saver)
        self.assertEqual(rep.build, "differs")
        self.assertEqual(ag.S["exe"]["features_off"], eg.FEATURE_ORDER)
        self.assertIn("time stamp", ag.S["exe"]["why"])
        self.assertIsNone(ag.proc["h"])

    def test_an_unreadable_image_is_tried_again_and_not_written_to_the_status_file(self):
        with mock.patch.object(ag.ms, "read", lambda h, a, n: None), mock.patch.object(ag, "exe_path", lambda pid: None):
            mem_ok, saver, rep = self.start("e" * 64)
        self.assertEqual((mem_ok, rep.build), (False, "unreadable"))
        self.assertFalse(os.path.exists(self.status))
        # memory cannot be read but the file on disk can: the file decides
        with mock.patch.object(ag.ms, "read", lambda h, a, n: None):
            mem_ok, saver, rep = self.start("e" * 64)
        self.assertTrue(mem_ok)
        self.assertEqual(rep.source, "file")

    def test_pause_and_freeze_gates_follow_the_report(self):
        def report(off_site=None):
            r = eg.Report("ok", "", "memory")
            r.enabled = eg.ALL_BITS
            if off_site:
                r.enabled &= ~SITES[off_site][1]
                r.bad = [(off_site, SITES[off_site][2], "byte 1 is 0x00, expected 0x48")]
            return r
        hook = mock.patch.object(ag.hook_input, "hook_loaded", lambda: True)
        pid = mock.patch.object(ag, "game_pid", lambda: 77)
        with hook, pid:
            ag.exe_state["rep"] = report()
            self.assertEqual(ag.talk_ready(), (True, ""))
            self.assertEqual(ag.talk_freeze_ok(), (True, ""))
            self.assertEqual(ag.talk_menu_ok(), (True, ""))
            ag.exe_state["rep"] = report("freeze.latch")             # only the freeze is off: the menu is still allowed
            self.assertEqual(ag.talk_ready(), (True, ""))
            ok, why = ag.talk_freeze_ok()
            self.assertFalse(ok)
            self.assertIn("freeze.latch", why)
            self.assertEqual(ag.talk_menu_ok(), (True, ""))
            ag.exe_state["rep"] = report("pause.enter")              # only the menu is off: the freeze is still allowed
            self.assertEqual(ag.talk_ready(), (True, ""))
            self.assertEqual(ag.talk_freeze_ok(), (True, ""))
            ok, why = ag.talk_menu_ok()
            self.assertFalse(ok)
            self.assertIn("pause.enter", why)
            both = report("pause.enter")
            both.enabled &= ~BIT["freeze"]
            both.bad.append(("freeze.getdt", SITES["freeze.getdt"][2], "byte 2"))
            ag.exe_state["rep"] = both
            ok, why = ag.talk_ready()
            self.assertFalse(ok)
            self.assertIn("pause.enter", why)
            self.assertNotIn("unknown game build", why)
            other = eg.Report("differs", "PE time stamp 0x1, expected 0x2", "memory")
            ag.exe_state["rep"] = other
            ok, why = ag.talk_ready()
            self.assertFalse(ok)
            self.assertIn("unknown game build", why)
            self.assertIn("PE time stamp", why)
            ag.exe_state["rep"] = None
            self.assertFalse(ag.talk_ready()[0])
        self.assertEqual(ag.exe_allows("units"), False)

    def test_state_and_health_carry_the_exe_answer(self):
        r = eg.Report("ok", "", "memory")
        r.enabled = eg.ALL_BITS & ~BIT["bonds"]
        r.bad = [("bonds.level.entry", 0x329a200, "byte 2 is 0x00, expected 0x83")]
        with ag.lock:
            ag.S["exe"] = r.as_dict()
        snap = ag.snapshot()
        self.assertEqual(snap["exe"]["build"], "ok")
        self.assertFalse(snap["exe"]["stock"])
        self.assertEqual(snap["exe"]["features_off"], ["bonds"])
        self.assertEqual(snap["exe"]["sites_bad"][0]["name"], "bonds.level.entry")
        json.dumps(snap["exe"])
        # with no game the answer is None
        with ag.lock:
            ag.S.pop("exe", None)
        self.assertIsNone(ag.snapshot()["exe"])


class LegacyGateTests(unittest.TestCase):
    def test_the_old_sha_call_still_works_for_the_stock_file_only(self):
        with mock.patch.object(ag.aot_mem, "_exe_base", lambda h: 0x1000):
            self.assertIsInstance(ag.make_save_reader(object(), STOCK_SHA, True), ss.SaveRoot)
            self.assertIsNone(ag.make_save_reader(object(), "0" * 64, True))
            self.assertIsNone(ag.make_save_reader(object(), eg.stock_report(STOCK_SHA), False))
            r = eg.stock_report(STOCK_SHA)
            self.assertIsInstance(ag.make_save_reader(object(), r, True), ss.SaveRoot)
            r.enabled &= ~BIT["save"]
            self.assertIsNone(ag.make_save_reader(object(), r, True))

    def test_support_still_finds_the_stock_hash_in_the_source(self):
        # AOT3 Support reads SUPPORTED_EXE from aot3_gamestate.py without importing it (ast.literal_eval): keep it a plain dict
        import ast
        with open(os.path.join(HERE, "aot3_gamestate.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        found = [n for n in tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "SUPPORTED_EXE" for t in n.targets)]
        self.assertEqual(len(found), 1)
        self.assertEqual(set(ast.literal_eval(found[0].value)), set(ag.SUPPORTED_EXE))

    def test_the_module_cannot_write_to_the_game(self):
        with open(os.path.join(HERE, "exeguard.py"), encoding="utf-8") as f:
            src = f.read()
        for bad in ("WriteProcessMemory", "VirtualProtect", "VirtualAlloc", "CreateRemoteThread", "ctypes", "subprocess"):
            self.assertNotIn(bad, src)
