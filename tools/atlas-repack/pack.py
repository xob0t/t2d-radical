# ruff: noqa: N806, UP031
"""Repacks Terminator 2D: NO FATE's twelve 4096x4096 texture packs into small pages, and writes the texture pack
Radical's texture substitution reads (Radical's runtime/render/texture_pack.h and docs/texture-pack.md).

The scheme, the packer and the check are the T2D Vita port's (t2d-no-fate-vita, tools/downgrade/atlas/repack.py
at 5a6af17, MIT, (c) 2026 xob0t; docs/textures.md there). What changed for Radical:
  - The output is Radical's texture pack: raw pages in the layout the device uploads as they are, and a manifest
    that names each pack by the SHA-256 and size of its PNG bytes and maps every frame rect of every pack to its
    place in a page. The game's code is not changed: Radical recognises a pack when the game decodes it
    (ImageConversion.LoadImage) and moves each equivalent draw from that pack to its page.
  - Pages are RGBA 4444 in GXM's U4U4U4U4_ABGR layout (R in bits 0-3, A in 12-15), or RGBA8 (--format rgba8,
    exact, for render checks). Rows run bottom first, as Radical keeps Texture2D rows.
  - The game's files are read only after the ownership check (tools/port.py: Radical's radical.exe
    --check-steam-api on steam_api64.dll, and the known build's hashes).

Every frame gets one place in one page for the whole game. Frames are grouped by the set of scenes that use them
(the port's scenes.json, read in place from t2d-no-fate-vita), so a scene draws from few pages. Pages are
1024x1024; a frame too big for one gets a power-of-two texture of its own, shared with big frames of the same scene
set. Each rect has `--pad` transparent texels on every side. Pages wrap with Repeat: two of the four meshes the
game bakes per frame sample at uv - 1, and every page side divides 4096, so they read the same texels.

After writing, every frame is read back through the manifest and the written pages and compared with its pack
(rounded to 4 bits per channel for RGBA 4444) byte for byte, with its transparent border; a difference stops the
run.

Outputs, in --out (default work/texture-pack/<format>, under this repo):
  manifest.bin   the texture pack's manifest (Radical's format 1, runtime/render/texture_pack_manifest.h)
  pNNN.bin       pages, raw texels
  report.json, memory.md   pages and bytes per scene

Radical reads it with: radical.exe --game <T2D> --texture-pack <out>/manifest.bin [--texture-budget <MiB>]

Usage: python -I -B tools/atlas-repack/pack.py [--game <T2D folder>] [--radical <Radical checkout>]
           [--vita-port <t2d-no-fate-vita>] [--asm <Rewind>/Assembly-CSharp.dll] [--format rgba4444|rgba8] [--out <dir>]
"""

import argparse
import collections
import hashlib
import io
import json
import os
import struct
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import frametable  # noqa: E402
import packs as packs_mod  # noqa: E402
import port  # noqa: E402

WORK = port.WORK

MB = 1024 * 1024
LANGS = ('CNS', 'CNT', 'JP', 'KR')
MAGIC, VERSION = b'RDTXPACK', 1
TEXEL_FORMATS = {'rgba4444': 1, 'rgba8': 2}
MANIFEST = 'manifest.bin'
MAX_TEXTURE = 4096


def log(msg, t0=[time.time()]):  # noqa: B006
    print(f'[{time.time() - t0[0]:5.1f}s] {msg}', flush=True)


# ---- packing (the port's) ---------------------------------------------------------------------------------


def pow2(n):
    p = 1
    while p < n:
        p *= 2
    return p


class Skyline:
    """Bottom-left skyline packer (the port's, from its tools/assess/atlas-usage/memory_model.py)."""

    def __init__(self, w, h):
        self.w, self.h = w, h
        self.sky = [(0, 0, w)]
        self.used = 0
        self.top = 0

    def find(self, rw, rh):
        best = None
        for i, (x, y, _w) in enumerate(self.sky):
            if x + rw > self.w:
                break
            top, need, j = y, rw, i
            while need > 0:
                _sx, sy, sw = self.sky[j]
                top = max(top, sy)
                need -= sw
                j += 1
            if top + rh > self.h:
                continue
            if best is None or (top + rh, x) < (best[0], best[1]):
                best = (top + rh, x, top)
        return best

    def place(self, rw, rh):
        b = self.find(rw, rh)
        if b is None:
            return None
        _, x, top = b
        new = []
        for sx, sy, sw in self.sky:
            ex = sx + sw
            if ex <= x or sx >= x + rw:
                new.append((sx, sy, sw))
                continue
            if sx < x:
                new.append((sx, sy, x - sx))
            if ex > x + rw:
                new.append((x + rw, sy, ex - x - rw))
        new.append((x, top + rh, rw))
        new.sort()
        merged = []
        for s in new:
            if merged and merged[-1][1] == s[1] and merged[-1][0] + merged[-1][2] == s[0]:
                merged[-1] = (merged[-1][0], s[1], merged[-1][2] + s[2])
            else:
                merged.append(s)
        self.sky = merged
        self.used += rw * rh
        self.top = max(self.top, top + rh)
        return x, top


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


def pack(items, page, pad):
    """items: dicts with w, h, key. Sets item['page'], item['px'], item['py'] (coordinates from the top).
    Returns the pages: dicts with w, h, items."""
    pages = []
    small = [it for it in items if it['w'] + 2 * pad <= page and it['h'] + 2 * pad <= page]
    big = [it for it in items if not (it['w'] + 2 * pad <= page and it['h'] + 2 * pad <= page)]

    cur = None
    for it in sorted(small, key=lambda it: (it['key'], -it['h'], -it['w'], it['ident'])):
        rw, rh = it['w'] + pad, it['h'] + pad
        # A new page when frames no scene reaches start (language fonts, then the rest: they get pages of their
        # own), or when the scene set changes and the page is nine tenths full.
        if cur is not None and (
            (cur['key'][0] != it['key'][0] and it['key'][0] >= 2)
            or (cur['key'] != it['key'] and cur['sky'].used > 0.9 * (page - pad) ** 2)
        ):
            cur = None
        pos = cur['sky'].place(rw, rh) if cur is not None else None
        if pos is None:
            cur = {'sky': Skyline(page - pad, page - pad), 'w': page, 'h': page, 'items': [], 'key': it['key']}
            pages.append(cur)
            pos = cur['sky'].place(rw, rh)
            assert pos is not None
        cur['key'] = it['key']
        it['page'], it['px'], it['py'] = len(pages) - 1, pos[0] + pad, pos[1] + pad
        cur['items'].append(it)
    # Oversize frames: textures of their own, power-of-two sized, shared by frames of the same key that fit.
    by_key = collections.OrderedDict()
    for it in sorted(big, key=lambda it: (it['key'], -it['w'], -it['h'], it['ident'])):
        by_key.setdefault(it['key'], []).append(it)
    for key, group in by_key.items():
        open_pages = []
        for it in group:
            rw, rh = it['w'] + pad, it['h'] + pad
            placed = None
            for pg in open_pages:
                pos = pg['sky'].place(rw, rh)
                if pos is not None:
                    placed = (pg, pos)
                    break
            if placed is None:
                if it['w'] + 2 * pad > MAX_TEXTURE or it['h'] + 2 * pad > MAX_TEXTURE:
                    raise SystemExit('frame %dx%d does not fit a %d texture with its padding' % (it['w'], it['h'], MAX_TEXTURE))
                W = min(MAX_TEXTURE, pow2(it['w'] + 2 * pad))
                pg = {'sky': Skyline(W - pad, MAX_TEXTURE - pad), 'w': W, 'h': None, 'items': [], 'key': key}
                pages.append(pg)
                open_pages.append(pg)
                placed = (pg, pg['sky'].place(rw, rh))
            pg, pos = placed
            it['page'], it['px'], it['py'] = pages.index(pg), pos[0] + pad, pos[1] + pad
            pg['items'].append(it)
        for pg in open_pages:
            pg['h'] = pow2(pg['sky'].top + pad)
    return pages


# ---- outputs ----------------------------------------------------------------------------------------------


def sha256(data):
    return hashlib.sha256(data).digest()


def quantize4(arr):
    """8-bit channels to 4 bits, rounded to nearest (as gxm::pack_rgba4444)."""
    return ((arr.astype(np.uint16) * 15 + 127) // 255).astype(np.uint8)


def encode(canvas, fmt):
    """Page texels, rows bottom first. canvas: rows from the top, RGBA8."""
    rows = canvas[::-1]
    if fmt == 'rgba8':
        return np.ascontiguousarray(rows).tobytes()
    q = quantize4(rows).astype(np.uint16)
    return (q[..., 0] | (q[..., 1] << 4) | (q[..., 2] << 8) | (q[..., 3] << 12)).astype('<u2').tobytes()


def decode_page(data, w, h, fmt):
    """encode() back to RGBA8 rows from the top (each nibble times 17, as the GPU reads 4-bit UNORM)."""
    if fmt == 'rgba8':
        return np.frombuffer(data, np.uint8).reshape(h, w, 4)[::-1]
    v = np.frombuffer(data, '<u2').reshape(h, w)[::-1]
    return (np.stack([v & 15, (v >> 4) & 15, (v >> 8) & 15, (v >> 12) & 15], axis=-1) * 17).astype(np.uint8)


def page_name(i):
    return 'p%03d.bin' % i


def write_if_changed(path, data):
    if path.exists() and path.read_bytes() == data:
        return
    part = path.with_name(path.name + '.part')
    part.write_bytes(data)
    os.replace(part, path)


def manifest(pages, page_bytes, pack_rects, pngs, decoded, fmt):
    """Radical's texture pack manifest, format 1 (runtime/render/texture_pack_manifest.h)."""
    out = bytearray(MAGIC + struct.pack('<IIII', VERSION, len(pngs), len(pages), 0))
    for p, pg in enumerate(pages):
        data = page_bytes[p]
        name = page_name(p).encode()
        out += struct.pack('<H', len(name)) + name
        out += struct.pack('<HHB3xI', pg['w'], pg['h'], TEXEL_FORMATS[fmt], len(data)) + sha256(data)
    for k in sorted(pngs):
        rects = pack_rects[k]
        h, w = decoded[k].shape[:2]
        out += struct.pack('<Q', len(pngs[k])) + sha256(pngs[k]) + struct.pack('<HHI', w, h, len(rects))
        for (x, y, rw, rh), it in sorted(rects.items()):
            pg = pages[it['page']]
            out += struct.pack('<HHHHHHH', x, y, rw, rh, it['page'], it['px'], pg['h'] - it['py'] - rh)
    return bytes(out)


def read_manifest(data):
    """manifest() back: (pages, sources). pages: (name, w, h, format, bytes, sha256); sources: (size, sha256, w, h,
    rects) with rects (x, y, w, h, page, px, py)."""
    assert data[:8] == MAGIC, 'not a texture pack manifest'
    version, nsources, npages, flags = struct.unpack_from('<IIII', data, 8)
    assert version == VERSION and flags == 0
    pos = 24
    pages = []
    for _ in range(npages):
        (n,) = struct.unpack_from('<H', data, pos)
        name = data[pos + 2 : pos + 2 + n].decode()
        pos += 2 + n
        w, h, tf, size = struct.unpack_from('<HHB3xI', data, pos)
        pos += 12
        pages.append((name, w, h, tf, size, data[pos : pos + 32]))
        pos += 32
    sources = []
    for _ in range(nsources):
        (size,) = struct.unpack_from('<Q', data, pos)
        digest = data[pos + 8 : pos + 40]
        w, h, n = struct.unpack_from('<HHI', data, pos + 40)
        pos += 48
        rects = [struct.unpack_from('<HHHHHHH', data, pos + 14 * i) for i in range(n)]
        pos += 14 * n
        sources.append((size, digest, w, h, rects))
    assert pos == len(data), 'bytes after the last record'
    return pages, sources


def check(out, decoded, pad, fmt):
    """Every rect of every pack through the manifest and the written pages, against its pack: the same texels
    (rounded for RGBA 4444), and `pad` transparent texels around it unless another rect is there."""
    pages, packs = read_manifest((out / MANIFEST).read_bytes())
    arrs = []
    for name, w, h, _tf, size, hsh in pages:
        data = (out / name).read_bytes()
        assert len(data) == size and sha256(data) == hsh, name
        arrs.append(decode_page(data, w, h, fmt))
    bad, border_bad, rects_on = [], [], collections.defaultdict(set)
    count = 0
    for k, (_size, _hsh, _pw, _ph, rects) in enumerate(packs):
        for x, y, w, h, p, px, py in rects:
            arr = arrs[p]
            H = arr.shape[0]
            top = H - py - h
            got = arr[top : top + h, px : px + w]
            want = png_rect(decoded[k], {'x': x, 'y': y, 'w': w, 'h': h})
            if fmt == 'rgba4444':
                want = quantize4(want) * 17
            count += 1
            if got.shape != want.shape or not np.array_equal(got, want):
                bad.append((k, x, y, w, h))
            rects_on[p].add((px, top, w, h))
    for p, rects in rects_on.items():
        arr = arrs[p]
        H, W = arr.shape[:2]
        cover = np.zeros((H, W), bool)
        for x, top, w, h in rects:
            cover[top : top + h, x : x + w] = True
        for x, top, w, h in rects:
            y0, y1, x0, x1 = top - pad, top + h + pad, x - pad, x + w + pad
            if y0 < 0 or x0 < 0 or y1 > H or x1 > W:
                border_bad.append((p, x, top, 'too close to the page edge'))
                continue
            if np.any(arr[y0:y1, x0:x1][~cover[y0:y1, x0:x1]] != 0):
                border_bad.append((p, x, top, 'border not transparent'))
            if cover[y0:y1, x0:x1].sum() != w * h:
                border_bad.append((p, x, top, 'another rect within the padding'))
    return {'rects': count, 'mismatched': bad, 'border_problems': border_bad}


def overlaps(pack_rects):
    """Distinct rects of one pack that overlap without being the same rect (the engine then takes the smallest
    that holds a draw's UVs)."""
    n = 0
    for rects in pack_rects:
        rs = sorted(rects)
        for i, (x, y, w, h) in enumerate(rs):
            for x2, y2, w2, h2 in rs[i + 1 :]:
                if x2 >= x + w:
                    break
                if x2 < x + w and x < x2 + w2 and y2 < y + h and y < y2 + h2:
                    n += 1
    return n


# ---- main -------------------------------------------------------------------------------------------------


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--game', default=str(port.STEAM_GAME), help='T2D install (read only, after the ownership check)')
    ap.add_argument('--radical', help='Radical checkout, for radical.exe --check-steam-api (default: tools/port.py)')
    ap.add_argument('--vita-port', help='t2d-no-fate-vita checkout, for scenes.json (default: tools/port.py)')
    ap.add_argument(
        '--asm',
        help="Rewind's Assembly-CSharp.dll, for the frame table (default: t2d-no-fate-vita's work/recover/assemblies; "
        "Radical's tools/recovered/build.py recover stage writes the same to work/recovered/rewind/assemblies)",
    )
    ap.add_argument('--scenes', help="the port's scenes.json (default: read in place from t2d-no-fate-vita)")
    ap.add_argument('--format', choices=sorted(TEXEL_FORMATS), default='rgba4444')
    ap.add_argument('--out', help='output folder under work/ (default work/texture-pack/<format>)')
    ap.add_argument('--page', type=int, default=1024)
    ap.add_argument('--pad', type=int, default=2)
    ap.add_argument('--global-frac', type=float, default=0.5, help='frames in at least this share of scenes share pages')
    ap.add_argument('--no-check', action='store_true')
    a = ap.parse_args()

    # Before anything reads the game: Valve's steam_api64.dll and the build the frame table was read for.
    try:
        build = port.check_game(a.game, a.radical)
    except port.Refused as e:
        sys.exit(f'refusing to read the game: {e}')
    log(f"{a.game} is {build}, with Valve's steam_api64.dll (checked by {port.radical_exe(a.radical)})")
    out = port.inside_work(a.out or WORK / 'texture-pack' / a.format)
    out.mkdir(parents=True, exist_ok=True)
    vita = port.vita_port(a.vita_port)
    scenes_path = Path(a.scenes) if a.scenes else vita / 'tools/downgrade/atlas/scenes.json'
    a.asm = a.asm or str(vita / 'work' / 'recover' / 'assemblies' / 'Assembly-CSharp.dll')
    if not Path(a.asm).is_file():
        sys.exit(f"no {a.asm}: pass --asm (Rewind's Assembly-CSharp.dll)")

    table = frametable.read(a.asm, log=log)
    if table['problems']:
        sys.exit('frame table: %d problems, e.g. %s' % (len(table['problems']), table['problems'][:5]))
    log('frame table: %d rows, %d frames' % (table['rows'], sum(len(i['frames']) for i in table['images'])))
    pngs = packs_mod.load(a.game)
    decoded = {k: decode(v) for k, v in sorted(pngs.items())}
    for k, arr in decoded.items():
        if arr.shape[:2] != (table['pack_size'], table['pack_size']):
            sys.exit('pack %d is %s, not %d square' % (k, arr.shape, table['pack_size']))
    log('%d packs decoded' % len(decoded))
    scenes_json = json.loads(scenes_path.read_text(encoding='utf-8'))
    n = len(scenes_json['scenes'])
    use, unknown = scene_use(table, scenes_json)
    if unknown:
        log('%s: %d images no row loads: %s' % (scenes_path.name, len(unknown), unknown[:5]))

    # One item per distinct (size, pixels); every distinct pack rect points at one.
    items, by_hash, pack_rects = [], {}, [dict() for _ in range(len(pngs))]
    for im in table['images']:
        for f in im['frames']:
            if f['pack'] not in decoded:
                sys.exit('row %d: pack %d missing' % (im['row'], f['pack']))
            if f['w'] == 0 or f['h'] == 0:
                continue
            px = png_rect(decoded[f['pack']], f)
            hsh = hashlib.sha1(struct.pack('<HH', f['w'], f['h']) + px.tobytes()).digest()
            it = by_hash.get(hsh)
            if it is None:
                it = {'w': f['w'], 'h': f['h'], 'scenes': set(), 'names': set(), 'ident': (f['pack'], f['x'], f['y']),
                      'src': f}
                by_hash[hsh] = it
                items.append(it)
            it['scenes'] |= use.get(im['row'], frozenset())
            it['names'].add(im['name'])
            pack_rects[f['pack']][(f['x'], f['y'], f['w'], f['h'])] = it
    for it in items:
        it['key'] = min(group_key(it['scenes'], nm, n, a.global_frac) for nm in sorted(it['names']))
    log('%d distinct frames, %d distinct pack rects; %d pairs of rects overlap in a pack'
        % (len(items), sum(len(r) for r in pack_rects), overlaps(pack_rects)))

    pages = pack(items, a.page, a.pad)
    log('%d pages' % len(pages))
    page_bytes = []
    for p, pg in enumerate(pages):
        canvas = np.zeros((pg['h'], pg['w'], 4), np.uint8)
        for it in pg['items']:
            canvas[it['py'] : it['py'] + it['h'], it['px'] : it['px'] + it['w']] = png_rect(decoded[it['src']['pack']], it['src'])
        data = encode(canvas, a.format)
        page_bytes.append(data)
        write_if_changed(out / page_name(p), data)
    for f in out.glob('p*.bin'):
        if f.name[1:4].isdigit() and int(f.name[1:4]) >= len(pages):
            f.unlink()
    write_if_changed(out / MANIFEST, manifest(pages, page_bytes, pack_rects, pngs, decoded, a.format))
    log('pages and %s written to %s' % (MANIFEST, out))

    bpt = 2 if a.format == 'rgba4444' else 4

    def size(p, per=bpt):
        return pages[p]['w'] * pages[p]['h'] * per

    scene_pages = [sorted({p for p, pg in enumerate(pages) if any(k in it['scenes'] for it in pg['items'])}) for k in range(n)]
    per_scene = []
    for k, sc in enumerate(scenes_json['scenes']):
        ps = scene_pages[k]
        per_scene.append({
            'scene': sc['name'],
            'keys': sc['keys'],
            'pages': ps,
            'oversize': sum(1 for p in ps if (pages[p]['w'], pages[p]['h']) != (a.page, a.page)),
            'mb_4444': sum(size(p, 2) for p in ps) / MB,
        })
    groups = collections.Counter(pg['key'][0] for pg in pages)
    report = {
        'build': build,
        'format': a.format,
        'page': a.page,
        'pad': a.pad,
        'pages': len(pages),
        'page_sizes': [(pg['w'], pg['h']) for pg in pages],
        'oversize_pages': sum(1 for pg in pages if (pg['w'], pg['h']) != (a.page, a.page)),
        'pages_by_group': {'shared': groups[0], 'scene': groups[1], 'language': groups[2], 'unreached': groups[3]},
        'total_mb': sum(size(p) for p in range(len(pages))) / MB,
        'total_mb_4444': sum(size(p, 2) for p in range(len(pages))) / MB,
        'fill': sum(it['w'] * it['h'] for it in items) / sum(pg['w'] * pg['h'] for pg in pages),
        'distinct_frames': len(items),
        'per_scene': per_scene,
        'unknown_scene_images': unknown,
    }
    if not a.no_check:
        res = check(out, decoded, a.pad, a.format)
        report['check'] = {
            'rects': res['rects'],
            'mismatched': len(res['mismatched']),
            'border_problems': len(res['border_problems']),
            'examples': [list(map(str, x)) for x in (res['mismatched'] + res['border_problems'])[:10]],
        }
        log('check: %d rects compared, %d differ, %d border problems'
            % (res['rects'], len(res['mismatched']), len(res['border_problems'])))
    (out / 'report.json').write_text(json.dumps(report, indent=1), encoding='utf-8')
    with open(out / 'memory.md', 'w', newline='\n', encoding='utf-8') as fh:
        fh.write('| Scene | pages | oversize | MB (RGBA 4444) |\n|---|---|---|---|\n')
        fh.writelines('| %s | %d | %d | %.1f |\n' % (s['scene'], len(s['pages']), s['oversize'], s['mb_4444']) for s in per_scene)
    log('%d pages (%d oversize), %.0f MB in all as %s (%.0f MB as RGBA 4444), fill %.0f%%'
        % (len(pages), report['oversize_pages'], report['total_mb'], a.format, report['total_mb_4444'], 100 * report['fill']))
    if not a.no_check and (report['check']['mismatched'] or report['check']['border_problems']):
        sys.exit('the check failed; see %s' % (out / 'report.json'))


if __name__ == '__main__':
    main()
