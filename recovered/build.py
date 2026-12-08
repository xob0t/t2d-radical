"""Builds T2D's code from Rewind-recovered IL with Radical's pipeline and this repo's game pack.

    python -I recovered/build.py [any option or stage of Radical's tools/recovered/build.py but --pack and --work]

It runs Radical's tools/recovered/build.py with --pack recovered (game-pack.json here) and --work work (this repo's
work/), with T2D_PORT set to the T2D Vita port's checkout, which the pack's toolchain paths name. Radical and the port
are found as scripts/locate.py says (RADICAL_ROOT, T2D_PORT, or the sibling checkouts, through Radical's
tools/port_locate.py), and Radical must have the pipeline and vita_target APIs this repo is written for. The pack names
no repair engine: Radical's own (tools/recovered/engine) is used. Everything else is passed on: stages, --arch,
--config, --game, --recovered InControl, --rewind-output.

--pack and --work are this wrapper's. Any spelling of them is refused: --pack, --pack=x, and every prefix argparse
would once have taken for them (--pa, --wo=x). Radical's build.py takes no abbreviations either.

Before it runs, it writes work/recovered/sources.json: this repo's, Radical's and the port's git revisions and
Radical's API versions.

Radical's build.py first checks build identity (GameAssembly.dll and global-metadata.dat against the pack's
game.builds by SHA-256) and stops before it reads the game if it doesn't match.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import locate  # noqa: E402

RESERVED = ("pack", "work")
LIVEAREA_DIR = locate.WORK / "livearea"
KNOWN_STAGES = ("tools", "recover", "repair", "link", "il2cpp", "package", "vpk")
PRE_VPK_STAGES = ("recover", "repair", "link", "il2cpp", "package")
_INFO_FLAGS = frozenset({"-h", "--help", "--api-version"})
_VALUE_OPTS = frozenset({
    "--arch", "--config", "--backend", "--game", "--dn2cpp", "--dotnet", "--preserve-list",
    "--rewind", "--signatures", "--engine", "--cecil", "--unity", "--rewind-output",
    "--recovered", "--vita-host", "--vita-jobs", "--vita-heap-mb", "--vita-opt",
    "--vita-gc-time-slice-ms", "--vita-livearea", "--vita-trophy", "--vita-shader-cache",
})


def _head(args):
    return args[:args.index("--")] if "--" in args else args


def _is_armv7(args):
    head = _head(args)
    return "--arch=armv7" in head or any(
        a == "--arch" and i + 1 < len(head) and head[i + 1] == "armv7" for i, a in enumerate(head)
    )


def _has_opt(args, name):
    flag = f"--{name}"
    prefix = f"--{name}="
    return any(a == flag or a.startswith(prefix) for a in _head(args))


def _strip_flag(args, name):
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


def _opt_value(args, name):
    flag = f"--{name}"
    prefix = f"--{name}="
    head = _head(args)
    for i, a in enumerate(head):
        if a == flag and i + 1 < len(head):
            return head[i + 1]
        if a.startswith(prefix):
            return a.split("=", 1)[1]
    return None


def _strip_opt(args, name):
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


def _strip_stages(args):
    out = []
    for i, a in enumerate(args):
        if a == "--":
            out.extend(args[i:])
            break
        if a in KNOWN_STAGES and (i == 0 or args[i - 1] not in _VALUE_OPTS):
            continue
        out.append(a)
    return out


def _insert_before_dd(args, extra):
    if "--" in args:
        i = args.index("--")
        return args[:i] + list(extra) + args[i:]
    return list(args) + list(extra)


def _stages_in(args):
    head = _head(args)
    return [
        a for i, a in enumerate(head)
        if a in KNOWN_STAGES and (i == 0 or head[i - 1] not in _VALUE_OPTS)
    ]


def want_livearea(args):
    """Whether this invocation should auto-generate and inject PS Vita LiveArea art."""
    head = _head(args)
    if any(a in _INFO_FLAGS for a in head):
        return False
    if not _is_armv7(args):
        return False
    if _has_opt(args, "no-livearea") or _has_opt(args, "vita-livearea"):
        return False
    stages = _stages_in(args)
    if "tools" in stages:
        return False
    return (not stages) or ("vpk" in stages)


def export_livearea(radical_root, out_dir=None, *, game_dir=None, force=False):
    """Generates verified PS Vita LiveArea art in `out_dir` (game-extracted bubble + pinned Steam store art)."""
    for p in (str(Path(radical_root) / "tools" / "web-builder"), str(HERE.parent / "tools")):
        if p not in sys.path:
            sys.path.insert(0, p)
    import t2d_livearea  # noqa: E402
    dst = Path(LIVEAREA_DIR if out_dir is None else out_dir)
    try:
        t2d_livearea.build_livearea(out_dir=dst, game_dir=game_dir, radical_root=radical_root, force=force)
    except (RuntimeError, ValueError, OSError) as exc:
        sys.exit(f"livearea: {exc}; pass --no-livearea to build without LiveArea art")
    return dst


def reserved(args):
    """The arguments that would set --pack or --work: the option, its = form, or any prefix of it from two letters
    on (--p alone is a prefix of both). Only arguments before a bare -- are options."""
    out = []
    for a in args:
        if a == "--":
            break
        if not a.startswith("--") or len(a) < 3:
            continue
        name = a[2:].split("=", 1)[0]
        if any(r.startswith(name) for r in RESERVED):
            out.append(a)
    return out


def command(radical, args):
    return [sys.executable, "-I", str(radical / "tools" / "recovered" / "build.py"), "--pack", str(HERE),
            "--work", str(locate.WORK), *args]


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    bad = reserved(args)
    if bad:
        sys.exit(f"{', '.join(bad)}: --pack and --work are set by this wrapper (recovered/, work/)")
    do_livearea = want_livearea(args)
    args = _strip_flag(args, "no-livearea")
    # vita_target too: the game pack names vita.cg_programs (vita_target 8), which an older Radical's pack loader refuses
    # or, before pack.py knew the key, would not package.
    needs = ("pipeline", "vita_target", "web_builder") if do_livearea else ("pipeline", "vita_target")
    radical = locate.radical(needs=needs, exe=False)
    env = dict(os.environ, T2D_PORT=str(locate.port()))
    record = locate.WORK / "recovered" / "sources.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(locate.sources(), indent=2) + "\n", encoding="utf-8")
    if do_livearea:
        stages = _stages_in(args)
        pre_vpk = list(PRE_VPK_STAGES) if not stages else [s for s in stages if s != "vpk"]
        if pre_vpk:
            base_opts = _strip_stages(args)
            rc = subprocess.run(command(radical, _insert_before_dd(base_opts, pre_vpk)), env=env).returncode
            if rc != 0:
                sys.exit(rc)
            la_dir = export_livearea(radical, game_dir=_opt_value(args, "game"))
            vpk_opts = _strip_opt(base_opts, "rewind-output")
            vpk_args = ["--vita-livearea", str(la_dir)] + _insert_before_dd(vpk_opts, ["vpk"])
            sys.exit(subprocess.run(command(radical, vpk_args), env=env).returncode)
        la_dir = export_livearea(radical, game_dir=_opt_value(args, "game"))
        args = ["--vita-livearea", str(la_dir)] + args
    sys.exit(subprocess.run(command(radical, args), env=env).returncode)


if __name__ == "__main__":
    main()
