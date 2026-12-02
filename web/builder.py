# Adapted from tools/atlas-repack/pack.py, t2d-no-fate-vita/tools/downgrade/livearea.py (MIT, (c) 2026 xob0t),
# and katana-zero-vita/web/builder.py (MIT, (c) 2026 xob0t).
"""Builds Terminator 2D: NO FATE's Vita texture pack, LiveArea art and self-contained radical-game.txt in the browser.

web/worker.js runs this under Pyodide next to the repo's own tools/ scripts (port.py, packs.py, pack.py, programs.py)
and Radical's tools/texture-pack/manifest.py, so the browser build makes the exact same format-8 RGBA 4444 LZ4 texture
pack as tools/atlas-repack/pack.py while keeping peak memory well within Pyodide's 32-bit WebAssembly address space.
"""

import collections
import gzip
import hashlib
import io
import json
import os
import sys
from pathlib import Path

import lz4.block
import numpy as np
from PIL import Image, ImageFilter

import manifest as tp_manifest
import pack as pack_mod
import packs as packs_mod
import port as port_mod
import programs as programs_mod

# Required data files inside Terminator 2D NO FATE_Data (relative POSIX paths, excluding il2cpp_data and Plugins).
REQUIRED_DATA_FILES = (
    'globalgamemanagers',
    'level0',
    'resources.assets',
    'resources.resource',
    'sharedassets0.assets',
    'Resources/unity default resources',
    'Resources/unity_builtin_extra',
)

# LiveArea source sprites from the game's TexturePack0..11.
LIVEAREA_SPRITES = (
    'IMAGE_HIGH_T800_ARRAY_3',       # icon0 bubble (T-800 endoskeleton rising out of fog)
    'IMAGE_TITLE_BACKGROUND_TOP',    # title screen upper half (398x112)
    'IMAGE_TITLE_BACKGROUND_BOTTOM', # title screen lower half (398x112)
    'IMAGE_TITLE_FIRE',              # title screen flames (frame 0, 398x96)
    'IMAGE_T2D_NO_FATE_LOGO',        # title logo (362x52)
)

BUBBLE_SQUARE = 96
BUBBLE_BACKGROUND = (18, 14, 22)
PALETTE_COLORS = 256
GATE_LOGO_WIDTH = 256
PIC_LOGO_WIDTH = 620
PIC_FADE = 200


class _Sized:
    """Lightweight length-only stand-in for uncompressed page bytes when calling pack.manifest()."""

    __slots__ = ('_n',)

    def __init__(self, n):
        self._n = n

    def __len__(self):
        return self._n


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _known_builds(game_pack_path):
    if game_pack_path and os.path.isfile(game_pack_path):
        with open(game_pack_path, encoding='utf-8') as fh:
            gp = json.load(fh)
        builds = {}
        for b in gp.get('game', {}).get('builds', ()):
            builds[(b['binary'].lower(), b['metadata'].lower())] = b['name']
        if builds:
            return builds
    return dict(port_mod.KNOWN_BUILDS)


def inspect(binary_path, metadata_path, game_pack_path=None):
    """Checks GameAssembly.dll and global-metadata.dat by SHA-256 against game-pack.json.

    Returns a dict for the web UI: {"ok": True, "build": name} or {"ok": False, "error": reason}.
    """
    if not os.path.isfile(binary_path):
        return {'ok': False, 'error': 'GameAssembly.dll was not found in the selected folder.'}
    if not os.path.isfile(metadata_path):
        return {
            'ok': False,
            'error': 'Terminator 2D NO FATE_Data/il2cpp_data/Metadata/global-metadata.dat was not found.',
        }
    try:
        bin_hash = _sha256_file(binary_path)
        meta_hash = _sha256_file(metadata_path)
    except OSError as exc:
        return {'ok': False, 'error': f'Could not read the game files: {exc}'}
    builds = _known_builds(game_pack_path)
    name = builds.get((bin_hash, meta_hash))
    if not name:
        expected = ', '.join(sorted(set(builds.values())))
        return {
            'ok': False,
            'error': (
                f'This copy of Terminator 2D: NO FATE is not a supported build ({expected}). '
                f'Got GameAssembly.dll {bin_hash[:12]}... and global-metadata.dat {meta_hash[:12]}....'
            ),
        }
    return {'ok': True, 'build': name, 'binary_sha256': bin_hash, 'metadata_sha256': meta_hash}


def _passes_for_build(build_name):
    pinned = programs_mod.PINNED.get(build_name)
    pinned_cg = programs_mod.PINNED_CG.get(build_name)
    if not pinned or not pinned_cg:
        raise ValueError(f'No pinned shader passes for {build_name!r}.')
    out = []
    for name, kind, mask, prop in programs_mod.DECLARED:
        vs, ps = pinned[name]
        cg_vs, cg_ps = pinned_cg[name]
        out.append((bytes.fromhex(vs), bytes.fromhex(ps), bytes.fromhex(cg_vs), bytes.fromhex(cg_ps), kind, mask, prop))
    return out


def _quantize4_u16_bottom_first(arr):
    """RGBA8 rows top-first -> RGBA 4444 packed little-endian uint16, rows bottom-first.

    Bijective with pack.page_values(arr, 'rgba4444'), at half the memory (2 bytes/texel vs 4).
    """
    rows = arr[::-1]
    r = ((rows[..., 0].astype(np.uint16) * 15 + 127) // 255)
    g = ((rows[..., 1].astype(np.uint16) * 15 + 127) // 255)
    b = ((rows[..., 2].astype(np.uint16) * 15 + 127) // 255)
    a = ((rows[..., 3].astype(np.uint16) * 15 + 127) // 255)
    return np.ascontiguousarray((r | (g << 4) | (b << 8) | (a << 12)).astype('<u2'))


class _LeanPage:
    """Memory-lean equivalent of pack.Page for RGBA 4444: stores packed uint16 texels and releases buffers on finalize."""

    __slots__ = ('w', 'h', 'keys', 'vals', 'claimed', 'rects', 'stored', 'raw_size')

    def __init__(self, w, h, key):
        self.w = w
        self.h = h
        self.keys = {key}
        self.vals = np.zeros((h, w), '<u2')
        self.claimed = np.zeros((h, w), bool)
        self.rects = []
        self.stored = None
        self.raw_size = w * h * 2

    def fill(self):
        return self.claimed.sum() / (self.w * self.h)

    def place(self, r, src_u16, border):
        S = src_u16.shape[0]
        if r['w'] > self.w or r['h'] > self.h:
            return False
        xs, ys = pack_mod.window(r, border, S)
        sx, sy = xs % S, ys % S
        cx, cy = xs % self.w, ys % self.h
        vals = src_u16[np.ix_(sy, sx)]
        if len(xs) > self.w or len(ys) > self.h:
            flat = (cy[:, None] * self.w + cx[None, :]).ravel()
            v = vals.ravel()
            order = np.argsort(flat, kind='stable')
            fs, vs = flat[order], v[order]
            same_cell = fs[1:] == fs[:-1]
            if np.any(same_cell & (vs[1:] != vs[:-1])):
                return False
        ix = np.ix_(cy, cx)
        held = self.claimed[ix]
        if held.any() and np.any(held & (self.vals[ix] != vals)):
            return False
        self.vals[ix] = vals
        self.claimed[ix] = True
        self.rects.append(r)
        return True

    def finalize(self, codec):
        if self.vals is None:
            return
        data = np.ascontiguousarray(self.vals).tobytes()
        self.stored = pack_mod.encode_page(data, codec)
        self.vals = None
        self.claimed = None


def pack_rgba4444_lean(rects, srcs, page=256, border=1, open_pages=8, codec='lz4', progress=None):
    """Exact-compatible RGBA 4444 torus packer with eager page finalization for low WASM32 memory use.

    Produces byte-for-byte identical pages, manifest, and LZ4 blocks to tools/atlas-repack/pack.py.
    """
    ordered = sorted(rects, key=lambda r: (r['key'], -r['h'], -r['w'], r['k'], r['x'], r['y']))
    total = len(ordered)
    pages = []
    by_key = collections.defaultdict(list)
    recent = []
    live = set()  # pages whose vals/claimed are still allocated
    cur_key = None

    def flush_dead(active_key):
        keep = set(by_key.get(active_key, ())) | set(recent[-open_pages:])
        for pg in list(live):
            if pg not in keep:
                pg.finalize(codec)
                live.remove(pg)

    step = max(1, total // 60)
    for idx, r in enumerate(ordered):
        rkey = r['key']
        if rkey != cur_key:
            if cur_key is not None:
                flush_dead(rkey)
            cur_key = rkey
        src = srcs[r['k']]
        S = src.shape[0]
        cands = list(by_key[rkey])
        if rkey[0] < 2:
            cands += [pg for pg in reversed(recent[-open_pages:]) if pg not in cands and pg.fill() < 0.9]
        placed = None
        for pg in cands:
            if pg.place(r, src, border):
                placed = pg
                break
        if placed is None:
            for w, h in pack_mod.sizes_for(r, page, border, S):
                pg = _LeanPage(w, h, rkey)
                if pg.place(r, src, border):
                    placed = pg
                    pages.append(pg)
                    live.add(pg)
                    if (w, h) == (page, page) and rkey[0] < 2:
                        recent.append(pg)
                        if len(recent) > open_pages:
                            evicted = recent[-open_pages - 1]
                            if evicted in live and evicted not in by_key[cur_key]:
                                evicted.finalize(codec)
                                live.remove(evicted)
                    break
            if placed is None:
                raise RuntimeError('rect %s of pack %d fits no page' % ((r['x'], r['y'], r['w'], r['h']), r['k']))
        if placed not in by_key[rkey]:
            placed.keys.add(rkey)
            by_key[rkey].append(placed)
        if progress is not None and (idx % step == 0 or idx == total - 1):
            progress(idx + 1, total, len(pages))

    for pg in list(live):
        pg.finalize(codec)
    live.clear()

    for i, pg in enumerate(pages):
        for r in pg.rects:
            r['page'] = i
    return pages


def _check_lean(out, manifest_bytes, srcs, pngs):
    """Full read-back verification against quantized uint16 srcs, decoding one page at a time."""
    pages, _passes, packs_list, _groups, containers = pack_mod.read_manifest(manifest_bytes)
    assert len(packs_list) == len(pngs), (len(packs_list), len(pngs))
    for (size, digest, xxh3, *_rest), k in zip(packs_list, sorted(pngs)):
        assert (size, digest, xxh3) == (len(pngs[k]), pack_mod.sha256(pngs[k]), pack_mod.xxh3_128_bytes(pngs[k])), k

    # Group rects by page index so each page's LZ4 block is decoded once and immediately discarded.
    rects_by_page = [[] for _ in range(len(pages))]
    for k, (_size, _hsh, _xxh3, sw, sh, edge, rects) in enumerate(packs_list):
        assert edge == pack_mod.EDGE_REPEAT
        for x, y, w, h, p, border in rects:
            rects_by_page[p].append((k, sw, sh, x, y, w, h, border))

    fhs = {name: open(out / name, 'rb') for name, _size in containers}
    checked = 0
    mismatched = 0
    try:
        for p, (box, offset, pw, ph, _tf, size, hsh, codec, stored) in enumerate(pages):
            name = containers[box][0]
            fh = fhs[name]
            fh.seek(offset)
            data = fh.read(stored)
            assert len(data) == stored and pack_mod.sha256(data) == hsh, (name, offset)
            texels = pack_mod.decode_stored(data, codec, size)
            arr = np.frombuffer(texels, '<u2').reshape(ph, pw)
            for k, sw, sh, x, y, w, h, border in rects_by_page[p]:
                xs = np.arange(x - border, x + w + border)
                ys = np.arange(y - border, y + h + border)
                got = arr[np.ix_(ys % ph, xs % pw)]
                want = srcs[k][np.ix_(ys % sh, xs % sw)]
                checked += 1
                if not np.array_equal(got, want):
                    mismatched += 1
    finally:
        for fh in fhs.values():
            fh.close()
    return checked, mismatched


# ---- LiveArea art (100% from the user's game sprites) ------------------------------------------------------


def _extract_sprite(pixels, row, frame_index=0):
    frame = row['frames'][frame_index]
    sprite = Image.new('RGBA', (row['sfw'], row['sfh']), (0, 0, 0, 0))
    top = row['sfh'] - frame['oy'] - frame['h']
    patch = Image.fromarray(np.ascontiguousarray(pack_mod.png_rect(pixels, frame)))
    sprite.paste(patch, (frame['ox'], top))
    return sprite


def _indexed(image):
    rgb = image.convert('RGB')
    return rgb.quantize(PALETTE_COLORS, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)


def _cover(image, size):
    tw, th = size
    iw, ih = image.size
    scale = max(tw / iw, th / ih)
    nw, nh = max(tw, round(iw * scale)), max(th, round(ih * scale))
    resized = image.resize((nw, nh), Image.LANCZOS)
    x0 = (nw - tw) // 2
    y0 = (nh - th) // 2
    return resized.crop((x0, y0, x0 + tw, y0 + th))


def _shadowed(logo, width, blur):
    bbox = logo.getbbox()
    if bbox:
        logo = logo.crop(bbox)
    h = max(1, round(logo.height * width / logo.width))
    # 2x nearest then LANCZOS preserves crisp pixel-art edges on the logo.
    logo = logo.resize((logo.width * 2, logo.height * 2), Image.NEAREST).resize((width, h), Image.LANCZOS)
    pad = blur * 3
    out = Image.new('RGBA', (logo.width + 2 * pad, logo.height + 2 * pad), (0, 0, 0, 0))
    shadow = Image.new('RGBA', logo.size, (0, 0, 0, 255))
    shadow.putalpha(logo.getchannel('A'))
    out.alpha_composite(shadow, (pad, pad))
    out = out.filter(ImageFilter.GaussianBlur(blur))
    out.putalpha(out.getchannel('A').point(lambda a: min(255, a * 3)))
    out.alpha_composite(logo, (pad, pad))
    return out


def _indexed_transparent(rgba):
    size = rgba.size
    rgb = Image.new('RGB', size, (0, 0, 0))
    rgb.paste(rgba, mask=rgba.getchannel('A'))
    image = rgb.quantize(PALETTE_COLORS - 1, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    clear = PALETTE_COLORS - 1
    palette = [*image.getpalette()[: 3 * clear], 0, 0, 0]
    alpha = rgba.getchannel('A').point(lambda a: 255 if a >= 128 else 0)
    image.paste(clear, mask=alpha.point(lambda a: 255 - a))
    image.putpalette(palette)
    image.info['transparency'] = clear
    return image


def _png_bytes(image):
    buf = io.BytesIO()
    if 'transparency' in image.info:
        image.save(buf, format='PNG', optimize=True, transparency=image.info['transparency'])
    else:
        image.save(buf, format='PNG', optimize=True)
    return buf.getvalue()


def _compose_title_scene(sprites):
    top = sprites.get('IMAGE_TITLE_BACKGROUND_TOP')
    bot = sprites.get('IMAGE_TITLE_BACKGROUND_BOTTOM')
    fire = sprites.get('IMAGE_TITLE_FIRE')
    if top is None or bot is None:
        return None
    w = max(top.width, bot.width)
    h = top.height + bot.height
    scene = Image.new('RGBA', (w, h), (*BUBBLE_BACKGROUND, 255))
    scene.alpha_composite(top, (0, 0))
    scene.alpha_composite(bot, (0, top.height))
    if fire is not None:
        scene.alpha_composite(fire, (0, h - fire.height))
    # 3x nearest preserves crisp pixel art before downscaling to Vita LiveArea dimensions.
    return scene.resize((w * 3, h * 3), Image.NEAREST)


def make_livearea_art(sprites, log=print):
    """Generates Vita LiveArea PNG bytes (icon0.png, bg0.png, startup.png, pic0.png) from extracted game sprites."""
    # icon0.png: 128x128 T-800 endoskeleton bubble (same crop as t2d-no-fate-vita/tools/downgrade/livearea.py)
    t800 = sprites.get('IMAGE_HIGH_T800_ARRAY_3')
    if t800 is not None:
        arr = np.asarray(t800)
        cols = np.nonzero(arr[:, :, 3].any(axis=0))[0]
        if cols.size:
            centre = int((cols.min() + cols.max()) // 2)
            half = BUBBLE_SQUARE // 2
            square = t800.crop((centre - half, 0, centre + half, BUBBLE_SQUARE))
            square = square.resize((BUBBLE_SQUARE * 2,) * 2, Image.NEAREST).resize((128, 128), Image.LANCZOS)
            bubble = Image.new('RGBA', (128, 128), (*BUBBLE_BACKGROUND, 255))
            bubble.alpha_composite(square)
            icon0 = _indexed(bubble)
        else:
            icon0 = _indexed(Image.new('RGB', (128, 128), BUBBLE_BACKGROUND))
    else:
        icon0 = _indexed(Image.new('RGB', (128, 128), BUBBLE_BACKGROUND))

    # bg0.png: 840x500 LiveArea background
    scene = _compose_title_scene(sprites)
    if scene is not None:
        bg_rgba = _cover(scene, (840, 500)).convert('RGBA')
        vignette = Image.new('RGBA', (840, 180), (8, 4, 10, 255))
        vignette.putalpha(Image.linear_gradient('L').resize((840, 180)).point(lambda v: int(v * 0.65)))
        bg_rgba.alpha_composite(vignette, (0, 500 - 180))
        bg0 = _indexed(bg_rgba)
    else:
        bg0 = _indexed(Image.new('RGB', (840, 500), BUBBLE_BACKGROUND))

    # startup.png: 280x158 transparent LiveArea gate logo
    logo = sprites.get('IMAGE_T2D_NO_FATE_LOGO')
    if logo is not None:
        mark = _shadowed(logo, GATE_LOGO_WIDTH, 3)
        gate_rgba = Image.new('RGBA', (280, 158), (0, 0, 0, 0))
        gate_rgba.alpha_composite(mark, ((280 - mark.width) // 2, (158 - mark.height) // 2))
        startup = _indexed_transparent(gate_rgba)
    else:
        startup = _indexed_transparent(Image.new('RGBA', (280, 158), (220, 40, 40, 255)))

    # pic0.png: 960x544 launch splash
    if scene is not None:
        pic_rgba = _cover(scene, (960, 544)).convert('RGBA')
        band = Image.new('RGBA', (960, PIC_FADE), (8, 4, 10, 255))
        band.putalpha(Image.linear_gradient('L').resize((960, PIC_FADE)).point(lambda v: int(v * 0.82)))
        pic_rgba.alpha_composite(band, (0, 544 - PIC_FADE))
        if logo is not None:
            mark = _shadowed(logo, PIC_LOGO_WIDTH, 5)
            pic_rgba.alpha_composite(mark, ((960 - mark.width) // 2, 544 - mark.height - 22))
        pic0 = _indexed(pic_rgba)
    else:
        pic0 = _indexed(Image.new('RGB', (960, 544), BUBBLE_BACKGROUND))

    out = {
        'icon0.png': _png_bytes(icon0),
        'bg0.png': _png_bytes(bg0),
        'startup.png': _png_bytes(startup),
        'pic0.png': _png_bytes(pic0),
    }
    log('LiveArea art: ' + ', '.join(f'{k} ({len(v) // 1024} KiB)' for k, v in out.items()))
    return out


def make_radical_game_txt(game_pack_path=None):
    """Generates self-contained app0: radical-game.txt from game-pack.json's vita section."""
    title_id = 'TNFR00001'
    title = 'T2D: NO FATE (Radical)'
    platform = 'WindowsPlayer'
    if game_pack_path and os.path.isfile(game_pack_path):
        with open(game_pack_path, encoding='utf-8') as fh:
            vita = json.load(fh).get('vita', {})
        title_id = vita.get('title_id', title_id)
        title = vita.get('title', title)
        platform = vita.get('platform', platform)
    lines = [
        '# Self-contained VPK configuration (built by the T2D browser builder).',
        f'title_id {title_id}',
        f'title {title}',
        'data app0:/data',
        'schemas app0:/typetrees',
        f'platform {platform}',
        'texture_pack app0:/texture-pack-f8/manifest.bin',
        '',
    ]
    return '\n'.join(lines).encode('utf-8')


def _load_frametable(base_dir):
    gz = Path(base_dir) / 'frametable.json.gz'
    if gz.is_file():
        with gzip.open(gz, 'rb') as fh:
            return json.loads(fh.read().decode('utf-8'))
    plain = Path(base_dir) / 'frametable.json'
    if plain.is_file():
        return json.loads(plain.read_text(encoding='utf-8'))
    raise FileNotFoundError(f'Missing frametable.json.gz in {base_dir}')


def _load_pngs_from_resources(resources_assets_path):
    pngs = {}
    for name, blob in packs_mod.text_assets(resources_assets_path).items():
        m = packs_mod.NAME.match(name)
        if m and blob.startswith(packs_mod.PNG):
            pngs[int(m.group(1))] = blob
    if not pngs or sorted(pngs) != list(range(len(pngs))):
        raise ValueError(f'resources.assets: found texture packs {sorted(pngs)}, expected 0..n-1')
    return pngs


def build(resources_assets_path, base_dir, out_dir, build_name, game_pack_path=None,
          log=print, progress=lambda value, label: None, page=256, border=1, open_pages=8,
          global_frac=0.5, codec='lz4', how='groups'):
    """Builds texture-pack-f8 (manifest.bin + pages.bin), LiveArea PNGs, and radical-game.txt into `out_dir`.

    Returns a dict of summary stats and file paths written inside `out_dir`.
    """
    if log is print:
        stdout = sys.stdout
        log = lambda line: print(line, file=stdout, flush=True)

    if codec == 'lz4' and pack_mod.lz4_versions() != (pack_mod.LZ4_PACKAGE, pack_mod.LZ4_LIBRARY):
        raise RuntimeError(
            'LZ4 version mismatch: need %s (LZ4 %s), got %s (LZ4 %s)'
            % ((pack_mod.LZ4_PACKAGE, pack_mod.LZ4_LIBRARY) + pack_mod.lz4_versions())
        )

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    progress(0.02, 'Loading pack metadata')
    table = _load_frametable(base_dir)
    scenes_path = Path(base_dir) / 'scenes.json'
    scenes_json = json.loads(scenes_path.read_text(encoding='utf-8'))
    passes = _passes_for_build(build_name)
    log(f'Build: {build_name}; {table["rows"]} image rows, {len(scenes_json["scenes"])} scenes, {len(passes)} shader passes')

    progress(0.05, 'Extracting texture atlases')
    pngs = _load_pngs_from_resources(resources_assets_path)
    log(f'Extracted {len(pngs)} texture packs ({sum(len(v) for v in pngs.values()) / pack_mod.MB:.1f} MiB PNG)')

    # Index which LiveArea sprites live in which texture pack so we extract them during the single decode pass.
    livearea_by_pack = collections.defaultdict(list)
    by_name = {im['name']: im for im in table['images']}
    for sname in LIVEAREA_SPRITES:
        row = by_name.get(sname)
        if row and row['frames']:
            livearea_by_pack[row['frames'][0]['pack']].append((sname, row))

    srcs = {}
    sizes = {}
    sprites = {}
    pack_keys = sorted(pngs)
    for idx, k in enumerate(pack_keys):
        progress(0.08 + 0.14 * (idx / len(pack_keys)), f'Decoding atlas {idx + 1}/{len(pack_keys)}')
        arr = pack_mod.decode(pngs[k])
        if arr.shape[:2] != (table['pack_size'], table['pack_size']):
            raise ValueError(f'TexturePack{k} is {arr.shape}, expected {table["pack_size"]} square')
        sizes[k] = (arr.shape[1], arr.shape[0])
        for sname, row in livearea_by_pack.get(k, ()):
            sprites[sname] = _extract_sprite(arr, row, 0)
        srcs[k] = _quantize4_u16_bottom_first(arr)
        del arr
    log(f'Decoded and quantized {len(srcs)} atlases to RGBA 4444')

    n_scenes = len(scenes_json['scenes'])
    use, unknown = pack_mod.scene_use(table, scenes_json)
    if unknown:
        log(f'scenes.json: {len(unknown)} unused entries skipped')

    by_rect = {}
    for im in table['images']:
        for f in im['frames']:
            if f['pack'] not in srcs:
                raise ValueError(f'row {im["row"]}: TexturePack{f["pack"]} missing')
            if f['w'] == 0 or f['h'] == 0:
                continue
            rkey = (f['pack'], f['x'], f['y'], f['w'], f['h'])
            r = by_rect.get(rkey)
            if r is None:
                r = by_rect[rkey] = {
                    'k': f['pack'], 'x': f['x'], 'y': f['y'], 'w': f['w'], 'h': f['h'],
                    'scenes': set(), 'names': set(),
                }
            r['scenes'] |= use.get(im['row'], frozenset())
            r['names'].add(im['name'])
    rects = list(by_rect.values())
    for r in rects:
        r['key'] = min(pack_mod.group_key(r['scenes'], nm, n_scenes, global_frac) for nm in sorted(r['names']))
    log(f'{len(rects)} distinct frame rects; repacking into RGBA 4444 torus pages (LZ4-HC)...')

    def on_pack(done, total_rects, npages):
        frac = 0.22 + 0.56 * (done / total_rects)
        progress(frac, f'Repacking textures ({npages} pages)')

    pages = pack_rgba4444_lean(rects, srcs, page=page, border=border, open_pages=open_pages, codec=codec, progress=on_pack)

    progress(0.80, 'Writing texture pack container')
    stored = [pg.stored for pg in pages]
    sized = [_Sized(pg.raw_size) for pg in pages]
    groups, _ = pack_mod.page_groups(pages)
    order = pack_mod.layout(len(pages), groups, how)
    scene_keys = [sc['keys'] for sc in scenes_json['scenes']]
    groups = groups + pack_mod.named_groups(pages, scene_keys, lambda p: pages[p].raw_size)

    container_bytes = b''.join(stored[p] for p in order)
    container_path = out / pack_mod.CONTAINER
    container_path.write_bytes(container_bytes)
    del container_bytes

    pack_rects = collections.defaultdict(list)
    for r in rects:
        pack_rects[r['k']].append(r)

    manifest_bytes = pack_mod.manifest(
        [(pg.w, pg.h) for pg in pages],
        sized,
        pack_rects,
        pngs,
        sizes,
        'rgba4444',
        border,
        passes,
        groups,
        stored,
        codec,
        order,
    )
    manifest_path = out / pack_mod.MANIFEST
    manifest_path.write_bytes(manifest_bytes)
    log(f'{len(pages)} pages -> {pack_mod.CONTAINER} ({sum(len(b) for b in stored) / pack_mod.MB:.1f} MiB) + '
        f'{pack_mod.MANIFEST} ({len(manifest_bytes) / pack_mod.MB:.2f} MiB)')

    progress(0.85, 'Verifying texture pack')
    tp_manifest.source_proof(manifest_bytes, [pngs[k] for k in pack_keys])
    bad = tp_manifest.verify_pack(out, manifest_bytes, lz4.block.decompress)
    if bad:
        raise RuntimeError(f'Texture pack verification failed on {len(bad)} pages (first: {bad[0]})')
    checked, mismatched = _check_lean(out, manifest_bytes, srcs, pngs)
    if mismatched:
        raise RuntimeError(f'Read-back verification found {mismatched} mismatched rects out of {checked}')
    log(f'Verified: {len(pages)} pages (SHA-256 + LZ4) and {checked} frame rects match bit-for-bit')

    # Free large source buffers before LiveArea generation.
    srcs.clear()
    pngs.clear()

    progress(0.94, 'Drawing LiveArea art')
    art = make_livearea_art(sprites, log=log)
    for name, data in art.items():
        (out / name).write_bytes(data)

    cfg_bytes = make_radical_game_txt(game_pack_path)
    (out / 'radical-game.txt').write_bytes(cfg_bytes)

    progress(1.0, 'Ready to save VPK')
    return {
        'pages': len(pages),
        'rects': checked,
        'manifest_sha256': pack_mod.sha256_hex(manifest_bytes),
        'pages_bytes': container_path.stat().st_size,
        'manifest_bytes': len(manifest_bytes),
    }
