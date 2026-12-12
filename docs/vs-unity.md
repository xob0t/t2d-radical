# T2D on the PS Vita: Radical against Unity's own player

Measured on 2026-12-12 on one retail PS Vita, under its lock, with the screen on. Both ports hold 60 fps where both
run, so this compares what each leaves free: CPU load per core, memory, and load times. The numbers are reported as
measured, including where Unity does better and where Radical fails.

**In short**

- **CPU, at the same CPU clock (333 MHz).** On the title menu the three app cores add up to 48–65% under Radical and
  103–131% under Unity. In level 1 (Desert Town) it is 68–69% against 100–102%: the busiest core is at 25–29% under
  Radical and 51–52% under Unity. Radical's main thread works 4.4 ms of each 16.7 ms frame in Desert Town and 3.7 ms on the menu.
- **fps.** Both show 60.0 fps at the display in the menu and in Desert Town. In the attract cutscene Unity drops to
  32–49 fps while it loads its 930 sound clips in the background. Radical shows 60 fps there.
- **Start-up.** The first frame is on screen 6.5–7.8 s after the launch under Radical and 17.7–18.4 s under Unity.
- **Memory.** On the title menu Radical leaves about 240 MiB of main memory free to the game, against Unity's 191–195
  MB (the two are read differently, see [Memory](#memory)).
- **Install size.** Radical's install is about 588 MiB (the PC data as it ships, plus a 27 MiB texture pack); Unity's
  is 917 MiB (a 334 MiB VPK).
- **Where Unity wins: the two heaviest scenes measured.** Radical **hangs** in Cyberdyne Factory (level 12) and in the
  title menu's idle demo (map 10): a 32 MiB texture page doesn't fit Radical's 64 MiB video-memory budget, and every
  frame then takes 6.6 s. Unity plays both at 60 fps. It keeps 110–120 MB of texture pages resident there, with the
  pages that don't fit in video memory moved to main memory ([below](#where-radical-fails)).

## The two builds

| | Unity port | Radical port |
|---|---|---|
| Repo | `xob0t/t2d-no-fate-vita` at `c0f095b`, its prebuilt `builds/t2d-2018.2.19f1-vita.vpk` (installed copy hash-checked against it) | this repo at `0b6a6de` (main), Radical `3ebf043` (main, with #572), dn2cpp `1ecfcb0` + Radical's patch, `--precompile-shaders` |
| Engine | Unity 2018.2.19f1 PS Vita player, IL2CPP | Radical, dn2cpp AOT, Boehm GC (incremental, 3 ms slices) |
| Game code | T2D's code recovered with Rewind, repaired, downgraded to 2018.2 | the same recovered code, Radical's repair rules and IL passes |
| Title | `TNOF00001` | `TNFR00001` |
| Game data | Steam build 24040403 (Unity 6000.0.60f1), re-exported to a 2018.2 project | Steam build 24040403, the shipped `_Data` read as is |
| Clocks the port sets | CPU 333, GPU 166, crossbar 166 MHz (Unity's `psp2PowerMode` 2; read back by vitacompanion's `perf`) | CPU 444, GPU 222, crossbar 166 MHz; `RADICAL_VITA_CLOCKS=system` leaves the system's 333/111/111 |
| SFO memory attributes | `ATTRIBUTE2` 0xC | `ATTRIBUTE2` 0xC |

Both use Steam build 24040403. The Unity port's doctor pins its `GameAssembly.dll` hash, and Radical's build identity
check pins the same build. So the game's code and assets come from the same release. The Unity port rebuilds the data
into its own files (textures, audio, scenes). Radical reads the shipped files and puts a texture pack beside them.

## The ports' Vita work, side by side

| | Unity port | Radical port |
|---|---|---|
| Atlases | Twelve 4096² atlases repacked at build time into 1024² RGBA 4444 pages grouped by scene, plus 22 large power-of-two textures. A scene's pages are loaded at its start, and the next scene's ahead of time. The budget follows free video memory, and pages that don't fit go to main memory. | The same grouping (the packer is adapted from the Unity port), written as a texture pack: 1,758 RGBA 4444 torus pages, LZ4-compressed in one 26 MiB file. Pages are read ahead. The budget is 64 MiB **in video memory only**. |
| Sprites | `SpriteBatch`: no per-frame meshes; one dynamic mesh, a draw per run of sprites that share a texture | the same rules (R7–R10, adapted from the Unity port) feeding `Radical.QuadBatch` |
| Shaders | the game's three D3D11 shaders rewritten for 2018.2 | the game's D3D11 programs, translated to GXP at build time (`--precompile-shaders`) |
| CRT option | the game's own (two NormalShader passes) | the same; off in both runs (same `SaveSettings`) |
| Audio | effects re-encoded to in-memory HEVAG (mono/32 kHz where little is lost), music and ambience streamed; the 930 clips are loaded asynchronously during the first ~25 s | the shipped clips as they are: PCM16 effects and Vorbis music, all streamed from the data file with read-ahead (each played clip's first 32 KiB kept) |
| GC | Boehm, stops the world (2018.2 has no incremental mode), a collection at each scene change | Boehm, incremental with 3 ms slices |
| Fixed step | the game's 1/60 s | the game's 1/60 s |
| Menu fixes | the achievements cursor search rewritten, `saturateImage` dropped | `saturateImage` dropped (R10) |

### Aligned for this measurement

- **Clocks.** The Unity port runs at CPU 333 MHz and GPU 166 MHz. Radical's only matching option is
  `RADICAL_VITA_CLOCKS=system`: CPU 333 MHz and GPU 111 MHz. So the CPUs are equal, and Radical's GPU runs at two
  thirds of Unity's. Every Radical figure below is at 333/111 MHz unless marked. At its own 444/222 MHz it would only do
  better.
- **Settings.** Both runs load the same `Terminator_SaveSettings.dat`, the Unity player's own copy (CRT filter off, the
  same volumes). Each port's sandbox gets it before every run: the Unity port's `test/` folder and run.py's sandbox. The
  players' own saves were not touched.
- **Screen.** On for both, with Radical's `--screen on`. Radical's black-screen mode was not used.

### Differences left

- **How level 1 is reached.** Unity's test launches read the player's story progress, which leads Story Mode straight
  to Cyberdyne Factory. So for Desert Town the Unity runs use the port's arcade warp (`-t2d-set` at the mission
  briefing: the level-select list, entry 0 = Desert Town). The Radical runs play Story Mode from a fresh `SaveStats`
  (No Problemo, opening skipped, briefing, controls screen). The level, its map and its pages are the same. The menus
  before it differ.
- **Input.** Each port is driven by its own tools, with the same pattern from the moment the level starts. Unity uses
  vitacompanion button presses on a wall-clock schedule that waits for log lines. Radical uses its pad input script,
  frame-timed. The pattern: hold right for 50 s, Square every second, Cross every fourth second. Enemy behaviour and
  deaths are not the same in both. The Unity runs lost a life once or twice each (one respawn took a 296 ms frame). Radical's frames show no respawn longer than 23 ms.
- **Probes.** Unity's heartbeat log (`-t2d-heartbeat 2`) and Radical's `frames.tsv` cost a little in each engine. The
  vitacompanion `perf` poll (once a second for the first minute, then every 2 s) runs the same way for both.

## Method

- **Console.** One retail PS Vita, its own lock taken for each batch and released between batches.
  Other agents used the console between the batches. The Unity VPK was already installed and matched the prebuilt
  build byte for byte (`eboot.bin`, data). It is left installed.
- **Runs, interleaved.**
  - Title route, no input: Unity U, U, R, R, R, U (three of each with figures; one more Radical run hung, see below).
  - Desert Town: R, U, R, R, U, U (three of each).
  - Cyberdyne Factory: one run each. Unity plays it; Radical hangs.
  - Screenshots came from one run per side, at the same game time. Those runs are left out of the fps figures (a
    screenshot stalls a frame).
- **Game time.** Both engines run the game's own timeline: splash, logo, attract cutscene, title menu at 26.2 s, idle
  demo at 53.7 s. Windows are taken in game time, counted from the first frame after frame 0. Under Unity that is the
  port log's `T2D_BOOT frame 1`. Under Radical it is the sum of `frame_ms` capped at 1/3 s, as Unity caps
  `deltaTime`. The perf poll's clock is tied to game time by the first sample that shows the app drawing, the same rule
  for both.
  - attract cutscene: game time 14–25 s;
  - title menu: 28–42 s (Unity starts loading the idle demo's pages at 31.6 s), and 27–31 s before that;
  - Desert Town: 46–90 s (Unity) and 55–100 s (Radical): 44–45 s of the input pattern from shortly after it starts.
- **Instruments.**
  - CPU load per core, fps at the display and the clocks: vitacompanion's `perf`. Both engines are read the same way.
    Core 3 runs the system and vitacompanion, about 17–23% under both. "App cores" is the sum of cores 0–2.
  - Frame times: Unity's heartbeat (fps, p50, p90 and the worst frame per 2 s window) and Radical's `frames.tsv`.
    These are each engine's own counters.
  - Main-thread work per frame: Radical's `work_ms − gpu_wait_ms`. Unity's port has no such counter, and neither
    runs uncapped without changing behaviour, so there is no uncapped figure for either.
  - Free memory: Unity's `PSVita.Diagnostics` (LPDDR, CDRAM, PHYSCONT), logged by the port's heartbeat, against
    Radical's kernel free memory and heap counters.

## CPU load

Cores 0–3 from `perf`, mean over the window, then the range over runs. App cores = cores 0+1+2.

| Scene | | core 0 | core 1 | core 2 | core 3 (system) | app cores | display fps |
|---|---|---|---|---|---|---|---|
| Attract cutscene | Unity | 40–59% | 17–24% | 37–51% | 21–22% | 108–120% | 32–49 |
| | Radical | 13–17% | 23–30% | 47–52% | 18–19% | 87–93% | 59.5–60.0 |
| Title menu, before the idle demo's pages | Unity | 46–49% | 31–33% | 26–36% | 22–23% | 103–118% | 57.0–58.5 |
| | Radical | 14–19% | 14–28% | 13–17% | 16–19% | 48–58% | 60.0 |
| Title menu, whole | Unity | 63–66% | 33–34% | 29–33% | 22–23% | 128–131% | 59.1–59.4 |
| | Radical | 14–17% | 24–25% | 18–23% | 17–18% | 58–65% | 59.7–60.0 |
| Desert Town, playing | Unity | 51–52% | 28–29% | 21–22% | 21% | 100–102% | 60.0 |
| | Radical | 14–15% | 25–28% | 25–29% | 18% | 68–69% | 60.0 |

- **Unity's attract figures include its sound loading.** The port loads all 930 clips asynchronously behind the
  splash, the logo and the attract cutscene, and finishes 19–23 s in. Its frames there are slow (p50 19–25 ms) by
  design. Radical streams its clips, so it has no such load.
- **"Whole" includes Unity's prefetch.** In the late part of the title menu, Unity's port loads the idle demo's pages
  ahead of time (up to 66 MB). Radical doesn't load them before the demo. The "before" row leaves that out.
- **The busiest core** is the main thread in both engines. That is core 0 for Unity and core 2 or 1 for Radical, which
  also runs its audio threads on another core.

Radical's own main-thread work per frame (`work_ms − gpu_wait_ms`) and frame intervals, three runs each:

| Scene | busy p50 | busy p90 | frame p50 | frame p99 | worst frame | frames over 20 ms |
|---|---|---|---|---|---|---|
| Attract cutscene (up to 107 draws) | 11.4 ms | 11.6–12.1 ms | 16.7 ms | 17.5–19.0 ms | 74–81 ms | 5–6 of 657 |
| Title menu (37 draws) | 3.7 ms | 3.9 ms | 16.7 ms | 17.1 ms | 22.5 ms | 2 of 840 |
| Desert Town (26–39 draws) | 4.4 ms | 4.7 ms | 16.7 ms | 17.2–17.5 ms | 21–23 ms | 3–6 of 2,700 |

Unity's own frame figures (heartbeat, three runs each):

| Scene | fps | frame p50 | worst p90 of a 2 s window | worst frame |
|---|---|---|---|---|
| Attract cutscene | 33–47 | 18.7–24.9 ms | 53–70 ms | 89–173 ms |
| Title menu | 59.6–59.7 | 16.7 ms | 18.8–19.1 ms | 100–108 ms |
| Desert Town | 59.5–59.9 | 16.7 ms | 17.3 ms | 18 ms; 296 ms at a respawn |

## Start-up and loads

| | Unity | Radical |
|---|---|---|
| Launch → first app frame at the display (`perf`, 1 s polls) | 17.7–18.4 s | 6.5–7.8 s |
| Process start → the game's first frame done (each engine's log) | 5.72–5.76 s (frame 0 alone is 5.3 s) | 4.03–4.15 s (frame 0 alone is 1.46 s) |
| Launch → title menu, no input (the game's 26.2 s of splash, logo and attract after its first frame) | about 44 s | about 34 s |
| Frames over 100 ms from the first frame to the title menu | many: 100–230 ms in the logo, attract and menu while the clips load | none; the worst after frame 1 is 78–81 ms |
| Into Desert Town | the briefing's Start to the level: under 1 s (the port loads the level's pages during the briefing, which the script waits on for 14 s) | the level card to play: frames of at most 71–74 ms at the card and 127–129 ms when the level's music starts |

The first-frame difference is mostly before either engine's first line of code. Unity's player process starts about
11–12 s after the launch (40 MB `eboot.bin` plus a 28 MB `il2CppAssemblies.suprx`). Radical's starts about 3 s after
(a 9 MB eboot). Under Radical, frame 0 includes the game's whole set-up.

## Memory

The engines report memory in different ways, so each column says what it reads. Unity's `GetFreeMemoryLPDDR` is the
main memory still free to the app. Radical reserves its 192 MiB C heap when it starts, so its kernel free memory stays
flat (108–110 MiB). Its "free to the game" is therefore derived: kernel free plus the part of the C heap reservation
not taken.

| Scene | Unity: main memory free (MB) | Radical: kernel free + unused C heap (MiB) | Unity: managed heap | Radical: C heap used / GC heap |
|---|---|---|---|---|
| Attract cutscene | 195–206 | 108 + (192 − 53…58) = 242–247 | 19.5–19.7 MB | 50–56 / 9.6 MiB |
| Title menu | 191–195 | 108 + (192 − 57…60) = 240–243 | 19.7–20.6 MB | 51–53 / 9.6 MiB |
| Desert Town | 194–195 | 108 + (192 − 78…83) = 217–222 | 20.3–21.1 MB | 63–67 / 12.7 MiB |
| Cyberdyne Factory | 147 | hangs | 20.8–21.0 MB | |
| Idle demo, map 10 | 136 | hangs | 20.8–20.9 MB | |

Texture pages resident, RGBA 4444 in both ports:

| Scene | Unity pages | Unity free video memory | Radical pages | Radical video memory in use (GXM) |
|---|---|---|---|---|
| Attract cutscene | 24 MB | 56.5 MB | 4.9–10.4 MiB | 8.6–14.1 MiB |
| Title menu | 18–22 MB (66 MB with the demo's prefetch) | 52.5–58.5 MB | 16.4–16.5 MiB | 20.1–20.2 MiB |
| Desert Town | 36 MB | 44.5 MB | 29.3–30.8 MiB | 33.0–34.5 MiB |
| Cyberdyne Factory | 110–120 MB (part in main memory) | 18.5 MB | over budget, hangs | |

At its first line the Unity player has 253 MB of main memory free. Radical has 133 MiB free from the kernel plus its
192 MiB heap, 325 MiB in all. The difference is code: Unity's 68 MB of player and assemblies against Radical's 25 MiB
text segment. Most of the rest goes to Unity's own allocator.

## Install size

| | Unity | Radical |
|---|---|---|
| VPK | 334 MiB | 9.2 MiB (eboot, shaders, LiveArea), data staged beside it; the browser builder's self-contained VPK holds both |
| Installed | 917 MiB (29 files; textures 514 MiB `resources.assets.resS`, audio 317 MiB `resources.resource`) | about 588 MiB: 9.5 MiB app, 550.9 MiB of the game's own `_Data` (12 files), 26.7 MiB texture pack, 1.1 MiB schemas |

## Where Radical fails

Two of the four scenes measured don't play under Radical. Both fail the same way:

- **Cyberdyne Factory** (level 12), through Story Mode from the Unity player's progress, the same saves on both. Unity
  plays it at 59.9 fps (p90 17.2–17.5 ms, worst frame 18.3 ms). Its pages take 110 MB, 40 of them in main memory, and
  its cores run at 68/34/26/22%.
- **The title menu's idle demo** (map 10, about 27 s after the menu appears with no input). Unity plays it at 59.9 fps
  with 118 MB of pages and 136 MB of main memory free. Its main thread is the busiest of any scene measured: core 0 at
  86%.

Under Radical (`frames.tsv` and `radical.log`):

- `texture-pack page 1275 (32.0 MiB) loads over the 64.0 MiB budget: 32.5–40.2 MiB resident are pinned`;
- then, every frame, `sceKernelAllocMemBlock(32768 KiB)` fails in video memory (0x80024309);
- the fallback allocates and frees a 64 MiB main-memory block, 1.09 s each time;
- every frame takes 6.6 s, and the display shows 0–2 fps until the run's time limit.

Page 1275 is one of the pack's oversize 4096² pages (32 MiB as RGBA 4444). The budget is video memory only. The Unity
port, faced with the same pages, moves what doesn't fit to main memory and keeps 60 fps. This is a Radical texture-pack
residency problem and has nothing to do with clocks or this measurement. It also means T2D on Radical can't yet be
called playable from start to finish on the Vita. The console runs until now covered the title and Desert Town only.

## Fidelity

The side-by-side sheet (attached to the pull request) shows the attract cutscene at game time 22.3 s and the title menu
at 34.3 s, from each port's own capture (Unity's `-t2d-shot`, Radical's `RADICAL_RENDER_SHOT`).
The two draw the same: the same art, colours and menu. Radical's menu also hides the PC-only items (`Platform.cs`).
The T-800's head is further up in Radical's attract frame. The same moment in game time is a few frames apart between
the two captures (Unity's screenshot stalls a frame for 0.6 s), not a drawing difference.
The third row is Desert Town during play, at different points of the input pattern (Unity 36 s in, Radical 20 s in). In both the player is still near the saloon at the level's start, because the pattern doesn't get far. The art and HUD are the same. Unity shows the tutorial's "JUMP UP" prompt and Radical shows the lives icon: the Unity run is arcade mode and the Radical run is story mode.

## Verdict

Where both ports run, Radical does the same work with clearly less CPU:

- On the title menu and in Desert Town, Radical's app cores add up to about half to two thirds of Unity's, at the
  same 333 MHz CPU clock and with a slower GPU clock.
- Its first frame is on screen about 11 s sooner.
- It leaves more main memory free.
- Its install is 330 MiB smaller.

Both hold 60 fps there. Radical also holds it in the attract cutscene, where Unity's background sound loading drops it
to 32–49 fps.

Unity is ahead on what matters most for a full port: it plays the heavy scenes. Radical hangs in Cyberdyne Factory
and in the idle demo, and until that is fixed Radical can't claim to run T2D better than Unity on the Vita overall.

**A README claim this supports, as of this measurement:**

> On a PS Vita at the same 333 MHz CPU clock, in the title menu and Desert Town (both at 60 fps in both engines),
> Radical's T2D uses about half to two thirds of the CPU that Unity 2018.2's own Vita player uses for the same port
> (app cores 48–68% against 100–131%), shows its first frame 11 s sooner, and installs 330 MiB smaller. Heavier
> levels such as Cyberdyne Factory don't yet run under Radical on the console.

It doesn't support a general "faster than Unity" claim until the heavy scenes play.

## Reproducing

The comparison's scripts are not in this repo. They live in the measuring checkout's `work/` folder:

- the Unity driver: launch, a timed press schedule that waits for log lines, and the perf poll;
- a wrapper around Radical's `tools/vita-console/run.py game` with the same poll beside it;
- the analysis by game-time window.

Radical's runs used `--screen on --keep-cache --env RADICAL_VITA_CLOCKS=system`. The title runs had 2,650 frames and no
input. The Desert Town runs used `scripts/input/t2d-vita-level1.txt` extended with the 50 s pattern above. The Unity
runs used `-t2d-heartbeat 2`, plus the arcade warp for Desert Town
(`-t2d-set MissionBriefing:...Game.levelNumber=0,...Game.levelIDs=11|13|12|0|4|1|2|3|5|6|7|8|9|14|15|10|16|17|18,...Game.mode=5`).
