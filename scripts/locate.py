"""Where this repo's tools find Radical and the T2D Vita port.

- Radical (xob0t/radical, the engine): RADICAL_ROOT, or else a checkout named `radical` next to this repo. In a
  worktree under <home>/.t3/worktrees/t2d-radical/<name>, or under <projects>/t2d-radical/.claude/worktrees/<name>, the
  search goes up the folders and also tries <folder>/projects/radical, so it finds <home>/.t3/projects/radical.
- The T2D Vita port (t2d-no-fate-vita, MIT; read-only): T2D_PORT, or else a checkout found the same way. It holds the
  toolchain the game pack names: Rewind and its signature library, the repair engine and its rules, Mono.Cecil and the
  extracted Unity 6000.0.60f1 editor.

A checkout counts only if it holds the file that marks it (Radical's tools/recovered/build.py, the port's repair
engine), so a worktree folder of the same name isn't taken for it.
"""

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORK = REPO / "work"


def _find(env, name, marker):
    given = os.environ.get(env)
    if given:
        p = Path(given).resolve()
        if not (p / marker).is_file():
            sys.exit(f"{env}={given}: no {marker} there")
        return p
    for parent in REPO.parents:
        for cand in (parent / name, parent / "projects" / name):
            if (cand / marker).is_file():
                return cand.resolve()
    sys.exit(f"can't find {name}: set {env} to its checkout (looked next to {REPO} and in each parent's projects/)")


def radical():
    return _find("RADICAL_ROOT", "radical", "tools/recovered/build.py")


def port():
    return _find("T2D_PORT", "t2d-no-fate-vita", "tools/downgrade/repairs/Engine.cs")


def radical_tools(*subdirs):
    """Puts Radical's tools/<subdir> folders on sys.path (for `import common`, `import build` and so on) and returns
    Radical's root."""
    root = radical()
    for s in subdirs:
        sys.path.insert(0, str(root / "tools" / s))
    return root
