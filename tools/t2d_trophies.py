"""Clean-room MIT 33-trophy PS Vita TRP v2 pack generator and verifier for Terminator 2D: NO FATE.

Shared by the Pyodide browser builder (`web/builder.py`), `recovered/build.py`, `scripts/vita/build.py`,
and standalone CLI (`build`, `verify`, `dump`):

    python -I tools/t2d_trophies.py build [--game <T2D folder>] [--out work/trophies/TROPHY.TRP] [--pack-vpk <vpk>]
    python -I tools/t2d_trophies.py verify [work/trophies/TROPHY.TRP] [--no-pubcmd]
    python -I tools/t2d_trophies.py dump work/trophies/TROPHY.TRP [--extract <dir>]

Must remain Pyodide-safe: Python stdlib + NumPy + Pillow + Radical's `trp`/`livearea` + `t2d_livearea` + `packs`
only at top level (CLI-only deps such as `dnfile`/`frametable`/`locate` are imported lazily inside CLI functions).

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
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_OUT = REPO / 'work' / 'trophies' / 'TROPHY.TRP'
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import t2d_livearea  # noqa: E402

try:
    import livearea
except ImportError:  # pragma: no cover - CLI standalone invocation locates Radical via scripts/locate.py
    livearea = None

try:
    import trp
except ImportError:  # pragma: no cover - CLI standalone invocation locates Radical via scripts/locate.py
    trp = None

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


def _load_radical_web_builder(radical_root=None):
    """Returns `(livearea, trp)` from Radical's `tools/web-builder/`, locating Radical via scripts/locate.py if needed."""
    global livearea, trp
    if livearea is not None and trp is not None:
        return livearea, trp
    if radical_root is not None:
        wb_dir = str(Path(radical_root) / 'tools' / 'web-builder')
        if wb_dir not in sys.path:
            sys.path.insert(0, wb_dir)
    try:
        import livearea as livearea_mod
        import trp as trp_mod
    except ImportError:
        scripts_dir = str(REPO / 'scripts')
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import locate  # noqa: E402
        locate.radical_tools('web-builder', exe=False, needs=('web_builder',))
        import livearea as livearea_mod  # noqa: E402
        import trp as trp_mod  # noqa: E402
    livearea = livearea_mod
    trp = trp_mod
    return livearea, trp


def _encode_rgba_png(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.convert('RGBA').save(buf, format='PNG', compress_level=9)
    return buf.getvalue()


def _make_framed_icon(content_224: Image.Image, grade: str) -> bytes:
    """Centers a 224x224 RGBA image inside an 8px metallic frame -> 240x240 RGBA PNG bytes."""
    _la, trp_mod = _load_radical_web_builder()
    outer, trim, inner, mat = FRAME_COLORS[grade]
    canvas = Image.new('RGBA', trp_mod.TROPHY_ICON_SIZE, outer)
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
    la_mod, trp_mod = _load_radical_web_builder()
    w, h = trp_mod.ICON0_SIZE
    scene = t2d_livearea.compose_title_scene(sprites)
    if scene is not None:
        canvas = la_mod.cover_crop(scene, (w, h)).convert('RGBA')
        fade_h = 84
        fade = Image.new('RGBA', (w, fade_h), (8, 4, 10, 255))
        fade.putalpha(Image.linear_gradient('L').resize((w, fade_h)).point(lambda v: int(v * 0.78)))
        canvas.alpha_composite(fade, (0, h - fade_h))
    else:
        canvas = Image.new('RGBA', (w, h), (*t2d_livearea.BUBBLE_BACKGROUND, 255))

    logo = sprites.get('IMAGE_T2D_NO_FATE_LOGO')
    if logo is not None:
        mark = la_mod.shadowed_logo(logo, 250, 3)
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
    _la, trp_mod = _load_radical_web_builder()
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

    trp_bytes = trp_mod.build_trp_pack(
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
    trp_mod.verify_trp_comm_id(trp_bytes, comm_id)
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
    try:
        import packs as packs_mod
    except ImportError:
        atlas_dir = str(REPO / 'tools' / 'atlas-repack')
        if atlas_dir not in sys.path:
            sys.path.insert(0, atlas_dir)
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


def build_trophies(
    out_path=None,
    *,
    game_dir=None,
    assembly_path=None,
    resources_assets_path=None,
    table=None,
    text_assets=None,
    radical_root=None,
    comm_id: str = NP_COMM_ID,
    require_all_languages: bool = True,
    log=print,
) -> bytes:
    """CLI helper: verifies game build & recover provenance, reads frametable, and writes `TROPHY.TRP`."""
    _load_radical_web_builder(radical_root)
    for p in (str(REPO / 'tools' / 'atlas-repack'), str(REPO / 'tools')):
        if p not in sys.path:
            sys.path.insert(0, p)

    dst = DEFAULT_OUT if out_path is None else Path(out_path)
    if table is not None and (text_assets is not None or resources_assets_path is not None):
        return build_trophies_from_resources(
            resources_assets_path,
            table,
            out_path=dst,
            comm_id=comm_id,
            text_assets=text_assets,
            require_all_languages=require_all_languages,
            log=log,
        )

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
    return build_trophies_from_resources(
        res_assets,
        resolved_table,
        out_path=dst,
        comm_id=comm_id,
        require_all_languages=require_all_languages,
        log=log,
    )


def find_psp2pubcmd() -> Path | None:
    """Locates Sony's `psp2pubcmd.exe` (PATH, `PSP2_PUBCMD`, or standard PSP2 SDK install locations)."""
    import shutil

    env_path = os.environ.get('PSP2_PUBCMD')
    if env_path:
        p = Path(env_path)
        if p.is_file():
            return p

    for exe in ('psp2pubcmd', 'psp2pubcmd.exe'):
        found = shutil.which(exe)
        if found:
            return Path(found)

    candidates = []
    sdk_dir = os.environ.get('SCE_PSP2_SDK_DIR')
    if sdk_dir:
        sdk = Path(sdk_dir)
        candidates.append(sdk / 'host_tools' / 'build' / 'bin' / 'psp2pubcmd.exe')
        candidates.append(sdk.parent / 'Tools' / 'Publishing Tools' / 'bin' / 'psp2pubcmd.exe')
    for env_root in ('ProgramFiles(x86)', 'ProgramFiles'):
        base = os.environ.get(env_root)
        if base:
            candidates.append(Path(base) / 'SCE' / 'PSP2' / 'Tools' / 'Publishing Tools' / 'bin' / 'psp2pubcmd.exe')
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _is_allowed_pubcmd_error(line: str) -> bool:
    return bool(re.search(r'TROPCONF\.SFM:\s*Not signed\.\s*$', line))


def verify_with_psp2pubcmd(trp_path, *, pubcmd=None, log=print) -> dict:
    """Runs `psp2pubcmd file_verify --iformat psp2_trp`, allowing ONLY `TROPCONF.SFM: Not signed.`."""
    import subprocess

    exe = Path(pubcmd) if pubcmd is not None else find_psp2pubcmd()
    if exe is None:
        if log is not None:
            log('psp2pubcmd: not installed (skipping Sony SDK file_verify)')
        return {'ran': False, 'status': 'skipped (not installed)', 'errors': []}
    if not exe.is_file():
        raise ValueError(f'psp2pubcmd not found at {exe}')

    proc = subprocess.run(
        [str(exe), 'file_verify', '--iformat', 'psp2_trp', str(trp_path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    output = '\n'.join(part for part in (proc.stdout, proc.stderr) if part).strip()
    lines = output.splitlines() if output else []
    fatal_lines = [ln.strip() for ln in lines if ln.lstrip().startswith('[Fatal]')]
    error_lines = [ln.strip() for ln in lines if ln.lstrip().startswith('[Error]')]
    disallowed = fatal_lines + [ln for ln in error_lines if not _is_allowed_pubcmd_error(ln)]

    if disallowed:
        xml_amp = [ln for ln in disallowed if 'Invalid XML text(&)' in ln]
        preview = '\n  '.join(disallowed[:10])
        more = f'\n  ... and {len(disallowed) - 10} more' if len(disallowed) > 10 else ''
        note = ''
        if xml_amp:
            note = (
                f'\nNote: {len(xml_amp)}/{len(disallowed)} error(s) are Sony XML entity rejections '
                f'(`Invalid XML text(&)` from `&apos;`/`&quot;` escaping in Radical\'s `trp.py`).'
            )
        raise ValueError(
            f'psp2pubcmd reported {len(disallowed)} error(s) besides unsigned TROPCONF.SFM:\n  '
            f'{preview}{more}{note}'
        )

    if proc.returncode not in (0, 1):
        raise ValueError(f'psp2pubcmd exited abnormally (exit {proc.returncode}): {output or "no output"}')
    if proc.returncode == 1 and not error_lines:
        raise ValueError(f'psp2pubcmd failed (exit {proc.returncode}): {output or "no output"}')

    status = 'ok (unsigned TROPCONF.SFM only)' if error_lines else 'ok'
    if log is not None:
        log(f'psp2pubcmd: {status} ({exe})')
    return {'ran': True, 'status': status, 'errors': error_lines, 'exe': str(exe)}


def verify_trp_file(
    trp_path,
    *,
    comm_id: str = NP_COMM_ID,
    run_pubcmd: bool = True,
    pubcmd=None,
    radical_root=None,
    log=print,
) -> dict:
    """Verifies a T2D `TROPHY.TRP` archive: container, 33 trophies, 13 languages, PNG sizes, and `psp2pubcmd`."""
    import xml.etree.ElementTree as ET

    _la, trp_mod = _load_radical_web_builder(radical_root)
    path = Path(trp_path)
    raw = trp_mod._read_regular_file(path, 'TROPHY.TRP')
    entries = trp_mod.verify_trp_comm_id(raw, comm_id)

    expected_entries = (
        {'TROPCONF.SFM', 'TROP.SFM', 'ICON0.PNG'}
        | {f'TROP_{code}.SFM' for code, _asset in LANG_ASSETS}
        | {f'TROP{tid:03d}.PNG' for tid in range(TROPHY_COUNT)}
    )
    missing = sorted(expected_entries - set(entries))
    if missing:
        raise ValueError(f'TROPHY.TRP is missing required entries: {", ".join(missing[:10])}')
    extra = sorted(set(entries) - expected_entries)
    if extra:
        raise ValueError(f'TROPHY.TRP contains unexpected entries: {", ".join(extra[:10])}')

    sig_prefix = trp_mod.SIGNATURE_PLACEHOLDER.encode('utf-8')
    tropconf_bytes = entries['TROPCONF.SFM']
    if not tropconf_bytes.startswith(sig_prefix):
        raise ValueError('TROPCONF.SFM must start with the Sce-Np-Trophy-Signature comment placeholder')

    conf_root = ET.fromstring(tropconf_bytes)
    if conf_root.tag != 'trophyconf':
        raise ValueError(f'TROPCONF.SFM root tag is {conf_root.tag!r}, expected "trophyconf"')
    if conf_root.attrib.get('version') != '1.1':
        raise ValueError(f'TROPCONF.SFM version is {conf_root.attrib.get("version")!r}, expected "1.1"')
    if conf_root.attrib.get('platform') != trp_mod.SFM_PLATFORM:
        raise ValueError(f'TROPCONF.SFM platform is {conf_root.attrib.get("platform")!r}, expected {trp_mod.SFM_PLATFORM!r}')
    if conf_root.attrib.get('policy') != TROPHY_POLICY:
        raise ValueError(f'TROPCONF.SFM policy is {conf_root.attrib.get("policy")!r}, expected {TROPHY_POLICY!r}')
    ver_node = conf_root.find('trophyset-version')
    got_ver = (ver_node.text or '').strip() if ver_node is not None else ''
    if got_ver != TROPHIES_VERSION:
        raise ValueError(f'TROPCONF.SFM trophyset-version is {got_ver!r}, expected {TROPHIES_VERSION!r}')
    pl_node = conf_root.find('parental-level')
    if pl_node is None:
        raise ValueError('TROPCONF.SFM is missing <parental-level>')
    pl_area = pl_node.attrib.get('license-area')
    pl_text = (pl_node.text or '').strip()
    if pl_area != 'default':
        raise ValueError(f'TROPCONF.SFM <parental-level> license-area is {pl_area!r}, expected "default"')
    try:
        pl_int = int(pl_text)
    except ValueError:
        raise ValueError(f'TROPCONF.SFM <parental-level> is {pl_text!r}, expected integer 0..11') from None
    if not (0 <= pl_int <= 11):
        raise ValueError(f'TROPCONF.SFM <parental-level> {pl_int} is out of range 0..11')
    conf_parental = (pl_area, pl_text)

    conf_trophies = conf_root.findall('trophy')
    if len(conf_trophies) != TROPHY_COUNT:
        raise ValueError(f'TROPCONF.SFM has {len(conf_trophies)} trophies, expected {TROPHY_COUNT}')

    expected_attrs = {}
    grade_counts = collections.Counter()
    total_points = 0
    for idx, node in enumerate(conf_trophies):
        want_id = f'{idx:03d}'
        got_id = node.attrib.get('id')
        if got_id != want_id:
            raise ValueError(f'TROPCONF.SFM trophy #{idx} has id={got_id!r}, expected {want_id!r}')
        ttype = node.attrib.get('ttype')
        hidden = node.attrib.get('hidden')
        pid = node.attrib.get('pid')
        want_ttype = 'P' if idx == 0 else achievement_grade(idx - 1)
        want_pid = '-1' if idx == 0 else '000'
        if ttype != want_ttype:
            raise ValueError(f'TROPCONF.SFM trophy {want_id} has ttype={ttype!r}, expected {want_ttype!r}')
        if pid != want_pid:
            raise ValueError(f'TROPCONF.SFM trophy {want_id} has pid={pid!r}, expected {want_pid!r}')
        if hidden not in ('yes', 'no'):
            raise ValueError(f'TROPCONF.SFM trophy {want_id} has invalid hidden={hidden!r}')
        expected_attrs[want_id] = (hidden, ttype, pid)
        grade_counts[ttype] += 1
        total_points += trp_mod.TROPHY_POINTS[ttype]

    lo, hi = trp_mod.POLICY_BUDGETS[TROPHY_POLICY]
    if not (lo <= total_points <= hi):
        raise ValueError(f'TROPCONF.SFM point total {total_points} is outside {TROPHY_POLICY!r} budget [{lo}, {hi}]')

    sfm_names = ['TROP.SFM'] + [f'TROP_{code}.SFM' for code, _asset in LANG_ASSETS]
    for sfm_name in sfm_names:
        sfm_bytes = entries[sfm_name]
        if not sfm_bytes.startswith(sig_prefix):
            raise ValueError(f'{sfm_name} must start with the Sce-Np-Trophy-Signature comment placeholder')
        try:
            sroot = ET.fromstring(sfm_bytes)
        except ET.ParseError as exc:
            raise ValueError(f'{sfm_name} is not valid XML: {exc}') from None
        if sroot.tag != 'trophyconf':
            raise ValueError(f'{sfm_name} root tag is {sroot.tag!r}, expected "trophyconf"')
        if sroot.attrib.get('version') != '1.1':
            raise ValueError(f'{sfm_name} version is {sroot.attrib.get("version")!r}, expected "1.1"')
        if sroot.attrib.get('platform') != trp_mod.SFM_PLATFORM:
            raise ValueError(f'{sfm_name} platform is {sroot.attrib.get("platform")!r}, expected {trp_mod.SFM_PLATFORM!r}')
        if sroot.attrib.get('policy') != TROPHY_POLICY:
            raise ValueError(f'{sfm_name} policy is {sroot.attrib.get("policy")!r}, expected {TROPHY_POLICY!r}')
        nc = sroot.find('npcommid')
        if nc is None or (nc.text or '').strip() != comm_id:
            raise ValueError(f'{sfm_name} <npcommid> does not match {comm_id!r}')
        sver = sroot.find('trophyset-version')
        if sver is None or (sver.text or '').strip() != got_ver:
            raise ValueError(f'{sfm_name} <trophyset-version> does not match {got_ver!r}')
        spl = sroot.find('parental-level')
        sfm_parental = (
            spl.attrib.get('license-area'),
            (spl.text or '').strip(),
        ) if spl is not None else None
        if sfm_parental != conf_parental:
            raise ValueError(f'{sfm_name} <parental-level> {sfm_parental!r} != TROPCONF.SFM {conf_parental!r}')
        t_name = sroot.find('title-name')
        t_detail = sroot.find('title-detail')
        trp_mod._check_text(
            '' if t_name is None or t_name.text is None else t_name.text,
            f'{sfm_name} title-name',
            max_bytes=trp_mod.TITLE_MAX_BYTES,
            max_lines=trp_mod.TITLE_MAX_LINES,
            allow_empty=False,
        )
        trp_mod._check_text(
            '' if t_detail is None or t_detail.text is None else t_detail.text,
            f'{sfm_name} title-detail',
            max_bytes=trp_mod.DETAIL_MAX_BYTES,
            allow_empty=True,
        )
        tnodes = sroot.findall('trophy')
        if len(tnodes) != TROPHY_COUNT:
            raise ValueError(f'{sfm_name} has {len(tnodes)} trophies, expected {TROPHY_COUNT}')
        for idx, tnode in enumerate(tnodes):
            want_id = f'{idx:03d}'
            got_id = tnode.attrib.get('id')
            if got_id != want_id:
                raise ValueError(f'{sfm_name} trophy #{idx} has id={got_id!r}, expected {want_id!r}')
            got_attrs = (tnode.attrib.get('hidden'), tnode.attrib.get('ttype'), tnode.attrib.get('pid'))
            if got_attrs != expected_attrs[want_id]:
                raise ValueError(
                    f'{sfm_name} trophy {want_id} attrs {got_attrs!r} != TROPCONF.SFM {expected_attrs[want_id]!r}'
                )
            n_el = tnode.find('name')
            d_el = tnode.find('detail')
            trp_mod._check_text(
                '' if n_el is None or n_el.text is None else n_el.text,
                f'{sfm_name} trophy {want_id} name',
                max_bytes=trp_mod.NAME_MAX_BYTES,
                max_lines=trp_mod.NAME_MAX_LINES,
                allow_empty=False,
            )
            trp_mod._check_text(
                '' if d_el is None or d_el.text is None else d_el.text,
                f'{sfm_name} trophy {want_id} detail',
                max_bytes=trp_mod.DETAIL_MAX_BYTES,
                allow_empty=True,
            )

    trp_mod._validate_png_bytes(entries['ICON0.PNG'], trp_mod.ICON0_SIZE, 'ICON0.PNG')
    all_pngs = set()
    for tid in range(TROPHY_COUNT):
        fname = f'TROP{tid:03d}.PNG'
        trp_mod._validate_png_bytes(entries[fname], trp_mod.TROPHY_ICON_SIZE, fname)
        all_pngs.add(entries[fname])
    if len(all_pngs) != TROPHY_COUNT:
        raise ValueError(f'expected {TROPHY_COUNT} distinct trophy PNGs (TROP000..TROP032), got {len(all_pngs)}')

    if log is not None:
        log(
            f'Verified {path}: {comm_id} v{got_ver} ({TROPHY_COUNT} trophies: '
            f'{grade_counts["P"]}P/{grade_counts["G"]}G/{grade_counts["S"]}S/{grade_counts["B"]}B = {total_points} pts, '
            f'{len(LANG_ASSETS)} localized SFMs, {len(entries)} entries, {len(raw) // 1024} KiB)'
        )

    pubcmd_res = {'ran': False, 'status': 'disabled (--no-pubcmd)', 'errors': []}
    if run_pubcmd:
        pubcmd_res = verify_with_psp2pubcmd(path, pubcmd=pubcmd, log=log)

    return {
        'path': str(path),
        'comm_id': comm_id,
        'version': got_ver,
        'trophies': TROPHY_COUNT,
        'grades': dict(grade_counts),
        'points': total_points,
        'languages': len(LANG_ASSETS),
        'entries': len(entries),
        'bytes': len(raw),
        'pubcmd': pubcmd_res,
    }


def dump_trp_file(trp_path, *, extract_dir=None, radical_root=None, log=print) -> dict[str, bytes]:
    """Inspects a `TROPHY.TRP` archive and optionally extracts all members to `extract_dir`."""
    import xml.etree.ElementTree as ET

    _la, trp_mod = _load_radical_web_builder(radical_root)
    path = Path(trp_path)
    raw = trp_mod._read_regular_file(path, 'TROPHY.TRP')
    entries = trp_mod.unpack_trp(raw)

    if log is not None:
        log(f'TRP: {path} ({len(entries)} entries, {len(raw)} bytes)')
        if 'TROPCONF.SFM' in entries:
            try:
                conf = ET.fromstring(entries['TROPCONF.SFM'])
                cid = (conf.findtext('npcommid') or '').strip()
                ver = (conf.findtext('trophyset-version') or '').strip()
                pol = conf.attrib.get('policy', '')
                plat = conf.attrib.get('platform', '')
                log(f'  comm_id={cid} version={ver} platform={plat} policy={pol}')
            except ET.ParseError:
                pass
        log('Entries:')
        for name, data in entries.items():
            extra = ''
            if name.endswith('.PNG'):
                try:
                    with Image.open(io.BytesIO(data)) as im:
                        extra = f' ({im.size[0]}x{im.size[1]} {im.mode})'
                except OSError:
                    extra = ' (invalid PNG)'
            log(f'  {name:16s} {len(data):8d} bytes{extra}')
        if 'TROP.SFM' in entries:
            try:
                trop = ET.fromstring(entries['TROP.SFM'])
                tnodes = trop.findall('trophy')
                log(f'Trophies ({len(tnodes)}):')
                for tnode in tnodes:
                    tid = tnode.attrib.get('id', '?')
                    ttype = tnode.attrib.get('ttype', '?')
                    hidden = tnode.attrib.get('hidden', '?')
                    tname = tnode.findtext('name') or ''
                    tdetail = tnode.findtext('detail') or ''
                    log(f'  [{tid}] {ttype} (hidden={hidden}) {tname} - {tdetail}')
            except ET.ParseError:
                pass

    if extract_dir is not None:
        dst = Path(extract_dir)
        dst.mkdir(parents=True, exist_ok=True)
        for name, data in entries.items():
            if Path(name).name != name:
                raise ValueError(f'unsafe TRP entry name {name!r}')
            (dst / name).write_bytes(data)
        if log is not None:
            log(f'Extracted {len(entries)} entries to {dst}')

    return entries


def _effective_vpk_trophy_comm_id(vpk_path: Path):
    """Returns the NP comm ID the Vita host will load from `vpk_path` (`radical-game.txt` / `param.sfo`), or None.

    Matches `hosts/vita/game_main.cpp` `read_config` and Radical's `_effective_trophy_comm_id`:
    last `trophy_comm_id` / `title_id` line wins, and an empty `trophy_comm_id` resets to `<title_id>_00`.
    """
    import zipfile

    with zipfile.ZipFile(vpk_path, 'r') as zf:
        names = set(zf.namelist())
        comm_id = ''
        cfg_title_id = ''
        if 'radical-game.txt' in names:
            for raw_line in zf.read('radical-game.txt').decode('utf-8', 'replace').splitlines():
                line = raw_line.strip(' \t\r\n')
                if not line or line.startswith('#'):
                    continue
                m = re.search(r'[ \t]', line)
                if m is None:
                    key, val = line, ''
                else:
                    key = line[:m.start()]
                    val = line[m.start():].strip(' \t\r\n')
                if key == 'trophy_comm_id':
                    comm_id = val
                elif key == 'title_id':
                    cfg_title_id = val
        if comm_id:
            return comm_id
        title_id = cfg_title_id
        if not title_id and 'sce_sys/param.sfo' in names:
            import export_base
            title_id = export_base.read_sfo_title_id(zf.read('sce_sys/param.sfo'))
        if len(title_id) == 9:
            return f'{title_id}_00'
    return None


def main(argv=None):
    import argparse

    ap = argparse.ArgumentParser(description='Terminator 2D: NO FATE PS Vita trophy pack (TROPHY.TRP) CLI')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p_build = sub.add_parser('build', help='build work/trophies/TROPHY.TRP from T2D resources.assets')
    p_build.add_argument('--game', help='T2D game install folder (default: tools/port.py DEFAULT_GAME)')
    p_build.add_argument('--assembly', help='verified recover Assembly-CSharp.dll')
    p_build.add_argument('--out', default=str(DEFAULT_OUT), help='output TROPHY.TRP path')
    p_build.add_argument('--comm-id', default=NP_COMM_ID, help=f'NP comm ID (default: {NP_COMM_ID})')
    p_build.add_argument('--pack-vpk', metavar='VPK', help='also verify and inject TROPHY.TRP into this VPK')
    p_build.add_argument('--out-vpk', metavar='VPK', help='destination VPK for --pack-vpk (default: overwrite --pack-vpk)')
    p_build.add_argument('--quiet', action='store_true', help='suppress progress output')

    p_verify = sub.add_parser('verify', help='verify a TROPHY.TRP archive (container, 33 trophies, 13 SFMs, PNGs, psp2pubcmd)')
    p_verify.add_argument('trp', nargs='?', default=str(DEFAULT_OUT), help=f'path to TROPHY.TRP (default: {DEFAULT_OUT})')
    p_verify.add_argument('--comm-id', default=NP_COMM_ID, help=f'expected NP comm ID (default: {NP_COMM_ID})')
    p_verify.add_argument('--no-pubcmd', action='store_true', help='skip Sony psp2pubcmd.exe file_verify check')
    p_verify.add_argument('--pubcmd', help='explicit path to psp2pubcmd.exe')
    p_verify.add_argument('--quiet', action='store_true', help='suppress progress output')

    p_dump = sub.add_parser('dump', help='inspect or extract a TROPHY.TRP archive')
    p_dump.add_argument('trp', nargs='?', default=str(DEFAULT_OUT), help=f'path to TROPHY.TRP (default: {DEFAULT_OUT})')
    p_dump.add_argument('--extract', metavar='DIR', help='extract all TRP members into DIR')
    p_dump.add_argument('--quiet', action='store_true', help='suppress progress output')

    a = ap.parse_args(argv)
    log = None if getattr(a, 'quiet', False) else print

    try:
        if a.cmd == 'build':
            if a.out_vpk and not a.pack_vpk:
                ap.error('--out-vpk requires --pack-vpk')
            out_path = Path(a.out)
            build_trophies(
                out_path=out_path,
                game_dir=a.game,
                assembly_path=a.assembly,
                comm_id=a.comm_id,
                log=log,
            )
            if a.pack_vpk:
                _la, trp_mod = _load_radical_web_builder()
                expected_comm = _effective_vpk_trophy_comm_id(Path(a.pack_vpk))
                if expected_comm is not None and a.comm_id != expected_comm:
                    raise ValueError(
                        f'--comm-id {a.comm_id!r} does not match VPK effective trophy_comm_id {expected_comm!r}'
                    )
                digest = trp_mod.pack_vpk_trophy(
                    Path(a.pack_vpk),
                    a.comm_id,
                    out_path,
                    out_vpk=Path(a.out_vpk) if a.out_vpk else None,
                )
                if log is not None:
                    target = Path(a.out_vpk) if a.out_vpk else Path(a.pack_vpk)
                    log(f'packed sce_sys/trophy/{a.comm_id}/TROPHY.TRP into {target} (sha256 {digest[:12]}...)')
        elif a.cmd == 'verify':
            verify_trp_file(
                Path(a.trp),
                comm_id=a.comm_id,
                run_pubcmd=not a.no_pubcmd,
                pubcmd=a.pubcmd,
                log=log,
            )
        elif a.cmd == 'dump':
            dump_trp_file(
                Path(a.trp),
                extract_dir=Path(a.extract) if a.extract else None,
                log=log,
            )
    except (ValueError, RuntimeError, OSError) as exc:
        sys.exit(f'trophies: {exc}')


if __name__ == '__main__':
    main()
