#!/usr/bin/env python3
"""Do T2D's saves round-trip on the Vita? Two runs of the Vita build (scripts/vita/build.py) on Vita3K on the Vita
host (Radical's local config names it), through the game's own menus, driven by input scripts (Radical's
runtime/input/script.cpp), as coverage/save_test.py does on PC.

Run A, from no saves (--clear-saves): save_test.py's run A script. Options -> Controls -> Melee rebound from V to K,
Audio -> Music down 5 steps, Back out of the options (the game saves its settings), then Start -> Story Mode -> Hasta La
Vista -> the opening -> Desert Town (the game saves the story's stats).
Checks: Terminator_SaveSettings.dat and Terminator_SaveStats.dat are in persistentDataPath
(ux0:data/radical/Terminator 2D_ NO FATE) and, read back with Radical's nrbf.py, hold musicVolume < 1,
storyDifficulty == 2 and keyboard bindings whose Melee action is K alone.

Run B, the same instance's saves kept: the title and into Options, nothing changed (T2D rewrites its settings
only when one changed, so run B writes nothing). Checks: run B opened Terminator_SaveSettings.dat (Vita3K's log has the
guest's sceIoOpen of it: the load, at start-up), and after the run both files still hold run A's values: the music
volume, Melee on K, and the stats byte for byte.

  python -I coverage/vita_save_test.py [--instance 44] [--seconds 420]

Each run must pass Radical's vita_emu.sh checks too (RESULT exit 0 in this run's log, every frame completed). The
runs are headless on the Vita host, with no sound. Results go under work/vita/saves/{a,b}/<run>/. PASS or FAIL,
exit 0 or 1.
"""

import argparse
import importlib.util
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import save_test  # noqa: E402  (the menu scripts and the bindings reader; it puts Radical's coverage tools on sys.path)

locate = save_test.locate
nrbf = save_test.nrbf
VPK = locate.WORK / "recovered-build" / "armv7-dn2cpp" / "vpk" / "radical_vita_game.vpk"  # scripts/vita/build.py's
PRODUCT = "Terminator 2D_ NO FATE"  # Unity's product name with ':' made '_' (hosts/vita/game_main.cpp)
OUT = locate.WORK / "vita" / "saves"


def _load_vita_build():
    spec = importlib.util.spec_from_file_location("t2d_vita_build", locate.REPO / "scripts" / "vita" / "build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def vpk_has_full_screen(vpk):
    """Whether the VPK's Options menu lists Full Screen.
    T2D's Utils.setFullScreen() enables FULL_SCREEN on desktop platforms (WindowsPlayer/LinuxPlayer/OSXPlayer), and
    recovered/passes/Platform.cs clears it on the Vita at run time via Utils.ApplyHostTarget() (Radical.Runtime.Target).
    An older VPK with a desktop platform and no ApplyHostTarget hook still shows Full Screen. An il2cpp VPK names the
    hook in its global-metadata.dat; a dn2cpp VPK (the only kind since Radical's vita_target 9) has no metadata, and
    its link map beside it (radical_vita_game.map) names the hook's C++ function. Without either, the hook is taken as
    there: every dn2cpp build of this port has it."""
    try:
        with zipfile.ZipFile(vpk) as z:
            cfg = z.read("radical-game.txt").decode("utf-8")
            try:
                meta = z.read("il2cpp_data/Metadata/global-metadata.dat")
            except KeyError:
                meta = None
    except (OSError, KeyError, zipfile.BadZipFile, UnicodeDecodeError) as e:
        sys.exit(f"{vpk}: unreadable VPK metadata ({e})")
    platform = ""
    for line in cfg.splitlines():
        key, _, value = line.strip().partition(" ")
        if key == "platform":
            platform = value.strip()
    if platform not in ("WindowsPlayer", "LinuxPlayer", "OSXPlayer"):
        return False
    if meta is not None:
        return b"\x00ApplyHostTarget\x00" not in meta
    link_map = Path(vpk).with_suffix(".map")
    if link_map.is_file():
        return b"Utils_ApplyHostTarget_" not in link_map.read_bytes()
    return False


def script_b():
    s = ["# Vita save test, run B: the title and the options, changing nothing"]
    s.append("frame 600 tap Return 3   # skip the intro")
    f = save_test.taps(s, 900, "DownArrow", note="Options")
    f = save_test.taps(s, f + 20, "Return", note="into the options, and stay there")
    return "\n".join(s) + "\n", f + 240


def find_bash(radical):
    helper = Path(radical) / "tools" / "find_bash.py"
    if helper.is_file():
        spec = importlib.util.spec_from_file_location("radical_find_bash", helper)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.find_bash() or "bash"
    return shutil.which("bash") or "bash"


def run(radical, held, name, script, frames, shots, args, clear, inner=False):
    out = OUT / name
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / "input.txt").write_text(script, encoding="utf-8")
    cmd = [find_bash(radical), str(radical / "tools" / "recovered" / "vita_emu.sh")]
    if inner:
        cmd.append("--inner")
    cmd += ["--vpk", str(VPK), "--out", str(out), "--instance", str(args.instance), "--seconds", str(args.seconds),
            "--frames", str(frames), "--input", str(out / "input.txt"), "--env", "RADICAL_FIXED_DT=1",
            "--env", "RADICAL_RENDER_SHOT=" + ",".join(str(s) for s in shots)]
    if clear:
        cmd.append("--clear-saves")
    if held:
        cmd += ["--env", f"RADICAL_TEXTURE_PACK={held.manifest}", "--env", f"RADICAL_TEXTURE_PACK_SHA256={held.sha256}"]
    print(f"run {name}: {frames} frames", flush=True)
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    (out / "vita_emu.txt").write_text(r.stdout + r.stderr, encoding="utf-8")
    m = re.findall(r"^results: (.+)$", r.stdout, re.M)
    verdict = [line for line in (r.stdout + r.stderr).splitlines() if line.startswith(("PASS:", "FAIL:"))]
    print(f"  vita_emu.sh exit {r.returncode}: {verdict[-1] if verdict else 'no verdict'}", flush=True)
    # vita_emu.sh prints a bash path (/c/...); the run folder is its last part, under out.
    return r.returncode, out / m[-1].strip().replace("\\", "/").rsplit("/", 1)[-1] if m else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], allow_abbrev=False)
    ap.add_argument("--instance", type=int, default=44)
    ap.add_argument("--seconds", type=int, default=420)
    args = ap.parse_args(argv)
    radical = locate.radical(needs=("pipeline", "vita_target", "texture_pack"), exe=False)
    if not VPK.is_file():
        sys.exit(f"no {VPK}: build it first (python -I scripts/vita/build.py)")
    vita_build = _load_vita_build()
    stage = vita_build.stage_data()
    # Hold the Vita3K instance lock across BOTH runs (A and B) so no other session can touch the instance's saves
    # between them: Radical's tools/vita-console/lock.py, the lock vita_emu.sh takes. Inside the lock, vita_emu.sh is
    # invoked with --inner (the lock is already held).
    lock_name = f"vita3k-{args.instance}"
    if not stage.inside_lock(lock_name):
        cmd = stage.lock_command("t2d-radical: vita save test", name=lock_name, wait=1800)
        cmd += [sys.executable, "-I", str(Path(__file__).resolve()),
                "--instance", str(args.instance), "--seconds", str(args.seconds)]
        return subprocess.run(cmd).returncode

    vpk_pack = vita_build.vpk_texture_pack(VPK)
    full_screen = vpk_has_full_screen(VPK)
    print(f"VPK Options menu: achievements=True, full_screen={full_screen}", flush=True)
    ok = True

    with stage.hold_texture_pack(vita_path=vpk_pack) as held:
        if held:
            print(f"texture pack: version {held.version} held for both runs ({held.manifest}, manifest SHA-256 "
                  f"{held.sha256[:16]}...)", flush=True)
        text, shots_a, frames_a = save_test.script_a(achievements=True, full_screen=full_screen)
        rc, dest = run(radical, held, "a", text, frames_a, shots_a, args, clear=True, inner=True)
        if rc != 0 or dest is None:
            print("FAIL: run A didn't pass")
            return 1
        saves = dest / "saves" / PRODUCT
        settings, stats = saves / "Terminator_SaveSettings.dat", saves / "Terminator_SaveStats.dat"
        print(f"run A: settings {'written' if settings.is_file() else 'MISSING'}, stats "
              f"{'written' if stats.is_file() else 'MISSING'} ({saves})")
        if not (settings.is_file() and stats.is_file()):
            print("FAIL")
            return 1
        st, sv = nrbf.load(settings), nrbf.load(stats)
        music = st.get("musicVolume")
        print(f"  SettingsBlob: musicVolume {music}, sfxVolume {st.get('sfxVolume')}")
        print(f"  StatsBlob: storyDifficulty {sv.get('storyDifficulty')}, storyLevelNumber {sv.get('storyLevelNumber')}")
        if not (isinstance(music, float) and music < 1.0):
            print("  FAIL: musicVolume not lowered")
            ok = False
        if sv.get("storyDifficulty") != 2:
            print("  FAIL: storyDifficulty is not 2 (Hasta La Vista)")
            ok = False
        keys_a = melee_keys(st)
        print(f"  controllerKeyboard: Melee (Item) keys {keys_a}")
        if keys_a != [[save_test.KEY_K]]:
            print("  FAIL: Melee isn't bound to K alone")
            ok = False
        stats_a = stats.read_bytes()

        text, frames_b = script_b()
        rc, dest_b = run(radical, held, "b", text, frames_b, [frames_b - 10], args, clear=False, inner=True)
        if rc != 0 or dest_b is None:
            print("FAIL: run B didn't pass")
            return 1
        saves_b = dest_b / "saves" / PRODUCT
        settings_b, stats_b = saves_b / "Terminator_SaveSettings.dat", saves_b / "Terminator_SaveStats.dat"
        if not (settings_b.is_file() and stats_b.is_file()):
            print(f"FAIL: run B's saves are missing ({saves_b})")
            return 1
        st_b = nrbf.load(settings_b)
        opens = 0
        if (dest_b / "vita3k.log").is_file():
            opens = sum(1 for line in (dest_b / "vita3k.log").read_text(encoding="utf-8", errors="replace").splitlines()
                        if "export_sceIoOpen" in line and "Terminator_SaveSettings.dat" in line)
        print(f"run B: musicVolume {st_b.get('musicVolume')}; Melee keys {melee_keys(st_b)}; stats unchanged "
              f"{stats_b.read_bytes() == stats_a}; the guest opened the settings file {opens} time(s)")
        if opens < 1:
            print("  FAIL: run B never opened the settings file, so it didn't load run A's")
            ok = False
        if st_b.get("musicVolume") != music:
            print("  FAIL: run B lost the music volume")
            ok = False
        if melee_keys(st_b) != [[save_test.KEY_K]]:
            print("  FAIL: run B lost the Melee binding")
            ok = False
        if stats_b.read_bytes() != stats_a:
            print("  FAIL: run B changed the stats")
            ok = False
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


def melee_keys(blob):
    try:
        item = save_test.read_bindings(blob.get("controllerKeyboard") or "").get("Item")
        return [save_test.key_binding(b) for b in item] if item is not None else None
    except Exception as e:  # not InControl's format
        return f"unreadable ({e})"


if __name__ == "__main__":
    sys.exit(main())
