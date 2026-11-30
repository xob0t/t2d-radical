"""Copies the user's own T2D data and Radical's type-tree schemas to green's emulated ux0, for Radical's Vita engine
probes (Radical's tools/vita-engine/emu.sh --data t2d). It replaces Radical's tools/vita-engine/stage_data.sh, which
had no ownership check.

    python -I scripts/vita/stage_data.py [--game "<T2D folder>"] [--schemas <radical>/work/typetrees] [--dry-run]

First Radical's ownership check, as the recovered build makes it (Radical's tools/recovered/build.py check_game, with
this repo's game pack): Valve's steam_api64.dll beside the metadata, and Steam build 24040403 by SHA-256. If it fails,
nothing is read or sent. Then Terminator 2D NO FATE_Data without il2cpp_data and Plugins (the engine-only probes run no
managed code) goes to /opt/vita3k/data/Vita3K/ux0/radical-data/t2d/Data on green, and the 6000.0.60f1 and 6000.0.51f1
schemas (the game's, and its built-in resources') to radical-data/typetrees. Every file is resolved, and must be a
regular file inside the data folder: a link or junction out of it stops the copy. --dry-run checks and lists, and sends
nothing.

Nothing goes into a repository. The game folder is only read. green is shared: this only writes radical-data, which
no instance's run deletes.
"""

import argparse
import os
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import locate  # noqa: E402

RADICAL = locate.radical_tools("recovered")
import build  # noqa: E402  (Radical's tools/recovered/build.py: the ownership check)
import pack as packs  # noqa: E402

DEST = "/opt/vita3k/data/Vita3K/ux0/radical-data"
NAME = "t2d"  # hosts/vita/main.cpp reads ux0:radical-data/t2d/Data
SCHEMAS = ("6000.0.60f1", "6000.0.51f1")
LEFT_OUT = ("il2cpp_data", "Plugins")


def data_files(root, data):
    """The data folder's files, but LEFT_OUT, each resolved inside it: (resolved file, name in the archive)."""
    data = data.resolve(strict=True)
    if not build.is_under(data, root):
        sys.exit(f"{data} is outside the install {root}")
    out = []
    for dirpath, dirnames, filenames in os.walk(data):
        d = Path(dirpath)
        if d == data:
            dirnames[:] = [n for n in dirnames if n not in LEFT_OUT]
        for n in sorted(dirnames):
            r = (d / n).resolve()
            if not build.is_under(r, data):
                sys.exit(f"{d / n} resolves to {r}, outside {data}")
        for n in sorted(filenames):
            f = d / n
            r = f.resolve(strict=True)
            if not build.is_under(r, data) or not stat.S_ISREG(os.stat(r).st_mode):
                sys.exit(f"{f} resolves to {r}: not a regular file inside {data}")
            out.append((r, (d / n).relative_to(data).as_posix()))
    return out


def send(files, remote_dir, dry_run):
    total = sum(f.stat().st_size for f, _ in files)
    print(f"{len(files)} files, {total / 2**20:.1f} MiB -> green:{remote_dir}")
    if dry_run:
        return
    proc = subprocess.Popen(["ssh", "green", f"mkdir -p '{remote_dir}' && cd '{remote_dir}' && tar xf - && du -sh ."],
                            stdin=subprocess.PIPE)
    with tarfile.open(fileobj=proc.stdin, mode="w|") as tar:
        for f, name in files:
            tar.add(str(f), arcname=name, recursive=False)
    proc.stdin.close()
    if proc.wait() != 0:
        sys.exit(f"ssh green: exit {proc.returncode}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], allow_abbrev=False)
    ap.add_argument("--game", help="the T2D install (default: the pack's game.install)")
    ap.add_argument("--schemas", type=Path, default=RADICAL / "work" / "typetrees")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    try:
        pack = packs.load(REPO / "recovered", dict(os.environ, T2D_PORT=str(locate.port())))
        game = Path(a.game).resolve() if a.game else pack.install()
    except packs.PackError as e:
        sys.exit(f"bad game pack: {e}")
    try:
        checked = build.check_game(game, pack)
    except build.Refused as e:
        sys.exit(f"refusing to read the game: {e}")
    print(f"{game} is {checked.build}, with Valve's steam_api64.dll ({checked.steam_api})")
    schemas = [a.schemas / f"{v}.bin" for v in SCHEMAS]
    for s in schemas:
        if not s.is_file():
            sys.exit(f"no {s}; run Radical's tools/typetrees/gen_schema.py {' '.join(SCHEMAS)}")
    root = build.install_root(game)
    send(data_files(root, root / pack.data), f"{DEST}/{NAME}/Data", a.dry_run)
    send([(s.resolve(), s.name) for s in schemas], f"{DEST}/typetrees", a.dry_run)


if __name__ == "__main__":
    main()
