# T2D's atlases, repacked for Radical's texture substitution

T2D decodes twelve 4096×4096 PNG atlases ("packs", the TextAssets `texturepack/TexturePack0..11`) into RGBA32 textures at start and keeps all twelve: 768 MiB. The Vita has about 240 MB for the whole game, roughly 160 MB of main memory and 80 MB of CDRAM. Every scene draws from all twelve packs, so loading packs per scene saves nothing.

The T2D Vita port (`t2d-no-fate-vita`, MIT) solved this by repacking every frame at build time into small pages grouped by the scenes that use them (its `docs/textures.md`). `tools/atlas-repack` uses the port's grouping, scene data and check, and writes a **texture pack**: the input to Radical's texture substitution. Radical's side is generic and is described in Radical's `docs/texture-pack.md`. The game's code is not changed.

## What is where

| Path | What |
|---|---|
| `tools/atlas-repack/pack.py` | The build step: frame table, packs, torus pages, pass declarations, page groups, manifest, read-back check. Adapted from the port's `tools/downgrade/atlas/repack.py`. |
| `tools/atlas-repack/programs.py` | The shader passes T2D declares to Radical, and the check that the install's programs are the ones the declarations were written for. |
| `tools/atlas-repack/t2d_provenance.py` | The frame table's input: the Rewind output Radical's recover stage wrote for the checked build, by its provenance record. |
| `tools/atlas-repack/frametable.py`, `il.py`, `packs.py` | The port's frame-table reader (the IL of Rewind's `Assembly-CSharp.dll`) and its pack reader (`resources.assets`), copied with credit. |
| `tools/atlas-repack/levels.py` | Texture memory per level, from a run's `report.json`. |
| `tools/atlas-repack/tests/test_pack.py` | Encodings, torus placement and borders, the manifest round trip, the check, the provenance binding and the guards, on synthetic packs. |
| `tools/port.py` | Where the tools find Radical and the Vita port, and the build identity check. |

## Building the pack

```
python -I recovered/build.py recover          # once: Rewind's output and its provenance record, in work/recovered/rewind
python -I -B tools/atlas-repack/pack.py [--format rgba4444|rgba8] [--codec lz4|none] [--radical <Radical checkout>] [--vita-port <t2d-no-fate-vita>] [--reuse]
python -I -B tools/atlas-repack/levels.py work/texture-pack/rgba4444/report.json
python -I -B -m unittest discover -s tools/atlas-repack/tests
```

The shader probe loads game code even in a one-frame run. Build the offline PC package first with
`python -I recovered/build.py --arch x64 --backend dn2cpp`. The probe also accepts an existing
recovered x64 IL2CPP package with its matching metadata. Set `T2D_PROBE_BUILD` to choose a specific
package directory. A missing or mismatched package stops the probe before launch.

`pack.py` needs the Python packages `numpy`, `Pillow`, `lz4` and `xxhash` (`python -m pip install -r tools/atlas-repack/requirements.txt`). `xxhash` (pinned to 3.6.0, which bundles xxHash 0.8.2) gives each source's XXH3-128, whose output is frozen since xxHash 0.8.0; `pack.py` checks the installed package against known digests before it writes one, and Radical's tests check its own build against the same ones. `lz4` is pinned to 4.4.5, which bundles the reference LZ4 library 1.9.4, whose block format Radical decodes. LZ4-HC's output can change between library versions, so for `--codec lz4`, `pack.py` refuses any other version (`LZ4_PACKAGE`, `LZ4_LIBRARY`) and records them among the pack's inputs, and a test pins the bytes of one block. So every build from the same inputs writes the same pages.

1. **Finding Radical.** `--radical`, then `RADICAL_ROOT`, the variable every tool of this repo reads (`scripts/locate.py`), then a checkout named `radical` next to this one or in a `projects` folder above it (`tools/port.py`). `RADICAL`, which this tool once read instead, is a deprecated alias: taken with a warning when `RADICAL_ROOT` isn't set, and an error when the two name different checkouts. `scripts/vita/build.py` passes `--radical` with the checkout it took. Its `build/radical.exe` must be built, and its `work/typetrees` must hold the schemas (or pass `--schemas`).
   - **Reuse.** `--reuse` keeps the pack already in `--out` only if its `report.json` records the very inputs of this run, under `inputs`:
     - `PACKER_VERSION`, raised with every change to what the tool writes (2: manifest format 4, with page groups; 3: format 5, LZ4 page files; 4: format 6, each source's XXH3-128; 5: `report.json`'s `source_identity`; 6: format 7, the pages in one container laid out in read order; 7: format 8, a named group per scene key);
     - the game build;
     - each source PNG's SHA-256;
     - the recovered `Assembly-CSharp.dll`'s and `scenes.json`'s SHA-256;
     - the declared passes, with their DXBC and Cg digests;
     - the options.

     Its `manifest.bin` must also have the SHA-256 the report records (`manifest_sha256`), its read-back check must have passed, and every container that manifest lists (`pages.bin`) must be a regular file in `--out` of the size the manifest gives: Radical opens every container when it opens the pack, so a pack whose container is missing or cut isn't reused (radical#39's review). Its bytes aren't hashed for this: the read-back check covered them when the pack was built, and `stage_data.py` checks every page's SHA-256 before it sends anything. Otherwise it builds the pack again, and the old `report.json` goes first, so a half-written pack has none. `scripts/vita/stage_data.py` stages only a pack whose `report.json` records the SHA-256 of the manifest it sends. A reused pack must also hold `source_identity` (below).
   - **Source identity** (radical#37's review, finding 2). From format 6 Radical identifies a source at `LoadImage` by its size and XXH3-128 alone, so a manifest whose records had two sources' sizes and XXH3-128 swapped would give each atlas the other's pages. After it writes the manifest, `pack.py` recomputes each source's size, SHA-256 and XXH3-128 from the game's own PNG bytes and requires them to be the manifest's records, in order (Radical's `tools/texture-pack/manifest.py`, `source_proof`). It records the result in `report.json` as `source_identity`, bound to the manifest's SHA-256, for every pack (with `--no-check` too). `stage_data.py` refuses a format 6 or newer pack whose `report.json` has none, has one of another manifest, or has one that doesn't name the manifest's records (`check_source_proof`).
2. **The build identity check**, before anything reads the game. `GameAssembly.dll` and `global-metadata.dat` must match a known build in `tools/port.py` (currently Steam build 24040403), by SHA-256.
3. **The frame table.** It reads `AssetsPack`'s static initialisers in Rewind's `Assembly-CSharp.dll`: 1,211 image rows and 60,324 frames. It reads them only from the recover stage's output whose provenance record (`work/recovered/rewind/provenance.json`) has stage `recover`, pack `t2d`, and the build the check just passed: its name and both SHA-256s. The record must also list the assembly's SHA-256. The assembly is read once, as a regular file, checked, and parsed from those bytes. A folder with no record, such as the Vita port's `work/recover/assemblies`, is refused, because nothing says which build it came from. `--asm` may name another recover stage's `assemblies/Assembly-CSharp.dll`, under the same rule. The standalone `frametable.py` goes through the same checks and writes only under `work/`.
4. **The packs**: the twelve `TexturePackN` TextAssets, read from the game's `resources.assets`.
5. **The pass declarations** (`programs.py`). `radical.exe --probe programs`, run hidden and silent for one frame, lists the install's programs: the DXBC's SHA-256, and the Cg digests of the programs Radical runs for them on GXM (Radical's `docs/texture-pack.md`, "Why the Cg digests"). Both must be the ones pinned:
   - `Unlit/NormalShader`: samples `_MainTex` at uv0, and uses uv0 for nothing else.
   - `Unlit/ColorTransformShader`: the same, and is independent of `_MainTex` while `_Color` is 0 in all four components. That is `BitmapData.fillRect`: `o0 = tex2D(_MainTex, uv) * _Color + _Coloff`.
   - `Hidden/BlitCopy`: the same through `_MainTex_ST`, for Radical's draw check.

   Format 3's `kSamplesUV0` covers every use of uv0: no other output, interpolant or texture reads it. That was checked on 2026-11-30 for all three passes against the DXBC's disassembly (d3dcompiler_47, through t2d-no-fate-vita's `tools/downgrade/shaders/extract.py`, kept in `work/`) and against the Cg programs GXM runs for them (this repo's `recovered/cg`, and Radical's built-in `Hidden/BlitCopy`). In each vertex program the position comes from POSITION and the constants alone, and TEXCOORD0 is read once: `mov o1.xy, v1.xyxx` (NormalShader and ColorTransformShader, which share it), or `mad o1.xy, v1.xyxx, cb0[2].xyxx, cb0[2].zwzz` (BlitCopy's `_MainTex_ST`). In each fragment program that interpolant is read once, by `sample ..., v1.xyxx, t0, s0` (`_MainTex` and its sampler, the only texture), whose result goes to the output alone or through `* _Color` (BlitCopy) or `* _Color + _Coloff` (ColorTransformShader). `programs.py` quotes these lines. A change to one of those Cg programs changes its digest, and the build stops until the new program is checked and pinned. `Unlit/CRTShader` samples at coordinates it computes and isn't declared.
6. **The scene data**: the Vita port's `tools/downgrade/atlas/scenes.json`, read in place. It lists which images each scene draws, from the port's static analysis.
7. **Placement: pages are tori.**
   - Every rect goes into its page at its place in the pack modulo the page's size, and every page side is a power of two that divides 4096. Radical samples the page with Repeat and scales the UVs by a power of two, which is exact. Every sample therefore reads the very texels, with the very weights, it would in the pack, at any scale or rotation, point or bilinear.
   - Each rect gets a 1-texel border (`--border`) of its pack's own neighbours. Past the pack's edge the border holds the pack's other side, as Repeat reads it (the packs wrap with Repeat).
   - Two rects may share a page cell only if it holds the same texel for both. Rects of one pack that touch share their cells freely.
   - Rects are grouped by the set of scenes that use them, as in the port. A rect tries its group's pages, then the last 8 pages other groups opened that are under nine tenths full (`--open-pages`), and then gets a new page. Language fonts and frames no scene reaches get pages of their own.
   - Pages are 256×256 (`--page`). A rect too big for that gets the smallest power-of-two page it fits, up to 4096.
   - The port's skyline packer and transparent padding are gone: frames can't move.
8. **Page groups.** The manifest names the groups placement used, so Radical can read a scene's pages ahead (its `docs/texture-pack.md`, "Loading ahead"): the first draw from a page of a group has Radical's loader thread read and check the group's other pages, so their own first draws only upload.
   - One group per scene set (`set-N`): the pages that hold the frames of exactly that set of scenes. A page that took frames of another set, from the open pages above, is in both groups.
   - `shared`: the pages of the frames at least `--global-frac` of the scenes draw.
   - `lang-XX`: each language's font pages.
   - Frames no scene reaches are in no group: nothing says when they are drawn.
   - `report.json` lists each group's pages, MiB and scene names (`page_groups`).
   - For both formats, 2026-11-30: 209 groups, median 4 pages; 321 pages are in more than one, at most 6. The pages are byte-identical to the format 3 pack's, and so are the sources, frames and passes; only the manifest's groups are new.
   - `scripts/locate.py` needs Radical's `texture_pack` API 8 (a Radical that reads format 8, named groups), and `pack.py` checks it before it writes.
   - **Named groups** (format 8). One per scene key of the scene data that the game's code can name: `app:<Class>`, `level:<id>` and `map:<id>`, the keys the Vita port's scene hooks use. Each is the pages of every scene with that key. Radical reads a named group ahead only when the game's code names it, never at a draw (its `docs/texture-pack.md`, "Groups the game names"). The recovered pass `recovered/passes/ScenePreload.cs` names them where the game decides its next scene (docs/vita.md, "Scene cuts").
     - **Order.** Radical reads a named group in its order, and takes at most its loader's memory (32 MiB) for one name. So the pages come in the order the scene is likeliest to need them that no earlier scene loaded: the pages fewer scenes draw first (the scene's own), then the smaller, then by index. Pages that are resident when the name comes are skipped.
     - **Nothing else changes.** Named groups come after the draw groups in the manifest, so the container's layout (by the draw groups) is the same: the format 8 pack's `pages.bin` is byte-identical to the format 7 pack's, and so are the pages, sources, frames, passes and draw groups. Only the manifest differs (464,262 bytes, SHA-256 `a1daa982...`).
     - 2026-12-01: 84 named groups (41 `app:`, 20 `level:`, 23 `map:`). `app:DesertTownSpriteIntro` is 129 pages (21.9 MiB as RGBA 4444), `app:MissionBriefing` 82 (13.5 MiB), `app:LevelControls` 234 (35.4 MiB), `level:11` and `map:13` (Desert Town) 282 each (46.9 MiB). `report.json` lists them (`named_groups`).
9. **Output**, in `work/texture-pack/<format>/` (`work/texture-pack/<format>-none/` with `--codec none`; `--out` must be under `work/`):
   - `manifest.bin`: Radical's manifest, format 8. Each pack is named by the size, SHA-256 and XXH3-128 of its PNG bytes, with edge Repeat; Radical matches `LoadImage`'s bytes by size and XXH3-128 (its `docs/texture-pack.md`, "Identifying sources"), and the read-back check (`check`) requires all three to be the PNG's. It lists every frame rect with its page and border; the container, `pages.bin`, and its size; every page's offset in it, texel byte count, codec, stored size and the SHA-256 of its stored bytes; the three pass declarations with their Cg digests; and the page groups, draw groups and then named groups, each with its flags.
   - `pages.bin`: the pages, one after another, nothing else (Radical refuses a container with gaps or overlaps). By default each is one LZ4 block of the page's texels, compressed with LZ4-HC at level 12 (the Python `lz4` package, which bundles the reference library; no frame, no size prefix). `--codec none` writes the texels as they are. RGBA 4444 is GXM's `U4U4U4U4_ABGR` layout; RGBA8 is exact. Rows run bottom first. Radical opens the container once and reads each page at its offset, checks its SHA-256 on the stored bytes before it decodes them, and refuses a block that decodes to any other size than the page's (its `docs/texture-pack.md`, "Compressed pages" and "One container").
     - **Layout** (`--layout`, recorded among the options). `groups`, the default: group by group in the manifest's order, each group's pages in its own order (the order Radical's loader reads a group ahead in), a page in several groups with the first of them, and the pages of no group last. So a group's pages are one run of the file, read in the file's order. `index`: the pages' own order.
     - Up to format 6 each page was a file, `pNNN.bin`. Every `p<digits>.bin` an earlier run left is removed (none is part of a format 7 or 8 pack). Before, the cleanup read three characters of the name, so it kept stale pages from p1000 on, and names like p0001.bin.
   - `report.json` and `memory.md`.
10. **Read-back check.** Every rect of every pack, with its border, is read back through the manifest and the written pages as tori, each LZ4 page decoded to exactly its texels' size first. It is compared byte for byte with its pack read with Repeat, rounded for RGBA 4444. Any difference stops the run.

Result on 2026-11-30, for both formats: 25,952 distinct rects in 1,758 pages (317 oversize; 67 shared, 1,591 per scene set, 64 language, 36 unreached). That is 624 MiB as RGBA 4444 and 1,249 MiB as RGBA8. Rects fill 56% of the page area and 57% of the cells are used. The check compared 25,952 rects with their borders, and 0 differ. A run takes 65 s (RGBA8) to 72 s (RGBA 4444), with the programs probe, and about 75 s more with LZ4-HC.

**On disk** (2026-11-30, the same pages; most of a torus page is the padding no frame claims):

| Pages | Codec | Page files | Ratio |
|---|---|---|---|
| RGBA 4444 | none | 624.4 MiB | 1× |
| RGBA 4444 | LZ4, default level | 43.8 MiB | 14.3× |
| RGBA 4444 | LZ4-HC, level 12 (the default) | 26.2 MiB | 23.8× |
| RGBA 4444 | zlib −9 (for comparison; Radical doesn't read it) | 21.3 MiB | 29.3× |
| RGBA8 | LZ4-HC, level 12 | 34.4 MiB | 36× |

The biggest LZ4 page is 986 KiB and the smallest 589 bytes. The format 7 pack's container is 27,492,194 bytes (26.2 MiB), and its 1,758 pages are byte-identical, page for page, to the format 6 pack's page files; the sources, frames, passes and groups are the same too (2026-11-30). The uncompressed RGBA 4444 pages are byte-identical to the format 4 pack's, and the manifests' sources, passes and groups are identical across the three. zlib would be about 19% smaller than LZ4-HC, but LZ4 decodes several times faster, and the decode runs on every load (Radical decodes it at about 1.9 GiB/s on PC). Radical's full draw check on the LZ4 pack is identical to the uncompressed one (below).

### Why tori, and what they cost

The earlier layout (PR #2 before 2026-11-30) packed rects anywhere in 1024² pages and moved the UVs by an offset. On it, 47 of Radical's 48 scaled or rotated draw checks differed from the pack, by up to 255 in a channel. In pack 0's ×1.37 run, 193 of the 200 differing pixels read a neighbouring texel and 7 read the padding. The page and the pack were rounding the same sample position to different texels next to texel edges. No bound on a frame's UVs can prevent that; identical coordinates can. On tori, Radical's full check is identical at every scale, rotation and filter.

Frames that can't move pack less tightly. As RGBA 4444, against the earlier layout:

| Page side | Pages | All pages | Desert Town | Cyberdyne Factory | Worst level |
|---|---|---|---|---|---|
| earlier layout, 1024² | 107 | 514 MiB | 36 MiB | 110 MiB | 110 MiB |
| torus, 1024² | 265 | 898 MiB | 124 MiB | 194 MiB | 292 MiB |
| torus, 512² | 679 | 724 MiB | 68 MiB | 132 MiB | 132 MiB |
| torus, 256² (the default) | 1,758 | 624 MiB | 47 MiB | 112 MiB | 112 MiB |

Smaller pages fold more of a 4096 pack onto each torus, so frames of one scene set fit together better. The price is more pages per scene, so fewer consecutive sprites share a page and batch. The levels a run actually draws need less than the static figure: Desert Town's run loaded 160 pages, 28 MiB as RGBA 4444 (below).

**RGBA 4444 is lossy for this art.** The port's console test judged it visually lossless. But the art isn't 4-bit: rounding changes 24% to 99.5% of the visible pixels in a pack.

## Pointing Radical at it

Use the [offline x64 package](../README.md#pc-offline-build).

```
RADICAL_WINDOW=hidden RADICAL_AUDIO=null <radical>/build/radical.exe --game "<T2D folder>" --frames N \
    --game-assembly work/recovered-build/x64/GameAssembly.dll --il2cpp-data work/recovered-build/x64/Data/il2cpp_data \
    --texture-pack <this repo>/work/texture-pack/rgba4444/manifest.bin [--texture-budget <MiB>]
```

`RADICAL_TEXTURE_PACK` and `RADICAL_TEXTURE_BUDGET` do the same, for tools that pass the environment on. Radical's draw check runs the whole pack: add `--probe texture-pack` to the command above. For Vita3K, `bash <radical>/tools/texture-pack/stage.sh <manifest>` copies what the engine probe's `texture-pack` step needs, and asks the probe for it. The game itself on the Vita gets the whole pack from `scripts/vita/stage_data.py`, which `scripts/vita/build.py` runs (docs/vita.md).

## Memory per level

These are the pages each level draws from according to the scene data: the static figure, made by `levels.py`. Levels are in the order of this repo's `coverage/` runs (`docs/coverage.md`).

| # | Level (id) | Scene | Pages | Oversize | MiB as RGBA 4444 | MiB as RGBA8 |
|---|---|---|---|---|---|---|
| 0 | Desert Town (11) | L11 Desert Town | 282 | 39 | 47 | 94 |
| 1 | Cyberdyne Research (13) | L13 Cyberdyne Research | 315 | 38 | 83 | 166 |
| 2 | Cyberdyne Factory (12) | L12 Cyberdyne Factory | 286 | 40 | 112 | 224 |
| 3 | Future War 1 (0) | L00/16 Future War 1 | 490 | 56 | 108 | 216 |
| 4 | Future War 2 (4) | L04/17 Future War 2 | 514 | 41 | 102 | 204 |
| 5 | Biker Bar (1) | L01 Biker Bar | 265 | 36 | 41 | 82 |
| 6 | Truck Chase (2) | L02 Truck Chase | 274 | 50 | 49 | 98 |
| 7 | Hospital (3) | L03 Hospital | 482 | 38 | 80 | 161 |
| 8 | Cyberdyne HQ (level 5) (5) | L05-07 Cyberdyne HQ | 448 | 74 | 97 | 194 |
| 9 | Cyberdyne HQ (level 6) (6) | L05-07 Cyberdyne HQ | 448 | 74 | 97 | 194 |
| 10 | Cyberdyne HQ (level 7) (7) | L05-07 Cyberdyne HQ | 448 | 74 | 97 | 194 |
| 11 | Freeway Chase (8) | L08 Freeway Chase, Tanker Chase | 325 | 86 | 71 | 142 |
| 12 | Steel Mill (9) | L09 Steel Mill | 399 | 55 | 101 | 202 |
| 13 | Police Station (14) | L14 Police Station | 423 | 37 | 65 | 130 |
| 14 | Future War 4 (15) | L15 Future War 4 | 431 | 54 | 100 | 201 |
| 15 | Future War 3 (10) | L10/18 Future War 3 | 447 | 54 | 100 | 200 |
| 16 | Future War 1 (story) (16) | L00/16 Future War 1 | 490 | 56 | 108 | 216 |
| 17 | Future War 2 (story) (17) | L04/17 Future War 2 | 514 | 41 | 102 | 204 |
| 18 | Future War 3 (story) (18) | L10/18 Future War 3 | 447 | 54 | 100 | 200 |

Every level fits in 41 to 112 MiB as RGBA 4444, against the 768 MiB of RGBA32 packs today. As RGBA8 the worst would be 224 MiB, which doesn't fit. RGBA 4444 is the Vita's format.

## Measured with Radical

These runs were made on 2026-11-30 with Radical's texture substitution (xob0t/radical PR #22) and T2D Steam build 24040403, with Valve's `steam_api64.dll` checked. All runs were hidden and silent, with no `--plugins` and no `--ignore-quit`. The recovered build is this repo's `recovered/build.py` (all stages) on Radical's pipeline.

**The draw check** (`--probe texture-pack`, no budget) covers all 12 packs and all 25,952 frames, in 16 variants each. Frames too big for the 4096² target are drawn in tiles. The variants are the eight flips and −1 shifts at 1:1, then ×1.37, ×1.37 flipped and shifted, ×0.61 at 30° and ×1.5 at −17° flipped and shifted, each with point and with bilinear filtering:

| Pages | Shader | Result | Time |
|---|---|---|---|
| RGBA8 | Hidden/BlitCopy | 12 of 12 packs identical in all 16 variants; 1.91 billion pixels, 0 differ; every draw went to a page; 193 passed, 0 failed | about 40 s |
| RGBA 4444 | Hidden/BlitCopy | the same, against the pack rounded to 4 bits | about 40 s |
| RGBA8 | Unlit/NormalShader | the same | 46 s |
| RGBA 4444, LZ4 pages (format 5, 2026-11-30) | Hidden/BlitCopy | the same: 193 passed, 0 failed, 1.91 billion pixels, 0 differ | 39 s |
| RGBA 4444, `--codec none` (format 5, 2026-11-30) | Hidden/BlitCopy | the same | 39 s |
| RGBA 4444, LZ4 pages (format 6, 2026-11-30) | Hidden/BlitCopy | the same: 193 passed, 0 failed; each source found by SHA-256 and checked against the manifest's XXH3-128 | |
| RGBA 4444, LZ4 pages in one container (format 7, 2026-11-30) | Hidden/BlitCopy | the same: 193 passed, 0 failed | |

**On Vita3K** (the Vita host, instance 42, under its lock; Radical's `tools/vita-engine/emu.sh --data t2d`, run `20261130-064533-i42`, 2026-11-30, after the third review's fixes): the data was staged with `scripts/vita/stage_data.py`, and the RGBA 4444 pack with Radical's `tools/texture-pack/stage.sh`. The engine probe's `texture-pack` step drew all 197 frames of pack 0 in all 16 variants from RGBA 4444 pages through GXM, into a 1024² target in tiles: identical to the pack uploaded as RGBA 4444 in every variant, with every draw sent to a page. The step's synthetic cases pass too, among them A, B, A, B in one scene under a one-page budget (each page loaded once, no eviction), and a declaration whose Cg digests aren't the programs GXM runs, whose draws decode. The pack's BlitCopy declaration carries the Cg digests the build computed on PC, and GXM's programs matched them: every draw of the check went to a page. 152 probe checks passed, 0 failed.

**In the game** (`RADICAL_FIXED_DT=1`, this repo's input scripts):

- **Title and Options** (`t2d-escape-rebind.txt`, 1,200 frames). Shots at frames 60, 300 and 599 show the intro, 800 the title menu, 950 the Options menu, and 1050 and 1120 Controls. With substitution off and with RGBA8 pages, all 14 back-buffer and `cam_rt` shots are byte-identical. RGBA 4444 differs by its rounding. Pages took 32,672 draws, and 942 fills drew without the texture (ColorTransformShader at `_Color` 0, as declared). 0 packs were decoded.
- **Desert Town** (`t2d-level1-pause.txt`, 3,100 frames: menus, the opening, the level, the pause menu), shots at 300, 950, 1950, 2600, 2880 and 3050:
  - off and RGBA8: all 12 shots are byte-identical.
  - 141,014 draws went to pages and 4,293 fills drew without the texture. 0 packs were decoded.
  - Memory at the end: off, 769.4 MiB of Texture2D on the device and 1,204 MiB private. With pages, 1.4 MiB of Texture2D plus 160 pages, 56.8 MiB on PC (RGBA 4444 is expanded to RGBA8 there, so 28 MiB on a Vita), and 362 MiB private. Frame work p50 0.23 ms.
- **Desert Town under an 8 MiB budget** (`--texture-budget 8`):
  - The peak was 8.0 MiB, resident and in flight, as the device allocates it, with 0 loads over budget, for both RGBA8 and RGBA 4444.
  - The level draws from about 18 to 25 MiB a window, so pages thrash. After the third review's eviction fix (a load waits for frees already in flight instead of evicting more), 39,514 loads and 39,489 evictions, with 21,618 waits for the GPU, for both formats. Before it, 50,937 loads and 50,920 evictions. The 3,100 frames took 260 s (RGBA8) and 100 s (RGBA 4444), mostly reloading and hashing pages.
  - The shots are unchanged: RGBA8 under the budget is identical to off, and RGBA 4444 under the budget is identical to RGBA 4444 without one.

## What's left

1. **Loading ahead of a scene's first draw.** Done with named groups (above) and the recovered pass that names them (docs/vita.md, "Scene cuts"). A named group's order is a guess from the scene data, which says which frames a scene draws but not when: a cut whose first frame draws a page that many scenes share can still find it unread (docs/vita.md has the cuts that do).
2. **A level run on the console.** Done for level 1 on a PS Vita console (docs/vita.md, "On a PS Vita console" and "Scene cuts"): textured within 31 MiB of resident pages. The other 18 levels remain.
3. **Batching.** 256² pages split batches more often than the earlier 1024² pages. A batch-aware placement (rects drawn together on one page) is the next step if the console shows draw-call cost.
4. **The other 18 levels'** measured working sets.
