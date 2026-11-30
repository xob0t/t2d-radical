# T2D's own code on the PS Vita (milestone 4)

T2D's recovered code, built by Radical's Vita target (Radical's `docs/vita-game.md`, xob0t/radical#25), ran on Vita3K on 2026-11-30. On the way to its title menu it ran:
- `Main.main()`;
- the attract sequence and its sound effects;
- the title music.

Since 2026-11-30 it draws textured, from the texture pack (docs/atlas-repack.md) staged next to its data: the title screen, the menus, the opening and level 1 (Desert Town), which an input script on the Vita's pad plays (below, "Textured, with the texture pack"). Before, the twelve 4096² atlases didn't fit and everything drew untextured. Nothing has run on a console.

## Build and run

```
python -I scripts/vita/build.py                     # recover .. vpk, the texture pack (reused if current), then staging; ~15 min from scratch
python -I scripts/vita/build.py --no-stage vpk      # after a Radical change: the VPK only (~2 min incremental)
python -I scripts/vita/build.py --run --frames 2400 --seconds 360 --env RADICAL_FIXED_DT=1 --env RADICAL_RENDER_SHOT=1200,2399
python -I scripts/vita/build.py --run --frames 4000 --seconds 480 --clear-saves --input scripts/input/t2d-vita-level1.txt \
    --env RADICAL_FIXED_DT=1 --env RADICAL_RENDER_SHOT=1050,2600,2800,3350,3850
python -I coverage/vita_save_test.py                # the save round trip, two runs (~7 min)
```

- **Order.** `scripts/vita/build.py` builds (below), then the texture pack, then stages. `--no-stage` skips the last two, `--no-texture-pack` the pack (the staged one stays as it is).
  - The pack comes from `tools/atlas-repack/pack.py --reuse --radical <the Radical the wrapper took>` (RGBA 4444). It reads the recover stage's output, so it comes after the build. Both use one Radical checkout: `RADICAL_ROOT` (`scripts/locate.py`), passed to the packer explicitly. `RADICAL`, which the packer once read, is a deprecated alias: a warning alone, an error if it names another checkout.
  - The pack in `work/texture-pack/rgba4444` is reused only if its `report.json` records the very inputs of this build:
    - the packer's version;
    - the game build;
    - each source PNG's SHA-256;
    - the recovered `Assembly-CSharp.dll`'s and `scenes.json`'s SHA-256;
    - the declared passes' DXBC and Cg digests;
    - the options.

    The manifest must also be the one the report records, and the read-back check must have passed. Otherwise the pack is built again. Before, any `manifest.bin` there was reused.
- **Staging.** `scripts/vita/stage_data.py`:
  - Radical's ownership check (Valve's `steam_api64.dll`, Steam build 24040403);
  - then `Terminator 2D NO FATE_Data` without `il2cpp_data` and `Plugins` to green's `ux0:radical-data/t2d/Data` (the pack's `vita.data`), with Radical's schemas;
  - then the texture pack to `ux0:radical-data/t2d/texture-pack-f5` (the folder of the pack's `vita.texture_pack`; "One folder per manifest format", below): the manifest and exactly the pages it lists, nothing else. 1,759 files: 26 MiB with LZ4 pages (the default), 625 MiB with `--codec none`. `--texture-pack <manifest>` stages another, `--no-texture-pack` none.
    - The manifest is read once. The pages sent are the ones those bytes list.
    - The pack's `report.json` must record those bytes' SHA-256 (`manifest_sha256`) and name the build the ownership check passed.
    - The manifest file sent must still have that SHA-256, here and on green.
    - The manifest must pass Radical's checks: its `tools/texture-pack/manifest.py` makes every check the engine's parser makes (page names, formats, power-of-two sizes, codecs, frames, groups), so the stager publishes no manifest Radical refuses. Before, it read page sizes and names without them, and would have sent a 3x1 page.
    - The manifest's format must be the folder's (`-f5`: format 5).
    - Each page is checked as Radical checks it before upload: a regular file in the manifest's folder, opened once, its size on that handle the manifest's stored size (an LZ4 page's compressed bytes), its SHA-256 the manifest's, and an LZ4 page's block decoded to exactly the page's texels (with the `lz4` package, which staging an LZ4 pack needs). A block that decodes to fewer bytes is refused. Before, only the size and the SHA-256 were checked, so a block whose digest the manifest declared but that decodes short was sent, and Radical refused it at its first draw.

    Otherwise nothing of the pack is sent, and nothing else either: the pack is checked before the data and the schemas go. Before, the report and the pages were checked against the build and a manifest read at another time.
  - It writes only inside `ux0:radical-data/t2d/` (the pack's `vita.data` and `vita.texture_pack` must be there) and `ux0:radical-data/typetrees`. Before anything is read or sent, it refuses two destinations that would replace each other: the same folder, one inside the other, or one in the other's versions (`Data` and `Data.v-...`). So a `vita.texture_pack` of `ux0:radical-data/t2d/Data/manifest.bin` is an error, not a pack published over the game's data.
  - Each staged folder is a link to a version folder (`Data.v-<digest>`). A new version is unpacked into a folder of its own (`<version>.tmp-<random>`) and checked on green against the manifest sent with it: every name, size and SHA-256, and no other file. Only then is it put in place, by renaming a new link over the old one. A run never sees half a copy.
  - Only that publish (the rename, the link and the cleanup) takes the lock on green per folder (Radical's `vita.py` `remote_lock`). The upload and the check don't, so a run can take its hold while a version uploads. Before, the lock was held through the whole 8-minute upload, and a run that started then waited for it. The cleanup leaves another staging's `.tmp-` folder alone.
  - **Versions in use stay.** After a publish the newest `--keep` versions stay (2 by default), and so does any version a run holds. An older one goes only if an exclusive flock on its `<version>.hold` can be had at once; otherwise the log says `kept ...: a run holds it`.
  - It sends nothing that is already there unchanged (the version's `.radical-stage` record), so later builds don't resend the 551 MB.
- **Building.** `recovered/build.py --arch armv7`: Radical's pipeline with this pack. The VPK is `work/recovered-build/armv7/vpk/radical_vita_game.vpk`, title `TNFR00001` (the pack's `vita` section). Its `radical-game.txt` names the texture pack, `ux0:radical-data/t2d/texture-pack-f5/manifest.bin` (the pack's `vita.texture_pack`), which Radical's host opens before the first scene. `--arch` and `--game` are the wrapper's: any spelling of them after `--` is refused, and `--game` goes to both the staging and the build.
- **Application.platform** is `WindowsPlayer` on the Vita too, by the pack's `vita.platform`: the recovered code is the PC build's, and its menus, input and saves are the Windows player's.
- **Running.** `--run` uses Radical's `tools/recovered/vita_emu.sh`: Vita3K instance 44, under the `vita3k-44` lock and green's lock on the title. `--input <script>` drives it, `--clear-saves` starts with no saves. It fails unless the game ended this run with exit 0 after every frame.
  - **One pack version a run.** Before the run starts, `--run` holds the texture pack's published version (`stage_data.py`, `hold_texture_pack`), in the folder the VPK's own `radical-game.txt` names (not the one the game pack names now, so an older VPK holds the pack of its own format). Under the pack's staging lock it reads which version the link names. It takes a shared flock on that version's `.hold`, held by a process on green that lives as long as the run's ssh session, and releases the staging lock.
  - The host gets that version's own folder and its manifest's SHA-256: `RADICAL_TEXTURE_PACK=ux0:radical-data/t2d/texture-pack-f5.v-<digest>/manifest.bin` and `RADICAL_TEXTURE_PACK_SHA256`. Radical opens only that manifest (its `docs/vita-game.md`).
  - So a pack published during the run neither reaches the run nor deletes the version it reads. Before, the host opened `texture-pack/manifest.bin` through the link, and Vita3K resolved the link again on every page read. A publish mid-run could mix two versions' pages, and its cleanup could delete the version being read.
  - An `--env RADICAL_TEXTURE_PACK=...` of your own takes no hold.

  Results go to `work/vita/emu/<run>/`:
  - `radical.log`, `icall-report.txt` and `frames.tsv` (one row a frame: work time, draws, the texture pack's residency, loads and evictions, the heaps; Radical's `tools/frames.py` summarizes it);
  - `shot-<frame>-backbuffer.png` and `-cam_rt.png`;
  - Vita3K's `vita3k.log`.
- **One folder per manifest format.** A VPK's host reads the manifest formats up to the `texture_pack` API of the Radical it was built from, and refuses a newer one: the run stops at start. An installed VPK keeps the folder its `radical-game.txt` names. So publishing a format 5 pack to the folder a format 4 VPK reads would stop that VPK at its next start (t2d-radical#9's review). The folder names its format instead:
  - The game pack's `vita.texture_pack` is `ux0:radical-data/t2d/texture-pack-f5/manifest.bin`, for the format `tools/atlas-repack/pack.py` writes (5). A test checks that the two agree (`recovered/tests/test_vita_build.py`).
  - `stage_data.py` publishes only a manifest of the folder's format there (`endpoint_format`). Before it reads the game, it refuses a `vita.texture_pack` whose folder names no format (`<name>-f<N>`). A pack of a newer format goes to a folder of its own, with a VPK built to name it.
  - `texture-pack`, the folder of the format 4 VPKs built before this, is never published to again. It keeps the format 4 pack those VPKs read, on green, and on a console once one is staged there.
  - `build.py --run` holds the folder the VPK names, so a VPK built before a format change runs with its own pack.
  - The console (`stage_data.py --console`, t2d-radical#10) has the same destinations as console paths, and the same checks, so the same rule holds there: the format 5 pack goes to `ux0:radical-data/t2d/texture-pack-f5` on the console too, beside whatever `texture-pack` holds.
  - The other choice was to publish only while installing the matching VPK. It wasn't taken: Vita3K instances share green's `ux0:radical-data` and each installs its own VPK, so one publish can't be tied to every VPK that reads the folder. A console run installs its VPK apart from staging, and could find a pack staged since its install.
- **Versions.** `scripts/locate.py` needs Radical's `vita_target` API 4: the `vita` section's `data` and `texture_pack` must be inside `ux0:radical-data/`, where Radical's safe eboots can open them (xob0t/radical#31, branch `vita/gc-thread-stop`; 3 added `texture_pack`, xob0t/radical#26). Holding a version needs #26's host too, which reads `RADICAL_TEXTURE_PACK_SHA256`. The pack is manifest format 5, with page groups and LZ4 page files, so `scripts/vita/build.py` and the packer also need Radical's `texture_pack` API 5 (branch `render/texture-pack-lz4`).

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

Frame times (Vita3K on green, dynarmic on x86 with lavapipe, not console numbers):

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

On Vita3K (green, instance 44, under its lock and the title's), 2026-11-30, with xob0t/radical's `vita/texture-pack-host` branch. The data and the whole RGBA 4444 pack were staged by `scripts/vita/stage_data.py` after the ownership check (Valve's `steam_api64.dll`, valid; Steam build 24040403). Every run passed `vita_emu.sh` (exit 0 after every frame) with 0 managed exceptions.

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

**Frame times** (`frames.tsv`, Radical's `tools/frames.py`). With `RADICAL_FIXED_DT=1` nothing sleeps, so a frame's work includes present's wait for vsync: 16.6 ms is 60 fps. Vita3K on green (dynarmic on x86, lavapipe), not console numbers.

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

**The runs.** All six were on Vita3K on green, instance 44, under its lock and the title's, one at a time, with the VPK built from Radical `render/texture-pack-preload` (a26094d) and this branch. The pack was version `texture-pack.v-0e9807d93fac24b5`, manifest SHA-256 `2eb71c1e95c99b3c...`; its pages are byte-identical to the format 3 pack's. Each pair is the same VPK and the same pack, with loading ahead on (the default, a 32 MiB cap) and off (`RADICAL_TEXTURE_PRELOAD=0`, which is how pages loaded before). Every run passed `vita_emu.sh`: exit 0 after every frame, 0 sources decoded, 0 unusable pages, 0 loads over budget.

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

**The runs.** Four, on Vita3K on green, instance 44, under its lock and the title's, one at a time. The VPK was built from Radical `render/texture-pack-lz4` and this branch, with loading ahead on (the default, 32 MiB). Each pack sat in a folder of its own on green, `ux0:radical-data/t2d/lz4-measure/<codec>`, given to the host with `RADICAL_TEXTURE_PACK` and its manifest's SHA-256, so the published pack other sessions run with wasn't touched. Both packs are format 5 with the same pages: LZ4 (manifest `4d6cfef5...`) and `--codec none` (manifest `07a2e416...`, whose pages are byte-identical to the format 4 version `texture-pack.v-0e9807d93fac24b5`). `RADICAL_TEXTURE_PACK_TRACE=1` logged every load's read, SHA-256 and decode time. Every run passed `vita_emu.sh`: exit 0 after every frame, 0 sources decoded, 0 unusable pages, 0 loads over budget.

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
- **Vita3K, not a console.** Vita3K runs the game's ARM code translated on green's x86 host, which is much faster than the Vita's Cortex-A9 at SHA-256 and LZ4 alike. The ratio between the two packs should carry over; the milliseconds won't. Numbers from the console will come with its T2D run.

**After the review fixes** (t2d-radical#9, xob0t/radical#33). The pack is published to `ux0:radical-data/t2d/texture-pack-f5` ("One folder per manifest format", above): version `texture-pack-f5.v-6887a81141c05311`, manifest `4d6cfef5...`, the same manifest as the LZ4 runs above. The stager checked it first: format 5 for an `-f5` folder, Radical's manifest checks, and every page read once, hashed and decoded to its size. `texture-pack` still holds the format 4 version `texture-pack.v-0e9807d93fac24b5`, untouched. The pack was rebuilt with the pinned `lz4` 4.4.5, and the manifest came out byte-identical. The VPK was built from Radical `render/texture-pack-lz4` with its review fixes, which put the main thread's page reads under the loader's cap (Radical's `docs/texture-pack.md`, "One budget for both threads' reads"). `build.py --run` held the folder the VPK names. Both runs passed `vita_emu.sh`.

| Run (`work/vita/emu/`) | Main-thread loads (time) | Worst main-thread load in a frame | Worst / p99 frame with loads | Worker | Peaks: C heap taken / CDRAM / loader |
|---|---|---|---|---|---|
| title, before `20261130-144604-i44` | 6 (7 ms) | 8.9 ms | 18.0 / 16.8 ms | 68 ms | 142.3 / 20.3 / 30.3 MiB |
| title, after `20261130-155215-i44` | 6 (7 ms) | 8.3 ms | 17.5 / 16.6 ms | 60 ms | 142.3 / 20.3 / 30.3 MiB |
| level 1, before `20261130-145100-i44` | 35 (36 ms) | 9.7 ms | 16.7 / 16.7 ms | 160 ms | 159.8 / 35.0 / 32.0 MiB |
| level 1, after `20261130-155443-i44` | 34 (28 ms) | 9.1 ms | 16.6 / 16.6 ms | 170 ms | 159.7 / 34.8 / 32.0 MiB |

(The `run` and `loading ahead` lines, and frames.tsv from frame 10.) 148 of the level's loads were prepared ahead, both times. In the level, 6 of the 34 main-thread reads had to make room under the cap, dropping 12 prepared pages. No read in progress was waited for, and together the loader and the main thread held at most 32.0 MiB. Before, nothing bounded the two together: the run line's main-thread buffers (at most 2.1 MiB for a page here) came on top of the loader's 32 MiB. The shots match the runs before at title 1200 and 2399 and at level 1050, 2600, 2800 and 3850. Level 3350 differs by the game's state, as in every pair of level runs.

**Still open:** loading pages ahead of a scene's first draw (above); a run on a console, where the read and the hash are slower than on Vita3K and the loader thread competes with the game's for three cores; the other 18 levels' working sets on the Vita. By `docs/atlas-repack.md`'s static figures they need 41 to 112 MiB of pages as RGBA 4444; those over the 80 MiB budget would evict. A run draws less than the static figure: level 1 took 31 MiB here, against 47 MiB static.
