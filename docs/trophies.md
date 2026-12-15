# PS Vita Native Trophies (`TNFR00001_00`)

Terminator 2D: NO FATE on Radical ships a clean-room, 33-trophy PS Vita trophy pack (`TROPHY.TRP`, NP communication ID `TNFR00001_00`, Sony `"large"` policy, version `01.00`, 1,035 points) localized across all 13 PS Vita languages present in the game's `resources.assets`.

Both the CLI Vita build (`scripts/vita/build.py` and `recovered/build.py --arch armv7`) and the [Browser VPK Builder](../web/) generate `TROPHY.TRP` locally from your own verified PC copy of the game and pack it at `app0:sce_sys/trophy/TNFR00001_00/TROPHY.TRP`. No game assets, icons, or `TROPHY.TRP` binaries are stored in this repository or in release base bundles.

## Console Requirements & PSN Caution

- **NoTrpDrm required on retail PS Vita hardware:** Homebrew `TROPHY.TRP` packs are unsigned (each SFM begins with the standard 320-character `<!--Sce-Np-Trophy-Signature: ...-->` placeholder). On a retail PS Vita, install the **NoTrpDrm** taiHEN plugin under `*main` in `ur0:tai/config.txt` to allow `SceNpTrophy` to register the trophy set and show native system popups.
  - Without NoTrpDrm, Radical's trophy runtime (`runtime/core/trophy_vita.cpp`) detects signature verification failure or setup dialog timeout, cleanly disables native trophies for that session, and lets the game continue normally using T2D's built-in achievement banners.
  - On Vita3K, native trophy setup works without NoTrpDrm.
- **Local-only — do not sync to PSN:** `TNFR00001_00` is a custom homebrew NP communication ID matching title ID `TNFR00001`. Radical explicitly rejects retail `NPWR*` communication IDs in both `tools/web-builder/trp.py` and `runtime/core/trophy_vita.cpp` to protect retail PlayStation trophy databases. Homebrew trophies are strictly local to the console and **cannot** be synced to PSN; do not attempt to sync them with a PSN account.

## Trophy Set Mapping (33 Trophies, 1,035 pts)

Sony `"large"` policy requires a point total in `[950, 1050]` (Gold = 90, Silver = 30, Bronze = 15, Platinum = 0):

- **1 Platinum** (0 pts) + **5 Gold** (450 pts) + **12 Silver** (360 pts) + **15 Bronze** (225 pts) = **1,035 pts**
- Trophy `000` (`NO FATE`, `pid="-1"`) is the Platinum trophy; `SceNpTrophy` awards it automatically when trophies `001`–`032` (`pid="000"`) are all unlocked.
- T2D achievement index `i` (`0..31`) maps directly to PS Vita trophy ID `i + 1` (`001..032`).

| Trophy ID | T2D Index | Grade | Pts | Name (`TROP.SFM`) | Description (`TROP.SFM`) |
|---|---|---|---|---|---|
| `000` | — | Platinum (`P`) | 0 | NO FATE | Unlock all other trophies. |
| `001` | `0` | Silver (`S`) | 30 | SPARE DYSON | COMPLETE THE 'SPARE DYSON' ROUTE |
| `002` | `1` | Silver (`S`) | 30 | SARAH KILLS DYSON | COMPLETE THE 'SARAH KILLS DYSON' ROUTE |
| `003` | `2` | Silver (`S`) | 30 | TERMINATOR KILLS DYSON | COMPLETE THE 'TERMINATOR KILLS DYSON' ROUTE |
| `004` | `3` | Bronze (`B`) | 15 | 25 CHAIN | ATTAIN A 25 CHAIN |
| `005` | `4` | Bronze (`B`) | 15 | 50 CHAIN | ATTAIN A 50 CHAIN |
| `006` | `5` | Silver (`S`) | 30 | 100 CHAIN | ATTAIN A 100 CHAIN |
| `007` | `6` | Silver (`S`) | 30 | COMPLETE STORY HARD | COMPLETE ANY ROUTE ON 'HARD' DIFFICULTY |
| `008` | `7` | Gold (`G`) | 90 | COMPLETE STORY VERY HARD | COMPLETE ANY ROUTE ON 'VERY HARD' DIFFICULTY |
| `009` | `8` | Gold (`G`) | 90 | COMPLETE STORY HARD S | COMPLETE ANY ROUTE ON 'HARD' DIFFICULTY WITH AN 'S' RANK |
| `010` | `9` | Bronze (`B`) | 15 | KICK IN THE DOOR! | KICK A DOOR OPEN TAKING OUT 3 OR MORE ENEMIES |
| `011` | `10` | Bronze (`B`) | 15 | LASER FOCUS | CLEAR DESERT TOWN USING ONLY AIMED SHOTS |
| `012` | `11` | Silver (`S`) | 30 | MAN'S BEST FRIEND | COMPLETE STORY MODE WITHOUT KILLING DOG ENEMIES |
| `013` | `12` | Bronze (`B`) | 15 | STING LIKE A BEE | TAKE OUT 50 ENEMIES WITH THE MELEE ATTACK |
| `014` | `13` | Silver (`S`) | 30 | SKYNET SECRET FINDER | COLLECT ALL OF THE HIDDEN SKYNET CONTINUES |
| `015` | `14` | Bronze (`B`) | 15 | SPEED DEMON | COLLECT ALL SPEED UP ICONS ON TRUCK CHASE |
| `016` | `15` | Silver (`S`) | 30 | STEALTH NINJA | MAKE IT THROUGH THE HOSPITAL WITHOUT BEING DETECTED |
| `017` | `16` | Bronze (`B`) | 15 | MASTER OF UNLOCKING | UNLOCK EVERY DOOR IN THE HOSPITAL ON FIRST ATTEMPT |
| `018` | `17` | Silver (`S`) | 30 | YOU'RE NOT THE BOSS OF ME | KILL ALL BOSSES IN BOSS RUSH MODE |
| `019` | `18` | Bronze (`B`) | 15 | A CRACKING GOOD TIME | PERFORM 10 T-800 HEADBUTTS |
| `020` | `19` | Bronze (`B`) | 15 | WATCH THE PAINTJOB | AVOID ALL OBSTACLES ON FREEWAY CHASE |
| `021` | `20` | Bronze (`B`) | 15 | I'LL BE BACK | USE A CONTINUE ON A BOSS FIGHT |
| `022` | `21` | Bronze (`B`) | 15 | GET SWOLE | MAX OUT THE ENERGY HEALTH BAR |
| `023` | `22` | Bronze (`B`) | 15 | BAD TO THE BONE | PUNCH THE BIKER BAR JUKEBOX |
| `024` | `23` | Bronze (`B`) | 15 | EASY MONEY | COMPLETE STORY MODE ON EASY |
| `025` | `24` | Bronze (`B`) | 15 | HUNTER-KILLER | KILL EVERY ENEMY IN FUTURE WAR 1 |
| `026` | `25` | Bronze (`B`) | 15 | PARKOUR!!! | SLIDE UNDERNEATH EVERY OPEN DOOR IN THE RESEARCH LAB |
| `027` | `26` | Silver (`S`) | 30 | NO PIPEBOMBS | GET THROUGH BOSS RUSH WITHOUT USING A PIPEBOMB |
| `028` | `27` | Silver (`S`) | 30 | TERMINATOR | KILL 250 ENEMIES IN INFINITE MODE |
| `029` | `28` | Gold (`G`) | 90 | MOTHER OF THE FUTURE | COMPLETE MOTHER OF THE FUTURE MODE |
| `030` | `29` | Gold (`G`) | 90 | SPEEDRUNNER | COMPLETE ARCADE MODE IN UNDER 15 MINUTES |
| `031` | `30` | Gold (`G`) | 90 | S RANK | ACHIEVE AN 'S' RANK ON EVERY LEVEL |
| `032` | `31` | Silver (`S`) | 30 | FIND ASSAULT RIFLES | FIND THE THREE HIDDEN ASSAULT RIFLES |

## Localization (13 PS Vita Languages)

`tools/t2d_trophies.py` extracts `achievement_title_0..31` and `achievement_desc_0..31` from all 13 `text_*` `TextAsset` tables in `resources.assets` and writes the default `TROP.SFM` (English) plus 13 localized `TROP_XX.SFM` files matching `SceSystemParamLang`:

| Vita Code | TRP File | `resources.assets` `TextAsset` | Language |
|---|---|---|---|
| `00` | `TROP_00.SFM` | `text_jp` | Japanese |
| `01` | `TROP_01.SFM` | `text_en` | English (US) |
| `02` | `TROP_02.SFM` | `text_fr` | French |
| `03` | `TROP_03.SFM` | `text_es` | Spanish |
| `04` | `TROP_04.SFM` | `text_de` | German |
| `05` | `TROP_05.SFM` | `text_it` | Italian |
| `06` | `TROP_06.SFM` | `text_nl` | Dutch |
| `08` | `TROP_08.SFM` | `text_ru` | Russian |
| `09` | `TROP_09.SFM` | `text_kr` | Korean |
| `10` | `TROP_10.SFM` | `text_cnt` | Traditional Chinese |
| `11` | `TROP_11.SFM` | `text_cns` | Simplified Chinese |
| `16` | `TROP_16.SFM` | `text_pl` | Polish |
| `17` | `TROP_17.SFM` | `text_bpt` | Brazilian Portuguese |

`normalize_text()` cleans T2D's bitmap-font quirks before packing into XML:
- Restores stylized lowercase `'a'` glyphs used by T2D's pixel font (`TERMINaTOR` → `TERMINATOR`, `NO FaTE` → `NO FATE`, `JUDGMENT DaY` → `JUDGMENT DAY`, `EXTERMINaDOR` → `EXTERMINADOR`, `ТЕРМИНaТОР` → `ТЕРМИНАТОР`).
- Replaces German/Polish bitmap-font quote codepoints (`U+017E` `ž`, `U+017C` `ż`) with ASCII `"` quotes.
- Joins wrapped `\n` lines with spaces for space-delimited languages and without spaces for Japanese/Chinese (`text_jp`, `text_cns`, `text_cnt`), except between adjacent ASCII alphanumeric tokens.
- Enforces Sony Vita SFM limits (`name` ≤ 127 UTF-8 bytes single-line, `detail` ≤ 1,023 UTF-8 bytes, `title-name` ≤ 127 bytes, signature comment header without an `<?xml ...?>` declaration).

## Icons & Asset Extraction

All 34 PNGs inside `TROPHY.TRP` (49 total entries with `TROPCONF.SFM`, `TROP.SFM`, and 13 `TROP_XX.SFM`) are rendered from T2D's own `TexturePack*` sprites:

- **`ICON0.PNG` (320×176 RGBA PNG):** Trophy-set banner composed from `IMAGE_TITLE_BACKGROUND_TOP`, `IMAGE_TITLE_BACKGROUND_BOTTOM`, and `IMAGE_TITLE_FIRE`, with a bottom dark fade and shadowed `IMAGE_T2D_NO_FATE_LOGO`.
- **`TROP000.PNG` (240×240 RGBA PNG):** Platinum icon composed from `IMAGE_HIGH_T800_ARRAY_3` cropped to 224×224 inside an 8px metallic platinum/chrome bezel.
- **`TROP001.PNG`–`TROP032.PNG` (240×240 RGBA PNG):** Each 32×32 achievement sprite scaled by exact 7× `NEAREST` (224×224) and centered inside an 8px metallic frame tinted by grade (Gold, Silver, Bronze).
- **Row-57 alias note:** `resolve_trophy_rows()` always resolves achievement icons via `frametable['constants']['IMAGE_TROPHY_ARRAY_0..31'] -> by_row[row]`, never by `im['name']`, because achievement 21 (row 57) is aliased as `"IMAGE_DOT_LARGE"` in `frametable.json.gz`.

## Runtime Hooks (`recovered/passes/Platform.cs`)

`recovered/passes/Platform.cs` (`RunTrophies`) wires T2D's managed achievement logic to Radical's generic `Radical.Trophy::Unlock(System.Int32)` internal call (implemented in Radical's `runtime/core/trophy_vita.cpp` on a background worker thread, no-op on PC):

1. **Guarded helper (`Achievements.UnlockVitaTrophy(int achievement)`):** Checks `0 <= achievement < 32` and invokes `Radical.Trophy.Unlock(achievement + 1)` inside `try { ... } catch (object) { }`, so PC runs and older Radical builds without the icall are completely unaffected.
2. **Live unlock hook (`Achievements.unlock(int, int)`):** Injected immediately after `SaveStats.setAchievementUnlocked(...)` commits (past T2D's `Game.mode == 8` guard and already-unlocked check).
3. **Save-load catch-up sync (`SaveStats.loadStats()`):** Before every `ret`, checks the boolean return value on the stack (`dup; brfalse ret; call SaveStats.SyncVitaTrophies`) and replays every `true` entry in `SaveStats.sti.achievementUnlocked[0..31]` through `Achievements.UnlockVitaTrophy`. Returning `false` or encountering a `null` `SaveStats.sti` / `achievementUnlocked` array is safely skipped.
4. **Runtime opt-out:** Set `RADICAL_TROPHIES=0` to skip `SceNpTrophy` initialization at launch (`RADICAL_TROPHY_SETUP_TIMEOUT=<seconds>` adjusts the setup dialog watchdog; default 15 s).

## CLI & Browser Web Builder Usage

### Automatic during Vita VPK builds

Both Vita build entry points generate and inject `TROPHY.TRP` automatically when building an `armv7` VPK:

```sh
# Full Vita build + texture pack + staging (generates work/trophies/TROPHY.TRP automatically)
python -I scripts/vita/build.py

# Direct recovered pipeline Vita VPK build (also auto-generates work/trophies/TROPHY.TRP)
python -I recovered/build.py --arch armv7 --backend dn2cpp vpk

# Export work/trophies/TROPHY.TRP alone without running the pipeline
python -I recovered/build.py --export-trophies [--game "<T2D folder>"]

# Opt out or supply a custom TROPHY.TRP
python -I scripts/vita/build.py --no-trophies
python -I recovered/build.py --arch armv7 --backend dn2cpp --no-trophies vpk
python -I recovered/build.py --arch armv7 --backend dn2cpp --vita-trophy TNFR00001_00=path/to/TROPHY.TRP vpk
```

When `scripts/vita/build.py` invokes `recovered/build.py`, it passes `--vita-trophy` (or `--no-trophies`), so `recovered/build.py` never double-generates the archive.

### Standalone CLI (`tools/t2d_trophies.py`)

```sh
# Build work/trophies/TROPHY.TRP (optionally inject into an existing VPK)
python -I tools/t2d_trophies.py build [--game "<T2D folder>"] [--out work/trophies/TROPHY.TRP] [--pack-vpk path/to/game.vpk]

# Verify TRP v2 container, SHA-1, 33 trophies, 13 localized SFMs, PNG dimensions, distinct icons, and psp2pubcmd
python -I tools/t2d_trophies.py verify [work/trophies/TROPHY.TRP] [--no-pubcmd]

# Inspect or extract all 49 entries from a TROPHY.TRP archive
python -I tools/t2d_trophies.py dump work/trophies/TROPHY.TRP [--extract work/trophies/dump]
```

### Browser VPK Builder (`web/`)

`web/builder.py` (running in Pyodide via `web/worker.js`) extracts the 32 trophy icons during the single-pass texture atlas decode, calls `t2d_trophies.build_trophy_pack(...)`, and `web/app.js` streams `TROPHY.TRP` into `sce_sys/trophy/TNFR00001_00/TROPHY.TRP` inside `Terminator2D.vpk`. `tools/t2d_trophies.py` keeps its top-level imports strictly Pyodide-safe (stdlib + NumPy + Pillow + Radical's `livearea`/`trp` + `t2d_livearea`, deferring CLI-only imports inside CLI functions).

## Verification Checklist

1. **Unit tests (no game install or SDK required):**
   ```sh
   python -I -m unittest discover -s recovered/tests -v
   ```
   Covers `Platform.cs` IL hooks (`test_platform.py`), Pyodide-safe imports, `verify`/`dump`/`build` CLI, `recovered/build.py` trophy wiring and zero double-generation (`test_trophies.py`, `test_vita_build.py`), and browser builder end-to-end packaging plus zero `.trp`/`.png` leakage into `web/base/` (`test_web_builder.py`).
2. **TRP archive verification:**
   ```sh
   python -I tools/t2d_trophies.py verify work/trophies/TROPHY.TRP
   ```
   Verifies TRP v2 header & SHA-1, `TNFR00001_00` `<npcommid>`, 33 trophies (1P/5G/12S/15B = 1,035 pts), signature placeholder headers, all 13 localized SFMs (`TROP_00.SFM`–`TROP_17.SFM`), `ICON0.PNG` (320×176), 33 distinct 240×240 trophy PNGs, and — when installed — Sony's `psp2pubcmd.exe file_verify --iformat psp2_trp` (allowing only `TROPCONF.SFM: Not signed.`).
3. **Hardware / Vita3K checks:**
   - First launch registers `TNFR00001_00` via `SceNpTrophySetupDialog` without `NP-8435-0`.
   - Earning an achievement triggers a native Vita trophy popup off the render thread with no frame drop.
   - Loading an existing save with prior achievements triggers catch-up unlock sync.
   - Launching without NoTrpDrm disables native trophies cleanly and keeps T2D's built-in banners working.
