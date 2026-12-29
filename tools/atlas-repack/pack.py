# ruff: noqa: N806, UP031
"""Repacks Terminator 2D: NO FATE's twelve 4096x4096 texture packs into small pages, and writes the texture pack
Radical's texture substitution reads (Radical's runtime/render/texture_pack.h and docs/texture-pack.md, format 8).

The scheme (frames grouped by the scenes that draw them, so a scene draws from few pages) and the read-back check
are the T2D Vita port's (t2d-no-fate-vita, tools/downgrade/atlas/repack.py at 5a6af17, MIT, (c) 2026 xob0t;
docs/textures.md there). What changed for Radical:
  - The output is Radical's texture pack: raw pages in the layout the device uploads as they are, and a manifest
    that names each pack by the SHA-256 and size of its PNG bytes, maps every frame rect of every pack to its page,
    and declares the shader passes Radical may draw from pages (programs.py). The game's code is not changed.
  - Pages are tori. A rect goes into its page at its place in the pack modulo the page's size, and the page is
    sampled with Repeat; every page side is a power of two that divides 4096. Radical then draws from the page with
    UVs that are the pack's times a power of two, so every sample, at any scale or rotation and with point or
    bilinear filtering, reads the very texels with the very weights it would in the pack. Frames can't move, so
    the port's skyline packer is gone: a rect goes into the first page of its scene group whose cells it needs are
    free or already hold the same texels, or into a new page.
  - Each rect has --border texels of its pack's own neighbours around it (the pack's other side past its edge, as
    Repeat reads it: the packs wrap with Repeat), so a sample whose filter reaches just past the rect still reads
    what it would in the pack. That replaces the port's transparent padding.
  - Pages are RGBA 4444 in GXM's U4U4U4U4_ABGR layout (R in bits 0-3, A in 12-15), or RGBA8 (--format rgba8,
    exact, for render checks). Rows run bottom first, as Radical keeps Texture2D rows.
  - Pages are stored as LZ4 blocks, compressed with LZ4-HC at level 12 (manifest format 5; --codec none stores the
    texels as they are). Most of a page is transparent padding the torus layout leaves, so T2D's RGBA 4444 pack is
    about 24 times smaller on disk. The manifest gives each page's stored size and the SHA-256 of the stored bytes;
    Radical checks the digest before it decodes, and refuses a block that decodes to any other size than the page's.
  - The manifest names the pages' groups (format 4): the pages of each scene set, of the frames most scenes draw
    ("shared"), and of each language's fonts. The first draw from a page of a group has Radical read and check the
    group's other pages ahead, on a background thread (Radical's docs/texture-pack.md, "Loading ahead"). Frames no
    scene reaches are in no group.
  - The pages are stored in one container, pages.bin (manifest format 7), each at an offset the manifest gives; the
    engine opens it once and reads every page at its offset. On a PS Vita each file opened on the memory card cost
    tens of milliseconds, and the pack was 1,759 files (docs/vita.md, "One container"). The container holds the pages
    in the order they are read: group by group, in the manifest's order of groups, each group's pages in its own
    order (the order Radical reads a group ahead in), a page in several groups with the first of them, and the pages
    of no group last (--layout index: in the pages' order).
  - The manifest also names a group for each scene key of the scene data (format 8's named groups): "app:<Class>",
    "level:<id>" and "map:<id>", each the pages of every scene with that key. Radical reads a named group ahead only
    when the game's code names it, never at a draw: the recovered pass recovered/passes/ScenePreload.cs names the
    scene the game is about to cut to (Transition.start's next App, Game.loadScriptByLevelID's level,
    GameMap.loadFile's map). Its pages are listed in the order Radical reads them: those of fewer scenes first (the
    scene's own, which no earlier scene loaded), then the smaller, then by index. They come after the draw groups and
    change neither the pages nor the container's layout (docs/vita.md, "Scene cuts").
  - The game's files are read only after the build identity check (tools/port.py: GameAssembly.dll and
    global-metadata.dat match a known build by SHA-256). The frame table is read only from the
    Rewind output Radical's recover stage wrote for that build, by its provenance record (t2d_provenance.py).

After writing, every rect and its border is read back through the manifest and the written pages (LZ4 pages
decoded, to exactly the page's size), as a torus, and compared with its pack (rounded to 4 bits per channel for RGBA
4444) byte for byte; a difference stops the run.

Outputs, in --out (under this repo's work/; default work/texture-pack/<format>):
  manifest.bin   the texture pack's manifest (Radical's format 8, runtime/render/texture_pack_manifest.h)
  pages.bin      the pages, one after another: one LZ4 block of the texels each (--codec lz4, the default), or the raw
                 texels (--codec none)
  report.json, memory.md   pages and bytes per scene; report.json also records what the pack was built from
                 ("inputs") and the SHA-256 of the manifest written ("manifest_sha256"), which the stager checks

--reuse keeps the pack already in --out when it was built from exactly these inputs, and builds it otherwise. The
inputs are everything the pack's bytes depend on: PACKER_VERSION (raised with any change to what this tool writes),
the game build the build identity check passed, the SHA-256 of each source PNG, of the recovered Assembly-CSharp.dll the
frame table is read from and of scenes.json, the declared passes (the game's DXBC digests and Radical's Cg digests,
as programs.read checked them), and the options. The pack must also still be what its report says: the manifest's
SHA-256 as recorded, and a read-back check that ran and found no difference. scripts/vita/build.py runs this with
--reuse and --radical set to the Radical checkout it took.

Radical reads it with: radical.exe --game <T2D> --texture-pack <out>/manifest.bin [--texture-budget <MiB>]

Usage: python -I -B tools/atlas-repack/pack.py [--game <T2D folder>] [--radical <Radical checkout>]
           [--vita-port <t2d-no-fate-vita>] [--asm <recover stage>/assemblies/Assembly-CSharp.dll]
           [--schemas <Radical's work/typetrees>] [--format rgba4444|rgba8] [--codec lz4|none] [--out <dir under work/>]
           [--layout groups|index] [--reuse]
"""

import argparse
import collections
import hashlib
import io
import json
import os
import re
import stat
import struct
import sys
import time
from pathlib import Path

import lz4
import lz4.block
import numpy as np
import xxhash
from PIL import Image

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import port  # noqa: E402

WORK = port.WORK

MB = 1024 * 1024
LANGS = ('CNS', 'CNT', 'JP', 'KR')
MAGIC, VERSION = b'RDTXPACK', 8
GROUP_NAMED = 1  # format 8: a group read ahead only when the game's code names it (Radical's kGroupNamed)
# Radical's limits on a manifest's groups (texture_pack_manifest.cpp, tools/texture-pack/manifest.py): at most 65,535
# groups, and at most 2^20 page indices in all of them.
MAX_GROUPS, MAX_GROUP_ENTRIES = 65535, 1 << 20
NAMED_KEYS = ('app:', 'level:', 'map:')  # the scene data's keys that name a group
TEXEL_FORMATS = {'rgba4444': 1, 'rgba8': 2}
CODECS = {'none': 0, 'lz4': 1}  # how a page file stores its texels (format 5)
LZ4_LEVEL = 12  # LZ4-HC's highest: the decode is as fast at any level, and the pack is smallest
# The lz4 package and the LZ4 library it bundles that write the pages (tools/atlas-repack/requirements.txt). LZ4-HC's
# output can change between library versions, so a pack is only reproducible with these; any other refuses --codec
# lz4, and the versions are among the inputs report.json records (--reuse).
LZ4_PACKAGE, LZ4_LIBRARY = '4.4.5', '1.9.4'
EDGE_REPEAT = 2  # the border past a pack's edge holds its other side, as Repeat reads it
MANIFEST = 'manifest.bin'
CONTAINER = 'pages.bin'  # format 7: every page's stored bytes, at the offsets the manifest gives
# Raised with every change to what this tool writes for the same inputs (layout, encoding, manifest, check): a pack
# built by another version is never reused (--reuse).
PACKER_VERSION = 7  # 2: manifest format 4, with page groups; 3: format 5, pages stored as LZ4 blocks; 4: format 6,
# each source's XXH3-128 beside its SHA-256; 5: report.json's source_identity; 6: format 7, the pages in one container
# laid out in read order; 7: format 8, a named group per scene key
# XXH3-128 (manifest format 6) names each source by its encoded bytes beside their SHA-256: Radical identifies a source
# by its size and XXH3-128 at LoadImage, which hashes at memory speed where SHA-256 took seconds on a Vita (Radical's
# docs/texture-pack.md, "Identifying sources"). Its output is frozen since xxHash 0.8.0; xxh3_128_bytes() checks the
# installed package against known digests (Radical's tests check its own build against the same ones).
XXH3_KNOWN = ((b'', '99aa06d3014798d86001c324468d497f'), (b'abc', '06b05ab6733a618578af5f94892f3950'))


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def inputs_record(build, pngs, asm_bytes, scenes_bytes, passes, options):
    """What the pack's bytes depend on, as report.json records it (--reuse compares it whole)."""
    return {
        'packer_version': PACKER_VERSION,
        'build': build,
        'sources': {str(k): sha256_hex(v) for k, v in sorted(pngs.items())},
        'assembly_sha256': sha256_hex(asm_bytes),
        'scenes_sha256': sha256_hex(scenes_bytes),
        'passes': [{'vs': vs.hex(), 'ps': ps.hex(), 'cg_vs': cg_vs.hex(), 'cg_ps': cg_ps.hex(), 'kind': kind, 'mask': mask,
                    'property': prop} for vs, ps, cg_vs, cg_ps, kind, mask, prop in passes],
        'options': options,
    }


def reusable(out, inputs, tp_manifest=None):
    """None if the pack in `out` was built from `inputs` and is still what its report says; otherwise why not. Its
    manifest must be the one the report records, and every container that manifest lists must be a regular file in
    `out` of the size it gives (a missing or cut container is a pack Radical doesn't open). The containers' bytes aren't
    hashed here: the read-back check covered them when the pack was built, and scripts/vita/stage_data.py checks every
    page's SHA-256 before it sends anything."""
    try:
        report = json.loads((out / 'report.json').read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        return f'no readable report.json ({e.__class__.__name__})'
    recorded = report.get('inputs')
    if not isinstance(recorded, dict):
        return 'its report.json records no inputs (built by an older pack.py)'
    if recorded != inputs:
        keys = sorted(k for k in set(recorded) | set(inputs) if recorded.get(k) != inputs.get(k))
        return 'it was built from other inputs: ' + ', '.join(keys)
    try:
        data = (out / MANIFEST).read_bytes()
    except OSError:
        return f'no {MANIFEST}'
    if sha256_hex(data) != report.get('manifest_sha256'):
        return f'its {MANIFEST} is not the one its report.json records'
    check = report.get('check')
    if not isinstance(check, dict) or check.get('mismatched') != 0:
        return "its read-back check didn't run or didn't pass"
    try:
        containers = read_manifest(data)[4]
    except (AssertionError, ValueError, struct.error, UnicodeDecodeError, IndexError) as e:
        return f'its {MANIFEST} is not one this packer reads ({e.__class__.__name__})'
    for name, size in containers:
        try:
            st = os.lstat(out / name)
        except OSError:
            return f'its container {name} is missing'
        if not stat.S_ISREG(st.st_mode):
            return f'its container {name} is not a regular file'
        if st.st_size != size:
            return f'its container {name} has {st.st_size} bytes, not the {size} its {MANIFEST} gives'
    if tp_manifest is not None:
        try:
            why = tp_manifest.check_source_proof(data, report.get('source_identity'))
        except (ValueError, struct.error, UnicodeDecodeError) as e:
            why = f'its {MANIFEST} is not one Radical reads ({e})'
        if why:
            return f'its source check: {why}'
    return None


def radical_manifest(radical):
    """Radical's reader of texture-pack manifests (its tools/texture-pack/manifest.py): source_proof and
    check_source_proof."""
    import importlib.util

    spec = importlib.util.spec_from_file_location('radical_texture_pack_manifest',
                                                  port.radical_root(radical) / 'tools' / 'texture-pack' / 'manifest.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def source_identity(tp_manifest, manifest_bytes, pngs):
    """report.json's source_identity: each source's size, SHA-256 and XXH3-128 recomputed from the game's own PNG bytes
    (pngs, read from its resources after the build identity check) and required to be the manifest's records, in the
    manifest's order (Radical's source_proof). The stager (scripts/vita/stage_data.py) refuses a pack without it.
    Exits if a record isn't its source's."""
    try:
        return tp_manifest.source_proof(manifest_bytes, [pngs[k] for k in sorted(pngs)])
    except ValueError as e:
        sys.exit(f'the manifest names a source by bytes that are not its: {e}')


def log(msg, t0=[time.time()]):  # noqa: B006
    print(f'[{time.time() - t0[0]:5.1f}s] {msg}', flush=True)


def pow2(n):
    p = 1
    while p < n:
        p *= 2
    return p


def decode(png):
    im = Image.open(io.BytesIO(png))
    im = im.convert('RGBA') if im.mode != 'RGBA' else im
    return np.asarray(im)


def png_rect(arr, f):
    """A frame's pixels in its pack: rows from the top (the frame table's y is from the bottom)."""
    H = arr.shape[0]
    top = H - f['y'] - f['h']
    return arr[top : top + f['h'], f['x'] : f['x'] + f['w']]


def scene_use(table, scenes_json):
    """Per image row: the scene indices that draw it."""
    n = len(scenes_json['scenes'])
    consts = table['constants']
    row_of = {}
    for im in table['images']:
        row_of.setdefault(im['id'], im['row'])  # AssetsEmbed.loadImage finds the first row with the id
    use, unknown = {}, []
    for name, v in scenes_json['images'].items():
        row = row_of.get(consts.get(name))
        if name not in consts or row is None:
            unknown.append(name)
            continue
        use[row] = frozenset(range(n)) if v == '*' else frozenset(v)
    return use, unknown


def group_key(scenes, row_name, n, global_frac):
    if scenes:
        if len(scenes) >= global_frac * n:
            return (0, ())
        return (1, tuple(sorted(scenes)))
    suf = row_name.rsplit('_', 1)[-1]
    if 'FONT' in row_name and suf in LANGS:
        return (2, ('lang:' + suf,))
    return (3, ('unreached',))


# ---- texels ------------------------------------------------------------------------------------------------


def quantize4(arr):
    """8-bit channels to 4 bits, rounded to nearest (as gxm::pack_rgba4444)."""
    return ((arr.astype(np.uint16) * 15 + 127) // 255).astype(np.uint8)


def page_values(arr, fmt):
    """A decoded pack (rows from the top) as the page holds its texels, rows from the bottom: what two rects must
    agree on to share a cell."""
    rows = arr[::-1]
    return np.ascontiguousarray(quantize4(rows) if fmt == 'rgba4444' else rows)


def encode_values(vals, fmt):
    """Page texels from page_values() rows (bottom first)."""
    if fmt == 'rgba8':
        return np.ascontiguousarray(vals).tobytes()
    q = vals.astype(np.uint16)
    return (q[..., 0] | (q[..., 1] << 4) | (q[..., 2] << 8) | (q[..., 3] << 12)).astype('<u2').tobytes()


def encode(canvas, fmt):
    """Page texels, rows bottom first. canvas: rows from the top, RGBA8."""
    return encode_values(page_values(canvas, fmt), fmt)


def decode_page(data, w, h, fmt):
    """encode() back to RGBA8 rows from the top (each nibble times 17, as the GPU reads 4-bit UNORM)."""
    if fmt == 'rgba8':
        return np.frombuffer(data, np.uint8).reshape(h, w, 4)[::-1]
    v = np.frombuffer(data, '<u2').reshape(h, w)[::-1]
    return (np.stack([v & 15, (v >> 4) & 15, (v >> 8) & 15, (v >> 12) & 15], axis=-1) * 17).astype(np.uint8)


# ---- placement ---------------------------------------------------------------------------------------------


def window(r, border, S):
    """The texels a rect and its border cover: source columns and rows (y from the bottom), unwrapped."""
    xs = np.arange(r['x'] - border, r['x'] + r['w'] + border)
    ys = np.arange(r['y'] - border, r['y'] + r['h'] + border)
    return xs, ys


class Page:
    def __init__(self, w, h, key):
        self.w, self.h = w, h
        self.keys = {key}
        self.vals = np.zeros((h, w, 4), np.uint8)  # page values, rows from the bottom
        self.claimed = np.zeros((h, w), bool)
        self.rects = []

    def fill(self):
        return self.claimed.sum() / (self.w * self.h)

    def place(self, r, src, border):
        """Puts rect r (its texels and border, at its place modulo the page) here if every cell it needs is free or
        holds the same value. False otherwise."""
        S = src.shape[0]
        if r['w'] > self.w or r['h'] > self.h:
            return False
        xs, ys = window(r, border, S)
        sx, sy = xs % S, ys % S  # past the pack's edge: its other side (Repeat)
        cx, cy = xs % self.w, ys % self.h
        vals = src[np.ix_(sy, sx)]
        # A window wider than the page wraps onto itself: its own texels must agree where they meet.
        if len(xs) > self.w or len(ys) > self.h:
            flat = (cy[:, None] * self.w + cx[None, :]).ravel()
            v = vals.reshape(-1, 4)
            order = np.argsort(flat, kind='stable')
            fs, vs = flat[order], v[order]
            same_cell = fs[1:] == fs[:-1]
            if np.any(same_cell & np.any(vs[1:] != vs[:-1], axis=1)):
                return False
        ix = np.ix_(cy, cx)
        held = self.claimed[ix]
        if held.any() and np.any(held & np.any(self.vals[ix] != vals, axis=-1)):
            return False
        self.vals[ix] = vals
        self.claimed[ix] = True
        self.rects.append(r)
        return True


def sizes_for(r, page, border, S):
    """The page sizes a new page for rect r may have, smallest first: power-of-two sides, at least --page, at most
    the pack's; just the rect first (its border may then wrap onto texels that agree), then with its border."""
    def axis(n):
        return sorted({min(S, max(page, pow2(n))), min(S, max(page, pow2(n + 2 * border)))})
    return sorted(((w, h) for w in axis(r['w']) for h in axis(r['h'])), key=lambda s: (s[0] * s[1], s))


def pack(rects, srcs, page, border, open_pages=8):
    """rects: dicts with k (the pack), x, y, w, h (y from the bottom), key. Sets r['page']. Returns the Pages.

    A rect tries the pages of its scene set first. Then, as the port lets frames of the next scene set fill the last
    page of the one before, it tries the last `open_pages` --page pages opened for scene sets (not language fonts or
    frames no scene reaches, which get pages of their own) that are under nine tenths full. Then a new page."""
    if open_pages < 0:
        raise ValueError(f'open_pages must be >= 0, got {open_pages}')
    pages = []
    by_key = collections.defaultdict(list)
    recent = []  # shareable --page pages, newest last
    for r in sorted(rects, key=lambda r: (r['key'], -r['h'], -r['w'], r['k'], r['x'], r['y'])):
        src = srcs[r['k']]
        S = src.shape[0]
        cands = list(by_key[r['key']])
        if r['key'][0] < 2 and open_pages > 0:
            cands += [pg for pg in reversed(recent[-open_pages:]) if pg not in cands and pg.fill() < 0.9]
        placed = None
        for pg in cands:
            if pg.place(r, src, border):
                placed = pg
                break
        if placed is None:
            for w, h in sizes_for(r, page, border, S):
                pg = Page(w, h, r['key'])
                if pg.place(r, src, border):
                    placed = pg
                    pages.append(pg)
                    if (w, h) == (page, page) and r['key'][0] < 2:
                        recent.append(pg)
                    break
            if placed is None:
                raise SystemExit('rect %s of pack %d fits no page' % ((r['x'], r['y'], r['w'], r['h']), r['k']))
        if placed not in by_key[r['key']]:
            placed.keys.add(r['key'])
            by_key[r['key']].append(placed)
    for i, pg in enumerate(pages):
        for r in pg.rects:
            r['page'] = i
    return pages


# ---- outputs ----------------------------------------------------------------------------------------------


def sha256(data):
    return hashlib.sha256(data).digest()


def xxh3_128_bytes(data):
    """XXH3-128 of data, as Radical's core/xxh3.h gives it (XXH128_canonical_t: the high half first, big-endian)."""
    if not getattr(xxh3_128_bytes, 'checked', False):
        for known, want in XXH3_KNOWN:
            got = xxhash.xxh3_128(known).hexdigest()
            if got != want:
                sys.exit(f'the xxhash package gives XXH3-128 {got} for {known!r}, not {want}: '
                         'python -m pip install -r tools/atlas-repack/requirements.txt')
        xxh3_128_bytes.checked = True
    return xxhash.xxh3_128(data).digest()


def page_name(i):
    """The page files formats 3 to 6 had: an earlier run's are deleted (PAGE_FILE)."""
    return 'p%03d.bin' % i


PAGE_FILE = re.compile(r'p[0-9]+\.bin')  # every name page_name() made, and only those

def write_if_changed(path, data):
    if path.exists() and path.read_bytes() == data:
        return
    part = path.with_name(path.name + '.part')
    part.write_bytes(data)
    os.replace(part, path)


def lz4_bound(n):
    """The most bytes an LZ4 block of n bytes takes (LZ4_COMPRESSBOUND; Radical refuses a page stored past it)."""
    return n + n // 255 + 16


def lz4_versions():
    """(the lz4 package's version, the LZ4 library's) as installed."""
    return lz4.__version__, lz4.library_version_string()


def encode_page(texels, codec):
    """The bytes a page's file holds: the texels, or one LZ4 block of them (LZ4-HC, LZ4_LEVEL; no size prefix)."""
    if codec == 'none':
        return texels
    block = lz4.block.compress(texels, mode='high_compression', compression=LZ4_LEVEL, store_size=False)
    assert 0 < len(block) <= lz4_bound(len(texels)), len(block)
    return block


def decode_stored(data, codec, size):
    """A page file's texels: exactly `size` bytes, or AssertionError (as Radical refuses the page)."""
    if codec == CODECS['none']:
        assert len(data) == size, (len(data), size)
        return data
    assert codec == CODECS['lz4'], codec
    texels = lz4.block.decompress(data, uncompressed_size=size)
    assert len(texels) == size, (len(texels), size)
    return texels


def layout(npages, groups, how='groups'):
    """The order the pages go into the container: group by group in the manifest's order, each group's pages in its
    order, a page with the first group it is in, then the pages of no group ('groups'); or the pages' order
    ('index')."""
    if how == 'index':
        return list(range(npages))
    order, placed = [], set()
    for group in groups:
        for p in group[1]:
            if p not in placed:
                placed.add(p)
                order.append(p)
    return order + [p for p in range(npages) if p not in placed]


def container_offsets(stored, order):
    """Each page's offset in the container, laid out in `order`."""
    offsets, at = [0] * len(stored), 0
    for p in order:
        offsets[p] = at
        at += len(stored[p])
    return offsets


def manifest(pages, page_bytes, pack_rects, pngs, sizes, fmt, border, passes, groups=(), stored=None, codec='none',
             order=None):
    """Radical's texture pack manifest, format 8 (runtime/render/texture_pack_manifest.h). pages: (w, h) per page;
    page_bytes: each page's texels; stored: each page's stored bytes (default: the texels), as `codec` stores them;
    pack_rects: per pack, its rects (dicts with x, y, w, h, page); sizes: per pack, (w, h); passes: (vs, ps, cg_vs,
    cg_ps, kind, mask, property): the DXBC's SHA-256 and the Cg digests of the programs Radical runs on GXM; groups:
    (name, pages) or (name, pages, flags): a draw group's pages strictly increasing, a named group's (GROUP_NAMED) in
    its read order, each once, and no two groups of one name; order: the pages' order in the one container,
    CONTAINER (default: theirs)."""
    stored = stored if stored is not None else page_bytes
    order = order if order is not None else list(range(len(pages)))
    assert sorted(order) == list(range(len(pages))), 'the layout names every page once'
    offsets = container_offsets(stored, order)
    total = sum(len(b) for b in stored)
    out = bytearray(MAGIC + struct.pack('<IIIIIII', VERSION, len(pngs), len(pages), len(passes), 0, len(groups),
                                        1 if pages else 0))
    if pages:
        name = CONTAINER.encode()
        out += struct.pack('<H', len(name)) + name + struct.pack('<Q', total)
    for p, (w, h) in enumerate(pages):
        data, file = page_bytes[p], stored[p]
        out += struct.pack('<HHBBHIIQ', w, h, TEXEL_FORMATS[fmt], CODECS[codec], 0, len(data), len(file), offsets[p])
        out += sha256(file)
    for vs, ps, cg_vs, cg_ps, kind, mask, prop in passes:
        name = prop.encode('ascii')
        out += vs + ps + cg_vs + cg_ps + struct.pack('<BBH', kind, mask, len(name)) + name
    for k in sorted(pngs):
        rects = sorted(pack_rects[k], key=lambda r: (r['x'], r['y'], r['w'], r['h']))
        w, h = sizes[k]
        out += struct.pack('<Q', len(pngs[k])) + sha256(pngs[k]) + xxh3_128_bytes(pngs[k])
        out += struct.pack('<HHB3xI', w, h, EDGE_REPEAT, len(rects))
        for r in rects:
            out += struct.pack('<HHHHHBx', r['x'], r['y'], r['w'], r['h'], r['page'], border)
    assert len({g[0] for g in groups}) == len(groups), 'two groups of one name'
    assert len(groups) <= MAX_GROUPS, ('more groups than Radical takes', len(groups))
    assert sum(len(g[1]) for g in groups) <= MAX_GROUP_ENTRIES, 'more group entries than Radical takes'
    for group in groups:
        name, members, flags = group[0], list(group[1]), group[2] if len(group) > 2 else 0
        assert GROUP_NAME.fullmatch(name) and members and flags in (0, GROUP_NAMED), (name, flags)
        assert (len(set(members)) == len(members) if flags else members == sorted(set(members))), (name, members[:5])
        out += struct.pack('<H', len(name)) + name.encode('ascii') + struct.pack('<II', flags, len(members))
        out += struct.pack('<%dH' % len(members), *members)
    return bytes(out)


GROUP_NAME = re.compile(r'[A-Za-z0-9_.:,+-]{1,64}')


def page_groups(pages):
    """The manifest's page groups, from the keys of the rects each page holds: one group per scene set ("set-N", in
    the order of the sets' keys), one of the frames at least --global-frac of the scenes draw ("shared"), and one per
    language's fonts ("lang-XX"). Frames no scene reaches are in no group. A page is in the group of every key it
    holds a rect of. Returns [(name, pages)] and, per scene-set name, its scene indices."""
    by_key = collections.defaultdict(set)
    for p, pg in enumerate(pages):
        for key in pg.keys:
            if key[0] != 3:
                by_key[key].add(p)
    groups, scenes_of = [], {}
    n = 0
    for key in sorted(by_key):
        if key[0] == 0:
            name = 'shared'
        elif key[0] == 1:
            name = 'set-%d' % n
            scenes_of[name] = list(key[1])
            n += 1
        else:
            name = 'lang-' + key[1][0].split(':', 1)[1]
        groups.append((name, sorted(by_key[key])))
    return groups, scenes_of


def named_groups(pages, scene_keys, size):
    """Format 8's named groups: for each key of the scene data that names a group (NAMED_KEYS), sorted, the pages of
    every scene with that key (scene_keys: per scene index, its keys), in read order: the pages fewer scenes draw first
    (the scene's own, which no earlier scene loaded), then the smaller (size(p): its bytes), then by index. Returns
    [(key, pages, GROUP_NAMED)]."""
    scenes_of_page = [set().union(*[r['scenes'] for r in pg.rects]) if pg.rects else set() for pg in pages]
    by_key = collections.defaultdict(set)
    for k, keys in enumerate(scene_keys):
        for key in keys:
            if key.startswith(NAMED_KEYS):
                by_key[key].add(k)
    out = []
    for key in sorted(by_key):
        scenes = by_key[key]
        members = [p for p, sc in enumerate(scenes_of_page) if sc & scenes]
        if members:
            out.append((key, sorted(members, key=lambda p: (len(scenes_of_page[p]), size(p), p)), GROUP_NAMED))
    return out


def read_manifest(data):
    """manifest() back: (pages, passes, sources, groups, containers). pages: (container, offset, w, h, format, bytes,
    sha256, codec, stored), bytes the texels' size and stored the stored bytes', which sha256 covers, at `offset` in
    containers[container]; containers: (name, size); passes: (vs, ps, cg_vs, cg_ps, kind, mask, property); sources:
    (size, sha256, xxh3, w, h, edge, rects) with rects (x, y, w, h, page, border); groups: (name, pages, flags)."""
    assert data[:8] == MAGIC, 'not a texture pack manifest'
    version, nsources, npages, npasses, flags, ngroups, ncontainers = struct.unpack_from('<IIIIIII', data, 8)
    assert version == VERSION and flags == 0
    pos = 36
    pages, passes, sources, groups, containers = [], [], [], [], []
    for _ in range(ncontainers):
        (n,) = struct.unpack_from('<H', data, pos)
        name = data[pos + 2 : pos + 2 + n].decode()
        (size,) = struct.unpack_from('<Q', data, pos + 2 + n)
        containers.append((name, size))
        pos += 10 + n
    for _ in range(npages):
        w, h, tf, codec, box, size, stored, offset = struct.unpack_from('<HHBBHIIQ', data, pos)
        pos += 24
        # Radical's checks (texture_pack_manifest.cpp): a known codec, uncompressed pages stored as their texels,
        # LZ4 pages within the bound, a range inside its container.
        assert codec in CODECS.values() and box < ncontainers, (codec, box)
        assert stored == size if codec == CODECS['none'] else 0 < stored <= lz4_bound(size), (size, stored)
        assert offset + stored <= containers[box][1], (offset, stored, containers[box])
        pages.append((box, offset, w, h, tf, size, data[pos : pos + 32], codec, stored))
        pos += 32
    for _ in range(npasses):
        vs, ps, cg_vs, cg_ps = (data[pos + 32 * i : pos + 32 * (i + 1)] for i in range(4))
        kind, mask, n = struct.unpack_from('<BBH', data, pos + 128)
        passes.append((vs, ps, cg_vs, cg_ps, kind, mask, data[pos + 132 : pos + 132 + n].decode('ascii')))
        pos += 132 + n
    for _ in range(nsources):
        (size,) = struct.unpack_from('<Q', data, pos)
        digest, xxh3 = data[pos + 8 : pos + 40], data[pos + 40 : pos + 56]
        w, h, edge, n = struct.unpack_from('<HHB3xI', data, pos + 56)
        pos += 68
        rects = [struct.unpack_from('<HHHHHBx', data, pos + 12 * i) for i in range(n)]
        pos += 12 * n
        sources.append((size, digest, xxh3, w, h, edge, rects))
    assert ngroups <= MAX_GROUPS, ('more groups than Radical takes', ngroups)
    entries = 0
    for _ in range(ngroups):
        (n,) = struct.unpack_from('<H', data, pos)
        name = data[pos + 2 : pos + 2 + n].decode('ascii')
        gflags, count = struct.unpack_from('<II', data, pos + 2 + n)
        pos += 10 + n
        # Before reading the indices, as Radical does: no more than 2^20 in all.
        entries += count
        assert entries <= MAX_GROUP_ENTRIES, ('more group entries than Radical takes', name, entries)
        members = list(struct.unpack_from('<%dH' % count, data, pos))
        # Radical's checks (texture_pack_manifest.cpp): a name it takes, known flags, 1 to the pack's pages; a draw
        # group's strictly increasing, a named group's each once; no two groups of one name.
        assert GROUP_NAME.fullmatch(name) and 0 < count <= npages and gflags in (0, GROUP_NAMED), (name, count, gflags)
        if gflags:
            assert len(set(members)) == count and max(members) < npages, (name, members[:5])
        else:
            assert all(a < b for a, b in zip(members, members[1:])) and members[-1] < npages, (name, members[:5])
        assert name not in {g[0] for g in groups}, ('two groups of one name', name)
        groups.append((name, members, gflags))
        pos += 2 * count
    assert pos == len(data), 'bytes after the last record'
    # Each container is exactly its pages (Radical refuses gaps and overlaps).
    for c, (_name, size) in enumerate(containers):
        spans = sorted((off, stored) for box, off, *_r, stored in pages if box == c)
        assert all(a[0] + a[1] <= b[0] for a, b in zip(spans, spans[1:])), 'pages overlap in a container'
        assert sum(st for _o, st in spans) == size, 'a container is not exactly its pages'
    return pages, passes, sources, groups, containers


def check(out, decoded, fmt, pngs=None):
    """Every rect of every pack, with its border, through the manifest and the written pages read as tori, against
    its pack read with Repeat: the same texels (rounded for RGBA 4444). With pngs, each source's size, SHA-256 and
    XXH3-128 in the manifest must be its PNG's (AssertionError otherwise)."""
    pages, _passes, packs, _groups, containers = read_manifest((out / MANIFEST).read_bytes())
    files = {name: (out / name).read_bytes() for name, _size in containers}
    for name, size in containers:
        assert len(files[name]) == size, (name, len(files[name]), size)
    if pngs is not None:
        assert len(packs) == len(pngs), (len(packs), len(pngs))
        for (size, digest, xxh3, *_rest), k in zip(packs, sorted(pngs)):
            assert (size, digest, xxh3) == (len(pngs[k]), sha256(pngs[k]), xxh3_128_bytes(pngs[k])), k
    arrs = []
    for box, offset, w, h, _tf, size, hsh, codec, stored in pages:
        name = containers[box][0]
        data = files[name][offset : offset + stored]
        assert len(data) == stored and sha256(data) == hsh, (name, offset)
        arrs.append(decode_page(decode_stored(data, codec, size), w, h, fmt)[::-1])  # rows from the bottom
    bad, count = [], 0
    for k, (_size, _hsh, _xxh3, sw, sh, edge, rects) in enumerate(packs):
        assert edge == EDGE_REPEAT
        src = decoded[k][::-1]
        if fmt == 'rgba4444':
            src = quantize4(src) * 17
        for x, y, w, h, p, border in rects:
            arr = arrs[p]
            ph, pw = arr.shape[:2]
            xs, ys = np.arange(x - border, x + w + border), np.arange(y - border, y + h + border)
            got = arr[np.ix_(ys % ph, xs % pw)]
            want = src[np.ix_(ys % sh, xs % sw)]
            count += 1
            if not np.array_equal(got, want):
                bad.append((k, x, y, w, h, p))
    return {'rects': count, 'mismatched': bad}


def overlaps(pack_rects):
    """Distinct rects of one pack that overlap without being the same rect (the engine then takes the smallest
    that holds a draw's footprint)."""
    n = 0
    for rects in pack_rects:
        rs = sorted((r['x'], r['y'], r['w'], r['h']) for r in rects)
        for i, (x, y, w, h) in enumerate(rs):
            for x2, y2, w2, h2 in rs[i + 1 :]:
                if x2 >= x + w:
                    break
                if x2 < x + w and x < x2 + w2 and y2 < y + h and y < y2 + h2:
                    n += 1
    return n


def write_pack(out, rects, decoded, pngs, fmt, page, border, passes, open_pages=8, codec='lz4', how='groups',
               scene_keys=None):
    """Packs `rects` (see pack()) and writes the pages (stored as `codec` says) into the container, laid out as
    layout(how) says, and the manifest to `out`. scene_keys (per scene index, its keys; each rect's 'scenes' are scene
    indices): the named groups (named_groups), after the draw groups. Returns the Pages and each page's stored size."""
    srcs = {k: page_values(arr, fmt) for k, arr in decoded.items()}
    pages = pack(rects, srcs, page, border, open_pages)
    page_bytes, stored = [], []
    for pg in pages:
        data = encode_values(pg.vals, fmt)
        page_bytes.append(data)
        stored.append(encode_page(data, codec))
    groups, _ = page_groups(pages)
    order = layout(len(pages), groups, how)
    if scene_keys is not None:
        # After the draw groups, so the layout (by the draw groups) is as it was.
        groups = groups + named_groups(pages, scene_keys, lambda p: len(page_bytes[p]))
    write_if_changed(out / CONTAINER, b''.join(stored[p] for p in order))
    # The page files formats 3 to 6 wrote: none is part of this pack.
    for f in out.glob('p*.bin'):
        if PAGE_FILE.fullmatch(f.name):
            f.unlink()
    pack_rects = collections.defaultdict(list)
    for r in rects:
        pack_rects[r['k']].append(r)
    sizes = {k: (arr.shape[1], arr.shape[0]) for k, arr in decoded.items()}
    data = manifest([(pg.w, pg.h) for pg in pages], page_bytes, pack_rects, pngs, sizes, fmt, border, passes, groups,
                    stored, codec, order)
    write_if_changed(out / MANIFEST, data)
    return pages, [len(b) for b in stored]


# ---- main -------------------------------------------------------------------------------------------------


def main():
    import frametable
    import packs as packs_mod
    import programs as programs_mod
    import t2d_provenance as provenance

    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--game', default=str(port.DEFAULT_GAME), help='T2D install (read only, after the build identity check)')
    ap.add_argument('--radical', help='Radical checkout, for radical.exe (default: tools/port.py)')
    ap.add_argument('--vita-port', help='t2d-no-fate-vita checkout, for scenes.json (default: tools/port.py)')
    ap.add_argument('--asm', help="the recover stage's Assembly-CSharp.dll, for the frame table (default: this repo's "
                    'work/recovered/rewind/assemblies, from python -I recovered/build.py recover); it must be the one '
                    'its provenance record lists for the checked build')
    ap.add_argument('--schemas', help="Radical's type-tree schemas, for radical.exe --probe programs (default: "
                    "Radical's work/typetrees)")
    ap.add_argument('--scenes', help="the port's scenes.json (default: read in place from t2d-no-fate-vita)")
    ap.add_argument('--format', choices=sorted(TEXEL_FORMATS), default='rgba4444')
    ap.add_argument('--codec', choices=sorted(CODECS), default='lz4',
                    help='how page files store their texels: LZ4-HC level %d blocks (default), or as they are' % LZ4_LEVEL)
    ap.add_argument('--out', help='output folder under work/ (default work/texture-pack/<format>, and '
                    'work/texture-pack/<format>-none with --codec none)')
    ap.add_argument('--layout', choices=('groups', 'index'), default='groups',
                    help="the pages' order in the container: group by group, as they are read ahead (default), or the "
                    "pages' own order")
    ap.add_argument('--page', type=int, default=256, help='the side of a page (a power of two); bigger frames get bigger pages')
    ap.add_argument('--border', type=int, default=1, help="texels of each rect's pack neighbours around it (0..16)")
    ap.add_argument('--open-pages', type=int, default=8, help='how many recent pages of other scene sets a rect may share')
    ap.add_argument('--global-frac', type=float, default=0.5, help='frames in at least this share of scenes share pages')
    ap.add_argument('--no-check', action='store_true')
    ap.add_argument('--reuse', action='store_true',
                    help='keep the pack in --out if it was built from these very inputs (see the top of this file)')
    a = ap.parse_args()
    if not 0 <= a.border <= 16 or a.page < 1 or a.page & (a.page - 1):
        sys.exit('--border is 0..16 and --page a power of two')
    if a.codec == 'lz4' and lz4_versions() != (LZ4_PACKAGE, LZ4_LIBRARY):
        sys.exit('the pages are written with the lz4 package %s (LZ4 %s), so a pack is reproducible; this is %s (LZ4 %s): '
                 'python -m pip install -r tools/atlas-repack/requirements.txt' % ((LZ4_PACKAGE, LZ4_LIBRARY) + lz4_versions()))

    # A Radical that reads the manifest format this tool writes (its tools/api.json, texture_pack), whose radical.exe
    # takes --cg-programs (vita_target 8: the programs probe loads recovered/cg for the Cg digests) and whose
    # build/radical.exe is current (this tool runs radical.exe for the programs probe).
    port._locate().radical(needs=('texture_pack', 'vita_target'), root=port.radical_root(a.radical))
    # Before anything reads the game: verify its binary and metadata match a known build.
    try:
        build = port.check_game(a.game, a.radical)
        asm_bytes, record = provenance.assembly_bytes(a.asm, build)
        passes = programs_mod.read(a.game, build, a.radical, a.schemas)
    except (port.Refused, provenance.Refused, programs_mod.Mismatch) as e:
        sys.exit(f'refusing to build the pack: {e}')
    log(f"{a.game} is {build}")
    log(f'frame table from the recover stage recorded in {record}')
    log('%d declared passes, the install\'s programs as pinned' % len(passes))
    default_out = WORK / 'texture-pack' / (a.format if a.codec == 'lz4' else a.format + '-' + a.codec)
    out = port.inside_work(a.out or default_out)
    out.mkdir(parents=True, exist_ok=True)
    vita = port.vita_port(a.vita_port)
    scenes_path = Path(a.scenes) if a.scenes else vita / 'tools/downgrade/atlas/scenes.json'
    scenes_bytes = scenes_path.read_bytes()
    pngs = packs_mod.load(a.game)
    options = {'format': a.format, 'codec': a.codec, 'page': a.page, 'border': a.border, 'open_pages': a.open_pages,
               'global_frac': a.global_frac, 'layout': a.layout}
    if a.codec == 'lz4':
        options['lz4'] = {'package': LZ4_PACKAGE, 'library': LZ4_LIBRARY, 'level': LZ4_LEVEL}
    inputs = inputs_record(build, pngs, asm_bytes, scenes_bytes, passes, options)
    if a.reuse:
        why = reusable(out, inputs, radical_manifest(a.radical))
        if why is None:
            log(f'reusing the pack in {out}: built from these inputs (packer {PACKER_VERSION}, {build}), manifest as '
                'recorded, read-back check passed')
            return
        log(f'building the pack in {out}: {why}')
    # A pack being rebuilt is no pack until it is whole: its report goes first, and comes back last.
    (out / 'report.json').unlink(missing_ok=True)

    table = frametable.read(asm_bytes, log=log)
    if table['problems']:
        sys.exit('frame table: %d problems, e.g. %s' % (len(table['problems']), table['problems'][:5]))
    log('frame table: %d rows, %d frames' % (table['rows'], sum(len(i['frames']) for i in table['images'])))
    decoded = {k: decode(v) for k, v in sorted(pngs.items())}
    for k, arr in decoded.items():
        if arr.shape[:2] != (table['pack_size'], table['pack_size']):
            sys.exit('pack %d is %s, not %d square' % (k, arr.shape, table['pack_size']))
    log('%d packs decoded' % len(decoded))
    scenes_json = json.loads(scenes_bytes.decode('utf-8'))
    n = len(scenes_json['scenes'])
    use, unknown = scene_use(table, scenes_json)
    if unknown:
        log('%s: %d images no row loads: %s' % (scenes_path.name, len(unknown), unknown[:5]))

    # One rect per distinct (pack, x, y, w, h), with the scenes and names of every row that draws it.
    by_rect = {}
    for im in table['images']:
        for f in im['frames']:
            if f['pack'] not in decoded:
                sys.exit('row %d: pack %d missing' % (im['row'], f['pack']))
            if f['w'] == 0 or f['h'] == 0:
                continue
            key = (f['pack'], f['x'], f['y'], f['w'], f['h'])
            r = by_rect.get(key)
            if r is None:
                r = by_rect[key] = {'k': f['pack'], 'x': f['x'], 'y': f['y'], 'w': f['w'], 'h': f['h'], 'scenes': set(),
                                    'names': set()}
            r['scenes'] |= use.get(im['row'], frozenset())
            r['names'].add(im['name'])
    rects = list(by_rect.values())
    for r in rects:
        r['key'] = min(group_key(r['scenes'], nm, n, a.global_frac) for nm in sorted(r['names']))
    pack_rects = [[r for r in rects if r['k'] == k] for k in sorted(decoded)]
    log('%d distinct pack rects; %d pairs of rects overlap in a pack' % (len(rects), overlaps(pack_rects)))

    scene_keys = [sc['keys'] for sc in scenes_json['scenes']]
    pages, stored = write_pack(out, rects, decoded, pngs, a.format, a.page, a.border, passes, a.open_pages, a.codec,
                               a.layout, scene_keys)
    log('%d pages in %s (laid out by %s), and %s, written to %s' % (len(pages), CONTAINER, a.layout, MANIFEST, out))
    identity = source_identity(radical_manifest(a.radical), (out / MANIFEST).read_bytes(), pngs)
    log('%d sources: size, SHA-256 and XXH3-128 recomputed from the game\'s PNGs, and the manifest\'s' % len(pngs))

    bpt = 2 if a.format == 'rgba4444' else 4

    def size(p, per=bpt):
        return pages[p].w * pages[p].h * per

    scene_pages = [sorted({p for p, pg in enumerate(pages) if any(k in r['scenes'] for r in pg.rects)}) for k in range(n)]
    per_scene = []
    for k, sc in enumerate(scenes_json['scenes']):
        ps = scene_pages[k]
        per_scene.append({
            'scene': sc['name'],
            'keys': sc['keys'],
            'pages': ps,
            'oversize': sum(1 for p in ps if (pages[p].w, pages[p].h) != (a.page, a.page)),
            'mb_4444': sum(size(p, 2) for p in ps) / MB,
        })
    groups = collections.Counter(min(pg.keys)[0] for pg in pages)
    page_group_list, scenes_of = page_groups(pages)
    scene_names = [sc['name'] for sc in scenes_json['scenes']]
    claimed = sum(int(pg.claimed.sum()) for pg in pages)
    report = {
        'build': build,
        'packer_version': PACKER_VERSION,
        'inputs': inputs,
        'manifest_sha256': sha256_hex((out / MANIFEST).read_bytes()),
        'source_identity': identity,
        'radical': {'path': str(port.radical_root(a.radical))},
        'format': a.format,
        'codec': a.codec,
        'layout': 'torus',
        'page': a.page,
        'border': a.border,
        'pages': len(pages),
        'page_sizes': [(pg.w, pg.h) for pg in pages],
        'oversize_pages': sum(1 for pg in pages if (pg.w, pg.h) != (a.page, a.page)),
        'pages_by_group': {'shared': groups[0], 'scene': groups[1], 'language': groups[2], 'unreached': groups[3]},
        'total_mb': sum(size(p) for p in range(len(pages))) / MB,
        'total_mb_4444': sum(size(p, 2) for p in range(len(pages))) / MB,
        'stored_mb': sum(stored) / MB,  # the container on disk
        'container': {'file': CONTAINER, 'bytes': sum(stored), 'layout': a.layout},
        'fill': sum(r['w'] * r['h'] for r in rects) / sum(pg.w * pg.h for pg in pages),
        'claimed': claimed / sum(pg.w * pg.h for pg in pages),
        'distinct_rects': len(rects),
        'declared_passes': len(passes),
        'per_scene': per_scene,
        'page_groups': [{'name': g, 'pages': ps, 'mb': sum(size(p) for p in ps) / MB,
                         'scenes': [scene_names[k] for k in scenes_of.get(g, [])]} for g, ps in page_group_list],
        'named_groups': [{'name': g, 'pages': ps, 'mb': sum(size(p) for p in ps) / MB}
                         for g, ps, _f in named_groups(pages, scene_keys, size)],
        'unknown_scene_images': unknown,
    }
    if not a.no_check:
        res = check(out, decoded, a.format, pngs)
        report['check'] = {'rects': res['rects'], 'mismatched': len(res['mismatched']),
                           'examples': [list(map(str, x)) for x in res['mismatched'][:10]]}
        log('check: %d rects compared with their borders, %d differ' % (res['rects'], len(res['mismatched'])))
    (out / 'report.json').write_text(json.dumps(report, indent=1), encoding='utf-8')
    with open(out / 'memory.md', 'w', newline='\n', encoding='utf-8') as fh:
        fh.write('| Scene | pages | oversize | MB (RGBA 4444) |\n|---|---|---|---|\n')
        fh.writelines('| %s | %d | %d | %.1f |\n' % (s['scene'], len(s['pages']), s['oversize'], s['mb_4444']) for s in per_scene)
    log('%d pages (%d oversize), %.0f MB in all as %s (%.0f MB as RGBA 4444), %.1f MB of files (%s); rects fill %.0f%%, '
        'cells claimed %.0f%%' % (len(pages), report['oversize_pages'], report['total_mb'], a.format, report['total_mb_4444'],
                                  report['stored_mb'], a.codec, 100 * report['fill'], 100 * report['claimed']))
    if not a.no_check and report['check']['mismatched']:
        sys.exit('the check failed; see %s' % (out / 'report.json'))


if __name__ == '__main__':
    main()
