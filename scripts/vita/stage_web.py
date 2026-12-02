"""Stages the T2D browser VPK builder (web/) with provenance-verified Vita base files into work/web-site/.

Uses Radical's generic tools/web-builder/export_base.py (web_builder API 1) to verify the VPK stage's full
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
import json
import os
import shutil
import subprocess
import sys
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
SCHEMAS = ('6000.0.60f1', '6000.0.51f1')
TEXTURE_PACK_REL = 'texture-pack-f8/manifest.bin'
ATLAS_SCRIPTS = ('packs.py', 'pack.py')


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
        template_bytes = radical_livearea.TEMPLATE_XML.encode('utf-8')
        (tmp_dir / 'livearea').mkdir(parents=True, exist_ok=True)
        (tmp_dir / 'livearea' / 'template.xml').write_bytes(template_bytes)

        # Port + engine Python modules imported by web/worker.js
        _copy_file(Path(repo) / 'recovered' / 'game-pack.json', tmp_dir / 'recovered' / 'game-pack.json')
        _copy_file(Path(repo) / 'tools' / 'port.py', tmp_dir / 'tools' / 'port.py')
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
    ap.add_argument('--backend', choices=('il2cpp', 'dn2cpp'), default='il2cpp',
                    help='default VPK backend when --vpk is omitted (il2cpp or dn2cpp)')
    ap.add_argument('--vpk', help='prebuilt radical_vita_game.vpk (default work/recovered-build/armv7[-dn2cpp]/vpk/radical_vita_game.vpk)')
    ap.add_argument('--asm', help='recover stage Assembly-CSharp.dll (default work/recovered/rewind/assemblies/Assembly-CSharp.dll)')
    ap.add_argument('--game', default=str(port.DEFAULT_GAME), help='T2D install for build identity and shader probe checks')
    ap.add_argument('--radical', help='Radical checkout (validated via scripts/locate.py)')
    ap.add_argument('--vita-port', help='t2d-no-fate-vita checkout for scenes.json')
    ap.add_argument('--schemas', help="Radical's work/typetrees folder")
    ap.add_argument('--scenes', help='path to scenes.json')
    ap.add_argument('--serve', nargs='?', const=8080, type=int, metavar='PORT',
                    help='serve the staged site locally on 127.0.0.1:PORT after staging')
    a = ap.parse_args()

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
    except (port.Refused, provenance.Refused, programs_mod.Mismatch, export_base.ExportError, OSError, ValueError) as exc:
        sys.exit(f'refusing to stage web builder: {exc}')

    print(f'Verified {build}; Assembly-CSharp.dll from {record_path}; {info["passes"]} probed shader passes', flush=True)
    print(f'Staged {info["files"]} files ({info["bytes"] / 1048576:.1f} MiB) into {info["out"]} '
          f'(title {info["title_id"]}, backend {info["aot_backend"]}, version {info["version"]}, '
          f'{info["frametable_rows"]} image rows)', flush=True)

    if a.serve is not None:
        _serve(info['out'], port_num=a.serve)


if __name__ == '__main__':
    main()
