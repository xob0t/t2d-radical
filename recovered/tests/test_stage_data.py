"""Tests for scripts/vita/stage_data.py's destinations, manifest and publication, on synthetic files only. Nothing is
sent: ssh is replaced, and green's verify step runs here on a local folder.

    python -I -m unittest discover -s recovered/tests -v

- Destinations: only ux0:radical-data/t2d/... (vita.data, matched whole by Radical's pack pattern) and
  radical-data/typetrees; ux0:data/..., another port's folder, "..", a trailing newline or a path that isn't
  normalized are refused before anything is read.
- The manifest names every file with its size and SHA-256; VERIFY (green's check) passes the exact copy and refuses a
  missing, extra, changed or same-size-changed file.
- send() unpacks into a version folder of its own, verifies it, and only then replaces the destination's link, all
  under the destination's lock; a copy that doesn't verify replaces nothing.
- The texture pack: vita.texture_pack must be a file path inside ux0:radical-data/t2d/; the files sent are the
  manifest (under the name vita.texture_pack gives it) and exactly the pages it lists, each a regular file of the
  manifest's size, from a pack whose report.json names the checked build; a page whose SHA-256 isn't the manifest's
  stops send() before anything is sent.
- Page groups (format 4) are read with the engine's checks: a group with a page twice or out of order, no pages, more
  pages than the pack, or a bad name is refused before anything is sent (radical#30 review finding 6).
- The manifest is read once: the pages sent are those its bytes list, report.json must record the SHA-256 of those
  bytes, and a manifest file changed after it was parsed stops send() (review finding 5).
- Destinations apart: vita.data and vita.texture_pack (and the schemas) may not be one folder, one inside the other, or
  one in the other's versions; main() refuses before the game is read (finding 6).
- Versions a run holds: the publish deletes old versions only when an exclusive flock on their .hold can be had at
  once; hold_texture_pack holds the version the link names and gives the run its own folder and manifest SHA-256
  (finding 1).

Needs Radical (RADICAL_ROOT or ../radical), as the tool does. Everything is written under work/tests/stage-data.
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
        self.m = stage.manifest(self.files)

    def copy(self):
        d = fresh("copy")
        for f, name in self.files:
            (d / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, d / name)
        (d / stage.MANIFEST).write_text(json.dumps(self.m), encoding="utf-8")
        return d

    def verify(self, d):
        return subprocess.run([sys.executable, "-I", "-c", stage.VERIFY, str(d)], capture_output=True, text=True)

    def test_manifest(self):
        self.assertEqual([e["name"] for e in self.m["files"]], ["a.bin", "sub/b.bin"])
        self.assertEqual(self.m["files"][0]["size"], 5)
        other = stage.manifest([(self.src / "a.bin", "a.bin")])
        self.assertNotEqual(other["digest"], self.m["digest"])

    def test_verify_exact_copy(self):
        d = self.copy()
        r = self.verify(d)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((d / stage.RECORD).read_text().strip(), self.m["digest"])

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
                self.assertFalse((d / stage.RECORD).exists())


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


def write_pack(d, pages, build="Steam build 24040403", groups=None):
    """A texture pack in Radical's manifest format 3 (its tools/texture-pack/manifest.py reads it): the pages as
    (name, bytes), RGBA 4444 of 4x4 texels each, no passes and no sources; and report.json naming the build. With
    groups ((name bytes, page indices)), format 4 with those groups."""
    version = 3 if groups is None else 4
    data = b"RDTXPACK" + struct.pack("<IIIII", version, 0, len(pages), 0, 0)
    if groups is not None:
        data += struct.pack("<I", len(groups))
    for name, body in pages:
        n = name.encode("ascii")
        data += struct.pack("<H", len(n)) + n + struct.pack("<HHB3xI", 4, 4, 1, len(body))
        data += hashlib.sha256(body).digest()
        (d / name).write_bytes(body)
    for name, members in groups or ():
        data += struct.pack("<H", len(name)) + name + struct.pack("<I", len(members))
        data += struct.pack(f"<{len(members)}H", *members)
    (d / "manifest.bin").write_bytes(data)
    (d / "report.json").write_text(json.dumps({"build": build, "manifest_sha256": hashlib.sha256(data).hexdigest()}),
                                   encoding="utf-8")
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
        m = write_pack(d, [("p000.bin", b"a" * 32), ("p001.bin", b"b" * 32)])
        (d / "memory.md").write_text("not a page", encoding="utf-8")
        files, want = stage.texture_pack_files(m, "manifest.bin", self.BUILD)
        self.assertEqual([n for _, n in files], ["manifest.bin", "p000.bin", "p001.bin"])
        self.assertEqual(want, {"manifest.bin": hashlib.sha256(m.read_bytes()).hexdigest(),
                                "p000.bin": hashlib.sha256(b"a" * 32).hexdigest(),
                                "p001.bin": hashlib.sha256(b"b" * 32).hexdigest()})

    def test_files_refused(self):
        d = fresh("tp-build")
        m = write_pack(d, [("p000.bin", b"a" * 32)], build="Steam build 1")
        self.assertIn("built for", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD))
        d = fresh("tp-size")
        m = write_pack(d, [("p000.bin", b"a" * 32)])
        (d / "p000.bin").write_bytes(b"a" * 31)
        self.assertIn("the manifest says", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD))
        d = fresh("tp-missing")
        m = write_pack(d, [("p000.bin", b"a" * 32)])
        (d / "p000.bin").unlink()
        with self.assertRaises((SystemExit, FileNotFoundError)):
            stage.texture_pack_files(m, "manifest.bin", self.BUILD)
        d = fresh("tp-report")
        m = write_pack(d, [("p000.bin", b"a" * 32)])
        (d / "report.json").unlink()
        self.assertIn("report.json", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD))
        d = fresh("tp-name")
        m = write_pack(d, [("manifest.bin", b"a" * 32)])
        self.assertIn("page name", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD))
        self.assertIn("no texture pack", self.exits(stage.texture_pack_files, d / "nothing.bin", "manifest.bin",
                                                    self.BUILD))

    def test_groups(self):
        two = [("p000.bin", b"a" * 32), ("p001.bin", b"b" * 32)]
        d = fresh("tp-groups")
        files, _ = stage.texture_pack_files(write_pack(d, two, groups=[(b"set-0", [0, 1]), (b"lang-JP", [1])]),
                                            "manifest.bin", self.BUILD)
        self.assertEqual([n for _, n in files], ["manifest.bin", "p000.bin", "p001.bin"])
        for k, bad in enumerate(([(b"set-0", [0, 0])], [(b"set-0", [1, 0])], [(b"set-0", [])], [(b"set-0", [0, 1, 1])],
                                 [(b"set 0", [0])], [(b"", [0])], [(b"x" * 65, [0])], [(b"set-0", [2])])):
            with self.subTest(groups=bad):
                d = fresh(f"tp-groups-bad-{k}")
                self.assertIn("not a texture pack manifest Radical's tools read",
                              self.exits(stage.texture_pack_files, write_pack(d, two, groups=bad), "manifest.bin",
                                         self.BUILD))

    def test_changed_page_stops_send(self):
        d = fresh("tp-sha")
        m = write_pack(d, [("p000.bin", b"a" * 32)])
        files, want = stage.texture_pack_files(m, "manifest.bin", self.BUILD)
        (d / "p000.bin").write_bytes(b"c" * 32)  # same size, other bytes

        def ssh(*a, **k):
            raise AssertionError("nothing may be sent")

        with mock.patch.object(stage, "ssh", ssh):
            self.assertIn("its manifest gives", self.exits(stage.send, files, f"{stage.PORT_DEST}/texture-pack",
                                                            dry_run=False, expect=want))


def write_pack5(d, pages, build="Steam build 24040403"):
    """A format 5 pack: pages as (name, width, height, texels, file bytes, codec), RGBA 4444, one group of them all."""
    data = b"RDTXPACK" + struct.pack("<IIIIII", 5, 0, len(pages), 0, 0, 1)
    for name, w, h, texels, body, codec in pages:
        n = name.encode("ascii")
        data += struct.pack("<H", len(n)) + n + struct.pack("<HHBBHII", w, h, 1, codec, 0, len(texels), len(body))
        data += hashlib.sha256(body).digest()
        (d / name).write_bytes(body)
    data += struct.pack("<H", 3) + b"all" + struct.pack("<I", len(pages)) + struct.pack(f"<{len(pages)}H",
                                                                                       *range(len(pages)))
    (d / "manifest.bin").write_bytes(data)
    (d / "report.json").write_text(json.dumps({"build": build, "manifest_sha256": hashlib.sha256(data).hexdigest()}),
                                   encoding="utf-8")
    return d / "manifest.bin"


class Formats(unittest.TestCase):
    """Review of t2d-radical#9: a VPK always finds a pack it reads (finding 1), and the stager refuses every pack
    Radical refuses (finding 2)."""
    BUILD = "Steam build 24040403"

    def exits(self, f, *args, **kw):
        with self.assertRaises(SystemExit) as e:
            f(*args, **kw)
        return str(e.exception.code)

    def test_endpoint_format(self):
        p = stage.PORT_DEST
        self.assertEqual(stage.endpoint_format(f"{p}/texture-pack-f5"), 5)
        self.assertEqual(stage.endpoint_format(f"{p}/texture-pack-f12"), 12)
        for none in (f"{p}/texture-pack", f"{p}/texture-pack.f5", f"{p}/texture-pack-f05", f"{p}/texture-pack-f",
                     f"{p}/-f5", None):
            with self.subTest(remote=none):
                self.assertIsNone(stage.endpoint_format(none))

    def test_format_must_be_the_destinations(self):
        texels = bytes(32)
        d = fresh("tp-f5")
        m = write_pack5(d, [("p000.bin", 4, 4, texels, texels, 0)])
        files, _ = stage.texture_pack_files(m, "manifest.bin", self.BUILD, 5)
        self.assertEqual([n for _, n in files], ["manifest.bin", "p000.bin"])
        self.assertIn("for format 4", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 4))
        d = fresh("tp-f4")
        m = write_pack(d, [("p000.bin", b"a" * 32)], groups=[(b"all", [0])])
        self.assertIn("is manifest format 4, and its destination is for format 5",
                      self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 5))

    def test_main_refuses_a_folder_with_no_format(self):
        pack = mock.Mock()
        pack.vita.data = "ux0:radical-data/t2d/Data"
        pack.vita.texture_pack = "ux0:radical-data/t2d/texture-pack/manifest.bin"

        def check_game(*a, **k):
            raise AssertionError("the game was read")

        with mock.patch.object(stage.packs, "load", return_value=pack), \
                mock.patch.object(stage.build, "check_game", check_game), \
                mock.patch.object(stage, "send", side_effect=AssertionError("something was sent")):
            self.assertIn("names no manifest format", self.exits(stage.main, []))
            # --no-texture-pack leaves the pack alone, and needs no format: it goes on to the game's check.
            with self.assertRaises(AssertionError) as e:
                stage.main(["--no-texture-pack"])
            self.assertIn("the game was read", str(e.exception))

    def test_engine_checks(self):
        # A 3x1 page (6 bytes of RGBA 4444: 3 x 1 x 2), whose byte count is right but whose side isn't a power of
        # two: Radical refuses the manifest, and so does the stager.
        d = fresh("tp-3x1")
        m = write_pack5(d, [("p000.bin", 3, 1, bytes(6), bytes(6), 0)])
        self.assertIn("power of two", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 5))

    def test_lz4_pages_decode_to_their_size(self):
        try:
            import lz4.block
        except ImportError:
            self.skipTest("no lz4 package")
        texels = bytes(range(256)) * 2  # 16x16 RGBA 4444
        block = lz4.block.compress(texels, mode="high_compression", compression=12, store_size=False)
        d = fresh("tp-lz4-good")
        m = write_pack5(d, [("p000.bin", 16, 16, texels, block, 1)])
        stage.texture_pack_files(m, "manifest.bin", self.BUILD, 5)
        # A block whose digest the manifest declares, that decodes to fewer bytes than the page: the 16x16 page's
        # 512 bytes declared, a block of 496 given. Radical refuses it at its first draw; the stager before sending.
        short = lz4.block.compress(texels[:496], mode="high_compression", compression=12, store_size=False)
        d = fresh("tp-lz4-short")
        m = write_pack5(d, [("p000.bin", 16, 16, texels, short, 1)])
        self.assertIn("decodes to 496 bytes, not 512", self.exits(stage.texture_pack_files, m, "manifest.bin",
                                                                   self.BUILD, 5))
        d = fresh("tp-lz4-cut")
        m = write_pack5(d, [("p000.bin", 16, 16, texels, block[:-3], 1)])
        self.assertIn("does not decode", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 5))
        with mock.patch.object(stage.tp_manifest, "lz4_decoder", return_value=None):
            d = fresh("tp-lz4-nodecoder")
            m = write_pack5(d, [("p000.bin", 16, 16, texels, block, 1)])
            self.assertIn("no lz4 package", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 5))

    def test_size_on_the_open_file(self):
        texels = bytes(32)
        d = fresh("tp-size-open")
        m = write_pack5(d, [("p000.bin", 4, 4, texels, texels, 0)])
        (d / "p000.bin").write_bytes(texels + b"\0")
        self.assertIn("33 bytes, not 32", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD, 5))

    def test_hold_takes_the_vpks_folder(self):
        pack = mock.Mock()
        pack.vita.texture_pack = "ux0:radical-data/t2d/texture-pack-f5/manifest.bin"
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
        m = write_pack(d, [("p000.bin", b"a" * 32)])
        r = json.loads((d / "report.json").read_text(encoding="utf-8"))
        r["manifest_sha256"] = "0" * 64
        (d / "report.json").write_text(json.dumps(r), encoding="utf-8")
        self.assertIn("aren't one build", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD))
        del r["manifest_sha256"]
        (d / "report.json").write_text(json.dumps(r), encoding="utf-8")
        self.assertIn("aren't one build", self.exits(stage.texture_pack_files, m, "manifest.bin", self.BUILD))

    def test_manifest_changed_after_it_was_parsed_stops_send(self):
        d = fresh("tp-digest-swap")
        m = write_pack(d, [("p000.bin", b"a" * 32)])
        files, want = stage.texture_pack_files(m, "manifest.bin", self.BUILD)
        # Another manifest, of pages that are all there, in its place: the pages checked would be the old one's.
        other = fresh("tp-digest-other")
        m2 = write_pack(other, [("p000.bin", b"a" * 32), ("p001.bin", b"b" * 32)])
        (d / "manifest.bin").write_bytes(m2.read_bytes())
        (d / "p001.bin").write_bytes(b"b" * 32)

        def ssh(*a, **k):
            raise AssertionError("nothing may be sent")

        with mock.patch.object(stage, "ssh", ssh):
            self.assertIn("its manifest gives", self.exits(stage.send, files, f"{stage.PORT_DEST}/texture-pack",
                                                            dry_run=False, expect=want))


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


if __name__ == "__main__":
    unittest.main()
