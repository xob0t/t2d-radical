# T2D on Radical's Vita engine: probe results and measurements

Moved from Radical's `docs/vita-engine.md` and `docs/vita-il2cpp.md` on 2026-11-30. Radical keeps the engine, the probe host and how they are run; these are the results on T2D's data, and the T2D-specific notes. T2D's data reaches the Vita host with `scripts/vita/stage_data.py` (below).

## Staging T2D's data on the Vita host

```
python -I scripts/vita/stage_data.py [--game "<T2D folder>"]    # then, in Radical: bash tools/vita-engine/emu.sh --data t2d
```

It runs Radical's build identity check first (`GameAssembly.dll` and `global-metadata.dat` matching a build in `game-pack.json` by SHA-256, every file inside the install), and only then copies `Terminator 2D NO FATE_Data` without `il2cpp_data` and `Plugins`, and Radical's 6000.0.60f1 and 6000.0.51f1 schemas, to the Vita host's `<root>/data/Vita3K/ux0/radical-data/` (the host and `<root>` come from Radical's local config, its `docs/local-config.md`) (`t2d/Data`, `typetrees`). Each file is resolved and must be a regular file inside the install. The game folder is only read. It replaces Radical's `tools/vita-engine/stage_data.sh`, which had no build identity check.

## The probes on T2D's data (Radical's `hosts/vita/main.cpp`)

I looked at every image:
- **`frame0-screen.png`.** The 398x224 frame, scaled to 960x544 by point sampling.
  - The rows of sprites show T2D's level art (blue-grey tiles, orange and yellow lights) on the 0.22 grey clear.
  - The red fill is over the green one, as the sorting requires.
  - It is the right way up, matching the PC render probe's `probe1-cam_rt.png`.
- **`frame0-cam_rt.png`** is the same at 398x224.
- **`crt-screen.png`** shows the scanlines and the RGB aperture mask, with the beam's softening.
- **`formats-bc1.png`** is a smooth two-axis gradient: red to the right, green upward.
- **Vita3K's own screenshots** (`shot1/2.png`) show the same frame on the display at 60 fps.

## Measurements (Vita3K on the Vita host: dynarmic JIT on x86 with lavapipe, not console numbers)

| | |
|---|---|
| Binary | eboot.bin 1.49 MB, VPK 1.48 MB; `.text` 2.38 MB (the whole engine, with libvorbis, Wuffs and stb), `.bss` 0.32 MB |
| Process start to `main` | 223 to 249 ms |
| GXM device up | 62 ms; 600 ms on the first run, which loads SceShaccCg and compiles the two clear programs |
| Asset database open (globalgamemanagers and its files) | 54 to 115 ms |
| Four shaders with eight programs | 64 ms from the cache; about 1.2 s compiled |
| Atlas page | 1.5 MB PNG read from resources.assets in 9 to 10 ms; decoded (Wuffs) in 560 to 690 ms; uploaded to CDRAM in 53 to 59 ms |
| Frame CPU time, 240 sprites + 2 fills + blit, 600 frames | p50 2.17 to 2.31 ms, p90 2.43 to 2.52, p99 2.7 to 3.1 (one run's max 11.6) |
| Pacing | frame interval p50 16.67 ms, p99 16.8 to 16.9 ms: 60.0 fps on the vblank; the rest of each frame waits in the display queue (p50 14.4 ms) |
| Device draws per frame | 4: 1 batch of 240 sprites, 2 fills, 1 blit, plus the clears. GXM: 5 vertex and 4 fragment program variants, about 3.75 scenes a frame |
| Audio | 48 kHz, 256-frame grain (5.3 ms); in about 38 s, 2,300 samples clamped to 16 bits from four clips at once |

Memory, as the probe logs it:

- **At start** the kernel has 64 MiB of user memory free beside the 192 MiB newlib heap the host reserves, plus 112 MiB of CDRAM and 26 MiB of phycont.
- **GXM's fixed memory is 11.5 MiB:**
  - three display buffers (6.4 MiB of CDRAM);
  - the back buffer's depth (2.1 MiB);
  - GXM's rings (2.6 MiB);
  - the patcher (0.75 MiB);
  - fixed geometry.
- **The C heap** peaks at 69.3 MiB while the atlas page is decoded: the 64 MiB of RGBA plus the PNG and the loader. It falls to 5.6 to 7.2 MiB afterwards. The objects, the serialized files' metadata and the mixer are the rest.
- **At the end, GXM uses:**
  - CDRAM: 67.1 MiB in 80 MiB of blocks. That is the atlas page (64 MiB, one block), cam_rt and the probe targets, inside a 16 MiB heap block.
  - LPDDR: 10.0 MiB in 12 MiB. That is the geometry pool's pages, the renderer's 4 + 1 MiB batch rings and the transient ring.

## T2D notes from Radical's libil2cpp port (`docs/vita-il2cpp.md` there)

- T2D uses threads, so a single-mutator GC was ruled out.
- T2D ships with incremental GC (`IL2CPP_ENABLE_WRITE_BARRIERS`, 3 ms time slice). Which mode T2D should use on the Vita is a memory and pause trade-off.
- `-Os` for cold generated code and `-O2` for libil2cpp, the GC and hot paths is probably right for T2D.
- T2D's memory budget needs a GC heap cap (`GC_set_max_heap_size`) and the free-space divisor tuned.
- Next: Radical's pipeline on T2D's recovered IL for the Vita: code size with `-O2`/`-Os` per assembly, the live heap and a GC heap cap.

## The memory plan for T2D

Moved from Radical's `docs/vita-engine.md` on 2026-11-30, with the texture figures brought up to date.

The PC build holds 769 MiB of Texture2D: twelve 4096² RGBA32 atlases and one more ([performance.md](performance.md)). The Vita has 112 MiB of CDRAM and about 256 MiB of user main memory (more with the SFO's extended-memory attributes). The atlases can't be resident as the game makes them. The plan, per Codex's review in Radical's `docs/plan.md`:

1. **The port's frame-level repack.**
   - The T2D port measured its repacked pages at 40 to 114 MB per level. This repo's torus pages, which make scaled and rotated draws exact, take 41 to 112 MiB a level as RGBA 4444 ([atlas-repack.md](atlas-repack.md)).
   - They live in CDRAM, with overflow to main memory, and frame time stays the same in the overflow levels (`t2d-no-fate-vita/docs/textures.md`).
   - Radical needs the same: pack per level, page in at level start.
   - In Radical this is texture substitution (Radical's `docs/texture-pack.md`): an engine-side residency rule behind `Texture2D`/LoadImage that serves a game port's pages from a manifest. It needs no game patch. T2D's pages, their torus layout and the per-level figures (41 to 112 MiB a level as RGBA 4444) are in [atlas-repack.md](atlas-repack.md).
2. **Formats.**
   - RGBA4444 halves a page, and it is exact for the art's levels per the probe's rounding check. Whether 4 bits per channel are visually enough for T2D's palette needs a look.
   - BC1/BC3 (UBC) is 1/8 or 1/4 of RGBA8, and works swizzled. That needs a build-time encode step that the repack would run.
3. **The C heap's peak is the decode.**
   - A 4096² LoadImage needs about 64 MiB at once on top of the page's device copy.
   - With repacked, smaller pages this shrinks.
   - The engine can also decode straight into device memory, since GXM textures are CPU-visible, which removes the extra copy.
4. **Everything else measured on PC fits comfortably beside it:**
   - mesh objects and data, 35 MiB;
   - the GC heap, 32 MiB;
   - render textures (4 MiB at T2D's sizes);
   - audio streamed from the resource file.
