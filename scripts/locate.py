"""Where this repo's tools find Radical and the T2D Vita port, and whether the Radical found is one they can use.

The work is Radical's tools/port_locate.py (its docs/game-pack.md, "Port helpers"; port_helpers API 1), which this
file finds and loads by path, then describes this port to:
- Radical (xob0t/radical, the engine): RADICAL_ROOT, or else a checkout named `radical` next to this repo. RADICAL is
  a deprecated alias of RADICAL_ROOT, taken with a warning when RADICAL_ROOT isn't set; both set to different
  checkouts is an error. Every tool here, the atlas repack's included (tools/port.py), finds Radical this way. From
  a worktree kept elsewhere, the search goes up the folders and also tries <folder>/projects/radical, so a worktree
  in a folder beside the "projects" folder that holds the checkouts finds them.
- The T2D Vita port (t2d-no-fate-vita, MIT; read-only): T2D_PORT (T2D_VITA_PORT is its deprecated alias), or else a
  checkout found the same way. It holds the toolchain the game pack names: Rewind and its signature library, the
  repair rules, Mono.Cecil and the extracted Unity 6000.0.60f1 editor; and the scene data (scenes.json) the texture
  pack and the scene preload read. The repair engine is Radical's own (tools/recovered/engine, a copy of the port's),
  which the game pack takes by naming none.

A checkout counts only if it holds the file that marks it (Radical's tools/recovered/build.py, the port's repair
engine), so a worktree folder of the same name isn't taken for it.

Before a tool uses Radical it checks Radical's tools/api.json: each API the tool needs must be the version this repo
is written for (API below). It prints which checkout it took, its git revision and the versions to stderr. Unless the
tool says otherwise it also checks that Radical's build/radical.exe is up to date with that checkout's sources
(`ninja -n` in Radical's build/ has nothing to do), and stops if it isn't: a stale radical.exe would run with code the
checkout no longer has. Every failure is port_locate.LocateError, a SystemExit whose code is the message.
"""

import importlib.util
import os
import sys
from functools import cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORK = REPO / "work"
# The Radical API versions this repo is written for (Radical's tools/api.json; its docs/game-pack.md, "Versions").
# pipeline 4: store-agnostic engine and pipeline (no Valve/steam_api64.dll checks; 3 added vita.gc_time_slice_ms).
# run_harness 3: RADICAL_TEST_CALLS calls only what RADICAL_TEST_CALLS_ALLOW names (coverage/test-calls-allow.txt), and
# camera-target shots are shot-<frame>-rt-<camera>.png (T2D's: -rt-RenderCamera); 2 added steam_appid to
# tools/coverage/common.py's run_radical() (xob0t/radical#101).
# vita_target 10: the consoles, their lock files and the Vita host come from Radical's local config
# (docs/local-config.md, tools/local_config.py), which scripts/vita/stage_data.py reads. 9 made dn2cpp the Vita's only
# AOT backend and its default (scripts/vita/build.py builds with it alone), and the console's and the Vita host's locks
# are Radical's own tools/vita-console/lock.py (xob0t/radical#102). 8 added the game
# pack's vita.cg_programs (recovered/cg); 7 Radical.Trophy and LiveArea; 6 Radical.Runtime.Target(), which
# recovered/passes/Platform.cs calls.
# texture_pack 8: the manifest format tools/atlas-repack/pack.py writes, and the only one Radical's tools read
# (xob0t/radical#100): named groups, read ahead when the game's code names them through Radical.TexturePack.Preload,
# which recovered/passes/ScenePreload.cs calls.
# web_builder 6: 4 carries the VPK's cg/ into the web base and names it in radical-game.txt; 5 also carries a
# precompiled shader cache when the VPK has one (xob0t/radical#564; T2D's VPK compiles its shaders on the console);
# 6 adds an optional encrypted base (base_crypto.py/.js, xob0t/radical#566); T2D uses zero-encryption format-3 browser AOT.
# port_helpers 1: tools/port_locate.py (this file's work), Radical's repair engine for a pack that names none
# (game-pack.json's toolchain has no engine) and PlatformStubs (xob0t/radical#103).
API = {"pipeline": 4, "run_harness": 3, "vita_target": 10, "vita_staging": 1, "texture_pack": 8, "web_builder": 6, "web_site": 1, "port_helpers": 1}


def _radical_root():
    """Radical's checkout, for loading its port_locate.py; port_locate's Locator then finds it again and checks it."""
    given = os.environ.get("RADICAL_ROOT") or os.environ.get("RADICAL")
    if given:
        return Path(given).resolve()
    for parent in REPO.parents:
        for cand in (parent / "radical", parent / "projects" / "radical"):
            if (cand / "tools" / "recovered" / "build.py").is_file():
                return cand.resolve()
    sys.exit(f"can't find radical: set RADICAL_ROOT to its checkout (looked next to {REPO} and in each parent's "
             "projects/)")


_file = _radical_root() / "tools" / "port_locate.py"
if not _file.is_file():
    sys.exit(f"{_file.parents[1]} has no tools/port_locate.py: it is older than the Radical this repo needs "
             f"(port_helpers API {API['port_helpers']}); update it")
_spec = importlib.util.spec_from_file_location("port_locate", _file)
port_locate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(port_locate)

T2D_PORT = port_locate.Checkout("t2d-no-fate-vita", env="T2D_PORT", aliases=("T2D_VITA_PORT",),
                                marker="tools/downgrade/repairs/Engine.cs")
LOCATOR = port_locate.Locator(REPO, API, checkouts=[T2D_PORT])
LocateError = port_locate.LocateError
radical, radical_tools = LOCATOR.radical, LOCATOR.radical_tools
git_revision, exe_status, radical_api = port_locate.git_revision, port_locate.exe_status, port_locate.radical_api


def check_api(root, needs):
    """Radical's api.json at root, after checking each API in needs is this repo's version (API)."""
    return port_locate.check_api(root, needs, API)


@cache
def _pipeline(root):
    # As in Radical's tools/coverage/common.py, keep build.py's bare sibling imports
    # local to the load. In particular, the atlas tool also imports its own pack.py.
    spec = importlib.util.spec_from_file_location("recovered_build", root / "tools/recovered/build.py")
    build = importlib.util.module_from_spec(spec)
    paths = sys.path[:]
    missing = object()
    previous = {name: sys.modules.pop(name, missing) for name in ("pack", "provenance")}
    try:
        spec.loader.exec_module(build)
    finally:
        sys.path[:] = paths
        for name, module in previous.items():
            if module is missing:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
    if not hasattr(build, "forwarded_stages"):
        sys.exit("Update Radical or set RADICAL_ROOT to a checkout with build.forwarded_stages")
    return build


def forwarded_stages(args):
    root = LOCATOR.radical(needs=("pipeline", "vita_target"), exe=False)
    return _pipeline(root).forwarded_stages(args)


def port():
    """The T2D Vita port's checkout (t2d-no-fate-vita)."""
    return LOCATOR.checkout(T2D_PORT.name)


def sources():
    """What a build or run here used: this repo's, Radical's and the port's revisions, for its record."""
    return LOCATOR.sources("t2d-radical")


def radical_env():
    """(value, variable) for the Radical checkout the environment names, or (None, None): RADICAL_ROOT, or its
    deprecated alias RADICAL (with a warning; an error when both name different checkouts)."""
    return LOCATOR.from_env(port_locate.RADICAL_ENV, port_locate.RADICAL_ALIASES, "Radical")


def port_env():
    """(value, variable) for the T2D Vita port checkout the environment names, or (None, None): T2D_PORT, or its
    deprecated alias T2D_VITA_PORT (the same rules)."""
    return LOCATOR.from_env(T2D_PORT.env, T2D_PORT.aliases, "T2D Vita port")
