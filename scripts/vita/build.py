"""Builds T2D for the PS Vita under Radical, and optionally runs it on Vita3K on green.

    python -I scripts/vita/build.py [--game "<T2D folder>"] [--no-stage] [--no-texture-pack] [stage ...]
                                    [-- more options for build.py]
    python -I scripts/vita/build.py --run [--frames N] [--seconds S] [--env RADICAL_NAME=value]... [--instance N]

Building, in order:
1. recovered/build.py --arch armv7: Radical's recovered-IL pipeline with this repo's game pack, for the Vita target
   (Radical's docs/vita-game.md): repair, then UnityLinker and il2cpp.exe for 32-bit ARM, the package, and the VPK
   compiled with vitasdk on green. Stages and other options are passed on (for example `link il2cpp package vpk` after
   a PC build has made the repaired IL, or `--rewind-output <dir>`). --arch and --game are this wrapper's: the build is
   armv7, and --game, given once, goes to both steps. Any spelling of them after -- (--arch x64, --arch=x64, a prefix
   such as --ar or --gam) is refused, as recovered/build.py refuses --pack and --work.
The VPK is work/recovered-build/armv7/vpk/radical_vita_game.vpk. Its radical-game.txt names the texture pack's
   manifest on the Vita (the pack's vita.texture_pack, ux0:radical-data/t2d/texture-pack-f8/manifest.bin: a folder
   for the manifest format the packer writes), which the game host opens before the first scene.
2. The texture pack: tools/atlas-repack/pack.py --reuse (RGBA 4444, the Vita's format; it reads the recover stage's
   output, so it runs after step 1; docs/atlas-repack.md), with --radical set to the Radical checkout this wrapper took
   (scripts/locate.py), so both use one Radical. The pack in work/texture-pack/rgba4444 is kept only if its report
   records these very inputs (the build, the source PNGs, the recovered assembly, the scenes, the declared passes'
   DXBC and Cg digests, the options and the packer's version) and its manifest is the one recorded; otherwise it is
   built again.
3. scripts/vita/stage_data.py: Radical's build identity check on the install (GameAssembly.dll and global-metadata.dat
   matching a build in game-pack.json by SHA-256), then T2D's data folder, Radical's schemas and the texture pack to
   green's ux0:radical-data, where the pack's vita section says (ux0:radical-data/t2d/Data,
   ux0:radical-data/t2d/texture-pack-f8). Nothing is sent if the check fails, and nothing that is already there
   unchanged.
--no-stage skips steps 2 and 3 (the build itself makes the same build identity check before it reads the game).
--no-texture-pack skips step 2 and leaves the staged pack as it is; the VPK still names it, and a run without it
stops (the host refuses to run untextured: the atlases don't fit).

--run runs that VPK headless on Vita3K on green under the shared instance lock (Radical's tools/recovered/vita_emu.sh;
rubinite-vita's docs/console-queue.md), with --frames, --env and --input (an input script) passed to the game host's
run.txt. Before it starts, it takes a hold on the texture pack's published version in the folder the VPK's own
radical-game.txt names (stage_data.py hold_texture_pack: under the pack's staging lock, the version the link names,
held with a shared flock on green until the run ends; an older VPK holds the folder of its own format) and
passes that version's own folder and its manifest's SHA-256 to the host (RADICAL_TEXTURE_PACK and
RADICAL_TEXTURE_PACK_SHA256). A pack published while the run goes doesn't reach it, and its version isn't deleted
under it. An --env RADICAL_TEXTURE_PACK=... of its own (none, for example) takes no hold. The saves stay on the instance between runs; --clear-saves starts from none. The results go to
work/vita/emu/<run>/: radical.log, icall-report.txt, screenshots, the saves and Vita3K's own log and screenshots. The
run fails unless the game ended this run with exit 0 (and, with --frames, ran that many frames).

Every run is hidden and silent by construction: Vita3K runs headless on green, and its audio goes nowhere.
"""

import argparse
import contextlib
import importlib.util
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import locate  # noqa: E402

AOT_BACKENDS = ("il2cpp", "dn2cpp")
VPK = locate.WORK / "recovered-build" / "armv7" / "vpk" / "radical_vita_game.vpk"
TEXTURE_PACK = locate.WORK / "texture-pack" / "rgba4444" / "manifest.bin"  # tools/atlas-repack/pack.py's default
OWNED = ("arch", "game", "backend")  # this wrapper's options: never forwarded


def vpk_path(backend="il2cpp"):
    if backend == "dn2cpp":
        return locate.WORK / "recovered-build" / "armv7-dn2cpp" / "vpk" / "radical_vita_game.vpk"
    return VPK


def owned(args):
    """The arguments that would set --arch or --game: the option, its = form, or any prefix of it (--ar, --gam). Only
    arguments before a bare -- are options."""
    out = []
    for a in args:
        if a == "--":
            break
        if not a.startswith("--") or len(a) < 3:
            continue
        name = a[2:].split("=", 1)[0]
        if any(o.startswith(name) for o in OWNED):
            out.append(a)
    return out


def _check_backend_support(radical, backend):
    """Checks that the selected Radical checkout supports `--backend <backend>`."""
    if backend == "il2cpp":
        return
    build_py = Path(radical) / "tools" / "recovered" / "build.py"
    try:
        text = build_py.read_text(encoding="utf-8")
    except OSError as exc:
        sys.exit(f"can't read {build_py} to verify --backend {backend} support: {exc}")
    if "'--backend'" not in text and '"--backend"' not in text:
        sys.exit(f"Radical at {radical} does not support --backend {backend} yet "
                 f"(update Radical to include xob0t/radical#72)")


def build(a, rest):
    # Radical's armv7 target (its docs/vita-game.md), and a host that reads the pack's manifest format.
    # Only building the texture pack invokes PC radical.exe (--probe programs); Vita-only builds don't need it.
    radical = locate.radical(needs=("pipeline", "vita_target", "texture_pack"),
                             exe=not a.no_stage and not a.no_texture_pack)
    game = ["--game", a.game] if a.game else []
    backend = getattr(a, "backend", "il2cpp") or "il2cpp"
    _check_backend_support(radical, backend)
    backend_args = ["--backend", backend] if backend != "il2cpp" else []
    cmd = [sys.executable, "-I", str(REPO / "recovered" / "build.py"), "--arch", "armv7"] + backend_args + game + list(a.stages) + rest
    rc = subprocess.run(cmd).returncode
    if rc != 0:
        sys.exit(rc)
    if a.no_stage:
        return
    if not a.no_texture_pack:
        # The pack, kept only if built from these very inputs, with the Radical this wrapper took.
        if subprocess.run(pack_command(radical, game)).returncode != 0:
            sys.exit("building the texture pack failed (see above); nothing was staged")
    cmd = [sys.executable, "-I", str(HERE / "stage_data.py")] + game
    cmd += ["--no-texture-pack"] if a.no_texture_pack else []
    if subprocess.run(cmd).returncode != 0:
        sys.exit("staging failed (see above)")


def pack_command(radical, game):
    """tools/atlas-repack/pack.py --reuse, given the Radical checkout explicitly."""
    return [sys.executable, "-I", "-B", str(REPO / "tools" / "atlas-repack" / "pack.py"), "--reuse",
            "--radical", str(radical), "--out", str(TEXTURE_PACK.parent)] + game


def run_console(a, radical, vpk=None):
    """--run --console HOST: Radical's tools/vita-console/run.py on the console, inside its lock (rubinite-vita's
    lock.py run vita-device). The host pins the texture pack staged there by its manifest's SHA-256."""
    tool = radical / "tools" / "vita-console" / "run.py"
    if not tool.is_file():
        sys.exit(f"{radical} has no tools/vita-console/run.py: running on a console needs Radical's console tools")
    vpk_file = vpk if vpk is not None else vpk_path(getattr(a, "backend", "il2cpp") or "il2cpp")
    cmd = [sys.executable, "-I", str(tool), "--host", a.console, "game", "--vpk", str(vpk_file),
           "--out", str(locate.WORK / "vita" / "console"), "--seconds", str(a.seconds)]
    if a.frames is not None:
        cmd += ["--frames", str(a.frames)]
    for e in a.env:
        cmd += ["--env", e]
    if a.input:
        cmd += ["--input", str(Path(a.input).resolve())]
    cmd += ["--keep-cache"] if a.keep_cache else []
    cmd += ["--clear-saves"] if a.clear_saves else []
    stage = stage_data()
    env = stage.console_lock_env(a.console)  # Radical's binding of the host to its lock file; .151 or a typo exits
    lock = ["uv", "run", "tools/downgrade/lock.py", "run", "vita-device", f"t2d-radical: game run on {a.console}",
            "--wait", "3600", "--"]
    sys.exit(subprocess.run(lock + cmd, cwd=stage.rubinite(), env=env).returncode)


def run(a):
    radical = locate.radical(needs=("pipeline", "vita_target"), exe=False)
    backend = getattr(a, "backend", "il2cpp") or "il2cpp"
    vpk_file = vpk_path(backend)
    if not vpk_file.is_file():
        hint = f" --backend {backend}" if backend != "il2cpp" else ""
        sys.exit(f"no {vpk_file}: build it first (python -I scripts/vita/build.py{hint})")
    if a.console:
        return run_console(a, radical, vpk=vpk_file)
    bash = shutil.which("bash")
    if not bash:
        sys.exit("no bash on PATH (Git Bash runs Radical's tools/recovered/vita_emu.sh)")
    cmd = [bash, str(radical / "tools" / "recovered" / "vita_emu.sh"), "--vpk", str(vpk_file),
           "--out", str(locate.WORK / "vita" / "emu"), "--instance", str(a.instance), "--seconds", str(a.seconds)]
    if a.frames is not None:
        cmd += ["--frames", str(a.frames)]
    own_pack = any(e.split("=", 1)[0] in ("RADICAL_TEXTURE_PACK", "RADICAL_TEXTURE_PACK_SHA256") for e in a.env)
    for e in a.env:
        cmd += ["--env", e]
    if a.input:
        cmd += ["--input", str(Path(a.input).resolve())]
    if a.keep_cache:
        cmd.append("--keep-cache")
    if a.clear_saves:
        cmd.append("--clear-saves")
    stage = stage_data()
    # The pack the VPK itself names: a VPK built before a newer manifest format still holds the folder of its own.
    hold = contextlib.nullcontext(None) if own_pack else stage.hold_texture_pack(vita_path=vpk_texture_pack(vpk_file))
    with hold as held:
        if held:
            cmd += ["--env", f"RADICAL_TEXTURE_PACK={held.manifest}", "--env", f"RADICAL_TEXTURE_PACK_SHA256={held.sha256}"]
            print(f"texture pack: version {held.version} held for the run ({held.manifest}, manifest SHA-256 "
                  f"{held.sha256[:16]}...)", flush=True)
        rc = subprocess.run(cmd).returncode
    sys.exit(rc)


def vpk_texture_pack(vpk):
    """The texture_pack the VPK's radical-game.txt names (its manifest's path on the Vita), or "" if none."""
    try:
        with zipfile.ZipFile(vpk) as z:
            text = z.read("radical-game.txt").decode("utf-8")
    except (OSError, KeyError, zipfile.BadZipFile, UnicodeDecodeError) as e:
        sys.exit(f"{vpk}: no readable radical-game.txt ({e}); build the VPK again")
    for line in text.splitlines():
        key, _, value = line.strip().partition(" ")
        if key == "texture_pack":
            return value.strip()
    return ""


def stage_data():
    """scripts/vita/stage_data.py, for its hold on the published texture pack."""
    spec = importlib.util.spec_from_file_location("t2d_stage_data", HERE / "stage_data.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    rest = []
    if "--" in args:
        i = args.index("--")
        args, rest = args[:i], args[i + 1:]
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], allow_abbrev=False)
    ap.add_argument("stages", nargs="*", help="recovered/build.py's stages (default: all, vpk included)")
    ap.add_argument("--backend", choices=AOT_BACKENDS, default="il2cpp",
                    help="AOT backend: il2cpp (default) or dn2cpp (clean-room MIT IL-to-C++17 + bdwgc)")
    ap.add_argument("--game", help="the T2D install (default: the pack's game.install)")
    ap.add_argument("--no-stage", action="store_true", help="don't build the texture pack or stage anything on green")
    ap.add_argument("--no-texture-pack", action="store_true",
                    help="don't build or stage the texture pack (the staged one stays as it is)")
    ap.add_argument("--run", action="store_true", help="run the built VPK on Vita3K instead of building")
    ap.add_argument("--frames", type=int)
    ap.add_argument("--seconds", type=int, default=120)
    ap.add_argument("--instance", type=int, default=44)
    ap.add_argument("--console", metavar="HOST",
                    help="with --run: run on this PS Vita console (its address; no default) instead of Vita3K")
    ap.add_argument("--env", action="append", default=[], metavar="RADICAL_NAME=value")
    ap.add_argument("--keep-cache", action="store_true", help="keep the previous run's GXP shader cache")
    ap.add_argument("--input", help="an input script (Radical's runtime/input/script.cpp) for the run")
    ap.add_argument("--clear-saves", action="store_true", help="start the run with no saves on the instance")
    a = ap.parse_args(args)
    bad = owned(rest)
    if bad:
        sys.exit(f"{', '.join(bad)}: --arch, --game and --backend are this wrapper's (armv7; give them before --)")
    if a.run:
        if a.stages or rest or a.no_stage or a.no_texture_pack:
            sys.exit("--run takes no stages and no build options")
        run(a)
    else:
        if a.frames is not None or a.env or a.keep_cache or a.input or a.clear_saves or a.console:
            sys.exit("--frames, --env, --input, --clear-saves, --keep-cache and --console are for --run")
        build(a, rest)


if __name__ == "__main__":
    main()
