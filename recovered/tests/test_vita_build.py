"""Tests for scripts/vita/build.py's options and the pack's vita section. Nothing is built, staged or run.

    python -I -m unittest discover -s recovered/tests -v

- --run takes no stages, no build options and no --no-stage; --frames, --env, --input, --clear-saves and --keep-cache
  are for --run only. Both are refused before Radical is looked for.
- --arch and --game are the wrapper's: any spelling of them after -- is refused, so the stage step and the build step
  always get the same game and the build is always armv7.
- The pack's vita section names the title ID, title and data folder that stage_data.py stages to and the VPK reads.
"""

import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))

_spec = importlib.util.spec_from_file_location("t2d_vita_build", REPO / "scripts" / "vita" / "build.py")
vita_build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vita_build)


class Options(unittest.TestCase):
    def refused(self, argv, text):
        with mock.patch.object(vita_build, "build") as b, mock.patch.object(vita_build, "run") as r:
            with self.assertRaises(SystemExit) as e:
                vita_build.main(argv)
            b.assert_not_called()
            r.assert_not_called()
        self.assertIn(text, str(e.exception.code))

    def test_run_takes_no_build_options(self):
        self.refused(["--run", "vpk"], "--run takes no stages")
        self.refused(["--run", "--no-stage"], "--run takes no stages")
        self.refused(["--run", "--", "--vita-jobs", "4"], "--run takes no stages")

    def test_run_options_need_run(self):
        self.refused(["--frames", "10"], "are for --run")
        self.refused(["--env", "RADICAL_FIXED_DT=1"], "are for --run")
        self.refused(["--keep-cache"], "are for --run")
        self.refused(["--input", "x.txt"], "are for --run")
        self.refused(["--clear-saves"], "are for --run")

    def test_owned_options_not_forwarded(self):
        for rest in (["--arch", "x64"], ["--arch=x64"], ["--ar", "x64"], ["--game", "C:/other"], ["--game=C:/other"],
                     ["--gam", "x"], ["--vita-jobs", "4", "--arch", "x86"]):
            with self.subTest(rest=rest):
                self.refused(["vpk", "--", *rest], "are this wrapper's")
        # Options that only start with the same letters are passed on.
        with mock.patch.object(vita_build, "build") as b:
            vita_build.main(["--", "--vita-jobs", "4", "--gate-only"])
        self.assertEqual(b.call_args[0][1], ["--vita-jobs", "4", "--gate-only"])

    def test_passes_stages_and_rest(self):
        with mock.patch.object(vita_build, "build") as b:
            vita_build.main(["--no-stage", "link", "vpk", "--", "--vita-jobs", "4"])
        a, rest = b.call_args[0]
        self.assertEqual((a.stages, a.no_stage, rest), (["link", "vpk"], True, ["--vita-jobs", "4"]))


class Pack(unittest.TestCase):
    def test_vita_section(self):
        v = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))["vita"]
        self.assertRegex(v["title_id"], r"^[A-Z]{4}[0-9]{5}$")
        self.assertEqual(v["data"], "ux0:radical-data/t2d/Data")


if __name__ == "__main__":
    unittest.main()
