"""Exercise a staged T2D browser builder with a local game install and headless Chromium."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import REPO, verify_release_vpk  # noqa: E402


class SiteHandler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript",
                      ".mjs": "text/javascript", ".wasm": "application/wasm"}

    def log_message(self, *args):
        pass


def verify(path):
    verify_release_vpk(path)
    with zipfile.ZipFile(path) as z:
        bad = z.testzip()
        if bad:
            raise ValueError(f"CRC failure in {bad}")
        with z.open("eboot.bin") as exe:
            if exe.read(4) != b"SCE\0":
                raise ValueError("Missing Vita executable header")
        for name in ("sce_sys/param.sfo", "sce_sys/icon0.png", "sce_sys/livearea/contents/template.xml",
                     "texture-pack-f8/pages.bin", "texture-pack-f8/manifest.bin", "data/resources.assets"):
            if not z.getinfo(name).file_size:
                raise ValueError(f"Empty {name}")
        print(f"Verified {len(z.infolist())} entries, {path.stat().st_size:,} bytes")


def exercise(page, url, game, output):
    # A real writable file in the browser's temporary profile replaces only the native dialog.
    page.add_init_script("""window.showSaveFilePicker = async ({suggestedName}) => {
        const root = await navigator.storage.getDirectory();
        window.savedVpk = await root.getFileHandle(suggestedName, {create: true});
        return window.savedVpk;
    }""")
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_function("document.querySelector('#heading').textContent === 'Build your VPK'")
    page.locator("#dir-input").set_input_files(str(game))
    start = time.monotonic()
    last = None
    while time.monotonic() - start < 2400:
        page.wait_for_timeout(1000)
        heading, status, step = page.evaluate(
            "['heading','status','step'].map(id => document.getElementById(id).textContent)")
        if (heading, step) != last:
            print(f"{time.monotonic() - start:.0f}s {heading} {step}", flush=True)
            last = heading, step
        if heading in ("Build failed", "Check your game folder") or page.locator("#status.err").count():
            raise RuntimeError(status + "\n" + page.locator("#log").text_content())
        if heading == "Ready to save":
            page.locator("#save").click()
        if heading == "VPK saved":
            break
    else:
        raise TimeoutError(f"Browser build stalled at {last}")
    with page.expect_download() as download:
        page.evaluate("""async () => {
            const file = await window.savedVpk.getFile();
            const a = document.createElement('a');
            a.href = URL.createObjectURL(file);
            a.download = file.name;
            a.click();
        }""")
    download.value.save_as(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path, default=REPO / "work/web-site")
    parser.add_argument("--game", type=Path, help="default to the game pack's install")
    parser.add_argument("--channel", choices=("msedge", "chrome"), help="default to Playwright Chromium")
    args = parser.parse_args()
    pack = json.loads((REPO / "recovered/game-pack.json").read_text(encoding="utf-8"))
    game = (args.game or Path(pack["game"]["install"])).resolve()
    site = args.site.resolve()
    if not (site / "web/base/base-manifest.json").is_file():
        parser.error("Stage the complete open base before running this check.")
    if not (game / pack["game"]["binary"]).is_file():
        parser.error("Pass the installed game folder with --game.")
    from playwright.sync_api import sync_playwright

    (REPO / "work").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=REPO / "work") as tmp, sync_playwright() as pw:
        output = Path(tmp) / "Terminator2D.vpk"
        with ThreadingHTTPServer(("127.0.0.1", 0), partial(SiteHandler, directory=site)) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with pw.chromium.launch(channel=args.channel, headless=True) as browser:
                    exercise(browser.new_page(), f"http://127.0.0.1:{server.server_port}/web/", game, output)
            finally:
                server.shutdown()
                thread.join()
        verify(output)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, TimeoutError) as exc:
        sys.exit(str(exc))
