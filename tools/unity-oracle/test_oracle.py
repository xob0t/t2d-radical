import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oracle
import compare


class OracleTests(unittest.TestCase):
    def test_input(self):
        events = oracle.key_frames("# sample\nframe 8 tap P 3 # pause\nframe 9 down X\nframe 11 up X")
        self.assertEqual(events, [(8, "P"), (9, "P"), (9, "X"), (10, "P"), (10, "X")])

    def test_invalid(self):
        for event in ("up X", "down X", "tap P 0", "tap P 3100", "tap Y 3", "tap X", "axis X 1"):
            with self.subTest(event=event), self.assertRaises(ValueError):
                oracle.key_frames("frame 10 " + event)
        for script in ("frame 5 down P\nframe 6 tap P 2\nframe 8 up P",
                       "frame 5 tap X 3\nframe 7 down X\nframe 9 up X",
                       "frame 5 tap Z 2\nframe 6 tap Z 2"):
            with self.subTest(script=script), self.assertRaises(ValueError):
                oracle.key_frames(script)

    def test_identity(self):
        original = b"test\0Bitmap Bureau\0Terminator 2D: NO FATE\0"
        copied, app = oracle.identity(original)
        self.assertEqual(len(original), len(copied))
        self.assertNotIn(b"Bitmap Bureau", copied)
        self.assertIn(app.splitlines()[1].encode(), copied)
        self.assertEqual(oracle.identity(original)[0], copied)
        self.assertEqual(app, "OracleSandbox\nT2DOracleLevel1Sandbox")
        for bad in (b"unknown", original * 2):
            with self.assertRaises(ValueError):
                oracle.identity(bad)

    def test_output_and_child_environment(self):
        with tempfile.TemporaryDirectory() as d:
            port = Path(d)
            for root in (port, oracle.HERE.parents[1]):
                out = root / "work/run"
                self.assertEqual(oracle.output_path(out, port), out.resolve())
                for bad in (root / "work", root / "work/../outside"):
                    with self.assertRaises(ValueError):
                        oracle.output_path(bad, port)
            before = dict(os.environ)
            self.assertEqual(oracle.child_env(port)["TEMP"], str(port / "temp"))
            self.assertEqual(before, dict(os.environ))

    def test_pinned_pair(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "rewind").mkdir()
            game = dict(install=d, binary="binary", metadata="metadata")
            pair = {}
            for key in ("binary", "metadata"):
                (root / key).write_bytes(key.encode())
                pair[key] = hashlib.sha256(key.encode()).hexdigest()
            game["builds"] = [pair]
            provenance = root / "rewind/provenance.json"
            provenance.write_text(json.dumps(dict(game=pair)))
            oracle.verify_build(game, root)
            provenance.write_text(json.dumps(dict(game=dict(pair, metadata="old"))))
            with self.assertRaisesRegex(ValueError, "workspace"):
                oracle.verify_build(game, root)
            game["builds"] = [dict(pair, binary="wrong"), dict(pair, metadata="wrong")]
            with self.assertRaisesRegex(ValueError, "pinned"):
                oracle.verify_build(game, root)

    def test_route_validation(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "shots.txt").write_text("950\n")
            for target in ("rt-RenderCamera", "backbuffer"):
                (root / f"shot-950-{target}.png").touch()
            trace = root / "unity.tsv"
            rows = ["frame\tfixed\tpaused\n"]
            rows.extend(f"{i}\t{2 if i == 0 else 1}\t{i >= 2900}\n" for i in range(3100))
            trace.write_text("".join(rows))
            oracle.validate(root)
            for old, new in [("0\t2\tFalse", "0\t1\tFalse"), ("3050\t1\tTrue", "3050\t1\tFalse"),
                             ("3099\t1\tTrue\n", "")]:
                trace.write_text("".join(rows).replace(old, new))
                with self.assertRaises(ValueError):
                    oracle.validate(root)

    def test_rgb(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a.png", Path(d) / "b.png"
            Image.new("RGBA", (2, 1), (1, 2, 3, 0)).save(a)
            im = Image.new("RGB", (2, 1), (1, 2, 3))
            im.putpixel((0, 0), (10, 2, 6))
            im.save(b)
            self.assertEqual(compare.pixels(a, b), dict(width=2, height=1, changed=1, over8=1, mae=2))
            Image.new("RGB", (1, 2)).save(b)
            with self.assertRaises(ValueError):
                compare.pixels(a, b)

    def test_compare_pair(self):
        with tempfile.TemporaryDirectory() as d:
            unity, candidate = Path(d) / "unity", Path(d) / "candidate"
            run = candidate / "work/run"
            render = candidate / "work/render"
            sandbox = candidate / "work/sandbox"
            for folder in (unity / "saves", run, render, sandbox):
                folder.mkdir(parents=True)
            script = candidate / "input.txt"
            script.write_bytes(b"frame 2900 tap P 3\n")
            digest = hashlib.sha256(script.read_bytes()).hexdigest()
            (unity / "input.sha256").write_text(digest)
            (unity / "shots.txt").write_text("950\n")
            env = dict(RADICAL_FIXED_DT="1", RADICAL_INPUT_SCRIPT=str(script), RADICAL_RENDER_SHOT="950")
            (candidate / "cmd.json").write_text(json.dumps(dict(cmd=["--frames", "3100"], env=env)))
            (unity / "unity.log").write_text("Initialize engine version: 6000.0.60f1 (test)\n"
                                             "ORACLE language host=English replay=English\nORACLE complete 3099\n")
            (run / "radical.log").write_text("I app      Application.systemLanguage = English (platform)\n")
            (run / "icall-report.txt").write_text("Frames completed: 3100\n")
            steps = [f"{i}\t{2 if i == 0 else 1}" for i in range(3100)]
            (run / "frames.tsv").write_text("frame\tfixed_steps\n" + "\n".join(steps))
            (unity / "unity.tsv").write_text("frame\tfixed\tpaused\n" + "".join(
                f"{step}\t{i >= 2900}\n" for i, step in enumerate(steps)))
            for name in ("Terminator_SaveSettings.dat", "Terminator_SaveStats.dat"):
                (unity / "saves" / name).write_bytes(b"save")
                (sandbox / name).write_bytes(b"save")
            for target in ("rt-RenderCamera", "backbuffer"):
                for folder in (unity, render):
                    Image.new("RGB", (2, 2)).save(folder / f"shot-950-{target}.png")
            result = compare.compare(unity, candidate)
            self.assertEqual([img["changed"] for img in result["images"]], [0, 0])
            self.assertTrue(all(result["identical_saves"].values()))
            (sandbox / "Terminator_SaveStats.dat").write_bytes(b"other")
            self.assertFalse(compare.compare(unity, candidate)["identical_saves"]["Terminator_SaveStats.dat"])
            for file, old, new in (
                    (run / "radical.log", "English", "French"),
                    (run / "radical.log", "English", "English\nE managed exception"),
                    (run / "icall-report.txt", "3100", "3099"),
                    (run / "icall-report.txt", "3100", "3100\nApplication.Quit(0)"),
                    (run / "icall-report.txt", "3100", "3100\nFAIL render"),
                    (run / "frames.tsv", "0\t2", "0\t1"),
                    (unity / "unity.log", "3099", "3099\nException: test"),
                    (unity / "shots.txt", "950", ""),
                    (unity / "input.sha256", digest, "mismatch")):
                with self.subTest(file=file, new=new):
                    original = file.read_text()
                    file.write_text(original.replace(old, new))
                    with self.assertRaises(ValueError):
                        compare.compare(unity, candidate)
                    file.write_text(original)


if __name__ == "__main__":
    unittest.main()
