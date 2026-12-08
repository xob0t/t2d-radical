"""Tests for T2D's declarative PS Vita LiveArea recipe (`recovered/livearea.json`), standalone generator
(`tools/t2d_livearea.py`), and `recovered/build.py` LiveArea default wiring.

Uses synthetic in-memory images and mock HTTP responses: no network access or game install is needed.
"""

import hashlib
import importlib.util
import io
import json
import shutil
import stat
import struct
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "tools"))

import locate  # noqa: E402
locate.radical_tools("web-builder", exe=False, needs=("web_builder",))
import livearea  # noqa: E402
import t2d_livearea  # noqa: E402

_spec = importlib.util.spec_from_file_location("t2d_build_la_test", REPO / "recovered" / "build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)


def _make_jpeg_bytes(size, base_rgb):
    w, h = size
    im = Image.new("RGB", (w, h), base_rgb)
    draw = ImageDraw.Draw(im)
    for i in range(0, w, max(1, w // 12)):
        draw.rectangle([i, 0, min(w - 1, i + w // 24), h - 1], fill=((base_rgb[0] + i * 3) % 256, 35, (210 - i) % 256))
    draw.ellipse([w // 6, h // 6, (5 * w) // 6, (5 * h) // 6], fill=(220, 60, 45))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _make_logo_png_bytes(size=(1280, 720)):
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.rectangle([100, 260, size[0] - 100, 460], fill=(245, 245, 245, 255))
    draw.line([(60, 360), (size[0] - 60, 360)], fill=(220, 20, 40, 255), width=16)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _make_sfo(entries):
    keys = bytearray()
    datas = bytearray()
    index = bytearray()
    for key, val in entries:
        k_off = len(keys)
        keys += key.encode("ascii") + b"\x00"
        raw = val.encode("utf-8") + b"\x00"
        max_len = (len(raw) + 3) & ~3
        d_off = len(datas)
        datas += raw.ljust(max_len, b"\x00")
        index += struct.pack("<HHIII", k_off, 0x0204, len(raw), max_len, d_off)
    while len(keys) & 3:
        keys += b"\x00"
    key_off = 20 + len(index)
    data_off = key_off + len(keys)
    head = struct.pack("<4sIIII", b"\x00PSF", 0x00000101, key_off, data_off, len(entries))
    return bytes(head + index + keys + datas)


def _read_sfo_strings(data):
    _magic, _ver, key_off, data_off, count = struct.unpack_from("<4sIIII", data, 0)
    out = {}
    for i in range(count):
        koff, fmt, dlen, _dmax, doff = struct.unpack_from("<HHIII", data, 20 + i * 16)
        kend = data.index(b"\x00", key_off + koff)
        key = data[key_off + koff:kend].decode("ascii")
        if fmt == 0x0204:
            out[key] = data[data_off + doff:data_off + doff + dlen].rstrip(b"\x00").decode("utf-8")
    return out


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class T2DLiveAreaConfigTest(unittest.TestCase):
    def test_shipped_config_is_valid(self):
        cfg = t2d_livearea.load_config()
        self.assertEqual(cfg["steam_app_id"], 1718460)
        self.assertEqual(set(cfg["sources"]), {"library.jpg", "hero_2x.jpg", "logo_2x.png"})
        self.assertEqual(cfg["crops"]["icon_crop"], (195, 225, 435, 465))
        self.assertEqual(cfg["crops"]["hero_centre"], 1940)
        self.assertEqual(cfg["crops"]["gate_logo_width"], 256)
        self.assertEqual(cfg["crops"]["pic_logo_width"], 620)
        self.assertEqual(cfg["crops"]["pic_fade"], 200)

    def test_config_rejects_bad_entries(self):
        base = json.loads(t2d_livearea.DEFAULT_CONFIG.read_text(encoding="utf-8"))
        tmp = Path(tempfile.mkdtemp(prefix="t2d-la-cfg-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        def write_and_load(doc):
            p = tmp / "livearea.json"
            p.write_text(json.dumps(doc), encoding="utf-8")
            return t2d_livearea.load_config(p)

        bad_cases = [
            {"steam_app_id": "1718460"},
            {"sources": {"library.jpg": ["library_600x900_2x.jpg", "not-hex"]}},
            {"sources": {"../escape.jpg": ["x.jpg", "a" * 64]}},
            {"sources": {"library.jpg": ["library_600x900_2x.jpg", "a" * 64]}},
            {"crops": {**base["crops"], "icon_crop": [100, 0, 50, 50]}},
            {"crops": {**base["crops"], "hero_centre": 0}},
        ]
        for patch in bad_cases:
            doc = dict(base)
            doc.update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                write_and_load(doc)


class T2DLiveAreaComposeAndPackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="t2d-la-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.synth_bytes = {
            "library.jpg": _make_jpeg_bytes((600, 900), (80, 20, 35)),
            "hero_2x.jpg": _make_jpeg_bytes((3840, 1240), (35, 18, 50)),
            "logo_2x.png": _make_logo_png_bytes((1280, 720)),
        }
        base = json.loads(t2d_livearea.DEFAULT_CONFIG.read_text(encoding="utf-8"))
        for local_name, payload in self.synth_bytes.items():
            remote_name = base["sources"][local_name][0]
            base["sources"][local_name] = [remote_name, hashlib.sha256(payload).hexdigest()]
        self.cfg_path = self.tmp / "livearea.json"
        self.cfg_path.write_text(json.dumps(base), encoding="utf-8")
        self.cfg = t2d_livearea.load_config(self.cfg_path)

    def test_sizes_formats_determinism_and_format_rejections(self):
        files_a = t2d_livearea.make_livearea_files({}, store_art=self.synth_bytes, log=None)
        files_b = t2d_livearea.make_livearea_files({}, store_art=self.synth_bytes, log=None)

        self.assertEqual(set(files_a), {"icon0.png", "bg0.png", "startup.png", "pic0.png", "template.xml"})
        for name in sorted(files_a):
            self.assertEqual(files_a[name], files_b[name], f"{name} output is not deterministic")

        expected = {
            "icon0.png": ((128, 128), False),
            "bg0.png": ((840, 500), False),
            "startup.png": ((280, 158), True),
            "pic0.png": ((960, 544), False),
        }
        for name, (size, want_trns) in expected.items():
            info = livearea.inspect_png(files_a[name])
            self.assertEqual((info["width"], info["height"]), size, name)
            self.assertEqual(info["color_type"], 3, name)
            self.assertEqual(info["bit_depth"], 8, name)
            self.assertEqual(info["interlace"], 0, name)
            self.assertEqual(info["has_trns"], want_trns, name)

        # Non-palettised PNG or wrong size must fail validation before packing into a VPK.
        vpk_map = {livearea.FLAT_LIVEAREA_MAP[k]: v for k, v in files_a.items()}
        rgb_buf = io.BytesIO()
        Image.new("RGB", (840, 500), (10, 20, 30)).save(rgb_buf, format="PNG")
        bad_non_indexed = dict(vpk_map, **{"sce_sys/livearea/contents/bg0.png": rgb_buf.getvalue()})
        with self.assertRaisesRegex(ValueError, "color_type"):
            livearea.validate_livearea(bad_non_indexed)

        bad_size = dict(
            vpk_map,
            **{"sce_sys/pic0.png": livearea.encode_png(livearea.indexed_png(Image.new("RGB", (640, 360), (1, 2, 3))))},
        )
        with self.assertRaisesRegex(ValueError, "960x544"):
            livearea.validate_livearea(bad_size)

    def test_strict_fetch_verifies_hashes_and_pack_vpk_roundtrip(self):
        remote_to_bytes = {self.cfg["sources"][k][0]: v for k, v in self.synth_bytes.items()}
        seen = []

        def fake_opener(req, timeout=20):
            url = req.full_url
            seen.append(url)
            if "cdn.akamai.steamstatic.com" in url and url.endswith("/library_hero_2x.jpg"):
                raise urllib.error.URLError("simulated primary outage")
            return _FakeResponse(remote_to_bytes[url.rsplit("/", 1)[-1]])

        out_dir = self.tmp / "livearea"
        store_dir = self.tmp / "store"
        t2d_livearea.build_livearea(
            out_dir=out_dir,
            config_path=self.cfg_path,
            store_dir=store_dir,
            log=None,
            opener=fake_opener,
        )
        self.assertEqual(len(seen), 4)  # 3 downloads + 1 fallback retry

        # Second build reuses verified cache with zero network requests.
        seen.clear()
        t2d_livearea.build_livearea(
            out_dir=out_dir,
            config_path=self.cfg_path,
            store_dir=store_dir,
            log=None,
            opener=fake_opener,
        )
        self.assertEqual(seen, [])

        # Mismatched remote hash fails closed in strict mode.
        with self.assertRaises(RuntimeError):
            t2d_livearea.build_livearea(
                out_dir=self.tmp / "bad-out",
                config_path=self.cfg_path,
                store_dir=self.tmp / "bad-store",
                log=None,
                opener=lambda req, timeout=20: _FakeResponse(b"wrong-content"),
            )

        # Pack into a synthetic VPK and verify POSIX ZIP metadata + param.sfo preservation.
        vpk_in = self.tmp / "in.vpk"
        vpk_out = self.tmp / "out.vpk"
        sfo_bytes = _make_sfo([("TITLE_ID", "TNFR00001"), ("TITLE", "Terminator 2D: NO FATE"), ("STITLE", "T2D NO FATE")])
        with zipfile.ZipFile(vpk_in, "w") as zf:
            zf.writestr("eboot.bin", b"FAKE-EBOOT")
            zf.writestr("sce_sys/param.sfo", sfo_bytes)
            zf.writestr("radical-game.txt", "title_id TNFR00001\ntitle Terminator 2D: NO FATE\n")

        digests = livearea.pack_vpk_livearea(vpk_in, out_dir, out_vpk=vpk_out)
        self.assertEqual(
            set(digests),
            {
                "sce_sys/icon0.png",
                "sce_sys/pic0.png",
                "sce_sys/livearea/contents/bg0.png",
                "sce_sys/livearea/contents/startup.png",
                "sce_sys/livearea/contents/template.xml",
            },
        )
        with zipfile.ZipFile(vpk_out, "r") as zf:
            self.assertEqual(_read_sfo_strings(zf.read("sce_sys/param.sfo"))["TITLE_ID"], "TNFR00001")
            for rel in digests:
                zi = zf.getinfo(rel)
                self.assertEqual(zi.create_system, 3, rel)
                self.assertEqual(zi.external_attr, (stat.S_IFREG | 0o644) << 16, rel)


class T2DWrapperLiveAreaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="t2d-wrap-la-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.synth_bytes = {
            "library.jpg": _make_jpeg_bytes((600, 900), (80, 20, 35)),
            "hero_2x.jpg": _make_jpeg_bytes((3840, 1240), (35, 18, 50)),
            "logo_2x.png": _make_logo_png_bytes((1280, 720)),
        }
        base = json.loads(t2d_livearea.DEFAULT_CONFIG.read_text(encoding="utf-8"))
        for local_name, payload in self.synth_bytes.items():
            remote_name = base["sources"][local_name][0]
            base["sources"][local_name] = [remote_name, hashlib.sha256(payload).hexdigest()]
        self.cfg_path = self.tmp / "livearea.json"
        self.cfg_path.write_text(json.dumps(base), encoding="utf-8")

    def test_want_livearea_defaults_on_for_armv7_vpk(self):
        self.assertTrue(build.want_livearea(["--arch", "armv7"]))
        self.assertTrue(build.want_livearea(["--arch=armv7", "vpk"]))
        self.assertTrue(build.want_livearea(["--arch", "armv7", "package", "vpk"]))
        self.assertFalse(build.want_livearea(["--arch", "armv7", "link"]))
        self.assertFalse(build.want_livearea(["--arch", "armv7", "--no-livearea", "vpk"]))
        self.assertFalse(build.want_livearea(["--arch", "armv7", "--vita-livearea", "C:/custom", "vpk"]))
        self.assertFalse(build.want_livearea(["--arch", "armv7", "--help"]))
        self.assertFalse(build.want_livearea(["--arch", "armv7", "-h"]))
        self.assertFalse(build.want_livearea(["--arch", "armv7", "--api-version"]))
        self.assertFalse(build.want_livearea(["--arch", "x64"]))

    def test_informational_flags_skip_livearea_generation(self):
        for flag in ("--help", "-h", "--api-version"):
            with self.subTest(flag=flag):
                calls = []
                with mock.patch.object(build.locate, "radical", return_value=Path("C:/rad")) as loc, \
                        mock.patch.object(build.locate, "port", return_value=Path("C:/port")), \
                        mock.patch.object(build.locate, "sources", return_value={}), \
                        mock.patch.object(build, "export_livearea") as exp_la, \
                        mock.patch.object(build.subprocess, "run",
                                          side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
                    with self.assertRaises(SystemExit) as e:
                        build.main(["--arch", "armv7", flag])
                self.assertEqual(e.exception.code, 0)
                loc.assert_called_once_with(needs=("pipeline", "vita_target"), exe=False)
                exp_la.assert_not_called()
                self.assertNotIn("--vita-livearea", calls[0])
                self.assertIn(flag, calls[0])

    def test_main_uses_verified_cache_offline_without_network(self):
        cache_dir = self.tmp / "store"
        cache_dir.mkdir()
        for name, payload in self.synth_bytes.items():
            (cache_dir / name).write_bytes(payload)
        out_dir = self.tmp / "livearea-out"
        calls = []
        radical_root = Path(livearea.__file__).resolve().parents[2]
        with mock.patch.object(t2d_livearea, "DEFAULT_CONFIG", self.cfg_path), \
                mock.patch.object(t2d_livearea, "DEFAULT_STORE_DIR", cache_dir), \
                mock.patch.object(build, "LIVEAREA_DIR", out_dir), \
                mock.patch.object(t2d_livearea.urllib.request, "urlopen",
                                  side_effect=AssertionError("network access must not happen on cache hit")), \
                mock.patch.object(build.locate, "radical", return_value=radical_root) as loc, \
                mock.patch.object(build.locate, "port", return_value=Path("C:/port")), \
                mock.patch.object(build.locate, "sources", return_value={}), \
                mock.patch.object(build.subprocess, "run",
                                  side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
            with self.assertRaises(SystemExit) as e:
                build.main(["--arch", "armv7", "vpk"])
        self.assertEqual(e.exception.code, 0)
        loc.assert_called_once_with(needs=("pipeline", "vita_target", "web_builder"), exe=False)
        self.assertIn("--vita-livearea", calls[0])
        self.assertEqual(calls[0][calls[0].index("--vita-livearea") + 1], str(out_dir))
        self.assertEqual(len(livearea.validate_livearea(livearea.collect_livearea_dir(out_dir))), 5)

    def test_main_cold_cache_offline_fails_closed_naming_no_livearea(self):
        cold_cache = self.tmp / "cold-store"
        out_dir = self.tmp / "cold-out"
        radical_root = Path(livearea.__file__).resolve().parents[2]
        with mock.patch.object(t2d_livearea, "DEFAULT_CONFIG", self.cfg_path), \
                mock.patch.object(t2d_livearea, "DEFAULT_STORE_DIR", cold_cache), \
                mock.patch.object(build, "LIVEAREA_DIR", out_dir), \
                mock.patch.object(t2d_livearea.urllib.request, "urlopen",
                                  side_effect=urllib.error.URLError("offline")), \
                mock.patch.object(build.locate, "radical", return_value=radical_root), \
                mock.patch.object(build.subprocess, "run",
                                  side_effect=AssertionError("must fail closed before running build")):
            with self.assertRaises(SystemExit) as e:
                build.main(["--arch", "armv7", "vpk"])
        msg = str(e.exception.code)
        self.assertIn("--no-livearea", msg)
        self.assertIn("livearea:", msg)

    def test_main_no_livearea_opts_out_offline(self):
        calls = []
        with mock.patch.object(build.locate, "radical", return_value=Path("C:/rad")) as loc, \
                mock.patch.object(build.locate, "port", return_value=Path("C:/port")), \
                mock.patch.object(build.locate, "sources", return_value={}), \
                mock.patch.object(build, "export_livearea") as exp_la, \
                mock.patch.object(build.subprocess, "run",
                                  side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
            with self.assertRaises(SystemExit) as e:
                build.main(["--arch", "armv7", "--no-livearea", "vpk"])
        self.assertEqual(e.exception.code, 0)
        loc.assert_called_once_with(needs=("pipeline", "vita_target"), exe=False)
        exp_la.assert_not_called()
        self.assertNotIn("--vita-livearea", calls[0])
        self.assertNotIn("--no-livearea", calls[0])


if __name__ == "__main__":
    unittest.main()
