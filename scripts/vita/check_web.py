"""Exercise a staged T2D browser builder with a local game install and headless Chromium."""
import argparse
import json
from pathlib import Path
import runpy
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import REPO, locate, verify_release_vpk  # noqa: E402


def verify(path):
    verify_release_vpk(path)
    with zipfile.ZipFile(path) as z:
        for name in ("texture-pack-f8/pages.bin", "texture-pack-f8/manifest.bin", "data/resources.assets"):
            if not z.getinfo(name).file_size:
                raise ValueError(f"Empty {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path, default=REPO / "work/web-site")
    parser.add_argument("--game", type=Path, help="default to the game pack's install")
    parser.add_argument("--channel", choices=("msedge", "chrome"), help="default to Playwright Chromium")
    args = parser.parse_args()
    pack = json.loads((REPO / "recovered/game-pack.json").read_text(encoding="utf-8"))
    game = (args.game or Path(pack["game"]["install"])).resolve()
    if not (game / pack["game"]["binary"]).is_file():
        parser.error("Pass the installed game folder with --game.")
    radical = locate.radical(needs=("web_site",), exe=False)
    check = runpy.run_path(str(radical / "tools/web-builder/check_web.py"))["check"]
    check(args.site, game, args.channel, verify)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, TimeoutError) as exc:
        sys.exit(str(exc))
