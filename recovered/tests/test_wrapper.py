"""Tests for recovered/build.py (the wrapper around Radical's build.py) and scripts/locate.py. No game file is read and
Radical's pipeline isn't run past its option parsing.

    python -I -m unittest discover -s recovered/tests -v

- The wrapper refuses every spelling of --pack and --work, the = forms and every prefix argparse would once have taken
  (--pa, --wo=x, --p), before it looks for Radical; it passes everything else on, after a bare -- too.
- Radical's build.py itself takes no abbreviation (allow_abbrev=False), so an option the wrapper lets through can't
  become --pack or --work there.
- locate refuses a Radical whose tools/api.json is missing or has other versions, and one whose build/radical.exe is
  older than its sources; it reports which checkout it took.
- The pack's vita section names gc_time_slice_ms, which only Radical's pipeline 3 takes (its pack.py reads that section
  for a PC build too), so the pipeline API this repo checks is 3, and a pipeline 2 Radical is refused by its version.

Everything is written under work/tests/wrapper.
"""

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import locate  # noqa: E402
import importlib.util  # noqa: E402

# This repo's recovered/build.py, under a name of its own: `build` is Radical's tools/recovered/build.py in the
# other tests of this folder.
_spec = importlib.util.spec_from_file_location("t2d_recovered_wrapper", REPO / "recovered" / "build.py")
wrapper = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wrapper)

OUT = locate.WORK / "tests" / "wrapper"


def fresh(name):
    d = OUT / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    return d


class Reserved(unittest.TestCase):
    def test_refused_spellings(self):
        for a in ("--pack", "--pack=x", "--pac", "--pa", "--p", "--pa=x", "--work", "--work=x", "--wor", "--wo",
                  "--w", "--wo=C:\\elsewhere"):
            with self.subTest(a=a):
                self.assertEqual(wrapper.reserved(["repair", a, "x"]), [a])

    def test_passed_on(self):
        for args in (["--game", "x"], ["--recovered", "InControl"], ["--rewind-output", "x"], ["--arch", "x86"],
                     ["--config=Master"], ["repair", "link"], ["--game", "x", "--", "--pack"], ["-p"], ["--"],
                     ["--packs-are-not-options"], ["--working"]):
            with self.subTest(args=args):
                self.assertEqual(wrapper.reserved(args), [])

    def test_wrapper_exits_first(self):
        # Refused before Radical is even looked for.
        for a in ("--pa", "--wo=x", "--pack=x"):
            with self.subTest(a=a):
                with mock.patch.object(wrapper.locate, "radical", side_effect=AssertionError("looked for Radical")):
                    with self.assertRaises(SystemExit) as e:
                        wrapper.main(["repair", a])
                self.assertIn("set by this wrapper", str(e.exception))

    def test_command(self):
        cmd = wrapper.command(Path("R"), ["repair", "--recovered", "InControl"])
        self.assertEqual(cmd[3:7], ["--pack", str(wrapper.HERE), "--work", str(locate.WORK)])
        self.assertEqual(cmd[7:], ["repair", "--recovered", "InControl"])

    def test_radical_takes_no_abbreviations(self):
        # The pipeline found by locate (skipped if there is none here).
        try:
            root = locate.radical(exe=False)
        except SystemExit as e:
            self.skipTest(f"no Radical here ({e})")
        for a in (["--pa", "x"], ["--wo", "x"], ["--pac=x"]):
            with self.subTest(a=a):
                r = subprocess.run([sys.executable, "-I", str(root / "tools" / "recovered" / "build.py"), "tools", *a],
                                   capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("unrecognized arguments", r.stderr)


class Locate(unittest.TestCase):
    def fake_radical(self, name, api=None):
        root = fresh(name)
        (root / "tools" / "recovered").mkdir(parents=True)
        (root / "tools" / "recovered" / "build.py").write_text("", encoding="utf-8")
        if api is not None:
            (root / "tools" / "api.json").write_text(json.dumps(api), encoding="utf-8")
        return root

    def locate_in(self, root, **kw):
        with mock.patch.dict(os.environ, {"RADICAL_ROOT": str(root)}):
            return locate.radical(**kw)

    def test_api_versions(self):
        with self.assertRaises(SystemExit) as e:
            self.locate_in(self.fake_radical("no-api"), exe=False)
        self.assertIn("no tools/api.json", str(e.exception))
        old = self.fake_radical("old-api", {"pipeline": 1, "run_harness": 1})
        with self.assertRaises(SystemExit) as e:
            self.locate_in(old, exe=False)
        self.assertIn("pipeline API 1", str(e.exception))
        self.assertEqual(self.locate_in(old, needs=("run_harness",), exe=False), old.resolve())
        good = self.fake_radical("good-api", dict(locate.API))
        self.assertEqual(self.locate_in(good, needs=("pipeline", "run_harness"), exe=False), good.resolve())

    def test_pack_needs_pipeline_3(self):
        pack = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
        self.assertIn("gc_time_slice_ms", pack["vita"])
        self.assertGreaterEqual(locate.API["pipeline"], 3, "the pack's vita.gc_time_slice_ms needs Radical pipeline 3")
        old = self.fake_radical("pipeline-2", dict(locate.API, pipeline=2))
        with self.assertRaises(SystemExit) as e:
            self.locate_in(old, needs=("pipeline",), exe=False)
        self.assertIn("pipeline API 2; this repo is written for 3", str(e.exception))

    def test_stale_exe(self):
        root = self.fake_radical("stale", dict(locate.API))
        with self.assertRaises(SystemExit) as e:
            self.locate_in(root)
        self.assertIn("no ", str(e.exception))
        (root / "build").mkdir()
        (root / "build" / "radical.exe").write_bytes(b"MZ")
        (root / "runtime").mkdir()
        src = root / "runtime" / "x.cpp"
        src.write_text("", encoding="utf-8")
        t = (root / "build" / "radical.exe").stat().st_mtime
        os.utime(src, (t + 10, t + 10))
        ok, why = locate.exe_status(root)
        self.assertFalse(ok, why)
        with self.assertRaises(SystemExit) as e:
            self.locate_in(root)
        self.assertIn("older than", str(e.exception))
        os.utime(src, (t - 10, t - 10))
        self.assertTrue(locate.exe_status(root)[0])

    def test_real_radical_reported(self):
        try:
            root = locate.radical(exe=False)
        except SystemExit as e:
            self.skipTest(f"no Radical here ({e})")
        r = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import locate; "
                            "locate._reported.clear(); locate.radical(exe=False)", str(REPO / "scripts")],
                           capture_output=True, text=True, timeout=60, env=dict(os.environ, RADICAL_ROOT=str(root)))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"radical: {root} (git ", r.stderr)
        self.assertIn(f"pipeline API {locate.API['pipeline']}", r.stderr)


if __name__ == "__main__":
    unittest.main()
