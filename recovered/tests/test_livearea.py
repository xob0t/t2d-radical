"""Tests for T2D's PS Vita LiveArea generator (`tools/t2d_livearea.py`), Steam store art recipe
(`recovered/livearea.json`), and `recovered/build.py` LiveArea default wiring.

Covers:
  - `icon0.png` (128x128 bubble) extracted from T2D's own game assets (`IMAGE_HIGH_T800_ARRAY_3`),
  - `bg0.png`, `startup.png`, and `pic0.png` generated from the SHA-256-pinned Steam store recipe,
  - offline cache reuse and fail-closed error naming `--no-livearea`.

Uses synthetic in-memory images, synthetic SerializedFile texture packs, and mock HTTP responses:
no network access or game install is needed.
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

import numpy as np
from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / "tools" / "atlas-repack"))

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


def _make_logo_png_bytes(size=(1280, 720), accent=(220, 20, 40, 255)):
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.rectangle([100, 260, size[0] - 100, 460], fill=(245, 245, 245, 255))
    draw.line([(60, 360), (size[0] - 60, 360)], fill=accent, width=16)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _make_t800_sprite(fill_rgba=(20, 220, 110, 255)):
    im = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.ellipse([24, 8, 104, 88], fill=fill_rgba)
    draw.rectangle([42, 34, 54, 46], fill=(255, 20, 20, 255))
    draw.rectangle([74, 34, 86, 46], fill=(255, 20, 20, 255))
    return im


def _make_serialized_text_assets(assets):
    """Builds a minimal Unity SerializedFile v22 containing TextAsset (class 49) blobs."""
    obj_blobs = []
    for name, blob in assets:
        nb = name.encode("utf-8")
        pad_n = (-len(nb)) & 3
        pad_b = (-len(blob)) & 3
        obj = struct.pack("<i", len(nb)) + nb + b"\0" * pad_n + struct.pack("<i", len(blob)) + blob + b"\0" * pad_b
        obj_blobs.append(obj)

    meta = bytearray()
    meta += b"6000.0.60f1\0"
    meta += struct.pack("<i", 19)
    meta += b"\0"
    meta += struct.pack("<i", 1)
    meta += struct.pack("<i", 49) + b"\0" + struct.pack("<H", 0xFFFF) + b"\0" * 16
    meta += struct.pack("<i", len(obj_blobs))
    offset = 0
    for idx, obj in enumerate(obj_blobs, start=1):
        while len(meta) & 3:
            meta += b"\0"
        meta += struct.pack("<qQIi", idx, offset, len(obj), 0)
        offset += len(obj)

    data_offset = 48 + len(meta)
    data = b"".join(obj_blobs)
    file_size = data_offset + len(data)
    head = bytearray(48)
    struct.pack_into(">I", head, 8, 22)
    head[16] = 0
    struct.pack_into(">IQQ", head, 20, len(meta), file_size, data_offset)
    return bytes(head) + bytes(meta) + data


def _make_game_resources_fixture(tmp_dir, fill_rgba=(20, 220, 110, 255)):
    """Creates a synthetic resources.assets + frametable containing IMAGE_HIGH_T800_ARRAY_3."""
    pack_size = 256
    atlas = Image.new("RGBA", (pack_size, pack_size), (0, 0, 0, 0))
    sprite = _make_t800_sprite(fill_rgba)
    # Unity UV y=0 is at the bottom of the atlas (top = pack_size - y - h).
    atlas.paste(sprite, (16, pack_size - 16 - sprite.height))
    buf = io.BytesIO()
    atlas.save(buf, format="PNG")
    res_path = tmp_dir / "resources.assets"
    res_path.write_bytes(_make_serialized_text_assets([("TexturePack0", buf.getvalue())]))
    table = {
        "rows": 1,
        "pack_size": pack_size,
        "constants": {"IMAGE_HIGH_T800_ARRAY_3": 0},
        "images": [{
            "row": 0,
            "id": 1,
            "name": "IMAGE_HIGH_T800_ARRAY_3",
            "width": sprite.width,
            "height": sprite.height,
            "sfw": sprite.width,
            "sfh": sprite.height,
            "frames": [{"pack": 0, "x": 16, "y": 16, "w": sprite.width, "h": sprite.height, "ox": 0, "oy": 0}],
        }],
        "gaps": {},
        "problems": [],
    }
    return res_path, table, sprite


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
    def test_shipped_config_is_valid_and_has_no_steam_icon_crop(self):
        cfg = t2d_livearea.load_config()
        self.assertEqual(cfg["steam_app_id"], 1718460)
        self.assertEqual(set(cfg["sources"]), {"hero_2x.jpg", "logo_2x.png"})
        self.assertNotIn("library.jpg", cfg["sources"])
        self.assertNotIn("icon_crop", cfg["crops"])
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
            {"sources": {"hero_2x.jpg": ["library_hero_2x.jpg", "not-hex"]}},
            {"sources": {"../escape.jpg": ["x.jpg", "a" * 64]}},
            {"sources": {"hero_2x.jpg": ["library_hero_2x.jpg", "a" * 64]}},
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
        self.res_assets, self.table, self.t800_sprite = _make_game_resources_fixture(self.tmp)

    def test_icon_from_game_assets_and_other_three_from_steam_pins(self):
        sprites_a = {"IMAGE_HIGH_T800_ARRAY_3": self.t800_sprite}
        sprites_b = {"IMAGE_HIGH_T800_ARRAY_3": _make_t800_sprite((20, 120, 230, 255))}
        alt_store = {
            "hero_2x.jpg": _make_jpeg_bytes((3840, 1240), (95, 45, 20)),
            "logo_2x.png": _make_logo_png_bytes((1280, 720), accent=(20, 180, 240, 255)),
        }

        files_a = t2d_livearea.make_livearea_files(sprites_a, store_art=self.synth_bytes, log=None)
        files_a2 = t2d_livearea.make_livearea_files(sprites_a, store_art=self.synth_bytes, log=None)
        files_alt_bubble = t2d_livearea.make_livearea_files(sprites_b, store_art=self.synth_bytes, log=None)
        files_alt_steam = t2d_livearea.make_livearea_files(sprites_a, store_art=alt_store, log=None)

        self.assertEqual(set(files_a), {"icon0.png", "bg0.png", "startup.png", "pic0.png", "template.xml"})
        for name in sorted(files_a):
            self.assertEqual(files_a[name], files_a2[name], f"{name} output is not deterministic")

        # Changing the game bubble sprite changes ONLY icon0.png; Steam-sourced bg0/startup/pic0 are untouched.
        self.assertNotEqual(files_a["icon0.png"], files_alt_bubble["icon0.png"])
        for name in ("bg0.png", "startup.png", "pic0.png"):
            self.assertEqual(files_a[name], files_alt_bubble[name], name)

        # Changing the Steam hero/logo changes bg0/startup/pic0 while game-sourced icon0.png is untouched.
        self.assertEqual(files_a["icon0.png"], files_alt_steam["icon0.png"])
        for name in ("bg0.png", "startup.png", "pic0.png"):
            self.assertNotEqual(files_a[name], files_alt_steam[name], name)

        # Missing game bubble sprite fails closed instead of using Steam art or a blank fill.
        with self.assertRaisesRegex(ValueError, "IMAGE_HIGH_T800_ARRAY_3"):
            t2d_livearea.make_livearea_files({}, store_art=self.synth_bytes, log=None)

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
        files = t2d_livearea.build_livearea(
            out_dir=out_dir,
            resources_assets_path=self.res_assets,
            table=self.table,
            config_path=self.cfg_path,
            store_dir=store_dir,
            log=None,
            opener=fake_opener,
        )
        self.assertEqual(len(seen), 3)  # 2 downloads + 1 fallback retry (no library.jpg fetch)
        expected_icon = t2d_livearea.make_livearea_files(
            {"IMAGE_HIGH_T800_ARRAY_3": self.t800_sprite}, store_art=self.synth_bytes, log=None
        )["icon0.png"]
        self.assertEqual(files["icon0.png"], expected_icon)

        # Second build reuses verified cache with zero network requests.
        seen.clear()
        t2d_livearea.build_livearea(
            out_dir=out_dir,
            resources_assets_path=self.res_assets,
            table=self.table,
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
                resources_assets_path=self.res_assets,
                table=self.table,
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
            "hero_2x.jpg": _make_jpeg_bytes((3840, 1240), (35, 18, 50)),
            "logo_2x.png": _make_logo_png_bytes((1280, 720)),
        }
        base = json.loads(t2d_livearea.DEFAULT_CONFIG.read_text(encoding="utf-8"))
        for local_name, payload in self.synth_bytes.items():
            remote_name = base["sources"][local_name][0]
            base["sources"][local_name] = [remote_name, hashlib.sha256(payload).hexdigest()]
        self.cfg_path = self.tmp / "livearea.json"
        self.cfg_path.write_text(json.dumps(base), encoding="utf-8")
        self.res_assets, self.table, self.t800_sprite = _make_game_resources_fixture(self.tmp)

    def test_want_livearea_defaults_on_for_armv7_vpk(self):
        self.assertTrue(build.build_plan(["--arch", "armv7"]).livearea)
        self.assertTrue(build.build_plan(["--arch=armv7", "vpk"]).livearea)
        self.assertTrue(build.build_plan(["--arch", "armv7", "package", "vpk"]).livearea)
        self.assertFalse(build.build_plan(["--arch", "armv7", "link"]).livearea)
        with self.assertRaisesRegex(SystemExit, "tools stage runs alone"):
            build.build_plan(["--arch", "armv7", "tools", "vpk"])
        for tail in (["--", "recover"], ["--schemas", "package", "recover"], ["--schemas", "vpk", "recover"],
                     ["--arch=x64"], ["--help"]):
            with self.subTest(tail=tail):
                plan = build.build_plan(["--arch", "armv7", *tail])
                self.assertFalse(plan.livearea or plan.trophies)
        self.assertFalse(build.build_plan(["--arch", "armv7", "--no-livearea", "vpk"]).livearea)
        self.assertFalse(build.build_plan(["--arch", "armv7", "--vita-livearea", "C:/custom", "vpk"]).livearea)
        self.assertFalse(build.build_plan(["--arch", "armv7", "--help"]).livearea)
        self.assertFalse(build.build_plan(["--arch", "armv7", "-h"]).livearea)
        self.assertFalse(build.build_plan(["--arch", "armv7", "--api-version"]).livearea)
        self.assertFalse(build.build_plan(["--arch", "x64"]).livearea)

    def test_informational_flags_skip_livearea_generation(self):
        for flag in ("--help", "-h", "--api-version"):
            with self.subTest(flag=flag):
                calls = []
                with mock.patch.object(build.locate, "radical", return_value=Path("C:/rad")) as loc, \
                        mock.patch.object(build.locate, "port", return_value=Path("C:/port")), \
                        mock.patch.object(build.locate, "sources", return_value={}), \
                        mock.patch.object(build, "export_livearea") as exp_la, \
                        mock.patch.object(build, "export_trophies") as exp_trp, \
                        mock.patch.object(build.subprocess, "run",
                                          side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
                    with self.assertRaises(SystemExit) as e:
                        build.main(["--arch", "armv7", flag])
                self.assertEqual(e.exception.code, 0)
                loc.assert_called_once_with(needs=("pipeline", "vita_target"), exe=False)
                exp_la.assert_not_called()
                exp_trp.assert_not_called()
                self.assertNotIn("--vita-livearea", calls[0])
                self.assertNotIn("--vita-trophy", calls[0])
                self.assertIn(flag, calls[0])

    def test_main_uses_game_bubble_and_verified_cache_offline_without_network(self):
        cache_dir = self.tmp / "store"
        cache_dir.mkdir()
        for name, payload in self.synth_bytes.items():
            (cache_dir / name).write_bytes(payload)
        out_dir = self.tmp / "livearea-out"
        trp_out = self.tmp / "TROPHY.TRP"
        calls = []
        radical_root = Path(livearea.__file__).resolve().parents[2]
        with mock.patch.object(t2d_livearea, "DEFAULT_CONFIG", self.cfg_path), \
                mock.patch.object(t2d_livearea, "DEFAULT_STORE_DIR", cache_dir), \
                mock.patch.object(t2d_livearea, "_extract_game_bubble_sprites",
                                  return_value={"IMAGE_HIGH_T800_ARRAY_3": self.t800_sprite}) as ext, \
                mock.patch.object(build, "LIVEAREA_DIR", out_dir), \
                mock.patch.object(build, "export_trophies", return_value=trp_out) as exp_trp, \
                mock.patch.object(t2d_livearea.urllib.request, "urlopen",
                                  side_effect=AssertionError("network access must not happen on cache hit")), \
                mock.patch.object(build.locate, "radical", return_value=radical_root) as loc, \
                mock.patch.object(build.locate, "port", return_value=Path("C:/port")), \
                mock.patch.object(build.locate, "sources", return_value={}), \
                mock.patch.object(build.subprocess, "run",
                                  side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
            with self.assertRaises(SystemExit) as e:
                build.main(["--arch", "armv7", "--game", "C:/t2d", "vpk"])
        self.assertEqual(e.exception.code, 0)
        loc.assert_called_once_with(needs=("pipeline", "vita_target", "web_builder"), exe=False)
        ext.assert_called_once()
        self.assertEqual(ext.call_args.kwargs["game_dir"], "C:/t2d")
        exp_trp.assert_called_once_with(radical_root, game_dir="C:/t2d")
        self.assertIn("--vita-livearea", calls[0])
        self.assertEqual(calls[0][calls[0].index("--vita-livearea") + 1], str(out_dir))
        self.assertIn("--vita-trophy", calls[0])
        self.assertEqual(calls[0][calls[0].index("--vita-trophy") + 1], f"{build.TROPHY_COMM_ID}={trp_out}")
        self.assertEqual(len(livearea.validate_livearea(livearea.collect_livearea_dir(out_dir))), 5)
        # Verify the written icon0 matches the game sprite and bg0/startup/pic0 match the Steam cache.
        expected = t2d_livearea.make_livearea_files(
            {"IMAGE_HIGH_T800_ARRAY_3": self.t800_sprite}, store_art=self.synth_bytes, log=None
        )
        for fname in ("icon0.png", "bg0.png", "startup.png", "pic0.png"):
            self.assertEqual((out_dir / fname).read_bytes(), expected[fname], fname)

    def test_main_splits_pre_vpk_stages_before_extracting_game_bubble(self):
        calls = []
        trp_out = self.tmp / "TROPHY.TRP"
        with mock.patch.object(build.locate, "radical", return_value=Path("C:/rad")), \
                mock.patch.object(build.locate, "port", return_value=Path("C:/port")), \
                mock.patch.object(build.locate, "sources", return_value={}), \
                mock.patch.object(build, "export_livearea", return_value=self.tmp / "la") as exp_la, \
                mock.patch.object(build, "export_trophies", return_value=trp_out) as exp_trp, \
                mock.patch.object(build.subprocess, "run",
                                  side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
            with self.assertRaises(SystemExit) as e:
                build.main(["--arch", "armv7", "--game", "C:/t2d", "--rewind-output", "C:/prev"])
        self.assertEqual(e.exception.code, 0)
        self.assertEqual(len(calls), 2)
        self.assertIn("recover", calls[0])
        self.assertNotIn("vpk", calls[0])
        self.assertIn("--rewind-output", calls[0])
        exp_la.assert_called_once_with(Path("C:/rad"), game_dir="C:/t2d")
        exp_trp.assert_called_once_with(Path("C:/rad"), game_dir="C:/t2d")
        self.assertIn("vpk", calls[1])
        self.assertNotIn("--rewind-output", calls[1])
        self.assertIn("--vita-livearea", calls[1])
        self.assertEqual(calls[1][calls[1].index("--vita-livearea") + 1], str(self.tmp / "la"))
        self.assertIn("--vita-trophy", calls[1])
        self.assertEqual(calls[1][calls[1].index("--vita-trophy") + 1], f"{build.TROPHY_COMM_ID}={trp_out}")

    def test_main_cold_cache_offline_fails_closed_naming_no_livearea(self):
        cold_cache = self.tmp / "cold-store"
        out_dir = self.tmp / "cold-out"
        radical_root = Path(livearea.__file__).resolve().parents[2]
        with mock.patch.object(t2d_livearea, "DEFAULT_CONFIG", self.cfg_path), \
                mock.patch.object(t2d_livearea, "DEFAULT_STORE_DIR", cold_cache), \
                mock.patch.object(t2d_livearea, "_extract_game_bubble_sprites",
                                  return_value={"IMAGE_HIGH_T800_ARRAY_3": self.t800_sprite}), \
                mock.patch.object(build, "LIVEAREA_DIR", out_dir), \
                mock.patch.object(build, "export_trophies",
                                  side_effect=AssertionError("must fail closed on livearea before trophies")), \
                mock.patch.object(t2d_livearea.urllib.request, "urlopen",
                                  side_effect=urllib.error.URLError("offline")), \
                mock.patch.object(build.locate, "radical", return_value=radical_root), \
                mock.patch.object(build.locate, "port", return_value=Path("C:/port")), \
                mock.patch.object(build.locate, "sources", return_value={}), \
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
                mock.patch.object(build, "export_trophies") as exp_trp, \
                mock.patch.object(build.subprocess, "run",
                                  side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
            with self.assertRaises(SystemExit) as e:
                build.main(["--arch", "armv7", "--no-livearea", "--no-trophies", "vpk"])
        self.assertEqual(e.exception.code, 0)
        loc.assert_called_once_with(needs=("pipeline", "vita_target"), exe=False)
        exp_la.assert_not_called()
        exp_trp.assert_not_called()
        self.assertNotIn("--vita-livearea", calls[0])
        self.assertNotIn("--no-livearea", calls[0])
        self.assertNotIn("--vita-trophy", calls[0])
        self.assertNotIn("--no-trophies", calls[0])


if __name__ == "__main__":
    unittest.main()
