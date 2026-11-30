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

Needs Radical (RADICAL_ROOT or ../radical), as the tool does. Everything is written under work/tests/stage-data.
"""

import importlib.util
import json
import shutil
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
            self.assertEqual(kinds[1], "lock", events)
            self.assertEqual(events[1][1], "stage-t2d-Data")
            published = [e for e in events if e[0] == "ssh" and "ln -sfn" in e[1]]
            if verify_ok:
                self.assertTrue(published, events)
                self.assertLess(kinds.index("run"), events.index(published[0]))
                self.assertLess(events.index(published[0]), kinds.index("unlock"))
            else:
                self.assertFalse(published, events)

    def test_publish_script(self):
        s = stage.publish_script(f"{stage.PORT_DEST}/Data", f"{stage.PORT_DEST}/Data.v-0123456789abcdef",
                                 f"{stage.PORT_DEST}/Data.v-0123456789abcdef.tmp-aa")
        self.assertIn("ln -sfn Data.v-0123456789abcdef", s)
        self.assertIn(f"mv -T {stage.PORT_DEST}/Data.link-new {stage.PORT_DEST}/Data", s)
        self.assertNotIn("rm -rf " + f"{stage.PORT_DEST}/Data;", s)


if __name__ == "__main__":
    unittest.main()
