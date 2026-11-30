"""Builds T2D's code from Rewind-recovered IL with Radical's pipeline and this repo's game pack.

    python -I recovered/build.py [any option or stage of Radical's tools/recovered/build.py]

It runs Radical's tools/recovered/build.py with --pack recovered (game-pack.json here) and --work work (this repo's
work/), with T2D_PORT set to the T2D Vita port's checkout, which the pack's toolchain paths name. Radical and the port
are found as scripts/locate.py says (RADICAL_ROOT, T2D_PORT, or the sibling checkouts). Everything else is passed on:
stages, --arch, --config, --game, --recovered InControl, --rewind-output.

Radical's build.py first checks the install (Valve's steam_api64.dll, Steam build 24040403 by SHA-256) and stops
before it reads the game if either check fails. It needs Radical's build/radical.exe for that check.
"""

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import locate  # noqa: E402


def main():
    radical = locate.radical()
    env = dict(os.environ, T2D_PORT=str(locate.port()))
    for opt in ("--pack", "--work"):
        if any(a == opt or a.startswith(opt + "=") for a in sys.argv[1:]):
            sys.exit(f"{opt} is set by this wrapper")
    cmd = [sys.executable, "-I", str(radical / "tools" / "recovered" / "build.py"), "--pack", str(HERE),
           "--work", str(locate.WORK), *sys.argv[1:]]
    sys.exit(subprocess.run(cmd, env=env).returncode)


if __name__ == "__main__":
    main()
