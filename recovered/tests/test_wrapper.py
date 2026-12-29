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
- locate is Radical's tools/port_locate.py (port_helpers 1), loaded from the Radical found; the game pack names no
  repair engine, so it takes Radical's (tools/recovered/engine).
- Coverage: make-save and harness_cases.py give the TEST-ONLY call harness T2D's allowlist (RADICAL_TEST_CALLS_ALLOW,
  coverage/test-calls-allow.txt: the three SaveStats signatures); harness_cases.py also runs without one.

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
        # port_helpers is checked whatever a tool needs (Radical's port_locate.py), so the fakes carry this repo's.
        old = self.fake_radical("old-api", {"pipeline": 1, "run_harness": locate.API["run_harness"],
                                            "port_helpers": locate.API["port_helpers"]})
        with self.assertRaises(SystemExit) as e:
            self.locate_in(old, exe=False)
        self.assertIn("pipeline API 1", str(e.exception))
        self.assertEqual(self.locate_in(old, needs=("run_harness",), exe=False), old.resolve())
        old_harness = self.fake_radical("old-harness", dict(locate.API, run_harness=1))
        with self.assertRaises(SystemExit) as e:
            self.locate_in(old_harness, needs=("run_harness",), exe=False)
        self.assertIn(f"run_harness API 1; this repo is written for {locate.API['run_harness']}", str(e.exception))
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

    def test_wrapper_needs_vita_target_10(self):
        """The game pack names vita.cg_programs (vita_target 8), the Vita builds with dn2cpp alone (9), and the Vita
        host and the consoles come from Radical's local config (10): a Radical with pipeline 4 but an older vita_target
        is refused before the build runs, with the version in the message."""
        pack = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
        self.assertIn("cg_programs", pack["vita"])
        self.assertEqual(locate.API["vita_target"], 10)
        old = self.fake_radical("vita-target-9", dict(locate.API, vita_target=9))
        with mock.patch.dict(os.environ, {"RADICAL_ROOT": str(old)}), \
                mock.patch.object(wrapper.subprocess, "run", side_effect=AssertionError("ran")) as ran, \
                self.assertRaises(SystemExit) as e:
            wrapper.main(["repair"])
        self.assertIn("vita_target API 9; this repo is written for 10", str(e.exception))
        ran.assert_not_called()

    def test_port_helpers(self):
        """locate is Radical's port_locate.py, loaded from the Radical checkout it finds; the pack takes Radical's repair
        engine (no toolchain.engine), which port_helpers 1 brought."""
        self.assertEqual(locate.API["port_helpers"], 1)
        self.assertEqual(Path(locate.port_locate.__file__).name, "port_locate.py")
        self.assertIsInstance(locate.LOCATOR, locate.port_locate.Locator)
        pack = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))
        self.assertNotIn("engine", pack["toolchain"])
        self.assertNotIn("${T2D_PORT}/tools/downgrade/repairs\"", json.dumps(pack))
        old = self.fake_radical("no-port-helpers", {k: v for k, v in locate.API.items() if k != "port_helpers"})
        with self.assertRaises(SystemExit) as e:
            self.locate_in(old, needs=("port_helpers",), exe=False)
        self.assertIn("port_helpers API none; this repo is written for 1", str(e.exception))

    def test_env_aliases(self):
        """tools/port.py reads the checkouts' variables through locate: RADICAL and T2D_VITA_PORT are deprecated aliases,
        and an alias naming another checkout than the variable is an error."""
        a, b = fresh("alias-a"), fresh("alias-b")
        with mock.patch.dict(os.environ, {"RADICAL_ROOT": str(a), "RADICAL": str(b)}), self.assertRaises(SystemExit):
            locate.radical_env()
        with mock.patch.dict(os.environ, {"T2D_PORT": str(a), "T2D_VITA_PORT": str(a)}):
            self.assertEqual(locate.port_env(), (str(a), "T2D_PORT"))
        env = {k: v for k, v in os.environ.items() if k not in ("T2D_PORT", "T2D_VITA_PORT")}
        with mock.patch.dict(os.environ, dict(env, T2D_VITA_PORT=str(b)), clear=True), mock.patch("sys.stderr"):
            self.assertEqual(locate.port_env(), (str(b), "T2D_VITA_PORT"))

    def test_pages_deploys_the_pinned_web_base(self):
        """web/app.js requires the base's cg/ (v0.3.0 on): the Pages workflow deploys the base release
        web/base-release.txt names, not the newest release, so an older or not-yet-matching base isn't deployed."""
        tag = (REPO / "web" / "base-release.txt").read_text(encoding="utf-8").strip()
        self.assertRegex(tag, r"^v[0-9]+\.[0-9]+\.[0-9]+$")
        self.assertGreaterEqual(tuple(int(x) for x in tag[1:].split(".")), (0, 3, 0))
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
                            "locate.radical(exe=False)", str(REPO / "scripts")],
                           capture_output=True, text=True, timeout=60, env=dict(os.environ, RADICAL_ROOT=str(root)))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"radical: {root} (git ", r.stderr)
        self.assertIn(f"pipeline API {locate.API['pipeline']}", r.stderr)


class OfflineCoverage(unittest.TestCase):
    """Exercise PC coverage entry points without loading a game."""

    def load_with_stub_common(self, rel_path, mod_name):
        seen = []

        class StubCommon:
            EXE = Path("radical.exe")
            SCHEMAS = Path("schemas")
            WORK = locate.WORK
            MARKER = ".radical-coverage-output"

            @staticmethod
            def output_dir(p):
                return p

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
                seen.append({"game_assembly": game_assembly, "il2cpp_data": il2cpp_data, "steam_appid": steam_appid,
                             "env": dict(env)})
                return 0

        class StubNrbf:
            pass

        with mock.patch.object(locate, "radical_tools", return_value=REPO), \
                mock.patch.dict(sys.modules, {"common": StubCommon, "nrbf": StubNrbf}):
            spec = importlib.util.spec_from_file_location(mod_name, REPO / rel_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        return mod, seen

    def package(self, work):
        package = work / "recovered-build" / "x64"
        data = package / "Data" / "il2cpp_data"
        (data / "Metadata").mkdir(parents=True)
        (data / "Metadata" / "global-metadata.dat").touch()
        (package / "radical-manifest.txt").touch()
        dll = package / "GameAssembly.dll"
        dll.touch()
        return dll.resolve(), data.resolve()

    def test_offline_runs(self):
        for script, command in [("run_levels", ["make-save"]), ("save_test", [])]:
            mod, seen = self.load_with_stub_common(f"coverage/{script}.py", f"t2d_cov_{script}")
            root = fresh("offline-" + script)
            defaults = self.package(root)
            custom = self.package(root / "other")
            for pair, extra in [(defaults, []), (custom, ["--game-assembly", str(custom[0]),
                                                         "--il2cpp-data", str(custom[1])])]:
                argv = [script, *command, "--out", str(root / "output"), *extra]
                with self.subTest(argv=argv), mock.patch.object(mod.port, "WORK", root), \
                        mock.patch.object(locate, "radical"), mock.patch.object(sys, "argv", argv), \
                        mock.patch("sys.stdout"):
                    mod.main()  # The stub writes no save so the first run stops here.
                    self.assertEqual(len(seen), 1)
                    call = seen.pop()
                    self.assertEqual((call["game_assembly"], call["il2cpp_data"]), pair)
                    self.assertIsNone(call["steam_appid"])

    def test_missing_or_partial_package_refused_before_reset(self):
        mod, seen = self.load_with_stub_common("coverage/run_levels.py", "t2d_cov_missing")
        root = fresh("missing")
        dll, data = self.package(root / "custom")
        for extra in [[], ["--game-assembly", "test.dll"], ["--il2cpp-data", "data"],
                      ["--game-assembly", str(dll), "--il2cpp-data", str(data.parent)]]:
            with self.subTest(extra=extra), mock.patch.object(mod.port, "WORK", root), \
                    mock.patch.object(sys, "argv", ["run_levels", "make-save", *extra]), \
                    mock.patch.object(mod.common, "fresh_dir") as reset, mock.patch("sys.stderr"), \
                    self.assertRaises(SystemExit) as err:
                mod.main()
            self.assertEqual(err.exception.code, 2)
            reset.assert_not_called()
        self.assertFalse(seen)
        with mock.patch.object(mod.port, "WORK", root), mock.patch.object(mod, "summary") as summary, \
                mock.patch.object(sys, "argv", ["run_levels", "summary"]):
            self.assertEqual(mod.main(), 0)
            summary.assert_called_once()

    def test_harness_cases_offline(self):
        mod, seen = self.load_with_stub_common("coverage/harness_cases.py", "t2d_cov_harness_cases")
        root = fresh("cov-harness")
        out = root / "out"
        pair = self.package(root)
        with mock.patch.object(mod.port, "WORK", root), \
                mock.patch.object(mod, "CASES", {"allowed": ("frame 30 call X Y\n", mod.ALLOW),
                                              "no-allowlist": ("frame 30 call X Y\n", None)}), \
                mock.patch.object(sys, "argv", ["harness_cases.py", "--out", str(out)]), \
                mock.patch("sys.stdout"):
            mod.main()
        self.assertEqual(len(seen), 2)
        for call in seen:
            self.assertEqual((call["game_assembly"], call["il2cpp_data"]), pair)
            self.assertIsNone(call["steam_appid"])
        self.assertEqual(seen[0]["env"]["RADICAL_TEST_CALLS_ALLOW"], f"@{REPO / 'coverage' / 'test-calls-allow.txt'}")
        self.assertNotIn("RADICAL_TEST_CALLS_ALLOW", seen[1]["env"])

    def test_test_calls_allowlist(self):
        """make-save names T2D's three SaveStats methods in RADICAL_TEST_CALLS_ALLOW (Radical allows none by itself),
        each by its exact signature, and every call its calls file makes is one of them."""
        ss = "com.bitmapbureau.terminator.savedata.SaveStats"
        allow = REPO / "coverage" / "test-calls-allow.txt"
        entries = [ln.strip() for ln in allow.read_text(encoding="utf-8").splitlines()
                   if ln.strip() and not ln.lstrip().startswith("#")]
        self.assertEqual(entries, [f"{ss}.setHighestRankThisLevel(iiib)", f"{ss}.setCheatsUnlocked(bb)",
                                   f"{ss}.saveStats()"])
        mod, seen = self.load_with_stub_common("coverage/run_levels.py", "t2d_cov_make_save")
        out = fresh("cov-make-save")
        args = mock.Mock(out=out, exe=Path("e"), game="g", schemas=Path("s"), game_assembly=Path("GA.dll"), il2cpp_data=Path("data"))
        mod.make_save(args)  # no save is written by the stub: it returns 1, after the run
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["env"]["RADICAL_TEST_CALLS_ALLOW"], f"@{allow}")
        kinds = {"setHighestRankThisLevel": "iiib", "setCheatsUnlocked": "bb", "saveStats": ""}
        for line in (out / "save" / "unlock-calls.txt").read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#"):
                continue
            tok = line.split()
            self.assertEqual(tok[3], ss)
            self.assertEqual(len(tok) - 5, len(kinds[tok[4]]), line)


if __name__ == "__main__":
    unittest.main()
