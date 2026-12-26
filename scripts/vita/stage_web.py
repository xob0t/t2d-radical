"""Stages Terminator 2D: NO FATE's 100% open-source, zero-encryption PS Vita browser VPK builder.

Zero game files, zero encryption, and zero hosted `eboot.bin` or `frametable.json.gz`. Everything staged
under `site/web/base/` is open-source tooling and metadata; the user's browser compiles `eboot.bin`
(Rewind + FrametableExtractor + InControl + Repairs + RadicalDn2Cpp + llvm.wasm + Prebuilt Engine SDK),
repacks RGBA 4444 textures, draws LiveArea art, builds the 33-trophy TRP, and streams `Terminator2D.vpk`.

Usage:
  python -I scripts/vita/stage_web.py --assemble-site <site_dir> [--radical <checkout>]
  python -I scripts/vita/stage_web.py --stage-open-base <base_dir> \
      --aot-toolchain-dir <dir> --t2d-aot-wasm-dir <dir> --unity-runtime-dir <dir> \
      --schemas <dir> [--vita-port <t2d-no-fate-vita>] [--radical <checkout>] [--version <ver>]
  python -I scripts/vita/stage_web.py --verify-base <base_dir> [--radical <checkout>]
  python -I scripts/vita/stage_web.py --serve [PORT] [--out work/web-site]
"""

import argparse
import functools
import gzip
import hashlib
import http.server
import io
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / 'scripts'))
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(REPO / 'tools' / 'atlas-repack'))

import locate  # noqa: E402
import port  # noqa: E402
import programs as programs_mod  # noqa: E402
import unity_runtime  # noqa: E402

DEFAULT_OUT = REPO / 'work' / 'web-site'
AOT_TOOLCHAIN_JSON = REPO / 'web' / 'aot-toolchain.json'
GAME_PACK_JSON = REPO / 'recovered' / 'game-pack.json'
SCHEMAS = ('6000.0.60f1', '6000.0.51f1')
TEXTURE_PACK_REL = 'texture-pack-f8/manifest.bin'
ATLAS_SCRIPTS = ('packs.py', 'pack.py')
TITLE_ID = 'TNFR00001'
TITLE = 'Terminator 2D: NO FATE'
SHORT_TITLE = 'T2D NO FATE'
BUILD_NAME = 'Steam build 24040403'

REL_PATH_RE = re.compile(r'^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$')
SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
FLAT_CG_RE = re.compile(r'^cg/[A-Za-z0-9_.-]+\.cg$')
FLAT_FW_RE = re.compile(r'^aot/t2d-aot-wasm/_framework/[A-Za-z0-9_.-]+\.(?:js|wasm)$')

REQUIRED_AOT_FILES = (
    'aot/sources.tar.gz',
    'aot/unity-6000.tar.gz',
    'aot/bcl-win-11.tar.gz',
    'aot/headers.tar.gz',
    'aot/sdk.tar.gz',
    'aot/llvm.wasm.gz',
    'aot/vita-elf-create.wasm',
)

ALLOWED_EXACT_BASE_PATHS = frozenset((
    'param.sfo',
    'template.xml',
    'radical-game.txt',
    'version.txt',
    'game-pack.json',
    'scenes.json',
    'passes.json',
    'builtin-cg.json',
    'cg/cg-programs.txt',
    *(f'typetrees/{v}.bin' for v in SCHEMAS),
    *REQUIRED_AOT_FILES,
))

FORBIDDEN_BASENAMES = frozenset((
    'eboot.bin',
    'eboot.bin.enc',
    'frametable.json',
    'frametable.json.gz',
    'global-metadata.dat',
    'mscorlib.dll-resources.dat',
    'shader-cache.bin',
    'shader-cache.bin.enc',
    'cg-jobs.bin',
    'cg-jobs.bin.enc',
    'plan.json',
))

PY_PACKAGES = ('UnityPy', 'tpk_ar')

RADICAL_WEB_JS = (
    'zip_stream.js',
    'worker_helpers.js',
    'aot_tar.js',
    'aot_compile.js',
    'aot_pool.js',
    'aot_worker.js',
    'wasi_vfs.js',
    'relpack.js',
    'fself.js',
)


def git_version(repo=REPO):
    try:
        r = subprocess.run(
            ['git', '-C', str(repo), 'describe', '--tags', '--always', '--dirty'],
            capture_output=True,
            text=True,
            check=False,
        )
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except OSError:
        pass
    return 'dev'


def _copy_file(src, dst):
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _is_safe_rel_path(rel) -> bool:
    return (
        isinstance(rel, str)
        and bool(REL_PATH_RE.fullmatch(rel))
        and '..' not in rel.split('/')
        and '.' not in rel.split('/')
    )


def _is_link_or_reparse(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    if os.name == 'nt' and getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return True
    return False


def _check_safe_destination(dest: Path, *, required_markers=(), repo=REPO):
    """Refuses protected roots, tracked repo directories, symlinks/reparse ancestors, or unrelated folders."""
    cur = dest
    for anc in (cur, *cur.parents):
        if _is_link_or_reparse(anc):
            raise ValueError(f'refusing symlink or reparse point in destination path: {anc}')
    resolved = dest.resolve()
    repo_root = Path(repo).resolve()
    work_root = (repo_root / 'work').resolve()
    protected = {Path('.').resolve(), repo_root, Path.home().resolve(), Path(resolved.anchor).resolve()}
    for p in protected:
        if resolved == p or p.is_relative_to(resolved):
            raise ValueError(f'refusing protected directory or ancestor: {resolved}')
    # Never overwrite tracked directories inside the repository (e.g. web/, recovered/, tools/);
    # only work/ subdirectories inside the repository are permitted as staging outputs.
    if resolved.is_relative_to(repo_root) and not (resolved != work_root and resolved.is_relative_to(work_root)):
        raise ValueError(f'refusing to overwrite tracked repository path: {resolved}')
    if resolved.exists():
        if not resolved.is_dir():
            raise ValueError(f'destination exists and is not a directory: {resolved}')
        if (resolved / '.git').exists():
            raise ValueError(f'refusing git repository directory: {resolved}')
        entries = list(resolved.iterdir())
        if entries:
            if not required_markers or not all((resolved / m).is_file() for m in required_markers):
                raise ValueError(
                    f'refusing non-empty directory without expected staging markers '
                    f'{list(required_markers)!r}: {resolved}'
                )


def _replace_dir_atomically(tmp_dir: Path, dst_dir: Path):
    dst = Path(dst_dir)
    dst.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    try:
        if dst.exists():
            backup = dst.parent / f'.{dst.name}.old-{secrets.token_hex(6)}'
            os.replace(dst, backup)
        os.replace(tmp_dir, dst)
    except BaseException:
        if backup is not None and backup.exists() and not dst.exists():
            try:
                os.replace(backup, dst)
            except OSError:
                pass
        raise
    else:
        if backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)


def _load_radical_web_builder(radical_root):
    wb_dir = Path(radical_root) / 'tools' / 'web-builder'
    if str(wb_dir) not in sys.path:
        sys.path.insert(0, str(wb_dir))
    import cg_jobs
    import export_base
    import export_builtin_cg
    import livearea as radical_livearea
    return export_base, radical_livearea, export_builtin_cg, cg_jobs


def python_bundle() -> tuple[bytes, dict]:
    """Zips pure-Python packages Pyodide doesn't ship (`UnityPy` without native extensions, `tpk_ar`)."""
    import importlib
    import importlib.metadata as md

    buf = io.BytesIO()
    versions = {}
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name in PY_PACKAGES:
            mod = importlib.import_module(name)
            root = Path(mod.__file__).parent
            for f in sorted(root.rglob('*')):
                if f.is_dir() or '__pycache__' in f.parts or f.suffix in ('.pyd', '.so', '.pyc', '.dll'):
                    continue
                info = zipfile.ZipInfo(f'{name}/{f.relative_to(root).as_posix()}', (1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(info, f.read_bytes())
            dist = md.distribution(name)
            versions[name] = dist.version
            for lic in [p for p in (dist.files or []) if 'LICENSE' in str(p).upper() or 'COPYING' in str(p).upper()]:
                info = zipfile.ZipInfo(f'licenses/{name}/{Path(str(lic)).name}', (1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(info, Path(dist.locate_file(lic)).read_bytes())
    return buf.getvalue(), versions


def load_aot_toolchain_pin(pin_path=None):
    path = Path(pin_path) if pin_path is not None else AOT_TOOLCHAIN_JSON
    doc = json.loads(path.read_text(encoding='utf-8'))
    if doc.get('format') != 1 or doc.get('sdk_variant') != '2d':
        raise ValueError(f'{path}: invalid format or sdk_variant')
    arts = doc.get('artifacts')
    if not isinstance(arts, dict):
        raise ValueError(f'{path}: missing artifacts map')
    for req in ('llvm.wasm.gz', 'vita-elf-create.wasm', 'headers.tar.gz', 'sdk.tar.gz', 'bcl-win-11.tar.gz'):
        spec = arts.get(req)
        if not isinstance(spec, dict) or not isinstance(spec.get('size'), int) or not SHA256_RE.fullmatch(str(spec.get('sha256', ''))):
            raise ValueError(f'{path}: invalid artifact pin for {req}')
    llvm_spec = arts['llvm.wasm.gz']
    if (not isinstance(llvm_spec.get('uncompressed_size'), int) or llvm_spec['uncompressed_size'] <= 0
            or not SHA256_RE.fullmatch(str(llvm_spec.get('uncompressed_sha256', '')))):
        raise ValueError(f'{path}: llvm.wasm.gz pin missing uncompressed_size/uncompressed_sha256')
    return doc


def parse_cg_programs_manifest(text: str) -> set[str]:
    declared = set()
    seen_programs = set()
    saw_header = False
    for lineno, raw in enumerate(text.replace('\r\n', '\n').split('\n'), 1):
        if not raw or raw.startswith('#'):
            continue
        if any(ord(c) < 32 and c != '\t' for c in raw):
            raise ValueError(f'cg-programs.txt line {lineno}: control character')
        if not saw_header:
            if raw != 'radical-cg-programs 1':
                raise ValueError(f'cg-programs.txt line {lineno}: unexpected header {raw!r}')
            saw_header = True
            continue
        cols = raw.split('\t')
        if len(cols) not in (6, 7) or cols[0] != 'program':
            raise ValueError(f'cg-programs.txt line {lineno}: malformed row {raw!r}')
        shader, pass_str, kws_str = cols[1], cols[2], cols[3]
        if not shader or len(shader) > 256 or shader != shader.strip(' '):
            raise ValueError(f'cg-programs.txt line {lineno}: bad shader name {shader!r}')
        if not re.fullmatch(r'0|[1-9][0-9]{0,2}', pass_str) or int(pass_str) > 255:
            raise ValueError(f'cg-programs.txt line {lineno}: bad pass index {pass_str!r}')
        if kws_str == '-':
            kw_key = ()
        else:
            kws = kws_str.split(' ')
            if any(not re.fullmatch(r'[A-Za-z0-9_]{1,128}', k) for k in kws) or len(set(kws)) != len(kws):
                raise ValueError(f'cg-programs.txt line {lineno}: bad keywords {kws_str!r}')
            kw_key = tuple(sorted(kws))
        prog_key = (shader, int(pass_str), kw_key)
        if prog_key in seen_programs:
            raise ValueError(f'cg-programs.txt line {lineno}: duplicate program declaration for {shader!r} pass {pass_str}')
        seen_programs.add(prog_key)
        for fname in (cols[4], cols[5]):
            rel = f'cg/{fname}'
            if not FLAT_CG_RE.fullmatch(rel):
                raise ValueError(f'cg-programs.txt line {lineno}: unsafe shader filename {fname!r}')
            declared.add(rel)
    if not saw_header:
        raise ValueError('cg-programs.txt: missing "radical-cg-programs 1" header')
    if not seen_programs:
        raise ValueError('cg-programs.txt: declares zero shader programs')
    return declared


def _make_deterministic_tar_gz(entries: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=buf, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode='w', format=tarfile.USTAR_FORMAT) as tf:
            for name, data in sorted(entries, key=lambda kv: kv[0]):
                if not _is_safe_rel_path(name):
                    raise ValueError(f'unsafe tar member path: {name!r}')
                info = tarfile.TarInfo(name=name)
                info.size = len(data)
                info.mtime = 0
                info.mode = 0o644
                info.uid = 0
                info.gid = 0
                info.uname = ''
                info.gname = ''
                tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def pack_t2d_aot_sources(repo: Path, signatures_path: Path) -> bytes:
    """Packs open-source T2D AOT inputs (Rewind signature library, InControl C# sources, gate.txt)."""
    sig = Path(signatures_path)
    if not sig.is_file():
        raise FileNotFoundError(f'Rewind signature library not found: {sig}')
    entries = [('signatures/unity-6000.0.60f1-windows-x64.sig', sig.read_bytes())]
    gate_path = Path(repo) / 'recovered' / 'gate.txt'
    if not gate_path.is_file():
        raise FileNotFoundError(f'Missing gate.txt: {gate_path}')
    entries.append(('gate.txt', gate_path.read_bytes()))
    ic_dir = Path(repo) / 'recovered' / 'incontrol'
    ic_files = sorted(ic_dir.glob('*.cs'))
    if not ic_files:
        raise FileNotFoundError(f'No InControl .cs files found in {ic_dir}')
    for f in ic_files:
        entries.append((f'incontrol/{f.name}', f.read_bytes()))
    return _make_deterministic_tar_gz(entries)


def pack_unity_6000_bundle(unity_runtime_dir: Path, *, expected_digests: dict[str, str] | None = None) -> bytes:
    """Verifies and packs the 9 pinned Unity 6000.0.60f1 engine modules into a deterministic tar.gz."""
    managed = Path(unity_runtime_dir) / 'Managed'
    if not managed.is_dir():
        managed = Path(unity_runtime_dir)
    unity_runtime.verify_modules(managed, expected_digests=expected_digests)
    entries = []
    for name in unity_runtime.UNITY_6000_MODULES:
        p = managed / name
        entries.append((f'unity-6000/{name}', p.read_bytes()))
    return _make_deterministic_tar_gz(entries)


def make_open_passes_doc(radical_sources: str, build_name: str = BUILD_NAME) -> dict:
    """Builds open-source passes.json directly from tools/atlas-repack/programs.py pinned SHA-256 digests."""
    pinned = programs_mod.PINNED.get(build_name)
    pinned_cg = programs_mod.PINNED_CG.get(build_name)
    if not pinned or not pinned_cg:
        raise ValueError(f'No pinned shader pass digests for {build_name!r}')
    items = []
    for name, kind, mask, prop in programs_mod.DECLARED:
        vs, ps = pinned[name]
        cg_vs, cg_ps = pinned_cg[name]
        items.append({
            'vs': vs,
            'ps': ps,
            'cg_vs': cg_vs,
            'cg_ps': cg_ps,
            'kind': kind,
            'mask': mask,
            'property': prop,
        })
    return {
        'format': 1,
        'build': build_name,
        'radical_sources': radical_sources,
        'passes': items,
    }


SITE_MARKER = '.radical-web-site'


def assemble_site(out_dir, radical_root, repo=REPO):
    """Stages the static browser UI + open-source JS/Python scripts (without web/base/)."""
    out = Path(out_dir)
    _check_safe_destination(out, required_markers=(SITE_MARKER, '.nojekyll'), repo=repo)
    radical_root = Path(radical_root).resolve()
    repo = Path(repo).resolve()

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = out.parent / f'.{out.name}.tmp-{secrets.token_hex(6)}'
    try:
        tmp_dir.mkdir(parents=False, exist_ok=False)
        web_dst = tmp_dir / 'web'
        web_dst.mkdir(parents=True, exist_ok=True)
        for item in sorted((repo / 'web').iterdir()):
            if item.name in ('base', '__pycache__', 'base-release.txt'):
                continue
            if item.is_file():
                _copy_file(item, web_dst / item.name)
        _copy_file(repo / 'tools' / 'web-aot' / 't2d_aot_wasm.mjs', web_dst / 't2d_aot_wasm.mjs')

        wb_root = radical_root / 'tools' / 'web-builder'
        for js in RADICAL_WEB_JS:
            _copy_file(wb_root / js, web_dst / js)
        _copy_file(wb_root / 'livearea.py', tmp_dir / 'tools' / 'web-builder' / 'livearea.py')
        _copy_file(wb_root / 'trp.py', tmp_dir / 'tools' / 'web-builder' / 'trp.py')
        _copy_file(wb_root / 'cg_jobs.py', tmp_dir / 'tools' / 'web-builder' / 'cg_jobs.py')

        # Pure-Python UnityPy + tpk_ar bundle for client-side cg-jobs.bin generation in Pyodide
        py_bundle_bytes, py_versions = python_bundle()
        py_dir = web_dst / 'py'
        py_dir.mkdir(parents=True, exist_ok=True)
        (py_dir / 'packages.zip').write_bytes(py_bundle_bytes)
        (py_dir / 'files.json').write_text(
            json.dumps({
                'files': [{
                    'path': 'packages.zip',
                    'size': len(py_bundle_bytes),
                    'sha256': _sha256_bytes(py_bundle_bytes),
                }],
                'packages': py_versions,
            }, indent=1) + '\n',
            encoding='utf-8',
        )

        # Radical pure-Python Unity asset scanners (persistent_calls + engine_classes)
        for name in ('unityfs.py', 'persistent_calls.py', 'engine_classes.py'):
            _copy_file(radical_root / 'tools' / 'recovered' / name, tmp_dir / 'tools' / 'recovered' / name)

        _copy_file(repo / 'recovered' / 'game-pack.json', tmp_dir / 'recovered' / 'game-pack.json')
        _copy_file(repo / 'tools' / 'port.py', tmp_dir / 'tools' / 'port.py')
        _copy_file(repo / 'tools' / 't2d_livearea.py', tmp_dir / 'tools' / 't2d_livearea.py')
        _copy_file(repo / 'tools' / 't2d_trophies.py', tmp_dir / 'tools' / 't2d_trophies.py')
        for name in ATLAS_SCRIPTS:
            _copy_file(repo / 'tools' / 'atlas-repack' / name, tmp_dir / 'tools' / 'atlas-repack' / name)
        _copy_file(radical_root / 'tools' / 'texture-pack' / 'manifest.py',
                   tmp_dir / 'tools' / 'texture-pack' / 'manifest.py')

        (tmp_dir / 'index.html').write_text(
            '<!doctype html><meta http-equiv="refresh" content="0; url=web/">\n', encoding='utf-8'
        )
        (tmp_dir / '.nojekyll').write_text('', encoding='utf-8')
        (tmp_dir / SITE_MARKER).write_text('t2d-radical-web-site\n', encoding='utf-8')
        _replace_dir_atomically(tmp_dir, out)
        tmp_dir = None
    finally:
        if tmp_dir is not None and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
    return out


def stage_open_base(
    base_dir,
    *,
    radical_root,
    aot_toolchain_dir,
    t2d_aot_wasm_dir,
    unity_runtime_dir,
    schemas_dir,
    scenes_path,
    signatures_path,
    version=None,
    repo=REPO,
    pin_path=None,
    unity_module_digests=None,
):
    """Builds a zero-encryption format-3 web/base/ directory."""
    base = Path(base_dir)
    _check_safe_destination(base, required_markers=('base-manifest.json', 'param.sfo'), repo=repo)
    radical_root = Path(radical_root).resolve()
    repo = Path(repo).resolve()
    export_base, radical_livearea, export_builtin_cg, _cg_jobs = _load_radical_web_builder(radical_root)

    pin = load_aot_toolchain_pin(pin_path)
    tc_dir = Path(aot_toolchain_dir)
    wasm_fw = Path(t2d_aot_wasm_dir) / 'wwwroot' / '_framework'
    if not wasm_fw.is_dir():
        wasm_fw = Path(t2d_aot_wasm_dir) / '_framework'
    if not (wasm_fw / 'dotnet.js').is_file():
        raise FileNotFoundError(f'Missing published T2dAotWasm _framework/dotnet.js under {t2d_aot_wasm_dir}')

    scenes_p = Path(scenes_path)
    if not scenes_p.is_file():
        raise FileNotFoundError(f'Missing scenes.json: {scenes_p}')

    ver = version if version is not None else git_version(repo)
    radical_sources = export_base._radical_sources_digest(radical_root)

    gp_doc = json.loads((repo / 'recovered' / 'game-pack.json').read_text(encoding='utf-8'))
    vita_cfg = gp_doc['vita']
    gp_ns = SimpleNamespace(
        name=gp_doc['name'],
        vita=SimpleNamespace(
            title_id=vita_cfg['title_id'],
            title=vita_cfg['title'],
            short_title=vita_cfg.get('short_title'),
            platform=vita_cfg['platform'],
            cg_programs=vita_cfg.get('cg_programs'),
            env=vita_cfg.get('env'),
        ),
    )

    param_sfo = export_base.make_param_sfo(
        TITLE,
        TITLE_ID,
        short_title=SHORT_TITLE,
        extended_memory=True,
    )
    radical_game_txt = export_base.make_packaged_game_txt(
        gp_ns,
        layout='app0',
        texture_pack_rel=TEXTURE_PACK_REL,
    )
    passes_doc = make_open_passes_doc(radical_sources, BUILD_NAME)
    builtin_cg_doc = export_builtin_cg.extract_builtin_cg(radical_root)
    sources_gz = pack_t2d_aot_sources(repo, Path(signatures_path))
    unity_gz = pack_unity_6000_bundle(Path(unity_runtime_dir), expected_digests=unity_module_digests)

    base.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = base.parent / f'.{base.name}.tmp-{secrets.token_hex(6)}'
    try:
        tmp_dir.mkdir(parents=False, exist_ok=False)
        files_list = []

        def write_entry(rel: str, data: bytes):
            if not _is_safe_rel_path(rel):
                raise ValueError(f'unsafe relative path: {rel!r}')
            dst = tmp_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            files_list.append({
                'path': rel,
                'size': len(data),
                'sha256': _sha256_bytes(data),
            })

        write_entry('param.sfo', param_sfo)
        write_entry('template.xml', radical_livearea.TEMPLATE_XML.encode('utf-8'))
        write_entry('radical-game.txt', radical_game_txt)
        write_entry('version.txt', (ver + '\n').encode('utf-8'))
        write_entry('game-pack.json', (repo / 'recovered' / 'game-pack.json').read_bytes())
        write_entry('scenes.json', scenes_p.read_bytes())
        write_entry('passes.json', (json.dumps(passes_doc, indent=2) + '\n').encode('utf-8'))
        write_entry('builtin-cg.json', (json.dumps(builtin_cg_doc, separators=(',', ':')) + '\n').encode('utf-8'))

        # Type-tree schemas
        schemas_p = Path(schemas_dir)
        for sv in SCHEMAS:
            sp = schemas_p / f'{sv}.bin'
            if not sp.is_file():
                raise FileNotFoundError(f'Missing type-tree schema {sp}')
            write_entry(f'typetrees/{sv}.bin', sp.read_bytes())

        # Declared Cg programs from recovered/cg/
        cg_dir = repo / 'recovered' / 'cg'
        cg_manifest_bytes = (cg_dir / 'cg-programs.txt').read_bytes()
        declared_cg = parse_cg_programs_manifest(cg_manifest_bytes.decode('utf-8'))
        write_entry('cg/cg-programs.txt', cg_manifest_bytes)
        for rel in sorted(declared_cg):
            src_cg = cg_dir / rel.split('/', 1)[1]
            if not src_cg.is_file():
                raise FileNotFoundError(f'Missing declared Cg program {src_cg}')
            write_entry(rel, src_cg.read_bytes())

        # Deterministic AOT archives
        write_entry('aot/sources.tar.gz', sources_gz)
        write_entry('aot/unity-6000.tar.gz', unity_gz)

        # Pinned open-source Radical AOT toolchain artifacts (size + SHA-256 verified)
        for dst_name, spec in sorted(pin['artifacts'].items()):
            src_art = tc_dir / spec['asset']
            if not src_art.is_file():
                raise FileNotFoundError(f'Missing AOT toolchain asset {src_art}')
            blob = src_art.read_bytes()
            if len(blob) != spec['size'] or _sha256_bytes(blob) != spec['sha256']:
                raise ValueError(
                    f'AOT toolchain asset {src_art} digest mismatch: '
                    f'size={len(blob)} (want {spec["size"]}), sha256={_sha256_bytes(blob)} (want {spec["sha256"]})'
                )
            write_entry(f'aot/{dst_name}', blob)

        # Published .NET 11 Browser WASM runtime (flat .js / .wasm only; skip .br/.gz/.map/.json)
        fw_count = 0
        for p in sorted(wasm_fw.iterdir()):
            if not p.is_file() or _is_link_or_reparse(p):
                continue
            if p.suffix not in ('.js', '.wasm'):
                continue
            write_entry(f'aot/t2d-aot-wasm/_framework/{p.name}', p.read_bytes())
            fw_count += 1
        if fw_count == 0:
            raise ValueError(f'No .js/.wasm files found in {wasm_fw}')

        files_list.sort(key=lambda e: e['path'])
        llvm_pin = pin['artifacts']['llvm.wasm.gz']
        manifest = {
            'format': 3,
            'aot_mode': 'browser',
            'aot_backend': 'dn2cpp',
            'layout': 'app0',
            'title_id': TITLE_ID,
            'build': BUILD_NAME,
            'provenance': {
                'radical_sources': radical_sources,
            },
            'aot_toolchain': {
                'repo': pin['repo'],
                'tag': pin['tag'],
                'sdk_variant': pin['sdk_variant'],
                'llvm_uncompressed': {
                    'size': llvm_pin['uncompressed_size'],
                    'sha256': llvm_pin['uncompressed_sha256'],
                },
            },
            'web': {
                'version': ver,
            },
            'files': files_list,
        }
        (tmp_dir / 'base-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
        validate_base_dir(tmp_dir, radical_root=radical_root)
        _replace_dir_atomically(tmp_dir, base)
        tmp_dir = None
        return manifest
    finally:
        if tmp_dir is not None and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


def validate_base_dir(base_dir, radical_root=None):
    """Validates a staged format-3 open-source web/base/ directory fail-closed."""
    base = Path(base_dir)
    manifest_path = base / 'base-manifest.json'
    if not manifest_path.is_file():
        raise ValueError(f'{base}: missing base-manifest.json')
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    except ValueError as exc:
        raise ValueError(f'{manifest_path}: invalid JSON: {exc}') from None

    if manifest.get('format') != 3 or manifest.get('aot_mode') != 'browser':
        raise ValueError(f'{manifest_path}: expected format 3 with aot_mode="browser"')
    if 'encryption' in manifest:
        raise ValueError(f'{manifest_path}: must not declare encryption')
    if manifest.get('aot_backend') != 'dn2cpp':
        raise ValueError(f'{manifest_path}: expected aot_backend="dn2cpp"')
    if manifest.get('title_id') != TITLE_ID:
        raise ValueError(f'{manifest_path}: unexpected title_id {manifest.get("title_id")!r}')
    prov = manifest.get('provenance') or {}
    if not isinstance(prov.get('radical_sources'), str) or not SHA256_RE.fullmatch(prov['radical_sources']):
        raise ValueError(f'{manifest_path}: missing valid provenance.radical_sources')
    tc = manifest.get('aot_toolchain') or {}
    uncomp = tc.get('llvm_uncompressed') or {}
    if (not isinstance(uncomp.get('size'), int) or uncomp['size'] <= 0
            or not isinstance(uncomp.get('sha256'), str) or not SHA256_RE.fullmatch(uncomp['sha256'])):
        raise ValueError(f'{manifest_path}: missing valid aot_toolchain.llvm_uncompressed')

    entries = manifest.get('files')
    if not isinstance(entries, list) or not entries:
        raise ValueError(f'{manifest_path}: missing files list')

    by_path = {}
    seen_lower = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f'{manifest_path}: non-object file entry')
        if 'encrypted' in entry:
            raise ValueError(f'{manifest_path}: must not contain encrypted entry {entry.get("path")!r}')
        rel = entry.get('path')
        size = entry.get('size')
        sha = entry.get('sha256')
        if not _is_safe_rel_path(rel) or rel == 'base-manifest.json':
            raise ValueError(f'{manifest_path}: unsafe or reserved path {rel!r}')
        low = rel.lower()
        if low in seen_lower:
            raise ValueError(f'{manifest_path}: duplicate file entry {rel!r}')
        seen_lower.add(low)
        if not isinstance(size, int) or size < 0 or not isinstance(sha, str) or not SHA256_RE.fullmatch(sha):
            raise ValueError(f'{manifest_path}: invalid size/sha256 for {rel!r}')
        bname = low.rsplit('/', 1)[-1]
        if low.endswith('.enc') or low.startswith('il2cpp_data/') or bname in FORBIDDEN_BASENAMES:
            raise ValueError(f'{manifest_path}: forbidden game-derived path {rel!r}')
        if rel.lower().endswith(('.png', '.trp')):
            raise ValueError(f'{manifest_path}: must not contain LiveArea/trophy binary {rel!r}')
        if rel not in ALLOWED_EXACT_BASE_PATHS and not FLAT_CG_RE.fullmatch(rel) and not FLAT_FW_RE.fullmatch(rel):
            raise ValueError(f'{manifest_path}: unlisted path {rel!r}')
        by_path[rel] = (size, sha)

    missing = sorted(ALLOWED_EXACT_BASE_PATHS - set(by_path))
    if missing:
        raise ValueError(f'{manifest_path}: missing required files: {", ".join(missing)}')
    if 'aot/t2d-aot-wasm/_framework/dotnet.js' not in by_path:
        raise ValueError(f'{manifest_path}: missing aot/t2d-aot-wasm/_framework/dotnet.js')

    actual_files = set()
    for p in base.rglob('*'):
        if _is_link_or_reparse(p):
            raise ValueError(f'{p}: symlinks/reparse points are not allowed in web base')
        st = os.lstat(p)
        if stat.S_ISDIR(st.st_mode):
            continue
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f'{p}: non-regular file in web base')
        rel = p.relative_to(base).as_posix()
        if not _is_safe_rel_path(rel):
            raise ValueError(f'{p}: unsafe relative path {rel!r}')
        actual_files.add(rel)

    expected_files = set(by_path) | {'base-manifest.json'}
    extra = sorted(actual_files - expected_files)
    if extra:
        raise ValueError(f'{base}: unexpected files not listed in base-manifest.json: {", ".join(extra)}')
    absent = sorted(expected_files - actual_files)
    if absent:
        raise ValueError(f'{base}: files missing on disk: {", ".join(absent)}')

    for rel, (want_size, want_sha) in sorted(by_path.items()):
        p = base / rel
        if p.stat().st_size != want_size:
            raise ValueError(f'{p}: size {p.stat().st_size} != manifest {want_size}')
        got_sha = _sha256_file(p)
        if got_sha != want_sha:
            raise ValueError(f'{p}: sha256 {got_sha} != manifest {want_sha}')

    # Validate builtin-cg.json (using Radical's cg_jobs parser when available)
    builtin_cg_path = base / 'builtin-cg.json'
    if radical_root is not None:
        _eb, _la, _ebc, rad_cg_jobs = _load_radical_web_builder(radical_root)
        try:
            builtin_cg_cat = rad_cg_jobs.load_builtin_cg(builtin_cg_path)
            if not builtin_cg_cat.programs:
                raise ValueError('builtin-cg.json declares zero programs')
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError, rad_cg_jobs.CgJobsError) as exc:
            raise ValueError(f'{builtin_cg_path}: invalid builtin-cg.json ({exc})') from None
    else:
        try:
            bcg_doc = json.loads(builtin_cg_path.read_text(encoding='utf-8'))
            if not isinstance(bcg_doc, dict) or bcg_doc.get('format') != 1 or not bcg_doc.get('programs'):
                raise ValueError('expected format 1 with non-empty programs list')
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError(f'{builtin_cg_path}: invalid builtin-cg.json ({exc})') from None

    # Validate cg/*.cg files match cg/cg-programs.txt strictly (and run Radical's parser when available)
    cg_manifest_path = base / 'cg' / 'cg-programs.txt'
    declared_cg = parse_cg_programs_manifest(cg_manifest_path.read_text(encoding='utf-8'))
    if radical_root is not None:
        import importlib.util
        pack_py = Path(radical_root) / 'tools' / 'recovered' / 'pack.py'
        if pack_py.is_file():
            spec = importlib.util.spec_from_file_location('_radical_pack_cg_check', pack_py)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            try:
                mod.cg_program_files(cg_manifest_path, where='base/cg/cg-programs.txt')
            except mod.PackError as exc:
                raise ValueError(str(exc)) from None
    manifest_cg = {p for p in by_path if FLAT_CG_RE.fullmatch(p)}
    if manifest_cg != declared_cg:
        raise ValueError(
            f'{base}: shader files do not match cg-programs.txt '
            f'(extra={sorted(manifest_cg - declared_cg)}, missing={sorted(declared_cg - manifest_cg)})'
        )

    return manifest


def _serve(site_dir, host='127.0.0.1', port_num=8080):
    class _NoCacheHandler(http.server.SimpleHTTPRequestHandler):
        def end_headers(self):
            self.send_header('Cache-Control', 'no-store')
            super().end_headers()

    handler = functools.partial(_NoCacheHandler, directory=str(site_dir))
    server = http.server.ThreadingHTTPServer((host, port_num), handler)
    print(f'Serving {site_dir} at http://{host}:{port_num}/web/ (Ctrl+C to stop)', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nStopped.', flush=True)
    finally:
        server.server_close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--assemble-site', metavar='SITE_DIR', help='stage clean static UI/scripts into SITE_DIR')
    ap.add_argument('--stage-open-base', metavar='BASE_DIR', help='build format-3 open-source web/base/ into BASE_DIR')
    ap.add_argument('--verify-base', metavar='BASE_DIR', help='validate a staged format-3 web/base/ directory')
    ap.add_argument('--radical', help='Radical checkout')
    ap.add_argument('--vita-port', help='t2d-no-fate-vita checkout (for scenes.json and .sig)')
    ap.add_argument('--scenes', help='path to scenes.json')
    ap.add_argument('--signatures', help='path to unity-6000.0.60f1-windows-x64.sig')
    ap.add_argument('--schemas', help='directory containing 6000.0.60f1.bin and 6000.0.51f1.bin')
    ap.add_argument('--aot-toolchain-dir', help='directory containing pinned aot-toolchain-v1 assets')
    ap.add_argument('--t2d-aot-wasm-dir', help='published T2dAotWasm directory containing wwwroot/_framework')
    ap.add_argument('--unity-runtime-dir', help='directory containing Unity 6000.0.60f1 Managed/*.dll')
    ap.add_argument('--version', help='override version string written to version.txt')
    ap.add_argument('--out', default=str(DEFAULT_OUT), help='site directory for --serve (default work/web-site)')
    ap.add_argument('--serve', nargs='?', const=8080, type=int, metavar='PORT', help='serve site locally')
    a = ap.parse_args()

    if a.verify_base:
        rad = None
        if a.radical:
            rad = Path(a.radical).resolve()
        else:
            try:
                rad = locate.radical(needs=('web_builder',), exe=False)
            except SystemExit:
                rad = None
        try:
            manifest = validate_base_dir(a.verify_base, radical_root=rad)
        except (OSError, ValueError) as exc:
            sys.exit(f'invalid web base {a.verify_base}: {exc}')
        print(
            f'Verified open-source base {a.verify_base}: {len(manifest["files"])} files '
            f'(format {manifest["format"]}, title {manifest["title_id"]}, backend {manifest["aot_backend"]})',
            flush=True,
        )
        return

    radical = locate.radical(root=a.radical, needs=('pipeline', 'vita_target', 'texture_pack', 'web_builder'), exe=False)

    if a.assemble_site:
        assemble_site(a.assemble_site, radical_root=radical)
        print(f'Assembled clean open-source site UI into {a.assemble_site}', flush=True)

    if a.stage_open_base:
        missing_opts = [
            flag for flag, val in (
                ('--aot-toolchain-dir', a.aot_toolchain_dir),
                ('--t2d-aot-wasm-dir', a.t2d_aot_wasm_dir),
                ('--unity-runtime-dir', a.unity_runtime_dir),
            ) if not val
        ]
        if missing_opts:
            sys.exit(f'--stage-open-base requires {", ".join(missing_opts)}')
        vita_port_dir = port.vita_port(a.vita_port)
        scenes = Path(a.scenes) if a.scenes else vita_port_dir / 'tools' / 'downgrade' / 'atlas' / 'scenes.json'
        sigs = Path(a.signatures) if a.signatures else vita_port_dir / 'tools' / 'rewind' / 'signatures' / 'unity-6000.0.60f1-windows-x64.sig'
        schemas = Path(a.schemas) if a.schemas else radical / 'work' / 'typetrees'
        manifest = stage_open_base(
            a.stage_open_base,
            radical_root=radical,
            aot_toolchain_dir=a.aot_toolchain_dir,
            t2d_aot_wasm_dir=a.t2d_aot_wasm_dir,
            unity_runtime_dir=a.unity_runtime_dir,
            schemas_dir=schemas,
            scenes_path=scenes,
            signatures_path=sigs,
            version=a.version,
        )
        print(
            f'Staged open-source base into {a.stage_open_base}: {len(manifest["files"])} files '
            f'(format {manifest["format"]}, title {manifest["title_id"]})',
            flush=True,
        )

    if a.serve is not None:
        _serve(a.assemble_site or a.out, port_num=a.serve)


if __name__ == '__main__':
    main()
