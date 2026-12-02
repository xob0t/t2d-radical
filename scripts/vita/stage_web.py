"""Stages the T2D browser VPK builder (web/) with the local prebuilt Vita base files into work/web-site/.

The browser builder needs static repo files (web/, livearea/template.xml, recovered/game-pack.json, tools/)
plus the locally built Vita base artifacts (which stay out of git):
  web/base/eboot.bin
  web/base/param.sfo
  web/base/il2cpp_data/Metadata/global-metadata.dat
  web/base/il2cpp_data/Resources/mscorlib.dll-resources.dat
  web/base/frametable.json.gz
  web/base/scenes.json
  web/base/typetrees/6000.0.60f1.bin
  web/base/typetrees/6000.0.51f1.bin
  web/base/version.txt

Usage:
  python -I scripts/vita/stage_web.py [--out work/web-site] [--vpk <radical_vita_game.vpk>]
      [--asm <recover stage>/assemblies/Assembly-CSharp.dll] [--game <T2D folder>]
      [--schemas <radical>/work/typetrees] [--scenes <t2d-no-fate-vita>/tools/downgrade/atlas/scenes.json]
      [--serve [PORT]]
"""

import argparse
import functools
import gzip
import http.server
import json
import shutil
import subprocess
import sys
import zipfile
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
import provenance  # noqa: E402

DEFAULT_OUT = REPO / 'work' / 'web-site'
SCHEMAS = ('6000.0.60f1.bin', '6000.0.51f1.bin')
VPK_MEMBERS = (
    ('eboot.bin', 'eboot.bin'),
    ('sce_sys/param.sfo', 'param.sfo'),
    ('il2cpp_data/Metadata/global-metadata.dat', 'il2cpp_data/Metadata/global-metadata.dat'),
    ('il2cpp_data/Resources/mscorlib.dll-resources.dat', 'il2cpp_data/Resources/mscorlib.dll-resources.dat'),
)
ATLAS_SCRIPTS = ('il.py', 'frametable.py', 'packs.py', 'programs.py', 'provenance.py', 'pack.py')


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


def stage_site(out_dir, vpk_path, asm_bytes, scenes_path, schemas_dir, radical_root, version=None, repo=REPO):
    """Stages the complete browser builder site into `out_dir`. Returns a dict of staged file counts/sizes."""
    out = Path(out_dir)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    # 1. Static site files from this repo
    web_src = repo / 'web'
    web_dst = out / 'web'
    web_dst.mkdir(parents=True, exist_ok=True)
    for item in sorted(web_src.iterdir()):
        if item.name == 'base' or item.name == '__pycache__':
            continue
        if item.is_file():
            _copy_file(item, web_dst / item.name)

    _copy_file(repo / 'livearea' / 'template.xml', out / 'livearea' / 'template.xml')
    _copy_file(repo / 'recovered' / 'game-pack.json', out / 'recovered' / 'game-pack.json')
    _copy_file(repo / 'tools' / 'port.py', out / 'tools' / 'port.py')
    for name in ATLAS_SCRIPTS:
        _copy_file(repo / 'tools' / 'atlas-repack' / name, out / 'tools' / 'atlas-repack' / name)
    _copy_file(Path(radical_root) / 'tools' / 'texture-pack' / 'manifest.py',
               out / 'tools' / 'texture-pack' / 'manifest.py')

    # 2. Prebuilt Vita base files into web/base/
    base_dir = web_dst / 'base'
    base_dir.mkdir(parents=True, exist_ok=True)

    vpk_path = Path(vpk_path)
    if not vpk_path.is_file():
        raise FileNotFoundError(f'VPK not found: {vpk_path} (run python -I scripts/vita/build.py first)')
    with zipfile.ZipFile(vpk_path, 'r') as zf:
        names = set(zf.namelist())
        for src_member, dst_rel in VPK_MEMBERS:
            if src_member not in names:
                raise ValueError(f'{vpk_path} is missing required member {src_member}')
            dst = base_dir / dst_rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(zf.read(src_member))

    # 3. Frame table (gzipped JSON, deterministic header mtime=0)
    table = frametable.read(asm_bytes, log=lambda *_a: None)
    if table['problems']:
        raise ValueError(f'Frame table has {len(table["problems"])} problems (first: {table["problems"][0]})')
    ft_json = json.dumps(table, separators=(',', ':')).encode('utf-8')
    with open(base_dir / 'frametable.json.gz', 'wb') as raw_fh:
        with gzip.GzipFile(filename='frametable.json', mode='wb', fileobj=raw_fh, mtime=0) as gz:
            gz.write(ft_json)

    # 4. Scene groups and type-tree schemas
    scenes_path = Path(scenes_path)
    if not scenes_path.is_file():
        raise FileNotFoundError(f'scenes.json not found: {scenes_path}')
    _copy_file(scenes_path, base_dir / 'scenes.json')

    schemas_dir = Path(schemas_dir)
    for schema in SCHEMAS:
        src = schemas_dir / schema
        if not src.is_file():
            raise FileNotFoundError(
                f'Type-tree schema missing: {src} '
                '(run: python -I tools/typetrees/gen_schema.py 6000.0.60f1 6000.0.51f1 in Radical)'
            )
        _copy_file(src, base_dir / 'typetrees' / schema)

    ver = version if version is not None else git_version(repo)
    (base_dir / 'version.txt').write_text(ver + '\n', encoding='utf-8')
    (out / 'index.html').write_text('<!doctype html><meta http-equiv="refresh" content="0; url=web/">\n', encoding='utf-8')
    (out / '.nojekyll').write_text('', encoding='utf-8')

    files = [p for p in out.rglob('*') if p.is_file()]
    return {
        'out': str(out),
        'files': len(files),
        'bytes': sum(p.stat().st_size for p in files),
        'frametable_rows': table['rows'],
        'version': ver,
    }


def _serve(site_dir, host='127.0.0.1', port_num=8080):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site_dir))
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
    ap.add_argument('--out', default=str(DEFAULT_OUT), help='output folder under work/ (default work/web-site)')
    ap.add_argument('--vpk', help='prebuilt radical_vita_game.vpk (default work/recovered-build/armv7/vpk/radical_vita_game.vpk)')
    ap.add_argument('--asm', help='recover stage Assembly-CSharp.dll (default work/recovered/rewind/assemblies/Assembly-CSharp.dll)')
    ap.add_argument('--game', default=str(port.DEFAULT_GAME), help='T2D install for build identity check')
    ap.add_argument('--radical', help='Radical checkout (default: scripts/locate.py)')
    ap.add_argument('--vita-port', help='t2d-no-fate-vita checkout for scenes.json')
    ap.add_argument('--schemas', help="Radical's work/typetrees folder")
    ap.add_argument('--scenes', help='path to scenes.json')
    ap.add_argument('--serve', nargs='?', const=8080, type=int, metavar='PORT',
                    help='serve the staged site locally on 127.0.0.1:PORT after staging')
    a = ap.parse_args()

    out = port.inside_work(a.out)
    radical = Path(a.radical).resolve() if a.radical else locate.radical(exe=False, needs=('texture_pack',))
    vpk = Path(a.vpk) if a.vpk else REPO / 'work' / 'recovered-build' / 'armv7' / 'vpk' / 'radical_vita_game.vpk'
    schemas = Path(a.schemas) if a.schemas else radical / 'work' / 'typetrees'
    scenes = Path(a.scenes) if a.scenes else port.vita_port(a.vita_port) / 'tools' / 'downgrade' / 'atlas' / 'scenes.json'

    try:
        build = port.check_game(a.game, str(radical))
        asm_bytes, record = provenance.assembly_bytes(a.asm, build)
    except (port.Refused, provenance.Refused) as exc:
        sys.exit(f'refusing to stage web builder: {exc}')

    print(f'Verified {build}; Assembly-CSharp.dll from {record}', flush=True)
    info = stage_site(out, vpk, asm_bytes, scenes, schemas, radical)
    print(f'Staged {info["files"]} files ({info["bytes"] / 1048576:.1f} MiB) into {info["out"]} '
          f'(version {info["version"]}, {info["frametable_rows"]} image rows)', flush=True)

    if a.serve is not None:
        _serve(out, port_num=a.serve)


if __name__ == '__main__':
    main()
