"""Build a browser release on a trusted host with the local game and compiler."""

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import locate  # noqa: E402


def run(script, *args):
    subprocess.run([sys.executable, "-I", script, *args], cwd=REPO, check=True)


def main():
    # Check the same PC build that stage_web uses before starting a long Vita build.
    radical = locate.radical(needs=("pipeline", "vita_target", "texture_pack", "web_builder"), exe=True)
    schemas = radical / "work" / "typetrees"
    if not os.environ.get("T2D_PROBE_BUILD"):
        run("recovered/build.py", "--arch", "x64", "--backend", "dn2cpp")
    run("recovered/build.py", "--arch", "armv7", "--backend", "dn2cpp",
        "--precompile-shaders", "--precompile-backend", "psp2cgc", "--schemas", schemas)
    run("scripts/vita/stage_web.py", "--backend", "dn2cpp", "--require-dn2cpp", "--bundle")


if __name__ == "__main__":
    main()
