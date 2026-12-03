# Adapted from t2d-no-fate-vita/tools/downgrade/livearea.py (MIT, (c) 2026 xob0t).
"""Shared Pyodide + CLI PS Vita LiveArea art generator for Terminator 2D: NO FATE.

Composes T2D's PS Vita LiveArea images from the user's own game atlases (TexturePack0..11) and validates
every output against Radical's `livearea.validate_livearea()` (8-bit indexed PNGs, exact Vita dimensions,
no tRNS on opaque images, valid a1 template.xml).

Must remain Pyodide-safe: stdlib + NumPy + Pillow + Radical's `livearea` + `packs` only (no CLI-only deps
such as `dnfile`).
"""

import collections
import hashlib
import http.client
import io
import os
import secrets
import shutil
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

import livearea

STEAM_APP_ID = 1718460
STEAM_CDN = f'https://cdn.akamai.steamstatic.com/steam/apps/{STEAM_APP_ID}/'
STEAM_CDN_FALLBACK = f'https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{STEAM_APP_ID}/'
# Cached name: (remote filename, expected SHA-256 of the Steam store art the crops were tuned for).
# A changed digest is logged as a warning, never a hard error (Valve can replace store art at the same URL).
STORE_SOURCES = {
    'library.jpg': (
        'library_600x900_2x.jpg',
        '2c248cddef37deda386b948eff4a2c1c14559e8e337f35e2a2f38a694efb63c2',
    ),
    'hero_2x.jpg': (
        'library_hero_2x.jpg',
        'def5b14a979629a74fe29711a2c792ca488fde2ff25c109ff4b065b98fb88891',
    ),
    'logo_2x.png': (
        'logo_2x.png',
        '5ec22a38c0dfe2269d4a09899b1bf7deac27375803b207ffd7e934000075234d',
    ),
}

# LiveArea source sprites from T2D's TexturePack0..11.
LIVEAREA_SPRITES = (
    'IMAGE_HIGH_T800_ARRAY_3',       # icon0 bubble (T-800 endoskeleton rising out of fog)
    'IMAGE_TITLE_BACKGROUND_TOP',    # offline fallback bg0/pic0 upper half (398x112)
    'IMAGE_TITLE_BACKGROUND_BOTTOM', # offline fallback bg0/pic0 lower half (398x112)
    'IMAGE_TITLE_FIRE',              # offline fallback bg0/pic0 flames (frame 0, 398x96)
    'IMAGE_T2D_NO_FATE_LOGO',        # offline fallback gate/pic0 logo (362x52)
)

ICON_CROP = (195, 225, 435, 465)  # Sarah Connor in library.jpg (icon0 fallback if game sprite absent)
HERO_CENTRE = 1940                # x in hero_2x.jpg (3840x1240) centred on T-1000, Sarah Connor, endoskeleton
BUBBLE_SQUARE = 96
BUBBLE_BACKGROUND = (18, 14, 22)
GATE_LOGO_WIDTH = 256
PIC_LOGO_WIDTH = 620
PIC_FADE = 200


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
    scale_x = hero.width / 3840.0
    centre = round(HERO_CENTRE * scale_x)
    half = round(hero.height * size[0] / size[1]) // 2
    left = max(0, min(hero.width - 2 * half, centre - half))
    right = min(hero.width, left + 2 * half)
    if right <= left:
        return livearea.cover_crop(hero, size)
    return livearea.cover_crop(hero.crop((left, 0, right, hero.height)), size)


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


def fetch_store_art(cache_dir, log=print, timeout=20):
    """Fetches and caches T2D's Steam store art (`hero_2x.jpg`, `logo_2x.png`, `library.jpg`) for LiveArea parity.

    Returns `{name: bytes}` for every available image; degrades gracefully with a warning if offline.
    """
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    result = {}
    for name, (remote_name, expected_sha) in STORE_SOURCES.items():
        path = cache / name
        data = None
        if path.is_file():
            cached = path.read_bytes()
            if _is_valid_image_bytes(cached):
                data = cached
            else:
                if log is not None:
                    log(f'warning: cached Steam store art {name} is corrupt; discarding and re-fetching')
                path.unlink(missing_ok=True)
        if data is None:
            last_err = None
            for base in (STEAM_CDN, STEAM_CDN_FALLBACK):
                url = base + remote_name
                try:
                    req = urllib.request.Request(url, headers={'User-Agent': 'radical-livearea/1'})
                    with urllib.request.urlopen(req, timeout=timeout) as resp:
                        fetched = resp.read()
                    if not _is_valid_image_bytes(fetched):
                        last_err = ValueError('response is not a valid image')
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
            if data is None and log is not None:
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
      - icon0.png: 128x128 T-800 endoskeleton bubble from IMAGE_HIGH_T800_ARRAY_3 (fallback: Steam library.jpg).
      - bg0.png: 840x500 crop of Steam library_hero_2x.jpg centred on HERO_CENTRE (offline fallback: title scene).
      - startup.png: 280x158 transparent shadowed Steam logo_2x.png (offline fallback: IMAGE_T2D_NO_FATE_LOGO).
      - pic0.png: 960x544 Steam library_hero_2x.jpg + bottom dark fade + shadowed logo_2x.png (offline fallback: title scene).

    Validates all generated bytes against Radical's `livearea.validate_livearea()` before returning.
    """
    store = store_art or {}
    hero = _open_store_image(store.get('hero_2x.jpg'), 'RGB', 'hero_2x.jpg', log=log)
    store_logo = _open_store_image(store.get('logo_2x.png'), 'RGBA', 'logo_2x.png', log=log)
    library = _open_store_image(store.get('library.jpg'), 'RGB', 'library.jpg', log=log)

    # icon0.png: 128x128 T-800 endoskeleton bubble (matching t2d-no-fate-vita/tools/downgrade/livearea.py)
    t800 = sprites.get('IMAGE_HIGH_T800_ARRAY_3')
    square = crop_t800_square(t800, 128) if t800 is not None else None
    used_game_bubble = square is not None
    if square is not None:
        bubble = Image.new('RGBA', (128, 128), (*BUBBLE_BACKGROUND, 255))
        bubble.alpha_composite(square)
        icon0 = livearea.indexed_png(bubble)
    elif library is not None:
        icon0 = livearea.indexed_png(livearea.cover_crop(library.crop(ICON_CROP), (128, 128)))
    else:
        icon0 = livearea.indexed_png(Image.new('RGB', (128, 128), BUBBLE_BACKGROUND))

    scene = None if (hero is not None and store_logo is not None) else compose_title_scene(sprites)
    game_logo = sprites.get('IMAGE_T2D_NO_FATE_LOGO')

    # bg0.png: 840x500 LiveArea background (Steam hero_2x.jpg at HERO_CENTRE, or title scene offline fallback)
    if hero is not None:
        bg0 = livearea.indexed_png(hero_crop(hero, (840, 500)))
    elif scene is not None:
        bg_rgba = livearea.cover_crop(scene, (840, 500)).convert('RGBA')
        vignette = Image.new('RGBA', (840, 180), (8, 4, 10, 255))
        vignette.putalpha(Image.linear_gradient('L').resize((840, 180)).point(lambda v: int(v * 0.65)))
        bg_rgba.alpha_composite(vignette, (0, 500 - 180))
        bg0 = livearea.indexed_png(bg_rgba)
    else:
        bg0 = livearea.indexed_png(Image.new('RGB', (840, 500), BUBBLE_BACKGROUND))

    # startup.png: 280x158 transparent shadowed LiveArea gate logo (Steam logo_2x.png, or in-game logo fallback)
    if store_logo is not None:
        mark = shadowed_store_logo(store_logo, GATE_LOGO_WIDTH, 3)
        gate_rgba = Image.new('RGBA', (280, 158), (0, 0, 0, 0))
        gate_rgba.alpha_composite(mark, ((280 - mark.width) // 2, (158 - mark.height) // 2))
        startup = livearea.indexed_transparent_png(gate_rgba)
    elif game_logo is not None:
        mark = livearea.shadowed_logo(game_logo, GATE_LOGO_WIDTH, 3)
        gate_rgba = Image.new('RGBA', (280, 158), (0, 0, 0, 0))
        gate_rgba.alpha_composite(mark, ((280 - mark.width) // 2, (158 - mark.height) // 2))
        startup = livearea.indexed_transparent_png(gate_rgba)
    else:
        startup = livearea.indexed_transparent_png(Image.new('RGBA', (280, 158), (220, 40, 40, 255)))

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
            mark = livearea.shadowed_logo(game_logo, PIC_LOGO_WIDTH, 5)
            pic_rgba.alpha_composite(mark, ((960 - mark.width) // 2, 544 - mark.height - 22))
        pic0 = livearea.indexed_png(pic_rgba)
    elif scene is not None:
        pic_rgba = livearea.cover_crop(scene, (960, 544)).convert('RGBA')
        band = Image.new('RGBA', (960, PIC_FADE), (8, 4, 10, 255))
        band.putalpha(Image.linear_gradient('L').resize((960, PIC_FADE)).point(lambda v: int(v * 0.82)))
        pic_rgba.alpha_composite(band, (0, 544 - PIC_FADE))
        if game_logo is not None:
            mark = livearea.shadowed_logo(game_logo, PIC_LOGO_WIDTH, 5)
            pic_rgba.alpha_composite(mark, ((960 - mark.width) // 2, 544 - mark.height - 22))
        pic0 = livearea.indexed_png(pic_rgba)
    else:
        pic0 = livearea.indexed_png(Image.new('RGB', (960, 544), BUBBLE_BACKGROUND))

    files = {
        'icon0.png': livearea.encode_png(icon0),
        'bg0.png': livearea.encode_png(bg0),
        'startup.png': livearea.encode_png(startup),
        'pic0.png': livearea.encode_png(pic0),
        'template.xml': livearea.TEMPLATE_XML.encode('utf-8'),
    }
    vpk_map = {livearea.FLAT_LIVEAREA_MAP[name]: data for name, data in files.items()}
    livearea.validate_livearea(vpk_map)
    if log is not None:
        if hero is not None and store_logo is not None:
            source_kind = 'Steam store + game bubble' if used_game_bubble else 'Steam store'
        else:
            source_kind = 'in-game fallback'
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


def build_livearea_from_resources(
    resources_assets_path,
    table,
    out_dir=None,
    *,
    text_assets=None,
    store_art=None,
    store_cache_dir=None,
    fetch_store=True,
    log=print,
):
    """CLI helper: builds & validates LiveArea directly from `resources.assets` + frametable dict.

    Fetches/caches Steam store art (`hero_2x.jpg`, `logo_2x.png`, `library.jpg`) into `store_cache_dir`
    (defaulting to `<out_dir>/../livearea-store`) for exact parity with `t2d-no-fate-vita`, falling back
    cleanly to in-game title art when offline.

    If `out_dir` is given, atomically writes the validated flat LiveArea directory (`icon0.png`,
    `bg0.png`, `startup.png`, `pic0.png`, `template.xml`) suitable for `--vita-livearea`.
    """
    if text_assets is None:
        import packs as packs_mod
        text_assets = packs_mod.text_assets(str(resources_assets_path))
    if store_art is None and fetch_store:
        cache = Path(store_cache_dir) if store_cache_dir is not None else (
            Path(out_dir).parent / 'livearea-store' if out_dir is not None else None
        )
        if cache is not None:
            store_art = fetch_store_art(cache, log=log)
    sprites = _extract_sprites_from_assets(text_assets, table, names=LIVEAREA_SPRITES)
    files = make_livearea_files(sprites, store_art=store_art, log=log)
    if out_dir is not None:
        _write_dir_atomically(out_dir, files)
    return files
