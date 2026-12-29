#!/usr/bin/env python3
"""Checks the TEST-ONLY call harness's guards end to end: call files and allowlists it must refuse
(exit 2 before the first frame) and one it must run (the save gets written).

Radical allows no call by itself (run_harness 3): each run names the methods it may call in
RADICAL_TEST_CALLS_ALLOW. Every case gets coverage/test-calls-allow.txt (T2D's three SaveStats
signatures) unless it is about the allowlist: with none, with one that leaves a called method out,
with a malformed entry or with a missing file, the allowed calls are refused too.

  python -I recovered/build.py
  python -I coverage/harness_cases.py [--game <T2D folder>] [--exe <radical>/build/radical.exe]
      [--game-assembly <dll> --il2cpp-data <dir>]

The sandbox check itself (paths outside <work>/sandbox, '..' escapes, a sandbox outside --work) is
covered by `radical.exe --probe testcalls`: a real run always puts its sandbox inside --work, so it
can't be made to fail from outside. Output goes to work/coverage/harness-cases.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import locate  # noqa: E402
import port  # noqa: E402

RADICAL = locate.radical_tools("coverage")  # Radical's run harness: tools/coverage/common.py, nrbf.py
import common  # noqa: E402

common.set_work(locate.WORK)  # output stays under this repo's work/

SS = "com.bitmapbureau.terminator.savedata.SaveStats"
ALLOW = f"@{locate.REPO / 'coverage' / 'test-calls-allow.txt'}"  # RADICAL_TEST_CALLS_ALLOW: T2D's allowlist
ALLOWED = f"frame 30 call {SS} setCheatsUnlocked true false\nframe 31 call {SS} saveStats\n"
# name: (calls file, RADICAL_TEST_CALLS_ALLOW, or None to leave it unset). Only "allowed" may run.
CASES = {
    "not-allowlisted": ("frame 30 call UnityEngine.Application Quit\n", ALLOW),
    "not-allowlisted-savestats": (f"frame 30 call {SS} initStats\n", ALLOW),
    "wrong-signature": (f"frame 30 call {SS} setCheatsUnlocked 1 false\n", ALLOW),
    "int-out-of-range": (f"frame 30 call {SS} setHighestRankThisLevel 0 3000000000 5 false\n", ALLOW),
    "double-arg": (f"frame 30 call {SS} setHighestRankThisLevel 0 1e100 5 false\n", ALLOW),
    "frame-overflow": (f"frame 99999999999999999999 call {SS} saveStats\n", ALLOW),
    "frame-trailing-text": (f"frame 30x call {SS} saveStats\n", ALLOW),
    "frame-negative": (f"frame -1 call {SS} saveStats\n", ALLOW),
    "string-arg": (f'frame 30 call {SS} saveStats "x"\n', ALLOW),
    "no-allowlist": (ALLOWED, None),
    "allowlist-missing-a-method": (ALLOWED, f"{SS}.setCheatsUnlocked(bb)"),
    "allowlist-bad-entry": (ALLOWED, f"{SS}.saveStats"),
    "allowlist-missing-file": (ALLOWED, f"@{locate.WORK / 'coverage' / 'no-such-allowlist.txt'}"),
    "allowed": (ALLOWED, ALLOW),
}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--game", default=r"C:\Program Files (x86)\Steam\steamapps\common\Terminator 2D NO FATE")
    ap.add_argument("--exe", type=Path, default=common.EXE)
    ap.add_argument("--schemas", type=Path, default=common.SCHEMAS)
    ap.add_argument("--out", type=Path, default=common.WORK / "coverage" / "harness-cases")
    args = port.parse_coverage_args(ap)
    out = common.fresh_dir(args.out)
    ok = True
    for name, (text, allow) in CASES.items():
        work = out / name
        work.mkdir()
        (work / "calls.txt").write_text(text)
        extra = {"RADICAL_TEST_CALLS": work / "calls.txt"}
        if allow is not None:
            extra["RADICAL_TEST_CALLS_ALLOW"] = allow
        rc = common.run_radical(args.exe.resolve(), args.game, work, args.schemas.resolve(), 40,
                                common.child_env(**extra), game_assembly=args.game_assembly,
                                il2cpp_data=args.il2cpp_data)
        log = (work / "run" / "radical.log").read_text(errors="replace") if (work / "run" / "radical.log").exists() else ""
        why = next((ln[2:].strip() for ln in log.splitlines() if ln.startswith("E test-calls")), "")
        saved = any((work / "sandbox").rglob("Terminator_SaveStats.dat"))
        want = 0 if name == "allowed" else 2
        good = rc == want and (saved if name == "allowed" else not saved)
        ok &= good
        print(f"{'ok ' if good else 'BAD'} {name}: rc {rc} (want {want}){', save written' if saved else ''}")
        if why:
            print(f"      {why[:150]}")
        if "sandbox check passed" not in log:
            print("      BAD: no 'sandbox check passed' line")
            ok = False
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
