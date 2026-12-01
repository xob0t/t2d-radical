using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using Mono.Cecil;
using Mono.Cecil.Cil;

// The scene preload pass: the game's own code names the texture pack groups of the scene it is about to cut to, so
// Radical reads their pages ahead on its loader thread instead of on the main thread at the cut (Radical's
// docs/texture-pack.md, "Groups the game names"; docs/vita.md here, "Scene cuts"). A wrong or late name costs only
// memory and the card's time: what is drawn is decided by the draws alone.
//
// What it adds to Assembly-CSharp:
// - Radical.TexturePack.Preload(string group, int priority), an extern method marked InternalCall. Radical binds it
//   by its full name (its runtime/bindings/radical.cpp); IL2CPP resolves it at its first call, as it does Unity's.
//   Radical takes it on any thread and applies it on its main thread; the hooks ignore what it returns.
// - Radical.ScenePreload, four hooks. Each does all its work, the checks, the name's string and the call, inside one
//   try with a catch of everything, and does nothing once a call has failed (`off`, set in the catch inside a try of
//   its own). A Radical without the icall (MissingMethodException) or any other failure never reaches the game. The
//   class has no static constructor, so calling a hook runs no type initializer outside the try.
//     Next()              Transition.start, once the fade is set up: if Transition.dir is 1 (a fade out to another
//                         App), "app:<Class>" of the App getApp(Transition.nextApp) makes, for now (priority 0). It
//                         reads the two fields Transition.update reads at the cut, not start's arguments. The fade
//                         covers the screen 20 to 40 frames before getApp runs.
//     Level(int levelID)  Game.loadScriptByLevelID: "level:<id>", for now while the App is Game, for later (priority
//                         1) while it is MissionBriefing or LevelControls (the briefing names its level when it
//                         starts, minutes of reading ahead before the level), and not at all elsewhere (the menus
//                         call it for their previews).
//     Map(int map)        GameMap.loadFile: "map:<id>", for now (the level's own start runs for tens of ms after it).
//     Briefing(b)         MissionBriefing.start, at its end: "app:LevelControls", for later, when the briefing will be
//                         followed by the controls tutorial (Game.showTutorials and b.forceControlsExplanation, the
//                         test its skip and controlDown make before Transition.start(33)). The tutorial's first
//                         frame draws pages its fade, 20 frames, is too short to read.
// - The calls, where the game decides (each must match exactly, or the pass fails and writes nothing):
//     Transition.start(int nextApp, int dir, int style): before its last ret, right after its store to nextApp:
//       `ScenePreload.Next()`. Its early ret (a fade already running) is left alone.
//     Game.loadScriptByLevelID(int): at its start, `ScenePreload.Level(levelID)`.
//     GameMap.loadFile(int map, int level): at its start, `ScenePreload.Map(map)`.
//     MissionBriefing.start(): before its one ret, `ScenePreload.Briefing(this)`.
//
// The App table (Apps, Outros, NotGetApp, NoGroup), and how it is checked. Next names the App that getApp(nextApp)
// makes, but the game decides it at the cut, in Transition.update, which hands nextApp to getApp for most ids, 15 for
// 7 (the next level's briefing) and nothing for 0, 6, 10 and 24 (quit; the level's next scene, whose map
// GameMap.loadFile names; the level's own states). Id 30 (CLASS_CUTSCENE) dispatches inside getApp on
// Game.script.levelID (and Game.path for levelIDs 9 and 15) to construct each level's outro cutscene (Outros). Every
// id 0 to 44 must appear in exactly one of Apps, { OutroId }, NotGetApp or NoGroup; any unlisted id fails the pass.
// So every build follows the game's own data flow (Flow, below) rather than matching its code's shape:
//   - Next reads Transition.nextApp and Transition.dir right after Transition.start stores them, so it names what start
//     set up whatever start stores (the game's copies of start's set-up elsewhere aren't hooked: their cuts aren't
//     named, and the log lists them);
//   - Transition.update, run with nextApp = id, for each id 0 to 44: on every path, what it hands getApp. That must
//     be exactly the table's id (15 for 7) on every path that calls getApp, and nothing for 0, 6, 10 and 24. For
//     id 30, Transition.update must also preserve Game.path, Game.script and Script.levelID on every path up to the
//     getApp(30) call. (Game code running on other frames during the fade could still change them before the cut;
//     as with any other late change, a wrong preload hint only costs read-ahead bandwidth, never correctness.)
//   - Transition.getApp, run with that argument: on every path, what it returns. That must be exactly the table's
//     class (newly made) or null. For id 30, Flow tracks the Game.script -> Script.levelID receiver chain (another
//     Script receiver fails the pass), enumerates every Game.path value distinguished by getApp plus a fallback, and
//     checks both every levelID in 0..18 and out-of-range levelIDs (which must return null). At run time, when
//     Game.script is null, ScenePreload.Next() simply skips the preload hint without dereferencing null.
// A changed switch input, a rerouted id or an unlisted id fails the pass. Only Apps the texture pack has a group for
// are preloaded (the scene data's app keys, tools/atlas-repack/pack.py's named groups; BBSplash is the initial App
// created directly in Main.init and never goes through Transition.getApp); Game's scenes are named by Level and Map.
//
// It is one of the game pack's passes (game-pack.json: "passes": ["Platform", "ScenePreload"] on Assembly-CSharp).
// C# 5 and Mono.Cecil 0.10.0-beta6, like the port's tools.
static class ScenePreload
{
    // { nextApp, App class }: the App getApp(nextApp) makes, for each id Transition hands to getApp, whose class has
    // an app: group. 7 is handed to getApp as 15 (Transition.update), so it is listed with 15's class.
    public static readonly object[][] Apps =
    {
        new object[] { 2, "ReefLogo" }, new object[] { 4, "MainMenu" }, new object[] { 7, "MissionBriefing" },
        new object[] { 8, "LevelSelect" }, new object[] { 9, "EndScreen" }, new object[] { 11, "GarageScene" },
        new object[] { 12, "DysonExteriorScene" }, new object[] { 13, "DysonInteriorScene" }, new object[] { 14, "DysonSpared" },
        new object[] { 15, "MissionBriefing" }, new object[] { 16, "ContinueScreen" }, new object[] { 19, "Credits" },
        new object[] { 22, "MusicPlayer" }, new object[] { 23, "HighscoreTable" }, new object[] { 25, "InfiniteModeMenu" },
        new object[] { 26, "BossRushMenu" }, new object[] { 27, "InifiniteOrBossRushSummary" }, new object[] { 33, "LevelControls" },
        new object[] { 34, "DesertTownIntro" }, new object[] { 35, "Database" }, new object[] { 36, "ArcadeEnding" },
        new object[] { 37, "Attract" }, new object[] { 39, "DreamSequence" }, new object[] { 41, "DesertTownSpriteIntro" },
        new object[] { 42, "SteelMillSarahKillsDysonOutro" }, new object[] { 43, "SteelMillMonologue" }, new object[] { 44, "Conclusion" },
    };
    // Transition.CLASS_CUTSCENE (30): getApp(30) switches on Game.script.levelID (0..18) and, for 9 and 15, Game.path.
    // { levelID, path (null: default/any; int: exact Game.path), App class (null: getApp returns null) }.
    public const int OutroId = 30;
    public const int OutroLevels = 19;
    public static readonly object[][] Outros =
    {
        new object[] { 0, null, "FW1Outro" },
        new object[] { 1, null, "T1000IntroCutscene" },
        new object[] { 2, null, "InterrogationCutscene" },
        new object[] { 3, null, "HospitalOutro" },
        new object[] { 4, null, "FW2Outro" },
        new object[] { 5, null, "CyberdyneHQOutro" },
        new object[] { 6, null, "CyberdyneHQOutro" },
        new object[] { 7, null, "CyberdyneHQOutro" },
        new object[] { 8, null, "FreewayChaseOutro" },
        new object[] { 9, -3, "SteelMillMonologue" },
        new object[] { 9, null, "SteelMillOutro" },
        new object[] { 10, null, "SarahSparesDysonEnding" },
        new object[] { 11, null, "DesertTownOutro" },
        new object[] { 12, null, "FactoryOutro" },
        new object[] { 13, null, null },
        new object[] { 14, null, null },
        new object[] { 15, -1, "SarahKillsDysonEnding" },
        new object[] { 15, -3, "FW4Outro" },
        new object[] { 15, null, null },
        new object[] { 16, null, null },
        new object[] { 17, null, null },
        new object[] { 18, null, "T800KillsDysonEnding" },
    };
    // Transition.update's own ids, which never reach getApp (7 reaches getApp(15) and is in Apps).
    public static readonly int[] NotGetApp = { 0, 6, 10, 24 };
    // { nextApp, expected return type under Ns (null: returns null) }: ids Transition.update hands to getApp whose
    // result has no app: group (Game's scenes are named by Level and Map; StartEngagement and CompoundScene have no
    // app: group in scenes.json; the rest return null).
    public static readonly object[][] NoGroup =
    {
        new object[] { 1, null },
        new object[] { 3, null },
        new object[] { 5, "game.Game" },
        new object[] { 17, null },
        new object[] { 18, "StartEngagement" },
        new object[] { 20, null },
        new object[] { 21, null },
        new object[] { 28, "game.Game" },
        new object[] { 29, "game.Game" },
        new object[] { 31, "game.Game" },
        new object[] { 32, null },
        new object[] { 38, "cutscenes.CompoundScene" },
        new object[] { 40, "game.Game" },
    };
    const int Ids = 45;  // nextApp 0 to 44

    const string Ns = "com.bitmapbureau.terminator.";
    const string TransitionType = Ns + "Transition", GameType = Ns + "game.Game", MapType = Ns + "game.GameMap", MainType = Ns + "Main";
    const string ScriptType = Ns + "scripts.Script";
    const string AppNs = Ns + "apps.";
    public const string Icall = "Radical.TexturePack::Preload(System.String,System.Int32)";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition transition = module.GetType(TransitionType), game = module.GetType(GameType), map = module.GetType(MapType);
        TypeDefinition main = module.GetType(MainType), scriptType = module.GetType(ScriptType);
        if (transition == null || game == null || map == null || main == null || scriptType == null)
        {
            errors.Add("scene preload: NO MATCH (Transition, Game, GameMap, Main or Script is missing)");
            return 0;
        }
        MethodDefinition getApp = One(transition, "getApp", 1, errors), start = One(transition, "start", 3, errors);
        MethodDefinition update = One(transition, "update", 0, errors);
        MethodDefinition loadScript = One(game, "loadScriptByLevelID", 1, errors), loadFile = One(map, "loadFile", 2, errors);
        FieldDefinition app = main.Fields.FirstOrDefault(f => f.Name == "app" && f.IsStatic);
        FieldDefinition nextApp = transition.Fields.FirstOrDefault(f => f.Name == "nextApp" && f.IsStatic &&
                                                                         f.FieldType.MetadataType == MetadataType.Int32);
        FieldDefinition dir = transition.Fields.FirstOrDefault(f => f.Name == "dir" && f.IsStatic &&
                                                                     f.FieldType.MetadataType == MetadataType.Int32);
        FieldDefinition gameScript = game.Fields.FirstOrDefault(f => f.Name == "script" && f.IsStatic &&
                                                                     f.FieldType.FullName == scriptType.FullName);
        FieldDefinition gamePath = game.Fields.FirstOrDefault(f => f.Name == "path" && f.IsStatic &&
                                                                   f.FieldType.MetadataType == MetadataType.Int32);
        FieldDefinition scriptLevelId = scriptType.Fields.FirstOrDefault(f => f.Name == "levelID" && !f.IsStatic &&
                                                                              f.FieldType.MetadataType == MetadataType.Int32);
        if (app == null) errors.Add("scene preload: NO MATCH (Main.app)");
        if (nextApp == null || dir == null) errors.Add("scene preload: NO MATCH (static int Transition.nextApp or Transition.dir)");
        if (gameScript == null || gamePath == null || scriptLevelId == null)
            errors.Add("scene preload: NO MATCH (Game.script, Game.path or Script.levelID)");
        if (errors.Count > 0) return 0;
        if (!getApp.IsStatic || !start.IsStatic || !update.IsStatic || !loadScript.IsStatic || !loadFile.IsStatic ||
            start.Parameters.Any(p => p.ParameterType.MetadataType != MetadataType.Int32) ||
            getApp.Parameters[0].ParameterType.MetadataType != MetadataType.Int32 ||
            loadScript.Parameters[0].ParameterType.MetadataType != MetadataType.Int32 ||
            loadFile.Parameters.Any(p => p.ParameterType.MetadataType != MetadataType.Int32) ||
            start.ReturnType.MetadataType != MetadataType.Void || loadFile.ReturnType.MetadataType != MetadataType.Void)
        {
            errors.Add("scene preload: Transition.start, update or getApp, Game.loadScriptByLevelID or GameMap.loadFile changed shape");
            return 0;
        }
        // Level and Map pass their method's first argument, read before the method's own code: it must be the value
        // the method goes on to use, so nothing in it stores to or takes the address of that argument.
        foreach (MethodDefinition m in new[] { loadScript, loadFile })
            if (m.Body.Instructions.Any(i => (i.OpCode.Code == Code.Starg || i.OpCode.Code == Code.Starg_S ||
                                              i.OpCode.Code == Code.Ldarga || i.OpCode.Code == Code.Ldarga_S) &&
                                             ((ParameterDefinition)i.Operand).Index == 0))
                errors.Add("scene preload: " + Repairs.Engine.Name(m) + " stores to or takes the address of its first argument");

        // The App table, checked against the game's data flow.
        string[] names = CheckApps(module, transition, start, update, getApp, nextApp, gameScript, gamePath, scriptLevelId, log, errors);
        if (names == null || errors.Count > 0) return 0;

        // Radical.TexturePack.Preload and Radical.ScenePreload.
        TypeReference str = module.TypeSystem.String, i32 = module.TypeSystem.Int32, voidT = module.TypeSystem.Void;
        var icallType = new TypeDefinition("Radical", "TexturePack",
            TypeAttributes.Public | TypeAttributes.Abstract | TypeAttributes.Sealed | TypeAttributes.BeforeFieldInit, module.TypeSystem.Object);
        var preload = new MethodDefinition("Preload", MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.HideBySig, i32);
        preload.ImplAttributes = MethodImplAttributes.InternalCall | MethodImplAttributes.Managed;
        preload.Parameters.Add(new ParameterDefinition("group", ParameterAttributes.None, str));
        preload.Parameters.Add(new ParameterDefinition("priority", ParameterAttributes.None, i32));
        icallType.Methods.Add(preload);
        module.Types.Add(icallType);
        if (preload.FullName != "System.Int32 Radical.TexturePack::Preload(System.String,System.Int32)")
            errors.Add("scene preload: the icall's signature isn't " + Icall);

        // No static constructor and no field initializer: a hook's call runs no type initializer outside its try.
        var hooks = new TypeDefinition("Radical", "ScenePreload",
            TypeAttributes.Public | TypeAttributes.Abstract | TypeAttributes.Sealed | TypeAttributes.BeforeFieldInit, module.TypeSystem.Object);
        module.Types.Add(hooks);
        var off = new FieldDefinition("off", FieldAttributes.Private | FieldAttributes.Static, module.TypeSystem.Boolean);
        hooks.Fields.Add(off);

        // "<prefix><id>", with the id written by Int32.ToString (an id is never negative here, so no culture's sign).
        var concat = new MethodReference("Concat", str, str) { HasThis = false };
        concat.Parameters.Add(new ParameterDefinition(str));
        concat.Parameters.Add(new ParameterDefinition(str));
        var toString = new MethodReference("ToString", str, i32) { HasThis = true };
        Action<ILProcessor, string> keyOfArg0 = (p, prefix) =>
        {
            p.Emit(OpCodes.Ldstr, prefix);
            p.Emit(OpCodes.Ldarga_S, p.Body.Method.Parameters[0]);
            p.Emit(OpCodes.Call, toString);
            p.Emit(OpCodes.Call, concat);
        };

        // static void Next() { guarded: if (Transition.dir != 1) return; switch (Transition.nextApp) { case k: Preload(name k, 0); case 30: outro(Game.script.levelID, Game.path); } }
        MethodDefinition next = Guarded(hooks, "Next", off, voidT, null, (n, exit) =>
        {
            n.Emit(OpCodes.Ldsfld, dir);
            n.Emit(OpCodes.Ldc_I4_1);
            n.Emit(OpCodes.Bne_Un, exit);
            Instruction call = n.Create(OpCodes.Ldc_I4_0);
            Instruction outroStart = n.Create(OpCodes.Ldsfld, gameScript);
            var targets = new Instruction[Ids];
            var loads = new List<Instruction>();
            for (int k = 0; k < Ids; k++)
            {
                if (k == OutroId) { targets[k] = outroStart; continue; }
                if (names[k] == null) { targets[k] = exit; continue; }
                targets[k] = n.Create(OpCodes.Ldstr, names[k]);
                loads.Add(targets[k]);
            }
            n.Emit(OpCodes.Ldsfld, nextApp);
            n.Emit(OpCodes.Switch, targets);
            n.Emit(OpCodes.Br, exit);
            foreach (Instruction load in loads)
            {
                n.Append(load);
                n.Emit(OpCodes.Br, call);
            }
            // case OutroId (30): dispatch on Game.script.levelID (and Game.path for path-dependent endings).
            // A null Game.script skips the hint safely without dereferencing null.
            n.Append(outroStart);
            n.Emit(OpCodes.Brfalse, exit);
            var outroByLevel = new List<object[]>[OutroLevels];
            for (int lv = 0; lv < OutroLevels; lv++) outroByLevel[lv] = new List<object[]>();
            foreach (object[] row in Outros) outroByLevel[(int)row[0]].Add(row);
            var outroTargets = new Instruction[OutroLevels];
            var outroBlocks = new List<Action<ILProcessor>>();
            for (int lv = 0; lv < OutroLevels; lv++)
            {
                List<object[]> rows = outroByLevel[lv];
                object[] fallback = rows.Single(r => r[1] == null);
                List<object[]> specific = rows.Where(r => r[1] != null).ToList();
                if (specific.Count == 0)
                {
                    if (fallback[2] == null) { outroTargets[lv] = exit; continue; }
                    Instruction ld = n.Create(OpCodes.Ldstr, "app:" + (string)fallback[2]);
                    outroTargets[lv] = ld;
                    outroBlocks.Add(p => { p.Append(ld); p.Emit(OpCodes.Br, call); });
                }
                else
                {
                    Instruction head = n.Create(OpCodes.Nop);
                    outroTargets[lv] = head;
                    List<object[]> specCopy = specific;
                    string defCls = (string)fallback[2];
                    outroBlocks.Add(p =>
                    {
                        p.Append(head);
                        foreach (object[] r in specCopy)
                        {
                            Instruction skip = p.Create(OpCodes.Nop);
                            p.Emit(OpCodes.Ldsfld, gamePath);
                            p.Emit(OpCodes.Ldc_I4, (int)r[1]);
                            p.Emit(OpCodes.Bne_Un, skip);
                            if (r[2] != null)
                            {
                                p.Emit(OpCodes.Ldstr, "app:" + (string)r[2]);
                                p.Emit(OpCodes.Br, call);
                            }
                            else p.Emit(OpCodes.Br, exit);
                            p.Append(skip);
                        }
                        if (defCls != null)
                        {
                            p.Emit(OpCodes.Ldstr, "app:" + defCls);
                            p.Emit(OpCodes.Br, call);
                        }
                        else p.Emit(OpCodes.Br, exit);
                    });
                }
            }
            n.Emit(OpCodes.Ldsfld, gameScript);
            n.Emit(OpCodes.Ldfld, scriptLevelId);
            n.Emit(OpCodes.Switch, outroTargets);
            n.Emit(OpCodes.Br, exit);
            foreach (Action<ILProcessor> emitBlock in outroBlocks) emitBlock(n);
            n.Append(call);
            n.Emit(OpCodes.Call, preload);
            n.Emit(OpCodes.Pop);
        });

        // static void Level(int levelID) { guarded: App a = Main.app; if (a is Game) Preload("level:" + id, 0);
        //   else if (a is MissionBriefing || a is LevelControls) Preload("level:" + id, 1); }
        TypeDefinition briefing = module.GetType(AppNs + "MissionBriefing"), controls = module.GetType(AppNs + "LevelControls");
        if (briefing == null || controls == null)
        {
            errors.Add("scene preload: NO MATCH (MissionBriefing or LevelControls)");
            return 0;
        }
        MethodDefinition level = Guarded(hooks, "Level", off, voidT, new ParameterDefinition("levelID", ParameterAttributes.None, i32), (l, exit) =>
        {
            Instruction now = l.Create(OpCodes.Nop), later = l.Create(OpCodes.Nop), call = l.Create(OpCodes.Call, preload);
            l.Emit(OpCodes.Ldsfld, app);
            l.Emit(OpCodes.Isinst, game);
            l.Emit(OpCodes.Brtrue, now);
            l.Emit(OpCodes.Ldsfld, app);
            l.Emit(OpCodes.Isinst, briefing);
            l.Emit(OpCodes.Brtrue, later);
            l.Emit(OpCodes.Ldsfld, app);
            l.Emit(OpCodes.Isinst, controls);
            l.Emit(OpCodes.Brtrue, later);
            l.Emit(OpCodes.Br, exit);
            l.Append(now);
            keyOfArg0(l, "level:");
            l.Emit(OpCodes.Ldc_I4_0);
            l.Emit(OpCodes.Br, call);
            l.Append(later);
            keyOfArg0(l, "level:");
            l.Emit(OpCodes.Ldc_I4_1);
            l.Append(call);
            l.Emit(OpCodes.Pop);
        });

        // static void Map(int map) { guarded: Preload("map:" + map, 0); }
        MethodDefinition mapHook = Guarded(hooks, "Map", off, voidT, new ParameterDefinition("map", ParameterAttributes.None, i32), (m, exit) =>
        {
            keyOfArg0(m, "map:");
            m.Emit(OpCodes.Ldc_I4_0);
            m.Emit(OpCodes.Call, preload);
            m.Emit(OpCodes.Pop);
        });

        // static void Briefing(MissionBriefing b) { guarded: if (Game.showTutorials && b.forceControlsExplanation) Preload("app:LevelControls", 1); }
        FieldDefinition showTutorials = game.Fields.FirstOrDefault(f => f.Name == "showTutorials" && f.IsStatic &&
                                                                         f.FieldType.MetadataType == MetadataType.Boolean);
        FieldDefinition force = briefing.Fields.FirstOrDefault(f => f.Name == "forceControlsExplanation" && !f.IsStatic &&
                                                                    f.FieldType.MetadataType == MetadataType.Boolean);
        MethodDefinition briefingStart = One(briefing, "start", 0, errors);
        if (showTutorials == null || force == null || briefingStart == null || briefingStart.IsStatic ||
            briefingStart.ReturnType.MetadataType != MetadataType.Void || names[33] != "app:LevelControls")
        {
            errors.Add("scene preload: NO MATCH (Game.showTutorials, MissionBriefing.forceControlsExplanation or instance void .start())");
            return 0;
        }
        MethodDefinition briefingHook = Guarded(hooks, "Briefing", off, voidT, new ParameterDefinition("briefing", ParameterAttributes.None, briefing), (b, exit) =>
        {
            b.Emit(OpCodes.Ldsfld, showTutorials);
            b.Emit(OpCodes.Brfalse, exit);
            b.Emit(OpCodes.Ldarg_0);
            b.Emit(OpCodes.Ldfld, force);
            b.Emit(OpCodes.Brfalse, exit);
            b.Emit(OpCodes.Ldstr, names[33]);
            b.Emit(OpCodes.Ldc_I4_1);
            b.Emit(OpCodes.Call, preload);
            b.Emit(OpCodes.Pop);
        });

        // The calls.
        int sites = 0;
        // Transition.start: before the last instruction, its only ret after the fade is set up, right after the store
        // to nextApp that Next reads.
        {
            IList<Instruction> all = start.Body.Instructions;
            Instruction last = all[all.Count - 1];
            Instruction before = all.Count > 1 ? all[all.Count - 2] : null;
            if (last.OpCode != OpCodes.Ret || before == null || before.OpCode != OpCodes.Stsfld || before.Operand != (object)nextApp ||
                Targeted(start.Body, last))
                errors.Add("scene preload: Transition.start no longer ends with a store to nextApp and a ret that nothing branches to");
            else
            {
                Repairs.Cleanup.LongBranches(start.Body);
                ILProcessor p = start.Body.GetILProcessor();
                p.InsertBefore(last, p.Create(OpCodes.Call, next));
                log.Add("SCENE-PRELOAD " + Repairs.Engine.Name(start) + ": before its last ret, Radical.ScenePreload.Next()");
                sites++;
            }
        }
        Prepend(loadScript, level, log, "Radical.ScenePreload.Level(levelID)");
        sites++;
        Prepend(loadFile, mapHook, log, "Radical.ScenePreload.Map(map)");
        sites++;
        {
            // Before MissionBriefing.start's one ret; what branched to the ret branches to the call.
            Instruction[] rets = briefingStart.Body.Instructions.Where(i => i.OpCode == OpCodes.Ret).ToArray();
            if (rets.Length != 1 || briefingStart.Body.ExceptionHandlers.Count > 0)
                errors.Add("scene preload: MissionBriefing.start has " + rets.Length + " rets, or exception handlers; not 1 and none");
            else
            {
                Repairs.Cleanup.LongBranches(briefingStart.Body);
                ILProcessor p = briefingStart.Body.GetILProcessor();
                Instruction first = p.Create(OpCodes.Ldarg_0);
                foreach (Instruction i in briefingStart.Body.Instructions)
                {
                    if (i.Operand == rets[0]) i.Operand = first;
                    Instruction[] many = i.Operand as Instruction[];
                    if (many != null) for (int k = 0; k < many.Length; k++) if (many[k] == rets[0]) many[k] = first;
                }
                p.InsertBefore(rets[0], first);
                p.InsertBefore(rets[0], p.Create(OpCodes.Call, briefingHook));
                log.Add("SCENE-PRELOAD " + Repairs.Engine.Name(briefingStart) + ": before its ret, Radical.ScenePreload.Briefing(this)");
                sites++;
            }
        }
        foreach (MethodDefinition hook in new[] { next, level, mapHook, briefingHook })
        {
            string bad = GuardedWhole(hook);
            if (bad != null) errors.Add("scene preload: " + Repairs.Engine.Name(hook) + ": " + bad);
        }
        if (hooks.Methods.Any(m => m.IsConstructor && m.IsStatic)) errors.Add("scene preload: Radical.ScenePreload has a static constructor");
        foreach (MethodDefinition changedMethod in new[] { start, loadScript, loadFile, briefingStart, next, level, mapHook, briefingHook })
        {
            string bad = Repairs.StackCheck.Check(changedMethod);
            if (bad != null) errors.Add("scene preload: " + Repairs.Engine.Name(changedMethod) + ": " + bad);
        }
        int outroGroups = Outros.Where(r => r[2] != null).Select(r => (string)r[2]).Distinct().Count();
        log.Add(string.Format("SCENE-PRELOAD Radical.TexturePack::Preload (InternalCall) and Radical.ScenePreload added; {0} App entries + {1} outro cutscenes, " +
                              "checked against Transition.update's and getApp's data flow for ids 0 to {2}",
                              names.Count(n => n != null), outroGroups, Ids - 1));
        return sites;
    }

    // A hook whose whole body is guarded:
    //   try { if (off) leave; <body>; leave; } catch (object) { try { off = true; } catch (object) { } } ret
    // `body` gets the instruction to branch to for an early end (a leave, inside the try).
    static MethodDefinition Guarded(TypeDefinition hooks, string name, FieldDefinition off, TypeReference voidT, ParameterDefinition parameter,
                                    Action<ILProcessor, Instruction> body)
    {
        var m = new MethodDefinition(name, MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.HideBySig, voidT);
        if (parameter != null) m.Parameters.Add(parameter);
        hooks.Methods.Add(m);
        ILProcessor p = m.Body.GetILProcessor();
        Instruction ret = p.Create(OpCodes.Ret);
        Instruction exit = p.Create(OpCodes.Leave, ret);
        Instruction tryStart = p.Create(OpCodes.Ldsfld, off);
        Instruction handler = p.Create(OpCodes.Pop);
        Instruction innerTry = p.Create(OpCodes.Ldc_I4_1);
        Instruction innerHandler = p.Create(OpCodes.Pop);
        Instruction handlerEnd = p.Create(OpCodes.Leave, ret);
        p.Append(tryStart);
        p.Emit(OpCodes.Brtrue, exit);
        body(p, exit);
        p.Append(exit);
        p.Append(handler);
        p.Append(innerTry);
        p.Emit(OpCodes.Stsfld, off);
        p.Emit(OpCodes.Leave, handlerEnd);
        p.Append(innerHandler);
        p.Emit(OpCodes.Leave, handlerEnd);
        p.Append(handlerEnd);
        p.Append(ret);
        TypeReference any = m.Module.TypeSystem.Object;
        // The inner handler first: a nested one comes before the one it is in.
        m.Body.ExceptionHandlers.Add(new ExceptionHandler(ExceptionHandlerType.Catch)
        {
            TryStart = innerTry, TryEnd = innerHandler, HandlerStart = innerHandler, HandlerEnd = handlerEnd, CatchType = any,
        });
        m.Body.ExceptionHandlers.Add(new ExceptionHandler(ExceptionHandlerType.Catch)
        {
            TryStart = tryStart, TryEnd = handler, HandlerStart = handler, HandlerEnd = ret, CatchType = any,
        });
        return m;
    }

    // Null if every instruction of the hook but its final ret is in its outer try or the outer try's handler.
    static string GuardedWhole(MethodDefinition m)
    {
        IList<Instruction> all = m.Body.Instructions;
        ExceptionHandler outer = m.Body.ExceptionHandlers.LastOrDefault();
        if (outer == null || outer.HandlerType != ExceptionHandlerType.Catch || outer.CatchType.FullName != "System.Object")
            return "its body isn't in a try that catches everything";
        if (outer.TryStart != all[0] || outer.TryEnd != outer.HandlerStart || outer.HandlerEnd != all[all.Count - 1] ||
            all[all.Count - 1].OpCode != OpCodes.Ret || all.Take(all.Count - 1).Any(i => i.OpCode == OpCodes.Ret))
            return "an instruction outside its try and handler, other than its final ret";
        return null;
    }

    static void Prepend(MethodDefinition target, MethodDefinition hook, List<string> log, string what)
    {
        // Widen short branches before inserting; InsertBefore keeps `first`'s identity, so any backward branch (loop)
        // or exception handler (TryStart) targeting instruction 0 still targets the original first instruction, not
        // the guarded hook.
        Repairs.Cleanup.LongBranches(target.Body);
        ILProcessor p = target.Body.GetILProcessor();
        Instruction first = target.Body.Instructions[0];
        p.InsertBefore(first, p.Create(OpCodes.Ldarg_0));
        p.InsertBefore(first, p.Create(OpCodes.Call, hook));
        log.Add("SCENE-PRELOAD " + Repairs.Engine.Name(target) + ": at its start, " + what);
    }

    static MethodDefinition One(TypeDefinition type, string name, int parameters, List<string> errors)
    {
        MethodDefinition[] found = type.Methods.Where(m => m.Name == name && m.Parameters.Count == parameters && m.HasBody).ToArray();
        if (found.Length != 1)
        {
            errors.Add(string.Format("scene preload: {0}::{1} with {2} parameters: {3} matches, not 1", type.FullName, name, parameters, found.Length));
            return null;
        }
        return found[0];
    }

    static bool Targeted(MethodBody body, Instruction target)
    {
        foreach (Instruction i in body.Instructions)
        {
            if (i.Operand == target) return true;
            Instruction[] many = i.Operand as Instruction[];
            if (many != null && many.Contains(target)) return true;
        }
        return body.ExceptionHandlers.Any(h => h.TryStart == target || h.TryEnd == target || h.HandlerStart == target ||
                                               h.HandlerEnd == target || h.FilterStart == target);
    }

    // External (non-Assembly-CSharp) calls known not to write Assembly-CSharp fields, invoke callbacks/delegates,
    // reflect, or dispatch virtually into Assembly-CSharp overrides. Every other external call is treated as clobbering
    // tracked fields (fail-closed). Kept strictly to the calls reached on Transition.update's path to getApp plus
    // common pure BCL primitives.
    static readonly HashSet<string> PureExternalCalls = new HashSet<string>(StringComparer.Ordinal)
    {
        // Pure BCL primitives (no callbacks, no reflection, no virtual dispatch into game types).
        "System.Void System.Object::.ctor()",
        "System.Int64 System.BitConverter::DoubleToInt64Bits(System.Double)",
        "System.Int32 System.Array::get_Length()",
        "System.Int32 System.Array::IndexOfImpl<System.Int32>(!!0[],!!0,System.Int32,System.Int32)",
        "System.Type System.Type::GetTypeFromHandle(System.RuntimeTypeHandle)",
        "System.Object System.Runtime.Serialization.FormatterServices::GetUninitializedObject(System.Type)",
        "System.Void System.ArgumentNullException::.ctor(System.String)",
        "System.Void System.NotSupportedException::.ctor(System.String)",
        // Native UnityEngine value-type constructors, rendering/texture/mesh/GL state, and null helper (Menu.reset / ColorTransform).
        "System.Void UnityEngine.Color::.ctor(System.Single,System.Single,System.Single,System.Single)",
        "System.Void UnityEngine.Vector2::.ctor(System.Single,System.Single)",
        "System.Void UnityEngine.Vector3::.ctor(System.Single,System.Single)",
        "System.IntPtr UnityEngine.Object::GetCachedPtr()",
        "System.Void UnityEngine.Bindings.ThrowHelper::ThrowNullReferenceException(System.Object)",
        "System.Boolean UnityEngine.Material::SetPass(System.Int32)",
        "System.Int32 UnityEngine.Texture::get_height()",
        "System.Int32 UnityEngine.Texture::get_width()",
        "System.Void UnityEngine.Texture::set_filterMode(UnityEngine.FilterMode)",
        "System.Void UnityEngine.Texture::set_wrapMode(UnityEngine.TextureWrapMode)",
        "System.Void UnityEngine.GL::Begin(System.Int32)",
        "System.Void UnityEngine.GL::End()",
        "System.Void UnityEngine.GL::GLClear_Injected(System.Boolean,System.Boolean,UnityEngine.Color&,System.Single)",
        "System.Void UnityEngine.Mesh::.ctor()",
        "System.Void UnityEngine.Mesh::MarkDynamic()",
        "System.Void UnityEngine.Mesh::RecalculateNormals(UnityEngine.Rendering.MeshUpdateFlags)",
        "System.Void UnityEngine.Mesh::set_triangles(System.Int32[])",
        "System.Void UnityEngine.Mesh::set_uv(UnityEngine.Vector2[])",
        "System.Void UnityEngine.Mesh::set_vertices(UnityEngine.Vector3[])",
        "System.Void UnityEngine.RenderTexture::.ctor(System.Int32,System.Int32,System.Int32,UnityEngine.RenderTextureFormat)",
        "UnityEngine.RenderTexture UnityEngine.RenderTexture::get_active()",
        "System.Void UnityEngine.RenderTexture::set_active(UnityEngine.RenderTexture)",
        "System.Void UnityEngine.RenderTexture::set_useMipMap_Injected(System.IntPtr,System.Boolean)",
        // Replacement InControl vibration helper (Controls.vibrateController).
        "InControl.InputDevice InControl.PlayerActionSet::get_Device()",
        "System.Void InControl.InputDevice::Vibrate(System.Single,System.Single)",
    };

    // Builds a field-write checker over `module`: returns true if calling `callee` (or any method it transitively
    // calls, including virtual overrides in `module`) may write to or take the address of `fieldFullName`.
    // Unknown, unresolved, interface, bodyless, and non-allowlisted external calls fail closed (return true).
    static Func<MethodReference, string, bool> BuildMayWrite(ModuleDefinition module)
    {
        var allTypes = module.GetTypes().ToList();
        var overrides = new Dictionary<MethodDefinition, List<MethodDefinition>>();
        var cache = new Dictionary<string, bool>(StringComparer.Ordinal);

        Func<TypeDefinition, TypeDefinition, bool> isSubType = (sub, bas) =>
        {
            for (TypeDefinition cur = sub; cur != null; )
            {
                if (cur == bas) return true;
                TypeReference b = cur.BaseType;
                cur = (b != null && b.Scope == module) ? b.Resolve() : null;
            }
            return false;
        };

        Func<MethodDefinition, MethodDefinition, bool> sameSig = (a, b) =>
            a.Name == b.Name && a.Parameters.Count == b.Parameters.Count &&
            a.ReturnType.FullName == b.ReturnType.FullName &&
            a.Parameters.Select(p => p.ParameterType.FullName).SequenceEqual(b.Parameters.Select(p => p.ParameterType.FullName));

        Func<MethodDefinition, List<MethodDefinition>> getOverrides = def =>
        {
            List<MethodDefinition> list;
            if (overrides.TryGetValue(def, out list)) return list;
            list = new List<MethodDefinition> { def };
            if (def.IsVirtual && !def.IsFinal)
            {
                foreach (TypeDefinition t in allTypes)
                {
                    if (t == def.DeclaringType || !isSubType(t, def.DeclaringType)) continue;
                    foreach (MethodDefinition m in t.Methods)
                        if (m.IsVirtual && sameSig(m, def)) list.Add(m);
                }
            }
            overrides[def] = list;
            return list;
        };

        return (callee, fieldFullName) =>
        {
            string key = callee.FullName + "|" + fieldFullName;
            bool cached;
            if (cache.TryGetValue(key, out cached)) return cached;
            if (callee.DeclaringType.Scope != module)
            {
                bool extClobber = !PureExternalCalls.Contains(callee.FullName);
                cache[key] = extClobber;
                return extClobber;
            }
            MethodDefinition root = callee.Resolve();
            if (root == null || root.DeclaringType.IsInterface) { cache[key] = true; return true; }
            bool result = false;
            var seen = new HashSet<MethodDefinition>();
            var queue = new Queue<MethodDefinition>();
            foreach (MethodDefinition target in getOverrides(root))
                if (seen.Add(target)) queue.Enqueue(target);
            while (queue.Count > 0 && !result)
            {
                MethodDefinition cur = queue.Dequeue();
                if (!cur.HasBody) { result = true; break; }
                foreach (Instruction ins in cur.Body.Instructions)
                {
                    Code code = ins.OpCode.Code;
                    if (code == Code.Stsfld || code == Code.Ldsflda || code == Code.Stfld || code == Code.Ldflda)
                    {
                        var fr = ins.Operand as FieldReference;
                        if (fr != null && fr.FullName == fieldFullName) { result = true; break; }
                    }
                    else if (code == Code.Calli)
                    {
                        result = true;
                        break;
                    }
                    else if (code == Code.Call || code == Code.Callvirt || code == Code.Newobj)
                    {
                        var mr = ins.Operand as MethodReference;
                        if (mr == null) { result = true; break; }
                        if (mr.DeclaringType.Scope != module)
                        {
                            if (!PureExternalCalls.Contains(mr.FullName)) { result = true; break; }
                            continue;
                        }
                        MethodDefinition sub = mr.Resolve();
                        if (sub == null || sub.DeclaringType.IsInterface) { result = true; break; }
                        foreach (MethodDefinition target in getOverrides(sub))
                            if (seen.Add(target)) queue.Enqueue(target);
                    }
                }
            }
            cache[key] = result;
            return result;
        };
    }

    static bool MatchesClass(ModuleDefinition module, string actual, string cls, List<string> errors)
    {
        if (cls == null) return actual == "null";
        string a = AppNs + cls, c = Ns + "cutscenes." + cls;
        if (actual != a && actual != c) return false;
        if (module.GetType(actual) == null) errors.Add("scene preload: no class " + actual);
        return true;
    }

    // The App table against the game's data flow (the file's header). Returns names[id] = "app:<Class>", or null.
    static string[] CheckApps(ModuleDefinition module, TypeDefinition transition, MethodDefinition start, MethodDefinition update,
                              MethodDefinition getApp, FieldDefinition nextApp, FieldDefinition gameScript, FieldDefinition gamePath,
                              FieldDefinition scriptLevelId, List<string> log, List<string> errors)
    {
        // Other stores to Transition.nextApp: the game's copies of start's fade set-up (MainMenu's menu items, the
        // high score table, a demo's end). Their cuts aren't named; a later one only makes start's name wrong, which
        // costs memory, as a second start does.
        var others = new SortedSet<string>();
        foreach (TypeDefinition t in module.GetTypes())
            foreach (MethodDefinition m in t.Methods.Where(m => m.HasBody && m != start))
                if (m.Body.Instructions.Any(i => (i.OpCode.Code == Code.Stsfld || i.OpCode.Code == Code.Ldsflda) &&
                                                 Same(i.Operand as FieldReference, nextApp)))
                    others.Add(Repairs.Engine.Name(m));
        log.Add("SCENE-PRELOAD " + others.Count + " other methods store to Transition.nextApp (their cuts aren't named): " + string.Join(", ", others));

        // Exhaustive, disjoint partition of 0..Ids-1 across Apps, { OutroId }, NotGetApp and NoGroup.
        var table = new Dictionary<int, string>();
        var noGroup = new Dictionary<int, string>();
        var notGetApp = new HashSet<int>();
        var allListed = new Dictionary<int, string>();
        Action<int, string> claim = (id, where) =>
        {
            if (id < 0 || id >= Ids) { errors.Add("scene preload: " + where + " id " + id + " is outside 0.." + (Ids - 1)); return; }
            string prev;
            if (allListed.TryGetValue(id, out prev)) errors.Add("scene preload: id " + id + " appears in both " + prev + " and " + where);
            else allListed[id] = where;
        };
        foreach (object[] row in Apps) { int id = (int)row[0]; claim(id, "Apps"); table[id] = (string)row[1]; }
        claim(OutroId, "OutroId");
        foreach (int id in NotGetApp) { claim(id, "NotGetApp"); notGetApp.Add(id); }
        foreach (object[] row in NoGroup) { int id = (int)row[0]; claim(id, "NoGroup"); noGroup[id] = (string)row[1]; }
        for (int id = 0; id < Ids; id++)
            if (!allListed.ContainsKey(id))
                errors.Add("scene preload: nextApp id " + id + " is not listed in Apps, OutroId, NotGetApp or NoGroup");
        if (errors.Count > 0) return null;

        // Validate Outros table structure: every levelID 0..OutroLevels-1 has a default (path == null) row and no duplicate (levelID, path).
        var outroByLevel = new List<object[]>[OutroLevels];
        for (int lv = 0; lv < OutroLevels; lv++) outroByLevel[lv] = new List<object[]>();
        foreach (object[] row in Outros)
        {
            int lv = (int)row[0];
            if (lv < 0 || lv >= OutroLevels) { errors.Add("scene preload: Outros levelID " + lv + " is outside 0.." + (OutroLevels - 1)); continue; }
            if (outroByLevel[lv].Any(r => object.Equals(r[1], row[1])))
                errors.Add("scene preload: duplicate Outros entry for levelID " + lv + " path " + (row[1] ?? "default"));
            else outroByLevel[lv].Add(row);
        }
        for (int lv = 0; lv < OutroLevels; lv++)
            if (!outroByLevel[lv].Any(r => r[1] == null))
                errors.Add("scene preload: Outros has no default row for levelID " + lv);
        if (errors.Count > 0) return null;

        Func<MethodReference, string, bool> mayWrite = BuildMayWrite(module);
        string scriptKey = gameScript.FullName;
        string levelKey = scriptKey + "->" + scriptLevelId.FullName;
        var names = new string[Ids];
        string why;
        for (int id = 0; id < Ids; id++)
        {
            // What update hands getApp, on every path, with nextApp = id.
            // For OutroId (30), also verify Transition.update preserves Game.path, Game.script and Game.script.levelID
            // on every path up to the getApp(30) call.
            var handed = new SortedSet<string>();
            var fields = new Dictionary<string, Flow.Val> { { nextApp.FullName, Flow.Val.Int(id) } };
            bool outroInputClobbered = false;
            if (id == OutroId)
            {
                fields[gamePath.FullName] = Flow.Val.Sym("path", 0);
                fields[scriptKey] = Flow.Val.Ref(scriptKey);
                fields[levelKey] = Flow.Val.Sym("levelID", 0);
            }
            bool ok = Flow.Explore(update, new Flow.Val[0], fields, (call, args, stateFields) =>
            {
                MethodReference r = (MethodReference)call.Operand;
                if (r.Name == "getApp" && r.DeclaringType.FullName == transition.FullName)
                {
                    handed.Add(args[0].Kind == Flow.Kind.Int ? args[0].I.ToString() : "?");
                    if (id == OutroId)
                    {
                        Flow.Val pv, sv, lv;
                        if (!stateFields.TryGetValue(gamePath.FullName, out pv) || pv.Kind != Flow.Kind.Sym || pv.Type != "path" || pv.I != 0 ||
                            !stateFields.TryGetValue(scriptKey, out sv) || sv.Kind != Flow.Kind.Ref || sv.Type != scriptKey ||
                            !stateFields.TryGetValue(levelKey, out lv) || lv.Kind != Flow.Kind.Sym || lv.Type != "levelID" || lv.I != 0)
                            outroInputClobbered = true;
                    }
                }
            }, null, out why, mayWrite);
            if (!ok)
            {
                errors.Add(string.Format("scene preload: Transition.update with nextApp = {0}: {1}", id, why));
                continue;
            }
            if (outroInputClobbered)
            {
                errors.Add(string.Format("scene preload: Transition.update writes or clobbers Game.path, Game.script or Script.levelID before getApp({0})", id));
                continue;
            }
            if (notGetApp.Contains(id))
            {
                if (handed.Count > 0)
                    errors.Add(string.Format("scene preload: Transition.update hands getApp {{{0}}} for nextApp = {1}, not nothing", string.Join(", ", handed), id));
                continue;
            }
            string want = id == 7 ? "15" : id.ToString();
            if (handed.Count != 1 || handed.First() != want)
            {
                errors.Add(string.Format("scene preload: Transition.update hands getApp {{{0}}} for nextApp = {1}, not {{{2}}}",
                                         string.Join(", ", handed), id, want));
                continue;
            }
            int asked = int.Parse(want);
            if (id == OutroId)
            {
                // Verify getApp(30) for every levelID 0..OutroLevels-1 and every Game.path value distinguished by
                // getApp (plus a fallback outside them), tracking the Game.script -> Script.levelID receiver chain.
                for (int lv = 0; lv < OutroLevels; lv++)
                {
                    List<object[]> rows = outroByLevel[lv];
                    object[] fallback = rows.Single(r => r[1] == null);
                    List<object[]> specific = rows.Where(r => r[1] != null).ToList();
                    var expectedAll = new SortedSet<string>();
                    foreach (object[] r in rows)
                    {
                        string rc = (string)r[2];
                        if (rc == null) expectedAll.Add("null");
                        else
                        {
                            string full = module.GetType(Ns + "cutscenes." + rc) != null ? Ns + "cutscenes." + rc : AppNs + rc;
                            expectedAll.Add(full);
                        }
                    }
                    // With Game.path symbolic: union of all returns must match the declared set, and collect every
                    // Game.path value that getApp compares against or switches on.
                    var madeAll = new SortedSet<string>();
                    var pathCandidates = new SortedSet<int>();
                    var fAll = new Dictionary<string, Flow.Val>
                    {
                        { scriptKey, Flow.Val.Ref(scriptKey) },
                        { levelKey, Flow.Val.Int(lv) },
                        { gamePath.FullName, Flow.Val.Sym("path", 0) },
                    };
                    ok = Flow.Explore(getApp, new[] { Flow.Val.Int(asked) }, fAll, null,
                                      v => madeAll.Add(v.Kind == Flow.Kind.Obj ? v.Type : v.Kind == Flow.Kind.Null ? "null" : "?"),
                                      out why, mayWrite, (sym, val) => { if (sym == "path") pathCandidates.Add(val); });
                    if (!ok) { errors.Add(string.Format("scene preload: Transition.getApp({0}) levelID={1}: {2}", asked, lv, why)); continue; }
                    if (!madeAll.SetEquals(expectedAll))
                    {
                        errors.Add(string.Format("scene preload: getApp({0}) levelID={1} returns {{{2}}}, not {{{3}}}",
                                                 asked, lv, string.Join(", ", madeAll), string.Join(", ", expectedAll)));
                        continue;
                    }
                    foreach (object[] r in specific) pathCandidates.Add((int)r[1]);
                    int otherPath = 0;
                    while (pathCandidates.Contains(otherPath)) otherPath++;
                    pathCandidates.Add(otherPath);
                    var specificMap = specific.ToDictionary(r => (int)r[1], r => (string)r[2]);
                    foreach (int pv in pathCandidates)
                    {
                        string expectedCls;
                        if (!specificMap.TryGetValue(pv, out expectedCls)) expectedCls = (string)fallback[2];
                        var madeP = new SortedSet<string>();
                        var fP = new Dictionary<string, Flow.Val>
                        {
                            { scriptKey, Flow.Val.Ref(scriptKey) },
                            { levelKey, Flow.Val.Int(lv) },
                            { gamePath.FullName, Flow.Val.Int(pv) },
                        };
                        ok = Flow.Explore(getApp, new[] { Flow.Val.Int(asked) }, fP, null,
                                          v => madeP.Add(v.Kind == Flow.Kind.Obj ? v.Type : v.Kind == Flow.Kind.Null ? "null" : "?"), out why, mayWrite);
                        if (!ok || madeP.Count != 1 || !MatchesClass(module, madeP.First(), expectedCls, errors))
                            errors.Add(string.Format("scene preload: getApp({0}) levelID={1} path={2} returns {{{3}}}, not {4}",
                                                     asked, lv, pv, string.Join(", ", madeP), expectedCls ?? "null"));
                    }
                }
                // Verify levelID values outside 0..OutroLevels-1 (every distinguished out-of-range levelID, -1,
                // OutroLevels, and values beyond both ends) all return null.
                var levelCandidates = new SortedSet<int>();
                var fSymLv = new Dictionary<string, Flow.Val>
                {
                    { scriptKey, Flow.Val.Ref(scriptKey) },
                    { levelKey, Flow.Val.Sym("levelID", 0) },
                    { gamePath.FullName, Flow.Val.Sym("path", 0) },
                };
                ok = Flow.Explore(getApp, new[] { Flow.Val.Int(asked) }, fSymLv, null, null, out why, mayWrite,
                                  (sym, val) => { if (sym == "levelID") levelCandidates.Add(val); });
                if (!ok) { errors.Add(string.Format("scene preload: Transition.getApp({0}) symbolic levelID: {1}", asked, why)); continue; }
                levelCandidates.Add(-1);
                levelCandidates.Add(OutroLevels);
                int hiOut = OutroLevels;
                while (levelCandidates.Contains(hiOut)) hiOut++;
                levelCandidates.Add(hiOut);
                int loOut = -1;
                while (levelCandidates.Contains(loOut)) loOut--;
                levelCandidates.Add(loOut);
                foreach (int lv in levelCandidates)
                {
                    if (lv >= 0 && lv < OutroLevels) continue;
                    var madeOut = new SortedSet<string>();
                    var fOut = new Dictionary<string, Flow.Val>
                    {
                        { scriptKey, Flow.Val.Ref(scriptKey) },
                        { levelKey, Flow.Val.Int(lv) },
                        { gamePath.FullName, Flow.Val.Sym("path", 0) },
                    };
                    ok = Flow.Explore(getApp, new[] { Flow.Val.Int(asked) }, fOut, null,
                                      v => madeOut.Add(v.Kind == Flow.Kind.Obj ? v.Type : v.Kind == Flow.Kind.Null ? "null" : "?"), out why, mayWrite);
                    if (!ok || madeOut.Count != 1 || madeOut.First() != "null")
                        errors.Add(string.Format("scene preload: getApp({0}) out-of-range levelID={1} returns {{{2}}}, not null",
                                                 asked, lv, string.Join(", ", madeOut)));
                }
                continue;
            }
            // What getApp returns, on every path, for that argument.
            var made = new SortedSet<string>();
            ok = Flow.Explore(getApp, new[] { Flow.Val.Int(asked) }, new Dictionary<string, Flow.Val>(), null,
                              v => made.Add(v.Kind == Flow.Kind.Obj ? v.Type : v.Kind == Flow.Kind.Null ? "null" : "?"), out why, mayWrite);
            if (!ok)
            {
                errors.Add(string.Format("scene preload: Transition.getApp({0}): {1}", asked, why));
                continue;
            }
            string noGroupType;
            if (noGroup.TryGetValue(id, out noGroupType))
            {
                string expected = noGroupType == null ? "null" : Ns + noGroupType;
                if (made.Count != 1 || made.First() != expected)
                    errors.Add(string.Format("scene preload: NoGroup getApp({0}) returns {{{1}}}, not {2}", asked, string.Join(", ", made), expected));
                continue;
            }
            string cls = table[id];
            if (made.Count != 1 || !MatchesClass(module, made.First(), cls, errors))
            {
                errors.Add(string.Format("scene preload: getApp({0}) returns {{{1}}}, not a new {2}", asked, string.Join(", ", made), cls));
                continue;
            }
            names[id] = "app:" + cls;
        }
        return errors.Count > 0 ? null : names;
    }

    static bool Same(FieldReference a, FieldDefinition b)
    {
        return a != null && a.Name == b.Name && a.DeclaringType.FullName == b.DeclaringType.FullName;
    }

    // A small abstract interpreter over one static method: Int32s known or not, objects known by the class `newobj`
    // made them of, null, and everything else unknown. A branch on an unknown value is taken both ways; a call's result
    // is unknown, and the watcher sees its arguments; `ret` gives the watcher what is returned. Every path is followed,
    // each state (instruction, stack, locals, the static fields given) once. An instruction it doesn't know, an
    // exception handler, or more states than its budget fail it: the pass then fails rather than guess.
    public static class Flow
    {
        public enum Kind { Unknown, Int, Null, Obj, Ref, Sym }
        public sealed class Val
        {
            public Kind Kind;
            public int I;
            public string Type;
            public static readonly Val U = new Val { Kind = Kind.Unknown }, NullV = new Val { Kind = Kind.Null };
            public static Val Int(int i) { return new Val { Kind = Kind.Int, I = i }; }
            public static Val Obj(string type) { return new Val { Kind = Kind.Obj, Type = type }; }
            public static Val Ref(string tag) { return new Val { Kind = Kind.Ref, Type = tag }; }
            public static Val Sym(string name, int delta = 0) { return new Val { Kind = Kind.Sym, Type = name, I = delta }; }
            public override string ToString()
            {
                return Kind == Kind.Int ? "i" + I : Kind == Kind.Obj ? "o" + Type : Kind == Kind.Null ? "n"
                     : Kind == Kind.Ref ? "r" + Type : Kind == Kind.Sym ? "s" + Type + (I >= 0 ? "+" : "") + I : "u";
            }
        }

        sealed class State
        {
            public Instruction At;
            public List<Val> Stack = new List<Val>();
            public Val[] Args, Locals;
            public Dictionary<string, Val> Fields;
            public State Fork(Instruction at)
            {
                return new State { At = at, Stack = new List<Val>(Stack), Args = (Val[])Args.Clone(), Locals = (Val[])Locals.Clone(),
                                   Fields = new Dictionary<string, Val>(Fields) };
            }
            public string Key()
            {
                var b = new StringBuilder();
                b.Append(At.Offset).Append('|');
                foreach (Val v in Stack) b.Append(v).Append(',');
                b.Append('|');
                foreach (Val v in Args) b.Append(v).Append(',');
                b.Append('|');
                foreach (Val v in Locals) b.Append(v).Append(',');
                b.Append('|');
                foreach (KeyValuePair<string, Val> f in Fields.OrderBy(f => f.Key, StringComparer.Ordinal)) b.Append(f.Key).Append('=').Append(f.Value).Append(',');
                return b.ToString();
            }
        }

        const int Budget = 200000;

        public static bool Explore(MethodDefinition m, Val[] args, Dictionary<string, Val> fields,
                                   Action<Instruction, Val[], Dictionary<string, Val>> onCall,
                                   Action<Val> onRet, out string why, Func<MethodReference, string, bool> mayWrite = null,
                                   Action<string, int> onCompare = null)
        {
            why = null;
            if (!m.HasBody || !m.IsStatic) { why = "not a static method with a body"; return false; }
            if (m.Body.ExceptionHandlers.Count > 0) { why = "it has exception handlers, which this check doesn't follow"; return false; }
            if (args.Length != m.Parameters.Count) { why = "wrong argument count"; return false; }
            // The method is only read: short forms are taken as they are (Long, Index), so its encoding stays as it was.
            var seen = new HashSet<string>();
            var work = new Stack<State>();
            work.Push(new State { At = m.Body.Instructions[0], Args = (Val[])args.Clone(),
                                  Locals = Enumerable.Repeat(Val.U, m.Body.Variables.Count).ToArray(),
                                  Fields = new Dictionary<string, Val>(fields) });
            int steps = 0;
            while (work.Count > 0)
            {
                State s = work.Pop();
                while (s != null)
                {
                    if (++steps > Budget) { why = "more than " + Budget + " steps"; return false; }
                    if (s.At == null) { why = "a path runs off the end"; return false; }
                    if (!seen.Add(s.Key())) break;
                    string bad = Step(m, s, work, onCall, onRet, mayWrite, onCompare, out s);
                    if (bad != null) { why = bad; return false; }
                }
            }
            return true;
        }

        static void NoteCompare(Val a, Val b, Action<string, int> onCompare)
        {
            if (onCompare == null) return;
            if (a.Kind == Kind.Sym && b.Kind == Kind.Int)
            {
                int v = unchecked(b.I - a.I);
                onCompare(a.Type, unchecked(v - 1));
                onCompare(a.Type, v);
                onCompare(a.Type, unchecked(v + 1));
            }
            else if (b.Kind == Kind.Sym && a.Kind == Kind.Int)
            {
                int v = unchecked(a.I - b.I);
                onCompare(b.Type, unchecked(v - 1));
                onCompare(b.Type, v);
                onCompare(b.Type, unchecked(v + 1));
            }
        }

        // A short form's long one (branches), or the code itself.
        static Code Long(Code c)
        {
            switch (c)
            {
                case Code.Br_S: return Code.Br;
                case Code.Leave_S: return Code.Leave;
                case Code.Brtrue_S: return Code.Brtrue;
                case Code.Brfalse_S: return Code.Brfalse;
                case Code.Beq_S: return Code.Beq;
                case Code.Bne_Un_S: return Code.Bne_Un;
                case Code.Bge_S: return Code.Bge;
                case Code.Bge_Un_S: return Code.Bge_Un;
                case Code.Bgt_S: return Code.Bgt;
                case Code.Bgt_Un_S: return Code.Bgt_Un;
                case Code.Ble_S: return Code.Ble;
                case Code.Ble_Un_S: return Code.Ble_Un;
                case Code.Blt_S: return Code.Blt;
                case Code.Blt_Un_S: return Code.Blt_Un;
                case Code.Ldc_I4_M1: case Code.Ldc_I4_0: case Code.Ldc_I4_1: case Code.Ldc_I4_2: case Code.Ldc_I4_3: case Code.Ldc_I4_4:
                case Code.Ldc_I4_5: case Code.Ldc_I4_6: case Code.Ldc_I4_7: case Code.Ldc_I4_8: case Code.Ldc_I4_S:
                    return Code.Ldc_I4;
                case Code.Ldarg_0: case Code.Ldarg_1: case Code.Ldarg_2: case Code.Ldarg_3: case Code.Ldarg_S: return Code.Ldarg;
                case Code.Ldarga_S: return Code.Ldarga;
                case Code.Starg_S: return Code.Starg;
                case Code.Ldloc_0: case Code.Ldloc_1: case Code.Ldloc_2: case Code.Ldloc_3: case Code.Ldloc_S: return Code.Ldloc;
                case Code.Ldloca_S: return Code.Ldloca;
                case Code.Stloc_0: case Code.Stloc_1: case Code.Stloc_2: case Code.Stloc_3: case Code.Stloc_S: return Code.Stloc;
                default: return c;
            }
        }

        // The constant of an ldc.i4 in any form, the argument of an ldarg/ldarga/starg (a static method: its parameter's
        // index), or the local of an ldloc/ldloca/stloc.
        static int Index(Instruction i)
        {
            switch (i.OpCode.Code)
            {
                case Code.Ldc_I4_M1: return -1;
                case Code.Ldc_I4_0: case Code.Ldarg_0: case Code.Ldloc_0: case Code.Stloc_0: return 0;
                case Code.Ldc_I4_1: case Code.Ldarg_1: case Code.Ldloc_1: case Code.Stloc_1: return 1;
                case Code.Ldc_I4_2: case Code.Ldarg_2: case Code.Ldloc_2: case Code.Stloc_2: return 2;
                case Code.Ldc_I4_3: case Code.Ldarg_3: case Code.Ldloc_3: case Code.Stloc_3: return 3;
                case Code.Ldc_I4_4: return 4;
                case Code.Ldc_I4_5: return 5;
                case Code.Ldc_I4_6: return 6;
                case Code.Ldc_I4_7: return 7;
                case Code.Ldc_I4_8: return 8;
                case Code.Ldc_I4_S: return (sbyte)i.Operand;
                case Code.Ldc_I4: return (int)i.Operand;
            }
            ParameterDefinition p = i.Operand as ParameterDefinition;
            if (p != null) return p.Index;
            return ((VariableDefinition)i.Operand).Index;
        }

        static Val Pop(State s)
        {
            if (s.Stack.Count == 0) throw new InvalidOperationException("the stack is empty");
            Val v = s.Stack[s.Stack.Count - 1];
            s.Stack.RemoveAt(s.Stack.Count - 1);
            return v;
        }

        static void Push(State s, Val v) { s.Stack.Add(v); }

        // Runs s.At; `next` is the state to go on with (null: the path ends), and forks go on `work`. Null, or why not.
        static string Step(MethodDefinition m, State s, Stack<State> work,
                           Action<Instruction, Val[], Dictionary<string, Val>> onCall, Action<Val> onRet,
                           Func<MethodReference, string, bool> mayWrite, Action<string, int> onCompare, out State next)
        {
            Instruction i = s.At;
            next = s;
            s.At = i.Next;
            try
            {
                switch (Long(i.OpCode.Code))
                {
                    case Code.Nop: case Code.Break: case Code.Volatile: case Code.Readonly: case Code.Tail: case Code.Constrained:
                        return null;
                    case Code.Ldc_I4: Push(s, Val.Int(Index(i))); return null;
                    case Code.Ldc_I8: case Code.Ldc_R4: case Code.Ldc_R8: case Code.Ldstr: case Code.Ldtoken: case Code.Ldftn:
                    case Code.Sizeof:
                        Push(s, Val.U); return null;
                    case Code.Ldnull: Push(s, Val.NullV); return null;
                    case Code.Ldarg: Push(s, s.Args[Index(i)]); return null;
                    case Code.Ldarga: s.Args[Index(i)] = Val.U; Push(s, Val.U); return null;
                    case Code.Starg: s.Args[Index(i)] = Pop(s); return null;
                    case Code.Ldloc: Push(s, s.Locals[Index(i)]); return null;
                    case Code.Ldloca: s.Locals[Index(i)] = Val.U; Push(s, Val.U); return null;
                    case Code.Stloc: s.Locals[Index(i)] = Pop(s); return null;
                    case Code.Ldsfld:
                    {
                        Val v;
                        Push(s, s.Fields.TryGetValue(((FieldReference)i.Operand).FullName, out v) ? v : Val.U);
                        return null;
                    }
                    case Code.Stsfld: s.Fields[((FieldReference)i.Operand).FullName] = Pop(s); return null;
                    case Code.Ldsflda: s.Fields[((FieldReference)i.Operand).FullName] = Val.U; Push(s, Val.U); return null;
                    case Code.Ldfld:
                    {
                        Val recv = Pop(s);
                        Val v;
                        if (recv.Kind == Kind.Ref && s.Fields.TryGetValue(recv.Type + "->" + ((FieldReference)i.Operand).FullName, out v))
                            Push(s, v);
                        else
                            Push(s, Val.U);
                        return null;
                    }
                    case Code.Ldflda:
                    {
                        Pop(s);
                        string suffix = "->" + ((FieldReference)i.Operand).FullName;
                        foreach (string fk in s.Fields.Keys.ToArray())
                            if (fk.EndsWith(suffix, StringComparison.Ordinal)) s.Fields[fk] = Val.U;
                        Push(s, Val.U);
                        return null;
                    }
                    case Code.Stfld:
                    {
                        Pop(s); Pop(s);
                        string suffix = "->" + ((FieldReference)i.Operand).FullName;
                        foreach (string fk in s.Fields.Keys.ToArray())
                            if (fk.EndsWith(suffix, StringComparison.Ordinal)) s.Fields[fk] = Val.U;
                        return null;
                    }
                    case Code.Dup: { Val v = Pop(s); Push(s, v); Push(s, v); return null; }
                    case Code.Pop: Pop(s); return null;
                    case Code.Add: case Code.Sub: case Code.Mul: case Code.And: case Code.Or: case Code.Xor:
                    case Code.Shl: case Code.Shr: case Code.Shr_Un: case Code.Div: case Code.Rem: case Code.Div_Un: case Code.Rem_Un:
                    case Code.Add_Ovf: case Code.Add_Ovf_Un: case Code.Sub_Ovf: case Code.Sub_Ovf_Un: case Code.Mul_Ovf: case Code.Mul_Ovf_Un:
                    {
                        Val b = Pop(s), a = Pop(s);
                        if (a.Kind == Kind.Sym && b.Kind == Kind.Int && (i.OpCode.Code == Code.Add || i.OpCode.Code == Code.Sub))
                        {
                            Push(s, Val.Sym(a.Type, i.OpCode.Code == Code.Add ? unchecked(a.I + b.I) : unchecked(a.I - b.I)));
                            return null;
                        }
                        if (a.Kind == Kind.Int && b.Kind == Kind.Sym && i.OpCode.Code == Code.Add)
                        {
                            Push(s, Val.Sym(b.Type, unchecked(b.I + a.I)));
                            return null;
                        }
                        if (a.Kind != Kind.Int || b.Kind != Kind.Int) { Push(s, Val.U); return null; }
                        switch (i.OpCode.Code)
                        {
                            case Code.Add: Push(s, Val.Int(unchecked(a.I + b.I))); return null;
                            case Code.Sub: Push(s, Val.Int(unchecked(a.I - b.I))); return null;
                            case Code.Mul: Push(s, Val.Int(unchecked(a.I * b.I))); return null;
                            case Code.And: Push(s, Val.Int(a.I & b.I)); return null;
                            case Code.Or: Push(s, Val.Int(a.I | b.I)); return null;
                            case Code.Xor: Push(s, Val.Int(a.I ^ b.I)); return null;
                            default: Push(s, Val.U); return null;
                        }
                    }
                    case Code.Neg: { Val a = Pop(s); Push(s, a.Kind == Kind.Int ? Val.Int(unchecked(-a.I)) : Val.U); return null; }
                    case Code.Not: { Val a = Pop(s); Push(s, a.Kind == Kind.Int ? Val.Int(~a.I) : Val.U); return null; }
                    case Code.Ceq: case Code.Cgt: case Code.Cgt_Un: case Code.Clt: case Code.Clt_Un:
                    {
                        Val b = Pop(s), a = Pop(s);
                        NoteCompare(a, b, onCompare);
                        Push(s, Compare(i.OpCode.Code, a, b));
                        return null;
                    }
                    case Code.Conv_I4: case Code.Conv_U4: case Code.Conv_I: case Code.Conv_U: case Code.Conv_Ovf_I4: case Code.Conv_Ovf_U4:
                    case Code.Conv_Ovf_I4_Un: case Code.Conv_Ovf_U4_Un:
                    {
                        Val a = Pop(s);
                        Push(s, a.Kind == Kind.Int || a.Kind == Kind.Sym ? a : Val.U);
                        return null;
                    }
                    case Code.Conv_I1: case Code.Conv_I2: case Code.Conv_U1: case Code.Conv_U2: case Code.Conv_I8: case Code.Conv_U8:
                    case Code.Conv_R4: case Code.Conv_R8: case Code.Conv_R_Un: case Code.Conv_Ovf_I1: case Code.Conv_Ovf_I2: case Code.Conv_Ovf_U1:
                    case Code.Conv_Ovf_U2: case Code.Conv_Ovf_I8: case Code.Conv_Ovf_U8: case Code.Conv_Ovf_I: case Code.Conv_Ovf_U:
                    case Code.Conv_Ovf_I1_Un: case Code.Conv_Ovf_I2_Un: case Code.Conv_Ovf_U1_Un: case Code.Conv_Ovf_U2_Un:
                    case Code.Conv_Ovf_I8_Un: case Code.Conv_Ovf_U8_Un: case Code.Conv_Ovf_I_Un: case Code.Conv_Ovf_U_Un: case Code.Ckfinite:
                        Pop(s); Push(s, Val.U); return null;
                    case Code.Br: case Code.Leave:
                        s.At = (Instruction)i.Operand; return null;
                    case Code.Brtrue: case Code.Brfalse:
                    {
                        Val a = Pop(s);
                        if (a.Kind == Kind.Sym && onCompare != null)
                        {
                            int v = unchecked(0 - a.I);
                            onCompare(a.Type, unchecked(v - 1));
                            onCompare(a.Type, v);
                            onCompare(a.Type, unchecked(v + 1));
                        }
                        int truth = a.Kind == Kind.Int ? (a.I != 0 ? 1 : 0) : a.Kind == Kind.Null ? 0
                                  : (a.Kind == Kind.Obj || a.Kind == Kind.Ref) ? 1 : -1;
                        Branch(s, work, (Instruction)i.Operand, truth < 0 ? -1 : (truth == 1) == (Long(i.OpCode.Code) == Code.Brtrue) ? 1 : 0, ref next);
                        return null;
                    }
                    case Code.Beq: case Code.Bne_Un: case Code.Bge: case Code.Bge_Un: case Code.Bgt: case Code.Bgt_Un:
                    case Code.Ble: case Code.Ble_Un: case Code.Blt: case Code.Blt_Un:
                    {
                        Val b = Pop(s), a = Pop(s);
                        NoteCompare(a, b, onCompare);
                        int taken = -1;
                        if (a.Kind == Kind.Int && b.Kind == Kind.Int)
                        {
                            long x = a.I, y = b.I;
                            uint ux = (uint)a.I, uy = (uint)b.I;
                            switch (Long(i.OpCode.Code))
                            {
                                case Code.Beq: taken = x == y ? 1 : 0; break;
                                case Code.Bne_Un: taken = x != y ? 1 : 0; break;
                                case Code.Bge: taken = x >= y ? 1 : 0; break;
                                case Code.Bge_Un: taken = ux >= uy ? 1 : 0; break;
                                case Code.Bgt: taken = x > y ? 1 : 0; break;
                                case Code.Bgt_Un: taken = ux > uy ? 1 : 0; break;
                                case Code.Ble: taken = x <= y ? 1 : 0; break;
                                case Code.Ble_Un: taken = ux <= uy ? 1 : 0; break;
                                case Code.Blt: taken = x < y ? 1 : 0; break;
                                case Code.Blt_Un: taken = ux < uy ? 1 : 0; break;
                            }
                        }
                        Branch(s, work, (Instruction)i.Operand, taken, ref next);
                        return null;
                    }
                    case Code.Switch:
                    {
                        Val a = Pop(s);
                        Instruction[] targets = (Instruction[])i.Operand;
                        if (a.Kind == Kind.Int)
                        {
                            if (a.I >= 0 && a.I < targets.Length) s.At = targets[a.I];
                            return null;
                        }
                        if (a.Kind == Kind.Sym && onCompare != null)
                            for (int k = -1; k <= targets.Length; k++) onCompare(a.Type, unchecked(k - a.I));
                        foreach (Instruction t in targets.Distinct()) work.Push(s.Fork(t));
                        return null;  // and on to the default
                    }
                    case Code.Ret:
                        if (m.ReturnType.MetadataType != MetadataType.Void)
                        {
                            Val v = Pop(s);
                            if (onRet != null) onRet(v);
                        }
                        next = null;
                        return null;
                    case Code.Throw: case Code.Rethrow:
                        next = null;
                        return null;
                    case Code.Call: case Code.Callvirt: case Code.Newobj:
                    {
                        MethodReference r = (MethodReference)i.Operand;
                        int n = r.Parameters.Count + (r.HasThis && i.OpCode.Code != Code.Newobj ? 1 : 0);
                        var callArgs = new Val[n];
                        for (int k = n - 1; k >= 0; k--) callArgs[k] = Pop(s);
                        if (i.OpCode.Code != Code.Newobj && onCall != null)
                            onCall(i, r.HasThis ? callArgs.Skip(1).ToArray() : callArgs, s.Fields);
                        foreach (string fk in s.Fields.Keys.ToArray())
                        {
                            if (s.Fields[fk].Kind == Kind.Unknown) continue;
                            int arrow = fk.IndexOf("->", StringComparison.Ordinal);
                            bool clobber = mayWrite == null ? true
                                : arrow >= 0 ? (mayWrite(r, fk.Substring(0, arrow)) || mayWrite(r, fk.Substring(arrow + 2)))
                                : mayWrite(r, fk);
                            if (clobber) s.Fields[fk] = Val.U;
                        }
                        if (i.OpCode.Code == Code.Newobj) { Push(s, Val.Obj(r.DeclaringType.FullName)); return null; }
                        if (r.ReturnType.MetadataType != MetadataType.Void) Push(s, Val.U);
                        return null;
                    }
                    case Code.Newarr: case Code.Ldlen: case Code.Isinst: case Code.Box: case Code.Unbox: case Code.Unbox_Any: case Code.Ldobj:
                    case Code.Ldind_I1: case Code.Ldind_U1: case Code.Ldind_I2: case Code.Ldind_U2: case Code.Ldind_I4: case Code.Ldind_U4:
                    case Code.Ldind_I8: case Code.Ldind_I: case Code.Ldind_R4: case Code.Ldind_R8: case Code.Ldind_Ref: case Code.Ldvirtftn:
                    case Code.Localloc: case Code.Refanytype: case Code.Mkrefany: case Code.Refanyval:
                        Pop(s); Push(s, Val.U); return null;
                    case Code.Castclass: return null;  // the same object, or a throw
                    case Code.Initobj: Pop(s); return null;
                    case Code.Stobj: case Code.Stind_I1: case Code.Stind_I2: case Code.Stind_I4: case Code.Stind_I8: case Code.Stind_I:
                    case Code.Stind_R4: case Code.Stind_R8: case Code.Stind_Ref:
                        Pop(s); Pop(s); return null;
                    case Code.Ldelem_Any: case Code.Ldelem_I1: case Code.Ldelem_U1: case Code.Ldelem_I2: case Code.Ldelem_U2: case Code.Ldelem_I4:
                    case Code.Ldelem_U4: case Code.Ldelem_I8: case Code.Ldelem_I: case Code.Ldelem_R4: case Code.Ldelem_R8: case Code.Ldelem_Ref:
                    case Code.Ldelema:
                        Pop(s); Pop(s); Push(s, Val.U); return null;
                    case Code.Stelem_Any: case Code.Stelem_I1: case Code.Stelem_I2: case Code.Stelem_I4: case Code.Stelem_I8: case Code.Stelem_I:
                    case Code.Stelem_R4: case Code.Stelem_R8: case Code.Stelem_Ref:
                        Pop(s); Pop(s); Pop(s); return null;
                    default:
                        return "it has " + i.OpCode.Name + " at IL_" + i.Offset.ToString("x4") + ", which this check doesn't follow";
                }
            }
            catch (InvalidOperationException e)
            {
                return e.Message + " at IL_" + i.Offset.ToString("x4");
            }
        }

        // taken: 1 jump, 0 fall through, -1 unknown (both).
        static void Branch(State s, Stack<State> work, Instruction target, int taken, ref State next)
        {
            if (taken == 1) s.At = target;
            else if (taken < 0) work.Push(s.Fork(target));
        }

        static Val Compare(Code op, Val a, Val b)
        {
            if (a.Kind == Kind.Int && b.Kind == Kind.Int)
            {
                bool r;
                switch (op)
                {
                    case Code.Ceq: r = a.I == b.I; break;
                    case Code.Cgt: r = a.I > b.I; break;
                    case Code.Cgt_Un: r = (uint)a.I > (uint)b.I; break;
                    case Code.Clt: r = a.I < b.I; break;
                    default: r = (uint)a.I < (uint)b.I; break;
                }
                return Val.Int(r ? 1 : 0);
            }
            bool aRef = a.Kind == Kind.Null || a.Kind == Kind.Obj || a.Kind == Kind.Ref;
            bool bRef = b.Kind == Kind.Null || b.Kind == Kind.Obj || b.Kind == Kind.Ref;
            if (aRef && bRef && (a.Kind == Kind.Null || b.Kind == Kind.Null))
            {
                // A new object or tracked non-null ref against null: never equal; `obj > null` (cgt.un) is `obj != null`.
                bool equal = a.Kind == b.Kind;
                if (op == Code.Ceq) return Val.Int(equal ? 1 : 0);
                if (op == Code.Cgt_Un) return Val.Int(a.Kind != Kind.Null && b.Kind == Kind.Null ? 1 : 0);
            }
            return Val.U;
        }
    }
}
