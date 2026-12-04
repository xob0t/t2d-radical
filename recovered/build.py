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
    args = sys.argv[1:] if argv is None else argv
    bad = reserved(args)
    if bad:
        sys.exit(f"{', '.join(bad)}: --pack and --work are set by this wrapper (recovered/, work/)")
    # vita_target too: the game pack names vita.cg_programs (vita_target 8), which an older Radical's pack loader refuses
    # or, before pack.py knew the key, would not package.
    radical = locate.radical(needs=("pipeline", "vita_target"), exe=False)
    env = dict(os.environ, T2D_PORT=str(locate.port()))
    record = locate.WORK / "recovered" / "sources.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(locate.sources(), indent=2) + "\n", encoding="utf-8")
    sys.exit(subprocess.run(command(radical, args), env=env).returncode)


if __name__ == "__main__":
    main()
