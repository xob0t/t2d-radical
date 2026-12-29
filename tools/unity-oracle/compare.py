"""Compare unshifted RGB images from Unity and a level1 Radical gate candidate."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

from PIL import Image, ImageChops, ImageStat

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oracle


def pixels(reference, candidate):
    with Image.open(reference) as a, Image.open(candidate) as b:
        if a.size != b.size:
            raise ValueError(f"shape mismatch at {reference.name}: {a.size} vs {b.size}")
        diff = ImageChops.difference(a.convert("RGB"), b.convert("RGB"))
    r, g, b = diff.split()
    hist = ImageChops.lighter(ImageChops.lighter(r, g), b).histogram()
    return dict(width=diff.width, height=diff.height, changed=sum(hist[1:]), over8=sum(hist[9:]),
                mae=round(sum(ImageStat.Stat(diff).mean) / 3, 6))


def compare(unity, candidate):
    rows = oracle.validate(unity)
    log = (unity / "unity.log").read_text(encoding="utf-8", errors="replace")
    if ("Initialize engine version: 6000.0.60f1 " not in log or "replay=English" not in log
            or "ORACLE complete 3099" not in log or "Exception:" in log):
        raise ValueError("expected a complete English Unity 6000.0.60f1 replay")
    run = candidate / "work/run"
    radical = (run / "radical.log").read_text(encoding="utf-8", errors="replace")
    if "Application.systemLanguage = English" not in radical:
        raise ValueError("expected an English gate run")
    if any(line.startswith(("E ", "F ")) for line in radical.splitlines()):
        raise ValueError("Radical logged an error or fatal failure")
    report = (run / "icall-report.txt").read_text(encoding="utf-8", errors="replace").splitlines()
    if ("Frames completed: 3100" not in report or
            any(line.startswith(("Application.Quit(", "FAIL ")) for line in report)):
        raise ValueError("expected a complete Radical run with no quit or failed probes")
    with (run / "frames.tsv").open() as f:
        steps = [(r["frame"], r["fixed_steps"]) for r in csv.DictReader(f, delimiter="\t")]
    if steps != [(r["frame"], r["fixed"]) for r in rows]:
        raise ValueError("different frame numbers or fixed steps")
    meta = json.loads((candidate / "cmd.json").read_text(encoding="utf-8"))
    env = meta["env"]
    if env["RADICAL_FIXED_DT"] != "1" or meta["cmd"][meta["cmd"].index("--frames") + 1] != "3100":
        raise ValueError("expected fixed 3100-frame candidate")
    digest = hashlib.sha256(Path(env["RADICAL_INPUT_SCRIPT"]).read_bytes()).hexdigest()
    if digest != (unity / "input.sha256").read_text().strip():
        raise ValueError("different input script")
    frames = [int(i) for i in env["RADICAL_RENDER_SHOT"].split(",")]
    if frames != [int(i) for i in (unity / "shots.txt").read_text().splitlines()]:
        raise ValueError("different checkpoints")
    saves = {}
    for name in ("Terminator_SaveStats.dat", "Terminator_SaveSettings.dat"):
        (path,) = (candidate / "work/sandbox").rglob(name)
        saves[name] = path.read_bytes() == (unity / "saves" / name).read_bytes()
    output = []
    for frame in frames:
        for target in ("rt-RenderCamera", "backbuffer"):
            image = f"shot-{frame}-{target}.png"
            output.append(dict(frame=frame, target=target, **pixels(unity / image, candidate / "work/render" / image)))
    return dict(input_sha256=digest, identical_saves=saves, state=[rows[f] for f in frames], images=output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("unity", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.unity, args.candidate), indent=2))
