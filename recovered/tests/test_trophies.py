"""Tests for T2D's PS Vita 33-trophy CLI (`tools/t2d_trophies.py`) and `recovered/build.py` trophy wiring.

Covers:
  - Pyodide-safe module imports (zero CLI-only imports at top level),
  - `verify` and `dump` (including `--extract`) on synthetic 33-trophy / 13-language TRP archives,
  - `verify` error detection (wrong comm ID, missing SFM, bad PNG size, duplicate icons, missing signature header),
  - `verify_with_psp2pubcmd` handling (not installed, unsigned TROPCONF.SFM allowed, XML `&` note, hard error),
  - `recovered/build.py` `build_plan`, `--no-trophies`, `--vita-trophy`, `--export-trophies`,
  - zero double-generation when `scripts/vita/build.py` invokes `recovered/build.py`.

Uses synthetic in-memory images, synthetic SerializedFile texture packs, and mocked subprocesses:
no game install or Sony SDK is required.
"""

import importlib.util
import io
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / "tools" / "atlas-repack"))

import locate  # noqa: E402
RADICAL = locate.radical(exe=False, needs=("pipeline", "vita_target", "web_builder"))
locate.radical_tools("web-builder", exe=False, needs=("web_builder",))

import t2d_trophies  # noqa: E402
import trp  # noqa: E402

_build_spec = importlib.util.spec_from_file_location("t2d_build_trp_test", REPO / "recovered" / "build.py")
rec_build = importlib.util.module_from_spec(_build_spec)
_build_spec.loader.exec_module(rec_build)

_vita_spec = importlib.util.spec_from_file_location("t2d_vita_trp_test", REPO / "scripts" / "vita" / "build.py")
vita_build = importlib.util.module_from_spec(_vita_spec)
_vita_spec.loader.exec_module(vita_build)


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


def _make_synthetic_trp_resources(tmp_dir):
    """Builds a synthetic resources.assets + frametable covering all 32 achievements (incl. row 57 alias) + 13 langs."""
    pack_size = 256
    rng = np.random.default_rng(101)
    arr0 = rng.integers(20, 230, size=(pack_size, pack_size, 4), dtype=np.uint8)
    arr0[:, :, 3] = 255
    buf0 = io.BytesIO()
    Image.fromarray(arr0, "RGBA").save(buf0, format="PNG")
    png0 = buf0.getvalue()

    arr1 = np.zeros((pack_size, pack_size, 4), dtype=np.uint8)
    for idx in range(32):
        gx, gy = (idx % 8) * 32, (idx // 8) * 32
        patch = rng.integers(20, 240, size=(32, 32, 4), dtype=np.uint8)
        patch[:, :, 3] = 255
        patch[0:8, 0:8] = [idx * 7 + 10, 250 - idx * 6, (idx * 37) % 256, 255]
        top = pack_size - gy - 32
        arr1[top : top + 32, gx : gx + 32] = patch
    buf1 = io.BytesIO()
    Image.fromarray(arr1, "RGBA").save(buf1, format="PNG")
    png1 = buf1.getvalue()

    constants = {
        "IMAGE_HIGH_T800_ARRAY_3": 0,
        "IMAGE_TITLE_BACKGROUND_TOP": 1,
        "IMAGE_TITLE_BACKGROUND_BOTTOM": 2,
        "IMAGE_TITLE_FIRE": 3,
        "IMAGE_T2D_NO_FATE_LOGO": 4,
    }
    images = [
        {"row": 0, "id": 1, "name": "IMAGE_HIGH_T800_ARRAY_3", "width": 96, "height": 96, "sfw": 96, "sfh": 96,
         "frames": [{"pack": 0, "x": 0, "y": 0, "w": 96, "h": 96, "ox": 0, "oy": 0}]},
        {"row": 1, "id": 2, "name": "IMAGE_TITLE_BACKGROUND_TOP", "width": 64, "height": 32, "sfw": 64, "sfh": 32,
         "frames": [{"pack": 0, "x": 96, "y": 0, "w": 64, "h": 32, "ox": 0, "oy": 0}]},
        {"row": 2, "id": 3, "name": "IMAGE_TITLE_BACKGROUND_BOTTOM", "width": 64, "height": 32, "sfw": 64, "sfh": 32,
         "frames": [{"pack": 0, "x": 96, "y": 32, "w": 64, "h": 32, "ox": 0, "oy": 0}]},
        {"row": 3, "id": 4, "name": "IMAGE_TITLE_FIRE", "width": 64, "height": 24, "sfw": 64, "sfh": 24,
         "frames": [{"pack": 0, "x": 96, "y": 64, "w": 64, "h": 24, "ox": 0, "oy": 0}]},
        {"row": 4, "id": 5, "name": "IMAGE_T2D_NO_FATE_LOGO", "width": 80, "height": 20, "sfw": 80, "sfh": 20,
         "frames": [{"pack": 0, "x": 96, "y": 96, "w": 80, "h": 20, "ox": 0, "oy": 0}]},
    ]
    for idx in range(32):
        row_id = 57 if idx == 21 else (10 + idx)
        gx, gy = (idx % 8) * 32, (idx // 8) * 32
        constants[f"IMAGE_TROPHY_ARRAY_{idx}"] = row_id
        if idx == 21:
            constants["IMAGE_DOT_LARGE"] = row_id
        images.append({
            "row": row_id,
            "id": row_id,
            "name": "IMAGE_DOT_LARGE" if idx == 21 else f"IMAGE_TROPHY_ARRAY_{idx}",
            "width": 32, "height": 32, "sfw": 32, "sfh": 32,
            "frames": [{"pack": 1, "x": gx, "y": gy, "w": 32, "h": 32, "ox": 0, "oy": 0}],
        })

    table = {
        "rows": len(images),
        "pack_size": pack_size,
        "constants": constants,
        "images": images,
        "gaps": {},
        "problems": [],
    }
    lang_assets = []
    for _code, asset_name in t2d_trophies.LANG_ASSETS:
        lines = []
        for i in range(32):
            lines.append(f"achievement_title_{i}={asset_name.upper()} TITLE {i}")
            lines.append(f"achievement_desc_{i}={asset_name.upper()} DESC {i}")
        lang_assets.append((asset_name, ("\n".join(lines) + "\n").encode("utf-8")))

    res_path = tmp_dir / "resources.assets"
    res_path.write_bytes(_make_serialized_text_assets([("TexturePack0", png0), ("TexturePack1", png1)] + lang_assets))
    return res_path, table


class T2DTrophiesPyodideAndCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="t2d-trp-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.res_path, self.table = _make_synthetic_trp_resources(self.tmp)
        self.trp_path = self.tmp / "TROPHY.TRP"
        self.trp_bytes = t2d_trophies.build_trophies_from_resources(
            self.res_path, self.table, out_path=self.trp_path, log=None
        )

    def test_module_imports_remain_pyodide_safe(self):
        """Module-level import of tools/t2d_trophies.py must not import CLI-only packages or locate/subprocess."""
        code = (
            "import sys\n"
            "for blocked in ('dnfile', 'frametable', 'il', 't2d_provenance', 'programs', 'locate', 'port', 'subprocess'):\n"
            "    sys.modules[blocked] = None\n"
            f"sys.path[:0] = {[str(REPO / 'tools'), str(RADICAL / 'tools' / 'web-builder')]!r}\n"
            "import t2d_trophies\n"
            "assert t2d_trophies.NP_COMM_ID == 'TNFR00001_00'\n"
            "assert t2d_trophies.TROPHY_COUNT == 33\n"
            "assert hasattr(t2d_trophies, 'build_trophy_pack')\n"
        )
        r = subprocess.run([sys.executable, "-I", "-B", "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_verify_valid_trp_and_cli_no_pubcmd(self):
        info = t2d_trophies.verify_trp_file(self.trp_path, run_pubcmd=False, log=None)
        self.assertEqual(info["comm_id"], "TNFR00001_00")
        self.assertEqual(info["version"], "01.00")
        self.assertEqual(info["trophies"], 33)
        self.assertEqual(info["grades"], {"P": 1, "G": 5, "S": 12, "B": 15})
        self.assertEqual(info["points"], 1035)
        self.assertEqual(info["languages"], 13)
        self.assertEqual(info["entries"], 49)
        self.assertEqual(info["pubcmd"]["status"], "disabled (--no-pubcmd)")

        # CLI `verify --no-pubcmd` exits 0.
        lines = []
        with mock.patch("builtins.print", side_effect=lambda *a, **k: lines.append(" ".join(map(str, a)))):
            t2d_trophies.main(["verify", "--no-pubcmd", str(self.trp_path)])
        self.assertTrue(any("TNFR00001_00" in ln and "1035 pts" in ln for ln in lines), lines)

    def test_verify_rejects_corrupt_or_incomplete_trp(self):
        entries = trp.unpack_trp(self.trp_bytes)

        # 1. Wrong comm_id
        with self.assertRaisesRegex(ValueError, "npcommid"):
            t2d_trophies.verify_trp_file(self.trp_path, comm_id="ABCD12345_00", run_pubcmd=False, log=None)

        # 2. Missing localized SFM
        bad_missing = dict(entries)
        del bad_missing["TROP_17.SFM"]
        p = self.tmp / "missing_lang.trp"
        p.write_bytes(trp.pack_trp(list(bad_missing.items())))
        with self.assertRaisesRegex(ValueError, "TROP_17.SFM"):
            t2d_trophies.verify_trp_file(p, run_pubcmd=False, log=None)

        # 3. Unexpected extra entry
        bad_extra = dict(entries)
        bad_extra["EXTRA.TXT"] = b"nope"
        p = self.tmp / "extra.trp"
        p.write_bytes(trp.pack_trp(list(bad_extra.items())))
        with self.assertRaisesRegex(ValueError, "unexpected entries"):
            t2d_trophies.verify_trp_file(p, run_pubcmd=False, log=None)

        # 4. Wrong PNG dimensions
        bad_icon = dict(entries)
        buf = io.BytesIO()
        Image.new("RGBA", (100, 100), (1, 2, 3, 255)).save(buf, format="PNG")
        bad_icon["ICON0.PNG"] = buf.getvalue()
        p = self.tmp / "bad_icon.trp"
        p.write_bytes(trp.pack_trp(list(bad_icon.items())))
        with self.assertRaisesRegex(ValueError, "320x176"):
            t2d_trophies.verify_trp_file(p, run_pubcmd=False, log=None)

        # 5. Duplicate achievement icon PNGs
        bad_dup = dict(entries)
        bad_dup["TROP022.PNG"] = bad_dup["TROP001.PNG"]
        p = self.tmp / "dup_icon.trp"
        p.write_bytes(trp.pack_trp(list(bad_dup.items())))
        with self.assertRaisesRegex(ValueError, "distinct trophy PNGs"):
            t2d_trophies.verify_trp_file(p, run_pubcmd=False, log=None)

        # 6. SFM missing signature placeholder (starts with <?xml ...?>)
        bad_sig = dict(entries)
        bad_sig["TROP.SFM"] = b'<?xml version="1.0" encoding="utf-8"?>\n' + bad_sig["TROP.SFM"].split(b"\n", 1)[1]
        p = self.tmp / "bad_sig.trp"
        p.write_bytes(trp.pack_trp(list(bad_sig.items())))
        with self.assertRaisesRegex(ValueError, "Sce-Np-Trophy-Signature"):
            t2d_trophies.verify_trp_file(p, run_pubcmd=False, log=None)

    def test_verify_with_psp2pubcmd_modes(self):
        fake_exe = self.tmp / "psp2pubcmd.exe"
        fake_exe.write_bytes(b"MZ")

        # 1. Not installed -> skips cleanly
        with mock.patch.object(t2d_trophies, "find_psp2pubcmd", return_value=None):
            res = t2d_trophies.verify_with_psp2pubcmd(self.trp_path, log=None)
        self.assertFalse(res["ran"])
        self.assertIn("skipped", res["status"])

        # 2. Only `TROPCONF.SFM: Not signed.` -> allowed
        only_unsigned = mock.Mock(
            returncode=1,
            stdout="[Info]\tTROPHY.TRP: NP Comm ID = TNFR00001_00.\n[Error]\tTROPHY.TRP:TROPCONF.SFM: Not signed.\n",
            stderr="",
        )
        with mock.patch("subprocess.run", return_value=only_unsigned):
            res = t2d_trophies.verify_with_psp2pubcmd(self.trp_path, pubcmd=fake_exe, log=None)
        self.assertTrue(res["ran"])
        self.assertEqual(res["status"], "ok (unsigned TROPCONF.SFM only)")

        # 3. XML `&` entity errors -> fails with clear note about &apos;/&quot;
        xml_amp_err = mock.Mock(
            returncode=1,
            stdout=(
                "[Error]\tTROPHY.TRP:TROPCONF.SFM: Not signed.\n"
                "[Error]\tTROPHY.TRP:TROP.SFM: Invalid XML text(&). (Trophy #001 Details, Default Language)\n"
            ),
            stderr="",
        )
        with mock.patch("subprocess.run", return_value=xml_amp_err):
            with self.assertRaises(ValueError) as ctx:
                t2d_trophies.verify_with_psp2pubcmd(self.trp_path, pubcmd=fake_exe, log=None)
        self.assertIn("&apos;", str(ctx.exception))
        self.assertIn("Invalid XML text(&)", str(ctx.exception))

        # 4. Other error -> fails
        other_err = mock.Mock(
            returncode=1,
            stdout="[Error]\tTROPHY.TRP:ICON0.PNG: Invalid image size.\n",
            stderr="",
        )
        with mock.patch("subprocess.run", return_value=other_err):
            with self.assertRaisesRegex(ValueError, "Invalid image size"):
                t2d_trophies.verify_with_psp2pubcmd(self.trp_path, pubcmd=fake_exe, log=None)

    def test_dump_and_extract_roundtrip(self):
        extract_dir = self.tmp / "extracted"
        lines = []
        with mock.patch("builtins.print", side_effect=lambda *a, **k: lines.append(" ".join(map(str, a)))):
            t2d_trophies.main(["dump", str(self.trp_path), "--extract", str(extract_dir)])

        self.assertTrue(any("TNFR00001_00" in ln for ln in lines), lines)
        self.assertTrue(any("ICON0.PNG" in ln and "320x176" in ln for ln in lines), lines)
        self.assertTrue(any("[000] P" in ln and "NO FATE" in ln for ln in lines), lines)
        # Verify ASCII-safe output on Windows consoles
        for ln in lines:
            ln.encode("ascii")

        entries = trp.unpack_trp(self.trp_bytes)
        extracted = {p.name: p.read_bytes() for p in extract_dir.iterdir() if p.is_file()}
        self.assertEqual(set(extracted), set(entries))
        for name, data in entries.items():
            self.assertEqual(extracted[name], data, name)

    def test_build_cli_pack_vpk(self):
        out_trp = self.tmp / "cli-out" / "TROPHY.TRP"
        vpk_in = self.tmp / "in.vpk"
        vpk_out = self.tmp / "out.vpk"
        with zipfile.ZipFile(vpk_in, "w") as zf:
            zf.writestr("eboot.bin", b"FAKE-EBOOT")

        def fake_build(out_path=None, **kw):
            t2d_trophies._write_bytes_atomically(Path(out_path), self.trp_bytes)
            return self.trp_bytes

        with mock.patch.object(t2d_trophies, "build_trophies", side_effect=fake_build) as bt:
            t2d_trophies.main([
                "build", "--game", "C:/t2d", "--out", str(out_trp),
                "--pack-vpk", str(vpk_in), "--out-vpk", str(vpk_out), "--quiet",
            ])
        bt.assert_called_once()
        self.assertEqual(bt.call_args.kwargs["game_dir"], "C:/t2d")
        self.assertEqual(out_trp.read_bytes(), self.trp_bytes)
        with zipfile.ZipFile(vpk_out, "r") as zf:
            self.assertEqual(zf.read("sce_sys/trophy/TNFR00001_00/TROPHY.TRP"), self.trp_bytes)


class RecoveredBuildTrophyWiringTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="t2d-rec-trp-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_want_trophies_truth_table(self):
        self.assertTrue(rec_build.build_plan(["--arch", "armv7"]).trophies)
        self.assertTrue(rec_build.build_plan(["--arch=armv7", "vpk"]).trophies)
        self.assertTrue(rec_build.build_plan(["--arch", "armv7", "package", "vpk"]).trophies)
        self.assertFalse(rec_build.build_plan(["--arch", "armv7", "link"]).trophies)
        with self.assertRaisesRegex(SystemExit, "tools stage runs alone"):
            rec_build.build_plan(["--arch", "armv7", "tools", "vpk"])
        self.assertFalse(rec_build.build_plan(["--arch", "armv7", "--no-trophies", "vpk"]).trophies)
        self.assertFalse(rec_build.build_plan(["--arch", "armv7", "--vita-trophy", "TNFR00001_00=C:/t.trp", "vpk"]).trophies)
        self.assertFalse(rec_build.build_plan(["--arch", "armv7", "--vita-trophy=TNFR00001_00=C:/t.trp", "vpk"]).trophies)
        self.assertFalse(rec_build.build_plan(["--arch", "armv7", "--help"]).trophies)
        self.assertFalse(rec_build.build_plan(["--arch", "armv7", "-h"]).trophies)
        self.assertFalse(rec_build.build_plan(["--arch", "armv7", "--api-version"]).trophies)
        self.assertFalse(rec_build.build_plan(["--arch", "x64"]).trophies)
        self.assertFalse(rec_build.build_plan([]).trophies)

    def test_export_trophies_standalone_flag(self):
        trp_out = self.tmp / "TROPHY.TRP"
        with mock.patch.object(rec_build.locate, "radical", return_value=Path("C:/rad")) as loc, \
                mock.patch.object(rec_build, "export_trophies", return_value=trp_out) as exp_trp, \
                mock.patch.object(rec_build.subprocess, "run",
                                  side_effect=AssertionError("must not invoke pipeline on standalone --export-trophies")), \
                mock.patch("builtins.print"):
            rec_build.main(["--export-trophies", "--game", "C:/t2d"])
        loc.assert_called_once_with(needs=("web_builder",), exe=False)
        exp_trp.assert_called_once_with(Path("C:/rad"), game_dir="C:/t2d")

    def test_trophies_only_without_livearea_requests_web_builder(self):
        calls = []
        trp_out = self.tmp / "TROPHY.TRP"
        with mock.patch.object(rec_build.locate, "WORK", self.tmp), \
                mock.patch.object(rec_build.locate, "radical", return_value=Path("C:/rad")) as loc, \
                mock.patch.object(rec_build.locate, "port", return_value=Path("C:/port")), \
                mock.patch.object(rec_build.locate, "sources", return_value={}), \
                mock.patch.object(rec_build, "export_livearea") as exp_la, \
                mock.patch.object(rec_build, "export_trophies", return_value=trp_out) as exp_trp, \
                mock.patch.object(rec_build.subprocess, "run",
                                  side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
            with self.assertRaises(SystemExit) as e:
                rec_build.main(["--arch", "armv7", "--no-livearea", "--game", "C:/t2d", "vpk"])
        self.assertEqual(e.exception.code, 0)
        loc.assert_called_once_with(needs=("pipeline", "vita_target", "web_builder"), exe=False)
        exp_la.assert_not_called()
        exp_trp.assert_called_once_with(Path("C:/rad"), game_dir="C:/t2d")
        self.assertNotIn("--no-livearea", calls[0])
        self.assertNotIn("--vita-livearea", calls[0])
        self.assertIn("--vita-trophy", calls[0])
        self.assertEqual(calls[0][calls[0].index("--vita-trophy") + 1], f"{rec_build.TROPHY_COMM_ID}={trp_out}")

    def test_explicit_vita_trophy_suppresses_auto_generation(self):
        calls = []
        with mock.patch.object(rec_build.locate, "WORK", self.tmp), \
                mock.patch.object(rec_build.locate, "radical", return_value=Path("C:/rad")) as loc, \
                mock.patch.object(rec_build.locate, "port", return_value=Path("C:/port")), \
                mock.patch.object(rec_build.locate, "sources", return_value={}), \
                mock.patch.object(rec_build, "export_livearea") as exp_la, \
                mock.patch.object(rec_build, "export_trophies") as exp_trp, \
                mock.patch.object(rec_build.subprocess, "run",
                                  side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
            with self.assertRaises(SystemExit) as e:
                rec_build.main([
                    "--arch", "armv7", "--no-livearea",
                    "--vita-trophy", "TNFR00001_00=C:/custom/TROPHY.TRP", "vpk",
                ])
        self.assertEqual(e.exception.code, 0)
        loc.assert_called_once_with(needs=("pipeline", "vita_target"), exe=False)
        exp_la.assert_not_called()
        exp_trp.assert_not_called()
        self.assertEqual(calls[0].count("--vita-trophy"), 1)
        self.assertEqual(calls[0][calls[0].index("--vita-trophy") + 1], "TNFR00001_00=C:/custom/TROPHY.TRP")

    def test_export_trophies_failure_names_no_trophies(self):
        with mock.patch.object(t2d_trophies, "build_trophies", side_effect=RuntimeError("missing resources.assets")):
            with self.assertRaises(SystemExit) as e:
                rec_build.export_trophies(RADICAL, out_path=self.tmp / "TROPHY.TRP")
        self.assertIn("trophies:", str(e.exception.code))
        self.assertIn("--no-trophies", str(e.exception.code))

    def test_zero_double_generation_from_scripts_vita_build(self):
        """Every recovered/build.py invocation emitted by scripts/vita/build.py must disable auto-regeneration."""
        scenarios = [
            (False, False, []),
            (False, True, []),
            (True, False, []),
            (True, True, []),
            (False, False, ["--vita-trophy", "TNFR00001_00=C:/custom/TROPHY.TRP"]),
            (False, False, ["--vita-livearea", "C:/custom/la"]),
        ]
        for no_la, no_trp, rest in scenarios:
            with self.subTest(no_livearea=no_la, no_trophies=no_trp, rest=rest):
                calls = []
                a = vita_build.argparse.Namespace(
                    game=None, stages=[], no_stage=True, no_texture_pack=True,
                    no_livearea=no_la, no_trophies=no_trp,
                )
                want_la = not no_la and not vita_build._has_opt(rest, "vita-livearea")
                want_trp = not no_trp and not vita_build._has_opt(rest, "vita-trophy")
                ret_pair = (
                    vita_build.LIVEAREA_DIR if want_la else None,
                    vita_build.TROPHY_TRP if want_trp else None,
                )
                with mock.patch.object(vita_build.locate, "radical", return_value=Path("C:/rad")), \
                        mock.patch.object(vita_build, "generate_vita_assets", return_value=ret_pair), \
                        mock.patch.object(vita_build.subprocess, "run",
                                          side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
                    vita_build.build(a, list(rest))
                self.assertGreaterEqual(len(calls), 1)
                for cmd in calls:
                    # Extract arguments passed to recovered/build.py (everything after `recovered/build.py`).
                    idx = next(i for i, tok in enumerate(cmd) if str(tok).replace("\\", "/").endswith("recovered/build.py"))
                    rec_args = cmd[idx + 1 :]
                    self.assertFalse(
                        rec_build.build_plan(rec_args).trophies,
                        f"recovered/build.py would double-generate trophies for {rec_args}",
                    )
                    self.assertFalse(
                        rec_build.build_plan(rec_args).livearea,
                        f"recovered/build.py would double-generate LiveArea for {rec_args}",
                    )


    def test_export_trophies_refuses_extra_args(self):
        with self.assertRaises(SystemExit) as e:
            rec_build.main(["--arch", "armv7", "--export-trophies", "vpk"])
        self.assertIn("standalone", str(e.exception.code))

    def test_stages_after_double_dash_parsed_and_stripped(self):
        self.assertFalse(rec_build.build_plan(["--arch", "armv7", "--", "link"]).trophies)
        self.assertTrue(rec_build.build_plan(["--arch", "armv7", "--", "vpk"]).trophies)
        calls = []
        trp_out = self.tmp / "TROPHY.TRP"
        with mock.patch.object(rec_build.locate, "WORK", self.tmp), \
                mock.patch.object(rec_build.locate, "radical", return_value=Path("C:/rad")), \
                mock.patch.object(rec_build.locate, "port", return_value=Path("C:/port")), \
                mock.patch.object(rec_build.locate, "sources", return_value={}), \
                mock.patch.object(rec_build, "export_trophies", return_value=trp_out), \
                mock.patch.object(rec_build.subprocess, "run",
                                  side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
            with self.assertRaises(SystemExit) as e:
                rec_build.main(["--arch", "armv7", "--no-livearea", "--schemas", "package",
                                "--preserve-list", "link", "--", "recover", "vpk"])
        self.assertEqual(e.exception.code, 0)
        self.assertEqual(len(calls), 2)
        for cmd in calls:
            self.assertEqual(cmd[cmd.index("--schemas") + 1], "package")
            self.assertEqual(cmd[cmd.index("--preserve-list") + 1], "link")
            self.assertNotIn("--", cmd)
        self.assertEqual(calls[0].count("recover"), 1)
        self.assertNotIn("vpk", calls[0])
        self.assertEqual(calls[1].count("vpk"), 1)
        self.assertNotIn("recover", calls[1])

    def test_vita_build_rejects_forwarded_opt_outs_and_export(self):
        for flag in ("--no-trophies", "--no-livearea", "--export-trophies"):
            self.assertEqual(vita_build.owned([flag]), [flag])

    def test_verify_rejects_localized_sfm_schema_mismatch_and_platinum_dup_and_fatal_pubcmd(self):
        res_path, table = _make_synthetic_trp_resources(self.tmp)
        raw = t2d_trophies.build_trophies_from_resources(res_path, table, log=None)
        entries = trp.unpack_trp(raw)

        # Mutated localized SFM root/platform/version must fail verification.
        for bad_sfm in (
            entries["TROP_01.SFM"].replace(b"<trophyconf ", b"<unrelated ").replace(b"</trophyconf>", b"</unrelated>"),
            entries["TROP_01.SFM"].replace(b'platform="psp2"', b'platform="ps4"'),
            entries["TROP_01.SFM"].replace(b"<trophyset-version>01.00</trophyset-version>", b"<trophyset-version>02.00</trophyset-version>"),
        ):
            mut = dict(entries)
            mut["TROP_01.SFM"] = bad_sfm
            p = self.tmp / "bad_loc.trp"
            p.write_bytes(trp.pack_trp(list(mut.items())))
            with self.assertRaises(ValueError):
                t2d_trophies.verify_trp_file(p, run_pubcmd=False, radical_root=RADICAL, log=None)

        # Duplicate Platinum icon (TROP000 == TROP001) must fail verification.
        mut_plat = dict(entries)
        mut_plat["TROP000.PNG"] = mut_plat["TROP001.PNG"]
        p_plat = self.tmp / "dup_plat.trp"
        p_plat.write_bytes(trp.pack_trp(list(mut_plat.items())))
        with self.assertRaisesRegex(ValueError, "33 distinct"):
            t2d_trophies.verify_trp_file(p_plat, run_pubcmd=False, radical_root=RADICAL, log=None)

        # psp2pubcmd fatal diagnostic or abnormal exit code (-1) must fail even with unsigned notice.
        fake_pub = self.tmp / "psp2pubcmd.exe"
        fake_pub.write_bytes(b"")
        p_ok = self.tmp / "ok.trp"
        p_ok.write_bytes(raw)
        for rc, out in (
            (-1, "[Error]\tTROPHY.TRP:TROPCONF.SFM: Not signed.\n"),
            (1, "[Error]\tTROPHY.TRP:TROPCONF.SFM: Not signed.\n[Fatal]\taborted\n"),
        ):
            with mock.patch("subprocess.run", return_value=mock.Mock(returncode=rc, stdout=out, stderr="")):
                with self.assertRaises(ValueError):
                    t2d_trophies.verify_with_psp2pubcmd(p_ok, pubcmd=fake_pub, log=None)

    def test_pack_vpk_rejects_mismatched_comm_id(self):
        import export_base
        res_path, table = _make_synthetic_trp_resources(self.tmp)
        raw = t2d_trophies.build_trophies_from_resources(res_path, table, log=None)
        trp_out = self.tmp / "TROPHY.TRP"
        trp_out.write_bytes(raw)

        # 1. Explicit mismatched trophy_comm_id (last line wins).
        vpk1 = self.tmp / "bad_comm_last.vpk"
        with zipfile.ZipFile(vpk1, "w") as zf:
            zf.writestr("radical-game.txt", "trophy_comm_id TNFR00001_00\ntrophy_comm_id OTHR00001_00\n")
        self.assertEqual(t2d_trophies._effective_vpk_trophy_comm_id(vpk1), "OTHR00001_00")
        with mock.patch.object(t2d_trophies, "build_trophies", return_value=raw):
            with self.assertRaises(SystemExit) as e:
                t2d_trophies.main(["build", "--out", str(trp_out), "--pack-vpk", str(vpk1), "--quiet"])
        self.assertIn("effective trophy_comm_id", str(e.exception.code))

        # 2. Empty trophy_comm_id resets to <title_id>_00 from radical-game.txt.
        vpk2 = self.tmp / "bad_comm_reset.vpk"
        with zipfile.ZipFile(vpk2, "w") as zf:
            zf.writestr("radical-game.txt", "title_id OTHR00002\ntrophy_comm_id TNFR00001_00\ntrophy_comm_id\n")
        self.assertEqual(t2d_trophies._effective_vpk_trophy_comm_id(vpk2), "OTHR00002_00")

        # 3. Fallback to sce_sys/param.sfo via export_base.read_sfo_title_id.
        def _make_sfo(title_id: str) -> bytes:
            key = b"TITLE_ID\x00"
            val = title_id.encode("ascii") + b"\x00"
            key_off = 20 + 16
            data_off = (key_off + len(key) + 3) & ~3
            hdr = struct.pack("<4sIIII", b"\x00PSF", 0x00000101, key_off, data_off, 1)
            idx = struct.pack("<HHIII", 0, 0x0204, len(val), len(val), 0)
            pad = b"\x00" * (data_off - (key_off + len(key)))
            return hdr + idx + key + pad + val

        vpk3 = self.tmp / "bad_comm_sfo.vpk"
        with zipfile.ZipFile(vpk3, "w") as zf:
            zf.writestr("sce_sys/param.sfo", _make_sfo("OTHR00003"))
        self.assertEqual(export_base.read_sfo_title_id(_make_sfo("OTHR00003")), "OTHR00003")
        self.assertEqual(t2d_trophies._effective_vpk_trophy_comm_id(vpk3), "OTHR00003_00")

        # 4. Invalid parental-level (99 or missing license-area) across all SFMs must fail verify_trp_file.
        entries = trp.unpack_trp(raw)
        for bad_pl in (
            b'<parental-level license-area="default">99</parental-level>',
            b'<parental-level>0</parental-level>',
        ):
            mut = {
                k: (v.replace(b'<parental-level license-area="default">0</parental-level>', bad_pl) if k.endswith(".SFM") else v)
                for k, v in entries.items()
            }
            p_pl = self.tmp / "bad_pl.trp"
            p_pl.write_bytes(trp.pack_trp(list(mut.items())))
            with self.assertRaisesRegex(ValueError, "parental-level"):
                t2d_trophies.verify_trp_file(p_pl, run_pubcmd=False, radical_root=RADICAL, log=None)


if __name__ == "__main__":
    unittest.main()
