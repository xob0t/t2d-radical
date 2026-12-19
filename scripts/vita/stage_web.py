"""Stages the T2D browser VPK builder (web/) with provenance-verified Vita base files into work/web-site/.

Uses Radical's generic tools/web-builder/export_base.py (web_builder API 3) to verify the VPK stage's full
provenance chain (vpk -> package -> build-info.json, VPK SHA-256, game pack digest, Radical source digest,
and param.sfo TITLE_ID), export eboot.bin, param.sfo, il2cpp_data/, type-tree schemas, app0:/ radical-game.txt
and base-manifest.json, and then adds T2D's verified frame table (bound to the same recover provenance record),
verified shader pass declarations (probed via radical.exe --probe programs on the same Radical checkout),
scenes.json, and static web assets.

Usage:
  python -I scripts/vita/stage_web.py [--out work/web-site] [--vpk <radical_vita_game.vpk>]
      [--asm <recover stage>/assemblies/Assembly-CSharp.dll] [--game <T2D folder>]
      [--radical <Radical checkout>] [--schemas <radical>/work/typetrees]
      [--scenes <t2d-no-fate-vita>/tools/downgrade/atlas/scenes.json] [--serve [PORT]]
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
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / 'scripts'))
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(REPO / 'tools' / 'atlas-repack'))

import frametable  # noqa: E402
import locate  # noqa: E402
import port  # noqa: E402
import programs as programs_mod  # noqa: E402
import provenance  # noqa: E402

DEFAULT_OUT = REPO / 'work' / 'web-site'
DEFAULT_BUNDLE = REPO / 'work' / 'web-base' / 't2d-web-base.tar.gz'
SCHEMAS = ('6000.0.60f1', '6000.0.51f1')
TEXTURE_PACK_REL = 'texture-pack-f8/manifest.bin'
ATLAS_SCRIPTS = ('packs.py', 'pack.py')
TITLE_ID = 'TNFR00001'
REL_PATH_RE = re.compile(r'^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$')
SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
REQUIRED_CORE_BASE_FILES = frozenset((
    'eboot.bin',
    'param.sfo',
    'template.xml',
    'radical-game.txt',
    'version.txt',
    'typetrees/6000.0.60f1.bin',
    'typetrees/6000.0.51f1.bin',
    'frametable.json.gz',
    'scenes.json',
    'passes.json',
    'cg/cg-programs.txt',  # T2D's Cg programs (vita.cg_programs); web/app.js refuses a base without them
))
REQUIRED_IL2CPP_BASE_FILES = frozenset((
    'il2cpp_data/Metadata/global-metadata.dat',
    'il2cpp_data/Resources/mscorlib.dll-resources.dat',
))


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


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _load_radical_web_builder(radical_root):
    wb_dir = Path(radical_root) / 'tools' / 'web-builder'
    if str(wb_dir) not in sys.path:
        sys.path.insert(0, str(wb_dir))
    import export_base
    import livearea as radical_livearea
    return export_base, radical_livearea


def serialize_passes(build_name, passes, radical_sources=None):
    return {
        'format': 1,
        'build': build_name,
        'radical_sources': radical_sources,
        'passes': [
            {
                'vs': vs.hex(),
                'ps': ps.hex(),
                'cg_vs': cg_vs.hex(),
                'cg_ps': cg_ps.hex(),
                'kind': kind,
                'mask': mask,
                'property': prop,
            }
            for vs, ps, cg_vs, cg_ps, kind, mask, prop in passes
        ],
    }


def stage_site(out_dir, vpk_path, asm_bytes, recover_record_path, build_name, passes, scenes_path, schemas_dir,
               radical_root, version=None, repo=REPO, require_current_radical=True, pack_env=None, pack_dir=None,
               recover_record_sha256=None):
    """Validates all inputs and atomically stages the complete browser builder site into `out_dir`."""
    export_base, radical_livearea = _load_radical_web_builder(radical_root)
    radical_root = Path(radical_root).resolve()
    scenes_path = Path(scenes_path)
    if not scenes_path.is_file():
        raise FileNotFoundError(f'scenes.json not found: {scenes_path}')

    # Validate output path is a strict descendant of repo/work and overlaps no inputs BEFORE touching disk.
    work_root = Path(repo) / 'work'
    vpk_p = Path(vpk_path)
    forbidden = [vpk_p, vpk_p.parent, vpk_p.parent.parent, scenes_path, Path(schemas_dir)]
    if recover_record_path is not None:
        rec_p = Path(recover_record_path)
        forbidden.extend([rec_p, rec_p.parent])
    out = export_base.strict_inside_work(out_dir, work_root, forbidden_roots=forbidden)

    # Require the recover provenance SHA-256 captured atomically when Assembly-CSharp.dll was verified.
    if recover_record_sha256 is None:
        raise export_base.ExportError('missing recover_record_sha256 from assembly verification')
    if not isinstance(recover_record_sha256, str) or len(recover_record_sha256) != 64:
        raise export_base.ExportError(f'invalid recover_record_sha256: {recover_record_sha256!r}')

    # Read and validate frame table before staging.
    table = frametable.read(asm_bytes, log=lambda *_a: None)
    if table['problems']:
        raise ValueError(f'Frame table has {len(table["problems"])} problems (first: {table["problems"][0]})')
    ft_json = json.dumps(table, separators=(',', ':')).encode('utf-8')
    ver = version if version is not None else git_version(repo)

    def populate(tmp_dir):
        web_src = Path(repo) / 'web'
        web_dst = tmp_dir / 'web'
        web_dst.mkdir(parents=True, exist_ok=True)
        for item in sorted(web_src.iterdir()):
            if item.name == 'base' or item.name == '__pycache__':
                continue
            if item.is_file():
                _copy_file(item, web_dst / item.name)

        # Generic browser runtime assets from Radical tools/web-builder
        wb_root = radical_root / 'tools' / 'web-builder'
        _copy_file(wb_root / 'zip_stream.js', web_dst / 'zip_stream.js')
        _copy_file(wb_root / 'worker_helpers.js', web_dst / 'worker_helpers.js')
        _copy_file(wb_root / 'livearea.py', tmp_dir / 'tools' / 'web-builder' / 'livearea.py')
        _copy_file(wb_root / 'trp.py', tmp_dir / 'tools' / 'web-builder' / 'trp.py')
        template_bytes = radical_livearea.TEMPLATE_XML.encode('utf-8')

        # Port + engine Python modules imported by web/worker.js
        _copy_file(Path(repo) / 'recovered' / 'game-pack.json', tmp_dir / 'recovered' / 'game-pack.json')
        _copy_file(Path(repo) / 'tools' / 'port.py', tmp_dir / 'tools' / 'port.py')
        _copy_file(Path(repo) / 'tools' / 't2d_livearea.py', tmp_dir / 'tools' / 't2d_livearea.py')
        _copy_file(Path(repo) / 'tools' / 't2d_trophies.py', tmp_dir / 'tools' / 't2d_trophies.py')
        for name in ATLAS_SCRIPTS:
            _copy_file(Path(repo) / 'tools' / 'atlas-repack' / name, tmp_dir / 'tools' / 'atlas-repack' / name)
        _copy_file(radical_root / 'tools' / 'texture-pack' / 'manifest.py',
                   tmp_dir / 'tools' / 'texture-pack' / 'manifest.py')

        # Provenance-verified Vita base export from Radical
        base_dir = web_dst / 'base'
        base_manifest = export_base.export_web_base(
            Path(pack_dir) if pack_dir is not None else Path(repo) / 'recovered',
            vpk_p,
            build_name,
            schemas_dir,
            SCHEMAS,
            base_dir,
            radical_root=radical_root,
            texture_pack_rel=TEXTURE_PACK_REL,
            version=ver,
            require_current_radical=require_current_radical,
            layout='app0',
            env=pack_env,
        )

        # Bind the recovered Assembly-CSharp.dll frame table to the exact same recover stage as the VPK.
        vpk_recover = base_manifest['provenance'].get('recover_provenance_sha256')
        if not isinstance(vpk_recover, str) or len(vpk_recover) != 64:
            raise export_base.ExportError('VPK provenance is missing recover_provenance_sha256')
        if vpk_recover != recover_record_sha256:
            raise export_base.ExportError(
                f'recover provenance mismatch: VPK was built from recover {vpk_recover[:12]}..., '
                f'but Assembly-CSharp.dll came from {recover_record_sha256[:12]}...'
            )

        # Write T2D-specific staged metadata + LiveArea template under base/ and include all of them
        # in base-manifest.json so the browser verifies every downloaded file against one pinned snapshot.
        def record_base_file(rel_path, data):
            dst = base_dir / rel_path
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            base_manifest['files'].append({
                'path': rel_path,
                'size': len(data),
                'sha256': hashlib.sha256(data).hexdigest(),
            })

        gz_buf = gzip.compress(ft_json, mtime=0)
        record_base_file('frametable.json.gz', gz_buf)
        record_base_file('scenes.json', scenes_path.read_bytes())
        passes_doc = serialize_passes(build_name, passes, base_manifest['provenance'].get('radical_sources'))
        record_base_file('passes.json', (json.dumps(passes_doc, indent=2) + '\n').encode('utf-8'))
        record_base_file('template.xml', template_bytes)
        (base_dir / 'base-manifest.json').write_text(json.dumps(base_manifest, indent=2) + '\n', encoding='utf-8')

        (tmp_dir / 'index.html').write_text(
            '<!doctype html><meta http-equiv="refresh" content="0; url=web/">\n', encoding='utf-8'
        )
        (tmp_dir / '.nojekyll').write_text('', encoding='utf-8')
        return base_manifest

    base_manifest = export_base.stage_into_temp_and_swap(out, populate)
    files = [p for p in out.rglob('*') if p.is_file()]
    return {
        'out': str(out),
        'files': len(files),
        'bytes': sum(p.stat().st_size for p in files),
        'frametable_rows': table['rows'],
        'passes': len(passes),
        'title_id': base_manifest['title_id'],
        'aot_backend': base_manifest.get('aot_backend', 'il2cpp'),
        'version': ver,
    }


def _is_safe_rel_path(rel):
    return (
        isinstance(rel, str)
        and bool(REL_PATH_RE.fullmatch(rel))
        and '..' not in rel.split('/')
        and '.' not in rel.split('/')
    )


def _replace_dir_atomically(tmp_dir, dst_dir):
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


def validate_base_dir(base_dir, require_dn2cpp=False):
    """Validates a staged `web/base/` directory against its pinned `base-manifest.json`.

    Verifies exact file inventory (no missing or unexpected files), every file's size and SHA-256,
    TITLE_ID, backend consistency, and zero `il2cpp_data/` entries for `dn2cpp` builds.
    """
    base = Path(base_dir)
    manifest_path = base / 'base-manifest.json'
    if not manifest_path.is_file():
        raise ValueError(f'{base}: missing base-manifest.json')
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    except ValueError as exc:
        raise ValueError(f'{manifest_path}: invalid JSON: {exc}') from None

    if manifest.get('format') != 1:
        raise ValueError(f'{manifest_path}: unsupported format {manifest.get("format")!r}')
    if manifest.get('title_id') != TITLE_ID:
        raise ValueError(f'{manifest_path}: unexpected title_id {manifest.get("title_id")!r} (expected {TITLE_ID!r})')
    backend = manifest.get('aot_backend', 'il2cpp')
    if backend not in ('il2cpp', 'dn2cpp'):
        raise ValueError(f'{manifest_path}: invalid aot_backend {backend!r}')
    if require_dn2cpp and backend != 'dn2cpp':
        raise ValueError(f'{manifest_path}: expected aot_backend="dn2cpp", got {backend!r}')

    entries = manifest.get('files')
    if not isinstance(entries, list) or not entries:
        raise ValueError(f'{manifest_path}: missing files list')

    by_path = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f'{manifest_path}: non-object file entry')
        rel = entry.get('path')
        size = entry.get('size')
        sha = entry.get('sha256')
        if not _is_safe_rel_path(rel) or rel == 'base-manifest.json':
            raise ValueError(f'{manifest_path}: unsafe or reserved file path {rel!r}')
        if rel in by_path:
            raise ValueError(f'{manifest_path}: duplicate file entry {rel!r}')
        if not isinstance(size, int) or size < 0 or not isinstance(sha, str) or not SHA256_RE.fullmatch(sha):
            raise ValueError(f'{manifest_path}: invalid size/sha256 for {rel!r}')
        if backend == 'dn2cpp' and rel.startswith('il2cpp_data/'):
            raise ValueError(f'{manifest_path}: dn2cpp base must not contain {rel!r}')
        if rel.lower().endswith(('.png', '.trp')):
            raise ValueError(f'{manifest_path}: web base must not contain game-derived LiveArea/trophy asset {rel!r}')
        by_path[rel] = (size, sha)

    required = set(REQUIRED_CORE_BASE_FILES)
    if backend == 'il2cpp':
        required |= REQUIRED_IL2CPP_BASE_FILES
    missing = sorted(required - set(by_path))
    if missing:
        raise ValueError(f'{manifest_path}: missing required base files: {", ".join(missing)}')

    actual_files = set()
    for p in base.rglob('*'):
        st = os.lstat(p)
        if stat.S_ISLNK(st.st_mode):
            raise ValueError(f'{p}: symlinks are not allowed in web base')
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
        raise ValueError(f'{base}: files listed in base-manifest.json are missing on disk: {", ".join(absent)}')

    for rel, (want_size, want_sha) in sorted(by_path.items()):
        p = base / rel
        raw_size = p.stat().st_size
        if raw_size != want_size:
            raise ValueError(f'{base / rel}: size {raw_size} != manifest {want_size}')
        got_sha = _sha256_file(p)
        if got_sha != want_sha:
            raise ValueError(f'{base / rel}: sha256 {got_sha} != manifest {want_sha}')

    return manifest


def pack_base_bundle(base_dir, bundle_path, require_dn2cpp=False):
    """Validates `base_dir` and packs it deterministically into `<bundle_path>` (.tar.gz) plus `<bundle_path>.sha256`."""
    base = Path(base_dir)
    manifest = validate_base_dir(base, require_dn2cpp=require_dn2cpp)
    if manifest.get('aot_backend') == 'dn2cpp' and not any(
            e['path'] == 'shader-cache.bin' and e['size'] > 0 for e in manifest['files']):
        raise ValueError("release bundle needs shader-cache.bin; rebuild with --precompile-shaders --precompile-backend psp2cgc")
    out = Path(bundle_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    rel_paths = sorted([entry['path'] for entry in manifest['files']] + ['base-manifest.json'])
    tmp_out = out.parent / f'.{out.name}.tmp-{secrets.token_hex(6)}'
    try:
        with open(tmp_out, 'wb') as raw_fh:
            with gzip.GzipFile(filename='', mode='wb', fileobj=raw_fh, mtime=0) as gz_fh:
                with tarfile.open(fileobj=gz_fh, mode='w', format=tarfile.USTAR_FORMAT) as tf:
                    for rel in rel_paths:
                        data = (base / rel).read_bytes()
                        info = tarfile.TarInfo(name=rel)
                        info.size = len(data)
                        info.mtime = 0
                        info.mode = 0o644
                        info.uid = 0
                        info.gid = 0
                        info.uname = ''
                        info.gname = ''
                        tf.addfile(info, io.BytesIO(data))
        os.replace(tmp_out, out)
    except BaseException:
        if tmp_out.exists():
            tmp_out.unlink()
        raise

    digest = _sha256_file(out)
    sha_path = Path(str(out) + '.sha256')
    sha_path.write_text(f'{digest}  {out.name}\n', encoding='utf-8')
    return {
        'bundle': str(out),
        'sha256_file': str(sha_path),
        'sha256': digest,
        'size': out.stat().st_size,
        'files': len(rel_paths),
        'aot_backend': manifest.get('aot_backend', 'il2cpp'),
        'title_id': manifest['title_id'],
    }


def parse_sha256_file(sha256_path):
    """Parses a `<64-hex>  <filename>` checksum sidecar file and returns the lowercase SHA-256 hex digest."""
    lines = [ln.strip() for ln in Path(sha256_path).read_text(encoding='utf-8').splitlines() if ln.strip()]
    if len(lines) != 1:
        raise ValueError(f'{sha256_path}: expected 1 checksum line, got {len(lines)}')
    token = lines[0].split()[0].lower()
    if not SHA256_RE.fullmatch(token):
        raise ValueError(f'{sha256_path}: invalid SHA-256 digest {token!r}')
    return token


def verify_and_extract_base_bundle(bundle_path, dest_dir, expected_sha256=None, sha256_file=None,
                                   require_dn2cpp=False):
    """Verifies a release `t2d-web-base.tar.gz` bundle and atomically extracts it into `dest_dir`."""
    bundle = Path(bundle_path)
    if not bundle.is_file():
        raise ValueError(f'bundle not found: {bundle}')
    want_sha = expected_sha256.lower() if expected_sha256 else None
    if sha256_file is not None:
        file_sha = parse_sha256_file(sha256_file)
        if want_sha and want_sha != file_sha:
            raise ValueError(f'expected_sha256 ({want_sha}) disagrees with {sha256_file} ({file_sha})')
        want_sha = file_sha
    if want_sha is not None:
        if not SHA256_RE.fullmatch(want_sha):
            raise ValueError(f'invalid expected_sha256: {want_sha!r}')
        got_sha = _sha256_file(bundle)
        if got_sha != want_sha:
            raise ValueError(f'{bundle}: sha256 {got_sha} != expected {want_sha}')

    dest = Path(dest_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = dest.parent / f'.{dest.name}.tmp-{secrets.token_hex(6)}'
    try:
        tmp_dir.mkdir(parents=False, exist_ok=False)
        seen = set()
        with tarfile.open(bundle, mode='r:gz') as tf:
            for member in tf.getmembers():
                if member.isdir():
                    continue
                if not member.isreg() or member.issym() or member.islnk():
                    raise ValueError(f'{bundle}: non-regular archive member {member.name!r}')
                # Strip at most one leading "./" prefix (never lstrip('./'), which would turn "./../../x" into "x").
                name = member.name[2:] if member.name.startswith('./') else member.name
                if not _is_safe_rel_path(name):
                    raise ValueError(f'{bundle}: unsafe archive member path {member.name!r}')
                if name in seen:
                    raise ValueError(f'{bundle}: duplicate archive member {name!r}')
                seen.add(name)
                if require_dn2cpp and name.startswith('il2cpp_data/'):
                    raise ValueError(f'{bundle}: dn2cpp bundle must not contain {name!r}')
                extracted = tf.extractfile(member)
                if extracted is None:
                    raise ValueError(f'{bundle}: unreadable archive member {name!r}')
                out_file = tmp_dir / name
                out_file.parent.mkdir(parents=True, exist_ok=True)
                with open(out_file, 'wb') as out_fh:
                    shutil.copyfileobj(extracted, out_fh)

        manifest = validate_base_dir(tmp_dir, require_dn2cpp=require_dn2cpp)
        _replace_dir_atomically(tmp_dir, dest)
        tmp_dir = None
        return manifest
    finally:
        if tmp_dir is not None and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


def _serve(site_dir, host='127.0.0.1', port_num=8080):
    class _NoCacheHandler(http.server.SimpleHTTPRequestHandler):
        def end_headers(self):
            self.send_header('Cache-Control', 'no-store')
            super().end_headers()

    handler = functools.partial(_NoCacheHandler, directory=str(site_dir))
    server = http.server.ThreadingHTTPServer((host, port_num), handler)
    url = f'http://{host}:{port_num}/web/'
    print(f'Serving {site_dir} at {url} (Ctrl+C to stop)', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nStopped.', flush=True)
    finally:
        server.server_close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--out', default=str(DEFAULT_OUT), help='output subfolder under work/ (default work/web-site)')
    ap.add_argument('--backend', choices=('il2cpp', 'dn2cpp'), default='dn2cpp',
                    help='default VPK backend when --vpk is omitted: dn2cpp (scripts/vita/build.py builds only that '
                         'since Radical vita_target 9), or il2cpp for an older VPK')
    ap.add_argument('--vpk', help='prebuilt radical_vita_game.vpk (default work/recovered-build/armv7[-dn2cpp]/vpk/radical_vita_game.vpk)')
    ap.add_argument('--asm', help='recover stage Assembly-CSharp.dll (default work/recovered/rewind/assemblies/Assembly-CSharp.dll)')
    ap.add_argument('--game', default=str(port.DEFAULT_GAME), help='T2D install for build identity and shader probe checks')
    ap.add_argument('--radical', help='Radical checkout (validated via scripts/locate.py)')
    ap.add_argument('--vita-port', help='t2d-no-fate-vita checkout for scenes.json')
    ap.add_argument('--schemas', help="Radical's work/typetrees folder")
    ap.add_argument('--scenes', help='path to scenes.json')
    ap.add_argument('--bundle', nargs='?', const=str(DEFAULT_BUNDLE), metavar='TAR_GZ',
                    help='pack the staged web/base/ into a deterministic .tar.gz + .sha256 release asset under work/')
    ap.add_argument('--verify-bundle', metavar='TAR_GZ',
                    help='verify a prebuilt web-base .tar.gz release asset and extract it to --extract-to (no Radical/game needed)')
    ap.add_argument('--extract-to', metavar='DIR',
                    help='destination directory for --verify-bundle (e.g. site/web/base)')
    ap.add_argument('--sha256-file', metavar='SHA256',
                    help='optional .sha256 sidecar file checked by --verify-bundle')
    ap.add_argument('--require-dn2cpp', action='store_true',
                    help='with --verify-bundle or --bundle: require aot_backend=="dn2cpp" and zero il2cpp_data/')
    ap.add_argument('--serve', nargs='?', const=8080, type=int, metavar='PORT',
                    help='serve the staged site locally on 127.0.0.1:PORT after staging')
    a = ap.parse_args()

    if a.verify_bundle:
        if not a.extract_to:
            sys.exit('--verify-bundle requires --extract-to <dir>')
        try:
            manifest = verify_and_extract_base_bundle(
                a.verify_bundle,
                a.extract_to,
                sha256_file=a.sha256_file,
                require_dn2cpp=a.require_dn2cpp,
            )
        except (OSError, ValueError, tarfile.TarError) as exc:
            sys.exit(f'refusing web-base bundle {a.verify_bundle}: {exc}')
        print(
            f'Verified and extracted {len(manifest["files"])} base files into {a.extract_to} '
            f'(title {manifest["title_id"]}, backend {manifest.get("aot_backend", "il2cpp")})',
            flush=True,
        )
        return

    # Always validate Radical via locate.radical (even with explicit --radical) and require up-to-date radical.exe.
    radical = locate.radical(
        root=a.radical,
        needs=('pipeline', 'vita_target', 'texture_pack', 'web_builder'),
        exe=True,
    )
    export_base, _ = _load_radical_web_builder(radical)

    default_pkg = 'armv7-dn2cpp' if a.backend == 'dn2cpp' else 'armv7'
    vpk = Path(a.vpk) if a.vpk else REPO / 'work' / 'recovered-build' / default_pkg / 'vpk' / 'radical_vita_game.vpk'
    schemas = Path(a.schemas) if a.schemas else radical / 'work' / 'typetrees'
    vita_port_dir = port.vita_port(a.vita_port)
    scenes = Path(a.scenes) if a.scenes else vita_port_dir / 'tools' / 'downgrade' / 'atlas' / 'scenes.json'
    pack_env = dict(os.environ, T2D_PORT=str(vita_port_dir))

    try:
        build = port.check_game(a.game, str(radical))
        asm_bytes, record_path, record_sha = provenance.assembly_bytes_with_record_sha256(a.asm, build)
        passes = programs_mod.read(a.game, build, str(radical), str(schemas))
        info = stage_site(a.out, vpk, asm_bytes, record_path, build, passes, scenes, schemas, radical,
                          pack_env=pack_env, recover_record_sha256=record_sha)
        bundle_info = None
        if a.bundle:
            bundle_forbidden = [
                Path(info['out']),
                vpk,
                vpk.parent,
                vpk.parent.parent,
                record_path,
                record_path.parent,
                scenes,
                schemas,
                REPO / 'work' / 'recovered',
            ]
            if a.asm:
                asm_p = Path(a.asm)
                bundle_forbidden.extend([asm_p, asm_p.parent])
            bundle_out = export_base.strict_inside_work(a.bundle, REPO / 'work', forbidden_roots=bundle_forbidden)
            export_base.strict_inside_work(str(bundle_out) + '.sha256', REPO / 'work', forbidden_roots=bundle_forbidden)
            bundle_info = pack_base_bundle(
                Path(info['out']) / 'web' / 'base',
                bundle_out,
                require_dn2cpp=a.require_dn2cpp or (a.backend == 'dn2cpp'),
            )
    except (port.Refused, provenance.Refused, programs_mod.Mismatch, export_base.ExportError, OSError, ValueError) as exc:
        sys.exit(f'refusing to stage web builder: {exc}')

    print(f'Verified {build}; Assembly-CSharp.dll from {record_path}; {info["passes"]} probed shader passes', flush=True)
    print(f'Staged {info["files"]} files ({info["bytes"] / 1048576:.1f} MiB) into {info["out"]} '
          f'(title {info["title_id"]}, backend {info["aot_backend"]}, version {info["version"]}, '
          f'{info["frametable_rows"]} image rows)', flush=True)
    if bundle_info:
        print(
            f'Packed {bundle_info["files"]} base files ({bundle_info["size"] / 1048576:.1f} MiB) into '
            f'{bundle_info["bundle"]} (sha256 {bundle_info["sha256"]})',
            flush=True,
        )

    if a.serve is not None:
        _serve(info['out'], port_num=a.serve)


if __name__ == '__main__':
    main()
