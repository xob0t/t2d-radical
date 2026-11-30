"""Tests for tools/atlas-repack on synthetic packs (random pixels, no game file): the texel encodings, the torus
placement (every rect at its place modulo its page, with its border of pack neighbours; cells shared only where they
agree), the manifest round trip, the read-back check (which must catch a changed texel, in a rect or its border),
the frame table's provenance binding and the command line's guards.

    python -I -B -m unittest discover -s tools/atlas-repack/tests -v

Everything is written under work/tests/atlas-repack/.
"""

import hashlib
import json
import shutil
import struct
import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent.parent))
import pack  # noqa: E402
import port  # noqa: E402
import programs  # noqa: E402
import provenance  # noqa: E402

OUT = pack.WORK / 'tests' / 'atlas-repack'
S = 512  # synthetic pack side
PAGE = 128


def fresh(name):
    d = OUT / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    return d


def synthetic(seed=7, packs=2, rects=60):
    """Packs of S x S random texels (rows from the top, like decoded PNGs) and rects in them (y from the bottom, like
    the frame table): one at each corner, one too big for a page, and random ones, some overlapping."""
    rng = np.random.default_rng(seed)
    decoded, out = {}, []
    for k in range(packs):
        decoded[k] = rng.integers(0, 256, (S, S, 4), dtype=np.uint8)
        fixed = [(0, 0, 10, 12), (S - 9, S - 7, 9, 7), (0, S - 20, 30, 20), (200, 100, 300, 140)]
        for x, y, w, h in fixed:
            out.append({'k': k, 'x': x, 'y': y, 'w': w, 'h': h})
        for _ in range(rects):
            w, h = int(rng.integers(1, 90)), int(rng.integers(1, 90))
            out.append({'k': k, 'x': int(rng.integers(0, S - w)), 'y': int(rng.integers(0, S - h)), 'w': w, 'h': h})
    seen, rects_ = set(), []
    for i, r in enumerate(out):
        key = (r['k'], r['x'], r['y'], r['w'], r['h'])
        if key in seen:
            continue
        seen.add(key)
        r['key'] = (1, (i % 3,))
        rects_.append(r)
    return decoded, rects_


PASSES = [(bytes([1]) * 32, bytes([2]) * 32, bytes([4]) * 32, bytes([5]) * 32, programs.SAMPLES_UV0, 0, ''),
          (bytes([1]) * 32, bytes([3]) * 32, bytes([4]) * 32, bytes([6]) * 32,
           programs.SAMPLES_UV0 | programs.ZERO_INDEPENDENT, 15, '_Color')]


def write(out, decoded, rects, fmt, border=1):
    pngs = {k: bytes([k]) * 100 for k in decoded}  # stand-ins for the PNG bytes: only their size and SHA-256 are written
    return pack.write_pack(out, rects, decoded, pngs, fmt, PAGE, border, PASSES)


class Encoding(unittest.TestCase):
    def test_rgba4444_layout(self):
        # GXM U4U4U4U4_ABGR: R in bits 0-3, G 4-7, B 8-11, A 12-15; rows bottom first.
        canvas = np.array([[[0x11, 0x22, 0x33, 0x44]], [[0xFF, 0x00, 0x88, 0x77]]], np.uint8)  # 1 wide, 2 rows
        data = pack.encode(canvas, 'rgba4444')
        self.assertEqual(struct.unpack('<2H', data), (0x780F, 0x4321))
        self.assertTrue(np.array_equal(pack.decode_page(data, 1, 2, 'rgba4444'), pack.quantize4(canvas) * 17))

    def test_rgba8_round_trip(self):
        canvas = np.random.default_rng(1).integers(0, 256, (5, 3, 4), dtype=np.uint8)
        data = pack.encode(canvas, 'rgba8')
        self.assertEqual(data[:4], canvas[-1, 0].tobytes())  # the bottom row first
        self.assertTrue(np.array_equal(pack.decode_page(data, 3, 5, 'rgba8'), canvas))

    def test_quantize_matches_gxm(self):
        # The same rounding as gxm::pack_rgba4444 and the engine's draw check: (v * 15 + 127) / 255.
        v = np.arange(256, dtype=np.uint8)
        self.assertTrue(np.array_equal(pack.quantize4(v), (v.astype(int) * 15 + 127) // 255))


class Placement(unittest.TestCase):
    def test_pages_are_tori_and_the_check_passes(self):
        decoded, rects = synthetic()
        for fmt in ('rgba4444', 'rgba8'):
            out = fresh('check-' + fmt)
            pages = write(out, decoded, [dict(r) for r in rects], fmt)
            self.assertTrue(any((pg.w, pg.h) != (PAGE, PAGE) for pg in pages), 'an oversize page')
            for pg in pages:  # powers of two that divide the pack's side
                self.assertEqual(S % pg.w, 0)
                self.assertEqual(S % pg.h, 0)
            res = pack.check(out, decoded, fmt)
            self.assertEqual(res['rects'], len(rects))
            self.assertEqual(res['mismatched'], [])

    def test_a_rect_sits_at_its_place_modulo_the_page_with_its_border(self):
        decoded, _ = synthetic(packs=1, rects=0)
        r = {'k': 0, 'x': 300, 'y': 200, 'w': 20, 'h': 10, 'key': (1, (0,))}
        out = fresh('place')
        pages = write(out, decoded, [r], 'rgba8', border=2)
        pg = pages[r['page']]
        src = decoded[0][::-1]  # rows from the bottom
        for y in range(r['y'] - 2, r['y'] + r['h'] + 2):
            for x in range(r['x'] - 2, r['x'] + r['w'] + 2):
                self.assertTrue(np.array_equal(pg.vals[y % pg.h, x % pg.w], src[y, x]))
        self.assertEqual(int(pg.claimed.sum()), (20 + 4) * (10 + 4))

    def test_the_border_past_the_pack_edge_is_its_other_side(self):
        decoded, _ = synthetic(packs=1, rects=0)
        r = {'k': 0, 'x': 0, 'y': 0, 'w': 5, 'h': 5, 'key': (1, (0,))}
        pages = write(fresh('edge'), decoded, [r], 'rgba8')
        pg, src = pages[r['page']], decoded[0][::-1]
        self.assertTrue(np.array_equal(pg.vals[(-1) % pg.h, (-1) % pg.w], src[S - 1, S - 1]))

    def test_cells_are_shared_only_where_they_agree(self):
        decoded, _ = synthetic(packs=2, rects=0)
        # The same place in two packs (different texels): not one page. Two overlapping rects of one pack: one page.
        a = {'k': 0, 'x': 40, 'y': 40, 'w': 30, 'h': 30, 'key': (1, (0,))}
        b = {'k': 1, 'x': 40, 'y': 40, 'w': 30, 'h': 30, 'key': (1, (0,))}
        c = {'k': 0, 'x': 60, 'y': 50, 'w': 30, 'h': 30, 'key': (1, (0,))}
        pages = write(fresh('share'), decoded, [a, b, c], 'rgba8')
        self.assertNotEqual(a['page'], b['page'])
        self.assertEqual(a['page'], c['page'])
        self.assertEqual(len(pages), 2)

    def test_a_rect_as_wide_as_the_pack_wraps_onto_itself(self):
        decoded, _ = synthetic(packs=1, rects=0)
        r = {'k': 0, 'x': 0, 'y': 100, 'w': S, 'h': 40, 'key': (1, (0,))}
        out = fresh('wide')
        pages = write(out, decoded, [r], 'rgba8')
        self.assertEqual(pages[r['page']].w, S)
        self.assertEqual(pack.check(out, decoded, 'rgba8')['mismatched'], [])


class Manifest(unittest.TestCase):
    def test_round_trip(self):
        decoded, rects = synthetic(seed=3, packs=1, rects=20)
        out = fresh('manifest')
        pages = write(out, decoded, rects, 'rgba4444', border=1)
        got_pages, got_passes, got_packs = pack.read_manifest((out / pack.MANIFEST).read_bytes())
        self.assertEqual([(w, h) for _name, w, h, *_ in got_pages], [(pg.w, pg.h) for pg in pages])
        self.assertEqual([name for name, *_ in got_pages], [pack.page_name(p) for p in range(len(pages))])
        self.assertEqual(got_passes, PASSES)
        self.assertEqual(len(got_packs), 1)
        size, digest, w, h, edge, frames = got_packs[0]
        self.assertEqual((size, digest, w, h, edge), (100, pack.sha256(bytes([0]) * 100), S, S, pack.EDGE_REPEAT))
        self.assertEqual(sorted(f[:4] for f in frames), sorted((r['x'], r['y'], r['w'], r['h']) for r in rects))
        self.assertTrue(all(f[5] == 1 for f in frames))

    def test_check_catches_a_changed_texel_in_a_rect_and_in_a_border(self):
        decoded, _ = synthetic(seed=5, packs=1, rects=0)
        r = {'k': 0, 'x': 100, 'y': 100, 'w': 8, 'h': 8, 'key': (1, (0,))}
        for name, (dx, dy) in (('in', (3, 3)), ('border', (-1, 4))):
            out = fresh('changed-' + name)
            pages = write(out, decoded, [dict(r)], 'rgba8')
            pg = pages[0]
            # The changed texel and the manifest's SHA-256 for it, so only the comparison can catch it.
            data = bytearray((out / pack.page_name(0)).read_bytes())
            at = (((r['y'] + dy) % pg.h) * pg.w + (r['x'] + dx) % pg.w) * 4
            data[at] ^= 0xFF
            (out / pack.page_name(0)).write_bytes(bytes(data))
            man = bytearray((out / pack.MANIFEST).read_bytes())
            old = pack.sha256(pack.encode_values(pg.vals, 'rgba8'))
            i = man.index(old)
            man[i : i + 32] = pack.sha256(bytes(data))
            (out / pack.MANIFEST).write_bytes(bytes(man))
            self.assertEqual(len(pack.check(out, decoded, 'rgba8')['mismatched']), 1, name)


def record(folder, data, build='Steam build 24040403', pack_name='t2d', binary=None, stage='recover'):
    hashes = next(h for h, n in port.KNOWN_BUILDS.items() if n == 'Steam build 24040403')
    rec = {'format': 1, 'stage': stage, 'pack': {'name': pack_name}, 'game': {
        'build': build, 'binary': binary or hashes[0], 'metadata': hashes[1]},
        'outputs': {'assemblies/Assembly-CSharp.dll': hashlib.sha256(data).hexdigest()}}
    (folder / 'provenance.json').write_text(json.dumps(rec), encoding='utf-8')


class Provenance(unittest.TestCase):
    BUILD = 'Steam build 24040403'

    def stage(self, name, data=b'MZ assembly'):
        d = fresh('prov-' + name)
        (d / 'assemblies').mkdir()
        (d / 'assemblies' / 'Assembly-CSharp.dll').write_bytes(data)
        return d

    def test_takes_the_recorded_assembly(self):
        d = self.stage('ok')
        record(d, b'MZ assembly')
        data, rec = provenance.assembly_bytes(d / 'assemblies' / 'Assembly-CSharp.dll', self.BUILD)
        self.assertEqual(data, b'MZ assembly')

    def test_refuses(self):
        cases = {
            'no-record': lambda d: None,
            'other-bytes': lambda d: record(d, b'something else'),
            'other-build': lambda d: record(d, b'MZ assembly', build='Steam build 1'),
            'other-binary': lambda d: record(d, b'MZ assembly', binary='00' * 32),
            'other-pack': lambda d: record(d, b'MZ assembly', pack_name='other'),
            'other-stage': lambda d: record(d, b'MZ assembly', stage='repair'),
        }
        for name, make in cases.items():
            d = self.stage(name)
            make(d)
            with self.assertRaises(provenance.Refused, msg=name):
                provenance.assembly_bytes(d / 'assemblies' / 'Assembly-CSharp.dll', self.BUILD)

    def test_refuses_a_folder_that_is_not_a_recover_stage(self):
        d = fresh('prov-flat')
        (d / 'Assembly-CSharp.dll').write_bytes(b'MZ')
        record(d, b'MZ')
        with self.assertRaises(provenance.Refused):
            provenance.assembly_bytes(d / 'Assembly-CSharp.dll', self.BUILD)


class Guards(unittest.TestCase):
    def test_frametable_writes_only_under_work(self):
        # The ownership check comes first, so point the CLI at no game: it must refuse before reading anything, and
        # an --out outside work/ must never be written.
        outside = Path(__file__).resolve().parents[4] / 'frametable-escape.json'
        r = subprocess.run([sys.executable, '-I', '-B', str(HERE.parent / 'frametable.py'), '--game', str(fresh('nogame')),
                            '--out', str(outside)], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('refusing', r.stdout + r.stderr)
        self.assertFalse(outside.exists())

    def test_inside_work(self):
        with self.assertRaises(SystemExit):
            port.inside_work(pack.WORK.parent / 'elsewhere')
        self.assertEqual(port.inside_work(pack.WORK / 'x'), (pack.WORK / 'x').resolve())

    def test_every_declaration_is_pinned(self):
        for table in (programs.PINNED, programs.PINNED_CG):
            for build, pins in table.items():
                for name, *_ in programs.DECLARED:
                    self.assertIn(name, pins, build)
        self.assertEqual(sorted(programs.PINNED), sorted(programs.PINNED_CG))


class Cleanup(unittest.TestCase):
    def test_pages_an_earlier_run_left_go_whatever_their_number(self):
        # p1000.bin and up: a name with four digits, which the earlier cleanup read as p100 and kept.
        decoded, rects = synthetic(seed=11, packs=1, rects=4)
        out = fresh('cleanup')
        # p0001.bin, p7.bin: names the earlier cleanup's three-character slice kept too.
        stale = ['p999.bin', 'p1000.bin', 'p1757.bin', 'p12345.bin', 'p0001.bin', 'p7.bin']
        for name in stale:
            (out / name).write_bytes(b'stale')
        (out / 'notes.bin').write_bytes(b'not a page')
        (out / 'p01x.bin').write_bytes(b'not a page name')
        pages = write(out, decoded, rects, 'rgba8')
        want = {pack.page_name(p) for p in range(len(pages))}
        self.assertLess(len(pages), 999)
        left = {f.name for f in out.glob('p*.bin')}
        self.assertEqual(left, want | {'p01x.bin'})
        self.assertTrue((out / 'notes.bin').exists())
        names = [name for name, *_ in pack.read_manifest((out / pack.MANIFEST).read_bytes())[0]]
        self.assertEqual(set(names), want)


if __name__ == '__main__':
    unittest.main()
