"""Builds T2D for the PS Vita under Radical, and optionally runs it on Vita3K on the Vita host.

    python -I scripts/vita/build.py [--game "<T2D folder>"] [--no-stage] [--no-texture-pack]
                                    [--no-livearea] [--no-trophies]
                                    [--precompile-shaders | --first-launch-shaders | --vita-shader-cache DIR | --no-shaders | --release]
                                    [stage ...] [-- more options for build.py]
    python -I scripts/vita/build.py --run [--frames N] [--seconds S] [--env RADICAL_NAME=value]... [--instance N]

Shader modes (matching MRB / SUPERHOT / Rubinite):
- Local development builds default to `--precompile-shaders` when the `package` stage runs, compiling GXP blobs
  locally on PC (`psp2cgc` / Vita3K) into `app0:shader-cache.bin` for fast iteration.
- Release builds (`--release`, or explicit `--first-launch-shaders`) export `app0:cg-jobs.bin` so the PS Vita
  compiles shaders once on first launch via `libshacccg.suprx` with a resumable progress bar. `--release` refuses
  precompiled caches, `--no-shaders`, `--no-livearea`, `--no-trophies`, and `--vita-test-controls`, and verifies the
  resulting VPK. `--no-shaders` opts out to on-demand runtime compilation.

Building, in order:
1. recovered/build.py --arch armv7 --backend dn2cpp: Radical's recovered-IL pipeline with this repo's game pack, for
   the Vita target (Radical's docs/vita-game.md): repair, then UnityLinker and dn2cpp (Radical's clean-room IL-to-C++17
   backend, the Vita's only one since Radical's vita_target 9) for 32-bit ARM, the package, and the VPK compiled with
   vitasdk on the Vita host. Stages and other options are passed on (for example `link il2cpp package vpk` after
   a PC build has made the repaired IL, or `--rewind-output <dir>`). --arch, --game and --backend are this wrapper's:
   the build is armv7 with dn2cpp, and --game, given once, goes to both steps. Any spelling of them after -- (--arch
   x64, --arch=x64, a prefix such as --ar or --gam) is refused, as recovered/build.py refuses --pack and --work.
   --backend dn2cpp is the default and the only choice; --backend il2cpp (Unity's libil2cpp Vita track, retired in
   Radical's vita_target 9) is refused.
The VPK is work/recovered-build/armv7-dn2cpp/vpk/radical_vita_game.vpk. Its radical-game.txt names the texture pack's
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
   the Vita host's ux0:radical-data, where the pack's vita section says (ux0:radical-data/t2d/Data,
   ux0:radical-data/t2d/texture-pack-f8). Nothing is sent if the check fails, and nothing that is already there
   unchanged.
--no-stage skips steps 2 and 3 (the build itself makes the same build identity check before it reads the game).
--no-texture-pack skips step 2 and leaves the staged pack as it is; the VPK still names it, and a run without it
stops (the host refuses to run untextured: the atlases don't fit).

--run runs that VPK headless on Vita3K on the Vita host under the shared instance lock (Radical's
tools/recovered/vita_emu.sh,
which takes vita3k-<n> through Radical's tools/vita-console/lock.py), with --frames, --env and --input (an input script) passed to the game host's
run.txt. Before it starts, it takes a hold on the texture pack's published version in the folder the VPK's own
radical-game.txt names (stage_data.py hold_texture_pack: under the pack's staging lock, the version the link names,
held with a shared flock on the Vita host until the run ends; an older VPK holds the folder of its own format) and
passes that version's own folder and its manifest's SHA-256 to the host (RADICAL_TEXTURE_PACK and
RADICAL_TEXTURE_PACK_SHA256). A pack published while the run goes doesn't reach it, and its version isn't deleted
under it. An --env RADICAL_TEXTURE_PACK=... of its own (none, for example) takes no hold. The saves stay on the instance between runs; --clear-saves starts from none. The results go to
work/vita/emu/<run>/: radical.log, icall-report.txt, screenshots, the saves and Vita3K's own log and screenshots. The
run fails unless the game ended this run with exit 0 (and, with --frames, ran that many frames).

Every run is hidden and silent by construction: Vita3K runs headless on the Vita host, and its audio goes nowhere.
The Vita host (an ssh destination and its folder) comes from Radical's local config (its docs/local-config.md).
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

# The Vita's AOT backend: dn2cpp, its only one since Radical's vita_target 9 (libil2cpp's Vita track is retired).
BACKEND = "dn2cpp"
VPK = locate.WORK / "recovered-build" / "armv7-dn2cpp" / "vpk" / "radical_vita_game.vpk"
TEXTURE_PACK = locate.WORK / "texture-pack" / "rgba4444" / "manifest.bin"  # tools/atlas-repack/pack.py's default
LIVEAREA_DIR = locate.WORK / "livearea"
TROPHY_TRP = locate.WORK / "trophies" / "TROPHY.TRP"
TROPHY_COMM_ID = "TNFR00001_00"
OWNED = ("arch", "game", "backend", "pack", "work", "no-livearea", "no-trophies", "export-trophies")
_TRP_MAGIC = b"\xdc\xa2\x4d\x00"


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


def _has_opt(args, name):
    """Whether `args` before any bare `--` explicitly sets `--<name>` or `--<name>=...`."""
    flag = f"--{name}"
    prefix = f"--{name}="
    for a in args:
        if a == "--":
            break
        if a == flag or a.startswith(prefix):
            return True
    return False


def _strip_opt(args, name):
    """Returns `args` with `--<name> <val>` / `--<name>=<val>` removed (only before any bare `--`)."""
    flag = f"--{name}"
    prefix = f"--{name}="
    out = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            out.extend(args[i:])
            break
        if a == flag:
            i += 2
            continue
        if a.startswith(prefix):
            i += 1
            continue
        out.append(a)
        i += 1
    return out


def _strip_flag(args, name):
    """Returns `args` with boolean flag `--<name>` removed (only before any bare `--`)."""
    flag = f"--{name}"
    out = []
    for i, a in enumerate(args):
        if a == "--":
            out.extend(args[i:])
            break
        if a == flag:
            continue
        out.append(a)
    return out


def shader_mode(a, rest, *, package_running=True):
    """Resolves the Vita shader preparation mode for `a` and `rest`.

    Returns one of:
    - "precompile": precompile GXP blobs on PC (--precompile-shaders) into app0:shader-cache.bin (local dev default)
    - "first-launch": export app0:cg-jobs.bin (--first-launch-shaders) for on-device first-launch compilation
    - "cache": pack an explicit precompiled directory (--vita-shader-cache)
    - "on-demand": ship neither (runtime compilation on demand; local dev only)
    """
    has_precomp = bool(getattr(a, "precompile_shaders", False)) or _has_opt(rest, "precompile-shaders")
    has_first = bool(getattr(a, "first_launch_shaders", False)) or _has_opt(rest, "first-launch-shaders")
    has_cache = bool(getattr(a, "vita_shader_cache", None)) or _has_opt(rest, "vita-shader-cache")
    has_none = bool(getattr(a, "no_shaders", False)) or _has_opt(rest, "no-shaders")
    release = bool(getattr(a, "release", False))
    chosen = sum(bool(x) for x in (has_precomp, has_first, has_cache, has_none))
    if chosen > 1:
        raise ValueError(
            "Choose at most one of --precompile-shaders, --first-launch-shaders, "
            "--vita-shader-cache, or --no-shaders."
        )
    if chosen and not package_running:
        raise ValueError("Shader options require the package stage. Use package vpk to change shaders.")
    if release:
        if has_precomp or has_cache:
            raise ValueError(
                "Precompiled shaders are for local builds only. Rebuild with --first-launch-shaders."
            )
        if has_none:
            raise ValueError(
                "Release builds need cg-jobs.bin. Rebuild with --first-launch-shaders."
            )
        if getattr(a, "no_livearea", False):
            raise ValueError("Release builds require PS Vita LiveArea art; remove --no-livearea.")
        if getattr(a, "no_trophies", False):
            raise ValueError("Release builds require PS Vita trophies; remove --no-trophies.")
        if _has_opt(rest, "vita-test-controls"):
            raise ValueError("Release builds cannot enable --vita-test-controls.")
        return "first-launch"
    if has_first:
        return "first-launch"
    if has_cache:
        return "cache"
    if has_none:
        return "on-demand"
    return "precompile"


def verify_release_vpk(vpk_path):
    """Checks that a release VPK ships cg-jobs.bin + TROPHY.TRP and excludes precompiled caches and test controls."""
    vpk = Path(vpk_path)
    if not vpk.is_file():
        raise ValueError(f"Release VPK missing: {vpk}")
    with zipfile.ZipFile(vpk, "r") as zf:
        names = set(zf.namelist())
        lower = {n.lower(): n for n in names}
        precomp = sorted(n for n in names if n.lower() == "shader-cache.bin" or n.lower().startswith("shader-cache/"))
        if precomp:
            raise ValueError(
                "Precompiled shaders are for local builds only. Rebuild with --first-launch-shaders "
                f"(found {', '.join(precomp)} in {vpk.name})."
            )
        if "cg-jobs.bin" not in lower:
            raise ValueError(f"Release VPK needs cg-jobs.bin. Rebuild with --first-launch-shaders ({vpk.name}).")
        jobs_name = lower["cg-jobs.bin"]
        jobs_info = zf.getinfo(jobs_name)
        web_builder = locate.radical(needs=("web_builder",), exe=False) / "tools" / "web-builder"
        sys.path.insert(0, str(web_builder))
        try:
            import cg_jobs
        finally:
            sys.path.pop(0)
        try:
            jobs = cg_jobs.decode_cg_jobs(zf.read(jobs_name))
        except cg_jobs.CgJobsError as exc:
            raise ValueError(f"Invalid cg-jobs.bin: {exc}") from exc
        if not jobs or any(not job.source for job in jobs):
            raise ValueError("Release VPK needs nonempty shader jobs in cg-jobs.bin.")
        trophy_member = f"sce_sys/trophy/{TROPHY_COMM_ID}/TROPHY.TRP"
        if trophy_member not in names:
            raise ValueError(f"Release VPK is missing {trophy_member} ({vpk.name}).")
        trp_info = zf.getinfo(trophy_member)
        if trp_info.file_size < len(_TRP_MAGIC):
            raise ValueError(f"Release VPK has an empty or truncated {trophy_member} ({trp_info.file_size} bytes).")
        with zf.open(trophy_member, "r") as stream:
            trp_magic = stream.read(len(_TRP_MAGIC))
        if trp_magic != _TRP_MAGIC:
            raise ValueError(
                f"Release VPK {trophy_member} has unexpected header {trp_magic!r} (expected {_TRP_MAGIC!r})."
            )
        if "radical-game.txt" not in lower:
            raise ValueError(f"Release VPK is missing radical-game.txt ({vpk.name}).")
        cfg = zf.read(lower["radical-game.txt"]).decode("utf-8", errors="replace")
        for line in cfg.splitlines():
            parts = line.strip().split()
            if not parts:
                continue
            key = parts[0].lower()
            if key == "shader_cache":
                raise ValueError(f"Release VPK radical-game.txt sets shader_cache: {line.strip()}")
            if key == "test_controls" and len(parts) > 1 and parts[1].lower() not in ("0", "false", "off"):
                raise ValueError(f"Release VPK radical-game.txt enables test_controls: {line.strip()}")
    return jobs_info.file_size


def generate_vita_assets(radical, game_dir, *, want_livearea=True, want_trophies=True):
    """Generates verified LiveArea files (`work/livearea/`) and/or 33-trophy `work/trophies/TROPHY.TRP`.

    Checks game build identity and recover provenance before reading `resources.assets` or `Assembly-CSharp.dll`.
    Returns `(livearea_dir_or_None, trophy_trp_or_None)`.
    """
    if not want_livearea and not want_trophies:
        return None, None

    for p in (
        str(Path(radical) / "tools" / "web-builder"),
        str(REPO / "tools" / "atlas-repack"),
        str(REPO / "tools"),
    ):
        if p not in sys.path:
            sys.path.insert(0, p)

    import frametable
    import packs as packs_mod
    import port as port_mod
    import t2d_provenance as provenance
    import t2d_livearea
    import t2d_trophies

    game_path = Path(game_dir) if game_dir else port_mod.DEFAULT_GAME
    try:
        build_name = port_mod.check_game(str(game_path), str(radical))
        asm_bytes, _record = provenance.assembly_bytes(None, build_name)
    except (port_mod.Refused, provenance.Refused) as exc:
        sys.exit(f"refusing to generate Vita LiveArea/trophies: {exc}")

    table = frametable.read(asm_bytes, log=lambda *_a: None)
    if table["problems"]:
        sys.exit(f"frame table has {len(table['problems'])} problems (first: {table['problems'][0]})")

    res_assets = Path(game_path) / port_mod.GAME_DATA / "resources.assets"
    text_assets = packs_mod.text_assets(str(res_assets))

    livearea_out = None
    trophy_out = None
    if want_livearea:
        try:
            t2d_livearea.build_livearea_from_resources(
                res_assets, table, out_dir=LIVEAREA_DIR, text_assets=text_assets, strict_store=True
            )
        except (RuntimeError, ValueError, OSError) as exc:
            sys.exit(f"livearea: {exc}; pass --no-livearea to build without LiveArea art")
        livearea_out = LIVEAREA_DIR
    if want_trophies:
        try:
            t2d_trophies.build_trophies_from_resources(
                res_assets, table, out_path=TROPHY_TRP, comm_id=TROPHY_COMM_ID, text_assets=text_assets
            )
        except (RuntimeError, ValueError, OSError) as exc:
            sys.exit(f"trophies: {exc}; pass --no-trophies to build without trophies")
        trophy_out = TROPHY_TRP
    return livearea_out, trophy_out


def build(a, rest):
    # Radical's armv7 target (its docs/vita-game.md), and a host that reads the pack's manifest format.
    # Only building the texture pack invokes PC radical.exe (--probe programs); Vita-only builds don't need it.
    game = ["--game", a.game] if a.game else []
    base_cmd = [sys.executable, "-I", str(REPO / "recovered" / "build.py"), *game]
    forwarded = list(a.stages) + _strip_flag(rest, "no-shaders")
    target = ["--arch", "armv7", "--backend", BACKEND]
    plan = locate.forwarded_stages(target + forwarded)
    package_running = "package" in plan.stages
    vpk_running = "vpk" in plan.stages
    if not plan.stages:
        sys.exit(subprocess.run(base_cmd + target + forwarded).returncode)
    try:
        mode = shader_mode(a, rest, package_running=package_running)
    except ValueError as err:
        sys.exit(str(err))
    want_livearea = vpk_running and not getattr(a, "no_livearea", False) and not _has_opt(rest, "vita-livearea")
    want_trophies = vpk_running and not getattr(a, "no_trophies", False) and not _has_opt(rest, "vita-trophy")

    shader_opts = []
    if package_running:
        if mode == "precompile" and not _has_opt(rest, "precompile-shaders"):
            shader_opts.append("--precompile-shaders")
        elif mode == "first-launch" and not _has_opt(rest, "first-launch-shaders"):
            shader_opts.append("--first-launch-shaders")
        elif mode == "cache" and getattr(a, "vita_shader_cache", None) and not _has_opt(rest, "vita-shader-cache"):
            shader_opts += ["--vita-shader-cache", a.vita_shader_cache]

    needs = ["pipeline", "vita_target", "texture_pack"]
    if want_livearea or want_trophies:
        needs.append("web_builder")
    radical = locate.radical(needs=tuple(needs),
                             exe=not a.no_stage and not a.no_texture_pack)

    if want_livearea or want_trophies:
        pre_vpk = [s for s in plan.stages if s != "vpk"]
        if pre_vpk:
            pre_opts = _strip_opt(_strip_opt(plan.options, "vita-livearea"), "vita-trophy")
            rc = subprocess.run(base_cmd + shader_opts + pre_opts + pre_vpk).returncode
            if rc != 0:
                sys.exit(rc)
        livearea_dir, trophy_trp = generate_vita_assets(
            radical, a.game, want_livearea=want_livearea, want_trophies=want_trophies
        )
        vpk_extra = []
        if livearea_dir is not None:
            vpk_extra += ["--vita-livearea", str(livearea_dir)]
        elif getattr(a, "no_livearea", False) and not _has_opt(rest, "vita-livearea"):
            vpk_extra += ["--no-livearea"]
        if trophy_trp is not None:
            vpk_extra += ["--vita-trophy", f"{TROPHY_COMM_ID}={trophy_trp}"]
        elif getattr(a, "no_trophies", False) and not _has_opt(rest, "vita-trophy"):
            vpk_extra += ["--no-trophies"]
        vpk_args = target + forwarded
        if pre_vpk:
            vpk_rest = _strip_opt(plan.options, "rewind-output")
            vpk_rest = _strip_flag(_strip_flag(_strip_opt(vpk_rest, "vita-shader-cache"),
                                               "precompile-shaders"), "first-launch-shaders")
            vpk_args = vpk_rest + ["vpk"]
        rc = subprocess.run(base_cmd + vpk_extra + vpk_args).returncode
        if rc != 0:
            sys.exit(rc)
    else:
        extra = list(shader_opts)
        if getattr(a, "no_livearea", False) and not _has_opt(rest, "vita-livearea"):
            extra.append("--no-livearea")
        if getattr(a, "no_trophies", False) and not _has_opt(rest, "vita-trophy"):
            extra.append("--no-trophies")
        cmd = base_cmd + target + extra + forwarded
        rc = subprocess.run(cmd).returncode
        if rc != 0:
            sys.exit(rc)
    if getattr(a, "release", False) and vpk_running:
        try:
            jobs_size = verify_release_vpk(VPK)
        except ValueError as err:
            sys.exit(str(err))
        print(
            f"release VPK verified: {VPK} "
            f"(cg-jobs.bin {jobs_size} bytes, {TROPHY_COMM_ID} TROPHY.TRP, no precompiled cache)",
            flush=True,
        )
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
    """--run --console HOST: Radical's tools/vita-console/run.py on the console, inside its lock (Radical's
    tools/vita-console/lock.py run vita-device, with the host's own lock file). The host pins the texture pack staged
    there by its manifest's SHA-256."""
    tool = radical / "tools" / "vita-console" / "run.py"
    if not tool.is_file():
        sys.exit(f"{radical} has no tools/vita-console/run.py: running on a console needs Radical's console tools")
    vpk_file = vpk if vpk is not None else VPK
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
    env = stage.console_lock_env(a.console)  # Radical's binding of the host to its lock file; an unlisted host exits
    lock = stage.console_lock_command(f"t2d-radical: game run on {a.console}")
    sys.exit(subprocess.run(lock + cmd, env=env).returncode)


def find_bash(radical):
    helper = Path(radical) / "tools" / "find_bash.py"
    if helper.is_file():
        spec = importlib.util.spec_from_file_location("radical_find_bash", helper)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.find_bash()
    return shutil.which("bash")


def run(a):
    radical = locate.radical(needs=("pipeline", "vita_target"), exe=False)
    vpk_file = VPK
    if not vpk_file.is_file():
        sys.exit(f"no {vpk_file}: build it first (python -I scripts/vita/build.py)")
    if a.console:
        return run_console(a, radical, vpk=vpk_file)
    bash = find_bash(radical)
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
    ap.add_argument("--backend", default=BACKEND,
                    help="AOT backend: dn2cpp, the default and the only one (clean-room MIT IL-to-C++17 + bdwgc)")
    ap.add_argument("--game", help="the T2D install (default: the pack's game.install)")
    ap.add_argument("--no-stage", action="store_true",
                    help="don't build the texture pack or stage anything on the Vita host")
    ap.add_argument("--no-texture-pack", action="store_true",
                    help="don't build or stage the texture pack (the staged one stays as it is)")
    ap.add_argument("--no-livearea", action="store_true",
                    help="don't generate or inject PS Vita LiveArea art into the VPK")
    ap.add_argument("--no-trophies", action="store_true",
                    help="don't generate or inject the 33-trophy TROPHY.TRP pack into the VPK")
    ap.add_argument("--precompile-shaders", action="store_true",
                    help="precompile Vita Cg shaders into app0:shader-cache.bin (default for local dev builds)")
    ap.add_argument("--first-launch-shaders", action="store_true",
                    help="export app0:cg-jobs.bin so the Vita compiles shaders once on first launch via libshacccg.suprx")
    ap.add_argument("--vita-shader-cache", metavar="DIR",
                    help="pack an explicit precompiled shader-cache directory into app0:shader-cache.bin")
    ap.add_argument("--no-shaders", action="store_true",
                    help="ship neither shader-cache.bin nor cg-jobs.bin (on-demand runtime compilation; dev only)")
    ap.add_argument("--release", action="store_true",
                    help="build a release VPK with --first-launch-shaders (cg-jobs.bin), LiveArea, trophies, and VPK verification")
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
    if a.backend != BACKEND:
        sys.exit(f"--backend {a.backend}: the PS Vita builds with --backend {BACKEND} only (Radical's vita_target 9 "
                 "retired the libil2cpp Vita track)")
    bad = owned(rest)
    if bad:
        sys.exit(f"{', '.join(bad)}: these are this wrapper's options or reserved by recovered/build.py")
    if a.run:
        if (a.stages or rest or a.no_stage or a.no_texture_pack or a.no_livearea or a.no_trophies
                or a.precompile_shaders or a.first_launch_shaders or a.vita_shader_cache or a.no_shaders or a.release):
            sys.exit("--run takes no stages and no build options")
        run(a)
    else:
        if a.frames is not None or a.env or a.keep_cache or a.input or a.clear_saves or a.console:
            sys.exit("--frames, --env, --input, --clear-saves, --keep-cache and --console are for --run")
        build(a, rest)


if __name__ == "__main__":
    main()
