# T2D's own code on the PS Vita (milestone 4)

T2D's recovered code, built by Radical's Vita target (Radical's `docs/vita-game.md`, xob0t/radical#25), ran on Vita3K on 2026-11-30. On the way to its title menu it ran:
- `Main.main()`;
- the attract sequence and its sound effects;
- the title music.

The title screen's layout is drawn, but untextured: the twelve 4096² atlases don't fit without the texture pack. Nothing has run on a console.

## Build and run

```
python -I scripts/vita/build.py                     # stage data, then recover .. vpk; ~15 min from scratch
python -I scripts/vita/build.py --no-stage vpk      # after a Radical change: the VPK only (~2 min incremental)
python -I scripts/vita/build.py --run --frames 2400 --seconds 300 --env RADICAL_RENDER_SHOT=60,600,1200,1800,2399
```

- **Staging.** `scripts/vita/build.py` first runs `scripts/vita/stage_data.py`:
  - Radical's ownership check (Valve's `steam_api64.dll`, Steam build 24040403);
  - then `Terminator 2D NO FATE_Data` without `il2cpp_data` and `Plugins` to green's `ux0:radical-data/t2d/Data` (the pack's `vita.data`), with Radical's schemas.
  - It sends nothing that is already there unchanged (a `.radical-stage` SHA-256 record on green), so later builds don't resend the 551 MB.
- **Building.** Then `recovered/build.py --arch armv7`: Radical's pipeline with this pack. The VPK is `work/recovered-build/armv7/vpk/radical_vita_game.vpk`, title `TNFR00001` (the pack's `vita` section).
- **Running.** `--run` uses Radical's `tools/recovered/vita_emu.sh`: Vita3K instance 44, under the `vita3k-44` lock. Results go to `work/vita/emu/<run>/`:
  - `radical.log` and `icall-report.txt`;
  - `shot-<frame>-backbuffer.png` and `-cam_rt.png`;
  - Vita3K's `vita3k.log`.
- **Versions.** `scripts/locate.py` now also needs Radical's `vita_target` API (1).

## How far it gets

Run `work/vita/emu/20261130-055407-i44` (2400 frames, no texture pack):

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
2. **Open: the atlases don't fit.**
   - `LoadImage` of the first 4096² pack worked: 64 MiB in CDRAM.
   - The other eleven failed ("did not decode as PNG or JPEG"). A decode needs two 64 MiB buffers in the C heap at once, beside the uploaded first atlas.
   - So the sprites draw untextured. This is the texture pack's job (radical#22, t2d-radical#2).
3. **Open: saves.** The class libraries make `ux0:data/radical/<product>/Terminator_SaveStats.dat` relative to `app0:`, so `File.Exists` and writes miss (Radical's `docs/vita-game.md`, "Open"). The game starts with defaults.
4. Harmless, the same as on PC: `File.Exists` on `Resources/audio/**.wav` loose files, which don't exist.

## With the texture pack

Radical's game host has no texture-pack option on main yet. To try it, a local test branch was used: this Radical branch with the texture-pack review branch's local head merged in (`de529ca`, not pushed), and the host reading `RADICAL_TEXTURE_PACK`. Nothing from that test is in either PR. Run `work/vita/emu-atlas/20261130-053309-i44`:
- **The pack works where it is there.** The pack opened: 12 sources, 25,952 frames, 1,758 pages, 624 MiB as RGBA4444. All twelve `LoadImage` calls became stand-ins served from pages, so the 768 MiB of decodes never happened. Frame rate and memory stayed as above.
- **The title's pages weren't staged.** The copy staged on green (by the texture-pack work, `ux0:radical-data/texture-pack`) holds 134 of the 1,758 pages, the probe's subset (`stage.sh` without `--all`). The pages the attract and title scenes need (p009, p1435, p1439, p1463, p1471, p1491, ...) aren't there. Those draws fell back to decoding their source, which fails for the same memory reason.
- **The full staging wasn't run here.** That folder and the repack tool belong to the texture-pack work in progress, so this run didn't re-stage it.
- **Next step:** once radical#22 and t2d-radical#2 land, stage the full pack (`stage.sh --all`) and rerun with `RADICAL_TEXTURE_PACK=ux0:radical-data/texture-pack/manifest.bin`.
