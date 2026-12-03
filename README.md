# t2d-radical

Terminator 2D: NO FATE on [Radical](https://github.com/xob0t/radical), on PC and on the PS Vita.

Radical is the engine: a Unity-compatible runtime that loads a game's shipped Unity data and runs its code. It knows nothing about any one game. This repo holds everything that applies only to T2D:

- `recovered/`: T2D's game pack for Radical's recovered-IL pipeline (`game-pack.json`):
  - the repair rules (`rules/`) and the compile gate (`gate.txt`) for T2D's Rewind-recovered IL;
  - the platform pass that takes Steamworks out of T2D's code (`passes/Platform.cs`) and the scene-preload pass that names scene texture groups ahead of cuts (`passes/ScenePreload.cs`);
  - the InControl replacement T2D links against (`incontrol/`);
  - the build pin: Steam build 24040403's hashes, and the toolchain from the T2D Vita port;
  - `build.py`, which runs Radical's pipeline with this pack, and the pack's tests (`tests/`);
- `scripts/input/`: input scripts for T2D's menus and levels; `scripts/vita/build.py`, which builds T2D's Vita VPK with Radical's armv7 target and runs it on Vita3K; `scripts/vita/stage_data.py`, which stages T2D's data on green after the build identity check; `scripts/locate.py`, which finds Radical and the Vita port;
- `coverage/`: the level coverage runs, the save round trip and the test-harness checks;
- `docs/`: what the recovered build, the level runs, the performance work, the Vita probes and the Vita build found ([recovered.md](docs/recovered.md), [coverage.md](docs/coverage.md), [performance.md](docs/performance.md), [vita-engine.md](docs/vita-engine.md), [vita.md](docs/vita.md));
- `tools/atlas-repack`: the atlas repack, the page layout and the manifest Radical's texture substitution reads ([atlas-repack.md](docs/atlas-repack.md));
- `web/` and `scripts/vita/stage_web.py`: a Chrome/Chromium browser builder ([live on GitHub Pages](https://xob0t.github.io/t2d-radical/), Pyodide Web Worker + streaming File System Access API) that builds a self-contained PS Vita VPK (`Terminator2D.vpk`) from the user's PC copy. GitHub Pages fetches and verifies the prebuilt zero-Unity `dn2cpp` `web/base/` bundle (`t2d-web-base.tar.gz` + `.sha256`) from GitHub Releases so no binaries live in git.

You need your own copy of the game (currently pinned to build 24040403, Unity 6000.0.60f1; additional store builds can be added to `recovered/game-pack.json` and `tools/port.py`). Nothing from the game is in this repo. The recovered pipeline (as well as the atlas repack and Vita staging tools) verifies the install's build identity (`GameAssembly.dll` and `global-metadata.dat` SHA-256); a direct `radical.exe` run of the shipped binary does not.

## Building and running T2D on Radical

You need:
- **Radical**, built: a checkout of `xob0t/radical` next to this one (`../radical`), or anywhere with `RADICAL_ROOT` pointing at it. Build it and its schemas as its README says (`cmake -G Ninja -B build && cmake --build build`, then `python -I tools/typetrees/gen_schema.py 6000.0.60f1 6000.0.51f1`). It must have the API versions this repo is written for (Radical's `tools/api.json`: pipeline 4, run harness 2, vita_target 6 and texture_pack 8 for the Vita build and atlas repack), and its `build/radical.exe` must be up to date with its sources (`ninja -n` in its `build/` has nothing to do) for tools that invoke it. The tools stop otherwise, and print the checkout, its git revision and its versions when they take it (`scripts/locate.py`). The recovered build records all three repos' revisions in `work/recovered/sources.json`.
- **The T2D Vita port** (`t2d-no-fate-vita`), for the recovered build only: next to this one, or `T2D_PORT`. It is only read. Its setup provides the toolchain the pack names: the Rewind fork and its 6000.0.60f1 signature library, the repair engine and its rules, Mono.Cecil 0.10.0-beta6, and the extracted Unity 6000.0.60f1 editor.
- **The game**: your own install of T2D (build 24040403). Radical is store-agnostic and does not check Steam or any other store; the recovered build stubs Steamworks in T2D's code (`recovered/passes/Platform.cs`).

Every run is hidden, silent and bounded: `RADICAL_WINDOW=hidden`, `RADICAL_AUDIO=null` (or `wav:<file>`), and always `--frames N`.

The shipped game, under Radical (for an un-stubbed Steam binary, pass `--steam-appid 1718460` if needed):

```sh
RADICAL_WINDOW=hidden RADICAL_AUDIO=null ../radical/build/radical.exe --frames 600 \
    --game "<T2D folder>" --steam-appid 1718460
```

T2D's code built from recovered IL (about 6 minutes), then run:

```sh
python -I recovered/build.py                      # into work/recovered-build/x64
RADICAL_WINDOW=hidden RADICAL_AUDIO=null RADICAL_FIXED_DT=1 RADICAL_INPUT_SCRIPT=scripts/input/t2d-level1-pause.txt \
    ../radical/build/radical.exe --game "<T2D folder>" --frames 3100 \
    --work work/runs/level1 --schemas ../radical/work/typetrees \
    --game-assembly work/recovered-build/x64/GameAssembly.dll --il2cpp-data work/recovered-build/x64/Data/il2cpp_data
```

T2D's code on the PS Vita, built with Radical's armv7 target and run headless on Vita3K on green ([docs/vita.md](docs/vita.md)):

```sh
python -I scripts/vita/build.py --backend dn2cpp  # build zero-Unity dn2cpp VPK (work/recovered-build/armv7-dn2cpp/vpk)
python -I scripts/vita/build.py --backend dn2cpp --run --frames 2400 --seconds 300 --env RADICAL_RENDER_SHOT=600,2399
python -I scripts/vita/stage_web.py --backend dn2cpp --bundle --serve  # stage site + pack t2d-web-base.tar.gz for Releases/Pages
```

The level runs and the save test, on either build (add `--game-assembly ... --il2cpp-data ...` for the recovered one):

```sh
python -I coverage/run_levels.py make-save        # once: a sandbox save with every level unlocked
python -I coverage/run_levels.py run --play-frames 14400
python -I coverage/save_test.py
```

The tests:

```sh
python -I recovered/build.py tools                # the repair driver with this pack, for the tests
python -I -m unittest discover -s recovered/tests # Platform and ScenePreload passes, InControl, wrapper, locate, stage_data and vita/build
python -I -B -m unittest discover -s tools/atlas-repack/tests # atlas-repack, frametable and manifest round trip
```

Everything is written under `work/`. The game folder and the port are only read.

## Licence

MIT. Parts come from [t2d-no-fate-vita](../t2d-no-fate-vita) (MIT) and are credited where they appear and in [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES).
