"""Clean-room MIT 33-trophy PS Vita TRP v2 pack generator for Terminator 2D: NO FATE.

Shared by both the Pyodide browser builder (`web/builder.py`) and the CLI Vita build (`scripts/vita/build.py`).
Must remain Pyodide-safe: Python stdlib + NumPy + Pillow + Radical's `trp`/`livearea` + `t2d_livearea` + `packs`
only (no CLI-only deps such as `dnfile`).

Trophy set layout (`TNFR00001_00`, Sony `"large"` policy, 33 trophies = 1P / 5G / 12S / 15B = 1,035 pts):
  - ID 0 (`TROP000.PNG`): Platinum "NO FATE" ("Unlock all other trophies.")
  - IDs 1..32 (`TROP001.PNG..TROP032.PNG`): T2D's 32 achievements (`achievement_title_0..31` /
    `achievement_desc_0..31`), localized across all 13 Sony Vita languages shipped in `resources.assets`.
"""

import collections
import io
import os
import re
import secrets
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

import livearea
import t2d_livearea
import trp

NP_COMM_ID = 'TNFR00001_00'
TROPHY_POLICY = 'large'
TROPHIES_VERSION = '01.00'
NUM_ACHIEVEMENTS = 32
TROPHY_COUNT = 1 + NUM_ACHIEVEMENTS  # 0=Platinum + 1..32=achievements 0..31

TROPHY_SET_TITLE = 'Terminator 2D: NO FATE'
TROPHY_SET_DETAIL = 'Trophies for Terminator 2D: NO FATE.'
PLATINUM_NAME = 'NO FATE'
PLATINUM_DETAIL = 'Unlock all other trophies.'

# Achievement indices 0..31 (mapped to Vita trophy IDs 1..32).
# 5 Gold (450) + 12 Silver (360) + 15 Bronze (225) = 1,035 pts (valid Sony "large" policy [950, 1050]).
GOLD_ACHIEVEMENTS = frozenset((
    7,   # COMPLETE STORY VERY HARD
    8,   # COMPLETE STORY HARD S
    28,  # MOTHER OF THE FUTURE
    29,  # SPEEDRUNNER (Arcade Mode in under 15 minutes)
    30,  # S RANK (every level)
))
SILVER_ACHIEVEMENTS = frozenset((
    0,   # SPARE DYSON
    1,   # SARAH KILLS DYSON
    2,   # TERMINATOR KILLS DYSON
    5,   # 100 CHAIN
    6,   # COMPLETE STORY HARD
    11,  # MAN'S BEST FRIEND
    13,  # SKYNET SECRET FINDER
    15,  # STEALTH NINJA
    17,  # YOU'RE NOT THE BOSS OF ME (Boss Rush)
    26,  # NO PIPEBOMBS (Boss Rush without pipebombs)
    27,  # TERMINATOR (250 enemies in Infinite Mode)
    31,  # FIND ASSAULT RIFLES
))
BRONZE_ACHIEVEMENTS = frozenset((
    3,   # 25 CHAIN
    4,   # 50 CHAIN
    9,   # KICK IN THE DOOR!
    10,  # LASER FOCUS
    12,  # STING LIKE A BEE
    14,  # SPEED DEMON
    16,  # MASTER OF UNLOCKING
    18,  # A CRACKING GOOD TIME
    19,  # WATCH THE PAINTJOB
    20,  # I'LL BE BACK
    21,  # GET SWOLE
    22,  # BAD TO THE BONE
    23,  # EASY MONEY
    24,  # HUNTER-KILLER
    25,  # PARKOUR!!!
))

# Sanity-check grade partition at import time.
assert len(GOLD_ACHIEVEMENTS) == 5
assert len(SILVER_ACHIEVEMENTS) == 12
assert len(BRONZE_ACHIEVEMENTS) == 15
assert GOLD_ACHIEVEMENTS | SILVER_ACHIEVEMENTS | BRONZE_ACHIEVEMENTS == frozenset(range(NUM_ACHIEVEMENTS))
assert not (GOLD_ACHIEVEMENTS & SILVER_ACHIEVEMENTS)
assert not (GOLD_ACHIEVEMENTS & BRONZE_ACHIEVEMENTS)
assert not (SILVER_ACHIEVEMENTS & BRONZE_ACHIEVEMENTS)

# SceSystemParamLang 2-digit Vita language code -> resources.assets TextAsset name.
LANG_ASSETS = (
    ('00', 'text_jp'),   # Japanese
    ('01', 'text_en'),   # English (US)
    ('02', 'text_fr'),   # French
    ('03', 'text_es'),   # Spanish
    ('04', 'text_de'),   # German
    ('05', 'text_it'),   # Italian
    ('06', 'text_nl'),   # Dutch
    ('08', 'text_ru'),   # Russian
    ('09', 'text_kr'),   # Korean
    ('10', 'text_cnt'),  # Traditional Chinese
    ('11', 'text_cns'),  # Simplified Chinese
    ('16', 'text_pl'),   # Polish
    ('17', 'text_bpt'),  # Brazilian Portuguese
)

# Languages without inter-word spaces (newlines break mid-phrase rather than between space-separated words).
CJK_NO_SPACE_ASSETS = frozenset(('text_jp', 'text_cns', 'text_cnt'))

LOCALIZED_PLATINUM_DETAIL = {
    '00': '他のすべてのトロフィーを獲得する。',
    '01': 'Unlock all other trophies.',
    '02': 'Débloquez tous les autres trophées.',
    '03': 'Desbloquea todos los demás trofeos.',
    '04': 'Schalte alle anderen Trophäen frei.',
    '05': 'Sblocca tutti gli altri trofei.',
    '06': 'Ontgrendel alle andere trofeeën.',
    '08': 'Откройте все остальные трофеи.',
    '09': '다른 모든 트로피를 획득하세요.',
    '10': '解鎖所有其他獎盃。',
    '11': '解锁所有其他奖杯。',
    '16': 'Odblokuj wszystkie pozostałe trofea.',
    '17': 'Desbloqueie todos os outros troféus.',
}

# T2D bitmap-font substitutions (stylized lowercase 'a' glyph & bitmap quote codepoints in German/Polish).
FONT_QUIRK_REPLACEMENTS = (
    ('TERMINaTOR', 'TERMINATOR'),
    ('NO FaTE', 'NO FATE'),
    ('JUDGMENT DaY', 'JUDGMENT DAY'),
    ('EXTERMINaDOR', 'EXTERMINADOR'),
    ('ТЕРМИНaТОР', 'ТЕРМИНАТОР'),
    ('\u017e', '"'),
    ('\u017c', '"'),
)

# Frame palettes for 240x240 trophy icons (outer bezel, metallic trim, inner highlight, recessed mat).
FRAME_COLORS = {
    'P': ((18, 22, 30, 255), (220, 232, 248, 255), (132, 184, 224, 255), (10, 12, 18, 255)),
    'G': ((20, 18, 14, 255), (218, 178, 62, 255), (124, 96, 30, 255), (10, 10, 14, 255)),
    'S': ((18, 20, 24, 255), (190, 202, 218, 255), (102, 114, 128, 255), (10, 11, 15, 255)),
    'B': ((22, 16, 14, 255), (188, 122, 72, 255), (106, 66, 38, 255), (10, 10, 14, 255)),
}

_NEWLINE_RE = re.compile(r'(?:\\n|\r\n|\r|\n)+')
_CTRL_RE = re.compile(r'[\x00-\x1f]+')
_SPACE_RE = re.compile(r'[ \t]+')
_ASCII_WORD_RE = re.compile(r'[A-Za-z0-9]')


def achievement_grade(index: int) -> str:
    """Returns 'G', 'S', or 'B' for T2D achievement index 0..31."""
    if index in GOLD_ACHIEVEMENTS:
        return 'G'
    if index in SILVER_ACHIEVEMENTS:
        return 'S'
    if index in BRONZE_ACHIEVEMENTS:
        return 'B'
    raise ValueError(f'achievement index out of range 0..{NUM_ACHIEVEMENTS - 1}: {index!r}')


def parse_text_asset(raw: bytes) -> dict[str, str]:
    """Parses a T2D `text_*` TextAsset (`key=value` UTF-8 lines) into a dict."""
    text = raw.decode('utf-8-sig')
    out = {}
    for line in text.splitlines():
        if '=' not in line:
            continue
        k, v = line.split('=', 1)
        out[k.strip()] = v
    return out


def normalize_text(value: str, *, cjk: bool = False) -> str:
    """Normalizes T2D bitmap-font quirks, escaped/real newlines, control chars, and whitespace."""
    s = value
    for src, dst in FONT_QUIRK_REPLACEMENTS:
        if src in s:
            s = s.replace(src, dst)

    if cjk:
        def _join_cjk(match):
            start, end = match.span()
            left = s[start - 1] if start > 0 else ''
            right = s[end] if end < len(s) else ''
            if left and right and (_ASCII_WORD_RE.match(left) and _ASCII_WORD_RE.match(right)):
                return ' '
            return ''
        s = _NEWLINE_RE.sub(_join_cjk, s)
    else:
        s = _NEWLINE_RE.sub(' ', s)

    s = _CTRL_RE.sub(' ', s)
    s = _SPACE_RE.sub(' ', s).strip()
    return s


def resolve_trophy_rows(table) -> dict[int, dict]:
    """Resolves T2D achievement icon rows 0..31 via `constants['IMAGE_TROPHY_ARRAY_i'] -> by_row[row]`.

    NEVER looks up by `im['name']`, because row 57 (`IMAGE_TROPHY_ARRAY_21`) is aliased as
    `"IMAGE_DOT_LARGE"` in `frametable.json.gz`.
    """
    consts = table.get('constants') or {}
    by_row = {im['row']: im for im in table['images']}
    rows = {}
    for i in range(NUM_ACHIEVEMENTS):
        cname = f'IMAGE_TROPHY_ARRAY_{i}'
        if cname not in consts:
            raise ValueError(f'frametable constants missing {cname}')
        row_idx = consts[cname]
        row = by_row.get(row_idx)
        if row is None or not row.get('frames'):
            raise ValueError(f'frametable missing image row {row_idx} for {cname}')
        rows[i] = row
    return rows


def _encode_rgba_png(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.convert('RGBA').save(buf, format='PNG', compress_level=9)
    return buf.getvalue()


def _make_framed_icon(content_224: Image.Image, grade: str) -> bytes:
    """Centers a 224x224 RGBA image inside an 8px metallic frame -> 240x240 RGBA PNG bytes."""
    outer, trim, inner, mat = FRAME_COLORS[grade]
    canvas = Image.new('RGBA', trp.TROPHY_ICON_SIZE, outer)
    draw = ImageDraw.Draw(canvas)
    # 2px outer dark bezel (0..1), 2px metallic grade trim (2..3), 1px inner bevel (4), 3px recessed mat (5..7).
    draw.rectangle((2, 2, 237, 237), outline=trim, width=2)
    draw.rectangle((4, 4, 235, 235), outline=inner, width=1)
    draw.rectangle((5, 5, 234, 234), fill=mat)
    canvas.alpha_composite(content_224.convert('RGBA'), (8, 8))
    return _encode_rgba_png(canvas)


def render_achievement_icon(sprite_32: Image.Image, grade: str) -> bytes:
    """Renders a 32x32 T2D achievement icon via exact 7x NEAREST (224x224) centered in an 8px frame -> 240x240 PNG."""
    scaled = sprite_32.convert('RGBA').resize((224, 224), Image.NEAREST)
    return _make_framed_icon(scaled, grade)


def render_platinum_icon(sprites: dict) -> bytes:
    """Renders Platinum TROP000.PNG (240x240 RGBA PNG) from IMAGE_HIGH_T800_ARRAY_3 in a platinum/chrome frame."""
    t800 = sprites.get('IMAGE_HIGH_T800_ARRAY_3')
    square = t2d_livearea.crop_t800_square(t800, 224) if t800 is not None else None
    content = Image.new('RGBA', (224, 224), (*t2d_livearea.BUBBLE_BACKGROUND, 255))
    if square is not None:
        content.alpha_composite(square)
    return _make_framed_icon(content, 'P')


def render_trophy_set_icon(sprites: dict) -> bytes:
    """Renders trophy-set ICON0.PNG (320x176 RGBA PNG) from the title scene + IMAGE_T2D_NO_FATE_LOGO."""
    w, h = trp.ICON0_SIZE
    scene = t2d_livearea.compose_title_scene(sprites)
    if scene is not None:
        canvas = livearea.cover_crop(scene, (w, h)).convert('RGBA')
        fade_h = 84
        fade = Image.new('RGBA', (w, fade_h), (8, 4, 10, 255))
        fade.putalpha(Image.linear_gradient('L').resize((w, fade_h)).point(lambda v: int(v * 0.78)))
        canvas.alpha_composite(fade, (0, h - fade_h))
    else:
        canvas = Image.new('RGBA', (w, h), (*t2d_livearea.BUBBLE_BACKGROUND, 255))

    logo = sprites.get('IMAGE_T2D_NO_FATE_LOGO')
    if logo is not None:
        mark = livearea.shadowed_logo(logo, 250, 3)
        canvas.alpha_composite(mark, ((w - mark.width) // 2, h - mark.height - 14))
    return _encode_rgba_png(canvas)


def _build_trophy_entries_for_lang(strings: dict[str, str], *, cjk: bool, plat_detail: str, include_grades: bool):
    entries = []
    plat = {'id': 0, 'name': PLATINUM_NAME, 'detail': plat_detail}
    if include_grades:
        plat['ttype'] = 'P'
        plat['hidden'] = False
    entries.append(plat)

    for i in range(NUM_ACHIEVEMENTS):
        t_key = f'achievement_title_{i}'
        d_key = f'achievement_desc_{i}'
        if t_key not in strings or d_key not in strings:
            raise ValueError(f'missing localization keys {t_key}/{d_key}')
        name = normalize_text(strings[t_key], cjk=cjk)
        detail = normalize_text(strings[d_key], cjk=cjk)
        item = {'id': i + 1, 'name': name, 'detail': detail}
        if include_grades:
            item['ttype'] = achievement_grade(i)
            item['hidden'] = False
        entries.append(item)
    return entries


def build_trophy_pack(
    sprites: dict,
    trophy_icons: dict,
    text_assets: dict,
    *,
    comm_id: str = NP_COMM_ID,
    require_all_languages: bool = True,
    log=print,
) -> bytes:
    """Builds and verifies T2D's 33-trophy `TROPHY.TRP` bytes from pre-extracted sprites, icons, and text assets."""
    if 'text_en' not in text_assets:
        raise ValueError('resources.assets is missing required text_en localization')

    missing_icons = [i for i in range(NUM_ACHIEVEMENTS) if i not in trophy_icons]
    if missing_icons:
        raise ValueError(f'missing extracted trophy icons for achievement indices: {missing_icons[:5]}')

    en_strings = parse_text_asset(text_assets['text_en'])
    base_trophies = _build_trophy_entries_for_lang(
        en_strings, cjk=False, plat_detail=PLATINUM_DETAIL, include_grades=True
    )

    localized = {}
    for lang_code, asset_name in LANG_ASSETS:
        raw = text_assets.get(asset_name)
        if raw is None:
            if require_all_languages:
                raise ValueError(f'resources.assets is missing localized TextAsset {asset_name!r} (TROP_{lang_code}.SFM)')
            continue
        parsed = parse_text_asset(raw)
        loc_entries = _build_trophy_entries_for_lang(
            parsed,
            cjk=(asset_name in CJK_NO_SPACE_ASSETS),
            plat_detail=LOCALIZED_PLATINUM_DETAIL.get(lang_code, PLATINUM_DETAIL),
            include_grades=False,
        )
        localized[lang_code] = {
            'title': TROPHY_SET_TITLE,
            'detail': TROPHY_SET_DETAIL,
            'trophies': loc_entries,
        }

    icon0_png = render_trophy_set_icon(sprites)
    trophy_pngs = {0: render_platinum_icon(sprites)}
    for i in range(NUM_ACHIEVEMENTS):
        trophy_pngs[i + 1] = render_achievement_icon(trophy_icons[i], achievement_grade(i))

    trp_bytes = trp.build_trp_pack(
        comm_id,
        TROPHY_SET_TITLE,
        TROPHY_SET_DETAIL,
        base_trophies,
        icon0_png,
        trophy_pngs,
        localized=localized,
        policy=TROPHY_POLICY,
        trophies_version=TROPHIES_VERSION,
        check_budget=True,
    )
    trp.verify_trp_comm_id(trp_bytes, comm_id)
    if log is not None:
        log(
            f'Trophy pack: {comm_id} ({TROPHY_COUNT} trophies, {len(localized)} languages, '
            f'{len(trp_bytes) // 1024} KiB TROPHY.TRP)'
        )
    return trp_bytes


def _write_bytes_atomically(path: Path, data: bytes):
    dst = Path(path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.parent / f'.{dst.name}.tmp-{secrets.token_hex(6)}'
    try:
        tmp.write_bytes(data)
        os.replace(tmp, dst)
        tmp = None
    finally:
        if tmp is not None and tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def build_trophies_from_resources(
    resources_assets_path,
    table,
    out_path=None,
    *,
    comm_id: str = NP_COMM_ID,
    text_assets=None,
    require_all_languages: bool = True,
    log=print,
) -> bytes:
    """CLI helper: extracts sprites, icons, and all 13 languages from `resources.assets` and builds `TROPHY.TRP`."""
    import packs as packs_mod

    if text_assets is None:
        text_assets = packs_mod.text_assets(str(resources_assets_path))

    la_rows = t2d_livearea.resolve_sprite_rows(table, names=t2d_livearea.LIVEAREA_SPRITES)
    trophy_rows = resolve_trophy_rows(table)

    by_pack = collections.defaultdict(list)
    for sname, row in la_rows.items():
        by_pack[row['frames'][0]['pack']].append(('sprite', sname, row))
    for idx, row in trophy_rows.items():
        by_pack[row['frames'][0]['pack']].append(('trophy', idx, row))

    pack_pngs = {}
    for name, blob in text_assets.items():
        m = packs_mod.NAME.match(name)
        if m and blob.startswith(packs_mod.PNG):
            pack_pngs[int(m.group(1))] = blob

    sprites = {}
    trophy_icons = {}
    for pack_id in sorted(by_pack):
        blob = pack_pngs.get(pack_id)
        if blob is None:
            raise ValueError(f'resources.assets is missing TexturePack{pack_id} required for TROPHY.TRP')
        arr = np.asarray(Image.open(io.BytesIO(blob)).convert('RGBA'))
        for kind, key, row in by_pack[pack_id]:
            img = t2d_livearea.extract_sprite(arr, row, 0)
            if kind == 'sprite':
                sprites[key] = img
            else:
                trophy_icons[key] = img
        del arr

    trp_bytes = build_trophy_pack(
        sprites,
        trophy_icons,
        text_assets,
        comm_id=comm_id,
        require_all_languages=require_all_languages,
        log=log,
    )
    if out_path is not None:
        _write_bytes_atomically(Path(out_path), trp_bytes)
    return trp_bytes
