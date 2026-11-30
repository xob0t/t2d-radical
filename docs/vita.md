# T2D's own code on the PS Vita (milestone 4)

T2D's recovered code, built by Radical's Vita target (Radical's `docs/vita-game.md`, xob0t/radical#25), ran on Vita3K on 2026-11-30. On the way to its title menu it ran:
- `Main.main()`;
- the attract sequence and its sound effects;
- the title music.

Since 2026-11-30 it draws textured, from the texture pack (docs/atlas-repack.md) staged next to its data: the title screen, the menus, the opening and level 1 (Desert Town), which an input script on the Vita's pad plays (below, "Textured, with the texture pack"). Before, the twelve 4096² atlases didn't fit and everything drew untextured. Nothing has run on a console.

## Build and run

```
python -I scripts/vita/build.py                     # recover .. vpk, the texture pack if missing, then staging; ~15 min from scratch
python -I scripts/vita/build.py --no-stage vpk      # after a Radical change: the VPK only (~2 min incremental)
python -I scripts/vita/build.py --run --frames 2400 --seconds 360 --env RADICAL_FIXED_DT=1 --env RADICAL_RENDER_SHOT=1200,2399
python -I scripts/vita/build.py --run --frames 4000 --seconds 480 --clear-saves --input scripts/input/t2d-vita-level1.txt \
    --env RADICAL_FIXED_DT=1 --env RADICAL_RENDER_SHOT=1050,2600,2800,3350,3850
python -I coverage/vita_save_test.py                # the save round trip, two runs (~7 min)
```

- **Order.** `scripts/vita/build.py` builds (below), then builds the texture pack if `work/texture-pack/rgba4444/manifest.bin` isn't there (`tools/atlas-repack/pack.py`, RGBA 4444; it reads the recover stage's output, so it comes after the build), then stages. `--no-stage` skips the last two, `--no-texture-pack` the pack (the staged one stays as it is).
- **Staging.** `scripts/vita/stage_data.py`:
  - Radical's ownership check (Valve's `steam_api64.dll`, Steam build 24040403);
  - then `Terminator 2D NO FATE_Data` without `il2cpp_data` and `Plugins` to green's `ux0:radical-data/t2d/Data` (the pack's `vita.data`), with Radical's schemas;
  - then the texture pack to `ux0:radical-data/t2d/texture-pack` (the folder of the pack's `vita.texture_pack`): the manifest and exactly the pages it lists, nothing else. Each page must be a regular file in the manifest's folder with the manifest's size and SHA-256, and the pack's `report.json` must name the build the ownership check passed; otherwise nothing of the pack is sent. 1,759 files, 625 MiB. `--texture-pack <manifest>` stages another, `--no-texture-pack` none.
  - It writes only inside `ux0:radical-data/t2d/` (the pack's `vita.data` and `vita.texture_pack` must be there) and `ux0:radical-data/typetrees`.
  - Each staged folder is a link to a version folder (`Data.v-<digest>`). A new version is unpacked into a folder of its own, checked on green against the manifest sent with it (every name, size and SHA-256, and no other file), and then put in place by renaming a new link over the old one, under a lock on green per folder (Radical's `vita.py` `remote_lock`). A run never sees half a copy; the version before stays for a run still reading it.
  - It sends nothing that is already there unchanged (the version's `.radical-stage` record), so later builds don't resend the 551 MB.
- **Building.** `recovered/build.py --arch armv7`: Radical's pipeline with this pack. The VPK is `work/recovered-build/armv7/vpk/radical_vita_game.vpk`, title `TNFR00001` (the pack's `vita` section). Its `radical-game.txt` names the texture pack, `ux0:radical-data/t2d/texture-pack/manifest.bin` (the pack's `vita.texture_pack`), which Radical's host opens before the first scene. `--arch` and `--game` are the wrapper's: any spelling of them after `--` is refused, and `--game` goes to both the staging and the build.
- **Application.platform** is `WindowsPlayer` on the Vita too, by the pack's `vita.platform`: the recovered code is the PC build's, and its menus, input and saves are the Windows player's.
- **Running.** `--run` uses Radical's `tools/recovered/vita_emu.sh`: Vita3K instance 44, under the `vita3k-44` lock and green's lock on the title. `--input <script>` drives it, `--clear-saves` starts with no saves. It fails unless the game ended this run with exit 0 after every frame. Results go to `work/vita/emu/<run>/`:
  - `radical.log`, `icall-report.txt` and `frames.tsv` (one row a frame: work time, draws, the texture pack's residency, loads and evictions, the heaps; Radical's `tools/frames.py` summarizes it);
  - `shot-<frame>-backbuffer.png` and `-cam_rt.png`;
  - Vita3K's `vita3k.log`.
- **Versions.** `scripts/locate.py` needs Radical's `vita_target` API 3 (the `vita` section's `texture_pack`; xob0t/radical PR from branch `vita/texture-pack-host`).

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

**Page loads at first draw.** A page is read, hashed and uploaded on the frame that first draws it. The worst frames were the attract sequence's start (frame 1091: 26 pages, 42.3 ms of loading, a 57.7 ms frame), the cut from the opening into the level (frame 1520: 6 pages, 39.6 ms, a 42.2 ms frame) and the Level 1 card (frame 2670: 5 pages, 32.2 ms). That is one to three missed vsyncs at scene changes, and nothing while playing (at most 2 loads, 10.8 ms, in a frame that still made 16.6 ms). SHA-256 is about 83% of the load time. Not implemented here; the proposal (Radical's `docs/texture-pack.md`, "What's left"): the manifest names this pack's scene-set page groups, which `tools/atlas-repack/pack.py` already makes, and the first draw from a group loads its other pages on a background thread, so the main thread only uploads. The console's timings are still to be measured: Vita3K's CPU and file reads are faster.

**Input on the Vita.** The PC scripts press keys, and the Vita has no keyboard: the recovered InControl reads none there (`recovered/incontrol/Keys.cs`). `scripts/input/t2d-vita-level1.txt` plays `t2d-level1-pause.txt`'s route on joystick 1, "PS Vita", in the PSP2 layout: Cross for Return and jump, Square to shoot, Start to pause, the d-pad's axes for the arrows. Two things differ from PC:
- Start skips the opening cutscene; Cross doesn't. With Cross the cutscene played to frame ~3250 and the later presses fell inside it.
- The level's opening dialogue and the Level 1 card come later than on PC, so the card's Cross is at 2650 and play starts at 3100.

The first try reached nothing: Radical's Vita host polled the real pad every frame after the script and overwrote its buttons. That is fixed in Radical (its `docs/vita-game.md`): with a script, the pad and the touch panel stay off, as on PC.

**Still open:** loading pages ahead (above); a run on a console; the other 18 levels' working sets on the Vita. By `docs/atlas-repack.md`'s static figures they need 41 to 112 MiB of pages as RGBA 4444; those over the 80 MiB budget would evict. A run draws less than the static figure: level 1 took 31 MiB here, against 47 MiB static.
