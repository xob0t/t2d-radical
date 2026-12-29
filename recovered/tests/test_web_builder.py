"""Tests for the T2D browser VPK builder (web/builder.py, scripts/vita/stage_web.py).

No game files are needed: synthetic SerializedFile texture packs, synthetic frame tables, synthetic
verified VPKs, and clean-import checks test every stage, including byte-for-byte identity with pack.py.
"""

import gzip
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'scripts'))
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(REPO / 'tools' / 'atlas-repack'))

import locate  # noqa: E402
RADICAL = locate.radical(exe=False, needs=('pipeline', 'vita_target', 'texture_pack', 'web_builder'))
sys.path.insert(0, str(RADICAL / 'tools' / 'texture-pack'))
sys.path.insert(0, str(RADICAL / 'tools' / 'web-builder'))
sys.path.insert(0, str(REPO / 'web'))
sys.path.insert(0, str(REPO / 'scripts' / 'vita'))

# Earlier tests in unittest discover (e.g. test_stage_data.py) import Radical's tools/recovered/pack.py as
# sys.modules['pack']; ensure web/builder.py resolves tools/atlas-repack/pack.py here.
_atlas_pack_file = (REPO / 'tools' / 'atlas-repack' / 'pack.py').resolve()
if 'pack' in sys.modules and Path(getattr(sys.modules['pack'], '__file__', '') or '').resolve() != _atlas_pack_file:
    del sys.modules['pack']

import builder  # noqa: E402
import export_base  # noqa: E402
import livearea  # noqa: E402
import manifest as tp_manifest  # noqa: E402
import pack as pack_mod  # noqa: E402
import programs as programs_mod  # noqa: E402
import stage_web  # noqa: E402
import t2d_livearea  # noqa: E402
import t2d_trophies  # noqa: E402
import trp  # noqa: E402

# Radical's tools/recovered/pack.py under a distinct handle (pack_mod is tools/atlas-repack/pack.py)
import importlib.util  # noqa: E402
_rp_spec = importlib.util.spec_from_file_location('radical_recovered_pack', RADICAL / 'tools' / 'recovered' / 'pack.py')
_rp_mod = importlib.util.module_from_spec(_rp_spec)
_rp_spec.loader.exec_module(_rp_mod)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _make_sfo(entries):
    keys = bytearray()
    datas = bytearray()
    index = bytearray()
    for key, val in entries:
        k_off = len(keys)
        keys += key.encode('ascii') + b'\x00'
        raw = val.encode('utf-8') + b'\x00'
        max_len = (len(raw) + 3) & ~3
        d_off = len(datas)
        datas += raw.ljust(max_len, b'\x00')
        index += struct.pack('<HHIII', k_off, 0x0204, len(raw), max_len, d_off)
    while len(keys) & 3:
        keys += b'\x00'
    key_off = 20 + len(index)
    data_off = key_off + len(keys)
    head = struct.pack('<4sIIII', b'\x00PSF', 0x00000101, key_off, data_off, len(entries))
    return bytes(head + index + keys + datas)


def _make_serialized_text_assets(assets):
    """Builds a minimal Unity SerializedFile v22 containing TextAsset (class 49) blobs."""
    obj_blobs = []
    for name, blob in assets:
        nb = name.encode('utf-8')
        pad_n = (-len(nb)) & 3
        pad_b = (-len(blob)) & 3
        obj = struct.pack('<i', len(nb)) + nb + b'\0' * pad_n + struct.pack('<i', len(blob)) + blob + b'\0' * pad_b
        obj_blobs.append(obj)

    meta = bytearray()
    meta += b'6000.0.60f1\0'
    meta += struct.pack('<i', 19)
    meta += b'\0'
    meta += struct.pack('<i', 1)
    meta += struct.pack('<i', 49) + b'\0' + struct.pack('<H', 0xFFFF) + b'\0' * 16
    meta += struct.pack('<i', len(obj_blobs))
    offset = 0
    for idx, obj in enumerate(obj_blobs, start=1):
        while len(meta) & 3:
            meta += b'\0'
        meta += struct.pack('<qQIi', idx, offset, len(obj), 0)
        offset += len(obj)

    data_offset = 48 + len(meta)
    data = b''.join(obj_blobs)
    file_size = data_offset + len(data)
    head = bytearray(48)
    struct.pack_into('>I', head, 8, 22)
    head[16] = 0
    struct.pack_into('>IQQ', head, 20, len(meta), file_size, data_offset)
    return bytes(head) + bytes(meta) + data


def _make_png(w, h, seed):
    rng = np.random.default_rng(seed)
    arr = rng.integers(0, 256, size=(h, w, 4), dtype=np.uint8)
    arr[4:h - 4, 4:w - 4, 3] = 255
    buf = io.BytesIO()
    Image.fromarray(arr, 'RGBA').save(buf, format='PNG')
    return buf.getvalue(), arr


def _pinned_passes(build_name='Steam build 24040403'):
    pinned = programs_mod.PINNED[build_name]
    pinned_cg = programs_mod.PINNED_CG[build_name]
    return [
        (bytes.fromhex(pinned[n][0]), bytes.fromhex(pinned[n][1]),
         bytes.fromhex(pinned_cg[n][0]), bytes.fromhex(pinned_cg[n][1]), kind, mask, prop)
        for n, kind, mask, prop in programs_mod.DECLARED
    ]


def _make_synthetic_lang_assets():
    """Creates all 13 localized TextAssets covering achievement_title_0..31 / achievement_desc_0..31."""
    out = []
    for _code, asset_name in t2d_trophies.LANG_ASSETS:
        lines = []
        for i in range(t2d_trophies.NUM_ACHIEVEMENTS):
            if i == 2 and asset_name == 'text_en':
                title = 'TERMINaTOR KILLS DYSON'
                desc = "COMPLETE THE 'TERMINaTOR\\nKILLS DYSON' ROUTE"
            elif i == 2 and asset_name == 'text_bpt':
                title = 'EXTERMINaDOR MATA DYSON'
                desc = 'CONCLUA "EXTERMINaDOR\\nMATA DYSON"'
            elif i == 2 and asset_name == 'text_ru':
                title = 'ТЕРМИНaТОР УБИВАЕТ ДАЙСОНА'
                desc = 'ВЫПОЛНИ МИССИЮ "ТЕРМИНaТОР\\nУБИВАЕТ ДАЙСОНА"'
            elif i == 0 and asset_name == 'text_de':
                title = 'DYSON VERSCHONEN'
                desc = 'SCHLIESSE DIE \u017eDYSON\\nVERSCHONEN\u017c-ROUTE AB'
            elif i == 0 and asset_name == 'text_pl':
                title = 'OSZCZĘDŹ DYSONA'
                desc = 'UKOŃCZ DROGĘ\\n\u017eOSZCZĘDŹ DYSONA\u017c'
            elif i == 0 and asset_name == 'text_jp':
                title = 'ダイソンを生かす'
                desc = '「ダイソンを生かす」ルートを\\nコンプリートする'
            else:
                title = f'{asset_name.upper()} TITLE {i}'
                desc = f'{asset_name.upper()} DESC\\nLINE {i}'
            lines.append(f'achievement_title_{i}={title}')
            lines.append(f'achievement_desc_{i}={desc}')
        out.append((asset_name, ('\n'.join(lines) + '\n').encode('utf-8')))
    return out


def _make_synthetic_table_and_packs():
    """Builds 3 synthetic 256x256 texture packs + frametable covering LiveArea + all 32 trophies (incl. row 57 alias)."""
    pack_size = 256
    png0, arr0 = _make_png(pack_size, pack_size, seed=11)
    png1, arr1 = _make_png(pack_size, pack_size, seed=22)
    # Pack 2 holds all 32 distinct 32x32 trophy icons in an 8x4 grid (x=0..224, y=0..96).
    rng = np.random.default_rng(33)
    arr2 = np.zeros((pack_size, pack_size, 4), dtype=np.uint8)
    for idx in range(32):
        gx, gy = (idx % 8) * 32, (idx // 8) * 32
        patch = rng.integers(20, 240, size=(32, 32, 4), dtype=np.uint8)
        patch[:, :, 3] = 255
        # Stamp unique marker color in corner so all 32 icons are guaranteed distinct.
        patch[0:8, 0:8] = [idx * 7 + 10, 250 - idx * 6, (idx * 37) % 256, 255]
        top = pack_size - gy - 32
        arr2[top : top + 32, gx : gx + 32] = patch
    buf2 = io.BytesIO()
    Image.fromarray(arr2, 'RGBA').save(buf2, format='PNG')
    png2 = buf2.getvalue()

    constants = {
        'IMAGE_HIGH_T800_ARRAY_3': 0,
        'IMAGE_TITLE_BACKGROUND_TOP': 1,
        'IMAGE_TITLE_BACKGROUND_BOTTOM': 2,
        'IMAGE_TITLE_FIRE': 3,
        'IMAGE_T2D_NO_FATE_LOGO': 4,
        'IMAGE_FONT_JP': 5,
    }
    images = [
        {
            'row': 0, 'id': 1, 'name': 'IMAGE_HIGH_T800_ARRAY_3',
            'width': 96, 'height': 96, 'sfw': 96, 'sfh': 96,
            'frames': [{'pack': 0, 'x': 0, 'y': 0, 'w': 96, 'h': 96, 'ox': 0, 'oy': 0}],
        },
        {
            'row': 1, 'id': 2, 'name': 'IMAGE_TITLE_BACKGROUND_TOP',
            'width': 64, 'height': 32, 'sfw': 64, 'sfh': 32,
            'frames': [{'pack': 0, 'x': 32, 'y': 96, 'w': 64, 'h': 32, 'ox': 0, 'oy': 0}],
        },
        {
            'row': 2, 'id': 3, 'name': 'IMAGE_TITLE_BACKGROUND_BOTTOM',
            'width': 64, 'height': 32, 'sfw': 64, 'sfh': 32,
            'frames': [{'pack': 1, 'x': 0, 'y': 0, 'w': 64, 'h': 32, 'ox': 0, 'oy': 0}],
        },
        {
            'row': 3, 'id': 4, 'name': 'IMAGE_TITLE_FIRE',
            'width': 64, 'height': 24, 'sfw': 64, 'sfh': 24,
            'frames': [{'pack': 1, 'x': 0, 'y': 32, 'w': 64, 'h': 24, 'ox': 0, 'oy': 0}],
        },
        {
            'row': 4, 'id': 5, 'name': 'IMAGE_T2D_NO_FATE_LOGO',
            'width': 80, 'height': 20, 'sfw': 80, 'sfh': 20,
            'frames': [{'pack': 1, 'x': 16, 'y': 64, 'w': 80, 'h': 20, 'ox': 0, 'oy': 0}],
        },
        {
            'row': 5, 'id': 6, 'name': 'IMAGE_FONT_JP',
            'width': 24, 'height': 24, 'sfw': 24, 'sfh': 24,
            'frames': [{'pack': 1, 'x': 96, 'y': 96, 'w': 24, 'h': 24, 'ox': 0, 'oy': 0}],
        },
    ]
    # Add 32 trophy rows, putting achievement 21 on row 57 aliased as "IMAGE_DOT_LARGE" (matching real T2D).
    for idx in range(32):
        row_id = 57 if idx == 21 else (10 + idx)
        gx, gy = (idx % 8) * 32, (idx // 8) * 32
        constants[f'IMAGE_TROPHY_ARRAY_{idx}'] = row_id
        if idx == 21:
            constants['IMAGE_DOT_LARGE'] = row_id
        images.append({
            'row': row_id,
            'id': row_id,
            'name': 'IMAGE_DOT_LARGE' if idx == 21 else f'IMAGE_TROPHY_ARRAY_{idx}',
            'width': 32, 'height': 32, 'sfw': 32, 'sfh': 32,
            'frames': [{'pack': 2, 'x': gx, 'y': gy, 'w': 32, 'h': 32, 'ox': 0, 'oy': 0}],
        })
    table = {
        'rows': len(images),
        'pack_size': pack_size,
        'constants': constants,
        'images': images,
        'gaps': {},
        'problems': [],
    }
    return table, {0: png0, 1: png1, 2: png2}, {0: arr0, 1: arr1, 2: arr2}


class WebBuilderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='t2d-web-test-'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_builder_imports_without_dnfile_or_cli_modules(self):
        """Reproduces Pyodide's package environment (no dnfile, no frametable/il/provenance/programs)."""
        code = (
            'import sys\n'
            'for blocked in ("dnfile", "frametable", "il", "t2d_provenance", "programs"):\n'
            '    sys.modules[blocked] = None\n'
            f'sys.path[:0] = {[str(REPO / "web"), str(REPO / "tools"), str(REPO / "tools" / "atlas-repack"), str(RADICAL / "tools" / "texture-pack"), str(RADICAL / "tools" / "web-builder")]!r}\n'
            'import builder, t2d_livearea, t2d_trophies, trp\n'
            'assert hasattr(builder, "inspect") and hasattr(builder, "build")\n'
            'assert hasattr(t2d_livearea, "make_livearea_files") and hasattr(t2d_trophies, "build_trophy_pack")\n'
        )
        r = subprocess.run([sys.executable, '-I', '-B', '-c', code], capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_inspect_accepts_and_rejects(self):
        bin_path = self.tmp / 'GameAssembly.dll'
        meta_path = self.tmp / 'global-metadata.dat'
        bin_bytes = b'FAKE-GAME-ASSEMBLY'
        meta_bytes = b'FAKE-METADATA'
        bin_path.write_bytes(bin_bytes)
        meta_path.write_bytes(meta_bytes)

        gp = self.tmp / 'game-pack.json'
        gp.write_text(json.dumps({
            'game': {
                'builds': [{
                    'name': 'Synthetic build 1',
                    'binary': _sha(bin_bytes),
                    'metadata': _sha(meta_bytes),
                }]
            }
        }), encoding='utf-8')

        ok = builder.inspect(str(bin_path), str(meta_path), str(gp))
        self.assertTrue(ok['ok'])
        self.assertEqual(ok['build'], 'Synthetic build 1')

        bin_path.write_bytes(b'WRONG-BINARY')
        bad = builder.inspect(str(bin_path), str(meta_path), str(gp))
        self.assertFalse(bad['ok'])
        self.assertIn('not a supported build', bad['error'])

        bin_path.unlink()
        missing = builder.inspect(str(bin_path), str(meta_path), str(gp))
        self.assertFalse(missing['ok'])
        self.assertIn('GameAssembly.dll', missing['error'])

    def test_open_pages_zero_and_negative(self):
        """Regression test for Codex finding #5: open_pages=0 must not self-evict or crash."""
        rng = np.random.default_rng(7)
        arr = rng.integers(0, 256, size=(32, 32, 4), dtype=np.uint8)
        src_u16 = builder._quantize4_u16_bottom_first(arr)
        src_ref = pack_mod.page_values(arr, 'rgba4444')
        rects_lean = [
            {'k': 0, 'x': 0, 'y': 0, 'w': 14, 'h': 14, 'key': (1, (0,)), 'scenes': {0}},
            {'k': 0, 'x': 16, 'y': 0, 'w': 14, 'h': 14, 'key': (1, (0,)), 'scenes': {0}},
            {'k': 0, 'x': 0, 'y': 16, 'w': 14, 'h': 14, 'key': (1, (1,)), 'scenes': {1}},
        ]
        rects_ref = [dict(r) for r in rects_lean]

        pages_lean = builder.pack_rgba4444_lean(rects_lean, {0: src_u16}, page=16, border=1, open_pages=0, codec='none')
        pages_ref = pack_mod.pack(rects_ref, {0: src_ref}, page=16, border=1, open_pages=0)
        self.assertEqual(len(pages_lean), len(pages_ref))
        for pl, pr in zip(pages_lean, pages_ref):
            self.assertEqual((pl.w, pl.h), (pr.w, pr.h))
            self.assertEqual(pl.stored, pack_mod.encode_values(pr.vals, 'rgba4444'))

        with self.assertRaises(ValueError):
            builder.pack_rgba4444_lean(rects_lean, {0: src_u16}, page=16, border=1, open_pages=-1)

    def test_t2d_livearea_and_trophies_helpers(self):
        # Text normalization across all T2D bitmap-font quirks.
        self.assertEqual(t2d_trophies.normalize_text('TERMINaTOR KILLS DYSON'), 'TERMINATOR KILLS DYSON')
        self.assertEqual(t2d_trophies.normalize_text('NO FaTE / JUDGMENT DaY'), 'NO FATE / JUDGMENT DAY')
        self.assertEqual(t2d_trophies.normalize_text('EXTERMINaDOR'), 'EXTERMINADOR')
        self.assertEqual(t2d_trophies.normalize_text('ТЕРМИНaТОР'), 'ТЕРМИНАТОР')
        self.assertEqual(
            t2d_trophies.normalize_text('SCHLIESSE DIE \u017eDYSON\\nVERSCHONEN\u017c-ROUTE AB'),
            'SCHLIESSE DIE "DYSON VERSCHONEN"-ROUTE AB',
        )
        self.assertEqual(
            t2d_trophies.normalize_text('「ダイソンを生かす」ルートを\\nコンプリートする', cjk=True),
            '「ダイソンを生かす」ルートをコンプリートする',
        )

        # CLI helpers: build_livearea_from_resources & build_trophies_from_resources + row-57 alias test.
        table, pngs, _arrs = _make_synthetic_table_and_packs()
        res_assets = self.tmp / 'resources-cli.assets'
        assets = [(f'TexturePack{k}', v) for k, v in sorted(pngs.items())] + _make_synthetic_lang_assets()
        res_assets.write_bytes(_make_serialized_text_assets(assets))

        # Row 57 is named IMAGE_DOT_LARGE, NOT IMAGE_TROPHY_ARRAY_21, and MUST still resolve via constants.
        t_rows = t2d_trophies.resolve_trophy_rows(table)
        self.assertEqual(t_rows[21]['row'], 57)
        self.assertEqual(t_rows[21]['name'], 'IMAGE_DOT_LARGE')

        la_dir = self.tmp / 'livearea-out'
        la_files = t2d_livearea.build_livearea_from_resources(
            res_assets, table, out_dir=la_dir, fetch_store=False, log=None
        )
        self.assertEqual(set(la_files), {'icon0.png', 'bg0.png', 'startup.png', 'pic0.png', 'template.xml'})
        collected = livearea.collect_livearea_dir(la_dir)
        validated = livearea.validate_livearea(collected)
        self.assertEqual(len(validated), 5)

        # Steam store art parity path (hero_2x.jpg + logo_2x.png; bubble always comes from game T-800 sprite)
        hero_buf = io.BytesIO()
        Image.new('RGB', (3840, 1240), (40, 20, 80)).save(hero_buf, format='JPEG')
        logo_img = Image.new('RGBA', (1280, 720), (0, 0, 0, 0))
        logo_img.paste((255, 255, 255, 255), (200, 200, 1080, 520))
        logo_buf = io.BytesIO()
        logo_img.save(logo_buf, format='PNG')
        store_art = {
            'hero_2x.jpg': hero_buf.getvalue(),
            'logo_2x.png': logo_buf.getvalue(),
        }
        la_store_dir = self.tmp / 'livearea-store-out'
        la_store = t2d_livearea.build_livearea_from_resources(
            res_assets, table, out_dir=la_store_dir, store_art=store_art, log=None
        )
        self.assertEqual(set(la_store), {'icon0.png', 'bg0.png', 'startup.png', 'pic0.png', 'template.xml'})
        self.assertEqual(la_store['icon0.png'], la_files['icon0.png'])  # bubble always comes from game T-800 sprite
        self.assertNotEqual(la_store['bg0.png'], la_files['bg0.png'])
        self.assertNotEqual(la_store['startup.png'], la_files['startup.png'])
        self.assertNotEqual(la_store['pic0.png'], la_files['pic0.png'])
        self.assertEqual(len(livearea.validate_livearea(livearea.collect_livearea_dir(la_store_dir))), 5)
        # Missing T-800 game bubble sprite fails closed instead of falling back to Steam or a solid fill
        with self.assertRaisesRegex(ValueError, 'IMAGE_HIGH_T800_ARRAY_3'):
            t2d_livearea.make_livearea_files({}, store_art=store_art, log=None)
        # Corrupt/captive-portal store bytes fall back cleanly to in-game art without crashing
        la_corrupt = t2d_livearea.build_livearea_from_resources(
            res_assets,
            table,
            store_art={'hero_2x.jpg': b'<html>portal</html>', 'logo_2x.png': b'not-a-png'},
            log=None,
        )
        self.assertEqual(la_corrupt['bg0.png'], la_files['bg0.png'])
        self.assertEqual(la_corrupt['startup.png'], la_files['startup.png'])
        self.assertEqual(la_corrupt['pic0.png'], la_files['pic0.png'])

        trp_path = self.tmp / 'trophies' / 'TROPHY.TRP'
        trp_bytes = t2d_trophies.build_trophies_from_resources(res_assets, table, out_path=trp_path, log=None)
        self.assertEqual(trp_path.read_bytes(), trp_bytes)
        entries = trp.verify_trp_comm_id(trp_bytes, 'TNFR00001_00')
        self.assertIn('TROPCONF.SFM', entries)
        self.assertIn('TROP.SFM', entries)
        self.assertIn('ICON0.PNG', entries)
        for code, _asset in t2d_trophies.LANG_ASSETS:
            self.assertIn(f'TROP_{code}.SFM', entries)
        for tid in range(33):
            self.assertIn(f'TROP{tid:03d}.PNG', entries)
        # Verify normalization landed in XML (no raw TERMINaTOR, no ž/ż).
        self.assertIn(b'TERMINATOR KILLS DYSON', entries['TROP.SFM'])
        self.assertNotIn(b'TERMINaTOR', entries['TROP.SFM'])
        self.assertNotIn('\u017e'.encode('utf-8'), entries['TROP_04.SFM'])
        self.assertNotIn('\u017c'.encode('utf-8'), entries['TROP_16.SFM'])
        self.assertIn('ТЕРМИНАТОР'.encode('utf-8'), entries['TROP_08.SFM'])
        self.assertIn('EXTERMINADOR'.encode('utf-8'), entries['TROP_17.SFM'])
        # All 32 achievement PNGs must be distinct.
        ach_pngs = {entries[f'TROP{tid:03d}.PNG'] for tid in range(1, 33)}
        self.assertEqual(len(ach_pngs), 32)

    def test_build_matches_pack_py_byte_for_byte_and_makes_livearea(self):
        table, pngs, decoded = _make_synthetic_table_and_packs()
        res_assets = self.tmp / 'resources.assets'
        assets = [(f'TexturePack{k}', v) for k, v in sorted(pngs.items())] + _make_synthetic_lang_assets() + [
            ('unrelated', b'hello'),
        ]
        res_assets.write_bytes(_make_serialized_text_assets(assets))

        scenes_json = {
            'scenes': [
                {'name': 'Title', 'keys': ['app:Title']},
                {'name': 'Level1', 'keys': ['level:11']},
                {'name': 'Level2', 'keys': ['level:12']},
            ],
            'images': {
                'IMAGE_HIGH_T800_ARRAY_3': [0, 1, 2],
                'IMAGE_TITLE_BACKGROUND_TOP': [0],
                'IMAGE_TITLE_BACKGROUND_BOTTOM': [0, 1],
                'IMAGE_TITLE_FIRE': [1],
                'IMAGE_T2D_NO_FATE_LOGO': [2],
            },
        }
        build_name = 'Steam build 24040403'
        passes = _pinned_passes(build_name)

        base_dir = self.tmp / 'base'
        base_dir.mkdir()
        (base_dir / 'frametable.json').write_text(json.dumps(table), encoding='utf-8')
        (base_dir / 'scenes.json').write_text(json.dumps(scenes_json), encoding='utf-8')
        (base_dir / 'passes.json').write_text(
            json.dumps(stage_web.make_open_passes_doc('f' * 64, build_name)), encoding='utf-8'
        )

        # Mismatched expected_radical_sources must be rejected by builder.build().
        with self.assertRaises(ValueError):
            builder.build(
                str(res_assets),
                str(base_dir),
                str(self.tmp / 'bad-rs'),
                build_name,
                log=lambda *_a: None,
                expected_radical_sources='0' * 64,
            )

        web_out = self.tmp / 'web-out'
        summary = builder.build(
            str(res_assets),
            str(base_dir),
            str(web_out),
            build_name,
            log=lambda *_a: None,
            page=64,
            border=1,
            open_pages=2,
            global_frac=0.5,
            codec='lz4',
            how='groups',
            expected_radical_sources='f' * 64,
        )
        self.assertGreater(summary['pages'], 0)
        self.assertEqual(summary['rects'], 38)
        self.assertGreater(summary['trophy_bytes'], 0)

        ref_out = self.tmp / 'ref-out'
        ref_out.mkdir()
        use, _ = pack_mod.scene_use(table, scenes_json)
        rects = []
        for im in table['images']:
            for f in im['frames']:
                r = {'k': f['pack'], 'x': f['x'], 'y': f['y'], 'w': f['w'], 'h': f['h'],
                     'scenes': set(use.get(im['row'], ())), 'names': {im['name']}}
                r['key'] = pack_mod.group_key(r['scenes'], im['name'], len(scenes_json['scenes']), 0.5)
                rects.append(r)
        scene_keys = [sc['keys'] for sc in scenes_json['scenes']]
        pack_mod.write_pack(ref_out, rects, decoded, pngs, 'rgba4444', 64, 1, passes, open_pages=2,
                            codec='lz4', how='groups', scene_keys=scene_keys)

        self.assertEqual((web_out / 'pages.bin').read_bytes(), (ref_out / 'pages.bin').read_bytes())
        self.assertEqual((web_out / 'manifest.bin').read_bytes(), (ref_out / 'manifest.bin').read_bytes())

        bad = tp_manifest.verify_pack(web_out, (web_out / 'manifest.bin').read_bytes(), tp_manifest.lz4_decoder())
        self.assertEqual(bad, [])

        # Validate LiveArea PNGs against Radical's strict PS Vita promoter checks.
        vpk_livearea = {
            livearea.FLAT_LIVEAREA_MAP[fname]: (web_out / fname).read_bytes()
            for fname in ('icon0.png', 'bg0.png', 'startup.png', 'pic0.png')
        }
        vpk_livearea[livearea.FLAT_LIVEAREA_MAP['template.xml']] = livearea.TEMPLATE_XML.encode('utf-8')
        livearea.validate_livearea(vpk_livearea)

        # Validate generated TROPHY.TRP round-trip.
        trp_entries = trp.verify_trp_comm_id((web_out / 'TROPHY.TRP').read_bytes(), 'TNFR00001_00')
        self.assertEqual(len({trp_entries[f'TROP{i:03d}.PNG'] for i in range(1, 33)}), 32)
        for code, _asset in t2d_trophies.LANG_ASSETS:
            self.assertIn(f'TROP_{code}.SFM', trp_entries)

    def _make_open_base_fixture(self, root: Path) -> Path:
        tc_dir = root / 'aot-tc'
        tc_dir.mkdir(parents=True)
        pin = stage_web.load_aot_toolchain_pin()
        fake_pin = json.loads(json.dumps(pin))
        for name, spec in fake_pin['artifacts'].items():
            payload = f'synthetic-{name}'.encode('ascii')
            (tc_dir / spec['asset']).write_bytes(payload)
            spec['size'] = len(payload)
            spec['sha256'] = _sha(payload)
        fake_tc_json = root / 'aot-toolchain.json'
        fake_tc_json.write_text(json.dumps(fake_pin) + '\n', encoding='utf-8')

        wasm_fw = root / 't2d-aot-wasm' / 'wwwroot' / '_framework'
        wasm_fw.mkdir(parents=True)
        (wasm_fw / 'dotnet.js').write_bytes(b'export const dotnet = {};\n')
        (wasm_fw / 'dotnet.native.wasm').write_bytes(b'\x00asm\x01\x00\x00\x00')
        (wasm_fw / 'dotnet.native.wasm.br').write_bytes(b'skip-br')
        (wasm_fw / 'dotnet.native.wasm.gz').write_bytes(b'skip-gz')

        unity_rt = root / 'unity-6000' / 'Managed'
        unity_rt.mkdir(parents=True)
        fake_unity_digests = {}
        for name in stage_web.unity_runtime.UNITY_6000_MODULES:
            payload = f'u6-{name}'.encode('ascii')
            (unity_rt / name).write_bytes(payload)
            fake_unity_digests[name] = _sha(payload)
        self._fake_unity_digests = fake_unity_digests

        schemas_dir = root / 'typetrees'
        schemas_dir.mkdir()
        for sv in stage_web.SCHEMAS:
            (schemas_dir / f'{sv}.bin').write_bytes(f'RTTS-{sv}'.encode('ascii'))

        scenes = root / 'scenes.json'
        scenes.write_text('{"scenes": [], "images": {}}\n', encoding='utf-8')
        sig = root / 'unity-6000.0.60f1-windows-x64.sig'
        sig.write_bytes(b'REWIND-SIG-SYNTHETIC')

        base_out = root / 'site' / 'web' / 'base'
        rule = root / 'tools/downgrade/repairs/rules/Fake.cs'
        rule.parent.mkdir(parents=True, exist_ok=True)
        rule.write_text('// Synthetic input for game pack validation')
        stage_web.stage_open_base(
            base_out,
            radical_root=RADICAL,
            aot_toolchain_dir=tc_dir,
            t2d_aot_wasm_dir=root / 't2d-aot-wasm',
            unity_runtime_dir=root / 'unity-6000',
            schemas_dir=schemas_dir,
            scenes_path=scenes,
            signatures_path=sig,
            vita_port_dir=root,
            version='v1.7.2',
            pin_path=fake_tc_json,
            unity_module_digests=fake_unity_digests,
        )
        self.assertEqual((base_out / "version.txt").read_text(encoding="utf-8").strip(), "v1.7.2")
        self.assertIn(b"01.72\x00", (base_out / "param.sfo").read_bytes())
        return base_out

    def test_stage_open_base_assemble_site_and_js_validation(self):
        site = self.tmp / 'site'
        stage_web.assemble_site(site, radical_root=RADICAL)
        for rel in (
            'index.html', '.nojekyll', 'web/index.html', 'web/style.css', 'web/app.js',
            'web/worker.js', 'web/aot_t2d_worker.js', 'web/t2d_aot_wasm.mjs',
            'web/py_runtime.js', 'web/browser_build.js', 'web/browser_compile.js', 'web/dotnet_aot.mjs',
            'web/worker_helpers.js', 'web/zip_stream.js', 'web/aot_tar.js', 'web/aot_compile.js',
            'web/aot_pool.js', 'web/aot_worker.js', 'web/wasi_vfs.js', 'web/relpack.js', 'web/fself.js',
            'web/builder.py', 'recovered/game-pack.json', 'tools/port.py', 'tools/t2d_livearea.py',
            'tools/t2d_trophies.py', 'tools/atlas-repack/packs.py', 'tools/atlas-repack/pack.py',
            'tools/texture-pack/manifest.py', 'tools/web-builder/livearea.py', 'tools/web-builder/trp.py',
            'tools/web-builder/cg_jobs.py', 'web/py/packages.zip', 'web/py/files.json',
            'tools/recovered/unityfs.py', 'tools/recovered/persistent_calls.py', 'tools/recovered/engine_classes.py',
        ):
            self.assertTrue((site / rel).is_file(), f'missing staged file: {rel}')
        self.assertFalse((site / 'web' / 'base-release.txt').exists())

        # A cached v8 worker cannot provide steps.json to the new managed entry point.
        for parent, child in (('index.html', 'app.js'), ('app.js', 'worker.js'),
                              ('app.js', 'aot_t2d_worker.js'), ('aot_t2d_worker.js', 't2d_aot_wasm.mjs'),
                              ('aot_t2d_worker.js', 'browser_compile.js')):
            self.assertIn(child + '?v=9', (site / 'web' / parent).read_text(encoding='utf-8'))

        # Verify web/py/packages.zip and files.json contain pure-Python UnityPy & tpk_ar without native binaries.
        py_files_doc = json.loads((site / 'web' / 'py' / 'files.json').read_text(encoding='utf-8'))
        self.assertEqual([e['path'] for e in py_files_doc['files']], ['packages.zip'])
        pkg_bytes = (site / 'web' / 'py' / 'packages.zip').read_bytes()
        self.assertEqual(py_files_doc['files'][0]['size'], len(pkg_bytes))
        self.assertEqual(py_files_doc['files'][0]['sha256'], _sha(pkg_bytes))
        with zipfile.ZipFile(io.BytesIO(pkg_bytes)) as zf:
            names = zf.namelist()
            self.assertTrue(any(n.startswith('UnityPy/') for n in names))
            self.assertTrue(any(n.startswith('tpk_ar/') for n in names))
            self.assertFalse(any(n.endswith(('.pyd', '.so', '.dll', '.pyc')) for n in names))

        base = self._make_open_base_fixture(self.tmp)
        manifest = stage_web.validate_base_dir(base, radical_root=RADICAL)
        self.assertEqual(manifest['format'], 3)
        self.assertEqual(manifest['aot_mode'], 'browser')
        self.assertEqual(manifest['aot_backend'], 'dn2cpp')
        self.assertEqual(manifest['title_id'], 'TNFR00001')
        self.assertNotIn('encryption', manifest)

        paths = {e['path'] for e in manifest['files']}
        self.assertNotIn('eboot.bin', paths)
        self.assertNotIn('frametable.json.gz', paths)
        self.assertNotIn('cg-jobs.bin', paths)
        self.assertNotIn('shader-cache.bin', paths)
        self.assertIn('builtin-cg.json', paths)
        self.assertFalse(any(p.endswith('.enc') for p in paths))
        self.assertFalse(any(p.startswith('il2cpp_data/') for p in paths))
        self.assertIn('aot/t2d-aot-wasm/_framework/dotnet.js', paths)
        self.assertIn('aot/t2d-aot-wasm/_framework/dotnet.native.wasm', paths)
        self.assertNotIn('aot/t2d-aot-wasm/_framework/dotnet.native.wasm.br', paths)
        self.assertNotIn('aot/t2d-aot-wasm/_framework/dotnet.native.wasm.gz', paths)
        self.assertEqual(export_base.read_sfo_title_id((base / 'param.sfo').read_bytes()), 'TNFR00001')

        # Deterministic AOT archives + pinned SHA-256 rejection for tampered Unity modules
        sig = self.tmp / 'unity-6000.0.60f1-windows-x64.sig'
        self.assertEqual(stage_web.pack_t2d_aot_sources(REPO, sig, []), stage_web.pack_t2d_aot_sources(REPO, sig, []))
        self.assertEqual(
            stage_web.pack_unity_6000_bundle(self.tmp / 'unity-6000', expected_digests=self._fake_unity_digests),
            stage_web.pack_unity_6000_bundle(self.tmp / 'unity-6000', expected_digests=self._fake_unity_digests),
        )
        # Default pinned digests must reject synthetic/tampered Unity module files
        with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
            stage_web.pack_unity_6000_bundle(self.tmp / 'unity-6000')
        with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
            stage_web.unity_runtime.verify_modules(self.tmp / 'unity-6000' / 'Managed')

        # Destination guardrails: tracked web/ directory and arbitrary non-empty dirs must be rejected
        with self.assertRaisesRegex(ValueError, 'tracked repository path'):
            stage_web.assemble_site(REPO / 'web', radical_root=RADICAL)
        unrelated = self.tmp / 'unrelated-dir'
        unrelated.mkdir()
        (unrelated / 'index.html').write_text('do not delete', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'staging markers'):
            stage_web.assemble_site(unrelated, radical_root=RADICAL)
        self.assertEqual((unrelated / 'index.html').read_text(encoding='utf-8'), 'do not delete')
        # Re-assembling an already-staged site (which has .radical-web-site + .nojekyll) succeeds
        site2 = self.tmp / 'site-reassemble'
        stage_web.assemble_site(site2, radical_root=RADICAL)
        stage_web.assemble_site(site2, radical_root=RADICAL)

        # Verify browser web/app.js readOpenBaseManifest + parseDeclaredCgPrograms + t2d_aot_wasm.mjs loader
        node = shutil.which('node')
        if node:
            for js_file in (
                REPO / 'web' / 'app.js',
                REPO / 'web' / 'worker.js',
                REPO / 'web' / 'aot_t2d_worker.js',
                REPO / 'tools' / 'web-aot' / 't2d_aot_wasm.mjs',
            ):
                r = subprocess.run([node, '--check', str(js_file)], capture_output=True, text=True, check=False)
                self.assertEqual(r.returncode, 0, f'{js_file}: {r.stderr}')

            app_url = (site / 'web' / 'app.js').as_uri()
            loader_url = (site / 'web' / 't2d_aot_wasm.mjs').as_uri()
            cg_text = (base / 'cg' / 'cg-programs.txt').read_text(encoding='utf-8')
            script = f"""
import assert from 'node:assert/strict';
import {{ readOpenBaseManifest, parseDeclaredCgPrograms }} from {json.dumps(app_url)};
import {{ loadT2dAotWasm }} from {json.dumps(loader_url)};

const ok = readOpenBaseManifest({json.dumps(manifest)});
assert.equal(ok.titleId, 'TNFR00001');
assert.equal(ok.vpkEntries.some(([d]) => d === 'eboot.bin'), false);
const declaredCg = parseDeclaredCgPrograms({json.dumps(cg_text)});
assert.ok(declaredCg.has('cg/textured.vert.cg'));
assert.ok(declaredCg.has('cg/normal.frag.cg'));
assert.throws(
  () => parseDeclaredCgPrograms('radical-cg-programs 1\\nprogram\\tSprites/Default\\t0\\t-\\ttextured.vert.cg\\tnormal.frag.cg\\nprogram\\tSprites/Default\\t0\\t-\\ttextured.vert.cg\\tnormal.frag.cg\\n'),
  /Duplicate program declaration/,
);
for (const badKw of ['A A', 'A,B', 'A!']) {{
  assert.throws(
    () => parseDeclaredCgPrograms(`radical-cg-programs 1\\nprogram\\tSprites/Default\\t0\\t${{badKw}}\\ttextured.vert.cg\\tnormal.frag.cg\\n`),
    /Invalid keywords/,
  );
}}
assert.throws(
  () => parseDeclaredCgPrograms('radical-cg-programs 1\\nprogram\\tSprites/Default\\t0\\tA B\\ttextured.vert.cg\\tnormal.frag.cg\\nprogram\\tSprites/Default\\t0\\tB A\\ttextured.vert.cg\\tnormal.frag.cg\\n'),
  /Duplicate program declaration/,
);

// Reject forbidden game-derived files (eboot.bin, frametable.json.gz, cg-jobs.bin, shader-cache.bin, .enc, il2cpp_data/)
for (const bad of ['eboot.bin', 'frametable.json.gz', 'cg-jobs.bin', 'shader-cache.bin', 'aot/eboot.bin', 'param.sfo.enc', 'il2cpp_data/Metadata/global-metadata.dat']) {{
  const m = structuredClone({json.dumps(manifest)});
  m.files.push({{ path: bad, size: 4, sha256: '9'.repeat(64) }});
  assert.throws(() => readOpenBaseManifest(m), /forbidden game-derived/);
}}

// Reject unlisted paths
for (const bad of ['aot/extra.bin', 'cg/extra.json', 'aot/t2d-aot-wasm/_framework/leak.json']) {{
  const m = structuredClone({json.dumps(manifest)});
  m.files.push({{ path: bad, size: 4, sha256: '9'.repeat(64) }});
  assert.throws(() => readOpenBaseManifest(m), /unlisted path/);
}}

// Verified .NET 11 module loader contract (synchronous URL for dotnetjs, Response for dotnetwasm, reject unverified)
const fakeDotnetJs = `
const scriptUrl = import.meta.url;
export const dotnet = {{
  _loader: null,
  withModuleConfig() {{ return this; }},
  withResourceLoader(fn) {{ this._loader = fn; return this; }},
  async create() {{
    const baseDir = scriptUrl.slice(0, scriptUrl.lastIndexOf('/') + 1);
    const rtUrl = this._loader('dotnetjs', 'dotnet.runtime.fake.js', new URL('dotnet.runtime.fake.js', baseDir).toString());
    assert.equal(typeof rtUrl, 'string');
    const rtMod = await import(rtUrl);
    assert.equal(rtMod.tag, 'verified-t2d-rt');
    const wasmResp = await this._loader('dotnetwasm', 'dotnet.native.wasm', new URL('dotnet.native.wasm', baseDir).toString());
    assert.ok(wasmResp instanceof Response);
    assert.throws(() => this._loader('dotnetjs', 'evil.js', 'https://example.invalid/_framework/evil.js'), /Unverified \\.NET JS module/);
    return {{
      Module: {{ FS: globalThis.fakeFs }},
      async getAssemblyExports(name) {{
        assert.equal(name, 'dn2cpp.dll');
        return {{ T2dAotExports: {{ RunFullT2dManagedPipeline: globalThis.translate }} }};
      }},
    }};
  }},
}};
`;
const enc = new TextEncoder();
const blobs = new Map([
  ['dotnet.js', enc.encode(fakeDotnetJs)],
  ['dotnet.runtime.fake.js', enc.encode("export const tag = 'verified-t2d-rt';\\n")],
  ['dotnet.native.wasm', new Uint8Array([0, 97, 115, 109])],
]);
const files = new Map();
globalThis.fakeFs = {{
  mkdirTree() {{}},
  writeFile: (name, bytes) => files.set(name, bytes),
  readFile: name => files.get(name),
  unlink: name => files.delete(name),
  readdir: dir => [...files.keys()].filter(path => path.startsWith(dir + '/')).map(path => path.slice(dir.length + 1)),
  stat: () => ({{ mode: 0 }}),
  isDir: () => false,
  rmdir() {{}},
}};
globalThis.translate = (binary, meta, sig, unity, bcl, src, gate, work, out, table, calls, classes) => {{
  assert.equal(files.get(gate.replace('gate.txt', 'steps.json'))[0], 13);
  assert.deepEqual([binary, meta, sig, unity + '/u.dll', bcl + '/b.dll', src + '/a.cs', gate, calls, classes]
    .map(path => files.get(path)[0]), [1, 2, 3, 4, 5, 6, 7, 8, 9]);
  files.set(out + '/generated.h', Uint8Array.of(10));
  files.set(out + '/game.cpp', Uint8Array.of(11));
  files.set(table, Uint8Array.of(12));
  return 0;
}};
const loaded = await loadT2dAotWasm('https://verified-only.invalid/base/aot/t2d-aot-wasm/_framework/', {{
  frameworkJsNames: ['dotnet.js', 'dotnet.runtime.fake.js'],
  verifyResource: async (name) => {{
    const b = blobs.get(name);
    if (!b) throw new Error(`unexpected ${{name}}`);
    return b;
  }},
}});
const result = loaded.runPipeline({{
  gameBinaryBytes: [1], metadataBytes: [2], signaturesBytes: [3],
  unity6000Dlls: [['u.dll', [4]]], bclDlls: [['b.dll', [5]]], incontrolSources: [['a.cs', [6]]],
  stepsBytes: [13], gateBytes: [7], persistentCallsBytes: Uint8Array.of(8), engineClassesBytes: Uint8Array.of(9),
}});
assert.deepEqual([result.generatedH[0], result.cppFiles.get('game.cpp')[0], result.frametableJson[0]], [10, 11, 12]);
assert.equal(files.size, 0);
console.log('T2D_JS_OK');
"""
            r = subprocess.run([node, '--input-type=module', '-e', script], capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, f'stdout={r.stdout}\nstderr={r.stderr}')
            self.assertEqual(r.stdout.strip(), 'T2D_JS_OK')

    def test_validate_open_base_rejects_tamper_forbidden_and_undeclared_cg(self):
        base = self._make_open_base_fixture(self.tmp)
        stage_web.validate_base_dir(base, radical_root=RADICAL)

        # Stray unmanifested file rejected
        stray = base / 'stray.txt'
        stray.write_bytes(b'oops')
        with self.assertRaisesRegex(ValueError, 'unexpected files'):
            stage_web.validate_base_dir(base, radical_root=RADICAL)
        stray.unlink()

        mpath = base / 'base-manifest.json'
        orig = mpath.read_text(encoding='utf-8')

        # Forbidden hosted eboot.bin / frametable.json.gz / cg-jobs.bin / shader-cache.bin rejected
        for bad_rel in ('eboot.bin', 'frametable.json.gz', 'cg-jobs.bin', 'shader-cache.bin', 'aot/eboot.bin'):
            m = json.loads(orig)
            bp = base / bad_rel
            bp.write_bytes(b'BAD')
            m['files'].append({'path': bad_rel, 'size': 3, 'sha256': _sha(b'BAD')})
            mpath.write_text(json.dumps(m), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'forbidden'):
                stage_web.validate_base_dir(base, radical_root=RADICAL)
            bp.unlink()

        # Undeclared cg/unused-test.cg rejected
        m = json.loads(orig)
        ucg = base / 'cg' / 'unused-test.cg'
        ucg.write_bytes(b'void main() {}')
        m['files'].append({'path': 'cg/unused-test.cg', 'size': 14, 'sha256': _sha(b'void main() {}')})
        mpath.write_text(json.dumps(m), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'shader files do not match cg-programs.txt'):
            stage_web.validate_base_dir(base, radical_root=RADICAL)
        ucg.unlink()

        # Missing aot_toolchain.llvm_uncompressed rejected
        m = json.loads(orig)
        del m['aot_toolchain']
        mpath.write_text(json.dumps(m), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'llvm_uncompressed'):
            stage_web.validate_base_dir(base, radical_root=RADICAL)

        # Tampered sha256 rejected
        mpath.write_text(orig, encoding='utf-8')
        sfo_p = base / 'param.sfo'
        saved = sfo_p.read_bytes()
        sfo_p.write_bytes(bytes([saved[0] ^ 0xFF]) + saved[1:])
        with self.assertRaisesRegex(ValueError, 'sha256'):
            stage_web.validate_base_dir(base, radical_root=RADICAL)
        sfo_p.write_bytes(saved)

        # Duplicate program declaration and malformed keywords in cg/cg-programs.txt rejected
        for bad_kw in ('A A', 'A,B', 'A!'):
            with self.assertRaisesRegex(ValueError, 'bad keywords'):
                stage_web.parse_cg_programs_manifest(
                    f'radical-cg-programs 1\nprogram\tSprites/Default\t0\t{bad_kw}\ttextured.vert.cg\tnormal.frag.cg\n'
                )
        with self.assertRaisesRegex(ValueError, 'duplicate program'):
            stage_web.parse_cg_programs_manifest(
                'radical-cg-programs 1\n'
                'program\tSprites/Default\t0\tA B\ttextured.vert.cg\tnormal.frag.cg\n'
                'program\tSprites/Default\t0\tB A\ttextured.vert.cg\tnormal.frag.cg\n'
            )
        cg_p = base / 'cg' / 'cg-programs.txt'
        saved_cg = cg_p.read_bytes()
        first_prog = next(l for l in saved_cg.decode('utf-8').splitlines() if l.startswith('program\t'))
        dup_cg = saved_cg + (first_prog + '\n').encode('utf-8')
        cg_p.write_bytes(dup_cg)
        m = json.loads(orig)
        for e in m['files']:
            if e['path'] == 'cg/cg-programs.txt':
                e['size'] = len(dup_cg)
                e['sha256'] = _sha(dup_cg)
        mpath.write_text(json.dumps(m), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'duplicate program'):
            stage_web.validate_base_dir(base, radical_root=RADICAL)
        cg_p.write_bytes(saved_cg)
        mpath.write_text(orig, encoding='utf-8')

        # Corrupt builtin-cg.json rejected
        bcg_p = base / 'builtin-cg.json'
        saved_bcg = bcg_p.read_bytes()
        bad_bcg = b'{"format": 999}\n'
        bcg_p.write_bytes(bad_bcg)
        m = json.loads(orig)
        for e in m['files']:
            if e['path'] == 'builtin-cg.json':
                e['size'] = len(bad_bcg)
                e['sha256'] = _sha(bad_bcg)
        mpath.write_text(json.dumps(m), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'builtin-cg.json'):
            stage_web.validate_base_dir(base, radical_root=RADICAL)
        bcg_p.write_bytes(saved_bcg)
        mpath.write_text(orig, encoding='utf-8')

    def test_make_cg_jobs_generates_valid_rcgj_bundle(self):
        from unittest.mock import patch
        import cg_jobs as rad_cg_jobs
        import export_builtin_cg

        base_dir = self.tmp / 'cg-base'
        (base_dir / 'cg').mkdir(parents=True)
        bcg = export_builtin_cg.extract_builtin_cg(RADICAL)
        (base_dir / 'builtin-cg.json').write_text(json.dumps(bcg, separators=(',', ':')) + '\n', encoding='utf-8')
        shutil.copytree(REPO / 'recovered' / 'cg', base_dir / 'cg', dirs_exist_ok=True)

        data_dir = self.tmp / 'cg-data'
        data_dir.mkdir()
        out_dir = self.tmp / 'cg-out'
        out_dir.mkdir()

        with self.assertRaises(rad_cg_jobs.CgJobsError):
            builder.make_cg_jobs(str(data_dir), str(base_dir), str(out_dir), log=lambda *_a: None)

        fake_shader = rad_cg_jobs.ShaderSpec(
            name='Unlit/NormalShader',
            subshaders=[[rad_cg_jobs.PassSpec(
                pass_index=0,
                vs_variants=[rad_cg_jobs.VariantSpec()],
                ps_variants=[rad_cg_jobs.VariantSpec()],
            )]],
        )
        with patch.object(rad_cg_jobs, 'collect_shaders_from_data_dir', return_value=[fake_shader]):
            stats = builder.make_cg_jobs(str(data_dir), str(base_dir), str(out_dir), log=lambda *_a: None)
        self.assertGreaterEqual(stats['jobs'], 4)
        self.assertGreater(stats['bytes'], 12)
        blob = (out_dir / 'cg-jobs.bin').read_bytes()
        self.assertTrue(blob.startswith(b'RCGJ'))
        decoded = rad_cg_jobs.decode_cg_jobs(blob)
        self.assertEqual(len(decoded), stats['jobs'])
        self.assertTrue(any('Unlit/NormalShader' in j.label for j in decoded))


if __name__ == '__main__':
    unittest.main()
