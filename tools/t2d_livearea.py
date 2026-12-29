# Adapted from t2d-no-fate-vita/tools/downgrade/livearea.py and crow-country-vita/tools/downgrade/livearea.py
# (MIT, (c) 2026 xob0t).
"""Shared Pyodide + CLI PS Vita LiveArea art generator for Terminator 2D: NO FATE.

Composes the 128x128 PS Vita bubble (`icon0.png`) from T2D's own in-game T-800 sprite (`IMAGE_HIGH_T800_ARRAY_3`
in `resources.assets`), composes `bg0.png`, `startup.png`, and `pic0.png` from T2D's SHA-256-pinned Steam store
art recipe in `recovered/livearea.json` (with embedded defaults for Pyodide browser builds and an in-game title
fallback when Pyodide runs offline), and validates every output against Radical's `livearea.validate_livearea()`
(8-bit indexed PNGs, exact Vita dimensions, no tRNS on opaque images, valid a1 template.xml).

    python -I tools/t2d_livearea.py [--game <T2D folder>] [--out work/livearea]
                                    [--store-dir work/livearea-store] [--force]
                                    [--pack-vpk <vpk>] [--out-vpk <vpk>]

Must remain Pyodide-safe: stdlib + NumPy + Pillow + Radical's `livearea` + `packs` only at top level (CLI-only
deps such as `frametable`/`dnfile` are imported lazily inside CLI entry points).
"""

import argparse
import collections
import hashlib
import http.client
import io
import json
import os
import re
import secrets
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

try:
    import livearea
except ImportError:  # pragma: no cover - CLI standalone invocation locates Radical via scripts/locate.py
    livearea = None

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_CONFIG = REPO / 'recovered' / 'livearea.json'
DEFAULT_STORE_DIR = REPO / 'work' / 'livearea-store'
DEFAULT_OUT_DIR = REPO / 'work' / 'livearea'

HEX64_RE = re.compile(r'^[0-9a-f]{64}$')
SAFE_NAME_RE = re.compile(r'^[A-Za-z0-9_][A-Za-z0-9_.-]*$')

_DEFAULT_CONFIG_DATA = {
    'steam_app_id': 1718460,
    'sources': {
        'hero_2x.jpg': (
            'library_hero_2x.jpg',
            'def5b14a979629a74fe29711a2c792ca488fde2ff25c109ff4b065b98fb88891',
        ),
        'logo_2x.png': (
            'logo_2x.png',
            '5ec22a38c0dfe2269d4a09899b1bf7deac27375803b207ffd7e934000075234d',
        ),
    },
    'crops': {
        'hero_centre': 1940,
        'gate_logo_width': 256,
        'pic_logo_width': 620,
        'pic_fade': 200,
    },
}


def _load_radical_livearea():
    """Returns Radical's `tools/web-builder/livearea.py`, locating Radical via scripts/locate.py if needed."""
    global livearea
    if livearea is not None:
        return livearea
    try:
        import livearea as livearea_mod
        livearea = livearea_mod
        return livearea_mod
    except ImportError:
        scripts_dir = str(REPO / 'scripts')
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import locate  # noqa: E402
        locate.radical_tools('web-builder', exe=False, needs=('web_builder',))
        import livearea as livearea_mod  # noqa: E402
        livearea = livearea_mod
        return livearea_mod


def _is_safe_name(name):
    return isinstance(name, str) and bool(SAFE_NAME_RE.fullmatch(name)) and not name.endswith('.')


def load_config(path=DEFAULT_CONFIG):
    """Loads and validates `recovered/livearea.json`."""
    cfg_path = Path(path)
    doc = json.loads(cfg_path.read_text(encoding='utf-8'))
    if not isinstance(doc, dict):
        raise ValueError(f'{cfg_path}: expected JSON object')

    app_id = doc.get('steam_app_id')
    if isinstance(app_id, bool) or not isinstance(app_id, int) or app_id <= 0:
        raise ValueError(f'{cfg_path}: steam_app_id must be a positive integer')

    sources = doc.get('sources')
    if not isinstance(sources, dict) or not sources:
        raise ValueError(f'{cfg_path}: sources must be a non-empty object')
    clean_sources = {}
    for local_name, entry in sources.items():
        if not _is_safe_name(local_name):
            raise ValueError(f'{cfg_path}: unsafe source filename {local_name!r}')
        if not isinstance(entry, list) or len(entry) != 2:
            raise ValueError(f'{cfg_path}: source {local_name!r} must be [remote_filename, sha256]')
        remote_name, sha = entry
        if not _is_safe_name(remote_name):
            raise ValueError(f'{cfg_path}: unsafe remote filename {remote_name!r} for {local_name!r}')
        if not isinstance(sha, str) or not HEX64_RE.fullmatch(sha):
            raise ValueError(f'{cfg_path}: invalid sha256 {sha!r} for {local_name!r}')
        clean_sources[local_name] = (remote_name, sha)

    required_sources = ('hero_2x.jpg', 'logo_2x.png')
    missing_sources = [k for k in required_sources if k not in clean_sources]
    if missing_sources:
        raise ValueError(f'{cfg_path}: sources missing required entries: {", ".join(missing_sources)}')

    crops = doc.get('crops')
    if not isinstance(crops, dict):
        raise ValueError(f'{cfg_path}: crops must be an object')

    clean_crops = {}
    for key in ('hero_centre', 'gate_logo_width', 'pic_logo_width', 'pic_fade'):
        val = crops.get(key)
        if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
            raise ValueError(f'{cfg_path}: crops.{key} must be a positive integer')
        clean_crops[key] = val

    return {
        'steam_app_id': app_id,
        'sources': clean_sources,
        'crops': clean_crops,
    }


_CONFIG = load_config(DEFAULT_CONFIG) if DEFAULT_CONFIG.is_file() else _DEFAULT_CONFIG_DATA

STEAM_APP_ID = _CONFIG['steam_app_id']
STEAM_CDN = f'https://cdn.akamai.steamstatic.com/steam/apps/{STEAM_APP_ID}/'
STEAM_CDN_FALLBACK = f'https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{STEAM_APP_ID}/'
# Cached name: (remote filename, expected SHA-256 of the Steam store art the crops were tuned for).
STORE_SOURCES = dict(_CONFIG['sources'])

# LiveArea source sprites from T2D's TexturePack0..11.
LIVEAREA_SPRITES = (
    'IMAGE_HIGH_T800_ARRAY_3',       # icon0 bubble (T-800 endoskeleton rising out of fog)
    'IMAGE_TITLE_BACKGROUND_TOP',    # offline fallback bg0/pic0 upper half (398x112)
    'IMAGE_TITLE_BACKGROUND_BOTTOM', # offline fallback bg0/pic0 lower half (398x112)
    'IMAGE_TITLE_FIRE',              # offline fallback bg0/pic0 flames (frame 0, 398x96)
    'IMAGE_T2D_NO_FATE_LOGO',        # offline fallback gate/pic0 logo (362x52)
)

HERO_CENTRE = _CONFIG['crops']['hero_centre']
BUBBLE_SQUARE = 96
BUBBLE_BACKGROUND = (18, 14, 22)
GATE_LOGO_WIDTH = _CONFIG['crops']['gate_logo_width']
PIC_LOGO_WIDTH = _CONFIG['crops']['pic_logo_width']
PIC_FADE = _CONFIG['crops']['pic_fade']


def png_rect(pixels, frame):
    """Slices a frame rect from a top-first RGBA uint8 atlas array (Unity UV origin is bottom-left)."""
    pack_h = pixels.shape[0]
    top = pack_h - frame['y'] - frame['h']
    return pixels[top : top + frame['h'], frame['x'] : frame['x'] + frame['w']]


def extract_sprite(pixels, row, frame_index=0):
    """Extracts frame `frame_index` of frametable `row` from a decoded RGBA atlas array."""
    frame = row['frames'][frame_index]
    sprite = Image.new('RGBA', (row['sfw'], row['sfh']), (0, 0, 0, 0))
    top = row['sfh'] - frame['oy'] - frame['h']
    patch = Image.fromarray(np.ascontiguousarray(png_rect(pixels, frame)))
    sprite.paste(patch, (frame['ox'], top))
    return sprite


def resolve_sprite_rows(table, names=LIVEAREA_SPRITES):
    """Resolves sprite names in `table` via `constants[name] -> by_row[row]`, with fallback to `by_name`."""
    by_row = {im['row']: im for im in table['images']}
    by_name = {im['name']: im for im in table['images']}
    consts = table.get('constants') or {}
    resolved = {}
    for name in names:
        row = None
        if name in consts:
            row = by_row.get(consts[name])
        if row is None:
            row = by_name.get(name)
        if row is not None and row.get('frames'):
            resolved[name] = row
    return resolved


def crop_t800_square(t800, size):
    """Crops the T-800 endoskeleton head & shoulders square and scales cleanly (2x NEAREST then LANCZOS)."""
    arr = np.asarray(t800)
    cols = np.nonzero(arr[:, :, 3].any(axis=0))[0]
    if not cols.size:
        return None
    centre = int((cols.min() + cols.max()) // 2)
    half = BUBBLE_SQUARE // 2
    square = t800.crop((centre - half, 0, centre + half, BUBBLE_SQUARE))
    return square.resize((BUBBLE_SQUARE * 2,) * 2, Image.NEAREST).resize((size, size), Image.LANCZOS)


def compose_title_scene(sprites):
    """Composites the T2D title screen background + flames at crisp 3x NEAREST scale."""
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
    return scene.resize((w * 3, h * 3), Image.NEAREST)


def _open_store_image(entry, mode, name=None, log=None):
    if entry is None:
        return None
    try:
        if isinstance(entry, Image.Image):
            return entry.convert(mode)
        if isinstance(entry, (bytes, bytearray, memoryview)):
            with Image.open(io.BytesIO(bytes(entry))) as im:
                return im.convert(mode)
        with Image.open(Path(entry)) as im:
            return im.convert(mode)
    except (OSError, ValueError) as exc:
        if log is not None:
            label = name or 'store art'
            log(f'warning: invalid Steam store image {label} ({exc}); falling back to in-game art')
        return None


def _is_valid_image_bytes(data):
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
        return True
    except (OSError, ValueError):
        return False


def hero_crop(hero, size):
    """Crops Steam hero_2x.jpg (3840x1240) around HERO_CENTRE at `size`'s aspect and resizes cleanly."""
    la = _load_radical_livearea()
    scale_x = hero.width / 3840.0
    centre = round(HERO_CENTRE * scale_x)
    half = round(hero.height * size[0] / size[1]) // 2
    left = max(0, min(hero.width - 2 * half, centre - half))
    right = min(hero.width, left + 2 * half)
    if right <= left:
        return la.cover_crop(hero, size)
    return la.cover_crop(hero.crop((left, 0, right, hero.height)), size)


def shadowed_store_logo(logo, width, blur):
    """Crops Steam logo_2x.png to opaque bounds, resizes with LANCZOS to `width`, and composites a soft black shadow."""
    bbox = logo.getbbox()
    if bbox:
        logo = logo.crop(bbox)
    h = max(1, round(logo.height * width / logo.width))
    logo = logo.resize((width, h), Image.LANCZOS)
    pad = blur * 3
    out = Image.new('RGBA', (logo.width + 2 * pad, logo.height + 2 * pad), (0, 0, 0, 0))
    shadow = Image.new('RGBA', logo.size, (0, 0, 0, 255))
    shadow.putalpha(logo.getchannel('A'))
    out.alpha_composite(shadow, (pad, pad))
    out = out.filter(ImageFilter.GaussianBlur(blur))
    out.putalpha(out.getchannel('A').point(lambda a: min(255, a * 3)))
    out.alpha_composite(logo, (pad, pad))
    return out


def fetch_store_art(cache_dir, log=print, timeout=20, *, config=None, force=False, strict=False, opener=None):
    """Fetches and caches T2D's Steam store art (`hero_2x.jpg`, `logo_2x.png`) for LiveArea parity.

    Returns `{name: bytes}` for every available image; degrades gracefully with a warning if offline unless
    `strict=True` (in which case missing sources or SHA-256 mismatches raise RuntimeError).
    """
    cfg = config or {'steam_app_id': STEAM_APP_ID, 'sources': STORE_SOURCES}
    app_id = cfg['steam_app_id']
    cdn_bases = (
        f'https://cdn.akamai.steamstatic.com/steam/apps/{app_id}/',
        f'https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app_id}/',
    )
    url_open = urllib.request.urlopen if opener is None else opener
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    result = {}
    for name, (remote_name, expected_sha) in cfg['sources'].items():
        path = cache / name
        data = None
        if not force and path.is_file():
            cached = path.read_bytes()
            digest = hashlib.sha256(cached).hexdigest()
            if _is_valid_image_bytes(cached) and (not strict or digest == expected_sha):
                data = cached
            else:
                if log is not None:
                    log(f'warning: cached Steam store art {name} failed validation; discarding and re-fetching')
                path.unlink(missing_ok=True)
        if data is None:
            last_err = None
            for base in cdn_bases:
                url = base + remote_name
                try:
                    req = urllib.request.Request(url, headers={'User-Agent': 'radical-livearea/1'})
                    with url_open(req, timeout=timeout) as resp:
                        fetched = resp.read()
                    if not _is_valid_image_bytes(fetched):
                        last_err = ValueError('response is not a valid image')
                        continue
                    digest = hashlib.sha256(fetched).hexdigest()
                    if strict and digest != expected_sha:
                        last_err = ValueError(f'{url}: sha256 {digest} != pinned {expected_sha}')
                        continue
                    data = fetched
                    tmp = cache / f'.{name}.tmp-{secrets.token_hex(6)}'
                    try:
                        tmp.write_bytes(data)
                        os.replace(tmp, path)
                    finally:
                        if tmp.exists():
                            tmp.unlink(missing_ok=True)
                    break
                except (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError) as exc:
                    last_err = exc
            if data is None:
                if strict:
                    raise RuntimeError(
                        f'failed to fetch pinned Steam store image {name} ({remote_name} for app {app_id}): {last_err}'
                    )
                if log is not None:
                    log(f'warning: could not fetch Steam store art {name} ({last_err}); falling back to in-game art')
        if data is not None:
            digest = hashlib.sha256(data).hexdigest()
            if digest != expected_sha and log is not None:
                log(f'note: Steam store art {name} sha256 {digest[:12]} differs from pinned {expected_sha[:12]}')
            result[name] = data
    return result


def make_livearea_files(sprites, store_art=None, log=print):
    """Generates and validates T2D's complete LiveArea file map (icon0, bg0, startup, pic0, template.xml).

    Matches t2d-no-fate-vita/tools/downgrade/livearea.py:
      - icon0.png: 128x128 T-800 endoskeleton bubble extracted from game sprite IMAGE_HIGH_T800_ARRAY_3.
      - bg0.png: 840x500 crop of Steam library_hero_2x.jpg centred on HERO_CENTRE (offline fallback: title scene).
      - startup.png: 280x158 transparent shadowed Steam logo_2x.png (offline fallback: IMAGE_T2D_NO_FATE_LOGO).
      - pic0.png: 960x544 Steam library_hero_2x.jpg + bottom dark fade + shadowed logo_2x.png (offline fallback: title scene).

    Validates all generated bytes against Radical's `livearea.validate_livearea()` before returning.
    """
    la = _load_radical_livearea()
    store = store_art or {}
    hero = _open_store_image(store.get('hero_2x.jpg'), 'RGB', 'hero_2x.jpg', log=log)
    store_logo = _open_store_image(store.get('logo_2x.png'), 'RGBA', 'logo_2x.png', log=log)

    # icon0.png: 128x128 T-800 endoskeleton bubble extracted from the game's own TexturePack assets.
    t800 = sprites.get('IMAGE_HIGH_T800_ARRAY_3')
    square = crop_t800_square(t800, 128) if t800 is not None else None
    if square is None:
        raise ValueError('missing game bubble sprite IMAGE_HIGH_T800_ARRAY_3 from resources.assets')
    bubble = Image.new('RGBA', (128, 128), (*BUBBLE_BACKGROUND, 255))
    bubble.alpha_composite(square)
    icon0 = la.indexed_png(bubble)

    scene = None if (hero is not None and store_logo is not None) else compose_title_scene(sprites)
    game_logo = sprites.get('IMAGE_T2D_NO_FATE_LOGO')

    # bg0.png: 840x500 LiveArea background (Steam hero_2x.jpg at HERO_CENTRE, or title scene offline fallback)
    if hero is not None:
        bg0 = la.indexed_png(hero_crop(hero, (840, 500)))
    elif scene is not None:
        bg_rgba = la.cover_crop(scene, (840, 500)).convert('RGBA')
        vignette = Image.new('RGBA', (840, 180), (8, 4, 10, 255))
        vignette.putalpha(Image.linear_gradient('L').resize((840, 180)).point(lambda v: int(v * 0.65)))
        bg_rgba.alpha_composite(vignette, (0, 500 - 180))
        bg0 = la.indexed_png(bg_rgba)
    else:
        bg0 = la.indexed_png(Image.new('RGB', (840, 500), BUBBLE_BACKGROUND))

    # startup.png: 280x158 transparent shadowed LiveArea gate logo (Steam logo_2x.png, or in-game logo fallback)
    if store_logo is not None:
        mark = shadowed_store_logo(store_logo, GATE_LOGO_WIDTH, 3)
        gate_rgba = Image.new('RGBA', (280, 158), (0, 0, 0, 0))
        gate_rgba.alpha_composite(mark, ((280 - mark.width) // 2, (158 - mark.height) // 2))
        startup = la.indexed_transparent_png(gate_rgba)
    elif game_logo is not None:
        mark = la.shadowed_logo(game_logo, GATE_LOGO_WIDTH, 3)
        gate_rgba = Image.new('RGBA', (280, 158), (0, 0, 0, 0))
        gate_rgba.alpha_composite(mark, ((280 - mark.width) // 2, (158 - mark.height) // 2))
        startup = la.indexed_transparent_png(gate_rgba)
    else:
        startup = la.indexed_transparent_png(Image.new('RGBA', (280, 158), (220, 40, 40, 255)))

    # pic0.png: 960x544 launch splash (Steam hero_2x.jpg + bottom dark fade + shadowed logo_2x.png)
    if hero is not None:
        pic_rgba = hero_crop(hero, (960, 544)).convert('RGBA')
        band = Image.new('RGBA', (960, PIC_FADE), (8, 6, 14, 255))
        band.putalpha(Image.linear_gradient('L').resize((960, PIC_FADE)).point(lambda v: int(v * 0.85)))
        pic_rgba.alpha_composite(band, (0, 544 - PIC_FADE))
        if store_logo is not None:
            mark = shadowed_store_logo(store_logo, PIC_LOGO_WIDTH, 5)
            pic_rgba.alpha_composite(mark, ((960 - mark.width) // 2, 544 - mark.height - 10))
        elif game_logo is not None:
            mark = la.shadowed_logo(game_logo, PIC_LOGO_WIDTH, 5)
            pic_rgba.alpha_composite(mark, ((960 - mark.width) // 2, 544 - mark.height - 22))
        pic0 = la.indexed_png(pic_rgba)
    elif scene is not None:
        pic_rgba = la.cover_crop(scene, (960, 544)).convert('RGBA')
        band = Image.new('RGBA', (960, PIC_FADE), (8, 4, 10, 255))
        band.putalpha(Image.linear_gradient('L').resize((960, PIC_FADE)).point(lambda v: int(v * 0.82)))
        pic_rgba.alpha_composite(band, (0, 544 - PIC_FADE))
        if game_logo is not None:
            mark = la.shadowed_logo(game_logo, PIC_LOGO_WIDTH, 5)
            pic_rgba.alpha_composite(mark, ((960 - mark.width) // 2, 544 - mark.height - 22))
        pic0 = la.indexed_png(pic_rgba)
    else:
        pic0 = la.indexed_png(Image.new('RGB', (960, 544), BUBBLE_BACKGROUND))

    files = {
        'icon0.png': la.encode_png(icon0),
        'bg0.png': la.encode_png(bg0),
        'startup.png': la.encode_png(startup),
        'pic0.png': la.encode_png(pic0),
        'template.xml': la.TEMPLATE_XML.encode('utf-8'),
    }
    vpk_map = {la.FLAT_LIVEAREA_MAP[name]: data for name, data in files.items()}
    la.validate_livearea(vpk_map)
    if log is not None:
        source_kind = 'game bubble + Steam store' if (hero is not None and store_logo is not None) else 'in-game fallback'
        png_summary = ', '.join(
            f'{k} ({len(files[k]) // 1024} KiB)' for k in ('icon0.png', 'bg0.png', 'startup.png', 'pic0.png')
        )
        log(f'LiveArea art ({source_kind}): {png_summary}')
    return files


def make_livearea_art(sprites, store_art=None, log=print):
    """Generates and validates T2D's four LiveArea PNG bytes (icon0, bg0, startup, pic0)."""
    files = make_livearea_files(sprites, store_art=store_art, log=log)
    return {k: files[k] for k in ('icon0.png', 'bg0.png', 'startup.png', 'pic0.png')}


def _extract_sprites_from_assets(text_assets, table, names=LIVEAREA_SPRITES):
    """Decodes only the TexturePacks referenced by `names` and returns `{sprite_name: PIL.Image}`."""
    import packs as packs_mod

    rows = resolve_sprite_rows(table, names=names)
    by_pack = collections.defaultdict(list)
    for sname, row in rows.items():
        by_pack[row['frames'][0]['pack']].append((sname, row))

    pack_pngs = {}
    for name, blob in text_assets.items():
        m = packs_mod.NAME.match(name)
        if m and blob.startswith(packs_mod.PNG):
            pack_pngs[int(m.group(1))] = blob

    sprites = {}
    for pack_id in sorted(by_pack):
        blob = pack_pngs.get(pack_id)
        if blob is None:
            raise ValueError(f'resources.assets is missing TexturePack{pack_id} required for LiveArea')
        arr = np.asarray(Image.open(io.BytesIO(blob)).convert('RGBA'))
        for sname, row in by_pack[pack_id]:
            sprites[sname] = extract_sprite(arr, row, 0)
        del arr
    return sprites


def _write_dir_atomically(out_dir, files):
    dst = Path(out_dir)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.parent / f'.{dst.name}.tmp-{secrets.token_hex(6)}'
    backup = None
    try:
        tmp.mkdir(parents=False, exist_ok=False)
        for name, data in files.items():
            (tmp / name).write_bytes(data)
        if dst.exists():
            backup = dst.parent / f'.{dst.name}.old-{secrets.token_hex(6)}'
            os.replace(dst, backup)
        os.replace(tmp, dst)
        tmp = None
    except BaseException:
        if backup is not None and backup.exists() and not dst.exists():
            try:
                os.replace(backup, dst)
            except OSError:
                pass
        if tmp is not None and tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
        raise
    else:
        if backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)


def _extract_game_bubble_sprites(
    *,
    radical_root=None,
    game_dir=None,
    assembly_path=None,
    resources_assets_path=None,
    table=None,
    text_assets=None,
):
    """Extracts the game bubble sprite (`IMAGE_HIGH_T800_ARRAY_3`) from T2D's `resources.assets`."""
    for p in (str(REPO / 'tools' / 'atlas-repack'), str(REPO / 'tools')):
        if p not in sys.path:
            sys.path.insert(0, p)

    import packs as packs_mod

    if table is not None and (text_assets is not None or resources_assets_path is not None):
        if text_assets is None:
            text_assets = packs_mod.text_assets(str(resources_assets_path))
        return _extract_sprites_from_assets(text_assets, table, names=('IMAGE_HIGH_T800_ARRAY_3',))

    import frametable
    import port as port_mod
    import t2d_provenance as provenance

    game_path = Path(game_dir) if game_dir else port_mod.DEFAULT_GAME
    try:
        build_name = port_mod.check_game(str(game_path), str(radical_root) if radical_root else None)
        asm_bytes, _record = provenance.assembly_bytes(assembly_path, build_name)
    except (port_mod.Refused, provenance.Refused) as exc:
        raise RuntimeError(str(exc)) from exc

    resolved_table = frametable.read(asm_bytes, log=lambda *_a: None)
    if resolved_table['problems']:
        raise ValueError(
            f"frame table has {len(resolved_table['problems'])} problems (first: {resolved_table['problems'][0]})"
        )
    res_assets = game_path / port_mod.GAME_DATA / 'resources.assets'
    resolved_text_assets = packs_mod.text_assets(str(res_assets))
    return _extract_sprites_from_assets(resolved_text_assets, resolved_table, names=('IMAGE_HIGH_T800_ARRAY_3',))


def build_livearea_from_resources(
    resources_assets_path,
    table,
    out_dir=None,
    *,
    text_assets=None,
    store_art=None,
    store_cache_dir=None,
    fetch_store=True,
    strict_store=False,
    config_path=None,
    force=False,
    opener=None,
    log=print,
):
    """CLI helper: builds & validates LiveArea directly from `resources.assets` + frametable dict.

    Extracts `icon0.png` (T-800 bubble) from `resources.assets` and fetches/caches Steam store art
    (`hero_2x.jpg`, `logo_2x.png`) into `store_cache_dir` (defaulting to `<out_dir>/../livearea-store`)
    for `bg0.png`, `startup.png`, and `pic0.png`. When `strict_store=True`, verifies Steam store hashes
    against `recovered/livearea.json` and fails closed if offline with a cold cache.

    If `out_dir` is given, atomically writes the validated flat LiveArea directory (`icon0.png`,
    `bg0.png`, `startup.png`, `pic0.png`, `template.xml`) suitable for `--vita-livearea`.
    """
    if text_assets is None:
        import packs as packs_mod
        text_assets = packs_mod.text_assets(str(resources_assets_path))
    if store_art is None and fetch_store:
        cache = Path(store_cache_dir) if store_cache_dir is not None else (
            Path(out_dir).parent / 'livearea-store' if out_dir is not None else DEFAULT_STORE_DIR
        )
        cfg = load_config(DEFAULT_CONFIG if config_path is None else config_path)
        store_art = fetch_store_art(
            cache,
            log=log,
            config=cfg,
            force=force,
            strict=strict_store,
            opener=opener,
        )
    sprites = _extract_sprites_from_assets(text_assets, table, names=LIVEAREA_SPRITES)
    files = make_livearea_files(sprites, store_art=store_art, log=log)
    if out_dir is not None:
        _write_dir_atomically(out_dir, files)
    return files


def build_livearea(
    out_dir=None,
    *,
    game_dir=None,
    assembly_path=None,
    resources_assets_path=None,
    table=None,
    text_assets=None,
    radical_root=None,
    config_path=None,
    store_dir=None,
    force=False,
    timeout=20,
    log=print,
    opener=None,
):
    """CLI helper: extracts the T-800 bubble from game `resources.assets`, fetches SHA-256-pinned Steam
    store art (`hero_2x.jpg`, `logo_2x.png`) from `recovered/livearea.json`, composes & validates all
    LiveArea files + template.xml, and writes `out_dir`."""
    cfg_path = DEFAULT_CONFIG if config_path is None else config_path
    cache_dir = DEFAULT_STORE_DIR if store_dir is None else store_dir
    dst = DEFAULT_OUT_DIR if out_dir is None else out_dir
    config = load_config(cfg_path)
    sprites = _extract_game_bubble_sprites(
        radical_root=radical_root,
        game_dir=game_dir,
        assembly_path=assembly_path,
        resources_assets_path=resources_assets_path,
        table=table,
        text_assets=text_assets,
    )
    store_art = fetch_store_art(
        cache_dir,
        log=log,
        timeout=timeout,
        config=config,
        force=force,
        strict=True,
        opener=opener,
    )
    files = make_livearea_files(sprites, store_art=store_art, log=log)
    if dst is not None:
        _write_dir_atomically(dst, files)
    return files


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--game', help='T2D game install folder (default: tools/port.py DEFAULT_GAME)')
    ap.add_argument('--assembly', help='verified recover Assembly-CSharp.dll (default: work/recovered/rewind/assemblies/Assembly-CSharp.dll)')
    ap.add_argument('--config', default=str(DEFAULT_CONFIG), help='path to livearea.json')
    ap.add_argument('--store-dir', default=str(DEFAULT_STORE_DIR), help='cache directory for Steam store art')
    ap.add_argument('--out', default=str(DEFAULT_OUT_DIR), help='output directory for flat LiveArea files')
    ap.add_argument('--force', action='store_true', help='re-download Steam store art even if already cached')
    ap.add_argument('--pack-vpk', metavar='VPK', help='also validate and inject the generated LiveArea into this VPK')
    ap.add_argument('--out-vpk', metavar='VPK', help='destination VPK for --pack-vpk (default: overwrite --pack-vpk)')
    ap.add_argument('--quiet', action='store_true', help='suppress progress output')
    a = ap.parse_args(argv)
    if a.out_vpk and not a.pack_vpk:
        ap.error('--out-vpk requires --pack-vpk')

    log = None if a.quiet else print
    try:
        build_livearea(
            out_dir=Path(a.out),
            game_dir=a.game,
            assembly_path=a.assembly,
            config_path=Path(a.config),
            store_dir=Path(a.store_dir),
            force=a.force,
            log=log,
        )
        if a.pack_vpk:
            la = _load_radical_livearea()
            digests = la.pack_vpk_livearea(
                Path(a.pack_vpk),
                Path(a.out),
                out_vpk=Path(a.out_vpk) if a.out_vpk else None,
            )
            if log is not None:
                target = Path(a.out_vpk) if a.out_vpk else Path(a.pack_vpk)
                log(f'packed {len(digests)} LiveArea entries into {target}')
    except (ValueError, RuntimeError, OSError) as exc:
        sys.exit(f'livearea: {exc}')


if __name__ == '__main__':
    main()
