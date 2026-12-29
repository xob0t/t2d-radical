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

    def test_identity(self):
        original = b"test\0Bitmap Bureau\0Terminator 2D: NO FATE\0"
        copied, app = oracle.identity(original)
        self.assertEqual(len(original), len(copied))
        self.assertNotIn(b"Bitmap Bureau", copied)
        self.assertIn(app.splitlines()[1].encode(), copied)
        self.assertNotEqual(oracle.identity(original)[0], copied)
        for bad in (b"unknown", original * 2):
            with self.assertRaises(ValueError):
                oracle.identity(bad)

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


if __name__ == "__main__":
    unittest.main()
