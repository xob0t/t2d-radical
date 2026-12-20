# T2D's own code on the PS Vita (milestone 4)

> **Current heap model:** Radical game VPKs now use a **dynamic** TLSF C heap backed by 4 MiB `sceKernelAllocMemBlock` blocks (`hosts/vita/heap.cpp`, Radical's `docs/vita-game.md`) that reserves nothing at startup, leaves a 48 MiB user-RAM reserve for Boehm GC / GXM / thread stacks, and returns empty blocks immediately. `--vita-heap-mb` is a soft live-byte budget for speculative caches rather than a fixed reservation; the `C heap (newlib, 192 MiB reserved)` labels in the November–December 2026 measurement tables below are historical from before the dynamic heap landed.

T2D's recovered code, built by Radical's Vita target (Radical's `docs/vita-game.md`, xob0t/radical#25), ran on Vita3K on 2026-11-30. On the way to its title menu it ran:
- `Main.main()`;
- the attract sequence and its sound effects;
- the title music.

Since 2026-11-30 it draws textured, from the texture pack (docs/atlas-repack.md) staged next to its data: the title screen, the menus, the opening and level 1 (Desert Town), which an input script on the Vita's pad plays (below, "Textured, with the texture pack"). Before, the twelve 4096² atlases didn't fit and everything drew untextured. On 2026-11-30 it also ran on a PS Vita console, textured, to the title and through level 1 ("On a PS Vita console", below).

## Build and run

```
python -I scripts/vita/build.py                     # recover .. vpk, the texture pack (reused if current), then staging; ~15 min from scratch
python -I scripts/vita/build.py --no-stage vpk      # after a Radical change: the VPK only (~2 min incremental)
python -I scripts/vita/build.py --run --frames 2400 --seconds 360 --env RADICAL_FIXED_DT=1 --env RADICAL_RENDER_SHOT=1200,2399
python -I scripts/vita/build.py --run --frames 4000 --seconds 480 --clear-saves --input scripts/input/t2d-vita-level1.txt \
    --env RADICAL_FIXED_DT=1 --env RADICAL_RENDER_SHOT=1050,2600,2800,3350,3850
python -I coverage/vita_save_test.py                # the save round trip, two runs (~7 min)
python -I scripts/vita/stage_data.py --console <console> --dry-run           # local: checks, and what would go where
python -I scripts/vita/stage_data.py --console <console> --dry-run --probe   # also asks the console (in its lock)
python -I scripts/vita/stage_data.py --console <console>       # stage to the console, each part inside its lock
python -I scripts/vita/build.py --run --console <console> --frames 2400 --seconds 1200 --env RADICAL_FIXED_DT=1 \
    --env RADICAL_RENDER_SHOT=1200,2399                             # the same run on the console, inside its lock
```

The console's two need Radical's `tools/vita-console`, its `lock.py` included (Radical's `vita_target` 9). The console's address is always given: there is no default. Radical's `device.py` drives only the consoles its local config lists (Radical's `docs/local-config.md`, `consoles`) and binds each to its own lock file (`device.lock_file`). Both scripts start `lock.py run vita-device` with that file (`device.wrapper_env`) and refuse any other address, or a typo, before any lock is taken. Without `--console`, staging and `--run` go to the Vita host the same config names (`vita_host`; Radical's `vita_target` 10). Results go to `work/vita/console/<run>/`, with `perf.txt` (vitacompanion's clocks, load and frame rate every 10 s).

- **Order.** `scripts/vita/build.py` builds (below), then the texture pack, then stages. `--no-stage` skips the last two, `--no-texture-pack` the pack (the staged one stays as it is).
  - The pack comes from `tools/atlas-repack/pack.py --reuse --radical <the Radical the wrapper took>` (RGBA 4444). It reads the recover stage's output, so it comes after the build. Both use one Radical checkout: `RADICAL_ROOT` (`scripts/locate.py`), passed to the packer explicitly. `RADICAL`, which the packer once read, is a deprecated alias: a warning alone, an error if it names another checkout.
  - The pack in `work/texture-pack/rgba4444` is reused only if its `report.json` records the very inputs of this build:
    - the packer's version;
    - the game build;
    - each source PNG's SHA-256;
    - the recovered `Assembly-CSharp.dll`'s and `scenes.json`'s SHA-256;
    - the declared passes' DXBC and Cg digests;
    - the options.

    The manifest must also be the one the report records, the read-back check must have passed, and every container the manifest lists must be there, a regular file of the size it gives. Otherwise the pack is built again. Before, any `manifest.bin` there was reused.
- **Staging.** `scripts/vita/stage_data.py`:
  - Radical's build identity check (`GameAssembly.dll` and `global-metadata.dat` matching a build in `game-pack.json` by SHA-256);
  - then `Terminator 2D NO FATE_Data` without `il2cpp_data` and `Plugins` to the Vita host's `ux0:radical-data/t2d/Data` (the pack's `vita.data`), with Radical's schemas;
  - then the texture pack to `ux0:radical-data/t2d/texture-pack-f8` (the folder of the pack's `vita.texture_pack`; "One folder per manifest format", below): the manifest and exactly the files it lists, nothing else. Format 8 (like format 7) is 2 files, the manifest and the container `pages.bin`: 26 MiB with LZ4 pages (the default), 625 MiB with `--codec none`. Before format 7, each page was a file (1,759 files). `--texture-pack <manifest>` stages another, `--no-texture-pack` none.
    - The manifest is read once. The files sent are the ones those bytes list (Radical's `pack_files`).
    - The pack's `report.json` must record those bytes' SHA-256 (`manifest_sha256`) and name the build the build identity check passed. From format 6 it must also hold `source_identity`: each source's size, SHA-256 and XXH3-128 recomputed from the game's bytes and matched to the manifest's records (`docs/atlas-repack.md`, "Source identity").
    - The manifest file sent must still have that SHA-256, here and on the Vita host.
    - The manifest must pass Radical's checks: its `tools/texture-pack/manifest.py` makes every check the engine's parser makes (page names, formats, power-of-two sizes, codecs, frames, groups), so the stager publishes no manifest Radical refuses. Before, it read page sizes and names without them, and would have sent a 3x1 page.
    - The manifest's format must be the folder's (`-f8`: format 8).
    - Each page is checked as Radical checks it before upload (Radical's `verify_pack`): the container (or a page's own file) a regular file in the manifest's folder, opened once, its size on that handle the manifest's; each page's stored bytes, its range of the container, of the manifest's SHA-256; and an LZ4 page's block decoded to exactly the page's texels (with the `lz4` package, which staging an LZ4 pack needs). A block that decodes to fewer bytes is refused. Each file is sent with the SHA-256 of the very bytes its pages were checked in, so a container changed since the check isn't sent. The container is read through once, a page at a time, and hashed as it is read, so the check holds one page in memory, not the container. Before format 5, only the size and the SHA-256 were checked, so a block whose digest the manifest declared but that decodes short was sent, and Radical refused it at its first draw.

    Otherwise nothing of the pack is sent, and nothing else either: the pack is checked before the data and the schemas go, on both the Vita host and `--console`. Before, the report and the pages were checked against the build and a manifest read at another time.
  - It writes only inside `ux0:radical-data/t2d/` (the pack's `vita.data` and `vita.texture_pack` must be there) and `ux0:radical-data/typetrees`. Before anything is read or sent, it refuses two destinations that would replace each other: the same folder, one inside the other, or one in the other's versions (`Data` and `Data.v-...`). So a `vita.texture_pack` of `ux0:radical-data/t2d/Data/manifest.bin` is an error, not a pack published over the game's data.
  - Each staged folder is a link to a version folder (`Data.v-<digest>`). A new version is unpacked into a folder of its own (`<version>.tmp-<random>`) and checked on the Vita host against the manifest sent with it: every name, size and SHA-256, and no other file. Only then is it put in place, by renaming a new link over the old one. A run never sees half a copy.
  - Only that publish (the rename, the link and the cleanup) takes the lock on the Vita host per folder (Radical's `vita.py` `remote_lock`). The upload and the check don't, so a run can take its hold while a version uploads. Before, the lock was held through the whole 8-minute upload, and a run that started then waited for it. The cleanup leaves another staging's `.tmp-` folder alone.
  - **Versions in use stay.** After a publish the newest `--keep` versions stay (2 by default), and so does any version a run holds. An older one goes only if an exclusive flock on its `<version>.hold` can be had at once; otherwise the log says `kept ...: a run holds it`.
  - It sends nothing that is already there unchanged (the version's `.radical-stage` record), so later builds don't resend the 551 MB.
- **Building.** `recovered/build.py --arch armv7 --backend dn2cpp`: Radical's pipeline with this pack, with dn2cpp, the Vita's only AOT backend since Radical's `vita_target` 9 (`--backend il2cpp` is refused). The VPK is `work/recovered-build/armv7-dn2cpp/vpk/radical_vita_game.vpk`, title `TNFR00001` (the pack's `vita` section). Its `radical-game.txt` names the texture pack, `ux0:radical-data/t2d/texture-pack-f8/manifest.bin` (the pack's `vita.texture_pack`), which Radical's host opens before the first scene. `--arch` and `--game` are the wrapper's: any spelling of them after `--` is refused, and `--game` goes to both the staging and the build.
- **LiveArea art.** Both `scripts/vita/build.py` and `recovered/build.py --arch armv7` generate and inject verified PS Vita LiveArea art (`icon0.png`, `pic0.png`, `livearea/contents/{bg0.png, startup.png, template.xml}`) into the VPK by default: the 128x128 bubble (`icon0.png`) is extracted from the game's own T-800 sprite (`IMAGE_HIGH_T800_ARRAY_3` in `resources.assets`), while `bg0.png`, `startup.png`, and `pic0.png` are generated from T2D's SHA-256-pinned Steam store images declared in `recovered/livearea.json` (reusing the verified cache in `work/livearea-store/` when present). When building offline with a cold Steam art cache, the build fails closed instead of shipping a blank VPK; pass `--no-livearea` to opt out explicitly, or `--vita-livearea <dir>` to supply your own validated directory. For an already-built VPK, `python -I tools/t2d_livearea.py --pack-vpk <vpk>` generates and injects the validated LiveArea set atomically.
- **Native PS Vita trophies.** Both `scripts/vita/build.py` and `recovered/build.py --arch armv7` generate and inject the 33-trophy pack (`work/trophies/TROPHY.TRP`, `TNFR00001_00`, 1P / 5G / 12S / 15B = 1,035 pts, 13 languages) into the VPK by default (pass `--no-trophies` to opt out, `--vita-trophy TNFR00001_00=<path>` to override, or `--export-trophies` to generate it standalone). `tools/t2d_trophies.py` provides `build`, `verify`, and `dump` subcommands; see [docs/trophies.md](trophies.md) for NoTrpDrm requirements, the full 33-trophy mapping, runtime hooks, and verification checklist.
- **Application.platform and Vita flags.** `vita.platform` is `WindowsPlayer` (matching PC), so InControl and Unity's linked libraries behave the same on both hosts. `recovered/passes/Platform.cs` hooks `Utils.initUtils()` with a guarded call to Radical's `Radical.Runtime.Target()` icall (`"pc"` / `"vita"`): on `"vita"`, it sets `Utils.FULL_SCREEN = false` and `Utils.NO_EXIT = true`, hiding the PC-only "Full Screen" and "Exit Game" menu items on the Vita while keeping `CONSOLE_BUILD` false and PC menus unchanged.
- **Running.** `--run` uses Radical's `tools/recovered/vita_emu.sh`: Vita3K instance 44, under the `vita3k-44` lock and the Vita host's lock on the title. `--input <script>` drives it, `--clear-saves` starts with no saves. It fails unless the game ended this run with exit 0 after every frame.
  - **One pack version a run.** Before the run starts, `--run` holds the texture pack's published version (`stage_data.py`, `hold_texture_pack`), in the folder the VPK's own `radical-game.txt` names (not the one the game pack names now, so an older VPK holds the pack of its own format). Under the pack's staging lock it reads which version the link names. It takes a shared flock on that version's `.hold`, held by a process on the Vita host that lives as long as the run's ssh session, and releases the staging lock.
  - The host gets that version's own folder and its manifest's SHA-256: `RADICAL_TEXTURE_PACK=ux0:radical-data/t2d/texture-pack-f8.v-<digest>/manifest.bin` and `RADICAL_TEXTURE_PACK_SHA256`. Radical opens only that manifest (its `docs/vita-game.md`).
  - So a pack published during the run neither reaches the run nor deletes the version it reads. Before, the host opened `texture-pack/manifest.bin` through the link, and Vita3K resolved the link again on every page read. A publish mid-run could mix two versions' pages, and its cleanup could delete the version being read.
  - An `--env RADICAL_TEXTURE_PACK=...` of your own takes no hold.

  Results go to `work/vita/emu/<run>/`:
  - `radical.log`, `icall-report.txt` and `frames.tsv` (one row a frame: work time, draws, the texture pack's residency, loads and evictions, the heaps; Radical's `tools/frames.py` summarizes it);
  - `shot-<frame>-backbuffer.png` and `-rt-RenderCamera.png` (the game's 398x224 camera target; `-cam_rt.png` before Radical's `run_harness` 3);
  - Vita3K's `vita3k.log`.
- **One folder per manifest format.** A VPK's host reads the manifest formats up to the `texture_pack` API of the Radical it was built from, and refuses a newer one: the run stops at start. An installed VPK keeps the folder its `radical-game.txt` names. So publishing a format 5 pack to the folder a format 4 VPK reads would stop that VPK at its next start (t2d-radical#9's review). The folder names its format instead:
  - The game pack's `vita.texture_pack` is `ux0:radical-data/t2d/texture-pack-f8/manifest.bin`, for the format `tools/atlas-repack/pack.py` writes (8). `texture-pack-f7`, `texture-pack-f6` and `texture-pack-f5` keep the earlier packs the VPKs built before them read (on the Vita host). A test checks that the two agree (`recovered/tests/test_vita_build.py`).
  - `stage_data.py` publishes only a manifest of the folder's format there (`endpoint_format`). Before it reads the game, it refuses a `vita.texture_pack` whose folder names no format (`<name>-f<N>`). A pack of a newer format goes to a folder of its own, with a VPK built to name it.
  - `texture-pack`, the folder of the format 4 VPKs built before this, is never published to again. It keeps the format 4 pack those VPKs read on the Vita host (`texture-pack.v-0e9807d93fac24b5`). On the console it and `texture-pack-f5` were deleted on 2026-11-30 for room, once the VPK installed there named `texture-pack-f6` ("One container", below).
  - `build.py --run` holds the folder the VPK names, so a VPK built before a format change runs with its own pack.
  - The console (`stage_data.py --console`) has the same destinations as console paths. Before taking any lock or uploading a byte, `stage_data.py --console` runs all local checks (build identity, schemas, texture pack manifest/report/pages, and data file list) and then spawns each part inside the console's lock. Radical's `device.publish` puts each part in place by renames under a journalled intent, and `--keep` prunes with `device.prune`, which takes only this stager's versions of that folder (`texture-pack-f8.v-...`, never `texture-pack.v-...`). Radical's console `run.py` pins the pack the VPK's own `radical-game.txt` names, as `build.py --run` does on the Vita host.
  - The other choice was to publish only while installing the matching VPK. It wasn't taken: Vita3K instances share the Vita host's `ux0:radical-data` and each installs its own VPK, so one publish can't be tied to every VPK that reads the folder. A console run installs its VPK apart from staging, and could find a pack staged since its install.
- **GC.** The pack's `vita.gc_time_slice_ms` is 3: T2D's own build uses Unity's incremental GC with a 3 ms time slice, so its VPK builds Boehm in incremental mode (Radical's `docs/vita-game.md`, "The GC"; "The GC on the console", below). `-- --vita-gc-time-slice-ms 0` builds the GC that stops the world, for comparisons.
- **Versions.** `scripts/locate.py` needs Radical's `vita_target` API 6 (which added `Radical.Runtime.Target()`; 5 added `gc_time_slice_ms`, xob0t/radical#36), and its `pipeline` API 4 (store-agnostic build identity without `steam_api64.dll` checks; 3 added `vita.gc_time_slice_ms`). Since 4 the `vita` section's `data` and `texture_pack` must be inside `ux0:radical-data/`, where Radical's safe eboots can open them (xob0t/radical#31; 3 added `texture_pack`, xob0t/radical#26). Holding a version needs #26's host too, which reads `RADICAL_TEXTURE_PACK_SHA256`. The pack is manifest format 8, with draw and named page groups, LZ4 pages in one container and each source's XXH3-128, so `scripts/vita/build.py`, `scripts/vita/stage_data.py` and the packer also need Radical's `texture_pack` API 8.

## Shaders

T2D's three shaders (`Unlit/NormalShader`, `Unlit/ColorTransformShader` and `Unlit/CRTShader`) draw on the Vita with this port's Cg programs in `recovered/cg` (Radical's `docs/vita-shaders.md`). The game pack names their manifest (`vita.cg_programs`), and Radical's package stage puts them in the VPK as `app0:cg/`. `Hidden/BlitCopy` is one of Radical's built-in programs. The files are byte for byte what Radical held in `runtime/render/vita_programs.cpp` before it took game programs from ports, so their Cg digests, which `tools/atlas-repack/programs.py` pins and the texture pack's pass declarations name, are unchanged. After editing one, run the `package` and `vpk` stages again, check the program, and pin its new digest. Radical's engine probes get them with `bash tools/vita-engine/build.sh --cg <this repo>/recovered/cg`.

## How far it gets

Run `work/vita/emu/20261130-055407-i44` (2400 frames, no texture pack). After the review fixes, run `work/vita/emu/20261130-073402-i44` reached the same point: 805 icalls bound, 87 called, all implemented, `Main.main` to the end, 2400 frames, exit 0, 0 managed exceptions.

| Step | |
|---|---|
| `il2cpp_init` | 131 ms; asset database open in 114 ms |
| Icalls | 805 bound: 213 implemented, 592 stubs, the same as the x64 recovered build on PC |
| `Main.main()` | runs to the end (`Main.app=set`, `Main.stageRef=set`) |
| Icalls called | 87, **all implemented; no stub was reached** (the PC title run calls 86) |
| First frame | frame 0 ends 6.4 s after the process starts, including the first-launch GXP compiles (~1 s) |
| Attract sequence | frames ~600–1500: 350 DrawMesh a frame (max 460) in about 6 batches, with its sound effects |
| Title menu | from frame ~1500: `Main_Theme_Loop` and `ambience_3` play; 44 DrawMesh, 34 device draws a frame |
| Exit | frame 2400, exit 0, 0 managed exceptions |

Screenshots:
- `shot-2399-backbuffer.png` shows the title screen's layout: the logo bar, the subtitle and five menu lines, as untextured quads. The atlases failed to load (below).
- `shot-1200-backbuffer.png` is the attract sequence, also untextured.

Frame times (Vita3K on the Vita host, dynarmic on x86 with lavapipe, not console numbers):

| Frames | CPU work p50 / p99 / max | Real fps |
|---|---|---|
| 0–299 (start-up, atlas decodes) | 1.29 / 233 / 5500 ms | 37.3 |
| 900–1199 (attract, 350 draws) | 5.41 / 7.89 / 16.3 ms | 56.5 |
| 1500–2399 (title) | 2.4 / 3.0 / 13.5 ms | 56.5–59.7 |
| whole run, frame 10 on | p50 2.32, p90 5.70, p99 16.69, max 113.7 ms | |

The slow frames are 1 (276 ms), 8 (233), 9 (2031: eleven atlas decodes failing) and 300 (114).

Peak memory (`I mem` lines):

| | |
|---|---|
| C heap (newlib, 192 MiB reserved) | 110.4 MiB taken, 109.5 used at the end. Mostly the 153,962 Mesh objects T2D makes at start, which PC makes too |
| GC heap | 28.7 MiB (22 MiB used) |
| GXM CDRAM | 67.7 MiB: one 4096² atlas (64 MiB) and the render textures |
| GXM LPDDR | 14.0 MiB peak |
| Kernel user memory free | 120.3 MiB at the end (of the extended mode's budget) |
| Audio | 843 of the 930 clips have data; 0.0 MiB of it in memory (streamed from `resources.resource`). Audio memory is not a blocker. |
| Code | eboot.bin 14.8 MB, VPK 16.3 MB; `.text` 17.8 MB, `.rodata` 3.5 MB, unwind 1.0 MB, `.data` + `.bss` 1.3 MB |

## Failures, in first-hit order

1. **Fixed in Radical: `Environment.ProcessorCount` was -1.** newlib's `sysconf`; Radical's `os/Vita/Stubs.cpp` now wraps it.
   - Before the fix, `FormatterServices`' static constructor threw in `Sound.createSoundFromFile`, under `AssetsEmbed.staticInit` and `Main.init`.
   - `Main.main()` stopped there, and every frame was blank (`work/vita/emu/20261130-051410-i44`).
2. **Fixed with the texture pack: the atlases didn't fit.**
   - Without it, `LoadImage` of the first 4096² pack worked (64 MiB in CDRAM), and the other eleven failed ("did not decode as PNG or JPEG"): a decode needs two 64 MiB buffers in the C heap at once, beside the uploaded first atlas. The sprites drew untextured.
   - Now Radical's host opens the staged pack, and all twelve `LoadImage` calls make stand-ins served from pages (below).
3. **Fixed in Radical: saves.** The class libraries made `ux0:data/radical/<product>/Terminator_SaveStats.dat` relative to `app0:` (`app0:/ux0:data/...`). Radical's platform layer now gives such paths their own device back, and replaces a file on rename without removing the old one first (Radical's `docs/vita-game.md`). `coverage/vita_save_test.py` (below) passes.
4. Harmless, the same as on PC: `File.Exists` on `Resources/audio/**.wav` loose files, which don't exist.

## Saves

`coverage/vita_save_test.py` on Vita3K, 2026-11-30 (`work/vita/saves/{a,b}/`):
- **Run A** (4,070 frames, from no saves): `coverage/save_test.py`'s run A script through the game's menus. Options → Controls rebinds Melee from V to K, Audio lowers the music five steps, the options close, and a story starts on Hasta La Vista. Both files are written to `ux0:data/radical/Terminator 2D_ NO FATE/` (`persistentDataPath`): `Terminator_SaveSettings.dat` with `musicVolume` 0.9 and Melee on K alone (InControl's format, key 46), `Terminator_SaveStats.dat` with `storyDifficulty` 2. vita_emu.sh: PASS, exit 0.
- **Run B** (the same instance's saves): the title and the options, nothing changed. Vita3K's log shows the guest opening the settings file at start-up, and after the run both files still hold run A's values (music 0.9, Melee K, the stats byte for byte). T2D only rewrites its settings when one changed, so run B writes nothing.
- On PC the same check (`coverage/save_test.py` on the recovered x64 build) also passes after these changes.

## Textured, with the texture pack

On Vita3K (the Vita host, instance 44, under its lock and the title's), 2026-11-30, with xob0t/radical's `vita/texture-pack-host` branch. The data and the whole RGBA 4444 pack were staged by `scripts/vita/stage_data.py` after the ownership check (Valve's `steam_api64.dll`, valid; Steam build 24040403). Every run passed `vita_emu.sh` (exit 0 after every frame) with 0 managed exceptions.

**What Radical's host did.** It opened `ux0:radical-data/t2d/texture-pack/manifest.bin` (12 sources, 25,952 frames, 1,758 pages, 624 MiB) in 100 ms, with the auto budget: 80 MiB, from 96 MiB of CDRAM for textures once GXM was up (16 MiB free in GXM's heap, 90 MiB free in the kernel) less the 16 MiB reserve. All twelve `LoadImage` calls became stand-ins served from pages. No source was decoded, no draw fell back, no page was unusable, and no allocation failed.

**Screenshots** (`work/vita/emu/`):
- Title: `20261130-082231-i44/shot-2399-backbuffer.png` (the title menu), `shot-1200-backbuffer.png` (the attract sequence's skull in flames).
- Level 1: `20261130-083921-i44/shot-3350-backbuffer.png` (Desert Town, the player and the first enemy), `shot-3550` (the enemy down, 2000 points), `shot-2600` (the Level 1 card), `shot-2800` (the controls screen with the PS Vita's glyphs), `shot-3750` and `shot-3850` (paused, the cursor moved to MUSIC), `shot-950`/`1050` (Select Mode, Difficulty).

**The runs.**

| Run | Frames | Input | Page loads | Evictions | Peak pages | Draws to pages | Independent | Decoded |
|---|---|---|---|---|---|---|---|---|
| `20261130-082231-i44`, title | 2,400 | none | 93 (242 ms, 205 of it SHA-256) | 0 | 16.6 MiB | 255,829 | 1,225 | 0 |
| `20261130-083921-i44`, level 1 | 4,000 | `t2d-vita-level1.txt` | 183 (465 ms, 385 SHA-256) | 0 | 31.2 MiB | 191,573 | 7,397 | 0 |
| `20261130-084320-i44`, level 1, `RADICAL_TEXTURE_BUDGET=8` | 4,000 | the same | 427 (1,009 ms) | 392 | 8.0 MiB, 0 loads over | 192,361 | 7,397 | 0 |
| `20261130-085152-i44`, level 1, the VPK rebuilt at Radical 32e569e | 4,000 | the same | 184 | 0 | 31.4 MiB | | | 0 |

Under the 8 MiB budget, the shots at frames 1050, 2800 and 3850 are byte-identical to the 80 MiB run's. The one at 3350 differs in 25 pixels of one small sprite: the game's own state had diverged by then (the runs' `DrawMesh` counts differ from frame 1666 on), so it isn't the pages.

**Frame times** (`frames.tsv`, Radical's `tools/frames.py`). With `RADICAL_FIXED_DT=1` nothing sleeps, so a frame's work includes present's wait for vsync: 16.6 ms is 60 fps. Vita3K on the Vita host (dynarmic on x86, lavapipe), not console numbers.

| Run, frames | Scene | Work p50 / p99 / max (ms) | Pages resident | Loads (frames with loads; most in one frame; worst load time) |
|---|---|---|---|---|
| title, 10-299 | start-up | 16.46 / 89.87 / 147.4 | 0.5 MiB | 2 |
| title, 300-899 | intro | 16.52 / 16.81 / 174.5 | 4.9 MiB | 17 (11; 3; 18.1 ms) |
| title, 900-1499 | attract | 16.59 / 17.31 / 57.7 | 10.4 MiB | 40 (14; 26; 42.3 ms) |
| title, 1800-2399 | title menu | 16.61 / 16.81 / 21.0 | 16.6 MiB | 0 |
| level, 900-1499 | Select Mode, Difficulty | 16.58 / 16.77 / 24.7 | 13.5 MiB | 37 (29; 7; 16.9 ms) |
| level, 1500-2599 | the level's opening dialogue | 16.59 / 16.76 / 42.2 | 22.5 MiB | 49 (36; 7; 39.6 ms) |
| level, 2600-2999 | Level 1 card, controls screen | 16.58 / 16.74 / 113.0 | 26.4 MiB | 15 (11; 5; 32.2 ms) |
| level, 3000-3699 | Desert Town, playing | 16.57 / 16.78 / 17.2 | 31.2 MiB | 38 (36; 2; 10.8 ms) |
| level, 3700-3999 | paused | 16.59 / 16.82 / 22.3 | 31.2 MiB | 0 |

The start-up's slow frames (49-57) are GC collections, as without the pack. Frame 2939 (113 ms) loaded no page. In the log's own `time` lines, windows without screenshots run at 60.0 fps real, and those with one show frames of about 300 ms: the read-back, which the work figure leaves out.

**Peak memory per heap** (the `mem` and `gxm` lines; `frames.tsv`'s heap columns):

| | Title run | Level 1 run |
|---|---|---|
| C heap (newlib, 192 MiB) | 114.9 MiB taken, 113.8 used | 116.2 MiB taken, 115.4 used |
| GC heap | 28.7 MiB | 28.7 MiB |
| GXM CDRAM | 20.3 MiB (16.6 of pages, 4.3 of render textures) | 35.0 MiB (31.2 of pages) |
| GXM LPDDR | 14.0 MiB | 14.0 MiB |
| Kernel free at the end | user 120.3 MiB, CDRAM 74 MiB | user 120.3 MiB, CDRAM 58 MiB |

Without the pack, CDRAM peaked at 67.7 MiB for one decoded atlas, and eleven atlases failed.

**Page loads at first draw** (before loading ahead, below). A page is read, hashed and uploaded on the frame that first draws it. The worst frames were the attract sequence's start (frame 1091: 26 pages, 42.3 ms of loading, a 57.7 ms frame), the cut from the opening into the level (frame 1520: 6 pages, 39.6 ms, a 42.2 ms frame) and the Level 1 card (frame 2670: 5 pages, 32.2 ms). That is one to three missed vsyncs at scene changes, and nothing while playing (at most 2 loads, 10.8 ms, in a frame that still made 16.6 ms). SHA-256 is about 83% of the load time. Not implemented here; the proposal (Radical's `docs/texture-pack.md`, "What's left"): the manifest names this pack's scene-set page groups, which `tools/atlas-repack/pack.py` already makes, and the first draw from a group loads its other pages on a background thread, so the main thread only uploads. The console's timings are still to be measured: Vita3K's CPU and file reads are faster.

**Input on the Vita.** The PC scripts press keys, and the Vita has no keyboard: the recovered InControl reads none there (`recovered/incontrol/Keys.cs`). `scripts/input/t2d-vita-level1.txt` plays `t2d-level1-pause.txt`'s route on joystick 1, "PS Vita", in the PSP2 layout: Cross for Return and jump, Square to shoot, Start to pause, the d-pad's axes for the arrows. Two things differ from PC:
- Start skips the opening cutscene; Cross doesn't. With Cross the cutscene played to frame ~3250 and the later presses fell inside it.
- The level's opening dialogue and the Level 1 card come later than on PC, so the card's Cross is at 2650 and play starts at 3100.

The first try reached nothing: Radical's Vita host polled the real pad every frame after the script and overwrote its buttons. That is fixed in Radical (its `docs/vita-game.md`): with a script, the pad and the touch panel stay off, as on PC.

### After the review fixes (2026-11-30)

The same runs again, with this repo's review fixes and xob0t/radical#26's (Radical `da9a13e`, VPK and pack rebuilt; the pack came out byte-identical, version `texture-pack.v-a75a57ed53ad8970`). Each run held its version and gave the host its own folder and manifest SHA-256 (`16c753c16c1bc30b...`). The budget is now "auto, pages in CDRAM only". All passed, with 0 managed exceptions, 0 sources decoded, 0 fallbacks, 0 failed allocations and 0 unusable pages.

| Run (`work/vita/emu/`) | What | Loads | Evictions | Peak pages | Work p50 / p99 / max |
|---|---|---|---|---|---|
| `20261130-094203-i44` | title, 2,400 frames | 93 (237 ms) | 0 | 16.6 MiB | title menu 16.50 / 16.64 / 17.1 |
| `20261130-094431-i44` | level 1, 4,000 frames | 183 (463 ms) | 0 | 31.2 MiB | playing (3000-3699) 16.48 / 16.64 / 16.9 |
| `20261130-094743-i44` | level 1, `RADICAL_TEXTURE_BUDGET=8` | 461 | 426 | 8.0 MiB, 0 over | playing 16.49 / 16.67 / 16.9 |
| `20261130-103823-i44` | level 1, 9,000 frames, a new version published during it | 181 | 0 | 31.0 MiB | playing 16.49 / 16.69 / 17.5 |

- The figures match the runs before the fixes (93 / 183 loads; 427 loads and 392 evictions under 8 MiB then, 461 and 426 now, as the game's state diverges from frame 1668 on).
- Under 8 MiB, the shots at 1050, 2600 and 2800 are byte-identical to the 80 MiB run's. The ones at 3350 and 3850 differ by the game's state: the paused frame has a second enemy on screen, and both are fully textured.
- The new `frames.tsv` columns: `trim_ms` is in the work time, and `host_ms` (the heap queries) is 0.1-0.2 ms a frame, outside it.

**A version published during a run** (review finding 1).
- The run held version B, `texture-pack.v-7fe6dc7a20315eda`: another layout of the same pack, `pack.py --open-pages 7`, 1,772 pages.
- `stage_data.py --keep 1` published A, `a75a57ed`, at 12:39:09, about frame 2220 by the Vita3K log's times. Its cleanup logged `kept texture-pack.v-7fe6dc7a20315eda: a run holds it`, and the link moved to A.
- The run read 65 more pages after that, in 54 frames, all from B's own folder and checked against B's manifest. It ended with 0 unusable pages and nothing decoded.
- After the run, B's `.hold` was free.
- Before the fix, the host opened `texture-pack/manifest.bin` through the link. Those 65 reads would have gone to A's folder, where B's pages don't exist or differ. A `--keep 1` publish (or the third publish with the default 2) would also have deleted B under the run.

Three earlier tries didn't overlap: the upload took longer than the run. One of them showed the lock problem above.

### Loading ahead (2026-11-30)

The pack's manifest now names its page groups (docs/atlas-repack.md, "Page groups": 209 groups, one per scene set, plus `shared` and the language fonts). Radical reads a group's other pages on a loader thread once one of them is drawn: it reads them, checks their SHA-256, and holds them until their draw, which then only uploads (Radical's `docs/texture-pack.md`, "Loading ahead"). Nothing in the game or in Radical names T2D's scenes.

**The runs.** All six were on Vita3K on the Vita host, instance 44, under its lock and the title's, one at a time, with the VPK built from Radical `render/texture-pack-preload` (a26094d) and this branch. The pack was version `texture-pack.v-0e9807d93fac24b5`, manifest SHA-256 `2eb71c1e95c99b3c...`; its pages are byte-identical to the format 3 pack's. Each pair is the same VPK and the same pack, with loading ahead on (the default, a 32 MiB cap) and off (`RADICAL_TEXTURE_PRELOAD=0`, which is how pages loaded before). Every run passed `vita_emu.sh`: exit 0 after every frame, 0 sources decoded, 0 unusable pages, 0 loads over budget.

| Run (`work/vita/emu/`) | | Loads: main thread / prepared ahead | Worst frame with loads | p99 of frames with loads | Work p99 (whole run) | Main-thread load time |
|---|---|---|---|---|---|---|
| title, 2,400 frames | off `20261130-113527-i44` | 93 / 0 | 58.4 ms (1091: 26 pages, 41.8 ms of loading) | 58.4 | 17.08 | 233 ms (198 SHA-256) |
| | on `20261130-113243-i44` | 7 / 86 | 17.5 ms (393: 3 pages read here, 10.3 ms) | 17.5 | 16.99 | 44 ms (17 SHA-256) |
| level 1, 4,000 frames, `t2d-vita-level1.txt` | off `20261130-114111-i44` | 183 / 0 | 44.9 ms (1520: 6 pages, 41.6 ms) | 36.5 | 17.03 | 484 ms (387 SHA-256) |
| | on `20261130-113800-i44` | 36 / 146 | 42.4 ms (1520: 4 read here, 2 prepared, 37.3 ms) | 37.5 | 16.75 | 197 ms (115 SHA-256) |
| level 1, `RADICAL_TEXTURE_BUDGET=8` | off `20261130-114743-i44` | 421 / 0, 386 evictions | 57.8 ms (2940: 13 pages) | 30.1 | 17.18 | 1,019 ms |
| | on `20261130-114428-i44` | 409 / 15, 389 evictions | 60.3 ms (2940: 13 pages) | 29.6 | 16.83 | 981 ms |

(The table's "main thread" counts are frames.tsv's from frame 10; the log's run line counts every frame.) The frames that were the problem:

| Frame | Before (off) | After (on) |
|---|---|---|
| 1091, the attract sequence starts: 26 pages | 58.4 ms (41.8 of loading) | 16.5 ms: all 26 prepared ahead, 2.3 ms to upload them |
| 1626, title: 8 pages | 23.6 ms | 16.5 ms: prepared ahead |
| 813, intro: 3 pages | 21.8 ms | 16.3 ms: prepared ahead |
| level 710: 8 pages | 24.2 ms | 16.5 ms |
| level 901: 7 pages | 24.1 ms | 8.2 ms |
| level 1520, the cut into Desert Town: 6 pages | 44.9 ms | 42.4 ms |
| level 2670, the Level 1 card: 5 pages | 36.5 ms | 35.4 ms |

- **What is left at 1520 and 2670.** Each first draws from groups no earlier frame drew from: at 1520, Desert Town's intro cutscene and level sets; at 2670, the controls tutorial's. So there is nothing to trigger a read before that frame. Each also loads a 4096×256 page (2 MiB, about 24 ms of reading and hashing on Vita3K) on the main thread. The worker takes the group's other pages in parallel: at 1520, 2 of the 6 were prepared while the main thread read the rest. Reading these ahead needs a trigger before the scene's first draw, such as the port's scene keys (docs/atlas-repack.md, "What's left").
- **A spike that isn't loading.** Frame 3236 (on) and 3267 (off): one 128 KiB page took 33 ms whether it was prepared or not. CDRAM in use went past 32 MiB there, so GXM's heap mapped a new 16 MiB block for it. That is device memory growing, not the read; it happens once per block.
- **After Radical's review fixes** (radical#30: the loader's heap counted until upload, a buffer pool, the headroom counting a page once, groups retrying, cancelled reads claimed back, its thread native at the game thread's priority): title 7 / 86 loads (main thread / prepared ahead), worst frame with loads 18.4 ms; level 1 38 / 145, worst 39.0 ms; 8 MiB 447 / 16. Memory peaks as above. The title shots and the level shots up to 2800 are byte-identical to the runs before the fixes. Runs `work/vita/emu/20261130-133106-i44`, `-133341-i44` and `-133655-i44`.
- **Under 8 MiB**, budget pressure cancelled loading ahead 26 times, and almost every load was read on the main thread, as before. As designed: under pressure, a guess would only push out what the scene draws. 15 loads were hits.
- **Wasted reads.** Title 0, level 1 226 pages (38 MiB), all on the worker. These are pages of groups the run drew from that it never drew, mostly the big level groups, which T2D's static scene data overstates (docs/atlas-repack.md: Desert Town 282 pages static, 160 drawn).
- **Memory.** Loading ahead holds up to 32 MiB of the C heap. Its peak was 30.2 MiB in the title run and 32.0 MiB in level 1. The C heap's peak use went from 113.7 to 143.6 MiB (title) and from 115.2 to 147.0 MiB (level 1, 161.5 MiB taken of the 192 MiB heap). Pages resident, CDRAM and the GC heap are unchanged: 16.6 / 31.1 MiB of pages, 20.3 / 34.8 MiB of CDRAM, 28.7 MiB of GC heap.
- **A smaller cap.** Level 1 with `RADICAL_TEXTURE_PRELOAD=16` (`20261130-115138-i44`): 88 hits instead of 146, 377 pages wasted (newer groups replaced older ones before their draws), 710 and 901 back at 30 and 31 ms, C heap 130.9 MiB used. So 32 MiB is the default. A level that needs more of the heap can lower it.
- **Textures are unchanged.**
  - Title: on, off and the run before loading ahead (`20261130-094203-i44`) give byte-identical shots at 1200 and 2399.
  - Level 1: on and off are byte-identical at 1050, 2600 and 2800, and so is the 8 MiB pair. At 3350 and 3850 they differ by the game's state: a bullet sprite in flight in one of them. Every pair of level runs, off against the older run too, diverges in `DrawMesh` counts from frames 1665 to 1668.

On PC (hidden, silent, `RADICAL_FIXED_DT=1`), with loading ahead on and RGBA8 pages, the 14 title and Options shots and the 12 Desert Town shots are byte-identical to substitution off.


### LZ4 pages (2026-11-30)

The pack's pages are now LZ4 blocks (docs/atlas-repack.md, "On disk": 26.2 MiB of files for 624.4 MiB of texels). Radical checks each file's SHA-256 on the compressed bytes and decodes it into the page's texels, on the loader thread for pages read ahead and on the main thread for the rest (Radical's `docs/texture-pack.md`, "Compressed pages"). `scripts/vita/stage_data.py` sends 26 MiB instead of 625. These runs didn't publish to the shared folder, because a VPK built from a Radical before format 5 refuses the manifest; since the review fixes, format 5 goes to a folder of its own (below).

**The runs.** Four, on Vita3K on the Vita host, instance 44, under its lock and the title's, one at a time. The VPK was built from Radical `render/texture-pack-lz4` and this branch, with loading ahead on (the default, 32 MiB). Each pack sat in a folder of its own on the Vita host, `ux0:radical-data/t2d/lz4-measure/<codec>`, given to the host with `RADICAL_TEXTURE_PACK` and its manifest's SHA-256, so the published pack other sessions run with wasn't touched. Both packs are format 5 with the same pages: LZ4 (manifest `4d6cfef5...`) and `--codec none` (manifest `07a2e416...`, whose pages are byte-identical to the format 4 version `texture-pack.v-0e9807d93fac24b5`). `RADICAL_TEXTURE_PACK_TRACE=1` logged every load's read, SHA-256 and decode time. Every run passed `vita_emu.sh`: exit 0 after every frame, 0 sources decoded, 0 unusable pages, 0 loads over budget.

| Run (`work/vita/emu/`) | | Main-thread loads: time (read / SHA-256 / decode) | Worst main-thread load in a frame | Worst frame with loads | p99 of frames with loads | Worker: pages, time (read / SHA-256 / decode) |
|---|---|---|---|---|---|---|
| title, 2,400 frames | none `20261130-144828-i44` | 6: 19.2 ms (1.2 / 16.4 / 0.0) | 10.4 ms | 18.7 ms (393) | 18.7 | 190, 491 ms (97 / 394 / 0.1) |
| | LZ4 `20261130-144604-i44` | 5: 3.3 ms (0.8 / 0.6 / 0.7) | 1.2 ms | 18.0 ms (1091, 26 hits, 2.5 ms of uploads) | 18.0 | 190, 68 ms (16 / 30 / 23) |
| level 1, 4,000 frames, `t2d-vita-level1.txt` | none `20261130-145412-i44` | 36: 138 ms (15 / 117 / 0.0) | 34.2 ms | 40.5 ms (2670) | 37.7 | 447, 1,323 ms (229 / 1,094 / 0.4) |
| | LZ4 `20261130-145100-i44` | 34: 32 ms (4.7 / 7.2 / 6.6) | 9.7 ms | 16.7 ms | 16.7 | 446, 160 ms (31 / 73 / 56) |

(frames.tsv's figures, from frame 10. The worker's pages include those prepared and never drawn.) Per page, from the trace:

| | Main thread, mean / max ms: read, SHA-256, decode | Worker, mean / max ms: read, SHA-256, decode |
|---|---|---|
| level 1, none | 0.43 / 3.5, 3.21 / 23.3, 0 | 0.25 / 2.0, 1.71 / 5.9, 0 |
| level 1, LZ4 | 0.15 / 0.3, 0.21 / 2.0, 0.22 / 1.4 | 0.07 / 1.9, 0.14 / 1.9, 0.10 / 0.9 |

The frames loading ahead couldn't help, because they first draw from groups nothing drew from before (above):

| Frame | none | LZ4 |
|---|---|---|
| level 1520, the cut into Desert Town: 6 pages, 4 read on the main thread | 37.6 ms (34.4 of loading, 31.6 of it SHA-256) | 16.6 ms (5.2 of loading) |
| level 2670, the Level 1 card: 5 pages, 4 on the main thread | 40.5 ms (35.4 of loading) | 14.5 ms (2.8) |
| level 2425: 7 pages, 6 on the main thread | 23.4 ms (18.9) | 15.5 ms (3.9) |
| title 393: 3 pages | 18.7 ms (10.4) | 12.2 ms (1.4) |

- **Where the time went.** With uncompressed pages, 85% of the main thread's loading and 83% of the worker's was SHA-256. With LZ4 the hash covers 1/24 of the bytes, and the decode costs about what the hash then does. The whole run's frame work p99 went from 16.92 to 16.76 ms (level) and from 17.05 to 16.92 ms (title). In the level's LZ4 run no frame that loaded pages went over 17 ms (uncompressed: 393, 1520, 2425, 2670 and 3355 did); in the title's, only 1091, where 26 prepared pages were uploaded in 2.5 ms. The slowest frames of all four runs load nothing: start-up (49 to 60, 392) and, in the level, 2939.
- **Memory.** The same in both: C heap 144.1 MiB taken (title) and 159.8 / 159.9 MiB (level), GC heap 28.7 MiB, CDRAM 20.3 and 35.0 / 35.1 MiB, pages resident 16.6 and 31.2 / 31.4 MiB, the loader's heap at most 30.2 and 31.9 / 32.0 MiB of its 32 MiB cap. The loader now counts a page's compressed bytes beside its texels until they are decoded; at T2D's ratio that is about 4% more per page in flight.
- **Textures are unchanged.** Title: the shots at 1200 and 2399 are byte-identical between the two packs. Level 1: byte-identical at 1050, 2600 and 2800. At 3350 and 3850 they differ, by the game's state as before: `DrawMesh` counts diverge from frame 1667, as in every pair of level runs on Vita3K. On PC (hidden, silent, `RADICAL_FIXED_DT=1`, the recovered build) every shot of the title run (300, 800, 1200, 2399) and of `t2d-level1-pause.txt` (1050 to 3050) is byte-identical between the two packs, and Radical's full draw check is identical for both (docs/atlas-repack.md).
- **Vita3K, not a console.** Vita3K runs the game's ARM code translated on the Vita host's x86 CPU, which is much faster than the Vita's Cortex-A9 at SHA-256 and LZ4 alike. The ratio between the two packs should carry over; the milliseconds won't. Numbers from the console will come with its T2D run.

**After the review fixes** (t2d-radical#9, xob0t/radical#33). The pack is published to `ux0:radical-data/t2d/texture-pack-f5` ("One folder per manifest format", above): version `texture-pack-f5.v-6887a81141c05311`, manifest `4d6cfef5...`, the same manifest as the LZ4 runs above. The stager checked it first: format 5 for an `-f5` folder, Radical's manifest checks, and every page read once, hashed and decoded to its size. `texture-pack` still holds the format 4 version `texture-pack.v-0e9807d93fac24b5`, untouched. The pack was rebuilt with the pinned `lz4` 4.4.5, and the manifest came out byte-identical. The VPK was built from Radical `render/texture-pack-lz4` with its review fixes, which put the main thread's page reads under the loader's cap (Radical's `docs/texture-pack.md`, "One budget for both threads' reads"). `build.py --run` held the folder the VPK names. Both runs passed `vita_emu.sh`.

| Run (`work/vita/emu/`) | Main-thread loads (time) | Worst main-thread load in a frame | Worst / p99 frame with loads | Worker | Peaks: C heap taken / CDRAM / loader |
|---|---|---|---|---|---|
| title, before `20261130-144604-i44` | 6 (7 ms) | 8.9 ms | 18.0 / 16.8 ms | 68 ms | 142.3 / 20.3 / 30.3 MiB |
| title, after `20261130-155215-i44` | 6 (7 ms) | 8.3 ms | 17.5 / 16.6 ms | 60 ms | 142.3 / 20.3 / 30.3 MiB |
| level 1, before `20261130-145100-i44` | 35 (36 ms) | 9.7 ms | 16.7 / 16.7 ms | 160 ms | 159.8 / 35.0 / 32.0 MiB |
| level 1, after `20261130-155443-i44` | 34 (28 ms) | 9.1 ms | 16.6 / 16.6 ms | 170 ms | 159.7 / 34.8 / 32.0 MiB |

(The `run` and `loading ahead` lines, and frames.tsv from frame 10.) 148 of the level's loads were prepared ahead, both times. In the level, 6 of the 34 main-thread reads had to make room under the cap, dropping 12 prepared pages. No read in progress was waited for, and together the loader and the main thread held at most 32.0 MiB. Before, nothing bounded the two together: the run line's main-thread buffers (at most 2.1 MiB for a page here) came on top of the loader's 32 MiB. The shots match the runs before at title 1200 and 2399 and at level 1050, 2600, 2800 and 3850. Level 3350 differs by the game's state, as in every pair of level runs.

**Still open:** loading pages ahead of a scene's first draw (above); the console's figures are below ("On a PS Vita console"); the other 18 levels' working sets on the Vita. By `docs/atlas-repack.md`'s static figures they need 41 to 112 MiB of pages as RGBA 4444; those over the 80 MiB budget would evict. A run draws less than the static figure: level 1 took 31 MiB here, against 47 MiB static.

## On a PS Vita console (2026-11-30)

A PS Vita console, under its lock (a vita-port-kit port's `lock.py run vita-device`, taken per step). Every game run passed: `RESULT exit 0` after every frame, the run's own log, 0 managed exceptions, 0 sources decoded, 0 unusable pages, 0 loads over budget, 0 evictions. The tools are Radical's `tools/vita-console` (xob0t/radical, branch `vita/console-tools`): `run.py` runs a VPK and fetches what it wrote, and `device.py` and its console agent check free space and hash files on the console.

### Staging on the console

`scripts/vita/stage_data.py --console <host>` makes the same checks as for the Vita host (Radical's build identity check, the destinations, the texture pack's manifest, report and pages), then stages each part (the data, the schemas, the pack) inside the console's own lock, one at a time. The run inside the lock gets every path option resolved, so it doesn't depend on the directory `lock.py` starts it in. A console has no links, so publishing renames folders.
- **Dry runs.** `--dry-run` is local: the checks and what would go where, with no lock and no connection. `--dry-run --probe` also reads, inside the lock, what is staged and how much of `ux0:` is free. The console agent answers the free space, and is installed and launched for it if needed. Nothing is written.
- **Free space.** vitacompanion's FTP server can't report it (`AVBL` and `SITE` aren't implemented), and a safe app can't call `sceIoDevctl(0x3001)` on `ux0:`. The console agent (a small safe app of Radical's) asks `sceAppMgrGetDevInfo` instead. Before each part is uploaded, its bytes, a 128 KiB cluster per file and 256 MiB spare must fit, or nothing is sent. The console had 2,898 MiB free of 59.6 GiB before the first staging.
- **Verified on the console, every file whole.** The copy goes to `<dest>.v-<digest>.tmp-console`. The agent then hashes every file in it with SHA-256 on the console, and each name, size and digest must be the manifest's, with no other file there. Files that differ are sent again once, and the folder is hashed again. It hashes at 4.8 MiB/s, about half the time the upload takes, so no sampling was needed.
- **Publish** (Radical's `device.publish`). No app may run. Run markers that console runs left are settled first: every app is quit and that confirmed, or nothing is published. Then `perf` must show no app, and every app is quit anyway: a paused or starting app shows as none. The intent is journalled on the console. Then the folder in place is renamed to `<dest>.v-<its digest>`, and the verified copy takes the destination's name. A rename whose FTP reply is lost is checked over a new connection, and the publish finished or the old folder put back. A staging cut off between the renames leaves its intent, and the next staging or console run settles it before anything else (`device.reconcile`). Console runs take the same lock, so none can read during the renames.
- **Versions kept.** After a publish, all but the newest `--keep` versions go, but only versions this stager wrote and verified (its `.radical-stager` marker, and a version record of that digest), and its own interrupted uploads. Anything else is kept and named, such as the versions staged on 2026-11-30 before the marker existed: remove those by hand if the room is needed. An interrupted upload resumes in its `.tmp-console` folder.
- **The data is 551 MiB, not 2.3 GB**: 12 files once `il2cpp_data` and `Plugins` are left out (the Vita host's folder held several versions). With the schemas and the pack it is about 1.2 GiB.

| Part | Files | Size | Upload | Hashed on the console | Result |
|---|---|---|---|---|---|
| `t2d/Data` (version `8fa4960fc1783969`) | 12 | 550.9 MiB | 2.1 MiB/s | 115.8 s | 0 differ, published |
| `typetrees` | 2 | 1.1 MiB | | 0.3 s | 0 differ, published |
| `t2d/texture-pack`, format 3 (`a75a57ed53ad8970`) | 1,759 | 624.8 MiB | 0.65-0.85 MiB/s (small files) | 257.4 s | 0 differ, published |
| `t2d/texture-pack`, format 4 (`0e9807d93fac24b5`, 209 groups) | 1,759 | 624.8 MiB | 0.8 MiB/s | 261.9 s | 0 differ, published over format 3, which was then removed (`--keep 1`); the data and schemas were already there and not sent |

Those packs are formats 3 and 4, staged to `t2d/texture-pack` before "One folder per manifest format" (above). The LZ4 packs went to folders of their own on 2026-11-30, through the same checks and `device.publish` ("LZ4 pages and start-up on the console", below):

| Part | Files | Size | Upload | Hashed on the console | Result |
|---|---|---|---|---|---|
| `t2d/texture-pack-f5`, format 5 (`6887a81141c05311`, manifest `4d6cfef5...`) | 1,759 | 26.6 MiB | 0.04 MiB/s (small files) | 157.0 s | 0 differ, published |
| `t2d/texture-pack-f6`, format 6 (`b8cd2050de6808e0`, manifest `71e6be7d...`) | 1,759 | 26.6 MiB | 0.04 MiB/s | 164.6 s | 0 differ, published (the first try stopped at `p258.bin` when the console's FTP stopped answering; the second resumed the upload) |

The pages of the two are byte-identical; only the manifest differs. `t2d/texture-pack` kept format 4 for the VPKs built before, until it and `t2d/texture-pack-f5` were deleted (below). Format 7 has its pages in one file:

| Part | Files | Size | Upload | Hashed on the console | Result |
|---|---|---|---|---|---|
| `t2d/texture-pack-f7`, format 7 (`12e1a3b7a6a60ec9`, manifest `3dfdeb3e...`) | 2 | 26.6 MiB | 1.82 MiB/s, about 15 s | 5.5 s | 0 differ, published |

### What ran

- **Builds.**
  - "#31": T2D's VPK and the format 3 pack from main at Radical #31 / this repo's #8.
  - "main": from main after Radical #30 / this repo's #7 (loading ahead, format 4 pack).
  - "clocks": main plus Radical `vita/console-run-fixes`, where the host sets the clocks and times GC (below).
- **Runs** (`work/vita/console/{b31,main,fixes}/<run>/`): the title run (2,400 frames, `RADICAL_FIXED_DT=1`, shots at 1200 and 2399) and the level 1 run (4,000 frames, `scripts/input/t2d-vita-level1.txt`, the same route as on Vita3K: the menus, No Problemo, the opening skipped, Desert Town played, paused).
- **The engine probes** (`radical_vita.vpk` from `vita/console-tools`): every check passed but the texture pack's draw check (below).

| Step | #31 | main | clocks |
|---|---|---|---|
| Engine probes, first launch, with T2D's data and pack | 145 passed, 17 failed: the pack check only | | |
| Engine probes, cached shaders, no pack check | PASS | | |
| T2D title, 2,400 frames | PASS `b31/20261130-161215-console` | PASS `main/20261130-164517-console`; read-ahead off `-164933-` | PASS `fixes/20261130-165353-console` |
| T2D level 1, 4,000 frames, pad script | PASS `b31/20261130-161454-console` | PASS `main/20261130-164715-console`; read-ahead off `-165118-` | PASS `fixes/20261130-165544-console`; read-ahead off `-165750-` |

Screenshots: the title `fixes/20261130-165353-console/shot-2399-backbuffer.png`, the attract sequence `shot-1200`, Desert Town `fixes/20261130-165544-console/shot-3350-backbuffer.png`, paused `shot-3850`. Textured, and they look like Vita3K's.

### Figures, against Vita3K

The console is slower than Vita3K on the Vita host at nearly everything but GPU work. With `RADICAL_FIXED_DT=1` nothing sleeps, so a frame's work includes the wait for vsync: 16.6 ms is 60 fps.

**Clocks.** An app starts at the system's defaults. vitacompanion's `perf` showed CPU 333 MHz and GPU 111 MHz through the #31 and main runs. Radical's `vita/console-run-fixes` sets CPU 444, GPU 222 and crossbar 166 MHz (the bus reads 222 MHz and is left alone), and `perf` read them back during those runs. Since the review, the host logs each setter's result and readback and applies them again on a resume.

| | Vita3K (after the review fixes) | console #31 (333 MHz) | console main (333 MHz) | console clocks (444 MHz) |
|---|---|---|---|---|
| Start-up: frame 0 ends | 6.4 s | 26.4 s (title), 24.0 s (level) | 25.8 / 23.0 s | 21.6 / 19.2 s |
| `il2cpp_init` / asset database | 131 / 114 ms | 1,179 / 289 ms | 1,185 / 317 ms | 1,077 / 255 ms |
| Frames 49-58 (one atlas `LoadImage` a frame) | slow frames put down to GC | 1.1-2.7 s each, 10.9 s in all | the same | 0.3-2.4 s each, 9.7 s in all |
| Title menu, frames 1800-2399: work p50 / p99 / max | 16.50 / 16.64 / 17.1 | 16.54 / 16.67 / 115.1 | 16.52 / 16.75 / 104.8 | 16.54 / 16.81 / 92.3 |
| Attract, 900-1499 (350 DrawMesh): p50 / p99 | 16.59 / 17.31 | 26.00 / 96.5 | 25.51 / 63.8 | 18.57 / 52.1 |
| Level 1, playing, 3000-3699: p50 / p99 / max | 16.48 / 16.64 / 16.9 | 16.52 / 140.2 / 169.7 | 16.50 / 63.0 / 440.3 | 16.53 / 41.6 / 479.4 |
| Level 1, playing, read-ahead off | | | 16.50 / 159.8 / 194.8 | 16.54 / 36.4 / 62.5 |
| Level 1, paused, 3700-3999: p99 | | 25.3 | 32.3 | 23.2 |
| Worst frames (title) | | 50: 2,725 ms, 51: 2,290, 52: 2,011, 49: 1,402, 53: 1,106, 1091: 879 | 50: 2,984, 51: 2,425, 52: 2,135 | 50: 2,368, 51: 1,937, 52: 1,698, 49: 1,094 |
| Worst frames (level, past start-up) | | 1520: 1,333 ms, 2670: 664 | 1520: 776, 2670: 704, 3355: 440 | 1520: 958, 2670: 528, 3355: 479 |

- **Start-up is 3-4x Vita3K's.** About 18 s pass between the engine's init and frame 0, in `UnityMain.Start` (`Main.main`: the game's own set-up, 930 sound clips and some 154,000 meshes). Then frames 49-58 each make one atlas a stand-in, and each frame's time follows its PNG's size: source 10's 10.8 MB took 2.36 s, source 0's 1.5 MB 0.32 s. That is about 0.2 s/MB, and the C heap grows 55 MB over those ten frames. Radical identifies a source by the SHA-256 of the bytes the game passes to `LoadImage` (47 MB over the twelve), at about 5 MB/s on this CPU, so roughly half of those 9.7 s is hashing and the rest is the game's set-up. Diagnosis only. Matching by size and checking the hash off the main thread, or a faster check, is a Radical design question.
- **Higher clocks help the CPU-bound parts.** At 444 MHz the attract sequence's p50 went from 25.5 to 18.6 ms. It still misses vsync in most of those frames: 409 of 600 over 17 ms against none on Vita3K. Start-up went down by 4-5 s.
- **The title menu and playing frames make 60 fps** at both clocks (p50 16.5 ms), except for frames that read pages (below).

**Memory** (peaks, `frames.tsv` and the log):

| | Vita3K | console, read-ahead off (#31; main off) | console, read-ahead on (main; clocks) |
|---|---|---|---|
| C heap (newlib, 192 MiB) | 114.9 / 116.2 MiB taken | title 114.1, level 115.7 MiB taken (113.0 / 115.0 used) | title 141.6 / 141.2, level 154.3 / 155.9 MiB taken (147.3 used) |
| GC heap | 28.7 MiB | 28.7 MiB | 28.7 MiB |
| GXM CDRAM | 20.3 / 35.0 MiB | 20.3 / 35.0 MiB | 20.3 / 34.8 MiB |
| GXM LPDDR | 14.0 MiB | 14.0 MiB | 14.0 MiB |
| Kernel free, lowest | user 120.3, CDRAM 58 MiB | user 78-79 MiB, CDRAM 58 (title) / 42 MiB (level) | the same |
| The pack's auto budget | 80 MiB | **64 MiB** | 64 MiB |

The console gives the app 16 MiB less CDRAM than Vita3K: 74 MiB free from the kernel plus a 16 MiB heap block once GXM is up, against 90 plus 16. So the auto budget is 64 MiB, and level 1's 31 MiB of pages fit with room to spare.

**GC pauses** (the clocks build times every collection from Boehm's events; non-incremental, so the world is stopped for all of it): 11 collections in the title run and 12 in level 1, each p50 82.7 ms, max 92.3 ms. Six to eight fall in frames 0 and 49-57, during start-up, and one in level 1 at frame 2681. That fits gate 1's figure of 12.9 ms per MB live at about 6-7 MB live. The GC isn't what makes frames 49-58 slow: at most 120 ms of each is collecting. In the #31 and main runs the slow-frame lines show 4-5 collections in the same frames. Their time isn't recorded there. Since Radical's `vita/gc-incremental` the VPK builds the incremental GC ("The GC on the console", below).

**Shader compile, first launch against cached** (the game's 3 shaders plus BlitCopy, 8 programs):

| | compiled (first launch) | from the cache |
|---|---|---|
| Engine probes (333 MHz) | 7 programs in 1,862 ms (the probe's own cache check had cached one); 2,057 ms with materials | 2-4 ms a program; 282 ms with materials |
| T2D (#31 / main, 333 MHz) | 7 programs in 1,898 / 1,837 ms | 8 in 23-25 ms |
| T2D (clocks, 444 MHz) | 7 programs in 1,363 ms | 8 in 18-19 ms |

On Vita3K the first launch's compiles took about 1 s. CRTShader's fragment program is most of the cost: 832-941 ms at 333 MHz.

**Page loads** (the texture pack; all pages from `ux0:`). On the console a page's read and SHA-256 take 25 to 60 times as long as on Vita3K:

| Run | Loads | Main-thread load time (of it SHA-256) | Worst load frame | Vita3K |
|---|---|---|---|---|
| title #31 (off) | 93 | 4,160 ms (2,213) | 1091: 26 pages, 833 ms | 93 loads, 237 ms |
| title main, read-ahead on | 7 main / 86 ahead | 864 ms (265) | 393: 320 ms | 7 / 86, 44 ms |
| title main, off | 93 | 4,221 ms (2,201) | 1091: 869 ms | |
| title clocks, on | 7 / 86 | 686 ms (197) | 248 ms | |
| level #31 (off) | 183 | 11,471 ms (4,195) | 1520: 1,328 ms | 183 loads, 463 ms |
| level main, on | 36 main / 146 ahead | 4,309 ms (1,381) | 1520: 766 ms | 36 / 146, 197 ms |
| level main, off | 184 | 10,600 ms (4,156) | 1520: 925 ms | 484 ms |
| level clocks, on | 34 / 148 | 3,613 ms (1,029) | 1520: 950 ms | |
| level clocks, off | 183 | 6,353 ms (3,116) | 1520: 677 ms | |

- **Read-ahead works on the console.** The loader thread ran with no failure: the audio output, the streamer and the loader are native threads since radical#30. It cut main-thread load time 3-5x and took the loading in the attract sequence's frame 1091 from 869 ms to under 20 ms (title: 40 of 40 loads in 900-1499 prepared ahead; that window's worst frame went from 916 to 97 ms). While playing at 333 MHz it took p99 from 160 to 63 ms.
- **It also made two frames worse.** At 1520, the cut into Desert Town, the worker read the group's other pages while the main thread read the ones it needed. On the console both read the same card, and the frame took 950 ms against 677 with read-ahead off (clocks build). On Vita3K the reads don't compete. At 3355, just after the playing section's start, one page was read on the main thread in 475 ms (440 at 333 MHz). With read-ahead off no playing frame loaded for more than 55 ms, so with it on a page of a group the worker had started went to the main thread. Not diagnosed further.
- **Its cost** is the C heap: up to 32 MiB of prepared pages, peak 155.9 of the 192 MiB taken.
- **With read-ahead off at 444 MHz**, playing frames that load a page take about 25 ms (p99 36 ms, worst 62 ms).

### The GC on the console (2026-11-30)

Until Radical's `vita/gc-incremental`, T2D's Vita build compiled IL2CPP's write barriers out, and Boehm stopped the world for each collection's whole mark. T2D's PC build has always used the incremental GC (3 ms). These runs compare the two on the console at 444 MHz:
- **Builds.** One Radical tree (`vita/gc-incremental`, on main with LZ4 pages) and one package from this branch. The two VPKs differ only in `-- --vita-gc-time-slice-ms 0` (the GC stops the world) and `3` (incremental).
- **Pack.** Both read the format 5 pack, version `4d6cfef500e7f17c`, pinned by its SHA-256.
- **Runs.** The title run (2,400 frames) once each, and the level 1 run (4,000 frames, `scripts/input/t2d-vita-level1.txt`) twice each, interleaved. Each run took the console's lock alone.
- **Results.** Every run passed, in `work/vita/console/`:
  - stopping the world: title `20261130-191247-console`, level `-191723-` and `-200148-`;
  - incremental: title `-193832-`, level `-194035-` and `-200622-`.

| | stops the world | incremental, 3 ms |
|---|---|---|
| collections, title / level 1 | 11 / 12 | 20 / 22 |
| level 1: world stops, p50 / p90 / max | 78.9 / 79.2 / 84.8 and 86.4 ms | 3.3 / 19.3 / 19.7 and 20.1 ms |
| level 1: the world stopped in all | 669 and 672 ms | 323 and 324 ms |
| collections after start-up (frames 100-3999) | 1, frame 2681, a 99.5 ms frame | 2, frames 2294 and 3811 or 3813, 35.5-37.0 ms frames |
| title, frames 1800-2399: work p50 / p99 | 16.53 / 16.66 | 16.52 / 16.59 |
| start-up: frame 100 ends after | 34.6 (title); 35.7 and 34.5 s (level) | 34.3 (title); 36.2 and 36.5 s (level) |
| GC heap; C heap peak taken (level) | 28.7 MiB; 158.1 and 153.9 MiB | 28.7 MiB; 160.9 and 158.1 MiB |

- **What T2D allocates** (`gc_alloc_kib`): 64-67 MiB in a run, nearly all in start-up. Frame 0 allocates 15.5 MiB, and frames 49-57 allocate 2.4-10.6 MiB each: the atlases' PNG bytes, each of which set off a collection. After frame 100 it allocates 0.6 KiB a frame on the title and about 1 KiB a frame while playing. So the GC that stops the world collects about every 2,600 frames of play (45 s), each time stopping for about 85 ms. The incremental GC collects about every 1,500 frames, each costing one frame of about 36 ms: a 3 ms start, steps in the frame slices, and a finishing stop of 19-20 ms.
- **Frames that read texture pages** vary between runs as much as between the modes. Level 1's playing frames (3000-3699) had p99 25.9 and 92.6 ms with the GC that stops the world, and 111.1 and 20.1 ms with the incremental GC; the slow ones read pages for 130-270 ms. So the comparison is by the GC's own columns.
- **Start-up** is within the runs' spread. The write barriers cost at most about 1 s of the 35 s.
- **Vita3K**, the same level 1 run (instance 44): the stops are 23.5 ms p50, 28.1 ms max with the GC that stops the world, against 3.1 ms p50, 7.5 ms max incremental. Playing p99 was 16.57 and 16.58 ms.
- **What is left** is the finishing stop, 19-20 ms. Radical's `docs/vita-game.md` ("The GC") has a guess, not measured: the strong GC handles for T2D's ~155,000 Mesh wrappers, which every stop scans as roots.

### LZ4 pages and start-up on the console (2026-11-30)

The format 5 (LZ4) pack measured on the console, then Radical's `render/fast-source-id` (xob0t/radical#37) with this branch's format 6 pack. Every run was at 444 MHz (the host's clocks), with the shader cache kept (`--keep-cache`), `RADICAL_FIXED_DT=1`, the title and level 1 runs as above, and each step inside the console's lock. Every run passed: `RESULT exit 0` after every frame, 0 sources decoded, 0 unusable pages, 0 loads over budget, 0 evictions.

- **Builds.** "main": Radical main (`20012b1`, LZ4 pages and the clocks) and this repo's main, format 5 pack in `texture-pack-f5`. "branch": Radical `render/fast-source-id` and this branch, format 6 pack in `texture-pack-f6`: sources identified by XXH3-128, the source's TextAsset found by `TextAsset.bytes`' hint, and streaming audio clips' bank headers read at their first use (Radical's `docs/vita-game.md`, "Start-up on a console").
- **Runs** (`work/vita/console/<run>/`, main's in the base worktree's `work/`): session 1 (19:10-19:17) main title `20261130-191041-console`, level `-191445-`; session 2 (20:12) the branch's first build with the format 5 pack (`RADICAL_TEXTURE_PACK` given), title `-201213-`, which logs SHA-256 per source; session 3 (20:44-20:56) main title `-204411-` and level `-204601-` as the control, then the branch title `-204828-` and level `-205010-`, and with `RADICAL_PROFILE=1` title `-205236-` and level `-205422-`.

**Start-up.** Frame 0 is the game's `Main.main` (in `UnityMain.Start`); frames 49 to 60 are the twelve atlases' `LoadImage`s, one a frame.

| | format 4 (clocks build, above) | main, format 5 (session 1 / session 3) | branch, format 6 (session 3) |
|---|---|---|---|
| Frame 0 ends (title / level) | 21.6 / 19.2 s | 19.9 / 21.7 s; 18.8 / 19.2 s | **15.2 / 18.0 s** |
| Frame 100 ends (title / level) | 34.2 / 32.0 s | 32.4 / 34.4 s; 31.7 / 32.0 s | **22.7 / 25.4 s** |
| Frame 0's own work (title) | 17.3 s | 16.5 s; 15.2 s | **11.6 s** |
| Frames 49-60 (title / level) | 9.7 s | 11.0 / 11.1 s; 11.2 / 11.2 s | **5.8 / 5.8 s** |
| Identifying the 12 sources | SHA-256, about 5 s | SHA-256, about 5 s | XXH3-128, 0.27 s |

- **No format 5 regression.** Format 4's "19-22 s" (above) is when frame 0 ends; its frame 100 came at 32.0-34.2 s. Main with format 5 reaches frame 100 at 31.7-34.4 s, the same. Frame 100 at 34-37 s in the GC agent's runs (radical#36) is within about 2 s of that.
- **Source identification.** The branch with the format 5 pack logs SHA-256 per source: 113.9 ms for 1.2 MB to 1,073.3 ms for 10.8 MB, 5.0 s for the 47 MB (9.4 MB/s). With format 6, XXH3-128 (NEON) takes 5.2 to 60.4 ms, 0.27 s in all (175 MB/s).
- **Where start-up goes now** (the profile, `-205236-`; Radical's `docs/vita-game.md`, "Profile"). A timed icall costs about 2.9 µs more on the console, and frame 0 makes 1.7 million of them, so the profiled frame 0 is 16.5 s against 11.6 s. Frequent icalls' counters carry most of that.
  - Before frame 0, 3.5 s: `il2cpp_init` 1.05 s, the texture pack's open with GXM's start 0.87 s, managed init and icall binding 0.41 s, the asset database and type trees 0.25 s, the clocks, logs and engine init the rest.
  - Frame 0, 11.6 s, the game's `Main.main`:
    - 930 `Resources.Load` of AudioClips, 1.8 s: 1.9 ms per clip object read from the data. Their FSB5 bank headers (a 4 KiB read each, 5.7 ms on the card) wait for each clip's first play now; that was another 5.3 s before frame 0 (the branch's first build: frame 0 at 19.1 s).
    - 153,710 meshes made with six Mesh icalls each (`Internal_Create`, two `SetArrayForChannel`, `SetIndices`, `RecalculateNormals`, `MarkDynamic`, and five `canAccess`): 5.9 s profiled, about 1 s of it without the profile's cost.
    - Shaders from the cache 0.21 s (first launch: 1.4 s, above).
    - The rest is the game's own code and the collector (4 collections, 118 ms in all).
  - Frames 49-60, 5.8 s: the 14 TextAssets read from the card, 4.76 s (47 MB of PNGs at about 10 MB/s); `TextAsset.bytes`' copies into managed arrays, 0.86 s (about 55 MB/s on this heap); XXH3-128 0.27 s; finding each source's TextAsset 2.4 ms (comparing the bytes took 0.76 s); 6 collections, about 0.5 s.
- **What is left** (not done here):
  - Reading the atlases' 47 MB at all. A stand-in never decodes them, but the game reads `TextAsset.bytes` and hands them to `LoadImage`: 5.6 s of reads and copies.
  - The meshes: 1.7 million icalls in `Main.main`.
  - AudioClip object reads, 1.8 s for 930.
  - `il2cpp_init`, 1.05 s.
  - Page file opens (below).

**Frames after start-up** (frames.tsv from frame 100; work p50 / p99 / max ms; with `RADICAL_FIXED_DT=1` a frame's work includes the vsync wait):

| | format 4 (clocks) | main f5, session 1 | main f5, session 3 | branch f6, session 3 |
|---|---|---|---|---|
| Title menu, 1800-2399 | 16.54 / 16.81 / 92.3 | 16.53 / 16.68 / 85.0 | 16.54 / 16.60 / 101.5 | 16.53 / 16.60 / 110.7 |
| Attract, 900-1499 | 18.57 / 52.1 / | 18.80 / 51.40 / 74.2 | 18.59 / 50.95 / 76.2 | 18.89 / 54.92 / 75.4 |
| Level 1 playing, 3000-3699 | 16.53 / 41.6 / 479.4 | 16.50 / 116.21 / 276.2 | 16.52 / 106.38 / 277.3 | 16.51 / 144.22 / 330.4 |
| Level 1 paused, 3700-3999 | p99 23.2 | 16.51 / 23.92 / 65.6 | 16.51 / 23.75 / 64.5 | 16.51 / 50.45 / 76.4 |
| Worst frames, title | 1091: 879 (and start-up) | 393: 166, 392: 158 | 393: 821, 392: 711, 1567: 281 | 392: 708, 393: 631, 1567: 266 |
| Worst frames, level | 1520: 958, 2670: 528, 3355: 479 | 1520: 733, 2670: 556, 2939: 443 | 2425: 1,236, 1520: 1,114, 2670: 536 | 1520: 1,145, 2425: 1,110, 2670: 567 |

**Page loading** (from frame 10):

| | Main-thread loads: time (read / SHA-256 / decode) | Prepared ahead | Worker: time (read) |
|---|---|---|---|
| title, format 4 (clocks) | 7: 686 ms (SHA-256 197) | 86 | |
| title, main f5, session 1 | 8: 203 ms (173 / 8 / 13) | 84 | 2,838 ms (2,349) |
| title, main f5, session 3 | 9: 2,103 ms (2,070 / 10 / 15) | 83 | 17,406 ms (16,918) |
| title, branch f6, session 3 | 10: 1,898 ms (1,862 / 10 / 16) | 82 | 15,894 ms (15,411) |
| level, format 4 (clocks) | 34: 3,613 ms (SHA-256 1,029) | 148 | |
| level, main f5, session 1 | 46: 3,348 ms (3,148 / 60 / 93) | 136 | 23,682 ms (22,461) |
| level, main f5, session 3 | 63: 8,939 ms (8,705 / 74 / 107) | 118 | 31,850 ms (30,661) |
| level, branch f6, session 3 | 58: 8,244 ms (8,018 / 70 / 104) | 124 | 33,467 ms (32,268) |

- **LZ4 took the hashing out; the card's reads are what is left.** With LZ4 the main thread's page loads are 94-98% file reads. SHA-256 is 2% and decoding 3%; with format 4, SHA-256 was 28% of the level's main-thread loading.
- **The reads depend on the console's state.** The same main build read pages 7 times slower in session 3 than in session 1: the worker's reads were 12.6 ms a page in the title at 19:10, and 91 ms at 20:44. Between the two, the format 6 staging ran, and the console's FTP and command server stopped answering for about 20 minutes (from about 19:20 to 19:38; the GC agent saw it too). Session 3's frame times are therefore slower for main and the branch alike. The branch's page loads match main's within the session: their pages are the same bytes, and the branch doesn't change page loading. The title's 392-393 and 1567-1578 and the level's 1520, 2425 and 2670 are reads on the main thread of pages from groups not read ahead, or with the worker's reads competing on the card ("Page loads", above).
- **A file a page.** Staging hashed the 1,761 small files at 89 ms a file on the console (157 s for 26.8 MiB), where a large file hashes at 4.9 MiB/s. Opening a file on `ux0:` costs tens of milliseconds, and each page is a file. Putting the pages in one file, read at offsets, would take most of that out; it needs a manifest format with page offsets and the stager's support. Done since: "One container", below.
- **Card contention.** As before, the worker's reads and the main thread's compete on the card. A frame that loads a page the worker hasn't prepared waits behind its reads: at 1520, the cut into Desert Town, 4 main-thread loads took 958 ms (branch, session 3) and 726 ms (main, session 1).

**Memory** (peaks): the same in all four format 5 and 6 runs, and as before. Title: C heap 143.1-143.7 MiB taken, the GC heap 28.7 MiB, CDRAM 20.3 MiB, pages 16.6 MiB, the loader 29.2-30.2 MiB. Level: C heap 160.6-160.8 MiB taken (147.0-147.4 used), GC heap 28.7, CDRAM 34.8-35.0, pages 31.1-31.2, the loader 32.0 MiB. GC: 11 (title) and 12 (level) collections, 0.62 and 0.71 s, each about 83 ms, in every run.

**On PC** (hidden, silent, `RADICAL_FIXED_DT=1`, the recovered build): Radical's full draw check passes on the format 6 pack (193 passed, 0 failed), each source found by SHA-256 and its XXH3-128 checked against the manifest's. The title (shots at 300, 800, 1200, 2399) and `t2d-level1-pause.txt` (1050 to 3050) are byte-identical with the format 6 pack on the branch, the format 5 pack on the branch, and the format 5 pack on main: 20 of 20 shots. The title's audio to a WAV (1,500 frames, 14 clips played) is byte-identical between main and the branch.

### One container: format 7 on the console (2026-11-30)

Each of the pack's 1,758 pages was a file, and opening one on `ux0:` cost milliseconds to tens of milliseconds ("LZ4 pages and start-up on the console", above). Radical's `render/pack-container` reads manifest format 7: the pages in one container, `pages.bin`, that the host opens once and reads at offsets (Radical's `docs/texture-pack.md`, "One container"). It also stops the loader thread reading while the main thread reads a page ("The device", there). This branch's packer writes format 7, with each group's pages together in the order they are read ahead (`docs/atlas-repack.md`). Its 1,758 pages are byte-identical to the format 6 pack's page files.

- **Build.** One VPK from Radical `render/pack-container` and this branch. It reads both formats, so the A/B is the pack alone: format 6 from `texture-pack-f6` (given with `RADICAL_TEXTURE_PACK` and pinned by its SHA-256), format 7 from `texture-pack-f7`. The worker's yielding is on by default, and `RADICAL_TEXTURE_PACK_YIELD=0` turns it off, which is how main behaves. So "format 6, no yield" is main. Every run had `RADICAL_TEXTURE_PACK_TRACE=1`, `RADICAL_FIXED_DT=1`, the kept shader cache and 444 MHz.
- **Runs** (`work/vita/console/`, one session, 22:49 to 23:15, each run in the console's lock alone, interleaved). Level 1 (4,000 frames, `scripts/input/t2d-vita-level1.txt`): format 6 no yield `20261130-224924-console` and `-230737-`, format 7 `-225358-` and `-230947-`, format 6 with yield `-225824-`, format 7 no yield `-230251-`. Title (2,400 frames): format 6 no yield `-231201-`, format 7 `-231345-`. Every run passed: `RESULT exit 0` after every frame, 0 sources decoded, 0 unusable pages, 0 loads over budget, 0 evictions.
- **The card was fast in this session.** The format 6 runs' p99 was 31.6 to 31.7 ms, against 106 to 144 ms in the slow session 3 above, so the figures compare within the session only.

**Level 1** (work p50 / p99 / max in ms, from frame 100; main-thread page loads from frame 10):

| | format 6, no yield (main) | format 6, yield | format 7, no yield | format 7, yield (this branch) |
|---|---|---|---|---|
| Frames 100-3999 | 16.51 / 31.73 / 1,628.8; 16.51 / 31.64 / 236.6 | 16.51 / 28.98 / 211.6 | 16.51 / 24.72 / 183.7 | 16.51 / 25.91 / 178.3; 16.51 / 23.88 / 199.3 |
| Playing, 3000-3699 | 16.50 / 36.87 / 1,628.8; 16.50 / 35.82 / 58.2 | 16.50 / 29.42 / 52.2 | 16.50 / 28.33 / 45.8 | 16.50 / 33.49 / 82.6; 16.50 / 25.53 / 52.1 |
| Frames over 50 / 100 ms | 19 / 8; 19 / 7 | 15 / 6 | 13 / 4 | 12 / 6; 16 / 6 |
| Main-thread loads: time (open / read / SHA-256 / decode) | 36: 851 ms (91 / 583 / 52 / 85); 37: 789 ms (74 / 538 / 53 / 86) | 38: 712 ms (145 / 392 / 53 / 84) | 35: 384 ms (0 / 214 / 49 / 80) | 35: 377 ms (0 / 210 / 49 / 79); 36: 373 ms (0 / 205 / 49 / 79) |
| A main-thread page read (trace): p50 / p90 / max | 13.4 / 28.9 / 49.6 ms, and its open 1.2 / 6.4 / 16.6 ms; 13.8 / 25.0 / 38.5, open 1.2 / 5.7 / 8.2 | 9.2 / 16.2 / 38.4, open 1.5 / 12.1 / 16.4 | 5.6 / 8.2 / 25.9 | 5.7 / 9.5 / 21.1; 5.2 / 9.7 / 19.3 |
| Prepared ahead; the worker's time (open, read) | 145; 7,535 ms (728, 5,567); 146; 7,884 ms (1,413, 5,228) | 144; 6,842 ms (529, 5,078), held back 382 ms | 147; 2,542 ms (0, 1,263) | 146; 2,499 ms (0, 1,223), held back 142 ms; 146; 2,429 ms (0, 1,153), held back 133 ms |
| Frame 1520 (the cut into Desert Town): its time; its page loads | 209 ms; 4 loads 148 ms. 237; 135 | 205; 5 loads 153 | 170; 4 loads 99 | 172; 4 loads 90 (read 36, SHA-256 16, decode 27). 139; 87 |
| Start-up: frame 0 / frame 100 end | 15.4 / 22.9 s; 15.6 / 23.0 s | 15.6 / 23.3 s | 15.3 / 23.1 s | 15.2 / 22.8 s; 15.3 / 22.8 s |
| C heap peak taken / used | 159.5 / 147.3; 159.9 / 147.3 MiB | 160.0 / 147.3 | 157.8 / 147.3 | 157.8 / 147.3; 156.8 / 147.3 |

Every level run: GC heap 28.7 MiB, CDRAM 34.8-35.1 MiB, pages 31.1-31.4 MiB, the loader at most 31.9-32.0 MiB. Opening the container took 0.9 to 2.9 ms.

**Title** (format 6 no yield / format 7): attract (900-1499) 19.08 / 72.36 / 231.6 against 19.27 / 72.99 / 229.9 ms; menu (1800-2399) p99 16.58 in both; main-thread loads 8 in 163 ms (open 23, read 111) against 6 in 57 ms (read 36); the worker 2,366 ms (open 234, read 1,636) against 838 ms (read 323); start-up 15.4 / 22.9 against 15.8 / 23.4 s; C heap 144.0 MiB taken in both.

What it shows:
- **The page reads.** The main thread's page loading in level 1 went from 789-851 ms to 373-377 ms. Its reads went from 538-583 ms to 205-210 ms, the opens (74-91 ms) went away, and a page read's median went from 13.4-13.8 ms plus its open to 5.2-5.7 ms. The worker's reads went from 5.2-5.6 s plus 0.7-1.4 s of opens to 1.2 s, so it is on the card a third as long. Work p99 after start-up went from 31.6-31.7 to 23.9-25.9 ms. The cut into Desert Town (frame 1520) went from 209-237 to 139-172 ms; its four page loads went from 135-148 to 87-99 ms, of which SHA-256 and LZ4 decoding are 43 ms.
- **The worker's yielding.** With format 6 it cut the main thread's reads from 538-583 to 392 ms. With format 7 it is within the spread: main reads 205-210 ms on and 214 ms off, p99 23.9-25.9 on and 24.7 off. It stays on (Radical's `docs/texture-pack.md`, "The device").
- **The worst frames now aren't page reads.** Frames 392 and 2939 take 153-219 ms in every run, in both formats, and load no page. They are the game's first audio plays: `PlayOneShot('Attract_Sequence')` at 392, with the Vorbis setup rebuilt and its bank header read at first play (Radical's `docs/vita-game.md`, "Start-up on a console"), and the level's first `AudioSource.Play` at 2939. In the title, frame 1091 (230 ms) uploads 26 pages prepared ahead and reads none. One format 6 run had a 1,629 ms frame at 3119. It loaded only one page, prepared ahead, in 0.54 ms, and no other run had it. Its cause isn't known.
- **Start-up and memory** are the same within the runs' spread. The C heap's peak is 1-3 MiB lower with format 7 (no file handle a page).
- **Loading ahead of a scene's first draw** (done since: "Scene cuts", below) would take out at most the cut's 87-99 ms of page loads. At the time of this format 7 measurement, the audio frames cost more, so it wasn't built yet.
- **Deleted for room on the console** (inside its lock, after the installed VPK named `texture-pack-f6`): `ux0:radical-data/t2d/texture-pack` (format 4, 1,761 entries, about 625 MiB) and `ux0:radical-data/t2d/texture-pack-f5` (1,762 entries, 26.6 MiB). ux0: had 1,448 MiB free before and 2,192 MiB after. `t2d/Data`, `texture-pack-f6` and `texture-pack-f7` remain.

**On Vita3K** (the Vita host, instance 44, the same VPK, level 1 with `RADICAL_TEXTURE_PACK_TRACE=1`, `work/vita/emu/20261130-204218-i44`): passed, textured (Desert Town at 3350), 183 loads (37 on the main thread, 37 ms; 146 prepared ahead), playing 16.43 / 16.58 / 17.27 ms, 0 unusable.

**On PC** (hidden, silent, `RADICAL_FIXED_DT=1`, the recovered build, Radical `render/pack-container`): the full draw check passes on the format 7 pack, 193 passed, 0 failed. The title (shots at 300, 800, 1200, 2399) and `t2d-level1-pause.txt` (1050 to 3050), with the format 7 pack and with the format 6 pack, are byte-identical to radical#37's format 6 runs: 20 of 20 shots each.

#### After radical#39's review (2026-12-01)

The review fixes change two things the console sees. The worker's gate now marks each of its device calls in flight, and `begin_main_io` waits for that one call (a worker preempted between the gate and its read could read during the main thread's read before). And `tp_*_read_ms` is now the device's reads alone, the same for page files and the container; a page file's open, size check and close are all in `tp_*_open_ms`. So format 6's open/read split above isn't comparable with the one below, though their sums and the totals are.

- **Build.** One VPK from Radical `render/pack-container` 93488cf (the review fixes, rebased on main 9bfa482 with radical#38's GC keep-alive table) and this branch. Level 1 as above, interleaved in one session (00:00 to 00:09), each run in the console's lock alone: format 6 no yield `20261201-000042-console`, format 7 yield `-000254-`, format 6 no yield `-000512-`, format 7 yield `-000725-`.

| | format 6, no yield (main) | format 7, yield (this branch) |
|---|---|---|
| Frames 100-3999 | 16.51 / 28.50 / 214.2; 16.51 / 30.81 / 210.8 | 16.51 / 29.88 / 209.7; 16.51 / 24.47 / 209.5 |
| Frames over 50 / 100 ms | 16 / 7; 16 / 8 | 18 / 8; 16 / 6 |
| Main-thread loads: time (open / read / SHA-256 / decode) | 39: 801 ms (161 / 458 / 51 / 86); 37: 815 ms (177 / 462 / 50 / 85) | 35: 387 ms (0 / 158 / 47 / 77); 36: 395 ms (0 / 161 / 47 / 79) |
| Main reads that waited for the worker's call in flight | none (no yield) | 15, 64.2 ms; 15, 62.6 ms |
| A main-thread page read (trace): p50 / p90 / max | 10.8 / 22.2 / 36.2, open 2.1 / 9.8 / 15.7; 10.0 / 22.8 / 40.8, open 2.0 / 11.7 / 27.4 | 3.6 / 6.8 / 18.2; 3.3 / 7.5 / 15.4 |
| The worker's time (open, read) | 6,900 ms (1,814, 3,860); 7,349 ms (1,804, 4,321) | 2,636 ms (0, 1,376), held back 154 ms; 2,556 ms (0, 1,297), held back 146 ms |
| Frame 1520 (the cut): its time; its page loads | 198 ms; 4 loads 135. 208; 140 | 182; 4 loads 89. 158; 88 |
| Start-up: frame 0 / frame 100 end | 15.9 / 23.1 s; 15.6 / 22.9 s | 16.5 / 23.8 s; 16.0 / 23.2 s |
| C heap peak taken / used | 160.7 / 147.9; 160.4 / 147.9 MiB | 158.2 / 147.8; 157.2 / 147.9 |

- **The page loads hold.** The main thread's page loading is 387-395 ms with format 7 against 801-815 ms with format 6, as before (373-377 against 789-851). The format 7 main reads' own time fell from 205-210 to 158-161 ms: before the fix, a worker piece already past the gate overlapped the main read and slowed it; now the main thread waits for that piece first (about 4 ms each, 15 times a run), which is the 63-64 ms in the row above. A page read's median is 3.3-3.6 ms.
- **The worst frames** are still the audio first plays at 392 (210-214 ms in all four runs) and 2939, then the cut at 1520. Work p99 from frame 100 moved more between runs this session (24.5-30.8 ms in both formats) than in the last one; the runs that differ most are the same format.
- **Start-up** is 15.6-16.5 s at frame 0 and 22.9-23.8 s at frame 100, against 15.2-15.6 / 22.8-23.3 s on 2026-11-30, in both formats. radical#38, now on main, takes an uncontended lock for each wrapper bind (about 155k at T2D's start-up), and both formats here have it. The card drifts between sessions, and these runs have no build without radical#38 to compare with, so they don't measure that lock's cost; a same-session A/B of main before and after radical#38 would.
- **On Vita3K** (the Vita host, instance 44, the same VPK): level 1 passed, textured, 183 loads, 0 unusable, work p50 / p99 16.44 / 16.64 ms; one main read waited 0.5 ms for a worker call (`work/vita/emu/20261130-215648-i44`).
- **On PC** (Radical 93488cf): the full draw check on the format 7 pack, 193 passed; the 20 title and level shots with format 7 and with format 6 byte-identical to radical#37's format 6 runs.

### First plays (2026-12-01)

After the format 7 pack, level 1's worst frames on the console were the ones where a sound played for the first time: 392 (the attract sequence's first sounds, and the audio engine's start) and 2939 (the level's music, `PlayScheduled` of `Desert_Town_Level_Intro` and `Desert_Town_Level_Loop` with `ambience_5`). Radical's `audio/first-play` (xob0t/radical#40) timed them, then took the work off the main thread. Radical's `docs/vita-game.md` ("First plays on a console") has the design.

**What T2D's clips are.** All 930 are streaming. The music and ambiences are Vorbis (2 ch, 44.1 kHz, one setup header, CRC `6d39bf3e`, libvorbis quality 1.0). The sound effects are PCM16 (2 ch, 44.1 kHz; 12-700 KB banks). A level 1 run plays 125 voices of 45 clips; the title, 16 voices of 15 clips.

**Where a first play went** (main plus only the timing, `RADICAL_AUDIO_TRACE=1`; runs `work/vita/console/20261201-001043-console` and `-001221-`; with the trace, each log line also costs the frame 5-10 ms):
- The Vorbis setup's rebuild at the first Vorbis clip: 92-96 ms (frame 392).
- Each clip's bank header, a 4 KiB read: 3-7 ms.
- A Vorbis stream's decoder: about 10 ms. Its first 4,096 frames: 13-16 ms, 6-8 ms of it the card's 64 KiB read; in frame 392 that read took 122 ms once.
- Every `Play` of a streaming PCM16 effect read the card for its first 4,096 frames: 3-11 ms each on the main thread, at every play (`text_prompt_sarah`, played a dozen times in a row, cost 5-11 ms each time).
- The engine's start: 10-15 ms.
- Frame 2939: three clips' headers (11 ms), three Vorbis decoders (30 ms) and their first parts (41 ms).

The fix needs no change to T2D's assets: no re-encode, no list of clips. Its sound effects stay streaming PCM16, and the read-ahead keeps each played clip's first 32 KiB (1.3 MiB for level 1's 45 clips).

**The A/B** (same session, 00:32-00:51, interleaved, each run in the console's lock alone; 444 MHz, `RADICAL_FIXED_DT=1`, the shader cache kept, the format 7 pack in `texture-pack-f7` as the VPKs name it, no trace). Both VPKs are this repo's main package (with #13) built against Radical main `76ff3c6`: "main" adds only the timing (`880c956`), "change" is `1401bd7`. Every run passed (`RESULT exit 0` after every frame). Runs: level main `20261201-003226-console` and `-003644-`, change `-003433-` and `-003852-`; title main `-004104-`, change `-004240-`; title with the mix to a WAV on the real-time path (`RADICAL_AUDIO=wav:...`, `RADICAL_AUDIO_CLOCK=realtime`) main `-004420-`, change `-004602-`.

| | main | change |
|---|---|---|
| Level 1, frames 100-3999: work p50 / p99 / max | 16.50 / 18.01 / 188.7; 16.50 / 17.72 / 185.4 | 16.49 / 16.58 / 106.1; 16.49 / 16.73 / 104.5 |
| Level 1, playing (3000-3699): p50 / p99 / max | 16.49 / 20.15 / 47.0; 16.49 / 18.36 / 57.3 | 16.47 / 16.58 / 31.6; 16.48 / 17.22 / 41.9 |
| Level 1, paused (3700-3999): p99 | 20.11; 22.45 | 16.61; 17.66 |
| Title, frames 100-2399: p50 / p99 / max | 16.52 / 19.87 / 176.2; 16.52 / 20.32 / 195.0 | 16.51 / 20.28 / 111.0; 16.51 / 20.63 / 118.7 |
| Title menu (1800-2399): p99 / max | 16.57 / 90.5; 16.87 / 108.7 | 16.56 / 32.2; 16.58 / 35.5 |
| Frame 392: work (of it audio on the main thread) | level 189 (167), 185 (164); title 176 (157), 195 (171) | level 39 (20), 47 (20); title 48 (25), 44 (24) |
| Frame 888, the title music (level run) | 79 (66), 95 (74) | 34 (13), 47 (19) |
| Frame 1804, the title music (title run) | 91 (72), 109 (81) | 32 (14), 36 (15) |
| Frame 2939, the level's music | 174 (87), 154 (80) | 100 (0.3), 96 (0.4) |
| The main thread in audio calls, a level run | 1,144 and 1,126 ms: clip reads 254 and 241, opens 692 and 702 | 212 and 210 ms: no reads, no opens |
| The loader and the streamer, opening (a level run) | | 614 and 644 ms |
| Frames with a first play (41-43): audio on the main thread p50 / max | 9.8 / 167; 8.2 / 164 ms | 0.14 / 15; 0.14 / 19 ms |
| The Vorbis setup's rebuild | 92-96 ms (traced runs) | 1.4 ms |
| The longest delay from a `Play` (or its scheduled time) to its first sample | 21.3 ms | 64.0 ms (title 42.7 and 64.0) |
| Underruns | 0 in every run | 0 in every run |
| Start-up, frame 0 / frame 100 | level 15.2 / 22.3 s, 15.2 / 22.3; title 15.6 / 23.0, 15.3 / 22.3 | level 15.7 / 22.8, 16.2 / 23.6; title 15.4 / 22.7, 15.4 / 22.9 |
| C heap peak, used / taken (level) | 147.9 / 157.9, 147.9 / 156.9 MiB | 149.1 / 160.5, 149.1 / 158.9 MiB |
| GC heap, CDRAM, LPDDR peaks (level); kernel user free, lowest | 28.7, 35.0-35.1, 10.0 MiB; 77 MiB | the same |

- **First plays no longer cost the frame.** What audio still costs the main thread in those frames is the log: the first 32 play events each write a line (`RADICAL_AUDIO_LOG`), as do the icalls' first calls, and on the console a line is a flushed write to `ux0:` of 5-10 ms. Frame 392 keeps the engine's start (12-13 ms) too.
- **Frame 2939 is no longer about audio.** Its 96-100 ms are the game's own work as the level starts (287 KiB allocated in it) and two icall first-call lines.
- **Start-up**: nothing of the change runs before frame 392 (T2D's clips are all streaming, so none is read at its load), and the title runs' start-up is the same; the level runs' 0.5-1.3 s is the runs' spread.
- **The delay to a sound's first sample** grew from one DSP block to at most three (64 ms), for first plays whose clip and stream open on the workers while the card is busy. Main had the data at the `Play`, because the frame waited for it.
- **The heap**: about 1.3 MiB more (the read-ahead of the 45 clips played, and the streams' rings, now made on the streamer).
- **Listening.** The WAVs the console wrote on the real-time path (`title.wav` in `-004420-` and `-004602-`, 40 s each) had 0 underruns by the mixer's counter (the `mixer:` line of each run's `radical.log`), and 24 and 22 large sample steps (the clamped peaks of the mix). The game's timeline under `RADICAL_FIXED_DT` follows its frames, so the two don't line up sample for sample. They weren't listened to by ear.
- **The rest of level 1's worst frames** are not audio: 393 (104-119 ms; pages 36-47 ms of it, the rest not diagnosed, the same on main), 1520, 2425 and 2670 (main-thread page reads, 56-94 ms), and the attract sequence's frames every 72 frames (about 75 ms, as before).
- **On Vita3K** (instance 44, the level 1 run, the change): `RESULT exit 0` after 4,000 frames, 0 underruns, the longest delay 128 ms, playing 3000-3699 p50 16.37 / p99 16.58 / max 17.6 ms; textured (`work/vita/emu/20261130-223257-i44`).
- **On PC** (hidden, the recovered build): the title (1,500 frames) and `t2d-level1-pause.txt` (3,100 frames) to a WAV are byte-identical to main's, and their 18 shots too: frame-driven runs read and open at the `Play` as before. On the real-time path (a WAV paced on the wall clock, 4,200 frames) the change has 0 underruns and the same first sound (43 ms after the engine's start) as main.

**After radical#40's review fixes** (Radical `f6a7a25`: seeks wait for their stream, the voices that play are topped up before a new stream opens, partial read-ahead reads, one copy for clips in memory, no log on the mixer thread; Radical's `docs/vita-game.md`). A second session on the console, 01:33-01:55, interleaved, untraced, the same main VPK as above against this one, the format 7 pack in `texture-pack-f7`. Every run passed (`RESULT exit 0` after every frame), with 0 underruns by the mixer's counter. Runs: level main `20261201-013332-console` and `-014117-`, change `-013727-` and `-014543-`; title main `-015008-`, change `-015331-`.

| | main | change |
|---|---|---|
| Level 1, frames 100-3999: work p50 / p99 / max | 16.50 / 19.75 / 197.5; 16.50 / 19.23 / 209.1 | 16.49 / 16.64 / 104.8; 16.48 / 16.64 / 105.4 |
| Level 1, playing (3000-3699): p99 / max | 21.89 / 44.1; 23.31 / 46.8 | 16.82 / 31.8; 17.45 / 48.9 |
| Title, frames 100-2399: p99 / max; menu (1800-2399) max | 20.01 / 195.8; 84.3 | 20.32 / 103.5; 43.9 |
| Frame 392: work (audio on the main thread) | level 198 (170), 209 (175); title 196 (167) | level 67 (31), 85 (35); title 58 (30) |
| Frame 2939 | 168 (82), 166 (83) | 105 (0), 105 (0) |
| The main thread in audio calls, a level run | 1,198 and 1,210 ms | 292 and 314 ms |
| Of it, after the first 32 plays (94 plays) | 500 and 535 ms (5.3 and 5.7 ms a play) | 23 and 22 ms (0.24 a play; 0.26 before the fixes) |
| The longest delay to a first sample | 21.3 ms | level 85.3 and 106.7, title 64.0 ms |
| Start-up, frame 0 / frame 100 | level 15.6 / 22.7, 16.5 / 23.6; title 15.3 / 22.5 | level 16.6 / 23.8, 16.2 / 23.4; title 16.0 / 23.2 |
| C heap taken, peak (level) | 158.7, 157.3 MiB | 158.0, 158.6 MiB |

- This session's log writes were slower on both sides. Over the first 32 plays (through frame 1690), which each write a line, main's audio time was 699 and 675 ms against 590 in the first session, and the change's 269 and 292 against 185 and 188. After them the change's cost per play is the same as before the fixes. The engine's start in frame 392 took 17.5-19.9 ms on both sides (12.4-15.6 in the first session).
- The longest delay to a first sample grew from 64 to 107 ms: a new stream now opens only once the streams that play are at least half full, or after 8 passes of the streamer.
- On Vita3K (instance 44, the level 1 run, `work/vita/emu/20261130-233246-i44`): `RESULT exit 0` after 4,000 frames, 0 underruns, playing p50 16.41 / p99 17.04 / max 18.2 ms, textured; the longest delay 149 ms.
- On PC, both WAVs (the title, 1,500 frames, and `t2d-level1-pause.txt`, 3,100 frames) and their 28 shots are byte-identical to main's.

**radical#38's start-up** (radical#38 added a lock per wrapper bind, about 155,000 at T2D's start). The same session, one title run each, T2D at `3ffb592` with the format 6 pack: Radical `1cadab0` (before #38) frame 0 at 15.4 s and frame 100 at 22.8 s (`-004751-`); `9bfa482` (#38) 15.3 and 22.7 s (`-004930-`). No cost shows, within one run each.

### Priming: preloadAudioData (2026-12-01)

After radical#40 a first play could start up to 107 ms after its `Play` ("First plays", above). Radical's `audio/preload` (xob0t/radical#42) honours Unity's `preloadAudioData` on streaming clips. The mixer's loader reads their header and start ahead of any play, at low priority, from 1 s after the audio engine starts. A stream whose start is in memory opens at the next DSP block, not held for the streams that play. Radical's `docs/vita-game.md` ("Priming") has the design.

**What T2D's clips have set** (radical-dump, typed, the three asset files): all 930 are streaming, none has `loadInBackground`, and 841 have `preloadAudioData`:

| | clips | length p50 / max | banks |
|---|---|---|---|
| PCM16, `preloadAudioData` (the sound effects) | 835 | 0.69 / 14.9 s | 179.2 MiB |
| Vorbis, `preloadAudioData` (ambiences) | 6 | 53.0 / 110.0 s | 11.8 MiB |
| Vorbis, no `preloadAudioData` (music) | 89 | 53.9 / 287.2 s | 302.5 MiB |

So the port adds nothing: the data marks the sound effects, and the engine honours the flag. The cache's cap decides what keeps its start: primes keep at most 4 of the read-ahead's 8 MiB, 16 KiB each, the shortest clips first. That is 257 clips, up to 0.45 s long. Level 1's footsteps, shell casings and text prompts keep their start. Its gunshots (`sarah_connor_hand_gun_array_*`, 1.0 s, about 537th by length), cursors and robot sounds don't fit. Since radical#42's review they are left unread: the first play reads one, and keeps its start in the shared 8 MiB, so its later plays open from memory. (Before, the first A/B below, they had their header read and could never keep their start.) A port list putting those first would move them into the 257, but the measured delays don't call for one.

**The A/B** (the console, 04:28-04:53, interleaved, each run in the console's lock alone; 444 MHz, `RADICAL_FIXED_DT=1`, the shader cache kept, the format 7 pack in `texture-pack-f7`, no trace; `RADICAL_AUDIO_STARTS=1`, whose lines are written at shutdown). Both VPKs are this repo's main package (#15) built against Radical main `c6dcd54` (radical#41). "Main" adds only the start records (Radical `af489c1`); "change" is `7330e3b`. Every run passed (`RESULT exit 0` after every frame) with 0 underruns. Runs: level main `20261201-042836-console` and `-043504-`, change `-043044-` and `-043927-`; title main `-044351-`, change `-044736-`; level, the change with `RADICAL_AUDIO_PRIME=0`, `-045100-`.

Delay from a `Play` (or its scheduled time) to the voice's first sample, p50 / p95 / max in ms. The DSP block is 21.3 ms, so the figures are whole blocks.

| | main | change | change, priming off |
|---|---|---|---|
| Level 1, sound effects' first plays (37-38 a run) | 21 / 21 / 64; 21 / 64 / 64 | 0 / 43 / 64; 0 / 21 / 64 | 21 / 43 / 64 |
| Of those, the ones whose start was primed (16 a run) | | 0 / 0 / 21; 0 / 0 / 0 | |
| Level 1, music's first plays (8) | 43 / 107 / 107 (both) | 43 / 64 / 64 (both) | 43 / 85 / 85 |
| Level 1, later plays (79-80) | 0 / 0 / 21; 0 / 21 / 21 | 0 / 21 / 21 (both) | 0 / 21 / 21 |
| Title, sound effects' first plays (12) | 21 / 21 / 107 | 21 / 21 / 64 | |
| Title, music's first plays (3) | 64 / 107 / 107 | 43 / 43 / 43 | |

| | main | change |
|---|---|---|
| Level 1, frames 100-3999: work p50 / p99 / max | 16.47 / 16.57 / 101.8; 16.47 / 16.57 / 103.0 | 16.47 / 16.61 / 113.5; 16.47 / 16.66 / 112.8 |
| Level 1, playing (3000-3699): p99 / max | 16.59 / 33.1; 16.58 / 33.0 | 16.63 / 31.9; 16.61 / 31.6 |
| Level 1, frames over 50 ms | 5; 6 | 6; 6 |
| Level 1, worst frames | 2939 102, 1520 100, 2670 70; 1520 103, 2939 95, 3700 72 | 2939 114, 1520 101, 2670 75; 1520 113, 2939 99, 2670 78 |
| Frames 392 / 393 (level) | 17 / 58; 20 / 58 | 18 / 59; 19 / 64 |
| Title, frames 100-2399: p99 / max | 19.38 / 147.5 (frame 393's pages, 144 ms) | 20.08 / 62.0 |
| Start-up, frame 0 / frame 100 | level 15.0 / 22.0, 15.7 / 23.0; title 14.4 / 21.6 s | level 14.6 / 21.5, 14.4 / 21.3; title 14.5 / 21.5 s |
| C heap peak used / taken (level) | 149.6 / 159.3, 149.6 / 159.6 MiB | 153.2 / 163.7, 153.2 / 164.0 MiB |
| GC heap, CDRAM, LPDDR (level); kernel user free, lowest | 28.7, 34.8-35.1, 10.0 MiB; 77 MiB | the same |
| Primes | | 840 queued, 835-836 read (257 keeping their start, 4.00 MiB), 4-5 read for a play first; the loader's reads 6.1-6.7 s, its waits 4.0 s |

- **Sound effects start on time.** A primed one starts at the next block (0 ms, once 21). The rest start within one block (p50 0), or two when the card is busy (43 ms: `computer_shutdown`, `sarah_punch_array_*`). The 64 ms left is `metal_hit`, played with the attract sequence's first sound as the audio engine starts (frame 392), before anything can be primed; main has it too.
- **The music** isn't primed (no `preloadAudioData`), but no longer waits for the streams that play to be half full: 107 → 64 ms.
- **Priming off** (the cached-open change alone) leaves the sound effects' first plays about as main's (21 / 43 / 64 ms against 21 / 21-64 / 64): none of their starts is in memory at a first play, so their streams open as on main. The music's first plays still gain (max 107 → 85 ms). A music clip's first read, for its play, keeps 32 KiB of its start, enough to open its stream from memory, so the stream doesn't wait for the streams that play to be half full; that is the cached-open path, with or without priming. Priming is what moves the sound effects.
- **Frames.** Work p50 and p99 are main's, within the runs' spread. The worst frames are the same frames, the game's level start (2939) and page reads (1520, 2425, 2670), with the same spread on both sides. Start-up is the same: nothing is read at a clip's load.
- **The heap**: 3.6 MiB more used (the 4 MiB of primed starts, and the 841 clips' data made at the start instead of at their first play), 4.4 MiB more taken.
- **Before the fixes** (Radical `16a96b5`, an earlier session, 02:48-03:03): priming started with the engine in frame 392. The engine's start took 71-73 ms against 18-20, from making the 841 clips' data in one go, and frame 393's page reads were 8-20 ms slower. The clips' data is now made at the frames' ends (0.5 ms a frame), from 1 s after the engine's start, and primes wait for 50 ms of quiet after the main thread's page reads. A session after the first fix (03:20-03:32, before radical#41) still had frame 393 4-8 ms slower, which the 1 s delay addressed. The figures above are on main with radical#41.
- **On Vita3K** (the Vita host, instance 44, the change, level 1, `work/vita/emu/20261201-022903-i44`): `RESULT exit 0` after 4,000 frames, 0 underruns, playing p50 16.41 / p99 17.88 ms; 837 clips primed. Sound effects' first plays 0 / 21 / 85 ms (85: the engine's start).
- **On PC** (hidden, the recovered build, Radical main `c6dcd54` against the change): the title (1,500 frames) and `t2d-level1-pause.txt` (3,100 frames) to a WAV are byte-identical, and their 18 shots too. Frame-driven runs don't prime.

#### After radical#42's review (2026-12-01)

The review's fixes (Radical `docs/vita-game.md`, "Priming"): an older stream below half is topped up before a new stream's first top-up; an open from memory reads no file; the loader's wait to prime wakes on a play and never times out into a prime; a draw's waits on page reads mark themselves for the primes; a prime whose start doesn't fit leaves its clip unread for its first play; clips loaded after the engine's start get the same delay and per-frame budget; the loader's and streamer's log lines never wait; the start records count what they miss.

**The order of the top-ups.** The review asked for every older stream before a new one's first top-up. On the console (old main `c6dcd54`, `texture-pack-f7`, the first A/B's main VPK against Radical `061e2b5`; 05:58-06:15) that had 151 underruns in one of two level runs (main 0 and 0), and 59 in its title run, beside a 1.86 s page read in frame 1567. A new voice starts on 85-93 ms of decoded frames and ran dry behind the card reads of older streams that held a quarter second or more. Now the older streams below half go first, then the new streams' first top-ups, then the older ones at half or more (Radical `9fd4bd5`). The same session's next runs (06:27-06:45, `-062742-` to `-064358-`): 0 underruns in the change's two level runs and its title run, and in main's.

**The A/B on the new main** (the console, 06:50-07:12, interleaved, each run in the console's lock on its own; 444 MHz, `RADICAL_FIXED_DT=1`, the shader cache kept, `texture-pack-f8` as main's VPK names it, no trace; `RADICAL_AUDIO_STARTS=1`). Both VPKs are this repo's main (#17) built against Radical main `6c65068` (radical#43): "main" adds only the start records (Radical `2873bd1`), "change" is `f47cdc3`. Every run passed (`RESULT exit 0` after every frame) with 0 underruns. Runs: level main `20261201-065025-console`, `-065442-`, `-065902-`, change `-065231-`, `-065652-`, `-070311-`; title main `-070718-`, change `-071055-`.

| | main | change |
|---|---|---|
| Level 1, sound effects' first plays (37-38 a run) | 21 / 43 / 64; 21 / 43 / 43; 21 / 43 / 64 | 0 / 21 / 64; 0 / 43 / 43; 0 / 43 / 43 |
| Of those, the ones whose start was primed (15-16 a run) | | 0 / 0 / 0; 0 / 0 / 21; 0 / 21 / 21 |
| Level 1, music's first plays (8) | 43 / 85 / 85; 43 / 107 / 107; 43 / 107 / 107 | 43 / 85 / 85; 43 / 85 / 85; 43 / 64 / 64 |
| Level 1, later plays (79-80) | 0 / 21 / 21 (all three) | 0 / 21 / 21; 0 / 0 / 21; 0 / 0 / 21 |
| Title, sound effects' / music's first plays (12 / 3) | 21 / 21 / 43; 21 / 43 / 43 | 21 / 21 / 43; 43 / 64 / 64 |
| Level 1, frames 100-3999: work p50 / p99 / max | 16.48 / 16.58 / 109.2; 16.47 / 16.58 / 104.3; 16.47 / 16.61 / 94.3 | 16.48 / 16.59 / 102.8; 16.48 / 16.61 / 95.3; 16.47 / 16.64 / 109.2 |
| Level 1, playing (3000-3699): p99 / max | 16.57 / 41.9; 16.62 / 51.4; 16.78 / 42.6 | 16.62 / 42.1; 16.58 / 49.0; 16.71 / 42.3 |
| Title, frames 100-2399: p99 / max | 19.90 / 42.6 | 20.04 / 43.6 |
| Start-up, frame 0 / frame 100 | level 14.4 / 21.4, 14.4 / 21.4, 14.3 / 21.3; title 14.5 / 21.6 s | level 14.8 / 21.7, 14.8 / 21.9, 14.7 / 21.8; title 14.6 / 21.5 s |
| C heap peak used / taken (level) | 149.7 / 159.7-160.0 MiB | 153.7 / 165.8-166.4 MiB |
| GC heap, CDRAM, LPDDR (level); kernel user free, lowest | 28.7, 34.8-35.0, 10.0 MiB; 77 MiB | the same |
| Primes | | 840 queued, 257 primed (4.00 MiB), 580 left for their first play (1 read to learn that), 3 read for a play first; the loader's reads 2.2 s, its waits 3.9 s |

- **Sound effects** start at the next block when primed (p50 0, max 21), and the rest within one or two blocks. Their p50 is 0 against main's 21 in every run.
- **The 580 that don't fit** cost no read until played: the loader's reads went from 6.1-6.7 s (the first A/B, header reads included) to 2.2 s.
- **Frames** are main's within the runs' spread; the worst are the same frames (2939, the game's level start).
- **Start-up** came 0.3-0.4 s later in the change's three level runs. Not in the title runs, nor in the old-main session (14.7 and 14.8 against 14.9 and 15.2 s). Nothing of the change runs before frame 392 (the engine's start), so it is taken as the session's spread, not measured further.
- **The heap**: 4.0 MiB more used (the primes' starts); 6 MiB more taken.
- **On Vita3K** (the Vita host, instance 44, the change on the new main, level 1, `work/vita/emu/20261201-045043-i44`): `RESULT exit 0` after 4,000 frames, 0 underruns, 257 primed.
- **On PC** (hidden, the recovered build of the first A/B and its format 7 pack, Radical main `6c65068` against the change): the title (1,500 frames) and `t2d-level1-pause.txt` (3,100 frames) to a WAV are byte-identical, and their 18 shots too.

### Frame hitches (2026-12-01)

After the format 7 pack and the first-play work (radical#40), the console's worst frames were log writes, frame 393, the attract sequence's frames every 72 frames, frame 2939 and the page reads at scene cuts. Radical's `vita/hitches` (radical#41) timed them (its `docs/vita-game.md`, "Frame hitches on a console") and fixed the engine's part:
- **Log lines** were flushed writes to `ux0:` on the game's thread, 5-10 ms each. After radical#40 they were most of what frame 392 still cost: the first 32 logged plays and the icalls' first calls. A writer thread now takes them. Its longest write in a run took 651-821 ms (the table's last row): that is one batch, which can hold many lines, not one line's write; how long a single line's write took at worst on the game's thread wasn't measured.
- **Frame 393** is the first draw batch: it made the batcher's 4 MiB vertex ring, a kernel memory block of its own (`sceKernelAllocMemBlock` 51-55 ms; mapping it under 1 ms), and cleared 5 MiB (7 ms), beside 24-49 ms of page reads. The rings are now made at the first frame.
- **The attract sequence's frames every 72 frames** (73-76 ms) were the vertex ring going round: about 57 KiB of batches a frame fill 4 MiB in 72 frames, and at offset 0 the ring got a new block while the old one was released. It is now written in place, fenced per frame.
- **Frame 2939** is the game's own level start: with `RADICAL_PROFILE=1` (run `20261201-011513-console`), 86 ms of `FixedUpdate`'s own code, about 2 ms in icalls, 287 KiB allocated and no collection; on PC the same frame's `FixedUpdate` is 3.1 ms. Nothing of the engine's is left to cut there.

**Diagnosis** (session 1, 01:15-01:26): a VPK of `vita/hitches` with radical#40 merged; `RADICAL_PROFILE=1` level `20261201-011513-console` and title `-011724-`; level `-011906-` and title `-012319-`, and the same with `RADICAL_LOG_SYNC=1` (the old synchronous log) level `-012112-` and title `-012456-`. The writer alone: level frames over 25 ms 18 → 9, title menu max 52.8 → 17.0 ms, frame 0 at 15.9 → 14.4 s (level) and 15.8 → 14.2 s (title).

**The A/B** (session 3, 02:09-02:25, the console, interleaved, each run in the console's lock alone; 444 MHz, `RADICAL_FIXED_DT=1`, the shader cache kept, the format 7 pack in `texture-pack-f7`, no trace). Both VPKs are this repo's main package, built against Radical main `3aa8c46` (with radical#40) and against `vita/hitches` rebased on it (`6519f02` plus docs). Every run passed (`RESULT exit 0` after every frame). Runs: level main `20261201-020947-console` and `-021719-`, branch `-021155-` and `-021932-`; title main `-021405-` and `-022144-`, branch `-021542-` and `-022324-`.

| | main | branch |
|---|---|---|
| Level, frames 100-3999: p50 / p99 / max | 16.49 / 16.70 / 114.2; 16.48 / 16.62 / 110.0 | 16.47 / 16.57 / 115.9; 16.47 / 16.56 / 115.3 |
| Level, frames over 25 / 50 / 100 ms | 18 / 8 / 2; 15 / 9 / 3 | 10 / 5 / 2; 9 / 6 / 2 |
| Playing (3000-3699): p99 / max | 16.88 / 36.0; 16.70 / 32.6 | 16.72 / 31.9; 16.62 / 31.6 |
| Paused (3700-3999): p99 / max | 20.39 / 65.2; 19.68 / 65.2 | 16.54 / 44.2; 16.53 / 44.4 |
| Title, frames 100-2399: p99 / max; over 25 / 50 ms | 20.15 / 101.1, 16 / 9; 20.13 / 104.5, 15 / 9 | 20.45 / 65.9, 3 / 1; 20.23 / 62.8, 3 / 1 |
| Attract (900-1499): p50 / p99; over 50 ms | 19.14 / 45.49, 5; 19.13 / 46.71, 5 | 19.78 / 21.32, 0; 19.51 / 20.71, 0 |
| Attract frames 1158, 1230, ... 1517 | 73-75 ms each | 16-20 ms |
| Title menu (1800-2399): max | 54.1; 62.0 | 16.6; 16.6 |
| Frame 392, the first plays (of it audio calls) | level 70 (34), 62 (30); title 59 (30), 66 (34) | level 21 (14), 17 (6); title 17 (6), 19 (12) |
| Frame 888 (level) / 1804 (title), the title music's first play | 53, 40 / 54, 62 | 17, 16 / 17, 17 |
| Frame 393 (of it page reads) | level 110 (34), 103 (31); title 101 (31), 105 (33) | level 70 (67), 62 (58); title 66 (62), 63 (60) |
| Frame 2939 | 114, 110 | 116, 115 |
| Frames 1520 / 2425 / 2670 (page reads at cuts) | 99, 103 / 69, 67 / 74, 73 | 100, 101 / 69, 65 / 75, 73 |
| Start-up, frame 0 / frame 100 (level) | 17.0 / 24.0, 16.3 / 23.5 s | 15.2 / 22.3, 15.3 / 22.8 s |
| Start-up, frame 0 / frame 100 (title) | 15.7 / 22.9, 15.5 / 22.8 s | 14.7 / 21.5, 14.9 / 21.7 s |
| C heap peak used / taken (level) | 149.1 / 158.7, 149.1 / 159.1 MiB | 149.6 / 158.7, 149.6 / 158.4 MiB |
| GC heap, CDRAM, LPDDR peaks (level); kernel user free, lowest | 28.7, 34.8, 10.0 MiB; 77 MiB | 28.7, 35.0, 10.0 MiB; 77 MiB |
| The log's thread: lines; its longest write (one batch of lines) | | level 422-423 lines, 759 and 821 ms; title 326, 675 and 753 ms; no caller waited for room |

- **Frame 393's page reads got slower** (31-34 ms on main, 58-67 on the branch): the writer now writes frame 392's log lines (the icalls' first calls and the first plays) during 393, on the same card as its page reads. Frames 392 and 393 together went from 160-180 ms to 79-91 ms.
- **Where the branch's worst frames go**: 2939 the game's level start; 1520, 2425, 2670, 393 and 1663 page reads (main-thread loads 36-92 ms); 3700 (44 ms) the pause menu's start, the game's own; 1245 and 3267 (level) and 1582 (title) make a 16 MiB CDRAM heap block as pages fill the heap, 27 ms each.
- **Start-up** is 0.8-1.7 s sooner at frame 0: the start-up's log lines no longer wait for the card.
- **Memory**: the C heap's used peak is 0.5 MiB higher (the log's queue and the writer's buffer, 256 KiB each).
- **Before radical#40 merged** (session 2, 01:29-01:56, Radical main `76ff3c6` against the branch then, `e15f8a9`; level `20261201-012908-console`, `-013121-`, `-014328-`, `-014756-`, title `-013543-`, `-013939-`, `-015148-`, `-015523-`): level p99 20.96 and 22.02 → 16.73 and 16.72 ms, frames over 25 ms 25 and 27 → 17 and 17, attract p99 52.8 and 51.4 → 20.7 and 20.6 ms, frame 393 96-98 → 44-53 ms.
- **On Vita3K** (the Vita host, instance 44, the branch VPK before the rebase, level 1): `RESULT exit 0` after 4,000 frames, textured (Desert Town at 3350), playing p50 / p99 16.41 / 16.58 ms (`work/vita/emu/20261130-234137-i44`).
- **On PC** (hidden, silent, `RADICAL_FIXED_DT=1`, the recovered x64 build with the format 7 pack): the title (shots at 300, 800, 1200, 2399), `t2d-level1-pause.txt` (1050 to 3050 every 200) and the title to a WAV (1,500 frames) give the same 32 PNGs and WAV, byte for byte, on Radical main (`3aa8c46`) and the branch.
- **After radical#41's review fixes** (Radical `b2dc573`: the log's emergency route for crash paths, strict admission order, failed writes reported, the file written before the console, batches of at most 64 KiB; the GXM columns and the slow-frame profile on `work_ms`'s boundaries). Session 4 on the console, 03:38-03:53, interleaved, each run in the console's lock alone, the same settings as above; main is the main VPK from session 3 (Radical `3aa8c46`), the fixes' VPK is this repo's package built against `b2dc573`. Every run passed (`RESULT exit 0` after every frame). Runs: level main `20261201-033824-console` and `-034645-`, fixes `-034034-` and `-035119-`; title main `-034247-`, fixes `-034430-`.
  - Level, frames 100-3999: main p99 22.99 and 17.23, over 25 / 50 / 100 ms 38 / 13 / 4 and 17 / 8 / 3; fixes p99 16.57 and 16.58, 10 / 6 / 1 and 10 / 7 / 2. Main's first level run was the session's first and slow throughout (frame 392 185 ms, 2939 158 ms, start-up 16.7 s); its second is in line with session 3.
  - Title, frames 100-2399: main max 105.2, over 25 / 50 ms 15 / 8, attract p99 48.74; fixes max 59.0, 3 / 1, attract p99 19.90.
  - Frame 392: main 185 and 62 (level), 64 (title); fixes 17.8 and 18.0 (level), 17.3 (title). Frame 393: main 141 and 105, 105; fixes 59 and 63, 59.
  - Start-up, frame 0 / frame 100: main 16.7 / 24.2 and 15.8 / 23.1 s (level), 15.7 / 23.0 (title); fixes 14.6 / 21.5 and 14.6 / 21.5 (level), 14.7 / 21.7 (title).
  - The log's thread: level 423-424 lines in 250-253 writes, the longest 373-380 ms; title 326 lines in 158 writes, the longest 782 ms; no caller waited for room, no line dropped. The fixes' figures are session 3's branch figures within the runs' spread.
  - On Vita3K (the Vita host, instance 44, the fixes' VPK, level 1): `RESULT exit 0` after 4,000 frames, textured (Desert Town at 3350), playing p50 / p99 / max 16.35 / 16.57 / 17.3 ms (`work/vita/emu/20261201-014829-i44`). A run just before it (`-013809-i44`) also passed, with playing p99 51.4 ms; its slow frames were GPU waits (28 of their 35 ms), which on the Vita host's software renderer means host load, and the next run on a quiet host had none.
  - On PC, the same 32 PNGs and the title's WAV byte for byte against Radical main `3aa8c46`.
- **Not done here** (done since: "Scene cuts", below): the pages of a scene cut read ahead before it. After this branch those page reads are the largest engine-side cost left in a frame. The Vita port's way is scene keys: `level:<id>` at the start of `Game.loadScriptByLevelID` and `map:<id>` at `GameMap.loadFile` (its `tools/downgrade/atlas/scene_sets.py`, `docs/textures.md`), with the briefing prefetching its level. Here that would be a Radical hook that reads a named page group ahead, this repo's packer writing a group per scene key, and its repair pass calling the hook at those two methods. Whether level 1's story path reaches them early enough before the cut at 1520 isn't checked.

### Scene cuts (2026-12-01)

After radical#41, level 1's largest engine-side frames on the console were page reads at scene cuts: frames 1520 (the opening's sprite cutscene, `DesertTownSpriteIntro`), 1663 (level sprites that cutscene draws later), 2425 (the mission briefing), 2670 (the controls tutorial, `LevelControls`) and 393, 36-98 ms of main-thread page loads each. Each is the first frame that draws from page groups no earlier frame drew from, so read-ahead at a group's first draw can't help. Radical's `render/scene-preload` adds a hook the game's code calls to name a group before it draws it (Radical's `docs/texture-pack.md`, "Groups the game names"), and this repo's side names T2D's scenes.

**Where the game decides.** Traced on PC, whose fixed-step runs give the console's frames (`RADICAL_FIXED_DT=1`, `scripts/input/t2d-vita-level1.txt`: the same four cuts at the same frames):
- `Game.loadScriptByLevelID` and `GameMap.loadFile` are too late on their own. `Transition.update` calls `getApp(nextApp)` and the new App's `start()` in the frame before the new screen's first draw, and `start()` is what loads the level script and the map.
- The earlier signal is `Transition.start(nextApp, 1, style)`, the fade out: `getApp(nextApp)` runs once the fade covers the screen, 20 frames later for these cuts (Start pressed at 1500, the cut at 1520; the tutorial's fade at 2650, its cut at 2670). It is the game's own decision: nothing about the next App is guessed.
- The tutorial's 20 frames were too few for its first pages. `MissionBriefing.start` already knows whether the tutorial follows: its `skip` and `controlDown` test `Game.showTutorials` and `forceControlsExplanation` before `Transition.start(33)`. So the briefing's start names the tutorial for later, 225 frames before the cut.

**What T2D's code does now** (`recovered/passes/ScenePreload.cs`, a pass of the game pack after `Platform`; checked against the IL, or the build fails):
- adds `Radical.TexturePack.Preload(string, int)`, an InternalCall Radical binds, and `Radical.ScenePreload`. Each hook does all its work inside one try that catches everything: the checks, the name's string and the call. It does nothing once a call has failed, and the class has no static constructor. So a Radical without the icall, or any failure in a hook, never reaches the game's code;
- `Transition.start`, right after it stores `nextApp`: when the fade goes out (`Transition.dir == 1`), `app:<Class>` of the App `getApp(nextApp)` makes, for now. The hook reads the two fields `Transition.update` reads at the cut, not `start`'s arguments. Every id 0..44 is partitioned across `Apps` (27 ids; 7 is `getApp(15)`, the next level's briefing), `OutroId` (id 30, dispatched on `Game.script.levelID` and `Game.path` to 15 outro cutscenes (SteelMillMonologue is also in `Apps`)), `NotGetApp` (4 ids never handed to `getApp`) and `NoGroup` (13 ids returning `null`, `Game`, `StartEngagement` or `CompoundScene`), checked at every build against the game's data flow: a small IL interpreter runs `Transition.update` with `nextApp` = 0 to 44 and collects, on every path, what it hands `getApp`; then runs `getApp` with that and collects what it returns. Each must be exactly the tables'. A `getApp` switch on another input, an id rerouted with the `getApp(15)` call still there, a call clobbering `nextApp`, a drifted `NoGroup` id, or a changed store to `nextApp` (named as stored) are covered by `recovered/tests/test_scene_preload.py`, along with a test that `Apps` and `Outros` agree with `scenes.json`. Nine other methods of the game store `nextApp` themselves (MainMenu's items, the high score table, a demo's end: copies of `start`'s fade set-up); their cuts aren't named, and the build log lists them;
- `Game.loadScriptByLevelID`: `level:<id>`, for now while the App is Game, for later while it is the briefing or the tutorial, and not at all elsewhere (the menus load scripts for their previews);
- `GameMap.loadFile`: `map:<id>`, for now;
- `MissionBriefing.start`: `app:LevelControls`, for later, when the tutorial follows.

The texture pack (format 8, `tools/atlas-repack/pack.py`, docs/atlas-repack.md) names a group for each of those keys: 84, the pages of every scene with the key, the scene's own pages first. Its `pages.bin` is byte-identical to the format 7 pack's; only the manifest is new. It is published to `texture-pack-f8` on the Vita host and on the console (on the console: 2 files, 26.7 MiB at 2.05 MiB/s, hashed on the console in 5.5 s, 0 differ), and the game pack's `vita.texture_pack` names that folder. `texture-pack-f7` is left as it was, for the VPKs installed with it.

**What wrong guesses cost.** Nothing that is drawn: a name only queues reads, and the draws decide what they use. A skip, a death, a restart or a quit to the title that makes a name wrong costs the loader's memory (at most its 32 MiB cap, as before) and the card's time until the pages are dropped. The pass names nothing on those paths that it doesn't name on the way forward: a restart or a continue goes through the same `Transition.start` and `loadScriptByLevelID` as the first time, and a quit to the title names `app:MainMenu`.

**The A/B** (the console, 04:32-04:57, interleaved, each run in the console's lock alone; 444 MHz, `RADICAL_FIXED_DT=1`, the shader cache kept, untraced but the last). Main is Radical `c6dcd54` (radical#41) with this repo's main (`176788d`) and the format 7 pack in `texture-pack-f7`; the branch is Radical `render/scene-preload` (`23a18e9`) with this branch and the format 8 pack in `texture-pack-f8`. Every run passed (`RESULT exit 0` after every frame). Runs: level main `20261201-043256-console` and `-044139-`, branch `-043713-` and `-044529-`; title main `-044915-`, branch `-045312-`; the branch level with `RADICAL_TEXTURE_PACK_TRACE=1` `-045451-`.

| | main | branch |
|---|---|---|
| Frame 393: work (main-thread page loads, their time) | 63.3 (3, 60.0), 59.6 (3, 56.4) | 16.5 (0), 16.6 (0) |
| Frame 1520 | 101.7 (4, 90.5), 105.4 (4, 94.5) | 19.9 (0), 20.8 (0) |
| Frame 1663 | 48.4 (4, 42.5), 56.9 (4, 51.2) | 16.4 (0), 17.5 (0) |
| Frame 2425 | 65.4 (6, 57.7), 73.1 (6, 65.1) | 16.6 (0), 16.4 (0) |
| Frame 2670 | 73.4 (4, 63.0), 78.8 (4, 68.3) | 27.3 (1, 6.9), 29.9 (1, 8.2) |
| Frame 2939 (the game's level start, no page loads on either side) | 116.1, 96.5 | 124.0, 125.3 |
| Level, frames 100-3999: p50 / p99 / max | 16.48 / 16.58 / 116.1; 16.48 / 16.57 / 105.4 | 16.47 / 16.57 / 124.0; 16.46 / 16.56 / 125.3 |
| Level, frames over 25 / 50 ms | 9 / 5; 10 / 6 | 5 / 1; 5 / 1 |
| Level, main-thread page loads after frame 100 | 36 (449 ms), 35 (482 ms) | 15 (143 ms), 15 (122 ms) |
| Level, loads of pages prepared ahead | 145, 147 | 166, 166 |
| Title, frames 100-2399: p99 / max; main-thread page loads | 19.72 / 73.8; 6 (98 ms) | 19.91 / 43.3; 0 |
| Start-up, frame 0 / frame 100 | level 14.6 / 21.5, 18.4 / 25.2 s; title 14.7 / 21.7 s | level 15.2 / 22.4, 14.9 / 21.8 s; title 14.9 / 21.9 s |
| C heap peak, used / taken (level) | 149.6 / 159.4, 149.6 / 159.4 MiB | 149.3 / 160.3, 149.3 / 160.1 MiB |
| GC heap, CDRAM, LPDDR peaks (level); kernel user free, lowest | 28.7, 35.0-35.1, 10.0 MiB; 77 MiB | 28.7, 35.0, 10.0 MiB; 77 MiB |
| The pack's resident pages, peak (level; title) | 31.2, 31.4 MiB; 16.6 MiB | 31.2, 31.2 MiB; 16.6 MiB |
| The loader's buffers, peak (cap 32 MiB) | 31.9 MiB | 32.0 MiB |
| The log's thread: longest write; callers that waited for room | 665, 1,998 ms; 0 | 654, 772 ms; 0 |

- **Four of the five cuts read nothing on the main thread.** Their pages were prepared ahead (frame 1520: 6 loads, all from the loader). Frame 2670 keeps one read: page 79 (128 KiB), drawn by most levels' scenes, comes late in the tutorial group's read order (the group lists the scene's own pages first), and it wasn't read in the fade's 20 frames, for which the name queued 76 pages. The briefing's name for later found the CDRAM budget's headroom taken by the level's pages, which it named for later just before (112 pages past the headroom). The tutorial's other four pages at the cut, the 2 MiB page 1350 among them, were prepared.
- **Frame 393** loses its page reads too (the attract sequence's first draws): `app:Attract` is named when its fade starts at frame 342, and its three pages there were prepared ahead.
- **The heaps are the same**: the loader holds up to its cap as before (prepared pages wait for their draws, or are dropped), and the pages resident on the device are the same pages.
- **The log's thread** waited for no caller on either side, and its longest write (a flushed write to `ux0:` while other reads ran) is as spread on both. Read-ahead adds card reads before the cuts, but they don't hold the writer back measurably here. The loader gives way only to the main thread's page reads, not to the writer.
- **Wasted reads.** The branch reads more pages ahead than are drawn soon (the trace run: 659 queued by names, 252 past the lead, the rest within it). They take the loader's thread and the card's time, not the main thread's.
- **Before the headroom fix and the rebase** (03:49-04:06, the same VPKs built on Radical `3aa8c46`, runs `20261201-034900-console` to `-040007-`): 1520, 1663 and 2425 already read nothing on the main thread, but 2670 kept 4 loads (frames 51.5 and 49.8 ms): pages pending for later (the briefing's level) were counted against the headroom of the tutorial named for now, and 444 pages were left out. Radical now leaves pages pending for later out of a now name's headroom.
- **On Vita3K** (the Vita host, instance 44, the branch VPK, the level 1 run): `RESULT exit 0` after 4,000 frames, textured (Desert Town at 3350); frames 393, 1520, 1663, 2425 and 2670 have no main-thread page load; 8 main-thread loads after frame 100 (9 ms); p50 / p99 16.41 / 16.75 ms (`work/vita/emu/20261201-023219-i44`).
- **On PC** (hidden, silent, `RADICAL_FIXED_DT=1`, the recovered x64 build with each side's pack): the title (shots at 300, 800, 1200, 2399), `t2d-level1-pause.txt` (1050 to 3050 every 200) and the title to a WAV (1,500 frames) give the same 30 PNGs and the same WAV, byte for byte, on main and the branch. Radical's full draw check passes 193 of 193 on the format 8 pack.

**After the review fixes** (t2d-radical#17 and radical#43's reviews; the console, 06:11-06:33, interleaved, each run in the console's lock alone, as above). Main is the same as above (Radical `c6dcd54`, this repo's `176788d`, the format 7 pack: the same VPK). The branch is Radical `render/scene-preload` with its review fixes (the icall kept and applied on the main thread, pages taken over charged to the headroom, drops in band order, an exact-size pool) and this branch with its own (the App table checked by data flow, the hooks guarded whole), with the same format 8 pack. Every run passed. Runs: level main `20261201-061121-console` and `-061933-`, branch `-061519-` and `-062349-`; title main `-062600-`, branch `-062952-`.

| | main | branch |
|---|---|---|
| frame 393 | 58, 60 ms (3) | 14, 14 ms (0) |
| frame 1520 | 106, 101 ms (4) | 19, 20 ms (0) |
| frame 1663 | 56, 47 ms (4, 3) | 16, 17 ms (0) |
| frame 2425 | 66, 66 ms (6) | 16, 17 ms (0) |
| frame 2670 | 72, 74 ms (4) | 32, 32 ms (1) |
| main-thread page loads after frame 100 | 35 (463 ms), 35 (483 ms) | 20 (203 ms), 18 (191 ms) |
| level, frames 100-3999: p50 / p99 / max | 16.48 / 16.58 / 106; 16.48 / 16.58 / 106 | 16.47 / 16.58 / 100; 16.47 / 16.61 / 109 |
| frames over 50 ms | 6, 5 | 2, 1 |
| title, frames 100-2399: p99 / max | 19.7 / 59.6 | 20.1 / 43.5 |
| start-up frame 0 / 100 (level) | 15.2 / 22.0, 14.6 / 21.5 s | 14.9 / 22.4, 14.8 / 21.8 s |
| C heap peak used / taken (level) | 149.6 / 158.0, 149.6 / 159.3 MiB | 149.7 / 159.5, 149.6 / 161.4 MiB |
| GC heap, CDRAM, pages resident (level) | 28.7, 35.0, 31.2 MiB | 28.7, 35.0 and 34.8, 31.2 and 31.1 MiB |

Figures are work time, with main-thread page loads in brackets. The cuts stay as before the fixes. The branch reads a few more pages on the main thread after frame 100 than before the fixes (18-20, against 15). Charging pages taken over to the headroom leaves more of a name's pages out (526 past the headroom in the level, against 253), and the extra reads are late in the level (frames 3106-3450, 2-19 ms each), where the branch before the fixes read too (frame 3267: 40 ms then, 49 ms in one run now, its frame 54 ms and over 50 ms). On Vita3K (instance 44, the same input): `RESULT exit 0` after 4,000 frames, textured, no main-thread page load at 393, 1520, 1663, 2425 or 2670.

### Hardware-only failures

1. **The engine probe's texture-pack draw check fails on the console** (Radical `work/vita-console/probes/20261130-155908-console/log.txt`). In each of the 16 variants, 1 of 211-276 draws didn't go to a page, so 349 to 184,666 pixels differ. Every other probe check passed: SceShaccCg, the GXM device, the asset database on the staged data, the game's shaders, the synthetic texture-pack cases, the atlas decode, the frame, BlitCopy, CRT, RGBA4444, BC1, audio, and 600 frames at 59.9 fps (CPU work p50 6.48 ms). Diagnosis: the check opens T2D's pack with no budget and draws source 0. Its first frame needs page 834, 4096x4096, 32 MiB as RGBA 4444 and so a CDRAM block of its own. GXM couldn't get one (`out of CDRAM memory for 32768 KiB`) while the check's own targets held CDRAM: the console has 90 MiB for this against Vita3K's 106. The page's draws fall back to the source, whose 64 MiB decode doesn't fit either, so they get the default texture. This is the check harness, not the game: the game never decodes a source, its auto budget stays inside CDRAM, and its runs had 0 failed allocations. A fix belongs in Radical's check (a reference in LPDDR, or the check under a budget). Not done here.
2. **Clocks** (above): an app runs at 333/111 MHz unless it asks. Fixed in Radical `vita/console-run-fixes`.
3. **Page reads on the card** were slow, and read-ahead's reads competed with the main thread's. Since format 7 the pages are read from one open file, and the worker gives way to the main thread's reads ("One container", above).
