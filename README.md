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
   - Everything runs locally in your browser via Pyodide Web Workers and the streaming File System Access API. **Nothing leaves your computer.**
   - The builder verifies your install (`GameAssembly.dll` and `global-metadata.dat` SHA-256), repacks the 4096² atlases into a Vita texture pack, composes the LiveArea art and 33-trophy `TROPHY.TRP`, and writes a self-contained `Terminator2D.vpk`.
3. Copy `Terminator2D.vpk` to `ux0:VPK/` over USB or FTP and install it in VitaShell (leave ~1.3 GB free while installing; ~610 MB once installed).
4. **PS Vita requirements:** HENkaku or Ensō, and VitaShell. The v0.4.0 base and other builds without `shader-cache.bin` also need `libshacccg.suprx` for first-launch compilation. **No `kubridge` or `FdFix` required.** Saves live under `ux0:data/radical/`.
5. **Native PS Vita Trophies (optional):** the VPK includes all 33 native trophies (1 Platinum, 5 Gold, 12 Silver, 15 Bronze) in 13 languages. On retail PS Vita hardware, install **NoTrpDrm** under `*main` in `ur0:tai/config.txt` to enable native trophy popups; without it the game still runs normally using its built-in achievement banners. See [docs/trophies.md](docs/trophies.md) for details and the full trophy list.

The prebuilt Vita base (`eboot.bin`, title ID `TNFR00001`) is built with Radical's clean-room zero-Unity `dn2cpp` AOT runtime and open `vitasdk` — **no Unity `libil2cpp`, no `global-metadata.dat`, no Sony SDK, and no game files** are in this repo. GitHub Pages fetches and SHA-256/manifest-verifies `t2d-web-base.tar.gz` from [GitHub Releases](https://github.com/xob0t/t2d-radical/releases) at deploy time.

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
| Garbage collection | a pause of about 60 ms roughly every 30 s (61 and 62 ms, 36 s apart, in this run); an incremental collector in review brings the longest pause to 3.7 ms |

Longer runs of the same audio fixes on Radical `main` before the release (level 1, 7,200 frames): 0 ms of output silence, frame time p50 16.47 ms and p99 16.89 ms, and level 1 → level 2 loading in about 1 s.

The current release, v0.4.0 (2026-12-05), carries these audio fixes; v0.3.0 could stutter in busy scenes. Known issue: one playtest hung while loading level 2 (the music kept playing); it hasn't been reproduced yet.

**PC** (x64, Direct3D 11, deterministic timing; 2026-11-29): all 19 levels play. A frame's own CPU work is about 1.4–1.6 ms (p50) and 3.7–3.8 ms (p99) in Desert Town and Cyberdyne HQ, with 30–50 draw calls a frame; see [docs/performance.md](docs/performance.md).

---

## What's in this repo

[Radical](https://github.com/xob0t/radical) is the generic Unity-compatible engine: it loads a game's shipped Unity data and runs its code without knowing anything about a specific game. This repo holds everything specific to T2D:

- `web/` and `scripts/vita/stage_web.py`: the [browser VPK builder](https://xob0t.github.io/t2d-radical/) (Pyodide Web Worker + streaming ZIP over the File System Access API), plus the staging/bundling tool (`--bundle` / `--verify-bundle`) used by GitHub Releases and GitHub Pages.
- `recovered/`: T2D's game pack for Radical's recovered-IL pipeline (`game-pack.json`):
  - the repair rules (`rules/`) and compile gate (`gate.txt`) for T2D's Rewind-recovered IL;
  - the IL passes (`passes/`): `Platform.cs` (strips Steamworks and adapts PC-only menu toggles on Vita), `ScenePreload.cs` (names scene texture groups ahead of cuts), `AtlasFastLoad.cs` (adopts atlas `TextAsset`s via `Radical.TexturePack.LoadImage`), and `SpriteBatch.cs` (routes sprite draws through `Radical.QuadBatch`);
  - the InControl replacement T2D links against (`incontrol/`);
  - the build pin (Steam build `24040403` hashes; additional store builds can be added to `recovered/game-pack.json` and `tools/port.py`);
  - `build.py` (runs Radical's pipeline with this pack) and the pack's tests (`tests/`).
- `tools/atlas-repack/`: repacks T2D's twelve 4096² atlases into Radical's format 8 LZ4 texture pack container and manifest ([docs/atlas-repack.md](docs/atlas-repack.md)).
- `scripts/vita/`: `build.py` (builds T2D's Vita VPK with `dn2cpp`, the Vita's only backend, and runs it on Vita3K or console), `stage_data.py` (stages T2D's data and verified texture packs), `stage_web.py` (stages/bundles the browser builder), and `scripts/input/` (input scripts for menus and levels).
- `coverage/`: level coverage runs (all 19 levels on PC), save round-trip checks, and test harnesses.
- `docs/`: measured results and notes for the recovered build, coverage, performance, Vita probes, Vita hardware/Vita3K runs, and native Vita trophies ([recovered.md](docs/recovered.md), [coverage.md](docs/coverage.md), [performance.md](docs/performance.md), [vita-engine.md](docs/vita-engine.md), [vita.md](docs/vita.md), [trophies.md](docs/trophies.md)).

Nothing from the game is in this repo. The recovered pipeline, atlas repack, Vita staging tools, and browser builder all verify your install's build identity (`GameAssembly.dll` and `global-metadata.dat` SHA-256); a direct `radical.exe` run of the shipped PC binary does not.

## Building from source

If you only want to play on PS Vita, use the **[Browser VPK Builder](https://xob0t.github.io/t2d-radical/)** above — you do not need to build anything from source.

To develop or rebuild `eboot.bin`, the recovered PC build, or a new Release base bundle, you need:
- **Radical**, built: a checkout of `xob0t/radical` next to this one (`../radical`), or anywhere with `RADICAL_ROOT` pointing at it. Build it and its schemas as its README says (`cmake -G Ninja -B build && cmake --build build`, then `python -I tools/typetrees/gen_schema.py 6000.0.60f1 6000.0.51f1`). It must match the API versions this repo expects (`tools/api.json`: `pipeline` 4, `run_harness` 3, `vita_target` 10, `texture_pack` 8, `web_builder` 6, `port_helpers` 1), and `build/radical.exe` must be up to date with its sources (`ninja -n` clean). `scripts/locate.py` verifies this with Radical's own `tools/port_locate.py` and prints the checkout, revision, and versions; the recovered build records all three repos' revisions in `work/recovered/sources.json`.
- **The T2D Vita port** (`t2d-no-fate-vita`), for the recovered-IL toolchain only: next to this repo, or `T2D_PORT` (read-only). Provides the Rewind fork and 6000.0.60f1 signature library, the repair rules, Mono.Cecil 0.10.0-beta6, the UnityEngine reference assemblies and the scene data (`scenes.json`). The repair engine is Radical's copy (`tools/recovered/engine`). The Vita VPK is always built with `dn2cpp` (zero-Unity): Radical retired the `libil2cpp` Vita track.
- **The game**: your own install of T2D (build `24040403`). Radical is store-agnostic and does not check Steam or any other store; `recovered/passes/Platform.cs` stubs Steamworks in the recovered build.

Every automated PC run is hidden, silent, and bounded: `RADICAL_WINDOW=hidden`, `RADICAL_AUDIO=null` (or `wav:<file>`), and `--frames N`.

### PS Vita (zero-Unity `dn2cpp` VPK and browser-builder bundle)

For a release, set `RADICAL_ROOT` and `RADICAL_PSP2CGC` on a trusted build machine.
Run the full `cmake --build build` in Radical so the shader probe passes its freshness check.
The [private tag workflow](https://github.com/xob0t/radical/blob/main/docs/vita-web-release.md)
runs the same Python script and leaves the bundle and checksum under `work/web-base/`.
The public Pages job uses the pinned release and never runs the compiler.
The shader probe uses the port's PC build. The release script builds it with dn2cpp
unless you set `T2D_PROBE_BUILD` to an existing recovered x64 package directory.

```sh
python -I scripts/vita/build.py                                      # build zero-Unity dn2cpp VPK (work/recovered-build/armv7-dn2cpp/vpk)
python -I scripts/vita/build.py --run --frames 2400 --seconds 300 --env RADICAL_RENDER_SHOT=600,2399
python -I scripts/vita/build_web_base.py                                # build a fresh VPK and release bundle with precompiled shaders
```

The Pages workflow deploys the base release that `web/base-release.txt` names, not simply the newest one, so a base and the `web/` change that needs it go live together. Releases use semantic versions, `vMAJOR.MINOR.PATCH` (pre-1.0 while the port is in early development: a minor bump for new features or fixes players notice, a patch bump for small fixes). Upload `t2d-web-base.tar.gz` and `t2d-web-base.tar.gz.sha256` to the next `vX.Y.Z` GitHub Release and name it in `web/base-release.txt`. Write release notes for players: what changed, what's known not to work, and how to install; keep build hashes and revisions in a short "Build details" section at the end. If the new base needs a `web/` change that isn't on `main` yet, keep the release a draft until that change merges, then publish it. Publishing triggers the workflow, which verifies and deploys the pinned base.

### PC (shipped and recovered builds)

The shipped game under Radical (for an un-stubbed Steam binary, pass `--steam-appid 1718460` if needed):

```sh
RADICAL_WINDOW=hidden RADICAL_AUDIO=null ../radical/build/radical.exe --frames 600 \
    --game "<T2D folder>" --steam-appid 1718460
```

T2D's code built from recovered IL (~6 minutes), then run:

```sh
python -I recovered/build.py                      # into work/recovered-build/x64
RADICAL_WINDOW=hidden RADICAL_AUDIO=null RADICAL_FIXED_DT=1 RADICAL_INPUT_SCRIPT=scripts/input/t2d-level1-pause.txt \
    ../radical/build/radical.exe --game "<T2D folder>" --frames 3100 \
    --work work/runs/level1 --schemas ../radical/work/typetrees \
    --game-assembly work/recovered-build/x64/GameAssembly.dll --il2cpp-data work/recovered-build/x64/Data/il2cpp_data
```

Level coverage and save round-trip tests (add `--game-assembly ... --il2cpp-data ...` for the recovered build):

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
