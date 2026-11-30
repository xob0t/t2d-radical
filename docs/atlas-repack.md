# T2D's atlases, repacked for Radical's texture substitution

T2D decodes twelve 4096×4096 PNG atlases ("packs", the TextAssets `texturepack/TexturePack0..11`) into RGBA32 textures at start and keeps all twelve: 768 MiB. The Vita has about 240 MB for the whole game, roughly 160 MB of main memory and 80 MB of CDRAM. Every scene draws from all twelve packs, so loading packs per scene saves nothing.

The T2D Vita port (`t2d-no-fate-vita`, MIT) solved this by repacking every frame at build time into small pages grouped by the scenes that use them (its `docs/textures.md`). `tools/atlas-repack` uses the port's scheme, packer and scene data, and writes a **texture pack**: the input to Radical's texture substitution. Radical's side is generic and is described in Radical's `docs/texture-pack.md`. The game's code is not changed.

## What is where

| Path | What |
|---|---|
| `tools/atlas-repack/pack.py` | The build step: frame table, packs, pages, manifest, read-back check. Adapted from the port's `tools/downgrade/atlas/repack.py`. |
| `tools/atlas-repack/frametable.py`, `il.py`, `packs.py` | The port's frame-table reader (the IL of Rewind's `Assembly-CSharp.dll`) and its pack reader (`resources.assets`), copied with credit. |
| `tools/atlas-repack/levels.py` | Texture memory per level, from a run's `report.json`. |
| `tools/atlas-repack/tests/test_pack.py` | Encodings, packing, the manifest round trip and the check, on synthetic packs. |
| `tools/port.py` | Where the tools find Radical and the Vita port, and the ownership check. |

## Building the pack

```
python -I -B tools/atlas-repack/pack.py [--format rgba4444|rgba8] [--radical <Radical checkout>] [--vita-port <t2d-no-fate-vita>]
python -I -B tools/atlas-repack/levels.py work/texture-pack/rgba4444/report.json
python -I -B -m unittest discover -s tools/atlas-repack/tests
```

1. **Finding Radical.** `--radical`, then the `RADICAL` environment variable, then a checkout named `radical` next to this one or in a `projects` folder above it (`tools/port.py`). Its `build/radical.exe` must be built.
2. **The ownership check**, before anything reads the game. `steam_api64.dll` must pass `radical.exe --check-steam-api`, and `GameAssembly.dll` and `global-metadata.dat` must be Steam build 24040403's, by SHA-256.
3. **The frame table.** It reads `AssetsPack`'s static initialisers in Rewind's `Assembly-CSharp.dll`: 1,211 image rows and 60,324 frames. The default is the Vita port's `work/recover/assemblies`. Radical's `tools/recovered/build.py` recover stage writes the same file to `work/recovered/rewind/assemblies`; pass it with `--asm`.
4. **The packs**: the twelve `TexturePackN` TextAssets, read from the game's `resources.assets`.
5. **The scene data**: the Vita port's `tools/downgrade/atlas/scenes.json`, read in place. It lists which images each scene draws, from the port's static analysis.
6. **Packing**, as in the port:
   - Distinct frames are sorted by the set of scenes that use them.
   - They go into 1024×1024 pages, with 2 transparent texels around each rect.
   - A frame too big for a page gets a power-of-two page of its own.
   - Every page side divides 4096. Two of the four meshes `BitmapData.CreateMultiMeshFrames` bakes per frame use every UV minus 1.0, and read the right texels only because the packs wrap with Repeat. Radical maps such a draw to a page only when the page side divides the source's.
7. **Output**, in `work/texture-pack/<format>/`:
   - `manifest.bin`: Radical's manifest, format 1. Each pack is named by the SHA-256 and size of its PNG bytes. It maps every frame rect to its page and place, and gives every page's file and SHA-256.
   - `pNNN.bin`: the pages, raw texels. RGBA 4444 is GXM's `U4U4U4U4_ABGR` layout; RGBA8 is exact. Rows run bottom first.
   - `report.json` and `memory.md`.
8. **Read-back check.** Every rect of every pack is read back through the manifest and the written pages, and compared byte for byte with its pack: rounded for RGBA 4444, transparent border included. Any difference stops the run.

Result on 2026-11-30, for both formats: 25,952 distinct rects in 107 pages (22 oversize), no two of which overlap in a pack. That is 514 MiB as RGBA 4444 and 1,028 MiB as RGBA8, with 68% fill. The check compared 25,952 rects: 0 differ, 0 border problems. A run takes 13 s (RGBA8) to 22 s (RGBA 4444).

**RGBA 4444 is lossy for this art.** The port's console test judged it visually lossless. But the art isn't 4-bit: rounding changes 24% to 99.5% of the visible pixels in a pack.

## Pointing Radical at it

```
RADICAL_WINDOW=hidden RADICAL_AUDIO=null <radical>/build/radical.exe --game "<T2D folder>" --frames N \
    --texture-pack <this repo>/work/texture-pack/rgba4444/manifest.bin [--texture-budget <MiB>]
```

`RADICAL_TEXTURE_PACK` and `RADICAL_TEXTURE_BUDGET` do the same, for tools that pass the environment on. Radical's draw check runs the whole pack: `radical.exe --game "<T2D>" --probe texture-pack --texture-pack <manifest>`. For Vita3K, `bash <radical>/tools/texture-pack/stage.sh <manifest>` copies what the engine probe's `texture-pack` step needs.

## Memory per level

These are the pages each level draws from according to the scene data: the static figure. Levels are in the order of Radical's `tools/coverage` (its `docs/coverage.md`). Made by `levels.py`. Every figure equals the Vita port's own table.

| # | Level (id) | Scene | Pages | Oversize | MiB as RGBA 4444 | MiB as RGBA8 |
|---|---|---|---|---|---|---|
| 0 | Desert Town (11) | L11 Desert Town | 17 | 2 | 36 | 72 |
| 1 | Cyberdyne Research (13) | L13 | 24 | 1 | 78 | 156 |
| 2 | Cyberdyne Factory (12) | L12 | 22 | 3 | 110 | 220 |
| 3 | Future War 1 (0) | L00/16 | 22 | 2 | 80 | 160 |
| 4 | Future War 2 (4) | L04/17 | 24 | 1 | 78 | 156 |
| 5 | Biker Bar (1) | L01 | 16 | 2 | 32 | 64 |
| 6 | Truck Chase (2) | L02 | 18 | 2 | 40 | 80 |
| 7 | Hospital (3) | L03 | 22 | 1 | 58 | 116 |
| 8 | Cyberdyne HQ (level 5) (5) | L05-07 | 21 | 1 | 72 | 144 |
| 9 | Cyberdyne HQ (level 6) (6) | L05-07 | 21 | 1 | 72 | 144 |
| 10 | Cyberdyne HQ (level 7) (7) | L05-07 | 21 | 1 | 72 | 144 |
| 11 | Freeway Chase (8) | L08 + Tanker Chase | 26 | 2 | 72 | 144 |
| 12 | Steel Mill (9) | L09 | 24 | 1 | 78 | 156 |
| 13 | Police Station (14) | L14 | 20 | 1 | 46 | 92 |
| 14 | Future War 4 (15) | L15 | 23 | 2 | 82 | 164 |
| 15 | Future War 3 (10) | L10/18 | 24 | 1 | 78 | 156 |
| 16 | Future War 1 (story) (16) | L00/16 | 22 | 2 | 80 | 160 |
| 17 | Future War 2 (story) (17) | L04/17 | 24 | 1 | 78 | 156 |
| 18 | Future War 3 (story) (18) | L10/18 | 24 | 1 | 78 | 156 |

- Every level fits in 32 to 110 MiB as RGBA 4444, against the 768 MiB of RGBA32 packs today. The worst is the Factory, whose three oversize layers are 72 MiB of it.
- As RGBA8 the Factory would be 220 MiB, which doesn't fit. RGBA 4444 is the Vita's format.
- Desert Town's two oversize pages are 4096×512 and 4096×256: 4 and 2 MiB as RGBA 4444. On PC, Radical expands RGBA 4444 to RGBA8 for D3D11, so they take 8 and 4 MiB of device memory there.

## Measured with Radical

These runs were made on 2026-11-30 with Radical's texture substitution (xob0t/radical PR #22 at 475f90f) and T2D Steam build 24040403, with Valve's `steam_api64.dll` checked. All runs were hidden and silent.

**The draw check** (`--probe texture-pack`, `Hidden/BlitCopy`, under a 128 MiB budget) covers all 12 packs, all 25,952 frames, and 12 variants each:

| Pages | 1:1, 8 variants × 12 packs | Scaled and rotated, 4 × 12 | Probe | Budget |
|---|---|---|---|---|
| RGBA8 | 96 of 96 identical | 0% to 0.12% of drawn pixels differ | 145 passed, 0 failed, 1,498 s | peak 128.0 MiB; 72,229 loads, 0 over budget |
| RGBA 4444 | 96 of 96 identical (against the pack rounded to 4 bits) | the same | 145 passed, 0 failed, 1,186 s | peak 128.0 MiB; 72,240 loads, 0 over budget |

- The check draws frames in pack order, so a 128 MiB budget thrashes. Most of its time is SHA-256 of reloaded pages.
- No draw left its page, and no pack was decoded.
- With the game's own `Unlit/NormalShader` (`RADICAL_TEXTURE_PACK_CHECK_SHADER=Unlit/NormalShader`), RGBA8 pages and no budget, the check passes its pass check and gives 145 passed, 0 failed in 25 s.

**On Vita3K** (green, instance 42, under its lock), the engine probe's `texture-pack` step checks pack 0 into a 1024² target from RGBA 4444 pages. All 8 variants at 1:1 are identical (561,289 pixels each). The scaled and rotated variants differ in 11 to 1,560 pixels. All 43 probe checks pass. The 31 pages loaded in 866 ms, 701 ms of it SHA-256.

**In the game** (the recovered build from Radical's PR #21 at e120d5d, `RADICAL_FIXED_DT=1`, the coverage tools' level-training script):

- **Title and Options** (shots at frames 60, 300, 599 and 1100): with substitution off and with RGBA8 pages, all 8 back-buffer and `cam_rt` shots are byte-identical. RGBA 4444 differs by its rounding.
- **Desert Town**, 3,000 frames of play, shots at 5 points:
  - off and RGBA8: all 10 shots are byte-identical.
  - RGBA8 under an 8 MiB budget: also identical to off.
  - In each run, 308,205 draws went to pages and 11,234 fills drew without the texture (`BitmapData.fillRect` at a colour multiplier of 0, shown independent of the texture). 0 packs were decoded.
- **Memory**, read from the `mem` line at the end of each run:

| Level | Off: Texture2D on the device | RGBA 4444: pages loaded | Pages, as RGBA 4444 on a Vita | Process private, off → RGBA 4444 |
|---|---|---|---|---|
| Desert Town | 769.4 MiB | 17 pages, 68.0 MiB on PC | 34 MiB | 1,183 → 382 MiB |
| Cyberdyne Factory | 769.4 MiB | 21 pages, 216.0 MiB on PC | 108 MiB | 1,190 → 653 MiB |
| Biker Bar | — | 19 pages, 76.0 MiB on PC | 38 MiB | — → 377 MiB |
| Hospital | — | 17 pages, 96.0 MiB on PC | 48 MiB | — → 430 MiB |

  On PC, RGBA 4444 pages are expanded to RGBA8 for D3D11, so the PC figure is twice the Vita's. Frame work p50 stays at 0.27 to 0.40 ms.

- **Desert Town under an 8 MiB budget** (`--texture-budget 8`):
  - The peak was 8.0 MiB, resident and in flight, with 0 loads over budget, for both RGBA 4444 and RGBA8.
  - The level draws from about 28 MiB a window, so pages thrash: 31,950 loads and 31,948 evictions over 5,935 frames. Frame work p50 rose from 0.28 ms to 81 ms (RGBA 4444) and 108 ms (RGBA8).
  - The shots are unchanged: RGBA8 under the budget is identical to off, and RGBA 4444 under the budget is identical to RGBA 4444 without one.

## What's left

1. **Loading ahead of a scene.** The port's answer is scene keys (the App class, `Game.loadScriptByLevelID`, `GameMap.loadFile`), with a prefetch during the briefing. That needs scene keys in the manifest and a background loader in Radical.
2. **A Vita budget** from free CDRAM, and a level run on the console.
3. **The other 15 levels'** measured working sets.
