"""Where this port's tools find Radical, the T2D Vita port and the game, and the build identity check every tool runs
before it reads the game.

Radical (the engine, xob0t/radical) is found, first match wins:
  1. --radical <checkout>, for tools that take it (scripts/vita/build.py passes the checkout it took);
  2. the RADICAL_ROOT environment variable, as every other tool of this repo reads it (scripts/locate.py). RADICAL,
     which this file once read instead, is a deprecated alias: taken with a warning when RADICAL_ROOT isn't set, and
     an error when the two name different checkouts;
  3. a checkout named "radical" next to this repo's checkout, or in a "projects" folder above it (this repo may be
     a worktree kept outside the folder that holds the checkouts).
Tools that run radical.exe require its build/radical.exe to exist (cmake -G Ninja -B build && cmake --build build).

The T2D Vita port (t2d-no-fate-vita, MIT), read in place for its scene data: --vita-port, then T2D_PORT (T2D_VITA_PORT
is a deprecated alias, taken with a warning alone and an error if both name different checkouts), then the same search
for "t2d-no-fate-vita".

The build identity check: GameAssembly.dll and global-metadata.dat must be regular files inside the resolved install
matching a known build in KNOWN_BUILDS by SHA-256 (independent of store).
"""

import hashlib
import os
import stat
import sys
from pathlib import Path

sys.dont_write_bytecode = True

PORT = Path(__file__).resolve().parents[1]
WORK = PORT / 'work'
DEFAULT_GAME = Path(r'C:\Program Files (x86)\Steam\steamapps\common\Terminator 2D NO FATE')
GAME_DATA = 'Terminator 2D NO FATE_Data'
# Steam build 24040403 (depot 1718464, manifest 503866610356912072), Unity 6000.0.60f1: GameAssembly.dll and
# global-metadata.dat. Additional store builds (e.g. GOG) can be listed here alongside their pack entries.
KNOWN_BUILDS = {
    ('2d7f522d1035eb181dc4161b20b8ce5c822805f8217f0b6826e0802907892c8c',
     'fed567b826eff1310181c843ac25b449cc8119709329f5cedc177640521022be'): 'Steam build 24040403',
}


def parse_coverage_args(parser):
    """PC coverage uses the offline build. Reject incomplete overrides before resetting any sandbox."""
    parser.add_argument('--game-assembly', type=Path, help='recovered DLL (default: work/recovered-build/x64/GameAssembly.dll)')
    parser.add_argument('--il2cpp-data', type=Path, help='matching data (default: work/recovered-build/x64/Data/il2cpp_data)')
    args = parser.parse_args()
    if (args.game_assembly is None) != (args.il2cpp_data is None):
        parser.error('--game-assembly and --il2cpp-data go together')
    if getattr(args, 'command', None) == 'summary':
        return args
    package = WORK / 'recovered-build' / 'x64'
    args.game_assembly = (args.game_assembly or package / 'GameAssembly.dll').resolve()
    args.il2cpp_data = (args.il2cpp_data or package / 'Data' / 'il2cpp_data').resolve()
    for path in (args.game_assembly, args.game_assembly.parent / 'radical-manifest.txt',
                 args.il2cpp_data / 'Metadata' / 'global-metadata.dat'):
        if not path.is_file():
            parser.error(f'missing {path}. Run python -I recovered/build.py first.')
    return args


class Refused(Exception):
    pass


def _locate():
    """scripts/locate.py, which holds the rule for the variables that name Radical."""
    if str(PORT / 'scripts') not in sys.path:
        sys.path.insert(0, str(PORT / 'scripts'))
    import locate
    return locate


def _find_sibling(name, marker, env):
    v = os.environ.get(env) if env else None
    if v:
        return Path(v)
    for parent in PORT.parents:
        for cand in (parent / name, parent / 'projects' / name):
            if (cand / marker).exists():
                return cand
    return PORT.parent / name


def radical_root(arg=None):
    if arg:
        return Path(arg)
    given, _ = _locate().radical_env()
    if given:
        return Path(given)
    return _find_sibling('radical', 'tools/recovered/build.py', None)


def radical_exe(arg=None):
    return radical_root(arg) / 'build' / 'radical.exe'


def vita_port(arg=None):
    if arg:
        return Path(arg)
    given, _ = _locate().port_env()
    if given:
        return Path(given)
    return _find_sibling('t2d-no-fate-vita', 'tools/downgrade/atlas/scenes.json', None)


def inside_work(p):
    p = Path(p).resolve()
    if WORK.resolve() != p and WORK.resolve() not in p.parents:
        sys.exit(f'refusing to write {p}: outside {WORK}')
    return p


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _install_file(root, rel):
    f = root / rel
    try:
        r = f.resolve(strict=True)
    except OSError:
        raise Refused(f'no {f}')
    norm_root = os.path.normcase(str(root))
    if not any(os.path.normcase(str(d)) == norm_root for d in r.parents):
        raise Refused(f'{f} resolves to {r}, outside the install {root}')
    if not stat.S_ISREG(os.stat(r).st_mode):
        raise Refused(f'{r} is not a regular file')
    return r


def check_game(game, radical=None):
    """Before anything reads the game: verify GameAssembly.dll and global-metadata.dat match a known build in
    KNOWN_BUILDS by SHA-256. Returns the build's name; raises Refused."""
    try:
        root = Path(game).resolve(strict=True)
    except OSError:
        raise Refused(f'no game install at {game}')
    if not root.is_dir():
        raise Refused(f'{root} is not a folder')
    files = (_install_file(root, Path('GameAssembly.dll')),
             _install_file(root, Path(GAME_DATA) / 'il2cpp_data' / 'Metadata' / 'global-metadata.dat'))
    hashes = tuple(sha256(f) for f in files)
    name = KNOWN_BUILDS.get(hashes)
    if not name:
        raise Refused(f'GameAssembly.dll {hashes[0]} and global-metadata.dat {hashes[1]} are not a build these tools '
                      f"were written for ({', '.join(KNOWN_BUILDS.values())})")
    return name
