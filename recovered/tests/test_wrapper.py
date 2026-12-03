"""Tests for recovered/build.py (the wrapper around Radical's build.py) and scripts/locate.py. No game file is read and
Radical's pipeline isn't run past its option parsing.

    python -I -m unittest discover -s recovered/tests -v

- The wrapper refuses every spelling of --pack and --work, the = forms and every prefix argparse would once have taken
  (--pa, --wo=x, --p), before it looks for Radical; it passes everything else on, after a bare -- too.
- Radical's build.py itself takes no abbreviation (allow_abbrev=False), so an option the wrapper lets through can't
  become --pack or --work there.
- locate refuses a Radical whose tools/api.json is missing or has other versions, and one whose build/radical.exe is
  older than its sources; it reports which checkout it took.
- The port needs Radical's pipeline 4 (store-agnostic build identity without steam_api64.dll checks, plus
  vita.gc_time_slice_ms from pipeline 3), so an older Radical (pipeline 3 or earlier) is refused by its version.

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
        old = self.fake_radical("old-api", {"pipeline": 1, "run_harness": 2})
        with self.assertRaises(SystemExit) as e:
            self.locate_in(old, exe=False)
        self.assertIn("pipeline API 1", str(e.exception))
        self.assertEqual(self.locate_in(old, needs=("run_harness",), exe=False), old.resolve())
        old_harness = self.fake_radical("old-harness", dict(locate.API, run_harness=1))
        with self.assertRaises(SystemExit) as e:
            self.locate_in(old_harness, needs=("run_harness",), exe=False)
        self.assertIn("run_harness API 1; this repo is written for 2", str(e.exception))
        good = self.fake_radical("good-api", dict(locate.API))
        self.assertEqual(self.locate_in(good, needs=("pipeline", "run_harness"), exe=False), good.resolve())

    def test_pack_needs_pipeline_4(self):
        pack = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
        self.assertIn("gc_time_slice_ms", pack["vita"])
        self.assertGreaterEqual(locate.API["pipeline"], 4, "this port needs Radical pipeline 4 (store-agnostic)")
        old = self.fake_radical("pipeline-3", dict(locate.API, pipeline=3))
        with self.assertRaises(SystemExit) as e:
            self.locate_in(old, needs=("pipeline",), exe=False)
        self.assertIn("pipeline API 3; this repo is written for 4", str(e.exception))

    def test_wrapper_needs_vita_target_8(self):
        """The game pack names vita.cg_programs: a Radical with pipeline 4 but a vita_target before 8 (no Cg program
        registry) is refused before the build runs, with the version in the message."""
        pack = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
        self.assertIn("cg_programs", pack["vita"])
        self.assertGreaterEqual(locate.API["vita_target"], 8)
        old = self.fake_radical("vita-target-7", dict(locate.API, vita_target=7))
        with mock.patch.dict(os.environ, {"RADICAL_ROOT": str(old)}), \
                mock.patch.object(wrapper.subprocess, "run", side_effect=AssertionError("ran")) as ran, \
                self.assertRaises(SystemExit) as e:
            wrapper.main(["repair"])
        self.assertIn("vita_target API 7; this repo is written for 8", str(e.exception))
        ran.assert_not_called()

    def test_pages_deploys_the_pinned_web_base(self):
        """web/app.js requires the base's cg/ (web-base-v3 on): the Pages workflow deploys the base release
        web/base-release.txt names, not the newest release, so an older or not-yet-matching base isn't deployed."""
        tag = (REPO / "web" / "base-release.txt").read_text(encoding="utf-8").strip()
        self.assertRegex(tag, r"^web-base-v[0-9]+$")
        self.assertGreaterEqual(int(tag.rsplit("v", 1)[1]), 3)
        workflow = (REPO / ".github" / "workflows" / "web-builder.yml").read_text(encoding="utf-8")
        self.assertIn("web/base-release.txt", workflow)
        self.assertNotIn("[0].tag_name", workflow)
        self.assertIn("cg/cg-programs.txt", (REPO / "web" / "app.js").read_text(encoding="utf-8"))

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


class CoverageSteamAppId(unittest.TestCase):
    """Shipped-binary coverage runs pass T2D's Steam App ID; recovered-build runs do not."""

    def load_with_stub_common(self, rel_path, mod_name):
        seen = []

        class StubCommon:
            EXE = Path("radical.exe")
            SCHEMAS = Path("schemas")
            WORK = locate.WORK
            MARKER = ".radical-coverage-output"

            @staticmethod
            def set_work(_p):
                pass

            @staticmethod
            def child_env(**extra):
                return dict(RADICAL_WINDOW="hidden", RADICAL_AUDIO="null", **{k: str(v) for k, v in extra.items()})

            @staticmethod
            def fresh_dir(p):
                p = Path(p)
                if p.exists():
                    shutil.rmtree(p)
                p.mkdir(parents=True)
                return p

            @staticmethod
            def run_radical(exe, game, work, schemas, frames, env, timeout=1800,
                            game_assembly=None, il2cpp_data=None, steam_appid=None):
                seen.append({"game_assembly": game_assembly, "il2cpp_data": il2cpp_data, "steam_appid": steam_appid})
                return 0

        class StubNrbf:
            pass

        with mock.patch.object(locate, "radical_tools", return_value=REPO), \
                mock.patch.dict(sys.modules, {"common": StubCommon, "nrbf": StubNrbf}):
            spec = importlib.util.spec_from_file_location(mod_name, REPO / rel_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        return mod, seen

    def test_run_levels_steam_appid(self):
        mod, seen = self.load_with_stub_common("coverage/run_levels.py", "t2d_cov_run_levels")
        work = fresh("cov-run-levels")
        shipped = mock.Mock(exe=Path("e"), game="g", schemas=Path("s"), game_assembly=None, il2cpp_data=None)
        recovered = mock.Mock(exe=Path("e"), game="g", schemas=Path("s"),
                              game_assembly=Path("GA.dll"), il2cpp_data=Path("data"))
        mod.run_radical(shipped, work, 10, {})
        mod.run_radical(recovered, work, 10, {})
        self.assertEqual(seen[0]["steam_appid"], 1718460)
        self.assertIsNone(seen[1]["steam_appid"])

    def test_save_test_steam_appid(self):
        mod, seen = self.load_with_stub_common("coverage/save_test.py", "t2d_cov_save_test")
        work = fresh("cov-save-test")
        shipped = mock.Mock(exe=Path("e"), game="g", schemas=Path("s"), game_assembly=None, il2cpp_data=None)
        recovered = mock.Mock(exe=Path("e"), game="g", schemas=Path("s"),
                              game_assembly=Path("GA.dll"), il2cpp_data=Path("data"))
        mod.run(shipped, work, "# script\n", [10], 20)
        mod.run(recovered, work, "# script\n", [10], 20)
        self.assertEqual(seen[0]["steam_appid"], 1718460)
        self.assertIsNone(seen[1]["steam_appid"])

    def test_harness_cases_steam_appid(self):
        mod, seen = self.load_with_stub_common("coverage/harness_cases.py", "t2d_cov_harness_cases")
        out = fresh("cov-harness")
        with mock.patch.object(mod, "CASES", {"allowed": "frame 30 call X Y\n"}), \
                mock.patch.object(sys, "argv", ["harness_cases.py", "--out", str(out)]), \
                mock.patch("sys.stdout"):
            mod.main()
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["steam_appid"], 1718460)


if __name__ == "__main__":
    unittest.main()
