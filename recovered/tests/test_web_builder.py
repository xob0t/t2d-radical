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
            'for blocked in ("dnfile", "frametable", "il", "provenance", "programs"):\n'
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
        with gzip.open(base_dir / 'frametable.json.gz', 'wb') as gz:
            gz.write(json.dumps(table).encode('utf-8'))
        (base_dir / 'scenes.json').write_text(json.dumps(scenes_json), encoding='utf-8')
        (base_dir / 'passes.json').write_text(
            json.dumps(stage_web.serialize_passes(build_name, passes, radical_sources='f' * 64)), encoding='utf-8'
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

    def _make_fake_repo_and_vpk(self, build_name='Steam build 24040403', backend='il2cpp'):
        fake_repo = self.tmp / f'repo-{backend}'
        (fake_repo / 'work').mkdir(parents=True)
        shutil.copytree(REPO / 'web', fake_repo / 'web', ignore=shutil.ignore_patterns('base', '__pycache__'))
        shutil.copytree(REPO / 'tools', fake_repo / 'tools', ignore=shutil.ignore_patterns('__pycache__'))
        pack_dir = fake_repo / 'recovered'
        pack_dir.mkdir()
        gp = {
            'format': 1,
            'name': 't2d',
            'game': {
                'binary': 'GameAssembly.dll',
                'metadata': 'Terminator 2D NO FATE_Data/il2cpp_data/Metadata/global-metadata.dat',
                'builds': [{'name': build_name, 'binary': 'a' * 64, 'metadata': 'b' * 64}],
            },
            'vita': {
                'title_id': 'TNFR00001',
                'title': 'Terminator 2D: NO FATE',
                'short_title': 'T2D NO FATE',
                'data': 'ux0:radical-data/t2d/Data',
                'platform': 'WindowsPlayer',
                'texture_pack': 'ux0:radical-data/t2d/texture-pack-f8/manifest.bin',
                'cg_programs': 'cg/cg-programs.txt',
            },
            'assemblies': [{'name': 'Assembly-CSharp'}],
        }
        (pack_dir / 'game-pack.json').write_text(json.dumps(gp), encoding='utf-8')
        shutil.copytree(REPO / 'recovered' / 'cg', pack_dir / 'cg')
        loaded = _rp_mod.load(str(pack_dir))

        rec_dir = fake_repo / 'work' / 'recovered' / 'rewind'
        rec_dir.mkdir(parents=True)
        rec_path = rec_dir / 'provenance.json'
        rec_bytes = b'{"stage":"recover"}'
        rec_path.write_bytes(rec_bytes)
        rec_sha = _sha(rec_bytes)

        pkg_name = 'armv7-dn2cpp' if backend == 'dn2cpp' else 'armv7'
        pkg_dir = fake_repo / 'work' / 'recovered-build' / pkg_name
        vpk_dir = pkg_dir / 'vpk'
        vpk_dir.mkdir(parents=True)
        bi = {
            'pack': loaded.name,
            'pack_digest': loaded.digest,
            'game_build': build_name,
            'arch': 'armv7',
            'config': 'Release',
            'backend': backend,
            'vita': {'title_id': 'TNFR00001', 'title': 'Terminator 2D: NO FATE', 'platform': 'WindowsPlayer'},
            'provenance': {'recover': rec_sha},
        }
        bi_bytes = json.dumps(bi).encode('utf-8')
        (pkg_dir / 'build-info.json').write_bytes(bi_bytes)

        pkg_rec = {
            'format': 1,
            'stage': 'package',
            'arch': 'armv7',
            'config': 'Release',
            'backend': backend,
            'pack': {'name': loaded.name, 'digest': loaded.digest},
            'outputs': {'build-info.json': _sha(bi_bytes)},
            'cg_programs': _rp_mod.cg_programs_digest(pack_dir / 'cg' / 'cg-programs.txt'),
        }
        pkg_rec_bytes = json.dumps(pkg_rec).encode('utf-8')
        (pkg_dir / 'provenance.json').write_bytes(pkg_rec_bytes)

        vpk_path = vpk_dir / 'radical_vita_game.vpk'
        with zipfile.ZipFile(vpk_path, 'w') as zf:
            zf.writestr('eboot.bin', b'EBOOT')
            zf.writestr('sce_sys/param.sfo', _make_sfo([('TITLE_ID', 'TNFR00001'), ('TITLE', 'T2D')]))
            # Include LiveArea PNGs & TROPHY.TRP in source VPK to prove stage_web NEVER leaks them into web/base/.
            zf.writestr('sce_sys/icon0.png', b'\x89PNG\r\n\x1a\nFAKE-ICON0')
            zf.writestr('sce_sys/pic0.png', b'\x89PNG\r\n\x1a\nFAKE-PIC0')
            zf.writestr('sce_sys/livearea/contents/bg0.png', b'\x89PNG\r\n\x1a\nFAKE-BG0')
            zf.writestr('sce_sys/livearea/contents/startup.png', b'\x89PNG\r\n\x1a\nFAKE-STARTUP')
            zf.writestr('sce_sys/trophy/TNFR00001_00/TROPHY.TRP', b'FAKE-TRP')
            cg_manifest = pack_dir / 'cg' / 'cg-programs.txt'
            zf.writestr('cg/cg-programs.txt', cg_manifest.read_bytes())
            for name, f in _rp_mod.cg_program_files(cg_manifest, 'vita.cg_programs'):
                zf.writestr(f'cg/{name}', f.read_bytes())
            if backend == 'il2cpp':
                zf.writestr('il2cpp_data/Metadata/global-metadata.dat', b'META')
                zf.writestr('il2cpp_data/Resources/mscorlib.dll-resources.dat', b'RES')
        vpk_rec = {
            'format': 1,
            'stage': 'vpk',
            'arch': 'armv7',
            'config': 'Release',
            'backend': backend,
            'pack': {'name': loaded.name, 'digest': loaded.digest},
            'after': _sha(pkg_rec_bytes),
            'toolchain': {'radical_sources': 'e' * 64},
            'outputs': {'radical_vita_game.vpk': _sha(vpk_path.read_bytes())},
            'vita_build': {'title_id': 'TNFR00001'},
        }
        (vpk_dir / 'provenance.json').write_text(json.dumps(vpk_rec), encoding='utf-8')

        schemas = self.tmp / f'typetrees-{backend}'
        schemas.mkdir()
        (schemas / '6000.0.60f1.bin').write_bytes(b'SCHEMA60')
        (schemas / '6000.0.51f1.bin').write_bytes(b'SCHEMA51')
        scenes = self.tmp / f'scenes-{backend}.json'
        scenes.write_text('{"scenes": [], "images": {}}', encoding='utf-8')
        return fake_repo, vpk_path, rec_path, schemas, scenes

    def test_stage_site_safety_provenance_and_manifest(self):
        build_name = 'Steam build 24040403'
        fake_repo, vpk_path, rec_path, schemas, scenes = self._make_fake_repo_and_vpk(build_name)
        passes = _pinned_passes(build_name)
        rec_sha = _sha(rec_path.read_bytes())

        orig_read = stage_web.frametable.read
        stage_web.frametable.read = lambda _data, log=None: {
            'rows': 0, 'pack_size': 4096, 'images': [], 'constants': {}, 'gaps': {}, 'problems': [],
        }
        try:
            # 1. --out work must be refused WITHOUT deleting work/ (Codex finding #2).
            with self.assertRaises(export_base.ExportError):
                stage_web.stage_site(
                    fake_repo / 'work', vpk_path, b'ASM', rec_path, build_name, passes, scenes, schemas,
                    RADICAL, version='t1', repo=fake_repo, require_current_radical=False,
                    recover_record_sha256=rec_sha,
                )
            self.assertTrue(vpk_path.is_file())

            # 2. Missing recover_record_sha256 must be refused.
            with self.assertRaises(export_base.ExportError):
                stage_web.stage_site(
                    fake_repo / 'work' / 'web-site', vpk_path, b'ASM', rec_path, build_name, passes, scenes, schemas,
                    RADICAL, version='t1', repo=fake_repo, require_current_radical=False,
                    recover_record_sha256=None,
                )

            # 3. Recover provenance mismatch must be refused even if rec_path on disk matches VPK (TOCTOU fix).
            with self.assertRaises(export_base.ExportError):
                stage_web.stage_site(
                    fake_repo / 'work' / 'web-site', vpk_path, b'ASM', rec_path, build_name, passes, scenes, schemas,
                    RADICAL, version='t1', repo=fake_repo, require_current_radical=False,
                    recover_record_sha256='0' * 64,
                )

            # 4. Clean staging succeeds and populates every URL worker.js + app.js fetch.
            site = fake_repo / 'work' / 'web-site'
            info = stage_web.stage_site(
                site, vpk_path, b'ASM', rec_path, build_name, passes, scenes, schemas,
                RADICAL, version='test-1', repo=fake_repo, require_current_radical=False,
                recover_record_sha256=rec_sha,
            )
        finally:
            stage_web.frametable.read = orig_read

        self.assertEqual(info['title_id'], 'TNFR00001')
        self.assertEqual(info['passes'], len(passes))
        must_exist = [
            'index.html',
            '.nojekyll',
            'web/index.html',
            'web/style.css',
            'web/app.js',
            'web/worker.js',
            'web/worker_helpers.js',
            'web/zip_stream.js',
            'web/builder.py',
            'web/favicon.svg',
            'web/favicon-rec.svg',
            'recovered/game-pack.json',
            'tools/port.py',
            'tools/t2d_livearea.py',
            'tools/t2d_trophies.py',
            'tools/atlas-repack/packs.py',
            'tools/atlas-repack/pack.py',
            'tools/texture-pack/manifest.py',
            'tools/web-builder/livearea.py',
            'tools/web-builder/trp.py',
            'web/base/eboot.bin',
            'web/base/param.sfo',
            'web/base/template.xml',
            'web/base/radical-game.txt',
            'web/base/base-manifest.json',
            'web/base/passes.json',
            'web/base/il2cpp_data/Metadata/global-metadata.dat',
            'web/base/il2cpp_data/Resources/mscorlib.dll-resources.dat',
            'web/base/frametable.json.gz',
            'web/base/scenes.json',
            'web/base/typetrees/6000.0.60f1.bin',
            'web/base/typetrees/6000.0.51f1.bin',
            'web/base/version.txt',
            'web/base/cg/cg-programs.txt',
        ]
        for rel in must_exist:
            self.assertTrue((site / rel).is_file(), f'missing staged file: {rel}')

        # Verify base-manifest.json covers every base file (including T2D metadata & template.xml) with accurate hashes.
        manifest_doc = json.loads((site / 'web' / 'base' / 'base-manifest.json').read_text(encoding='utf-8'))
        by_path = {e['path']: e for e in manifest_doc['files']}
        for rel in (
            'eboot.bin', 'param.sfo', 'template.xml', 'radical-game.txt',
            'il2cpp_data/Metadata/global-metadata.dat', 'il2cpp_data/Resources/mscorlib.dll-resources.dat',
            'typetrees/6000.0.60f1.bin', 'typetrees/6000.0.51f1.bin',
            'frametable.json.gz', 'scenes.json', 'passes.json',
        ):
            self.assertIn(rel, by_path, f'base-manifest.json missing {rel}')
            raw = (site / 'web' / 'base' / rel).read_bytes()
            self.assertEqual(by_path[rel]['size'], len(raw), rel)
            self.assertEqual(by_path[rel]['sha256'], _sha(raw), rel)

        # CLI-only modules and dead duplicate site/livearea/ must NOT be shipped into the browser site.
        for cli_only in ('tools/atlas-repack/il.py', 'tools/atlas-repack/frametable.py', 'livearea/template.xml'):
            self.assertFalse((site / cli_only).exists(), f'should not be staged: {cli_only}')

        # Game-derived LiveArea PNGs and TROPHY.TRP from the CLI VPK must NEVER leak into web/base/.
        base_files = [p.relative_to(site / 'web' / 'base').as_posix() for p in (site / 'web' / 'base').rglob('*') if p.is_file()]
        self.assertFalse(any(p.lower().endswith(('.png', '.trp')) for p in base_files), base_files)

    def test_stage_site_dn2cpp_zero_unity(self):
        build_name = 'Steam build 24040403'
        fake_repo, vpk_path, rec_path, schemas, scenes = self._make_fake_repo_and_vpk(build_name, backend='dn2cpp')
        passes = _pinned_passes(build_name)
        rec_sha = _sha(rec_path.read_bytes())

        orig_read = stage_web.frametable.read
        stage_web.frametable.read = lambda _data, log=None: {
            'rows': 0, 'pack_size': 4096, 'images': [], 'constants': {}, 'gaps': {}, 'problems': [],
        }
        try:
            site = fake_repo / 'work' / 'web-site'
            info = stage_web.stage_site(
                site, vpk_path, b'ASM', rec_path, build_name, passes, scenes, schemas,
                RADICAL, version='dn2cpp-1', repo=fake_repo, require_current_radical=False,
                recover_record_sha256=rec_sha,
            )
        finally:
            stage_web.frametable.read = orig_read

        self.assertEqual(info['aot_backend'], 'dn2cpp')
        self.assertFalse((site / 'web' / 'base' / 'il2cpp_data').exists())
        manifest_doc = json.loads((site / 'web' / 'base' / 'base-manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest_doc['aot_backend'], 'dn2cpp')
        by_path = {e['path']: e for e in manifest_doc['files']}
        self.assertFalse(any(p.startswith('il2cpp_data/') for p in by_path))
        for rel in (
            'eboot.bin', 'param.sfo', 'template.xml', 'radical-game.txt',
            'typetrees/6000.0.60f1.bin', 'typetrees/6000.0.51f1.bin',
            'frametable.json.gz', 'scenes.json', 'passes.json',
        ):
            self.assertIn(rel, by_path, f'base-manifest.json missing {rel}')

    def test_pack_and_verify_base_bundle(self):
        import io
        import tarfile

        build_name = 'Steam build 24040403'
        fake_repo, vpk_path, rec_path, schemas, scenes = self._make_fake_repo_and_vpk(build_name, backend='dn2cpp')
        passes = _pinned_passes(build_name)
        rec_sha = _sha(rec_path.read_bytes())

        orig_read = stage_web.frametable.read
        stage_web.frametable.read = lambda _data, log=None: {
            'rows': 0, 'pack_size': 4096, 'images': [], 'constants': {}, 'gaps': {}, 'problems': [],
        }
        try:
            site = fake_repo / 'work' / 'web-site'
            stage_web.stage_site(
                site, vpk_path, b'ASM', rec_path, build_name, passes, scenes, schemas,
                RADICAL, version='dn2cpp-bundle', repo=fake_repo, require_current_radical=False,
                recover_record_sha256=rec_sha,
            )
        finally:
            stage_web.frametable.read = orig_read

        base_dir = site / 'web' / 'base'
        bundle1 = fake_repo / 'work' / 'web-base' / 't2d-web-base.tar.gz'
        bundle2 = fake_repo / 'work' / 'web-base' / 't2d-web-base-2.tar.gz'
        b1 = stage_web.pack_base_bundle(base_dir, bundle1, require_dn2cpp=True)
        b2 = stage_web.pack_base_bundle(base_dir, bundle2, require_dn2cpp=True)
        # Packing must be deterministic (identical bytes and SHA-256) and leak zero LiveArea PNGs or TROPHY.TRP.
        self.assertEqual(b1['sha256'], b2['sha256'])
        self.assertEqual(bundle1.read_bytes(), bundle2.read_bytes())
        with tarfile.open(bundle1, 'r:gz') as tf:
            bundle_names = [m.name for m in tf.getmembers()]
        self.assertFalse(any(n.lower().endswith(('.png', '.trp')) for n in bundle_names), bundle_names)

        # Local builds may contain a cache, but release bundles must compile on the Vita.
        manifest_path = base_dir / 'base-manifest.json'
        original = manifest_path.read_bytes()
        for rel in ('shader-cache.bin', 'shader-cache/example.gxp'):
            with self.subTest(rel=rel):
                manifest = json.loads(original)
                cache = base_dir / rel
                cache.parent.mkdir(exist_ok=True)
                cache.write_bytes(b'GXP')
                manifest['files'].append({'path': rel, 'size': 3, 'sha256': _sha(b'GXP')})
                manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
                stage_web.validate_base_dir(base_dir)
                with self.assertRaisesRegex(ValueError, 'local builds only'):
                    stage_web.pack_base_bundle(base_dir, bundle2, require_dn2cpp=True)
                cache.unlink()
                manifest_path.write_bytes(original)

        # Standalone CLI --verify-bundle succeeds without RADICAL_ROOT or game install.
        extracted = self.tmp / 'extracted' / 'base'
        proc = subprocess.run(
            [
                sys.executable, '-I', str(REPO / 'scripts' / 'vita' / 'stage_web.py'),
                '--verify-bundle', str(bundle1),
                '--sha256-file', str(b1['sha256_file']),
                '--require-dn2cpp',
                '--extract-to', str(extracted),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertTrue((extracted / 'base-manifest.json').is_file())
        self.assertEqual((extracted / 'eboot.bin').read_bytes(), (base_dir / 'eboot.bin').read_bytes())

        # Wrong sidecar SHA-256 must be refused.
        bad_sha = self.tmp / 'bad.sha256'
        bad_sha.write_text('0' * 64 + '  t2d-web-base.tar.gz\n', encoding='utf-8')
        with self.assertRaises(ValueError):
            stage_web.verify_and_extract_base_bundle(bundle1, self.tmp / 'out-bad-sha', sha256_file=bad_sha)

        # Path traversal members (including "./../../..." dot-prefix traversal) must be refused.
        for bad_member in ('../evil.txt', './../../eboot.bin', '/abs/eboot.bin'):
            trav = self.tmp / f'trav-{abs(hash(bad_member))}.tar.gz'
            with tarfile.open(trav, 'w:gz') as tf:
                ti = tarfile.TarInfo(bad_member)
                ti.size = 3
                tf.addfile(ti, io.BytesIO(b'bad'))
            with self.assertRaises(ValueError, msg=f'expected refusal for {bad_member!r}'):
                stage_web.verify_and_extract_base_bundle(trav, self.tmp / 'out-trav', require_dn2cpp=True)

        # Symlink member must be refused.
        sym = self.tmp / 'symlink.tar.gz'
        with tarfile.open(sym, 'w:gz') as tf:
            ti = tarfile.TarInfo('eboot.bin')
            ti.type = tarfile.SYMTYPE
            ti.linkname = '/etc/passwd'
            tf.addfile(ti)
        with self.assertRaises(ValueError):
            stage_web.verify_and_extract_base_bundle(sym, self.tmp / 'out-sym', require_dn2cpp=True)

        # Tampered file byte inside bundle must be refused against base-manifest.json.
        tampered = self.tmp / 'tampered.tar.gz'
        with tarfile.open(bundle1, 'r:gz') as src_tf, tarfile.open(tampered, 'w:gz') as dst_tf:
            for m in src_tf.getmembers():
                data = src_tf.extractfile(m).read()
                if m.name == 'eboot.bin':
                    data = data + b'X'
                    m.size = len(data)
                dst_tf.addfile(m, io.BytesIO(data))
        with self.assertRaises(ValueError):
            stage_web.verify_and_extract_base_bundle(tampered, self.tmp / 'out-tampered', require_dn2cpp=True)

        # Unexpected extra file (e.g. il2cpp_data/) in dn2cpp bundle must be refused.
        extra_tar = self.tmp / 'extra.tar.gz'
        with tarfile.open(bundle1, 'r:gz') as src_tf, tarfile.open(extra_tar, 'w:gz') as dst_tf:
            for m in src_tf.getmembers():
                dst_tf.addfile(m, io.BytesIO(src_tf.extractfile(m).read()))
            ti = tarfile.TarInfo('il2cpp_data/Metadata/global-metadata.dat')
            ti.size = 4
            dst_tf.addfile(ti, io.BytesIO(b'META'))
        with self.assertRaises(ValueError):
            stage_web.verify_and_extract_base_bundle(extra_tar, self.tmp / 'out-extra', require_dn2cpp=True)

        # il2cpp bundle must be refused when require_dn2cpp=True.
        fake_il2, vpk_il2, rec_il2, schemas_il2, scenes_il2 = self._make_fake_repo_and_vpk(build_name, backend='il2cpp')
        orig_read = stage_web.frametable.read
        stage_web.frametable.read = lambda _data, log=None: {
            'rows': 0, 'pack_size': 4096, 'images': [], 'constants': {}, 'gaps': {}, 'problems': [],
        }
        try:
            site_il2 = fake_il2 / 'work' / 'web-site'
            stage_web.stage_site(
                site_il2, vpk_il2, b'ASM', rec_il2, build_name, passes, scenes_il2, schemas_il2,
                RADICAL, version='il2cpp-1', repo=fake_il2, require_current_radical=False,
                recover_record_sha256=_sha(rec_il2.read_bytes()),
            )
        finally:
            stage_web.frametable.read = orig_read
        il2_bundle = fake_il2 / 'work' / 'web-base' / 't2d-web-base.tar.gz'
        stage_web.pack_base_bundle(site_il2 / 'web' / 'base', il2_bundle, require_dn2cpp=False)
        with self.assertRaises(ValueError):
            stage_web.verify_and_extract_base_bundle(il2_bundle, self.tmp / 'out-il2-refused', require_dn2cpp=True)


if __name__ == '__main__':
    unittest.main()
