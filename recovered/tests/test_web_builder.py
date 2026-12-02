"""Tests for the T2D browser VPK builder (web/builder.py, web/zip_stream.js, scripts/vita/stage_web.py).

No game files are needed: synthetic SerializedFile texture packs, synthetic frame tables, and synthetic
VPKs test every stage, including byte-for-byte identity between builder.build() and tools/atlas-repack/pack.py.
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
RADICAL = locate.radical(exe=False, needs=('texture_pack',))
sys.path.insert(0, str(RADICAL / 'tools' / 'texture-pack'))
sys.path.insert(0, str(REPO / 'web'))
sys.path.insert(0, str(REPO / 'scripts' / 'vita'))

import builder  # noqa: E402
import manifest as tp_manifest  # noqa: E402
import pack as pack_mod  # noqa: E402
import programs as programs_mod  # noqa: E402
import stage_web  # noqa: E402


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
    meta += struct.pack('<i', 19)  # target platform (Windows64)
    meta += b'\0'                  # enableTypeTree = False
    meta += struct.pack('<i', 1)   # ntypes = 1 (TextAsset = 49)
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
    struct.pack_into('>I', head, 8, 22)  # version 22
    head[16] = 0                         # little-endian
    struct.pack_into('>IQQ', head, 20, len(meta), file_size, data_offset)
    return bytes(head) + bytes(meta) + data


def _make_png(w, h, seed):
    rng = np.random.default_rng(seed)
    arr = rng.integers(0, 256, size=(h, w, 4), dtype=np.uint8)
    # Put solid opaque content in several blocks so LiveArea crop finds opaque pixels.
    arr[4:h - 4, 4:w - 4, 3] = 255
    buf = io.BytesIO()
    Image.fromarray(arr, 'RGBA').save(buf, format='PNG')
    return buf.getvalue(), arr


class WebBuilderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='t2d-web-test-'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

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
                    'binary': hashlib.sha256(bin_bytes).hexdigest(),
                    'metadata': hashlib.sha256(meta_bytes).hexdigest(),
                }]
            }
        }), encoding='utf-8')

        ok = builder.inspect(str(bin_path), str(meta_path), str(gp))
        self.assertTrue(ok['ok'])
        self.assertEqual(ok['build'], 'Synthetic build 1')

        # Wrong binary bytes -> rejected
        bin_path.write_bytes(b'WRONG-BINARY')
        bad = builder.inspect(str(bin_path), str(meta_path), str(gp))
        self.assertFalse(bad['ok'])
        self.assertIn('not a supported build', bad['error'])

        # Missing file -> rejected cleanly
        bin_path.unlink()
        missing = builder.inspect(str(bin_path), str(meta_path), str(gp))
        self.assertFalse(missing['ok'])
        self.assertIn('GameAssembly.dll', missing['error'])

    def test_build_matches_pack_py_byte_for_byte_and_makes_livearea(self):
        pack_size = 128
        png0, arr0 = _make_png(pack_size, pack_size, seed=11)
        png1, arr1 = _make_png(pack_size, pack_size, seed=22)

        res_assets = self.tmp / 'resources.assets'
        res_assets.write_bytes(_make_serialized_text_assets([
            ('TexturePack0', png0),
            ('TexturePack1', png1),
            ('unrelated', b'hello'),
        ]))

        # Frame table covering shared, per-scene, language font, unreached, oversize, and LiveArea sprites.
        table = {
            'rows': 6,
            'pack_size': pack_size,
            'constants': {
                'IMAGE_HIGH_T800_ARRAY_3': 1,
                'IMAGE_TITLE_BACKGROUND_TOP': 2,
                'IMAGE_TITLE_BACKGROUND_BOTTOM': 3,
                'IMAGE_TITLE_FIRE': 4,
                'IMAGE_T2D_NO_FATE_LOGO': 5,
                'IMAGE_FONT_JP': 6,
            },
            'images': [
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
            ],
            'gaps': {},
            'problems': [],
        }
        scenes_json = {
            'scenes': [
                {'name': 'Title', 'keys': ['app:Title']},
                {'name': 'Level1', 'keys': ['level:11']},
                {'name': 'Level2', 'keys': ['level:12']},
            ],
            'images': {
                'IMAGE_HIGH_T800_ARRAY_3': [0, 1, 2],      # shared (>= 50%)
                'IMAGE_TITLE_BACKGROUND_TOP': [0],         # Title only
                'IMAGE_TITLE_BACKGROUND_BOTTOM': [0, 1],   # shared
                'IMAGE_TITLE_FIRE': [1],                   # Level1 only
                'IMAGE_T2D_NO_FATE_LOGO': [2],             # Level2 only
            },
        }

        base_dir = self.tmp / 'base'
        base_dir.mkdir()
        with gzip.open(base_dir / 'frametable.json.gz', 'wb') as gz:
            gz.write(json.dumps(table).encode('utf-8'))
        (base_dir / 'scenes.json').write_text(json.dumps(scenes_json), encoding='utf-8')

        web_out = self.tmp / 'web-out'
        build_name = 'Steam build 24040403'
        logs = []
        summary = builder.build(
            str(res_assets),
            str(base_dir),
            str(web_out),
            build_name,
            game_pack_path=str(REPO / 'recovered' / 'game-pack.json'),
            log=logs.append,
            page=64,
            border=1,
            open_pages=2,
            global_frac=0.5,
            codec='lz4',
            how='groups',
        )
        self.assertGreater(summary['pages'], 0)
        self.assertEqual(summary['rects'], 6)

        # Build the exact same pack with tools/atlas-repack/pack.py's write_pack() and compare byte-for-byte.
        ref_out = self.tmp / 'ref-out'
        ref_out.mkdir()
        decoded = {0: arr0, 1: arr1}
        pngs = {0: png0, 1: png1}
        use, _ = pack_mod.scene_use(table, scenes_json)
        rects = []
        for im in table['images']:
            for f in im['frames']:
                r = {'k': f['pack'], 'x': f['x'], 'y': f['y'], 'w': f['w'], 'h': f['h'],
                     'scenes': set(use.get(im['row'], ())), 'names': {im['name']}}
                r['key'] = pack_mod.group_key(r['scenes'], im['name'], len(scenes_json['scenes']), 0.5)
                rects.append(r)
        passes = builder._passes_for_build(build_name)
        scene_keys = [sc['keys'] for sc in scenes_json['scenes']]
        pack_mod.write_pack(ref_out, rects, decoded, pngs, 'rgba4444', 64, 1, passes, open_pages=2,
                            codec='lz4', how='groups', scene_keys=scene_keys)

        self.assertEqual((web_out / 'pages.bin').read_bytes(), (ref_out / 'pages.bin').read_bytes())
        self.assertEqual((web_out / 'manifest.bin').read_bytes(), (ref_out / 'manifest.bin').read_bytes())

        # Radical's manifest verifier accepts the browser-built pack.
        bad = tp_manifest.verify_pack(web_out, (web_out / 'manifest.bin').read_bytes(), tp_manifest.lz4_decoder())
        self.assertEqual(bad, [])

        # LiveArea images exist with PS Vita dimensions and 8-bit indexed palette mode.
        expected_art = {
            'icon0.png': (128, 128, False),
            'bg0.png': (840, 500, False),
            'startup.png': (280, 158, True),
            'pic0.png': (960, 544, False),
        }
        for fname, (w, h, has_trns) in expected_art.items():
            with Image.open(web_out / fname) as im:
                self.assertEqual(im.size, (w, h), fname)
                self.assertEqual(im.mode, 'P', fname)
                if has_trns:
                    self.assertIn('transparency', im.info, fname)

        # Self-contained app0: radical-game.txt
        cfg = (web_out / 'radical-game.txt').read_text(encoding='utf-8')
        self.assertIn('title_id TNFR00001', cfg)
        self.assertIn('data app0:/data', cfg)
        self.assertIn('schemas app0:/typetrees', cfg)
        self.assertIn('texture_pack app0:/texture-pack-f8/manifest.bin', cfg)

    def test_stage_site_populates_every_url_web_fetches(self):
        vpk = self.tmp / 'radical_vita_game.vpk'
        with zipfile.ZipFile(vpk, 'w') as zf:
            zf.writestr('eboot.bin', b'EBOOT')
            zf.writestr('sce_sys/param.sfo', b'SFO')
            zf.writestr('il2cpp_data/Metadata/global-metadata.dat', b'META')
            zf.writestr('il2cpp_data/Resources/mscorlib.dll-resources.dat', b'RES')

        schemas = self.tmp / 'typetrees'
        schemas.mkdir()
        (schemas / '6000.0.60f1.bin').write_bytes(b'SCHEMA60')
        (schemas / '6000.0.51f1.bin').write_bytes(b'SCHEMA51')

        scenes = self.tmp / 'scenes.json'
        scenes.write_text('{"scenes": [], "images": {}}', encoding='utf-8')

        # Stub frametable.read so stage_site needs no real Assembly-CSharp.dll.
        orig_read = stage_web.frametable.read
        stage_web.frametable.read = lambda _data, log=None: {
            'rows': 0, 'pack_size': 4096, 'images': [], 'constants': {}, 'gaps': {}, 'problems': [],
        }
        try:
            site = self.tmp / 'site'
            info = stage_web.stage_site(site, vpk, b'FAKEASM', scenes, schemas, RADICAL, version='test-1', repo=REPO)
        finally:
            stage_web.frametable.read = orig_read

        self.assertEqual(info['version'], 'test-1')
        # Every file worker.js and app.js fetches relative to site/web/ must exist.
        must_exist = [
            'index.html',
            '.nojekyll',
            'web/index.html',
            'web/style.css',
            'web/app.js',
            'web/worker.js',
            'web/zip_stream.js',
            'web/builder.py',
            'web/favicon.svg',
            'web/favicon-rec.svg',
            'livearea/template.xml',
            'recovered/game-pack.json',
            'tools/port.py',
            'tools/atlas-repack/il.py',
            'tools/atlas-repack/frametable.py',
            'tools/atlas-repack/packs.py',
            'tools/atlas-repack/programs.py',
            'tools/atlas-repack/provenance.py',
            'tools/atlas-repack/pack.py',
            'tools/texture-pack/manifest.py',
            'web/base/eboot.bin',
            'web/base/param.sfo',
            'web/base/il2cpp_data/Metadata/global-metadata.dat',
            'web/base/il2cpp_data/Resources/mscorlib.dll-resources.dat',
            'web/base/frametable.json.gz',
            'web/base/scenes.json',
            'web/base/typetrees/6000.0.60f1.bin',
            'web/base/typetrees/6000.0.51f1.bin',
            'web/base/version.txt',
        ]
        for rel in must_exist:
            self.assertTrue((site / rel).is_file(), f'missing staged file: {rel}')

    def test_zip_stream_js_produces_valid_zip(self):
        node = shutil.which('node')
        if not node:
            self.skipTest('node not available')
        out_zip = self.tmp / 'out.vpk'
        script = f"""
import fs from 'node:fs';
import {{ pathToFileURL }} from 'node:url';
const {{ ZipStreamWriter }} = await import({json.dumps((REPO / 'web' / 'zip_stream.js').as_uri())});
const chunks = [];
const writable = {{
  async write(data) {{ chunks.push(Buffer.from(data)); }},
  async close() {{ fs.writeFileSync({json.dumps(str(out_zip))}, Buffer.concat(chunks)); }},
}};
const zip = new ZipStreamWriter(writable);
await zip.addBytes('eboot.bin', new Uint8Array([1, 2, 3, 4, 5]));
const big = new Uint8Array(100000);
for (let i = 0; i < big.length; i++) big[i] = (i * 31) & 0xff;
await zip.addBlob('data/resources.resource', new Blob([big]));
await zip.addBytes('data/empty.bin', new Uint8Array(0));
const total = await zip.finish();
if (total !== fs.statSync({json.dumps(str(out_zip))}).size) throw new Error('size mismatch');
"""
        r = subprocess.run([node, '--input-type=module', '-e', script], capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        with zipfile.ZipFile(out_zip, 'r') as zf:
            self.assertIsNone(zf.testzip())
            self.assertEqual(zf.namelist(), ['eboot.bin', 'data/resources.resource', 'data/empty.bin'])
            self.assertEqual(zf.read('eboot.bin'), b'\x01\x02\x03\x04\x05')
            self.assertEqual(zf.read('data/empty.bin'), b'')
            big_got = zf.read('data/resources.resource')
            self.assertEqual(len(big_got), 100000)
            self.assertEqual(big_got[:4], bytes([0, 31, 62, 93]))


if __name__ == '__main__':
    unittest.main()
