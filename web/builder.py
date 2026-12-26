# Adapted from tools/atlas-repack/pack.py, t2d-no-fate-vita/tools/downgrade/livearea.py (MIT, (c) 2026 xob0t),
# and katana-zero-vita/web/builder.py (MIT, (c) 2026 xob0t).
"""Builds Terminator 2D: NO FATE's Vita texture pack, LiveArea art, and 33-trophy TRP in the browser.

web/worker.js runs this under Pyodide next to tools/port.py, tools/t2d_livearea.py, tools/t2d_trophies.py,
tools/atlas-repack/{packs,pack}.py, and Radical's tools/texture-pack/manifest.py +
tools/web-builder/{livearea,trp}.py. It imports no CLI-only packages (no dnfile).
"""

import collections
import gzip
import hashlib
import json
import os
import re
import sys
import types
from pathlib import Path

import lz4.block
import numpy as np

import manifest as tp_manifest
import pack as pack_mod
import packs as packs_mod
import port as port_mod
import t2d_livearea
import t2d_trophies

LIVEAREA_SPRITES = t2d_livearea.LIVEAREA_SPRITES
make_livearea_art = t2d_livearea.make_livearea_art
HEX64_RE = re.compile(r'^[0-9a-f]{64}$')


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


def scan_data(data_dir):
    """Scans the user's game data folder for UnityEvent persistent calls and native engine classes.

    Returns {"persistent_calls": bytes, "engine_classes": bytes, "targets": int, "classes": int}.
    Lazy-imports Radical's pure-Python persistent_calls and engine_classes modules.
    """
    import tempfile
    import engine_classes as engine_classes_mod
    import persistent_calls as persistent_calls_mod

    data = Path(data_dir)
    if not data.is_dir():
        raise FileNotFoundError(f'Missing game data folder: {data}')
    targets, _unresolved = persistent_calls_mod.scan(data)
    names, _unreadable = engine_classes_mod.scan(data)
    with tempfile.TemporaryDirectory() as td:
        pc_path = Path(td) / 'persistent-calls.tsv'
        ec_path = Path(td) / 'engine-classes.txt'
        persistent_calls_mod.write_tsv(targets, pc_path)
        engine_classes_mod.write_list(names, ec_path)
        return {
            'persistent_calls': pc_path.read_bytes(),
            'engine_classes': ec_path.read_bytes(),
            'targets': len(targets),
            'classes': len(names),
        }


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


def _load_passes(base_dir, build_name, expected_radical_sources=None):
    """Loads verified shader pass declarations exported by stage_web.py (from programs.read())."""
    path = Path(base_dir) / 'passes.json'
    if not path.is_file():
        raise FileNotFoundError(f'Missing verified shader declarations {path} (re-run scripts/vita/stage_web.py)')
    doc = json.loads(path.read_text(encoding='utf-8'))
    if doc.get('build') != build_name:
        raise ValueError(f'passes.json was probed for {doc.get("build")!r}, not {build_name!r}')
    if expected_radical_sources is not None:
        got_sources = doc.get('radical_sources')
        if not isinstance(got_sources, str) or not HEX64_RE.fullmatch(got_sources):
            raise ValueError('passes.json is missing a valid radical_sources digest')
        if got_sources != expected_radical_sources:
            raise ValueError(
                f'passes.json radical_sources {got_sources[:12]}... does not match base-manifest '
                f'{expected_radical_sources[:12]}...; reload the page and try again'
            )
    items = doc.get('passes')
    if not isinstance(items, list) or not items:
        raise ValueError('passes.json contains no shader pass declarations')
    out = []
    for idx, p in enumerate(items):
        digests = []
        for field in ('vs', 'ps', 'cg_vs', 'cg_ps'):
            val = p.get(field)
            if not isinstance(val, str) or not HEX64_RE.fullmatch(val):
                raise ValueError(f'passes.json entry {idx}: invalid {field} digest')
            digests.append(bytes.fromhex(val))
        kind = int(p['kind'])
        mask = int(p['mask'])
        prop = str(p.get('property', ''))
        out.append((*digests, kind, mask, prop))
    return out


def _quantize4_u16_bottom_first(arr):
    """RGBA8 rows top-first -> RGBA 4444 packed little-endian uint16, rows bottom-first.

    Bijective with pack.page_values(arr, 'rgba4444'), at half the memory (2 bytes/texel vs 4).
    """
    rows = arr[::-1]
    r = (rows[..., 0].astype(np.uint16) * 15 + 127) // 255
    g = (rows[..., 1].astype(np.uint16) * 15 + 127) // 255
    b = (rows[..., 2].astype(np.uint16) * 15 + 127) // 255
    a = (rows[..., 3].astype(np.uint16) * 15 + 127) // 255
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
    if open_pages < 0:
        raise ValueError(f'open_pages must be >= 0, got {open_pages}')
    ordered = sorted(rects, key=lambda r: (r['key'], -r['h'], -r['w'], r['k'], r['x'], r['y']))
    total = len(ordered)
    pages = []
    by_key = collections.defaultdict(list)
    recent = []
    live = set()
    cur_key = None

    def flush_dead(active_key):
        keep = set(by_key.get(active_key, ()))
        if open_pages > 0:
            keep |= set(recent[-open_pages:])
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
        if rkey[0] < 2 and open_pages > 0:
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
                    if open_pages > 0 and (w, h) == (page, page) and rkey[0] < 2:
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


def _load_frametable(base_dir):
    gz = Path(base_dir) / 'frametable.json.gz'
    if gz.is_file():
        with gzip.open(gz, 'rb') as fh:
            return json.loads(fh.read().decode('utf-8'))
    plain = Path(base_dir) / 'frametable.json'
    if plain.is_file():
        return json.loads(plain.read_text(encoding='utf-8'))
    raise FileNotFoundError(f'Missing frametable.json.gz in {base_dir}')


def _load_resources_assets(resources_assets_path):
    """Reads `resources.assets` once, splitting TexturePack PNGs and localized `text_*` assets."""
    all_assets = packs_mod.text_assets(resources_assets_path)
    pngs = {}
    lang_assets = {}
    for name, blob in all_assets.items():
        m = packs_mod.NAME.match(name)
        if m and blob.startswith(packs_mod.PNG):
            pngs[int(m.group(1))] = blob
        elif name.startswith('text_'):
            lang_assets[name] = blob
    if not pngs or sorted(pngs) != list(range(len(pngs))):
        raise ValueError(f'resources.assets: found texture packs {sorted(pngs)}, expected 0..n-1')
    return pngs, lang_assets


def _install_pyodide_stubs():
    """Installs lightweight empty stubs for UnityPy's optional native extensions when absent (Pyodide)."""
    installed = []
    if sys.platform != 'emscripten':
        # On desktop Python, only stub missing optional native extensions.
        for name in ('etcpak', 'texture2ddecoder', 'astc_encoder', 'fmod_toolkit'):
            if name in sys.modules:
                continue
            try:
                __import__(name)
            except ImportError:
                sys.modules[name] = types.ModuleType(name)
                installed.append(name)
        return installed
    for name in ('etcpak', 'texture2ddecoder', 'astc_encoder', 'fmod_toolkit'):
        if name not in sys.modules:
            sys.modules[name] = types.ModuleType(name)
            installed.append(name)
    return installed


def make_cg_jobs(data_dir, base_dir, out_dir, log=print):
    """Generates Radical's `cg-jobs.bin` (RCGJ v1) client-side from the player's Unity data and open-source Cg."""
    _install_pyodide_stubs()
    import cg_jobs as rad_cg_jobs

    base = Path(base_dir)
    builtin_path = base / 'builtin-cg.json'
    cg_manifest = base / 'cg' / 'cg-programs.txt'
    if not builtin_path.is_file():
        raise FileNotFoundError(f'Missing {builtin_path}')
    if not cg_manifest.is_file():
        raise FileNotFoundError(f'Missing {cg_manifest}')
    builtin_cg = rad_cg_jobs.load_builtin_cg(builtin_path)
    jobs = rad_cg_jobs.generate_cg_jobs_from_data_dir(
        Path(data_dir),
        cg_manifest=cg_manifest,
        builtin_cg=builtin_cg,
    )
    if not jobs:
        raise RuntimeError(f'No shader compile jobs produced from {data_dir}')
    blob = rad_cg_jobs.encode_cg_jobs(jobs)
    out_path = Path(out_dir) / 'cg-jobs.bin'
    out_path.write_bytes(blob)
    log(f'Prepared first-launch shader jobs: {len(jobs)} jobs ({len(blob) / 1024:.1f} KiB)')
    return {'jobs': len(jobs), 'bytes': len(blob)}


def build(resources_assets_path, base_dir, out_dir, build_name,
          log=print, progress=lambda value, label: None, page=256, border=1, open_pages=8,
          global_frac=0.5, codec='lz4', how='groups', expected_radical_sources=None, data_dir=None):
    """Builds texture-pack-f8 (manifest.bin + pages.bin), LiveArea PNGs, TROPHY.TRP, and cg-jobs.bin into `out_dir`."""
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
    passes = _load_passes(base_dir, build_name, expected_radical_sources=expected_radical_sources)
    log(f'Build: {build_name}; {table["rows"]} image rows, {len(scenes_json["scenes"])} scenes, {len(passes)} verified shader passes')

    progress(0.05, 'Extracting texture atlases')
    pngs, lang_assets = _load_resources_assets(resources_assets_path)
    log(f'Extracted {len(pngs)} texture packs ({sum(len(v) for v in pngs.values()) / pack_mod.MB:.1f} MiB PNG) and {len(lang_assets)} language tables')

    # Resolve LiveArea sprites and all 32 trophy icons (by constants[IMAGE_TROPHY_ARRAY_i] -> by_row[row])
    # so every atlas is decoded only once in Pyodide.
    livearea_by_pack = collections.defaultdict(list)
    for sname, row in t2d_livearea.resolve_sprite_rows(table).items():
        livearea_by_pack[row['frames'][0]['pack']].append((sname, row))

    trophy_by_pack = collections.defaultdict(list)
    for idx, row in t2d_trophies.resolve_trophy_rows(table).items():
        trophy_by_pack[row['frames'][0]['pack']].append((idx, row))

    srcs = {}
    sizes = {}
    sprites = {}
    trophy_icons = {}
    pack_keys = sorted(pngs)
    for idx, k in enumerate(pack_keys):
        progress(0.08 + 0.14 * (idx / len(pack_keys)), f'Decoding atlas {idx + 1}/{len(pack_keys)}')
        arr = pack_mod.decode(pngs[k])
        if arr.shape[:2] != (table['pack_size'], table['pack_size']):
            raise ValueError(f'TexturePack{k} is {arr.shape}, expected {table["pack_size"]} square')
        sizes[k] = (arr.shape[1], arr.shape[0])
        for sname, row in livearea_by_pack.get(k, ()):
            sprites[sname] = t2d_livearea.extract_sprite(arr, row, 0)
        for t_idx, row in trophy_by_pack.get(k, ()):
            trophy_icons[t_idx] = t2d_livearea.extract_sprite(arr, row, 0)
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

    srcs.clear()
    pngs.clear()

    progress(0.92, 'Drawing LiveArea art')
    store_art = {}
    store_dir = Path(base_dir) / 'store'
    if store_dir.is_dir():
        for sname in t2d_livearea.STORE_SOURCES:
            spath = store_dir / sname
            if spath.is_file():
                store_art[sname] = spath.read_bytes()
    art = t2d_livearea.make_livearea_art(sprites, store_art=store_art or None, log=log)
    for name, data in art.items():
        (out / name).write_bytes(data)

    progress(0.95, 'Packing PS Vita trophies')
    trp_bytes = t2d_trophies.build_trophy_pack(sprites, trophy_icons, lang_assets, log=log)
    (out / 'TROPHY.TRP').write_bytes(trp_bytes)

    cg_stats = None
    if data_dir is not None:
        progress(0.98, 'Preparing first-launch shader jobs')
        cg_stats = make_cg_jobs(data_dir, base_dir, out, log=log)

    progress(1.0, 'Ready to save VPK')
    result = {
        'pages': len(pages),
        'rects': checked,
        'manifest_sha256': pack_mod.sha256_hex(manifest_bytes),
        'pages_bytes': container_path.stat().st_size,
        'manifest_bytes': len(manifest_bytes),
        'trophy_bytes': len(trp_bytes),
    }
    if cg_stats is not None:
        result['cg_jobs'] = cg_stats['jobs']
        result['cg_jobs_bytes'] = cg_stats['bytes']
    return result
