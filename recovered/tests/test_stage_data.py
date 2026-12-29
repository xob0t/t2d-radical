"""Tests for scripts/vita/stage_data.py's destinations, manifest and publication, on synthetic files only. Nothing is
sent: ssh is replaced, and the Vita host's verify step runs here on a local folder.

    python -I -m unittest discover -s recovered/tests -v

- Destinations: only ux0:radical-data/t2d/... (vita.data, matched whole by Radical's pack pattern) and
  radical-data/typetrees; ux0:data/..., another port's folder, "..", a trailing newline or a path that isn't
  normalized are refused before anything is read.
- The manifest names every file with its size and SHA-256; VERIFY (the Vita host's check) passes the exact copy and
  refuses a missing, extra, changed or same-size-changed file.
- send() unpacks into a version folder of its own, verifies it, and only then replaces the destination's link, all
  under the destination's lock; a copy that doesn't verify replaces nothing.
- The texture pack: vita.texture_pack must be a file path inside ux0:radical-data/t2d/; the files sent are the
  manifest (under the name vita.texture_pack gives it) and exactly the pages it lists, each a regular file of the
  manifest's size, from a pack whose report.json names the checked build; a page whose SHA-256 isn't the manifest's
  stops send() before anything is sent.
- Page groups are read with the engine's checks: a group with a page twice or out of order (a named group may take
  its pages in any order, but not twice), no pages, more pages than the pack, unknown flags, a bad or repeated name is
  refused before anything is sent (radical#30 review finding 6).
- Formats: Radical's tools read manifest format 8 only (xob0t/radical#100), so every fixture is format 8 and a format
  3 to 7 manifest is refused before its pages are read; a pack goes only to the folder of its format (<name>-f8).
- The manifest is read once: the pages sent are those its bytes list, report.json must record the SHA-256 of those
  bytes, and a manifest file changed after it was parsed stops send() (review finding 5).
- Destinations apart: vita.data and vita.texture_pack (and the schemas) may not be one folder, one inside the other, or
  one in the other's versions; main() refuses before the game is read (finding 6).
- Versions a run holds: the publish deletes old versions only when an exclusive flock on their .hold can be had at
  once; hold_texture_pack holds the version the link names and gives the run its own folder and manifest SHA-256
  (finding 1).
- --console: a copy is published only after the console agent's hashes match the manifest (a damaged file is sent
  again once, then the copy is removed), a version that is already there isn't sent, ux0: without room gets nothing,
  and publishing renames the folder in place aside and keeps the newest --keep versions (a fake console).
- --console, the console review (xob0t/t2d-radical#10): a host the local config doesn't list takes no lock, and the
  wrapper gets the host's lock file and absolute paths (findings 1, 7); a dry run makes no connection (8); a lost rename
  reply, or a staging cut off between the renames, is settled from what is on the console (2); a running app or a run
  marker that can't be settled blocks publishing, and --keep prunes only this stager's verified versions (4).
- Source identity (radical#37's review, finding 2): report.json must hold source_identity, each source's size,
  SHA-256 and XXH3-128 recomputed from the game's bytes, and they must be the manifest's records. A pack without it,
  with a record of another manifest, or whose records' sizes and XXH3-128 were swapped (with a report carrying the
  swapped manifest's SHA-256) is refused before anything is sent.

Needs Radical (RADICAL_ROOT or ../radical), as the tool does. Everything is written under work/tests/stage-data. The
tests use a local config of their own there (RADICAL_LOCAL_CONFIG; Radical's docs/local-config.md): a placeholder Vita
host, and one console, CONSOLE (TEST-NET), bound to a lock file under work/tests.
"""

import hashlib
import importlib.util
import json
import shutil
import struct
import subprocess
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
OUT = REPO / "work" / "tests" / "stage-data"

_spec = importlib.util.spec_from_file_location("t2d_stage_data", REPO / "scripts" / "vita" / "stage_data.py")
stage = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stage)

# The tests' own local config (Radical's docs/local-config.md): placeholders only, nothing of a real PC.
CONSOLE = "192.0.2.10"         # the one console it lists
OTHER_CONSOLE = "192.0.2.11"   # a console it doesn't list
VITA_HOST = "vita-host.example"
VITA_ROOT = "/srv/vita-test"
CONFIG = OUT / "local.json"
_env = None
_main = stage.main


def _main_then_vita_host_paths(argv=None):
    """stage.main, after which the destinations are the Vita host's again (--console switches them to console paths)."""
    try:
        return _main(argv)
    finally:
        stage.use_console_paths(False)


stage.main = _main_then_vita_host_paths


def setUpModule():
    global _env
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps({
        "consoles": {CONSOLE: {"lock": str(OUT / "locks" / "console-a.lock")}},
        "vita_host": {"ssh": VITA_HOST, "root": VITA_ROOT},
    }), encoding="utf-8")
    _env = mock.patch.dict(stage.os.environ, {"RADICAL_LOCAL_CONFIG": str(CONFIG)})
    _env.start()
    for k in ("RADICAL_VITA_HOST", "RADICAL_VITA_ROOT", "VITA_DEVICE_LOCK"):
        stage.os.environ.pop(k, None)


def tearDownModule():
    _env.stop()


def fresh(name):
    d = OUT / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    return d


class Destinations(unittest.TestCase):
    def exits(self, f, *args):
        with self.assertRaises(SystemExit) as e:
            f(*args)
        return str(e.exception.code)

    def test_port_subtree_only(self):
        self.assertEqual(stage.remote_dir("ux0:radical-data/t2d/Data"), f"{stage.UX0}/radical-data/t2d/Data")
        for bad in ("ux0:data/t2d/Data", "ux0:radical-data/other/Data", "ux0:radical-data/t2d", "ux0:radical-data",
                    "ux0:radical-data/t2d/../x", "ux0:radical-data/t2d/Data\n", "uma0:radical-data/t2d/Data",
                    "ux0:radical-data/t2d/Da ta", "ux0:radical-data/t2d//Data"):
            with self.subTest(bad=bad):
                self.exits(stage.remote_dir, bad)

    def test_checked_dest(self):
        self.assertEqual(stage.checked_dest(stage.SCHEMAS_DEST), stage.SCHEMAS_DEST)
        for bad in (f"{stage.DEST}/typetrees/../x", f"{stage.DEST}/other", f"{stage.UX0}/app/TNFR00001",
                    f"{stage.PORT_DEST}/Data/", f"{stage.PORT_DEST}/Data;rm", "/tmp/x"):
            with self.subTest(bad=bad):
                self.exits(stage.checked_dest, bad)


class Manifest(unittest.TestCase):
    def setUp(self):
        self.src = fresh("src")
        (self.src / "sub").mkdir()
        (self.src / "a.bin").write_bytes(b"alpha")
        (self.src / "sub" / "b.bin").write_bytes(b"beta")
        self.files = [(self.src / "a.bin", "a.bin"), (self.src / "sub" / "b.bin", "sub/b.bin")]
        self.m = stage.staging.manifest(self.files)

    def copy(self):
        d = fresh("copy")
        for f, name in self.files:
            (d / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, d / name)
        (d / stage.staging.MANIFEST).write_text(json.dumps(self.m), encoding="utf-8")
        return d

    def verify(self, d):
        return subprocess.run([sys.executable, "-I", "-c", stage.staging.VERIFY, str(d)], capture_output=True, text=True)

    def test_manifest(self):
        self.assertEqual([e["name"] for e in self.m["files"]], ["a.bin", "sub/b.bin"])
        self.assertEqual(self.m["files"][0]["size"], 5)
        other = stage.staging.manifest([(self.src / "a.bin", "a.bin")])
        self.assertNotEqual(other["digest"], self.m["digest"])

    def test_verify_exact_copy(self):
        d = self.copy()
        r = self.verify(d)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((d / stage.staging.RECORD).read_text().strip(), self.m["digest"])

    def test_verify_refuses(self):
        for change in ("missing", "extra", "changed", "same-size"):
            with self.subTest(change=change):
                d = self.copy()
                if change == "missing":
                    (d / "sub" / "b.bin").unlink()
                elif change == "extra":
                    (d / "planted.bin").write_bytes(b"x")
                elif change == "changed":
                    (d / "a.bin").write_bytes(b"alphabet")
                else:
                    (d / "a.bin").write_bytes(b"alphA")
                r = self.verify(d)
                self.assertEqual(r.returncode, 1, change)
                self.assertFalse((d / stage.staging.RECORD).exists())


class Publish(unittest.TestCase):
    def test_send_publishes_under_lock_after_verify(self):
        src = fresh("pub-src")
        (src / "a.bin").write_bytes(b"alpha")
        files = [(src / "a.bin", "a.bin")]
        events = []

        @contextmanager
        def lock(host, name, wait=None):
            events.append(("lock", name))
            yield
            events.append(("unlock", name))

        class Proc:
            stdin = open(OUT / "pub-src" / "tar.out", "wb")

            def wait(self):
                return 0

        def run(cmd, **kw):
            events.append(("run", cmd[-1]))
            return type("R", (), {"returncode": 0 if verify_ok else 1, "stdout": b"", "stderr": b""})()

        def ssh(command, stdin=None, check=True):
            events.append(("ssh", command))
            return ""

        remote = f"{stage.PORT_DEST}/Data"
        for verify_ok in (True, False):
            events.clear()
            with mock.patch.object(stage.vita, "remote_lock", lock), mock.patch.object(stage, "ssh", ssh), \
                    mock.patch.object(stage.subprocess, "Popen", lambda *a, **k: Proc()), \
                    mock.patch.object(stage.subprocess, "run", run):
                if verify_ok:
                    stage.send(files, remote, dry_run=False)
                else:
                    with self.assertRaises(SystemExit):
                        stage.send(files, remote, dry_run=False)
            Proc.stdin = open(OUT / "pub-src" / "tar.out", "wb")
            kinds = [e[0] for e in events]
            published = [e for e in events if e[0] == "ssh" and "ln -sfn" in e[1]]
            if verify_ok:
                # The copy and its check outside the lock (a run can take its hold meanwhile); the publish inside.
                self.assertTrue(published, events)
                self.assertEqual(events[kinds.index("lock")][1], "stage-t2d-Data")
                self.assertLess(kinds.index("run"), kinds.index("lock"))
                self.assertLess(kinds.index("lock"), events.index(published[0]))
                self.assertLess(events.index(published[0]), kinds.index("unlock"))
            else:
                self.assertFalse(published, events)
                self.assertNotIn("lock", kinds)

    def test_publish_script(self):
        s = stage.publish_script(f"{stage.PORT_DEST}/Data", f"{stage.PORT_DEST}/Data.v-0123456789abcdef",
                                 f"{stage.PORT_DEST}/Data.v-0123456789abcdef.tmp-aa")
        self.assertIn("ln -sfn Data.v-0123456789abcdef", s)
        self.assertIn(f"mv -T {stage.PORT_DEST}/Data.link-new {stage.PORT_DEST}/Data", s)
        self.assertNotIn("rm -rf " + f"{stage.PORT_DEST}/Data;", s)


def page4(body):
    """An uncompressed 4x4 RGBA 4444 page whose stored bytes are body (32 bytes for a page that checks)."""
    return (4, 4, 32, body, 0)


def write_pack(d, pages, sources=(), build="Steam build 24040403", groups=None, layout=None, proof=True, swap=False,
               container="pages.bin"):
    """A texture pack in Radical's manifest format 8, the one its tools/texture-pack/manifest.py reads, and its
    report.json naming the build.
    - pages: (width, height, texel bytes, stored bytes, codec) each, RGBA 4444 (page4 makes a 4x4 one), their stored
      bytes in one container (`container`) laid out in `layout` (default: their order);
    - sources: each source's encoded bytes, one 64x64 source a frame on page 0;
    - groups: (name bytes, page indices[, flags]) each, flags 1 for a named group;
    - proof: report.json's source_identity made by Radical's source_proof from `sources` (the game's bytes); swap:
      sources 0 and 1 swap their records' size and XXH3-128 (their SHA-256 and frames stay), as a packer bug might,
      with the report made of the swapped manifest (and no proof can be made of it)."""
    layout = layout if layout is not None else list(range(len(pages)))
    offsets, box = {}, b""
    for i in layout:
        offsets[i] = len(box)
        box += pages[i][3]
    xxh = [bytes.fromhex(stage.tp_manifest.xxh3_128_hex(b)) for b in sources]
    sizes = [len(b) for b in sources]
    if swap:
        sizes[0], sizes[1], xxh[0], xxh[1] = sizes[1], sizes[0], xxh[1], xxh[0]
    groups = list(groups or ())
    n = container.encode("ascii")
    data = b"RDTXPACK" + struct.pack("<IIIIIII", 8, len(sources), len(pages), 0, 0, len(groups), 1)
    data += struct.pack("<H", len(n)) + n + struct.pack("<Q", len(box))
    for i, (w, h, size, body, codec) in enumerate(pages):
        data += struct.pack("<HHBBHIIQ", w, h, 1, codec, 0, size, len(body), offsets[i]) + hashlib.sha256(body).digest()
    for k, b in enumerate(sources):
        data += struct.pack("<Q", sizes[k]) + hashlib.sha256(b).digest() + xxh[k]
        data += struct.pack("<HHB3xI", 64, 64, 2, 1) + struct.pack("<HHHHHBx", 0, 0, 4, 4, 0, 0)
    for g in groups:
        name, members, flags = g if len(g) == 3 else (*g, 0)
        data += struct.pack("<H", len(name)) + name + struct.pack("<II", flags, len(members))
        data += struct.pack(f"<{len(members)}H", *members)
    (d / container).write_bytes(box)
    (d / "manifest.bin").write_bytes(data)
    report = {"build": build, "manifest_sha256": hashlib.sha256(data).hexdigest()}
    if proof and swap:
        stage.tp_manifest.source_proof(data, list(sources))  # raises: no proof of swapped records
    elif proof:
        try:
            report["source_identity"] = stage.tp_manifest.source_proof(data, list(sources))
        except ValueError:
            pass  # a manifest Radical refuses has no proof to make; the stager refuses the manifest first
    (d / "report.json").write_text(json.dumps(report), encoding="utf-8")
    return d / "manifest.bin"


class TexturePack(unittest.TestCase):
    BUILD = "Steam build 24040403"

    def exits(self, f, *args, **kw):
        with self.assertRaises(SystemExit) as e:
            f(*args, **kw)
        return str(e.exception.code)

    def test_remote(self):
        self.assertEqual(stage.texture_pack_remote("ux0:radical-data/t2d/texture-pack/manifest.bin"),
                         (f"{stage.PORT_DEST}/texture-pack", "manifest.bin"))
        for bad in ("ux0:radical-data/other/texture-pack/manifest.bin", "ux0:radical-data/t2d/manifest.bin",
                    "ux0:radical-data/t2d/../x/manifest.bin", "uma0:radical-data/t2d/tp/manifest.bin",
                    "ux0:radical-data/t2d/tp/manifest.bin\n", "ux0:manifest", "", None):
            with self.subTest(bad=bad):
                self.exits(stage.texture_pack_remote, bad)

    def test_files(self):
        d = fresh("tp-good")
        m = write_pack(d, [page4(b"a" * 32), page4(b"b" * 32)])
        (d / "memory.md").write_text("not a page", encoding="utf-8")
        (d / "p000.bin").write_bytes(b"a page file an old pack left")
        files, want = stage.texture_pack_files(m, "manifest.bin", self.BUILD)
        self.assertEqual([n for _, n in files], ["manifest.bin", "pages.bin"])
        self.assertEqual(want, {"manifest.bin": hashlib.sha256(m.read_bytes()).hexdigest(),
                                "pages.bin": hashlib.sha256(b"a" * 32 + b"b" * 32).hexdigest()})

    def test_files_refused(self):
        d = fresh("tp-build")
        m = write_pack(d, [page4(b"a" * 32)], build="Steam build 1")
        self.assertIn("built for", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD))
        d = fresh("tp-size")
        m = write_pack(d, [page4(b"a" * 32)])
        (d / "pages.bin").write_bytes(b"a" * 31)
        self.assertIn("the manifest says", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD))
        d = fresh("tp-missing")
        m = write_pack(d, [page4(b"a" * 32)])
        (d / "pages.bin").unlink()
        with self.assertRaises((SystemExit, FileNotFoundError)):
            stage.texture_pack_files(m, "manifest.bin", self.BUILD)
        d = fresh("tp-report")
        m = write_pack(d, [page4(b"a" * 32)])
        (d / "report.json").unlink()
        self.assertIn("report.json", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD))
        d = fresh("tp-name")
        m = write_pack(d, [page4(b"a" * 32)], container="manifest.bin")
        self.assertIn("file name", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD))
        self.assertIn("no texture pack", self.exits(stage.texture_pack_files, d / "nothing.bin", "manifest.bin",
                                                    self.BUILD))

    def test_groups(self):
        two = [page4(b"a" * 32), page4(b"b" * 32)]
        d = fresh("tp-groups")
        files, _ = stage.texture_pack_files(
            write_pack(d, two, groups=[(b"set-0", [0, 1]), (b"lang-JP", [1]), (b"app:Title", [1, 0], 1)]),
            "manifest.bin", self.BUILD)
        self.assertEqual([n for _, n in files], ["manifest.bin", "pages.bin"])
        for k, bad in enumerate(([(b"set-0", [0, 0])], [(b"set-0", [1, 0])], [(b"set-0", [])], [(b"set-0", [0, 1, 1])],
                                 [(b"set 0", [0])], [(b"", [0])], [(b"x" * 65, [0])], [(b"set-0", [2])],
                                 [(b"app:Title", [0, 0], 1)], [(b"set-0", [0], 2)],
                                 [(b"set-0", [0]), (b"set-0", [1])])):
            with self.subTest(groups=bad):
                d = fresh(f"tp-groups-bad-{k}")
                self.assertIn("not a texture pack manifest Radical's tools read",
                              self.exits(stage.texture_pack_files, write_pack(d, two, groups=bad), "manifest.bin",
                                         self.BUILD))

    def test_changed_page_stops_send(self):
        d = fresh("tp-sha")
        m = write_pack(d, [page4(b"a" * 32)])
        files, want = stage.texture_pack_files(m, "manifest.bin", self.BUILD)
        (d / "pages.bin").write_bytes(b"c" * 32)  # same size, other bytes

        def ssh(*a, **k):
            raise AssertionError("nothing may be sent")

        with mock.patch.object(stage, "ssh", ssh):
            self.assertIn("its manifest gives", self.exits(stage.send, files, f"{stage.PORT_DEST}/texture-pack",
                                                            dry_run=False, expect=want))


class Formats(unittest.TestCase):
    """Review of t2d-radical#9: a VPK always finds a pack it reads (finding 1), and the stager refuses every pack
    Radical refuses (finding 2). Radical's tools read format 8 only (xob0t/radical#100), so an older pack is refused."""
    BUILD = "Steam build 24040403"

    def exits(self, f, *args, **kw):
        with self.assertRaises(SystemExit) as e:
            f(*args, **kw)
        return str(e.exception.code)

    def test_endpoint_format(self):
        p = stage.PORT_DEST
        self.assertEqual(stage.endpoint_format(f"{p}/texture-pack-f8"), 8)
        self.assertEqual(stage.endpoint_format(f"{p}/texture-pack-f12"), 12)
        for none in (f"{p}/texture-pack", f"{p}/texture-pack.f8", f"{p}/texture-pack-f08", f"{p}/texture-pack-f",
                     f"{p}/-f8", None):
            with self.subTest(remote=none):
                self.assertIsNone(stage.endpoint_format(none))

    def test_format_must_be_the_destinations(self):
        d = fresh("tp-f8")
        m = write_pack(d, [page4(bytes(32))])
        files, _ = stage.texture_pack_files(m, "manifest.bin", self.BUILD, 8)
        self.assertEqual([n for _, n in files], ["manifest.bin", "pages.bin"])
        self.assertIn("is manifest format 8, and its destination is for format 7",
                      self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 7))

    def test_older_formats_refused(self):
        """A manifest of format 3 to 7 (or any but 8) is refused as Radical's tools refuse it, before its pages are
        read, whatever folder it is for: no VPK of this port reads one."""
        for version in (3, 4, 5, 6, 7, 9):
            with self.subTest(version=version):
                d = fresh(f"tp-old-f{version}")
                m = write_pack(d, [page4(bytes(32))])
                data = bytearray(m.read_bytes())
                struct.pack_into("<I", data, 8, version)
                m.write_bytes(bytes(data))
                r = json.loads((d / "report.json").read_text(encoding="utf-8"))
                r["manifest_sha256"] = hashlib.sha256(data).hexdigest()
                (d / "report.json").write_text(json.dumps(r), encoding="utf-8")
                for fmt in (None, version, 8):
                    why = self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, fmt)
                    self.assertIn("not a texture pack manifest Radical's tools read", why)
                    self.assertIn(f"unsupported texture pack format {version}", why)

    def test_main_refuses_a_folder_with_no_format(self):
        pack = mock.Mock()
        pack.vita.data = "ux0:radical-data/t2d/Data"
        pack.vita.texture_pack = "ux0:radical-data/t2d/texture-pack/manifest.bin"

        def check_game(*a, **k):
            raise AssertionError("the game was read")

        with mock.patch.object(stage.packs, "load", return_value=pack), \
                mock.patch.object(stage.locate, "radical", return_value=stage.RADICAL), \
                mock.patch.object(stage.build, "check_game", check_game), \
                mock.patch.object(stage, "send", side_effect=AssertionError("something was sent")):
            self.assertIn("names no manifest format", self.exits(stage.main, []))
            # The console's pack part (run inside its lock with --only pack) is refused the same way (a local dry run:
            # nothing connects to the console).
            self.assertIn("names no manifest format",
                          self.exits(stage.main, ["--console", CONSOLE, "--dry-run", "--only", "pack"]))
            # --no-texture-pack, or a console part that isn't the pack, leaves the pack alone and needs no format: it
            # goes on to the game's check.
            for argv in (["--no-texture-pack"], ["--console", CONSOLE, "--dry-run", "--only", "data"]):
                with self.subTest(argv=argv), self.assertRaises(AssertionError) as e:
                    stage.main(argv)
                self.assertIn("the game was read", str(e.exception))

    def test_console_pack_goes_to_its_format_folder(self):
        """The console's pack part goes to the folder of its format, as the Vita host's does (console_send, then
        Radical's device.publish and device.prune per folder)."""
        self.assertEqual(stage.console_path(f"{stage.PORT_DEST}/texture-pack-f8"),
                         "ux0:radical-data/t2d/texture-pack-f8")
        pack = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))["vita"]["texture_pack"]
        remote, _ = stage.texture_pack_remote(pack)
        self.assertEqual((stage.console_path(remote), stage.endpoint_format(remote)),
                         ("ux0:radical-data/t2d/texture-pack-f8", 8))

    def test_engine_checks(self):
        # A 3x1 page (6 bytes of RGBA 4444: 3 x 1 x 2), whose byte count is right but whose side isn't a power of
        # two: Radical refuses the manifest, and so does the stager.
        d = fresh("tp-3x1")
        m = write_pack(d, [(3, 1, 6, bytes(6), 0)])
        self.assertIn("power of two", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 8))

    def test_lz4_pages_decode_to_their_size(self):
        try:
            import lz4.block
        except ImportError:
            self.skipTest("no lz4 package")
        texels = bytes(range(256)) * 2  # 16x16 RGBA 4444
        block = lz4.block.compress(texels, mode="high_compression", compression=12, store_size=False)
        d = fresh("tp-lz4-good")
        m = write_pack(d, [(16, 16, len(texels), block, 1)])
        stage.texture_pack_files(m, "manifest.bin", self.BUILD, 8)
        # A block whose digest the manifest declares, that decodes to fewer bytes than the page: the 16x16 page's
        # 512 bytes declared, a block of 496 given. Radical refuses it at its first draw; the stager before sending.
        short = lz4.block.compress(texels[:496], mode="high_compression", compression=12, store_size=False)
        d = fresh("tp-lz4-short")
        m = write_pack(d, [(16, 16, len(texels), short, 1)])
        self.assertIn("decodes to 496 bytes, not 512", self.exits(stage.texture_pack_files, m, "manifest.bin",
                                                                   self.BUILD, 8))
        d = fresh("tp-lz4-cut")
        m = write_pack(d, [(16, 16, len(texels), block[:-3], 1)])
        self.assertIn("does not decode", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 8))
        with mock.patch.object(stage.tp_manifest, "lz4_decoder", return_value=None):
            d = fresh("tp-lz4-nodecoder")
            m = write_pack(d, [(16, 16, len(texels), block, 1)])
            self.assertIn("no lz4 package", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 8))

    def test_size_on_the_open_file(self):
        texels = bytes(32)
        d = fresh("tp-size-open")
        m = write_pack(d, [page4(texels)])
        (d / "pages.bin").write_bytes(texels + b"\0")
        self.assertIn("33 bytes, not 32", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 8))

    def test_hold_takes_the_vpks_folder(self):
        pack = mock.Mock()
        pack.vita.texture_pack = "ux0:radical-data/t2d/texture-pack-f8/manifest.bin"
        commands = []

        class Proc:
            def __init__(self, cmd, **kw):
                import io as _io
                commands.append(cmd)
                self.stdout = _io.BytesIO(f"HELD texture-pack.v-0123456789abcdef {'cd' * 32}\n".encode())
                self.stdin = _io.BytesIO()

            def wait(self, timeout=None):
                return 0

            def kill(self):
                pass

        with mock.patch.object(stage.subprocess, "Popen", Proc):
            with stage.hold_texture_pack(pack, vita_path="ux0:radical-data/t2d/texture-pack/manifest.bin") as held:
                self.assertEqual(held.manifest, "ux0:radical-data/t2d/texture-pack.v-0123456789abcdef/manifest.bin")
            with stage.hold_texture_pack(pack, vita_path="") as held:
                self.assertIsNone(held)
        self.assertEqual(len(commands), 1)
        self.assertIn("locks/stage-t2d-texture-pack.lock", commands[0][-1])


class ManifestDigest(unittest.TestCase):
    BUILD = "Steam build 24040403"

    def exits(self, f, *args, **kw):
        with self.assertRaises(SystemExit) as e:
            f(*args, **kw)
        return str(e.exception.code)

    def test_report_must_record_the_manifest_parsed(self):
        d = fresh("tp-digest-report")
        m = write_pack(d, [page4(b"a" * 32)])
        r = json.loads((d / "report.json").read_text(encoding="utf-8"))
        r["manifest_sha256"] = "0" * 64
        (d / "report.json").write_text(json.dumps(r), encoding="utf-8")
        self.assertIn("aren't one build", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD))
        del r["manifest_sha256"]
        (d / "report.json").write_text(json.dumps(r), encoding="utf-8")
        self.assertIn("aren't one build", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD))

    def test_manifest_changed_after_it_was_parsed_stops_send(self):
        d = fresh("tp-digest-swap")
        m = write_pack(d, [page4(b"a" * 32)])
        files, want = stage.texture_pack_files(m, "manifest.bin", self.BUILD)
        # Another manifest, whose container is there too, in its place: the pages checked would be the old one's.
        other = fresh("tp-digest-other")
        m2 = write_pack(other, [page4(b"a" * 32), page4(b"b" * 32)])
        (d / "manifest.bin").write_bytes(m2.read_bytes())
        (d / "pages.bin").write_bytes((other / "pages.bin").read_bytes())

        def ssh(*a, **k):
            raise AssertionError("nothing may be sent")

        with mock.patch.object(stage, "ssh", ssh):
            self.assertIn("its manifest gives", self.exits(stage.send, files, f"{stage.PORT_DEST}/texture-pack",
                                                            dry_run=False, expect=want))


class Container(unittest.TestCase):
    """The pack is its manifest and one container, each page checked at its range, and the container sent with the
    SHA-256 of the bytes its pages were checked in."""
    BUILD = "Steam build 24040403"
    SOURCES = [b"\x89PNG A" + b"a" * 200]
    PAGES = [page4(b"a" * 32), page4(b"b" * 32), page4(b"c" * 32)]

    def exits(self, f, *args, **kw):
        with self.assertRaises(SystemExit) as e:
            f(*args, **kw)
        return str(e.exception.code)

    def test_files(self):
        d = fresh("tp8-good")
        m = write_pack(d, self.PAGES, self.SOURCES, layout=[2, 0, 1])
        (d / "p000.bin").write_bytes(b"a page file an old pack left")
        files, want = stage.texture_pack_files(m, "manifest.bin", self.BUILD, 8)
        self.assertEqual([n for _, n in files], ["manifest.bin", "pages.bin"])
        box = (d / "pages.bin").read_bytes()
        self.assertEqual(box, b"c" * 32 + b"a" * 32 + b"b" * 32)
        self.assertEqual(want, {"manifest.bin": hashlib.sha256(m.read_bytes()).hexdigest(),
                                "pages.bin": hashlib.sha256(box).hexdigest()})

    def test_refused(self):
        d = fresh("tp8-flipped")
        m = write_pack(d, self.PAGES, self.SOURCES)
        box = bytearray((d / "pages.bin").read_bytes())
        box[40] ^= 1  # page 1
        (d / "pages.bin").write_bytes(bytes(box))
        why = self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 8)
        self.assertIn("page 1", why)
        self.assertIn("SHA-256", why)
        self.assertIn("1 pages fail", why)
        d = fresh("tp8-long")
        m = write_pack(d, self.PAGES, self.SOURCES)
        (d / "pages.bin").write_bytes((d / "pages.bin").read_bytes() + b"\0")
        self.assertIn("3 pages fail", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 8))
        d = fresh("tp8-missing")
        m = write_pack(d, self.PAGES, self.SOURCES)
        (d / "pages.bin").unlink()
        with self.assertRaises((SystemExit, FileNotFoundError)):
            stage.texture_pack_files(m, "manifest.bin", self.BUILD, 8)

    def test_no_proof_names_the_format(self):
        """radical#39's review, finding 8: a pack without its source proof is named with its format."""
        d = fresh("tp8-no-proof")
        m = write_pack(d, self.PAGES, self.SOURCES, proof=False)
        why = self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 8)
        self.assertIn("format 8, and its report.json", why)
        self.assertIn("no record of the source check", why)


class SourceIdentity(unittest.TestCase):
    """radical#37's review, finding 2: the engine checks only a source's size and XXH3-128, so the stager requires the
    pack's proof that those are the game's bytes' and the manifest's."""
    BUILD = "Steam build 24040403"
    SOURCES = [b"\x89PNG A" + b"a" * 200, b"\x89PNG B" + b"b" * 300]
    PAGES = [page4(b"t" * 32)]

    def exits(self, f, *args, **kw):
        with self.assertRaises(SystemExit) as e:
            f(*args, **kw)
        return str(e.exception.code)

    def test_proof_accepted(self):
        m = write_pack(fresh("tp8-proof-good"), self.PAGES, self.SOURCES)
        files, _ = stage.texture_pack_files(m, "manifest.bin", self.BUILD, 8)
        self.assertEqual([n for _, n in files], ["manifest.bin", "pages.bin"])

    def test_no_proof(self):
        m = write_pack(fresh("tp8-no-proof-2"), self.PAGES, self.SOURCES, proof=False)
        self.assertIn("no record of the source check", self.exits(stage.texture_pack_files, m, "manifest.bin",
                                                                  self.BUILD, 8))
        # A pack without sources still needs the record: every format 8 pack carries one.
        m = write_pack(fresh("tp8-no-sources-no-proof"), self.PAGES, proof=False)
        self.assertIn("no record of the source check", self.exits(stage.texture_pack_files, m, "manifest.bin",
                                                                  self.BUILD, 8))

    def test_swapped_records(self):
        # The packer can't make a proof of the swapped records from the game's bytes...
        with self.assertRaises(ValueError):
            write_pack(fresh("tp8-swapped-proof"), self.PAGES, self.SOURCES, swap=True)
        # ...and a report of the swapped manifest (its SHA-256 matching) without one, or with the good pack's, is
        # refused.
        d = fresh("tp8-swapped")
        m = write_pack(d, self.PAGES, self.SOURCES, swap=True, proof=False)
        self.assertIn("no record", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 8))
        good = json.loads((write_pack(fresh("tp8-good-for-swap"), self.PAGES, self.SOURCES).parent / "report.json")
                          .read_text(encoding="utf-8"))["source_identity"]
        r = json.loads((d / "report.json").read_text(encoding="utf-8"))
        r["source_identity"] = good
        (d / "report.json").write_text(json.dumps(r), encoding="utf-8")
        self.assertIn("not this one", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 8))
        r["source_identity"] = dict(good, manifest_sha256=r["manifest_sha256"])
        (d / "report.json").write_text(json.dumps(r), encoding="utf-8")
        self.assertIn("source 0", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 8))


class Apart(unittest.TestCase):
    def exits(self, f, *args, **kw):
        with self.assertRaises(SystemExit) as e:
            f(*args, **kw)
        return str(e.exception.code)

    def test_disjoint(self):
        p = stage.PORT_DEST
        self.assertEqual(stage.checked_disjoint([f"{p}/Data", stage.SCHEMAS_DEST, f"{p}/texture-pack", None]),
                         [f"{p}/Data", stage.SCHEMAS_DEST, f"{p}/texture-pack"])
        for a, b in ((f"{p}/Data", f"{p}/Data"), (f"{p}/Data", f"{p}/Data/texture-pack"),
                     (f"{p}/texture-pack", f"{p}/texture-pack/Data"), (f"{p}/Data", f"{p}/Data.v-0123"),
                     (f"{p}/Data", f"{p}/Data.link-new")):
            with self.subTest(a=a, b=b):
                self.assertIn("overlap", self.exits(stage.checked_disjoint, [a, b]))
                self.assertIn("overlap", self.exits(stage.checked_disjoint, [b, a]))

    def test_main_refuses_before_reading_the_game(self):
        for tp in ("ux0:radical-data/t2d/Data/manifest.bin", "ux0:radical-data/t2d/Data/tp/manifest.bin"):
            with self.subTest(texture_pack=tp):
                pack = mock.Mock()
                pack.vita.data = "ux0:radical-data/t2d/Data" if "/tp/" not in tp else "ux0:radical-data/t2d/Data"
                pack.vita.texture_pack = tp
                pack.install.return_value = Path("C:/nowhere")

                def check_game(*a, **k):
                    raise AssertionError("the game was read")

                with mock.patch.object(stage.packs, "load", return_value=pack), \
                        mock.patch.object(stage.build, "check_game", check_game), \
                        mock.patch.object(stage, "send", side_effect=AssertionError("something was sent")):
                    self.assertIn("overlap", self.exits(stage.main, []))


class Holds(unittest.TestCase):
    def test_publish_keeps_held_versions(self):
        s = stage.publish_script(f"{stage.PORT_DEST}/texture-pack", f"{stage.PORT_DEST}/texture-pack.v-0123456789abcdef",
                                 f"{stage.PORT_DEST}/texture-pack.v-0123456789abcdef.tmp-aa", keep=1)
        self.assertIn("flock -n -x 9", s)
        self.assertIn('9>>"$old.hold"', s)
        self.assertIn("kept $old: a run holds it", s)
        self.assertIn("tail -n +1", s)
        self.assertIn("-e '[.]tmp-'", s)  # another staging's upload in progress isn't touched
        self.assertNotIn("xargs -r rm -rf", s)  # nothing deleted without trying for the lock

    def test_hold_gives_the_version(self):
        pack = mock.Mock()
        pack.vita.texture_pack = "ux0:radical-data/t2d/texture-pack/manifest.bin"
        digest = "ab" * 32
        commands = []

        class Proc:
            def __init__(self, cmd, **kw):
                commands.append(cmd)
                import io as _io
                self.stdout = _io.BytesIO(f"HELD texture-pack.v-0123456789abcdef {digest}\n".encode())
                self.stdin = _io.BytesIO()
                self.closed = False

            def wait(self, timeout=None):
                return 0

            def kill(self):
                pass

        with mock.patch.object(stage.subprocess, "Popen", Proc):
            with stage.hold_texture_pack(pack) as held:
                self.assertEqual(held.version, "texture-pack.v-0123456789abcdef")
                self.assertEqual(held.manifest, "ux0:radical-data/t2d/texture-pack.v-0123456789abcdef/manifest.bin")
                self.assertEqual(held.sha256, digest)
        cmd = commands[0][-1]
        self.assertIn("locks/stage-t2d-texture-pack.lock", cmd)
        self.assertIn("flock -s 9", cmd)

    def test_hold_refuses_without_a_version(self):
        pack = mock.Mock()
        pack.vita.texture_pack = "ux0:radical-data/t2d/texture-pack/manifest.bin"

        class Proc:
            def __init__(self, cmd, **kw):
                import io as _io
                self.stdout = _io.BytesIO(b"NOVERSION none\n")
                self.stdin = _io.BytesIO()

            def wait(self, timeout=None):
                return 3

            def kill(self):
                pass

        with mock.patch.object(stage.subprocess, "Popen", Proc):
            with self.assertRaises(SystemExit) as e:
                with stage.hold_texture_pack(pack):
                    pass
        self.assertIn("no published texture pack", str(e.exception.code))

    def test_no_texture_pack_no_hold(self):
        pack = mock.Mock()
        pack.vita.texture_pack = None
        with stage.hold_texture_pack(pack) as held:
            self.assertIsNone(held)


class FakeConsole:
    """A console's ux0: in memory, with the parts of Radical's tools/vita-console/device.Console that console_send and
    device.publish use. hash() is the agent's: every file under a folder, its size and SHA-256. corrupt names files
    whose first upload lands damaged. app is what perf names ("none": no app); a quit clears it unless stuck.
    fail_rename: {(a, b): "before" | "after"}: the connection is lost before or after that rename lands, once."""

    def __init__(self, free=4 << 30, corrupt=()):
        self.host, self.files, self.dirs, self.free = CONSOLE, {}, set(), free
        self.corrupt, self.puts, self.hashed = set(corrupt), [], 0
        self.app, self.stuck, self.fail_rename, self.commands = "none", False, {}, []

    def get_or_none(self, p):
        return self.files.get(p)

    def df(self, device):
        return 64 << 30, self.free, "fake"

    def put_bytes(self, data, p):
        self.files[p] = bytes(data)

    def put(self, src, p, blocksize=0):
        data = Path(src).read_bytes()
        name = p.rsplit("/", 1)[1]
        if name in self.corrupt:
            self.corrupt.discard(name)
            data = bytes(len(data))
        self.puts.append(p)
        self.files[p] = data

    def mkdirs(self, p):
        dev, _, rest = p.partition(":")
        parts = rest.split("/")
        for i in range(1, len(parts) + 1):
            self.dirs.add(dev + ":" + "/".join(parts[:i]))

    def under(self, folder):
        return {k: v for k, v in self.files.items() if k.startswith(folder + "/")}

    def hash(self, folder, seconds=None, progress=None):
        self.hashed += 1
        return ({k[len(folder) + 1:]: (len(v), hashlib.sha256(v).hexdigest()) for k, v in self.under(folder).items()},
                [], 0.1)

    def remove(self, p):
        if p not in self.files:
            raise stage.staging.ftplib.error_perm("550 no such file")
        del self.files[p]

    def rmdir(self, p):
        assert not self.under(p), p
        self.dirs.discard(p)

    def remove_tree(self, folder):
        stage.console_device().remove_tree(self, folder)

    def exists(self, p):
        return p in self.dirs or p in self.files or bool(self.under(p))

    def rename(self, a, b):
        how = self.fail_rename.pop((a, b), None)
        if how == "before":
            raise EOFError("connection lost before the rename")
        assert self.exists(a) and not self.exists(b), f"rename {a} onto {b}"
        if a in self.files:
            self.files[b] = self.files.pop(a)
        for k in list(self.under(a)):
            self.files[b + k[len(a):]] = self.files.pop(k)
        self.dirs = {b + d[len(a):] if d == a or d.startswith(a + "/") else d for d in self.dirs}
        if how == "after":
            raise EOFError("the reply was lost after the rename")

    def listing(self, folder):
        if not self.exists(folder) or folder in self.files:
            return None
        names = {}
        for k in list(self.files) + list(self.dirs):
            if k.startswith(folder + "/"):
                rest = k[len(folder) + 1:]
                first = rest.split("/", 1)[0]
                is_dir = "/" in rest or k in self.dirs
                size = len(self.files[k]) if k in self.files and "/" not in rest else 0
                old = names.get(first, (False, 0))
                names[first] = (old[0] or is_dir, size or old[1])
        return [(n, d, s) for n, (d, s) in names.items()]

    def cmd(self, chain, timeout=10):
        self.commands.append(chain)
        if chain.startswith("quit") and not self.stuck:
            self.app = "none"
        return f"app: {self.app}\n" if chain == "perf" else ""

    def awake(self):
        pass

    def close(self):
        pass


class ConsoleCase(unittest.TestCase):
    REMOTE = property(lambda self: f"{stage.PORT_DEST}/Data")  # the local config is read when a test runs
    DEST = "ux0:radical-data/t2d/Data"

    def setUp(self):
        p = mock.patch.object(stage.staging.time, "sleep", lambda s: None)  # device.quit_all waits for perf
        p.start()
        self.addCleanup(p.stop)
        self.src = fresh("console-src")
        (self.src / "sub").mkdir()
        (self.src / "a.bin").write_bytes(b"alpha" * 100)
        (self.src / "sub" / "b.bin").write_bytes(b"beta" * 100)
        self.files = [(self.src / "a.bin", "a.bin"), (self.src / "sub" / "b.bin", "sub/b.bin")]
        self.digest = stage.staging.manifest(self.files)["digest"]

    def versions(self, c):
        return {k.split("/")[2] for k in c.files if k.split("/")[2].startswith("Data.v-")}


class Console(ConsoleCase):
    """--console: the same manifest, checked by the agent's hashes on the console; published by Radical's
    device.publish (journalled renames)."""

    def test_console_path(self):
        self.assertEqual(stage.console_path(self.REMOTE), self.DEST)
        self.assertEqual(stage.console_path(stage.SCHEMAS_DEST), "ux0:radical-data/typetrees")

    def test_send_verifies_then_publishes(self):
        c = FakeConsole()
        stage.console_send(c, self.files, self.REMOTE, False)
        self.assertEqual(c.files[f"{self.DEST}/a.bin"], b"alpha" * 100)
        self.assertEqual(c.files[f"{self.DEST}/{stage.staging.RECORD}"], (self.digest + "\n").encode())
        owner = json.loads(c.files[f"{self.DEST}/{stage.console_device().OWNER_FILE}"])
        self.assertEqual(owner, {"owner": stage.CONSOLE_OWNER, "digest": self.digest})
        self.assertFalse([k for k in c.files if ".tmp-console" in k])
        self.assertFalse([k for k in c.files if k.startswith(stage.console_device().JOURNAL + "/")])
        self.assertEqual(c.hashed, 1)
        # Already there: nothing sent, nothing hashed.
        c.puts.clear()
        stage.console_send(c, self.files, self.REMOTE, False)
        self.assertEqual((c.puts, c.hashed), ([], 1))

    def test_damaged_upload_sent_again(self):
        c = FakeConsole(corrupt={"b.bin"})
        stage.console_send(c, self.files, self.REMOTE, False)
        self.assertEqual(c.files[f"{self.DEST}/sub/b.bin"], b"beta" * 100)
        self.assertEqual(c.hashed, 2)

    def test_extra_file_removed_and_refused_twice(self):
        c = FakeConsole()
        tmp = f"{self.DEST}.v-{self.digest[:16]}.tmp-console"
        c.files[f"{tmp}/stray.bin"] = b"x"  # left by an earlier, interrupted staging
        stage.console_send(c, self.files, self.REMOTE, False)
        self.assertNotIn(f"{self.DEST}/stray.bin", c.files)
        # A copy that stays wrong replaces nothing and is removed.
        c2 = FakeConsole(corrupt={"a.bin"})
        c2.put_orig = c2.put
        c2.put = lambda src, p, blocksize=0: (c2.corrupt.add("a.bin"), c2.put_orig(src, p))
        with self.assertRaises(SystemExit):
            stage.console_send(c2, self.files, self.REMOTE, False)
        self.assertFalse(c2.exists(self.DEST))
        self.assertFalse([k for k in c2.files if ".tmp-console" in k])

    def test_no_room_sends_nothing(self):
        c = FakeConsole(free=100 << 20)
        with self.assertRaises(SystemExit) as e:
            stage.console_send(c, self.files, self.REMOTE, False)
        self.assertIn("not enough room", str(e.exception))
        self.assertEqual(c.files, {})

    def test_new_version_keeps_the_newest(self):
        c = FakeConsole()
        stage.console_send(c, self.files, self.REMOTE, False)
        (self.src / "a.bin").write_bytes(b"ALPHA" * 100)
        stage.console_send(c, self.files, self.REMOTE, False, keep=2)
        self.assertEqual(c.files[f"{self.DEST}/a.bin"], b"ALPHA" * 100)
        aside = f"{self.DEST}.v-{self.digest[:16]}"
        self.assertEqual(c.files[f"{aside}/a.bin"], b"alpha" * 100)
        self.assertIn(f"{aside}/{stage.console_device().RETIRED_FILE}", c.files)
        c.files[f"{aside}/{stage.console_device().RETIRED_FILE}"] = b"1.000\n"  # the oldest, whatever the clock says
        (self.src / "a.bin").write_bytes(b"third" * 100)
        stage.console_send(c, self.files, self.REMOTE, False, keep=2)
        self.assertFalse(c.exists(aside))  # the oldest went; the one before the new one stays
        self.assertEqual(len(self.versions(c)), 1)
        stage.console_send(c, [(self.src / "a.bin", "a.bin")], self.REMOTE, False, keep=1)
        self.assertEqual({k.split("/")[2] for k in c.files if k.startswith("ux0:radical-data/")}, {"Data"})


class ConsolePublishing(ConsoleCase):
    """Review findings 2 and 4: an interrupted publish is settled from what is on the console; nothing is published
    while an app runs or a run's marker is left; --keep prunes only this stager's verified versions."""

    def staged_twice(self, c):
        stage.console_send(c, self.files, self.REMOTE, False)
        (self.src / "a.bin").write_bytes(b"ALPHA" * 100)
        new = stage.staging.manifest(self.files)["digest"]
        return new, f"{self.DEST}.v-{new[:16]}.tmp-console", f"{self.DEST}.v-{self.digest[:16]}"

    def test_lost_rename_replies(self):
        for which in ("aside", "in place"):
            for how in ("before", "after"):
                with self.subTest(rename=which, lost=how):
                    self.setUp()
                    c = FakeConsole()
                    new, tmp, aside = self.staged_twice(c)
                    c.fail_rename = {(self.DEST, aside) if which == "aside" else (tmp, self.DEST): how}
                    stage.console_send(c, self.files, self.REMOTE, False)
                    self.assertEqual(c.files[f"{self.DEST}/{stage.staging.RECORD}"], (new + "\n").encode())
                    self.assertEqual(c.files[f"{aside}/a.bin"], b"alpha" * 100)
                    self.assertFalse(c.exists(tmp))

    def test_cut_between_renames_is_settled_by_the_next_staging(self):
        c = FakeConsole()
        new, tmp, aside = self.staged_twice(c)
        device = stage.console_device()
        real = device.settle_intent
        with mock.patch.object(device, "settle_intent", side_effect=KeyboardInterrupt):
            c.fail_rename = {(tmp, self.DEST): "before"}
            with self.assertRaises(KeyboardInterrupt):  # killed after the first rename
                stage.console_send(c, self.files, self.REMOTE, False)
        self.assertFalse(c.exists(self.DEST))  # nothing at the configured path ...
        self.assertTrue([k for k in c.files if k.startswith(device.JOURNAL + "/")])  # ... but the intent says why
        self.assertIs(device.settle_intent, real)
        device.reconcile(c)  # what main() and every console run do first
        self.assertEqual(c.files[f"{self.DEST}/{stage.staging.RECORD}"], (new + "\n").encode())
        self.assertFalse([k for k in c.files if k.startswith(device.JOURNAL + "/")])

    def test_running_app_blocks_publishing(self):
        c = FakeConsole()
        new, tmp, aside = self.staged_twice(c)
        c.app = "TNFR00001 T2D: NO FATE (Radical)"
        with self.assertRaises(SystemExit) as e:
            stage.console_send(c, self.files, self.REMOTE, False)
        self.assertIn("TNFR00001", str(e.exception))
        self.assertEqual(c.files[f"{self.DEST}/{stage.staging.RECORD}"], (self.digest + "\n").encode())
        self.assertTrue(c.exists(tmp))  # verified and kept: the next staging publishes it
        c.app = "none"
        c.puts.clear()
        stage.console_send(c, self.files, self.REMOTE, False)
        self.assertEqual(c.files[f"{self.DEST}/{stage.staging.RECORD}"], (new + "\n").encode())
        self.assertEqual(c.puts, [])  # resumed: nothing sent again

    def test_run_marker_must_settle(self):
        c = FakeConsole()
        new, tmp, aside = self.staged_twice(c)
        device = stage.console_device()
        device.mark_run(c, "TNFR00001", "run-1")  # a run cut short by an FTP reset
        c.app, c.stuck = "none", True  # perf shows nothing (paused?), and a quit can't be confirmed...
        real = c.cmd
        c.cmd = lambda chain, timeout=10: "app: TNFR00001 T2D\n" if chain == "perf" else real(chain, timeout)
        with self.assertRaises(SystemExit):
            stage.console_send(c, self.files, self.REMOTE, False)
        self.assertEqual(c.files[f"{self.DEST}/{stage.staging.RECORD}"], (self.digest + "\n").encode())
        c.cmd, c.stuck = real, False
        stage.console_send(c, self.files, self.REMOTE, False)
        self.assertNotIn(f"{device.RUNS}/TNFR00001", c.files)
        self.assertEqual(c.files[f"{self.DEST}/{stage.staging.RECORD}"], (new + "\n").encode())

    def test_keep_prunes_only_this_stagers(self):
        c = FakeConsole()
        device = stage.console_device()
        foreign = f"{self.DEST}.v-{'f' * 16}"
        c.files[f"{foreign}/x.bin"] = b"someone else's"
        unmarked = f"{self.DEST}.v-{'e' * 16}"  # staged before stager markers: its record, no marker
        c.files[f"{unmarked}/{stage.staging.RECORD}"] = ("e" * 64 + "\n").encode()
        stage.console_send(c, self.files, self.REMOTE, False, keep=1)
        (self.src / "a.bin").write_bytes(b"ALPHA" * 100)
        stage.console_send(c, self.files, self.REMOTE, False, keep=1)
        self.assertTrue(c.exists(foreign) and c.exists(unmarked))
        self.assertFalse(c.exists(f"{self.DEST}.v-{self.digest[:16]}"))  # ours, verified, beyond --keep
        self.assertEqual(json.loads(c.files[f"{self.DEST}/{device.OWNER_FILE}"])["owner"], stage.CONSOLE_OWNER)


def make_valid_schema(version):
    """Minimal valid RTTS v1 schema (Radical's tools/typetrees/gen_schema.py) for `version`."""
    def wstr(s):
        b = s.encode("utf-8")
        return struct.pack("<I", len(b)) + b

    strings = ["", "Object", "int", "m_Data"]
    out = bytearray(b"RTTS" + struct.pack("<I", 1))
    out += wstr(version) + wstr("synthetic test schema")
    out += struct.pack("<I", len(strings))
    for s in strings:
        out += wstr(s)
    out += struct.pack("<I", 1) + struct.pack("<II", 0, 1)  # 1 common string
    out += struct.pack("<I", 1)  # 1 class
    out += struct.pack("<iIIIQI", 1, 1, 0, 0, 0, 1)  # class 1 ("Object"), 1 node
    out += struct.pack("<BBhIIiI", 0, 0, 1, 2, 3, 4, 0)  # 20-byte node
    return bytes(out)


class ConsoleCommandLine(unittest.TestCase):
    """Review findings 1, 7 and 8: the host is checked and bound to its lock before the wrapper; paths go to it
    resolved; a dry run stays local."""

    def args(self, *extra):
        return ["--console", CONSOLE, *extra]

    def test_refused_hosts_take_no_lock(self):
        with mock.patch.object(stage.subprocess, "run", side_effect=AssertionError("wrapper ran")), \
                mock.patch.dict(stage.os.environ, {"RUB_LOCKS": "", "RADICAL_LOCKS": ""}):
            for host in (OTHER_CONSOLE, "192.0.2.1", VITA_HOST):
                with self.subTest(host=host), self.assertRaises(SystemExit) as e:
                    stage.main(["--console", host, "--dry-run"])
                self.assertIn("refusing console", str(e.exception.code))

    def test_no_local_config_refuses_every_host(self):
        """Without a local config there is no console to drive and no Vita host: both stop before a lock or ssh."""
        with mock.patch.object(stage.subprocess, "run", side_effect=AssertionError("wrapper ran")), \
                mock.patch.object(stage.subprocess, "Popen", side_effect=AssertionError("ssh ran")), \
                mock.patch.dict(stage.os.environ, {"RUB_LOCKS": "", "RADICAL_LOCKS": "",
                                                   "RADICAL_LOCAL_CONFIG": str(OUT / "no-such-config.json")}):
            with self.assertRaises(SystemExit) as e:
                stage.main(["--console", CONSOLE, "--dry-run"])
            self.assertIn("refusing console", str(e.exception.code))
            for f in (stage.vita_host, stage.ux0):
                with self.subTest(f=f.__name__), self.assertRaises(SystemExit) as e:
                    f()
                self.assertIn("local config", str(e.exception.code))

    def test_vita_host_from_the_local_config(self):
        self.assertEqual(stage.vita_host(), VITA_HOST)
        self.assertEqual(stage.UX0, f"{VITA_ROOT}/data/Vita3K/ux0")
        self.assertEqual(stage.radical_dir(), f"{VITA_ROOT}/radical")

    def test_wrapper_gets_the_hosts_lock_and_absolute_paths(self):
        calls = []
        rel = Path("work/tests/stage-data/rel-schemas")
        rel.mkdir(parents=True, exist_ok=True)
        for v in stage.SCHEMAS:
            (rel / f"{v}.bin").write_bytes(make_valid_schema(v))

        def fake_run(cmd, cwd=None, env=None):
            calls.append((cmd, env))
            return subprocess.CompletedProcess(cmd, 0)
        with mock.patch.object(stage.subprocess, "run", fake_run), \
                mock.patch.object(stage.locate, "radical", return_value=stage.RADICAL), \
                mock.patch.object(stage.build, "check_game", return_value=mock.Mock(build="b")), \
                mock.patch.object(stage, "data_files", return_value=[]), \
                mock.patch.object(stage.build, "install_root", return_value=Path("C:/game")), \
                mock.patch.dict(stage.os.environ, {"RUB_LOCKS": "", "RADICAL_LOCKS": "",
                                                   "VITA_DEVICE_LOCK": "C:/elsewhere/another-console.lock"}):
            stage.main(self.args("--schemas", str(rel), "--game", "rel-game", "--texture-pack", "tp/manifest.bin",
                                 "--no-texture-pack"))
        self.assertEqual(len(calls), 2)  # data, schemas
        # The host's own lock file, as Radical binds it (the local config's lock for CONSOLE), whatever
        # VITA_DEVICE_LOCK said; taken through Radical's own lock.py, not another checkout's.
        want_lock = stage.console_device().lock_file(CONSOLE)
        self.assertEqual(want_lock, OUT / "locks" / "console-a.lock")
        for cmd, env in calls:
            self.assertEqual(Path(env["VITA_DEVICE_LOCK"]), want_lock)
            self.assertEqual(Path(cmd[2]), stage.RADICAL / "tools" / "vita-console" / "lock.py")
            self.assertEqual(cmd[3:5], ["run", "vita-device"])
            inner = cmd[cmd.index("--") + 1:]
            for opt, want in (("--schemas", rel), ("--game", Path("rel-game")), ("--texture-pack", Path("tp/manifest.bin"))):
                got = Path(inner[inner.index(opt) + 1])
                self.assertTrue(got.is_absolute(), (opt, got))
                self.assertEqual(got, want.resolve())
            self.assertIn("--no-texture-pack", inner)

    def test_console_validates_pack_before_taking_lock(self):
        # A missing or invalid texture pack must fail locally BEFORE spawning any locked per-part upload
        # (so data and schemas aren't uploaded and published before the pack is checked).
        schemas = fresh("console-schemas-badpack")
        for v in stage.SCHEMAS:
            (schemas / f"{v}.bin").write_bytes(make_valid_schema(v))
        with mock.patch.object(stage.subprocess, "run", side_effect=AssertionError("wrapper ran before validation")), \
                mock.patch.object(stage.locate, "radical", return_value=stage.RADICAL), \
                mock.patch.object(stage.build, "check_game", return_value=mock.Mock(build="b")), \
                mock.patch.object(stage, "data_files", return_value=[]), \
                mock.patch.object(stage.build, "install_root", return_value=Path("C:/game")), \
                mock.patch.dict(stage.os.environ, {"RUB_LOCKS": "", "RADICAL_LOCKS": ""}):
            with self.assertRaises(SystemExit) as e:
                stage.main(self.args("--schemas", str(schemas), "--game", "C:/game/x",
                                     "--texture-pack", str(schemas / "missing-manifest.bin")))
        self.assertIn("no texture pack", str(e.exception.code))

    def test_console_validates_corrupt_schema_before_taking_lock(self):
        # Corrupt or mismatched schema files must be refused locally BEFORE taking any lock or uploading anything.
        valid_first = make_valid_schema(stage.SCHEMAS[0])
        cases = [
            ("garbage", b"schema", "not an RTTS schema"),
            ("wrong-version", make_valid_schema(stage.SCHEMAS[1]), "schema Unity version"),
            ("truncated", valid_first[:-10], "bad node count"),
            ("trailing", valid_first + b"\x00", "trailing byte"),
        ]
        for label, bad_bytes, want_msg in cases:
            with self.subTest(case=label):
                schemas = fresh(f"console-schemas-corrupt-{label}")
                (schemas / f"{stage.SCHEMAS[0]}.bin").write_bytes(bad_bytes)
                for v in stage.SCHEMAS[1:]:
                    (schemas / f"{v}.bin").write_bytes(make_valid_schema(v))
                with mock.patch.object(stage.subprocess, "run", side_effect=AssertionError("wrapper ran before schema validation")), \
                        mock.patch.object(stage.locate, "radical", return_value=stage.RADICAL), \
                        mock.patch.object(stage.build, "check_game", return_value=mock.Mock(build="b")), \
                        mock.patch.object(stage, "data_files", return_value=[]), \
                        mock.patch.object(stage.build, "install_root", return_value=Path("C:/game")), \
                        mock.patch.dict(stage.os.environ, {"RUB_LOCKS": "", "RADICAL_LOCKS": ""}):
                    with self.assertRaises(SystemExit) as e:
                        stage.main(self.args("--schemas", str(schemas), "--game", "C:/game/x", "--no-texture-pack"))
                self.assertIn(want_msg, str(e.exception.code))

    def test_dry_run_stays_local(self):
        device = stage.console_device()
        schemas = fresh("console-schemas")
        for v in stage.SCHEMAS:
            (schemas / f"{v}.bin").write_bytes(make_valid_schema(v))
        with mock.patch.object(stage.subprocess, "run", side_effect=AssertionError("wrapper ran")), \
                mock.patch.object(device, "Console", side_effect=AssertionError("connected")), \
                mock.patch.object(stage, "console_send") as dry, \
                mock.patch.object(stage.locate, "radical", return_value=stage.RADICAL), \
                mock.patch.object(stage.build, "check_game", return_value=mock.Mock(build="b")), \
                mock.patch.object(stage, "data_files", return_value=[]), \
                mock.patch.object(stage.build, "install_root", return_value=Path("C:/game")), \
                mock.patch.dict(stage.os.environ, {"RUB_LOCKS": "", "RADICAL_LOCKS": ""}):
            stage.main(self.args("--dry-run", "--no-texture-pack", "--game", "C:/game/x", "--schemas", str(schemas)))
        self.assertEqual(dry.call_count, 2)  # data and schemas, listed locally
        self.assertTrue(all(call.args[0] is None and call.args[3] for call in dry.call_args_list))  # dry_run

    def test_probe_only_with_a_console_dry_run(self):
        for argv in (["--probe"], self.args("--probe")):
            with self.subTest(argv=argv), self.assertRaises(SystemExit):
                stage.main(argv)


if __name__ == "__main__":
    unittest.main()
