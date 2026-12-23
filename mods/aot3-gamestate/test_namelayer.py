"""Tests for namelayer.py: the names a file mod puts in the game's first name table reach Game State (15 Dec 2026).
No game, no screen, no network. The archives are tiny fake ones written to a temp folder with the real archive layout (header, entry table,
AES-256-CBC entries with a tail rule for the last partial block), the key, IV and tail table are made up, so no real game key is in any test.
The check against the game's own archive at the end runs only when the game folder is on this PC.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import aot3_testguard  # noqa: E402,F401  first, it keeps the tests off the live data folder
import json
import struct
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import namelayer as nl  # noqa: E402
import identity as idm  # noqa: E402
import aot3_gamestate as ag  # noqa: E402

_TEST_LOG_DIR = tempfile.mkdtemp(prefix="aot3-gs-namelayer-test-logs-")
ag.LOG = os.path.join(_TEST_LOG_DIR, "gamestate.log")

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
except ImportError:                         # the tests that build archives need an encryptor, the decryptor itself is checked with a fixed vector
    Cipher = None
needs_crypto = unittest.skipIf(Cipher is None, "cryptography is not installed here (only the tests need it)")

KEY = bytes.fromhex("67ab42c1") + bytes(range(1, 29))      # starts like the game's key, the rest is made up
IV = bytes(range(100, 116))
TAIL = bytes((i * 7 + 3) % 256 for i in range(304))
CRYPTO = (KEY, IV, TAIL)
# Eren, Mikasa and Armin are cast ids 0 to 2, the rest sit at ids 100 to 104 (no cast id, no player: the pinned cast ends at id 71, the
# player is 146), a blank record in between
STOCK = ["Eren", "Mikasa", "Armin"] + [""] * 97 + ["Thomas", "Garrison Soldier", "Scout", "", "Colossus Titan"]
THOMAS, SOLDIER, SCOUT, TITAN = 100, 101, 102, 104


def names_with(**changes):
    """The stock list with some records replaced: names_with(thomas="Tomas", titan="Colossal Titan", eren="Eren Jaeger")."""
    ids = {"eren": 0, "thomas": THOMAS, "soldier": SOLDIER, "scout": SCOUT, "titan": TITAN}
    out = list(STOCK)
    for k, v in changes.items():
        out[ids[k]] = v
    return out


def table_bytes(names, first_id=nl.FIRST_STRING_ID):
    """A first name text table as the game stores it: 12 byte header, 20 byte records, NUL ended strings."""
    strings, offs = b"", []
    for n in names:
        offs.append(len(strings))
        strings += n.encode("utf-8") + b"\x00"
    recs = b""
    base = 12 + 20 * len(names)
    for i, off in enumerate(offs):
        pos = 12 + 20 * i
        recs += struct.pack("<IIIII", 0 if i == 0 else 0xFFFF, first_id + i, base + off - (pos + 8), 0, 0)
    return struct.pack("<III", len(names), len(strings), 0) + recs + strings


def encrypt_entry(plain, crypto=CRYPTO):
    key, iv, tail = crypto
    n = len(plain) // 16 * 16
    out, last = bytearray(), bytes(iv)
    if n:
        e = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
        out += e.update(plain[:n]) + e.finalize()
        last = bytes(out[n - 16:n])
    prev = last[0]
    for j, ch in enumerate(plain[n:]):
        ct = ch ^ tail[(prev % 19) * 16 + j] ^ last[j]
        out.append(ct)
        prev = ct
    return bytes(out)


def write_arc(path, entries):
    """entries: [(hash, stored bytes)] into an archive file with the real layout."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    table_at = 0x20
    data_at = table_at + 0x20 * len(entries)
    tab, blob = b"", b""
    for h, raw in entries:
        tab += struct.pack("<QIIQQ", h, 0xFFFFFFFF, 0, len(raw), data_at + len(blob))
        blob += raw
    with open(path, "wb") as f:
        f.write(struct.pack("<IIQIIQ", nl.MAGIC, 1, 0x20, 0x20, len(entries), table_at) + tab + blob)


def stored(names):
    return encrypt_entry(table_bytes(names))


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


@aot3_testguard.here
@needs_crypto
class LayerTests(unittest.TestCase):
    """A fake game folder: asset\\archive\\data1.arc with the stock names, file mods under aot3mods\\files."""

    H = nl.NAME_ENTRY_HASH
    OTHER = 0x1111222233334444

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.game = self.tmp.name
        self.exe = os.path.join(self.game, "AOT3.exe")
        write_arc(os.path.join(self.game, "asset", "archive", "data1.arc"), [(self.OTHER, b"x" * 40), (self.H, stored(STOCK))])
        # a fake exe with the key, IV and tail at (patched) small offsets
        self.pad = bytearray(2048)
        self.pad[64:96] = b"".join(KEY[i:i + 4][::-1] for i in range(0, 32, 4))
        self.pad[128:144] = IV
        self.pad[256:256 + 304] = TAIL
        with open(self.exe, "wb") as f:
            f.write(self.pad)
        for name, val in (("KEY_OFS", 64), ("IV_OFS", 128), ("TAIL_OFS", 256)):
            p = mock.patch.object(nl, name, val)
            p.start()
            self.addCleanup(p.stop)

    def mod_arc(self, mod, arc, names, extra=()):
        write_arc(os.path.join(self.game, "aot3mods", "files", mod, "asset", "archive", arc), [(self.H, stored(names))] + list(extra))

    def order(self, text):
        write_text(os.path.join(self.game, "aot3mods", "files", "filemods.txt"), text)

    def names(self):
        return nl.read_names(self.game, self.exe)

    def test_a_mods_changed_copy_of_data1_arc_wins_and_an_unchanged_copy_does_not(self):
        self.mod_arc("Names A", "z_a.arc", names_with(thomas="Tomas"))
        self.mod_arc("Plain copy", "data1.arc", STOCK, extra=[(self.OTHER, b"y" * 40)])      # the entry is the game's own: no layer
        self.order("Names A : 1\nPlain copy : 1\n")
        got = self.names()
        self.assertEqual(got["source"], "mod: Names A (z_a.arc)", "a later unchanged copy never undoes an earlier mod")
        self.assertEqual(got["labels"][THOMAS], "Tomas")
        self.mod_arc("Plain copy", "data1.arc", names_with(thomas="Thomas B"))
        self.assertEqual(self.names()["labels"][THOMAS], "Thomas B", "a changed copy of the game's archive is a layer")

    def test_the_later_mod_wins_and_filemods_txt_sets_the_order_and_the_switches(self):
        self.mod_arc("Alpha", "z.arc", names_with(thomas="Alpha Thomas"))
        self.mod_arc("Beta", "z.arc", names_with(thomas="Beta Thomas"))
        self.assertEqual(self.names()["labels"][THOMAS], "Beta Thomas", "no filemods.txt: name order, the later folder wins")
        self.order("Beta : 1\nAlpha : 1\n")
        self.assertEqual(self.names()["labels"][THOMAS], "Alpha Thomas", "the list says Alpha comes last")
        self.order("Beta : 1\nAlpha : 0\n")
        self.assertEqual(self.names()["labels"][THOMAS], "Beta Thomas", "a switched off mod is not served")
        self.order("Beta : 0\nAlpha : 0\n")
        got = self.names()
        self.assertEqual((got["source"], got["labels"][THOMAS]), ("game", "Thomas"))
        self.order("-Beta\n")
        self.assertEqual(self.names()["labels"][THOMAS], "Alpha Thomas")

    def test_a_stored_entry_of_filemod_ini_is_a_layer_too(self):
        folder = os.path.join(self.game, "aot3mods", "files", "Ini Mod")
        os.makedirs(folder)
        with open(os.path.join(folder, "names.bin"), "wb") as f:
            f.write(stored(names_with(thomas="Ini Thomas")))
        write_text(os.path.join(folder, "filemod.ini"), "[ArcEntries]\n0x%016x = names.bin\n; a comment\n" % self.H)
        got = self.names()
        self.assertEqual((got["source"], got["labels"][THOMAS]), ("mod: Ini Mod (filemod.ini)", "Ini Thomas"))
        write_text(os.path.join(folder, "filemod.ini"), "[ArcEntries]\n0x%016x = ..\\evil.bin\n" % self.H)
        self.assertEqual(self.names()["source"], "game", "a path that leaves the mod folder is ignored")

    def test_a_damaged_mod_archive_is_skipped_and_the_rest_still_counts(self):
        self.mod_arc("Good", "z.arc", names_with(thomas="Good Thomas"))
        bad = os.path.join(self.game, "aot3mods", "files", "Zzz Broken", "asset", "archive", "z.arc")
        os.makedirs(os.path.dirname(bad))
        with open(bad, "wb") as f:
            f.write(struct.pack("<IIQIIQ", nl.MAGIC, 1, 0x20, 0x20, 5, 0x20) + b"\x00" * 10)
        self.assertEqual(self.names()["labels"][THOMAS], "Good Thomas")

    # ---- Game State: the names table and the identity reader
    def stock_table(self):
        doc = {"labels": {str(i): n for i, n in enumerate(STOCK) if n}, "named": [THOMAS], "titans": [TITAN], "special": []}
        return idm.NameTable(doc)

    def test_a_renamed_person_shows_the_new_name_in_the_name_table(self):
        self.mod_arc("Anime Names", "z_AnimeNames.arc", names_with(thomas="Tomas", soldier="Garrison Guard", titan="Colossal Titan"))
        stock = self.stock_table()
        self.assertEqual(stock.describe(THOMAS)["name"], "Thomas")
        with mock.patch.object(ag, "exe_path", lambda pid: self.exe):
            names = ag.file_mod_names(stock, 4242)
        self.assertEqual(names.source, "mod: Anime Names (z_AnimeNames.arc)")
        self.assertEqual(names.describe(THOMAS), {"kind": "named", "name": "Tomas", "cast": None, "label": "Tomas"})
        self.assertEqual(names.describe(SOLDIER)["name"], "Garrison Guard", "a generic kind is renamed too")
        self.assertEqual(names.describe(SOLDIER)["kind"], "generic")
        self.assertEqual(names.describe(TITAN)["name"], "Colossal Titan", "the Titan form")
        self.assertEqual(stock.describe(THOMAS)["name"], "Thomas", "the stock table is not changed")

    def test_an_unchanged_table_stays_the_stock_object_and_a_failure_does_too(self):
        stock = self.stock_table()
        with mock.patch.object(ag, "exe_path", lambda pid: self.exe):
            self.assertIs(ag.file_mod_names(stock, 4242), stock)
        self.mod_arc("Anime Names", "z.arc", names_with(thomas="Tomas"))
        with mock.patch.object(ag, "exe_path", lambda pid: None):
            self.assertIs(ag.file_mod_names(stock, 4242), stock, "no exe path")
        self.assertIs(ag.file_mod_names(stock, None), stock, "no pid")
        with mock.patch.object(ag, "exe_path", lambda pid: self.exe), mock.patch.object(nl, "read_names", side_effect=RuntimeError("boom")):
            self.assertIs(ag.file_mod_names(stock, 4242), stock)


@aot3_testguard.here
class GameFilesTests(unittest.TestCase):
    """The game's own archive on this PC (skipped elsewhere): the table read through the layering is the shipped name_ids.json. The key
    places are read from the copy of the exe in fullgame, never from the game's own exe."""
    GAME = r"E:\SteamLibrary\steamapps\common\AOT3"
    EXE = os.path.join(os.environ.get("AOT3_DEV") or os.path.dirname(os.path.dirname(HERE)), "fullgame", "AOT3.exe")

    def test_the_stock_table_of_the_real_game_matches_name_ids_json(self):
        if not (os.path.isfile(os.path.join(self.GAME, "asset", "archive", "data1.arc")) and os.path.isfile(self.EXE)):
            self.skipTest("the game is not on this PC")
        if nl.read_crypto(self.EXE) is None:
            self.skipTest("this exe is not the build the key places are known for")
        with open(os.path.join(HERE, "name_ids.json"), encoding="utf-8") as f:
            stock = {int(k): v for k, v in json.load(f)["labels"].items()}
        got = nl.read_names(self.GAME, self.EXE)
        self.assertIsNotNone(got)
        self.assertEqual(got["records"], 299)
        self.assertEqual(got["source"], "game")
        for k, v in stock.items():
            self.assertEqual(got["labels"].get(k), v, k)
