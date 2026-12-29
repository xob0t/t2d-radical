"""Stage and run a private Windows Mono player for the T2D level1 gate."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent


def key_frames(script):
    events = set()
    held = {}
    for line in script.splitlines():
        line = line.partition("#")[0].strip()
        if not line:
            continue
        mode, frame, op, key, *args = line.split()
        frame = int(frame)
        if mode != "frame" or key not in ("Return", "X", "Z", "P", "RightArrow", "DownArrow"):
            raise ValueError(line)
        if op == "down" and key not in held and not args:
            held[key] = frame
            continue
        if op == "up" and key in held and not args:
            start, stop = held.pop(key), frame
        elif op == "tap" and len(args) == 1:
            start, stop = frame, frame + int(args[0])
        else:
            raise ValueError(line)
        if not 0 <= start < stop <= 3100:
            raise ValueError(line)
        for i in range(start, stop):
            if (i, key) in events:
                raise ValueError(f"overlapping {key} at frame {i}")
            events.add((i, key))
    if held:
        raise ValueError("unreleased input")
    return sorted(events)


def identity(source):
    new = "T2DOracleLevel1Sandbox"
    for old, replacement in [(b"Bitmap Bureau", b"OracleSandbox"), (b"Terminator 2D: NO FATE", new.encode())]:
        if source.count(old) != 1 or len(old) != len(replacement):
            raise ValueError("unexpected PlayerSettings")
        source = source.replace(old, replacement)
    return source, "OracleSandbox\n" + new


def output_path(path, port):
    root = path.resolve()
    if not any((checkout / "work").resolve() in root.parents for checkout in (HERE.parents[1], port)):
        raise ValueError("--out must be strictly below work/ in the tool or --port checkout")
    return root


def verify_build(game, work):
    install = Path(game["install"])
    hashes = {key: hashlib.sha256((install / game[key]).read_bytes()).hexdigest()
              for key in ("binary", "metadata")}
    if not any(all(build[k] == v for k, v in hashes.items()) for build in game["builds"]):
        raise ValueError("installed binary and metadata do not match a pinned game build")
    recovered = json.loads((work / "rewind/provenance.json").read_text(encoding="utf-8"))
    if any(recovered["game"][k] != v for k, v in hashes.items()):
        raise ValueError("Rewind workspace is for a different game build")


def child_env(root):
    env = {k: v for k, v in os.environ.items() if not k.lower().startswith("steam")}
    env["TEMP"] = env["TMP"] = str(root / "temp")
    return env


def stage(port, unity, root):
    work = port / "work/recovered"
    pack = json.loads((port / "recovered/game-pack.json").read_text(encoding="utf-8"))
    verify_build(pack["game"], work)
    root.mkdir(parents=True)
    (root / "saves").mkdir()
    (root / "temp").mkdir()
    def build(argv, cwd, log):
        subprocess.run(argv, cwd=cwd, check=True, env=child_env(root), stdout=log, stderr=subprocess.STDOUT,
                       creationflags=subprocess.CREATE_NO_WINDOW | subprocess.IDLE_PRIORITY_CLASS)

    data = root / "Oracle_Data"
    managed = data / "Managed"
    managed.mkdir(parents=True)
    source = (Path(pack["game"]["install"]) / pack["game"]["metadata"]).parents[2]
    route = json.loads((port / "gate.json").read_text(encoding="utf-8"))["routes"]["level1"]
    if route["frames"] != 3100:
        raise ValueError("unexpected route length")
    (root / "input.sha256").write_text(hashlib.sha256((port / route["input"]).read_bytes()).hexdigest())
    events = key_frames((port / route["input"]).read_text(encoding="utf-8"))
    (root / "keys.txt").write_text("".join(f"{f} {k}\n" for f, k in events))
    (root / "shots.txt").write_text("".join(f"{f}\n" for f in route["shots"]))
    player = unity / "PlaybackEngines/WindowsStandaloneSupport/Variations/win64_player_nondevelopment_mono"
    mono = unity / "MonoBleedingEdge/lib/mono"
    shutil.copyfile(player / "WindowsPlayer.exe", root / "Oracle.exe")
    shutil.copyfile(player / "UnityPlayer.dll", root / "UnityPlayer.dll")
    shutil.copytree(player / "MonoBleedingEdge", root / "MonoBleedingEdge")
    for directory in [player / "Data/Managed", mono / "unityjit-win32", mono / "unityjit-win32/Facades"]:
        for lib in directory.glob("*.dll"):
            shutil.copyfile(lib, managed / lib.name)
    for name in ("globalgamemanagers.assets", "level0", "resources.assets", "resources.resource",
                 "sharedassets0.assets", "RuntimeInitializeOnLoads.json", "Resources/unity default resources",
                 "Resources/unity_builtin_extra"):
        (data / name).parent.mkdir(exist_ok=True)
        shutil.copyfile(source / name, data / name)
    settings, app = identity((source / "globalgamemanagers").read_bytes())
    (data / "globalgamemanagers").write_bytes(settings)
    (data / "app.info").write_bytes(app.encode())
    (data / "boot.config").write_text("job-worker-count=2\ngfx-enable-gfx-jobs=0\n")
    names = json.loads((source / "ScriptingAssemblies.json").read_text(encoding="utf-8"))["names"]
    names = [n for n in names if n.startswith("UnityEngine") and (managed / n).is_file()]
    scripts = dict(names=names + ["Assembly-CSharp.dll", "InControl.dll", "Replay.dll"],
                   types=[2] * len(names) + [16] * 3)
    (data / "ScriptingAssemblies.json").write_text(json.dumps(scripts))
    repair = work / "bin/RecoveredRepairs/RecoveredRepairs.exe"
    with (root / "repair.log").open("wb") as log:
        build([repair, "apply", "Assembly-CSharp", work / "rewind/assemblies/Assembly-CSharp.dll",
               root / "Assembly-CSharp.dll", port / "recovered/gate.txt", "--rules", "*",
               "--rules-except", "InControl_", "--pass", "Platform", "--forbid", "Steamworks",
               "--forbid-native", "steam_api"], root, log)
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    shutil.copyfile(mono / "gac/Mono.Cecil/0.11.1.0__0738eb9f132ed756/Mono.Cecil.dll", root / "Mono.Cecil.dll")
    refs = ["mscorlib", "System", "System.Core", "netstandard", "UnityEngine.CoreModule",
            "UnityEngine.AudioModule", "UnityEngine.ImageConversionModule", "UnityEngine.InputLegacyModule"]
    with (root / "stage.log").open("wb") as log:
        build([csc, "/nologo", "/r:Mono.Cecil.dll", HERE / "Stage.cs"], root, log)
        build([csc, "/nologo", "/noconfig", "/nostdlib", "/target:library", "/out:Managed/Replay.dll",
               *["/r:Managed/" + lib + ".dll" for lib in refs], HERE / "Replay.cs"], data, log)
        build([unity / "MonoBleedingEdge/bin/mono.exe", root / "Stage.exe", root / "Assembly-CSharp.dll",
               work / "x64-release/input/InControl.dll"], data, log)
    for tmp in managed.glob("*.dll.tmp"):
        tmp.replace(tmp.with_suffix(""))


def validate(root):
    with (root / "unity.tsv").open() as trace:
        rows = list(csv.DictReader(trace, delimiter="\t"))
    if [int(row["frame"]) for row in rows] != list(range(3100)):
        raise ValueError("incomplete or misnumbered frames")
    for i, row in enumerate(rows):
        if int(row["fixed"]) != (2 if i == 0 else 1):
            raise ValueError(f"unexpected fixed-step count at {i}")
    for frame in (root / "shots.txt").read_text().splitlines():
        for target in ("backbuffer", "rt-RenderCamera"):
            if not (root / f"shot-{frame}-{target}.png").is_file():
                raise ValueError(f"missing {target} at {frame}")
    if any(row["paused"] != str(i >= 2900) for i, row in enumerate(rows)):
        raise ValueError("expected pause from frame 2900 through the end")
    return rows


def run(root, radical):
    sys.path.insert(0, str(radical / "tools/conformance"))
    from hidden_launch import HiddenProcess
    argv = [str(root / "Oracle.exe"), "-force-d3d11", "-screen-width", "1920",
                    "-screen-height", "1080", "-screen-fullscreen", "0", "-noaudio", "-logFile",
                    str(root / "unity.log"), "-job-worker-count", "2", "-silent-crashes", "-disable-crash-handler"]
    env = child_env(root)
    env["ORACLE_RUN"] = str(root)
    with HiddenProcess(argv, str(root), env=env, idle=True) as proc:
        start = time.monotonic()
        while True:
            code = proc.wait(0.5)
            log = root / "unity.log"
            text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
            if "Exception:" in text or "InvalidProgramException" in text:
                raise RuntimeError("managed failure, see unity.log")
            if code is not None:
                if code != 0 or "ORACLE complete 3099" not in text:
                    raise RuntimeError(f"incomplete replay, exit {code}")
                break
            if time.monotonic() - start > 150:
                raise TimeoutError("replay timeout")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=Path, default=HERE.parents[1])
    parser.add_argument("--unity", type=Path, required=True, help="Unity 6000.0.60f1 Editor/Data")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--radical", type=Path, required=True)
    args = parser.parse_args()
    try:
        out = output_path(args.out, args.port)
    except ValueError as exc:
        parser.error(str(exc))
    stage(args.port.resolve(), args.unity.resolve(), out)
    run(out, args.radical.resolve())
    validate(out)
