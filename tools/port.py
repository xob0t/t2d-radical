"""Where this port's tools find Radical, the T2D Vita port and the game, and the ownership check every tool runs
before it reads the game.

Radical (the engine, xob0t/radical) is found, first match wins:
  1. --radical <checkout>, for tools that take it (scripts/vita/build.py passes the checkout it took);
  2. the RADICAL_ROOT environment variable, as every other tool of this repo reads it (scripts/locate.py). RADICAL,
     which this file once read instead, is a deprecated alias: taken with a warning when RADICAL_ROOT isn't set, and
     an error when the two name different checkouts;
  3. a checkout named "radical" next to this repo's checkout, or in a "projects" folder above it (this repo may be
     a worktree under <home>/.t3/worktrees/t2d-radical/<name>, with the checkouts in <home>/.t3/projects).
Its build/radical.exe must exist (cmake -G Ninja -B build && cmake --build build there).

The T2D Vita port (t2d-no-fate-vita, MIT), read in place for its scene data: --vita-port, then T2D_PORT (T2D_VITA_PORT
is a deprecated alias, taken with a warning alone and an error if both name different checkouts), then the same search
for "t2d-no-fate-vita".

The ownership check (Radical's AGENTS.md): the install's steam_api64.dll must pass radical.exe --check-steam-api
(WinVerifyTrust, signer O=Valve Corp.), and GameAssembly.dll and global-metadata.dat must be the build this port's
rules and tables were written for, by SHA-256. Radical does no Steam emulation and needs a genuine install.
"""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True

PORT = Path(__file__).resolve().parents[1]
WORK = PORT / 'work'
STEAM_GAME = Path(r'C:\Program Files (x86)\Steam\steamapps\common\Terminator 2D NO FATE')
GAME_DATA = 'Terminator 2D NO FATE_Data'
# Steam build 24040403 (depot 1718464, manifest 503866610356912072), Unity 6000.0.60f1: GameAssembly.dll and
# global-metadata.dat. The same pair as t2d-no-fate-vita's tools/downgrade/doctor.py and Radical's
# tools/recovered/build.py.
KNOWN_BUILDS = {
    ('2d7f522d1035eb181dc4161b20b8ce5c822805f8217f0b6826e0802907892c8c',
     'fed567b826eff1310181c843ac25b449cc8119709329f5cedc177640521022be'): 'Steam build 24040403',
}
VALVE_OK = 'valid, signed by O=Valve Corp.'
CHECK_TIMEOUT = 60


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
    return _find_sibling('radical', 'hosts/pc/checks.cpp', None)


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


def valve_signed(exe, dll):
    """(ok, why) from radical.exe's own check of one file. It passes only with exit 0 and the one line radical.exe
    prints for a pass; anything else, a timeout or a launch error included, is a refusal."""
    if not Path(exe).is_file():
        return False, f'no {exe} to check it with (build Radical: cmake -G Ninja -B build && cmake --build build)'
    try:
        r = subprocess.run([str(exe), '--check-steam-api', str(dll)], capture_output=True, text=True, errors='replace',
                           timeout=CHECK_TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, f'{Path(exe).name} --check-steam-api gave no answer in {CHECK_TIMEOUT} s'
    except OSError as e:
        return False, f"{Path(exe).name} --check-steam-api didn't start ({e})"
    lines = r.stdout.strip().splitlines()
    if r.returncode != 0:
        return False, lines[-1] if lines else f'exit {r.returncode}, no output'
    expected = f'{dll}: {VALVE_OK}'
    if lines != [expected]:
        return False, f'exit 0, but it printed {r.stdout.strip()!r}, not {expected!r}'
    return True, lines[0]


def check_game(game, radical=None):
    """Before anything reads the game. Returns the build's name; raises Refused."""
    game = Path(game).resolve()
    dll = game / GAME_DATA / 'Plugins' / 'x86_64' / 'steam_api64.dll'
    if not dll.is_file():
        raise Refused(f'no {dll}')
    ok, why = valve_signed(radical_exe(radical), dll)
    if not ok:
        raise Refused(f"{dll} is not Valve's ({why}); have it restored (Steam: Verify integrity of game files)")
    files = (game / 'GameAssembly.dll', game / GAME_DATA / 'il2cpp_data' / 'Metadata' / 'global-metadata.dat')
    for f in files:
        if not f.is_file():
            raise Refused(f'no {f}')
    hashes = tuple(sha256(f) for f in files)
    name = KNOWN_BUILDS.get(hashes)
    if not name:
        raise Refused(f'GameAssembly.dll {hashes[0]} and global-metadata.dat {hashes[1]} are not the build these tools '
                      f"were written for ({', '.join(KNOWN_BUILDS.values())}); have Steam verify the game's files")
    return name
