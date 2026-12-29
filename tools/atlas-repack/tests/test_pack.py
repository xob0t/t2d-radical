"""Tests for tools/atlas-repack on synthetic packs (random pixels, no game file): the texel encodings, the torus
placement (every rect at its place modulo its page, with its border of pack neighbours; cells shared only where they
agree), the manifest round trip, the read-back check (which must catch a changed texel, in a rect or its border),
LZ4 page files (the default: decoded to exactly the page's size, round trips, and the check reads through them; a
block that decodes to another size fails it) and --codec none, the frame table's provenance binding, the command line's guards, when a pack is reused (--reuse: only when built from
the very same inputs and still as its report says), and how the tools find Radical (RADICAL_ROOT; RADICAL a deprecated
alias that may not name another checkout).

    python -I -B -m unittest discover -s tools/atlas-repack/tests -v

Everything is written under work/tests/atlas-repack/.
"""

import contextlib
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent.parent))
import frametable  # noqa: E402
import pack  # noqa: E402
import port  # noqa: E402
import programs  # noqa: E402
import t2d_provenance as provenance  # noqa: E402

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


def write(out, decoded, rects, fmt, border=1, codec='lz4', how='groups', scene_keys=None):
    pngs = {k: bytes([k]) * 100 for k in decoded}  # stand-ins for the PNG bytes: only their size and SHA-256 are written
    pages, _stored = pack.write_pack(out, rects, decoded, pngs, fmt, PAGE, border, PASSES, codec=codec, how=how,
                                     scene_keys=scene_keys)
    return pages


def stored_bytes(out):
    """Each page's stored bytes, from its range of the container, in the pages' order."""
    pages, *_rest, containers = pack.read_manifest((out / pack.MANIFEST).read_bytes())
    box = (out / containers[0][0]).read_bytes()
    return [box[off : off + stored] for _box, off, *_r, stored in pages]


def replace_stored(out, p, new):
    """Page p's stored bytes replaced by `new`, and in the manifest its stored size and SHA-256, the container's size
    and every page's offset with them, so only the decode and the comparison can catch it."""
    man = bytearray((out / pack.MANIFEST).read_bytes())
    pages, *_rest, containers = pack.read_manifest(bytes(man))
    blobs = stored_bytes(out)
    blobs[p] = new
    order = sorted(range(len(pages)), key=lambda i: pages[i][1])
    offsets, box = pack.container_offsets(blobs, order), b''.join(blobs[i] for i in order)
    (out / containers[0][0]).write_bytes(box)
    (n,) = struct.unpack_from('<H', man, 36)
    struct.pack_into('<Q', man, 38 + n, len(box))
    base = 46 + n  # format 7, one container: the page records, 56 bytes each
    for i, blob in enumerate(blobs):
        rec = base + 56 * i
        struct.pack_into('<IQ', man, rec + 12, len(blob), offsets[i])
        man[rec + 24 : rec + 56] = pack.sha256(blob)
    (out / pack.MANIFEST).write_bytes(bytes(man))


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
        for fmt, codec in (('rgba4444', 'lz4'), ('rgba8', 'lz4'), ('rgba4444', 'none')):
            out = fresh('check-' + fmt + '-' + codec)
            pages = write(out, decoded, [dict(r) for r in rects], fmt, codec=codec)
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
        got_pages, got_passes, got_packs, got_groups, containers = pack.read_manifest((out / pack.MANIFEST).read_bytes())
        self.assertEqual([(w, h) for _box, _off, w, h, *_ in got_pages], [(pg.w, pg.h) for pg in pages])
        # One container, pages.bin, exactly the pages' stored bytes, laid out group by group.
        self.assertEqual(containers, [(pack.CONTAINER, (out / pack.CONTAINER).stat().st_size)])
        self.assertEqual([box for box, *_ in got_pages], [0] * len(pages))
        order = sorted(range(len(pages)), key=lambda p: got_pages[p][1])
        self.assertEqual(order, pack.layout(len(pages), got_groups))
        self.assertEqual([f for f in out.glob('p*.bin') if pack.PAGE_FILE.fullmatch(f.name)], [])
        self.assertEqual(got_passes, PASSES)
        self.assertEqual(len(got_packs), 1)
        size, digest, xxh3, w, h, edge, frames = got_packs[0]
        self.assertEqual((size, digest, xxh3, w, h, edge),
                         (100, pack.sha256(bytes([0]) * 100), pack.xxh3_128_bytes(bytes([0]) * 100), S, S, pack.EDGE_REPEAT))
        self.assertEqual(sorted(f[:4] for f in frames), sorted((r['x'], r['y'], r['w'], r['h']) for r in rects))
        self.assertTrue(all(f[5] == 1 for f in frames))
        # Groups: one per scene set, each listing the pages that hold its rects.
        want = {}
        for r in rects:
            want.setdefault(r['key'], set()).add(r['page'])
        self.assertEqual(sorted(tuple(ps) for _name, ps, _flags in got_groups), sorted(tuple(sorted(ps)) for ps in want.values()))
        self.assertTrue(all(name.startswith('set-') for name, _, _ in got_groups))

    def test_source_identity(self):
        """report.json's source_identity (radical#37's review, finding 2): each source's size, SHA-256 and XXH3-128
        recomputed from the game's bytes must be the manifest's; the stager refuses a format 6 pack without it."""
        decoded, rects = synthetic(seed=4, packs=2, rects=5)
        out = fresh('identity')
        write(out, decoded, rects, 'rgba4444')
        data = (out / pack.MANIFEST).read_bytes()
        pngs = {k: bytes([k]) * 100 for k in decoded}
        tp = pack.radical_manifest(None)
        proof = pack.source_identity(tp, data, pngs)
        self.assertEqual([s['xxh3'] for s in proof['sources']], [pack.xxh3_128_bytes(pngs[k]).hex() for k in (0, 1)])
        self.assertIsNone(tp.check_source_proof(data, proof))
        # The game's bytes are not the records': two sources of one size whose records were swapped.
        with self.assertRaises(SystemExit) as e:
            pack.source_identity(tp, data, {0: pngs[1], 1: pngs[0]})
        self.assertIn('source 0', str(e.exception.code))
        # A pack reused only with its proof.
        inputs = Reuse().inputs()
        report = {'build': inputs['build'], 'inputs': inputs, 'manifest_sha256': hashlib.sha256(data).hexdigest(),
                  'check': {'rects': 10, 'mismatched': 0}}
        (out / 'report.json').write_text(json.dumps(report), encoding='utf-8')
        self.assertIn('no record of the source check', pack.reusable(out, inputs, tp))
        report['source_identity'] = proof
        (out / 'report.json').write_text(json.dumps(report), encoding='utf-8')
        self.assertIsNone(pack.reusable(out, inputs, tp))

    def test_groups_by_kind(self):
        decoded, _ = synthetic(seed=4, packs=1, rects=0)
        keys = [(0, ()), (1, (2, 5)), (1, (3,)), (2, ('lang:JP',)), (3, ('unreached',))]
        rects = [{'k': 0, 'x': 10 + 40 * i, 'y': 10, 'w': 8, 'h': 8, 'key': key} for i, key in enumerate(keys)]
        out = fresh('groups')
        write(out, decoded, rects, 'rgba8')
        groups = pack.read_manifest((out / pack.MANIFEST).read_bytes())[3]
        self.assertEqual([name for name, _, _ in groups], ['shared', 'set-0', 'set-1', 'lang-JP'])
        self.assertEqual({f for _, _, f in groups}, {0})
        for (name, ps, _f), r in zip(groups, rects):
            self.assertIn(r['page'], ps, name)
        # The unreached frame's page is in a group only if it shares it with a reached frame.
        unreached = rects[4]['page']
        self.assertEqual(any(unreached in ps for _, ps, _ in groups), any(r['page'] == unreached for r in rects[:4]))

    def test_reader_group_limits(self):
        # The reader refuses what Radical's readers refuse (t2d-radical#17's review): more than 2^20 group entries in
        # all, counted before the indices are read, and more than 65,535 groups.
        decoded, rects = synthetic(seed=5, packs=1)
        out = fresh('group-limits')
        write(out, decoded, rects, 'rgba8')
        man = (out / pack.MANIFEST).read_bytes()
        groups = pack.read_manifest(man)[3]
        self.assertTrue(groups)
        # The first group's count raised past the limit: its record's count field, after its name.
        npages = struct.unpack_from('<I', man, 16)[0]
        pos = len(man) - sum(10 + len(g[0]) + 2 * len(g[1]) for g in groups)
        (n,) = struct.unpack_from('<H', man, pos)
        big = bytearray(man)
        struct.pack_into('<I', big, pos + 6 + n, pack.MAX_GROUP_ENTRIES + 1)
        with self.assertRaises(AssertionError) as e:
            pack.read_manifest(bytes(big))
        self.assertIn('more group entries than Radical takes', str(e.exception))
        self.assertGreater(npages, 0)
        many = bytearray(man)
        struct.pack_into('<I', many, 28, pack.MAX_GROUPS + 1)
        with self.assertRaises(AssertionError) as e:
            pack.read_manifest(bytes(many))
        self.assertIn('more groups than Radical takes', str(e.exception))

    def test_named_groups(self):
        # One named group per scene key (app:, level:, map:; not others), the pages of every scene with it, the
        # pages fewer scenes draw first; after the draw groups, and the container laid out as without them.
        decoded, _ = synthetic(seed=4, packs=1, rects=0)
        scenes = [{0}, {0, 1}, {1}, {1, 2}, {2}]
        rects = [{'k': 0, 'x': 10 + 90 * i, 'y': 10 + 120 * (i % 2), 'w': 8, 'h': 8, 'key': (1, tuple(sorted(sc))),
                  'scenes': sc} for i, sc in enumerate(scenes)]
        keys = [['app:Title', 'level:3'], ['map:7', 'other:1'], ['app:Title']]
        out, plain = fresh('named'), fresh('named-plain')
        mine = [dict(r) for r in rects]
        written = write(out, decoded, mine, 'rgba8', scene_keys=keys)
        write(plain, decoded, [dict(r) for r in rects], 'rgba8')
        groups = pack.read_manifest((out / pack.MANIFEST).read_bytes())[3]
        draw = [g for g in groups if g[2] == 0]
        named = {g[0]: g[1] for g in groups if g[2] == pack.GROUP_NAMED}
        self.assertEqual(draw, pack.read_manifest((plain / pack.MANIFEST).read_bytes())[3])
        self.assertEqual(groups[: len(draw)], draw)
        self.assertEqual(sorted(named), ['app:Title', 'level:3', 'map:7'])

        def pages_of(ks):
            return {mine[i]['page'] for i, sc in enumerate(scenes) if sc & ks}

        self.assertEqual(set(named['app:Title']), pages_of({0, 2}))
        self.assertEqual(set(named['level:3']), pages_of({0}))
        self.assertEqual(set(named['map:7']), pages_of({1}))
        nscenes = [len(set().union(*[r['scenes'] for r in pg.rects])) for pg in written]
        for ps in named.values():
            self.assertEqual(len(ps), len(set(ps)))
            self.assertEqual([nscenes[p] for p in ps], sorted(nscenes[p] for p in ps))
        self.assertEqual((out / pack.CONTAINER).read_bytes(), (plain / pack.CONTAINER).read_bytes())

    def test_check_catches_a_changed_texel_in_a_rect_and_in_a_border(self):
        decoded, _ = synthetic(seed=5, packs=1, rects=0)
        r = {'k': 0, 'x': 100, 'y': 100, 'w': 8, 'h': 8, 'key': (1, (0,))}
        for name, (dx, dy) in (('in', (3, 3)), ('border', (-1, 4))):
            out = fresh('changed-' + name)
            pages = write(out, decoded, [dict(r)], 'rgba8', codec='none')
            pg = pages[0]
            # The changed texel and the manifest's SHA-256 for it, so only the comparison can catch it.
            data = bytearray(stored_bytes(out)[0])
            at = (((r['y'] + dy) % pg.h) * pg.w + (r['x'] + dx) % pg.w) * 4
            data[at] ^= 0xFF
            replace_stored(out, 0, bytes(data))
            self.assertEqual(len(pack.check(out, decoded, 'rgba8')['mismatched']), 1, name)

    def test_radical_manifest_parses_pack_output(self):
        """Radical's tools/texture-pack/manifest.py parses pack.py's format 8 output (draw groups, named groups,
        LZ4 and uncompressed, RGBA 4444 and RGBA8) and agrees with pack.read_manifest()."""
        radical_man_path = port.radical_root() / 'tools' / 'texture-pack' / 'manifest.py'
        if not radical_man_path.is_file():
            self.skipTest(f'no Radical manifest.py at {radical_man_path}')
        tp = pack.radical_manifest(None)
        decoded, rects = synthetic(seed=9, packs=2, rects=20)
        for i, r in enumerate(rects):
            r['scenes'] = {i % 3}
        keys = [['app:Title', 'level:1'], ['map:2'], ['app:Outro']]
        for fmt, codec in (('rgba4444', 'lz4'), ('rgba8', 'none')):
            with self.subTest(fmt=fmt, codec=codec):
                out = fresh(f'radman-{fmt}-{codec}')
                write(out, decoded, [dict(r) for r in rects], fmt, codec=codec, scene_keys=keys)
                data = (out / pack.MANIFEST).read_bytes()
                self.assertEqual(tp.version_of(data), pack.VERSION)
                rp, rpasses, rsrc, rgroups, rboxes = tp.read_all(data)
                pp, ppasses, psrc, pgroups, pboxes = pack.read_manifest(data)
                self.assertEqual(len(rp), len(pp))
                self.assertEqual([(b['file'], b['size']) for b in rboxes], pboxes)
                self.assertEqual(len(rpasses), len(ppasses))
                self.assertEqual(len(rsrc), len(psrc))
                self.assertEqual([(g['name'], g['pages'], pack.GROUP_NAMED if g['named'] else 0) for g in rgroups], pgroups)
                self.assertEqual(tp.verify_pack(out, data, tp.lz4_decoder()), [])

    def test_layout(self):
        groups = [('shared', [1, 3]), ('set-0', [0, 3, 4]), ('lang-JP', [4, 6])]
        self.assertEqual(pack.layout(8, groups), [1, 3, 0, 4, 6, 2, 5, 7])
        self.assertEqual(pack.layout(8, groups, 'index'), list(range(8)))
        # Each group's pages that weren't placed before it are contiguous, in its order.
        decoded, rects = synthetic(seed=8, packs=2, rects=30)
        out = fresh('layout')
        write(out, decoded, rects, 'rgba4444')
        pages, _p, _s, groups, _c = pack.read_manifest((out / pack.MANIFEST).read_bytes())
        offset = {p: pages[p][1] for p in range(len(pages))}
        placed = set()
        for _name, members, _flags in groups:
            new = [p for p in members if p not in placed]
            spans = [(offset[p], offset[p] + pages[p][8]) for p in new]
            self.assertEqual(spans, sorted(spans))
            self.assertTrue(all(a[1] == b[0] for a, b in zip(spans, spans[1:])), _name)
            placed.update(new)
        out = fresh('layout-index')
        write(out, decoded, rects, 'rgba4444', how='index')
        pages = pack.read_manifest((out / pack.MANIFEST).read_bytes())[0]
        self.assertEqual([pg[1] for pg in pages], sorted(pg[1] for pg in pages))


class Codecs(unittest.TestCase):
    def test_lz4_pages(self):
        decoded, rects = synthetic(seed=6, packs=1, rects=10)
        out = fresh('lz4')
        pages = write(out, decoded, [dict(r) for r in rects], 'rgba4444')
        got_pages = pack.read_manifest((out / pack.MANIFEST).read_bytes())[0]
        blobs = stored_bytes(out)
        for p, (_box, _off, w, h, tf, size, digest, codec, stored) in enumerate(got_pages):
            data = blobs[p]
            texels = pack.encode_values(pages[p].vals, 'rgba4444')
            self.assertEqual((codec, size, stored, digest), (pack.CODECS['lz4'], len(texels), len(data), pack.sha256(data)))
            self.assertLessEqual(stored, pack.lz4_bound(size))
            self.assertEqual(pack.decode_stored(data, codec, size), texels)
        # Mostly padding, as T2D's pages are: much smaller than the texels.
        blank = np.zeros((S, S, 4), np.uint8)
        blank[100:120, 100:120] = 200
        out = fresh('lz4-padding')
        pg = write(out, {0: blank}, [{'k': 0, 'x': 100, 'y': 392, 'w': 20, 'h': 20, 'key': (1, (0,))}], 'rgba4444')[0]
        self.assertLess((out / pack.CONTAINER).stat().st_size * 20, pg.w * pg.h * 2)

    def test_none_stores_the_texels(self):
        decoded, rects = synthetic(seed=6, packs=1, rects=5)
        out = fresh('codec-none')
        pages = write(out, decoded, [dict(r) for r in rects], 'rgba8', codec='none')
        blobs = stored_bytes(out)
        for p, (*_rest, codec, stored) in enumerate(pack.read_manifest((out / pack.MANIFEST).read_bytes())[0]):
            self.assertEqual(codec, pack.CODECS['none'])
            self.assertEqual(blobs[p], pack.encode_values(pages[p].vals, 'rgba8'))
            self.assertEqual(stored, len(blobs[p]))

    def test_check_catches_a_changed_texel_in_an_lz4_page(self):
        decoded, _ = synthetic(seed=5, packs=1, rects=0)
        r = {'k': 0, 'x': 100, 'y': 100, 'w': 8, 'h': 8, 'key': (1, (0,))}
        out = fresh('lz4-changed')
        pg = write(out, decoded, [dict(r)], 'rgba8')[0]
        texels = bytearray(pack.encode_values(pg.vals, 'rgba8'))
        texels[((r['y'] + 3) % pg.h * pg.w + (r['x'] + 3) % pg.w) * 4] ^= 0xFF
        block = pack.encode_page(bytes(texels), 'lz4')
        self.reseal(out, pg, block)
        self.assertEqual(len(pack.check(out, decoded, 'rgba8')['mismatched']), 1)

    def test_check_refuses_a_block_of_another_size(self):
        decoded, _ = synthetic(seed=5, packs=1, rects=0)
        r = {'k': 0, 'x': 100, 'y': 100, 'w': 8, 'h': 8, 'key': (1, (0,))}
        out = fresh('lz4-short')
        pg = write(out, decoded, [dict(r)], 'rgba8')[0]
        texels = pack.encode_values(pg.vals, 'rgba8')
        self.reseal(out, pg, pack.encode_page(texels[:-4], 'lz4'))  # decodes to 4 bytes fewer than the page
        with self.assertRaises(Exception):
            pack.check(out, decoded, 'rgba8')

    @staticmethod
    def reseal(out, pg, block):
        """Page 0's stored bytes replaced by `block`, and its stored size and SHA-256 in the manifest with it, so only
        the decode and the comparison can catch it."""
        replace_stored(out, 0, block)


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
        # The build identity check comes first, so point the CLI at no game: it must refuse before reading anything, and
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

    def test_shader_probe_requires_matching_offline_package(self):
        import hashlib
        path = fresh('probe-build')
        dll = path / 'GameAssembly.dll'
        dll.write_bytes(b'port')
        info = path / 'build-info.json'
        record = dict(pack='t2d', arch='x64', game_build='test', backend='dn2cpp')
        record[dll.name] = hashlib.sha256(dll.read_bytes()).hexdigest()
        args = ['--game-assembly', str(dll.resolve())]
        with mock.patch.dict(os.environ, T2D_PROBE_BUILD=str(path)):
            with self.assertRaises(programs.Mismatch):
                programs.probe_assembly('test')
            info.write_text(json.dumps(record))
            self.assertEqual(programs.probe_assembly('test'), args)
            with self.assertRaises(programs.Mismatch):
                programs.probe_assembly('other')
            del record['backend']
            data = path / 'Data' / 'il2cpp_data'
            meta = data / 'Metadata' / 'global-metadata.dat'
            record[meta.name] = hashlib.sha256(b'meta').hexdigest()
            info.write_text(json.dumps(record))
            with self.assertRaises(programs.Mismatch):
                programs.probe_assembly('test')
            meta.parent.mkdir(parents=True)
            meta.write_bytes(b'meta')
            self.assertEqual(programs.probe_assembly('test'), args + ['--il2cpp-data', str(data.resolve())])
            dll.write_bytes(b'changed')
            with self.assertRaises(programs.Mismatch):
                programs.probe_assembly('test')

    def test_programs_need_vita_target_8(self):
        """radical.exe --cg-programs is vita_target 8's: programs.read refuses an older Radical before running it, and
        pack.py asks locate for vita_target with texture_pack."""
        root = fresh('vita-target-7')
        (root / 'tools').mkdir()
        (root / 'tools' / 'api.json').write_text(json.dumps({'vita_target': 7}), encoding='utf-8')
        with mock.patch.object(programs.subprocess, 'run', side_effect=AssertionError('ran')) as ran, \
                self.assertRaises(programs.Mismatch) as e:
            programs.read('game', 'Steam build 24040403', str(root), str(root))
        self.assertIn('vita_target API 7', str(e.exception))
        ran.assert_not_called()
        src = (HERE.parent / 'pack.py').read_text(encoding='utf-8')
        self.assertIn("needs=('texture_pack', 'vita_target')", src)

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
        write(out, decoded, rects, 'rgba8')
        # Format 7 writes no page files: every one an earlier run left goes (pages.bin isn't one of their names).
        left = {f.name for f in out.glob('p*.bin')}
        self.assertEqual(left, {'p01x.bin', pack.CONTAINER})
        self.assertTrue((out / 'notes.bin').exists())
        self.assertEqual(pack.read_manifest((out / pack.MANIFEST).read_bytes())[4][0][0], pack.CONTAINER)


class Reuse(unittest.TestCase):
    OPTIONS = {'format': 'rgba4444', 'codec': 'lz4', 'page': 256, 'border': 1, 'open_pages': 8, 'global_frac': 0.5}

    def inputs(self, **change):
        args = dict(build='Steam build 24040403', pngs={0: b'png0', 1: b'png1'}, asm_bytes=b'asm', scenes_bytes=b'{}',
                    passes=PASSES, options=dict(self.OPTIONS))
        args.update(change)
        return pack.inputs_record(**args)

    def built(self, name, inputs, mismatched=0):
        d = fresh(name)
        decoded, rects = synthetic(seed=4, packs=1, rects=5)
        write(d, decoded, rects, 'rgba4444')
        data = (d / pack.MANIFEST).read_bytes()
        report = {'build': inputs['build'], 'inputs': inputs, 'manifest_sha256': hashlib.sha256(data).hexdigest(),
                  'check': {'rects': 10, 'mismatched': mismatched}}
        (d / 'report.json').write_text(json.dumps(report), encoding='utf-8')
        return d

    def test_reused_only_with_the_same_inputs(self):
        inputs = self.inputs()
        d = self.built('reuse-same', json.loads(json.dumps(inputs)))  # as report.json gives it back
        self.assertIsNone(pack.reusable(d, inputs))
        cg = list(PASSES)
        cg[0] = cg[0][:3] + (bytes([9]) * 32,) + cg[0][4:]  # one Cg digest changed
        changes = {
            'build': self.inputs(build='Steam build 1'),
            'sources': self.inputs(pngs={0: b'png0', 1: b'other'}),
            'assembly_sha256': self.inputs(asm_bytes=b'other asm'),
            'scenes_sha256': self.inputs(scenes_bytes=b'{"x": 1}'),
            'passes': self.inputs(passes=cg),
            'options': self.inputs(options=dict(self.OPTIONS, border=2)),
        }
        for key, other in changes.items():
            with self.subTest(key=key):
                why = pack.reusable(d, other)
                self.assertIsNotNone(why)
                self.assertIn(key, why)
        older = dict(inputs, packer_version=pack.PACKER_VERSION - 1)
        self.assertIn('packer_version', pack.reusable(self.built('reuse-older', older), inputs))

    def test_not_reused_when_the_pack_is_not_what_its_report_says(self):
        inputs = self.inputs()
        d = self.built('reuse-manifest', inputs)
        (d / pack.MANIFEST).write_bytes(b'another manifest')
        self.assertIn('not the one', pack.reusable(d, inputs))
        d = self.built('reuse-check', inputs, mismatched=3)
        self.assertIn('check', pack.reusable(d, inputs))
        d = self.built('reuse-unchecked', inputs)
        r = json.loads((d / 'report.json').read_text(encoding='utf-8'))
        del r['check']
        (d / 'report.json').write_text(json.dumps(r), encoding='utf-8')
        self.assertIn('check', pack.reusable(d, inputs))
        d = self.built('reuse-old-report', inputs)
        (d / 'report.json').write_text(json.dumps({'build': inputs['build']}), encoding='utf-8')
        self.assertIn('records no inputs', pack.reusable(d, inputs))
        d = self.built('reuse-no-report', inputs)
        (d / 'report.json').unlink()
        self.assertIn('report.json', pack.reusable(d, inputs))

    def test_not_reused_without_its_container(self):
        """radical#39's review, finding 6: the manifest and report alone don't make a pack; Radical opens every
        container the manifest lists, of the size it gives, when it opens the pack."""
        inputs = self.inputs()
        d = self.built('reuse-container', inputs)
        self.assertIsNone(pack.reusable(d, inputs))
        box = d / pack.CONTAINER
        body = box.read_bytes()
        box.unlink()
        self.assertIn(f'container {pack.CONTAINER} is missing', pack.reusable(d, inputs))
        box.write_bytes(body[:-1])
        self.assertIn(f'{len(body) - 1} bytes, not the {len(body)}', pack.reusable(d, inputs))
        box.write_bytes(body + b'x')
        self.assertIn('bytes, not the', pack.reusable(d, inputs))
        box.unlink()
        box.mkdir()
        self.assertIn('not a regular file', pack.reusable(d, inputs))
        box.rmdir()
        box.write_bytes(body)
        self.assertIsNone(pack.reusable(d, inputs))


class RadicalVariable(unittest.TestCase):
    def setUp(self):
        self.a, self.b = fresh('radical-a'), fresh('radical-b')

    def env(self, **values):
        env = {k: v for k, v in os.environ.items() if k not in ('RADICAL', 'RADICAL_ROOT')}
        env.update(values)
        return mock.patch.dict(os.environ, env, clear=True)

    def test_radical_root_is_the_variable(self):
        with self.env(RADICAL_ROOT=str(self.a)):
            self.assertEqual(port.radical_root(), self.a)
            self.assertEqual(port.radical_root(str(self.b)), self.b)  # --radical wins

    def test_radical_is_a_deprecated_alias(self):
        err = io.StringIO()
        with self.env(RADICAL=str(self.a)), contextlib.redirect_stderr(err):
            self.assertEqual(port.radical_root(), self.a)
        with self.env(RADICAL=str(self.a), RADICAL_ROOT=str(self.a)):
            self.assertEqual(port.radical_root(), self.a)  # the same checkout: fine

    def test_two_checkouts_are_refused(self):
        with self.env(RADICAL=str(self.a), RADICAL_ROOT=str(self.b)):
            with self.assertRaises(SystemExit) as e:
                port.radical_root()
            self.assertIn('two Radical checkouts', str(e.exception.code))


class PortVariable(unittest.TestCase):
    def setUp(self):
        self.a, self.b = fresh('port-a'), fresh('port-b')

    def env(self, **values):
        env = {k: v for k, v in os.environ.items() if k not in ('T2D_PORT', 'T2D_VITA_PORT')}
        env.update(values)
        return mock.patch.dict(os.environ, env, clear=True)

    def test_t2d_port_is_the_variable(self):
        with self.env(T2D_PORT=str(self.a)):
            self.assertEqual(port.vita_port(), self.a)
            self.assertEqual(port.vita_port(str(self.b)), self.b)  # --vita-port wins

    def test_t2d_vita_port_is_a_deprecated_alias(self):
        err = io.StringIO()
        port._locate().LOCATOR._reported.discard('T2D_VITA_PORT')  # warned once per process
        with self.env(T2D_VITA_PORT=str(self.a)), contextlib.redirect_stderr(err):
            self.assertEqual(port.vita_port(), self.a)
        self.assertIn('deprecated', err.getvalue())
        with self.env(T2D_VITA_PORT=str(self.a), T2D_PORT=str(self.a)):
            self.assertEqual(port.vita_port(), self.a)

    def test_two_port_checkouts_are_refused(self):
        with self.env(T2D_VITA_PORT=str(self.a), T2D_PORT=str(self.b)):
            with self.assertRaises(SystemExit) as e:
                port.vita_port()
            self.assertIn('two T2D Vita port checkouts', str(e.exception.code))


class FrametableGaps(unittest.TestCase):
    def test_gap_in_non_uv_array_raises(self):
        """A Rewind gap (holes with markers) in tex, frw, frh, ofx or ofy must raise, not silently become 0."""
        fake_asm = mock.Mock()
        fake_asm.method.return_value = 'm'
        fake_asm.run.return_value = ({(frametable.PACK, 'imageclassname'): [1]}, 0)
        blobs = {b: [16] for b in frametable.BLOBS}

        def fake_jagged(bad_key):
            def _jagged(_asm, _method, field):
                for key, _m, f in frametable.JAGGED:
                    if f == field:
                        if key == bad_key:
                            return [[None]], 1
                        return [[1.0 / 4096 if key.startswith('uv') else 1]], 0
                raise AssertionError(field)
            return _jagged

        for bad_key in ('tex', 'frw', 'frh', 'ofx', 'ofy', 'uvx'):
            with self.subTest(key=bad_key), \
                    mock.patch.object(frametable.il, 'Assembly', return_value=fake_asm), \
                    mock.patch.object(frametable, 'constants', return_value={'IMAGE_A': 1}), \
                    mock.patch.object(frametable, 'blob_fields', return_value=blobs), \
                    mock.patch.object(frametable, 'jagged', side_effect=fake_jagged(bad_key)):
                with self.assertRaises(SystemExit) as e:
                    frametable.read(b'dummy')
                self.assertIn('Rewind left 1 gaps', str(e.exception.code))



class Lz4Pin(unittest.TestCase):
    """The lz4 package that writes the pages is pinned, so a pack is reproducible (t2d-radical#9's review)."""

    def test_requirements_pin_the_packers_version(self):
        req = (Path(pack.__file__).parent / 'requirements.txt').read_text(encoding='utf-8')
        self.assertIn(f'lz4=={pack.LZ4_PACKAGE}', req.splitlines())

    def test_installed_is_the_pinned(self):
        self.assertEqual(pack.lz4_versions(), (pack.LZ4_PACKAGE, pack.LZ4_LIBRARY))

    def test_same_bytes_twice(self):
        texels = bytes(range(256)) * 64
        self.assertEqual(pack.encode_page(texels, 'lz4'), pack.encode_page(bytes(texels), 'lz4'))
        self.assertEqual(hashlib.sha256(pack.encode_page(texels, 'lz4')).hexdigest()[:16], LZ4_GOLDEN)


# The SHA-256 of encode_page(bytes(range(256)) * 64, 'lz4') with lz4 4.4.5 (LZ4 1.9.4) at level 12: another library
# that writes other bytes for the same page fails here.
LZ4_GOLDEN = '499f39464a3c3774'


if __name__ == '__main__':
    unittest.main()
