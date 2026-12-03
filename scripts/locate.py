"""Where this repo's tools find Radical and the T2D Vita port, and whether the Radical found is one they can use.

- Radical (xob0t/radical, the engine): RADICAL_ROOT, or else a checkout named `radical` next to this repo. RADICAL is
  a deprecated alias of RADICAL_ROOT, taken with a warning when RADICAL_ROOT isn't set; both set to different
  checkouts is an error. Every tool here, the atlas repack's included (tools/port.py), finds Radical this way. In a
  worktree under <home>/.t3/worktrees/t2d-radical/<name>, or under <projects>/t2d-radical/.claude/worktrees/<name>, the
  search goes up the folders and also tries <folder>/projects/radical, so it finds <home>/.t3/projects/radical.
- The T2D Vita port (t2d-no-fate-vita, MIT; read-only): T2D_PORT, or else a checkout found the same way. It holds the
  toolchain the game pack names: Rewind and its signature library, the repair engine and its rules, Mono.Cecil and the
  extracted Unity 6000.0.60f1 editor.

A checkout counts only if it holds the file that marks it (Radical's tools/recovered/build.py, the port's repair
engine), so a worktree folder of the same name isn't taken for it.

Before a tool uses Radical it checks Radical's tools/api.json: the pipeline API (tools/recovered, game-pack.json's
format) and the run-harness API (tools/coverage) must be the versions this repo is written for (API below). It prints
which checkout it took, its git revision and both versions to stderr. It also checks that Radical's build/radical.exe is
up to date with that checkout's sources (`ninja -n` in Radical's build/ has nothing to do), and stops if it isn't: a
stale radical.exe would run with code the checkout no longer has.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORK = REPO / "work"
# The Radical API versions this repo is written for (Radical's tools/api.json; its docs/game-pack.md, "Versions").
# texture_pack: the manifest format tools/atlas-repack/pack.py writes (8: named groups, read ahead when the game's code
# names them through Radical.TexturePack.Preload, which recovered/passes/ScenePreload.cs calls; 7: pages in one
# container; 6: each source's XXH3-128, and Radical's
# tools/texture-pack/manifest.py source_proof and check_source_proof; 5 added LZ4 page files, 4 page groups), which
# Radical must read. pipeline 4: store-agnostic engine and pipeline (drops Valve/steam_api64.dll checks, Pack.steam_api
# and Checked.steam_api, keeping store-agnostic build identity by binary/metadata SHA-256; 3 added vita.gc_time_slice_ms).
# vita_target 8 adds the game pack's vita.cg_programs: T2D's Cg programs (recovered/cg) go in the VPK, and
# Radical no longer builds them in (xob0t/radical PR "vita: Cg program registry"). 7 adds Radical.Trophy::{Unlock,Available}, SceNpTrophy runtime + SceCommonDialogUpdate,
# trophy_comm_id/short_title, and --vita-trophy/--vita-livearea (xob0t/radical#77, xob0t/radical#78; 6 added
# Radical.Runtime.Target() ("pc" / "vita"), which recovered/passes/Platform.cs calls to clear FULL_SCREEN and set
# NO_EXIT on the Vita while keeping Application.platform = WindowsPlayer). run_harness 2 adds optional steam_appid to
# tools/coverage/common.py's run_radical(). web_builder 4 carries the VPK's cg/ into the web base and names it in
# radical-game.txt; 3 fixes PS Vita TROPHY.TRP SFM layout for real consoles
# (NP-8435-0; xob0t/radical#83; 2 added trp.py + livearea.py validation & VPK packing, xob0t/radical#77, #78; 1 added
# verified Vita VPK web-base exporter, app0:/ radical-game.txt generator, streaming zip_stream.js, worker_helpers.js,
# livearea.py).
API = {"pipeline": 4, "run_harness": 2, "vita_target": 8, "texture_pack": 8, "web_builder": 4}
_reported = set()


def radical_env():
    """(value, variable) for the Radical checkout the environment names, or (None, None). RADICAL_ROOT is the variable;
    RADICAL, which tools/port.py once read, is a deprecated alias: taken with a warning when RADICAL_ROOT isn't set, and
    an error when both name different checkouts (the wrapper and the packer would use two Radicals)."""
    root, old = os.environ.get("RADICAL_ROOT"), os.environ.get("RADICAL")
    if old:
        if root and Path(root).resolve() != Path(old).resolve():
            sys.exit(f"RADICAL_ROOT={root} and RADICAL={old} name two Radical checkouts. RADICAL is a deprecated alias of "
                     "RADICAL_ROOT: unset it")
        if not root:
            if "RADICAL" not in _reported:
                _reported.add("RADICAL")
                print("RADICAL is deprecated: set RADICAL_ROOT to the Radical checkout instead", file=sys.stderr, flush=True)
            return old, "RADICAL"
    return (root, "RADICAL_ROOT") if root else (None, None)


def port_env():
    """(value, variable) for the T2D Vita port checkout the environment names, or (None, None). T2D_PORT is the
    variable; T2D_VITA_PORT, which tools/port.py once read, is a deprecated alias: taken with a warning when T2D_PORT
    isn't set, and an error when both name different checkouts."""
    root, old = os.environ.get("T2D_PORT"), os.environ.get("T2D_VITA_PORT")
    if old:
        if root and Path(root).resolve() != Path(old).resolve():
            sys.exit(f"T2D_PORT={root} and T2D_VITA_PORT={old} name two T2D Vita port checkouts. T2D_VITA_PORT is a "
                     "deprecated alias of T2D_PORT: unset it")
        if not root:
            if "T2D_VITA_PORT" not in _reported:
                _reported.add("T2D_VITA_PORT")
                print("T2D_VITA_PORT is deprecated: set T2D_PORT to the T2D Vita port checkout instead",
                      file=sys.stderr, flush=True)
            return old, "T2D_VITA_PORT"
    return (root, "T2D_PORT") if root else (None, None)


def _find(env, name, marker):
    given = os.environ.get(env)
    if env == "RADICAL_ROOT":
        given, env = radical_env()
        given, env = given or None, env or "RADICAL_ROOT"
    elif env == "T2D_PORT":
        given, env = port_env()
        given, env = given or None, env or "T2D_PORT"
    if given:
        p = Path(given).resolve()
        if not (p / marker).is_file():
            sys.exit(f"{env}={given}: no {marker} there")
        return p
    for parent in REPO.parents:
        for cand in (parent / name, parent / "projects" / name):
            if (cand / marker).is_file():
                return cand.resolve()
    sys.exit(f"can't find {name}: set {env} to its checkout (looked next to {REPO} and in each parent's projects/)")


def git_revision(path):
    """The checkout's HEAD, with "+changes" if its tracked files differ from it; None if git can't say."""
    try:
        rev = subprocess.run(["git", "-C", str(path), "rev-parse", "--short=12", "HEAD"], capture_output=True,
                             text=True, timeout=30).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(path), "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (rev + ("+changes" if dirty else "")) if rev else None


def radical_api(root):
    """Radical's tools/api.json, or exits: a Radical without one predates the game-pack pipeline this repo uses."""
    f = Path(root) / "tools" / "api.json"
    if not f.is_file():
        sys.exit(f"{root} has no tools/api.json: it is older than the Radical this repo needs "
                 f"(pipeline {API['pipeline']}, run harness {API['run_harness']}); update it")
    try:
        api = json.loads(f.read_text(encoding="utf-8"))
    except ValueError as e:
        sys.exit(f"{f}: {e}")
    return api


def check_api(root, needs):
    api = radical_api(root)
    for k in needs:
        if api.get(k) != API[k]:
            sys.exit(f"Radical at {root} has {k} API {api.get(k)}; this repo is written for {API[k]}. Use a Radical "
                     f"checkout of that version, or update this repo")
    return api


def exe_status(root):
    """(up to date, why) for Radical's build/radical.exe against its checkout's sources: `ninja -n` in build/ must
    have no work to do. Without a build/build.ninja or ninja, the exe's time is compared with the newest source's."""
    root = Path(root)
    exe = root / "build" / "radical.exe"
    if not exe.is_file():
        return False, f"no {exe}: build Radical (cmake -G Ninja -B build && cmake --build build)"
    ninja = shutil.which("ninja")
    if ninja and (root / "build" / "build.ninja").is_file():
        try:
            r = subprocess.run([ninja, "-C", str(root / "build"), "-n"], capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, f"ninja -n in {root / 'build'} failed ({e})"
        if r.returncode != 0:
            return False, f"ninja -n in {root / 'build'} failed: {(r.stdout + r.stderr).strip().splitlines()[-1:]}"
        if "no work to do" in r.stdout:
            return True, "up to date (ninja -n: no work to do)"
        steps = [l for l in r.stdout.splitlines() if l.startswith("[")]
        return False, f"{exe} is older than its sources: ninja -n in {root / 'build'} would run {len(steps)} steps"
    newest = max((f.stat().st_mtime for d in ("runtime", "hosts") for f in (root / d).rglob("*")
                  if f.is_file() and f.suffix in (".cpp", ".h", ".c", ".cmake")), default=0)
    newest = max([newest] + [(root / f).stat().st_mtime for f in ("CMakeLists.txt",) if (root / f).is_file()])
    if exe.stat().st_mtime < newest:
        return False, f"{exe} is older than a source in runtime/ or hosts/ (no ninja to ask)"
    return True, "newer than every source in runtime/ and hosts/ (no ninja to ask)"


def radical(needs=("pipeline",), exe=True, root=None):
    """Radical's root, checked: the API versions in needs, and (exe) that build/radical.exe is current. Prints which
    checkout it is, once per process."""
    if root is not None:
        root = Path(root).resolve()
        if not (root / "tools" / "recovered" / "build.py").is_file():
            sys.exit(f"{root}: no tools/recovered/build.py there")
    else:
        root = _find("RADICAL_ROOT", "radical", "tools/recovered/build.py")
    api = check_api(root, needs)
    status = ""
    if exe:
        ok, why = exe_status(root)
        if not ok:
            sys.exit(f"Radical at {root}: {why}. Rebuild it: cmake --build {root / 'build'}")
        status = f"; build/radical.exe {why}"
    if root not in _reported:
        _reported.add(root)
        print(f"radical: {root} (git {git_revision(root) or 'unknown'}, pipeline API {api.get('pipeline')}, "
              f"run harness API {api.get('run_harness')}{status})", file=sys.stderr, flush=True)
    return root


def port():
    p = _find("T2D_PORT", "t2d-no-fate-vita", "tools/downgrade/repairs/Engine.cs")
    return p


def sources():
    """What a build or run here used: this repo's, Radical's and the port's revisions, for its record."""
    root = _find("RADICAL_ROOT", "radical", "tools/recovered/build.py")
    return {"t2d-radical": git_revision(REPO), "radical": {"path": str(root), "git": git_revision(root),
                                                         "api": radical_api(root)},
            "t2d-no-fate-vita": {"path": str(port()), "git": git_revision(port())}}


def radical_tools(*subdirs, exe=True, needs=None):
    """Puts Radical's tools/<subdir> folders on sys.path (for `import common`, `import build` and so on) and returns
    Radical's root, checked as radical() says: the run-harness API for tools/coverage, the pipeline API for
    tools/recovered, plus any extra APIs in `needs`."""
    want = {"coverage": "run_harness", "recovered": "pipeline"}
    merged = sorted({want.get(s, "pipeline") for s in subdirs} | set(needs or ()))
    root = radical(needs=tuple(merged), exe=exe)
    for s in subdirs:
        sys.path.insert(0, str(root / "tools" / s))
    return root
