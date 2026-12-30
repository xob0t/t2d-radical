# t2d-radical

Terminator 2D: NO FATE on [Radical](https://github.com/xob0t/radical), on PC and on the PS Vita.

> **Play on PS Vita — [Open the Browser VPK Builder](https://xob0t.github.io/t2d-radical/)**
>
> Build a self-contained `Terminator2D.vpk` directly in your browser from your own PC copy — no compiler, no SDK, and no uploads.

## Browser VPK Builder (PS Vita)

**[https://xob0t.github.io/t2d-radical/](https://xob0t.github.io/t2d-radical/)**

Build a ready-to-install PS Vita VPK from your own PC install of Terminator 2D: NO FATE:

1. Open the **[Web VPK Builder](https://xob0t.github.io/t2d-radical/)** in desktop Chrome, Edge, or another Chromium browser.
2. Select or drop your PC `Terminator 2D NO FATE` folder (currently pinned to Steam build `24040403`, Unity `6000.0.60f1`).
   - Everything runs locally in your browser via `.NET 11` Browser WASM, Radical's open-source `llvm.wasm` + Prebuilt Engine SDK, Pyodide Web Workers, and the streaming File System Access API. **Nothing leaves your computer.**
   - The builder verifies your install (`GameAssembly.dll` and `global-metadata.dat` SHA-256), decompiles and compiles `eboot.bin` locally, extracts the sprite frame table, repacks the 4096² atlases into a Vita texture pack, prepares first-launch shader jobs (`cg-jobs.bin`), composes the LiveArea art and 33-trophy `TROPHY.TRP`, and writes a self-contained `Terminator2D.vpk`.
3. Copy `Terminator2D.vpk` to `ux0:VPK/` over USB or FTP and install it in VitaShell (leave ~1.3 GB free while installing; ~610 MB once installed).
4. **PS Vita requirements:** HENkaku or Ensō, VitaShell, and [`libshacccg.suprx`](https://cimmerian.gitbook.io/vita-troubleshooting-guide/shader-compiler/extract-libshacccg.suprx) in `ur0:data/` or `ur0:data/external/`. **No `kubridge` or `FdFix` required.** Saves live under `ux0:data/radical/`.
   - The first time you start the game, the Vita shows a progress bar while it compiles the shaders from `cg-jobs.bin`. If you close the game partway through, it resumes from the last checkpoint next time. Later launches reuse the cached shaders.
5. **Native PS Vita Trophies (optional):** the VPK includes all 33 native trophies (1 Platinum, 5 Gold, 12 Silver, 15 Bronze) in 13 languages. On retail PS Vita hardware, install **NoTrpDrm** under `*main` in `ur0:tai/config.txt` to enable native trophy popups; without it the game still runs normally using its built-in achievement banners. See [docs/trophies.md](docs/trophies.md) for details and the full trophy list.

The browser builder uses **zero encrypted game assets and zero hosted game binaries** — neither `eboot.bin` nor `frametable.json.gz` is hosted on GitHub Pages or Releases. GitHub Actions automatically builds and deploys the open-source browser AOT toolchain (`xob0t/radical` `aot-toolchain-v1` + `T2dAotWasm`) alongside Unity's public `6000.0.60f1` player `UnityEngine.*.dll` modules (fetched from Unity's CDN at deploy time with SHA-256 verification, never committed to git) on relevant changes to `main` and published releases.

## Performance

Measured, not estimated. Each figure names the build it comes from.

**PS Vita**, the v0.4.0 release build (dn2cpp; Radical `238c068`, port `98a3e4f`) on a retail console at stock clocks (CPU 444 MHz, GPU 222 MHz). An input script plays from the title into level 1: 4,000 frames, starting with an empty shader cache. Level 1 is frames 2,700–4,000.

| | |
|---|---|
| Frame rate in level 1 | 60 fps: frame time p50 16.47 ms, p99 16.90 ms |
| Audio | no dropouts in level 1, and one 0.1 ms gap over the whole run (title, menus, cutscene and level 1); a sound starts at most 85 ms after the game asks for it (64 ms in level 1) |
| Start-up | the first frame 6.4 s after launch, 1.4 s of it compiling shaders (first launch only); frame 100 at 14 s, after the game's 12 texture atlases are identified |
| Memory in level 1 | C heap about 51–66 MiB, managed heap about 13 MiB, textures resident 52–55 MiB of a 64 MiB budget |
| Scene cuts | one pause of about 0.75 s when Start skips the opening cutscene into level 1 (texture pages loaded at the cut) |
| Garbage collection | a pause of about 60 ms roughly every 30 s (61 and 62 ms, 36 s apart, in that v0.4.0 run); incremental GC (`gc_time_slice_ms: 3`) shipped subsequently and brings the longest pause to 3.7 ms |

Longer runs of the same audio fixes on Radical `main` before the release (level 1, 7,200 frames): 0 ms of output silence, frame time p50 16.47 ms and p99 16.89 ms, and level 1 → level 2 loading in about 1 s.

The audio fixes shipped in v0.4.0. Earlier builds could stutter in busy scenes. Known issue: one playtest hung while loading level 2 (the music kept playing); it hasn't been reproduced yet.

**PC** (x64, Direct3D 11, deterministic timing; 2026-11-29): all 19 levels play. A frame's own CPU work is about 1.4–1.6 ms (p50) and 3.7–3.8 ms (p99) in Desert Town and Cyberdyne HQ, with 30–50 draw calls a frame; see [docs/performance.md](docs/performance.md).

---

## What's in this repo

[Radical](https://github.com/xob0t/radical) is the generic Unity-compatible engine: it loads a game's shipped Unity data and runs its code without knowing anything about a specific game. This repo holds everything specific to T2D:

- `web/`, `tools/web-aot/`, and `scripts/vita/stage_web.py`: the [browser VPK builder](https://xob0t.github.io/t2d-radical/) (`.NET 11` Browser WASM + `llvm.wasm` browser AOT + Pyodide Web Worker + streaming ZIP over the File System Access API), plus the open-source staging tool (`--assemble-site` / `--stage-open-base` / `--verify-base`) run by GitHub Pages CI.
- [Compare Level 1 with Unity](docs/unity-oracle.md) using the same gate input and six checkpoints.
- [`gate.json`](gate.json) defines T2D's Level 1 route and runtime settings for Radical's regression gate. Pass `--games t2d` to Radical's `tools/gate/gate.py` to use the manifest from the selected port commit.
- `recovered/`: T2D's game pack for Radical's recovered-IL pipeline (`game-pack.json`):
  - the repair rules (`rules/`) and compile gate (`gate.txt`) for T2D's Rewind-recovered IL;
  - the IL passes (`passes/`): `Platform.cs` (strips Steamworks and adapts PC-only menu toggles on Vita), `ScenePreload.cs` (names scene texture groups ahead of cuts), `AtlasFastLoad.cs` (adopts atlas `TextAsset`s via `Radical.TexturePack.LoadImage`), and `SpriteBatch.cs` (routes sprite draws through `Radical.QuadBatch`);
  - the InControl replacement T2D links against (`incontrol/`);
  - the build pin (Steam build `24040403` hashes; additional store builds can be added to `recovered/game-pack.json` and `tools/port.py`);
  - `build.py` (runs Radical's pipeline with this pack) and the pack's tests (`tests/`).
- `tools/atlas-repack/`: repacks T2D's twelve 4096² atlases into Radical's format 8 LZ4 texture pack container and manifest ([docs/atlas-repack.md](docs/atlas-repack.md)).
- `scripts/vita/`: `build.py` (builds T2D's Vita VPK with `dn2cpp`, the Vita's only backend, and runs it on Vita3K or console), `stage_data.py` (stages T2D's data and verified texture packs), `stage_web.py` (stages/bundles the browser builder), and `scripts/input/` (input scripts for menus and levels).
- `coverage/`: level coverage runs (all 19 levels on PC), save round-trip checks, and test harnesses.
- `docs/`: measured results and notes for the recovered build, coverage, performance, Vita hardware/Vita3K runs, Unity oracle comparison, and native Vita trophies ([recovered.md](docs/recovered.md), [coverage.md](docs/coverage.md), [performance.md](docs/performance.md), [vita.md](docs/vita.md), [vs-unity.md](docs/vs-unity.md), [unity-oracle.md](docs/unity-oracle.md), [trophies.md](docs/trophies.md)).

Nothing from the game is in this repo. The recovered pipeline, atlas repack, Vita staging tools, and browser builder all verify your install's build identity (`GameAssembly.dll` and `global-metadata.dat` SHA-256); a direct `radical.exe` run of the shipped PC binary does not.

## Building from source

If you only want to play on PS Vita, use the **[Browser VPK Builder](https://xob0t.github.io/t2d-radical/)** above — you do not need to build anything from source.

To develop or rebuild `eboot.bin` or the recovered PC build, you need the following (staging the browser builder with `scripts/vita/stage_web.py` needs neither a built `radical.exe` nor a game install; `--stage-open-base` still uses `t2d-no-fate-vita` as in `.github/workflows/web-builder.yml`, while `--assemble-site` does not):
- **Radical**, built: a checkout of `xob0t/radical` next to this one (`../radical`), or anywhere with `RADICAL_ROOT` pointing at it. Build it and its schemas as its README says (`cmake -G Ninja -B build && cmake --build build`, then `python -I tools/typetrees/gen_schema.py 6000.0.60f1 6000.0.51f1`). It must match the API versions this repo expects (`tools/api.json`: `pipeline` 4, `run_harness` 3, `vita_target` 10, `vita_staging` 1, `texture_pack` 8, `web_builder` 6, `web_site` 1, `port_helpers` 1), and `build/radical.exe` must be up to date with its sources (`ninja -n` clean). `scripts/locate.py` verifies this with Radical's own `tools/port_locate.py` and prints the checkout, revision, and versions; the recovered build records all three repos' revisions in `work/recovered/sources.json`.
- **The T2D Vita port** (`t2d-no-fate-vita`), for the recovered-IL toolchain only: next to this repo, or `T2D_PORT` (read-only). Provides the Rewind fork and 6000.0.60f1 signature library, the repair rules, Mono.Cecil 0.10.0-beta6, the UnityEngine reference assemblies and the scene data (`scenes.json`). The repair engine is Radical's copy (`tools/recovered/engine`). The Vita VPK is always built with `dn2cpp` (zero-Unity): Radical retired the `libil2cpp` Vita track.
- **The game**: your own install of T2D (build `24040403`). Radical is store-agnostic and does not check Steam or any other store; `recovered/passes/Platform.cs` stubs Steamworks in the recovered build.

Every automated PC run is hidden, silent, and bounded: `RADICAL_WINDOW=hidden`, `RADICAL_AUDIO=null` (or `wav:<file>`), and `--frames N`.

### PS Vita (zero-Unity `dn2cpp` VPK and open-source browser builder)

```sh
python -I scripts/vita/build.py                                      # local dev VPK with precompiled shaders (app0:shader-cache.bin)
python -I scripts/vita/build.py --release                            # release VPK with first-launch cg-jobs.bin + VPK verification
python -I scripts/vita/build.py --run --frames 2400 --seconds 300 --env RADICAL_RENDER_SHOT=600,2399
python -I scripts/vita/stage_web.py --assemble-site work/web-site    # stage clean browser UI locally (see .github/workflows/web-builder.yml for --stage-open-base)
```

The browser and native VPKs use the port release tag for the Vita app version. Release `v1.0.0` appears as `01.00` on the console. Fetch tags before building locally.

GitHub Pages builds and deploys the zero-encryption format-3 browser AOT site on release publication and relevant changes to `main` (`.github/workflows/web-builder.yml`): it publishes `tools/web-aot/T2dAotWasm.csproj`, fetches Radical's pinned open-source `aot-toolchain-v1` release and Unity's public `6000.0.60f1` player `UnityEngine.*.dll` modules (SHA-256 verified, never committed to git), generates type-tree schemas, runs `--stage-open-base` + `--verify-base`, and publishes the site with zero hosted game files or encryption.

To check the entire browser build, stage the complete site locally using the workflow above, then run these commands from the port checkout.

```sh
python -m pip install playwright
python -I scripts/vita/check_web.py --site work/web-site --channel msedge
```

Use `--channel chrome` for Chrome or omit the channel after installing Playwright's Chromium with `python -m playwright install chromium`. Pass `--game` to override the game pack's install path. The check serves the staged files on loopback, selects your installation in a headless browser, and saves through a temporary browser file handle. It checks ZIP integrity, the executable, game data, texture pack, LiveArea files, shader jobs and trophies. It removes the temporary VPK on exit. The check requires internet access for Pyodide and does not launch the game.

### PC (offline build)

Build the recovered x64 package first (about six minutes). Its platform pass disables Steam.
Keep both package arguments on direct runs. Omitting them loads the shipped DLL, which can relaunch Steam.

```sh
python -I recovered/build.py                      # into work/recovered-build/x64
RADICAL_WINDOW=hidden RADICAL_AUDIO=null RADICAL_FIXED_DT=1 RADICAL_INPUT_SCRIPT=scripts/input/t2d-level1-pause.txt \
    ../radical/build/radical.exe --game "<T2D folder>" --frames 3100 \
    --work work/runs/level1 --schemas ../radical/work/typetrees \
    --game-assembly work/recovered-build/x64/GameAssembly.dll --il2cpp-data work/recovered-build/x64/Data/il2cpp_data
```

Level coverage and save round-trip tests use that same offline package by default.
Pass `--game-assembly` and `--il2cpp-data` together to select another recovered build.

```sh
python -I coverage/run_levels.py make-save        # once: a sandbox save with every level unlocked
python -I coverage/run_levels.py run --play-frames 14400
python -I coverage/save_test.py
```

### Tests

```sh
python -I recovered/build.py tools                          # build the repair driver with this pack
python -I -m unittest discover -s recovered/tests           # passes, InControl, locate, staging, vita/build, web builder
python -I -B -m unittest discover -s tools/atlas-repack/tests # atlas-repack, frametable, manifest round trip
```

Everything is written under `work/`. The game folder and `t2d-no-fate-vita` are only read.

## Licence

MIT. Parts come from [t2d-no-fate-vita](https://github.com/xob0t/t2d-no-fate-vita) and [katana-zero-vita](https://github.com/xob0t/katana-zero-vita) (both MIT) and are credited where they appear and in [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES).
