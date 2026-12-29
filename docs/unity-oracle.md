# Level 1 on the Unity Windows player

This local experiment compares the PC gate's `level1` route to an independent Unity renderer and player loop.
It shares the port's recovered game logic, Steam stubs and replacement InControl with the gate.
It cannot detect bugs common to those components. It does not establish parity with the shipped executable.

Use a Windows checkout with a populated x64 recovery workspace, the matching Unity 6000.0.60f1 Editor/Data
tree from the port toolchain, Radical's conformance tools and Pillow. The tool reads the installation from
the game pack and checks the binary and metadata SHA-256 pair against one pinned build and the Rewind
provenance. It does not rebuild or check the freshness of the repair executable, InControl replacement or
other recovered files. Regenerate the port's x64 recovery workspace after changing the game, pack, tools or
repair rules. Use the same workspace as the gate candidate.

Use `--port` to select a separate populated port checkout. Choose a new output directory strictly below
`work/` in either checkout. Run one replay at a time. Do not publish the generated player, DLLs, data,
saves, logs or images.

```powershell
(Get-Process -Id $PID).PriorityClass='Idle'
python -IB tools/unity-oracle/test_oracle.py
python -IB tools/unity-oracle/oracle.py --unity $unityData --radical $radical --out work/oracle-a
python -IB tools/unity-oracle/compare.py work/oracle-a $candidate
```

`$candidate` is an archived Radical gate candidate directory with `cmd.json`, the original input file still
available at the recorded location, and intact `work/run/`, `work/render/` and `work/sandbox/` folders. Use a fresh second output directory to check repeatability.

## What runs

* The only executable used for gameplay is the editor's Windows x64 Mono player. Its data directory is built
  from an explicit list. It excludes the shipped executable, native game code and plug-ins. The player runs
  muted on a private desktop in a kill-on-close job. Batch mode suppresses drawing on this player.
* The game assembly is repaired again from the port's local Rewind output with the Platform pass and Steam
  exclusions. The staging step omits ScenePreload, AtlasFastLoad and SpriteBatch, which require Radical facilities.
  The two remaining host calls return PC and unsupported trophies. Staged Mono libraries expose non-public members
  referenced by recovered inlined code. A store into an unread, unaddressed reference local is replaced by a pop
  because Mono rejects an otherwise unused integer-to-reference assignment in the menu.
* PlayerSettings and app.info use the dedicated `OracleSandbox/T2DOracleLevel1Sandbox` identity so Windows
  reuses one test preference key and LocalLow folder. The replay checks both names and its launch directory
  before resetting those test preferences at startup. Each run has its own `saves/` directory. The game
  cannot change the fixed window resolution or cursor visibility. Input comes from the gate
  script at the replacement InControl's Unity input boundary. No scene, menu or character state is forced.
* The game sees English, matching the archived gate. The player log records the actual host language and the
  replay language. A host-language run on a different locale can change menu text and HUD labels.
* Unity advances at 60 Hz. Unity reports 1 on the first completed render, which is gate frame 0. Both the input
  and capture hooks use that same origin. `unity.tsv` records fixed steps and game fields at end of frame.
  Both the camera texture and the 1920 by 1080 back buffer are read on each checkpoint without resizing.
* The comparison checks the script digest and checkpoint list. It reports changed RGB pixels, pixels with
  any RGB channel differing by more than eight, and mean absolute RGB error on a 0 to 255 scale. It ignores
  alpha and makes no spatial or temporal adjustments. Differences can include timing and game randomness.

## First paired run

The Radical candidate at `fdd4959829` used port `6f41e2ee57`. Two English Unity 6000.0.60f1
runs produced identical gameplay traces. Both recorded the pause from frame 2900. Frame numbers,
fixed steps and the two sandbox saves matched Radical. The comparison rejects a different locale,
incomplete traces, mismatched fixed steps, Radical errors, failed probes or an early quit and reports
each save equality separately.

Both RGB images matched exactly on frames 300, 950, 1950 and 2600. The table counts differing RGB
pixels at the remaining checkpoints. The last column counts places where both Unity runs agree and
Radical differs.

| Frame and target | Radical vs Unity A | Radical vs Unity B | Unity A vs B | Stable in this pair |
|---|---:|---:|---:|---:|
| 2880 camera (398 × 224) | 3 | 3 | 4 | 1 |
| 2880 back buffer (1920 × 1080) | 70 | 70 | 100 | 20 |
| 3050 camera | 3 | 1 | 2 | 1 |
| 3050 back buffer | 75 | 25 | 50 | 25 |

Two Unity runs show some variation. They cannot establish whether the remaining pixels reflect a
repeatable renderer difference or game randomness. The comparison reports the counts without setting
a tolerance or modifying the regression gate.
