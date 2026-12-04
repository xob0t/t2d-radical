# Working in this repo

This is the T2D port on Radical. Radical, the engine, is `xob0t/radical`, checked out as a sibling `radical` (or wherever `RADICAL_ROOT` points). Read Radical's `AGENTS.md` and `docs/plan.md` first. Its sections on the user's PC, content, shared hardware, and building and running apply here too.

Facts about one PC (which consoles and Vita host it uses, their locks, who else shares them) aren't in this repo. The tools read them from Radical's local config (Radical's `docs/local-config.md`); notes for agents on that PC go in `AGENTS.local.md` (gitignored) in the main checkout: the parent of `git rev-parse --path-format=absolute --git-common-dir`, which a worktree shares. Read it before touching consoles, the Vita host or locks; `CLAUDE.md` includes it only when it is in the checkout you work in.

## Where code goes

- This repo holds what only applies to T2D:
  - repair rules and gates;
  - the Steam platform pass;
  - the InControl replacement;
  - the atlas repack;
  - input scripts;
  - coverage runs;
  - Vita packaging and staging.
- Anything generic goes in Radical. When T2D needs a new engine hook, open one PR on Radical for the hook and one here for T2D's side. Each PR names the other.
- Layout:
  - `recovered/` is T2D's game pack (`game-pack.json`; Radical's `docs/game-pack.md` describes the format).
  - `scripts/` has the input scripts, `locate.py`, and the Vita build and staging.
  - `coverage/` has the level and save runs.
  - `tools/atlas-repack/` is the texture pack.
  - `docs/` has the results.
- The tools find Radical through `RADICAL_ROOT`, or the sibling checkout `../radical`. They find the T2D Vita port through `T2D_PORT`, or `../t2d-no-fate-vita`. Both lookups go through `scripts/locate.py`. If Radical's `tools/api.json` versions change, update `API` in `locate.py` in the same PR as the port's side.
- Run `recovered/build.py` without `--pack` and `--work`, since it sets both itself.

## How changes land

- The repo is the private `xob0t/t2d-radical`, and its default branch is `main`.
- Work in your own git worktree, on a branch named `<area>/<short-topic>`. Push it, and open a PR against `main` with `gh pr create`. In the PR, say what changed, how you verified it, and what's left. The orchestrator reviews and merges.

## Content

- Output goes under `work/`. Pages, manifests and anything else built from the game stay there and out of git.
- Credit code copied from t2d-no-fate-vita (MIT) in the file and in `THIRD_PARTY_NOTICES`. That repo is read-only.
