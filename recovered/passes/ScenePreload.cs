using System;
using System.Collections.Generic;
using System.Linq;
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
// - Radical.ScenePreload, three hooks that build a group's name and call it, each inside a try/catch so that a
//   Radical without the icall (MissingMethodException) never breaks the game: after a first failure it stops.
//     Next(int nextApp)   Transition.start's fade to another App: "app:<Class>" of the App getApp(nextApp) makes, for
//                         now (priority 0). The fade covers the screen 20 to 40 frames before getApp runs.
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
//     Transition.start(int nextApp, int dir, int style): before its last ret, the one reached once the fade is set
//       up: `if (dir == 1) ScenePreload.Next(nextApp)`. Its early ret (a fade already running) is left alone.
//     Game.loadScriptByLevelID(int): at its start, `ScenePreload.Level(levelID)`.
//     GameMap.loadFile(int map, int level): at its start, `ScenePreload.Map(map)`.
//     MissionBriefing.start(): before its one ret, `ScenePreload.Briefing(this)`.
//
// The App table (Apps): Transition.update hands nextApp to getApp(nextApp), but for 0 (quit), 6 (the level's next
// scene, through setupScene: GameMap.loadFile names its map), 7 (getApp(15), the next level's briefing), 10 and 24
// (the level's own states). Each entry is checked against getApp's switch: the case of that id must reach `newobj`
// of that class. Only Apps the texture pack has a group for are listed (the scene data's app keys,
// tools/atlas-repack/pack.py's named groups); Game's scenes are named by Level and Map.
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
    // Transition.update's own ids, which never reach getApp(nextApp) (7 does as 15).
    public static readonly int[] NotGetApp = { 0, 6, 7, 10, 24 };

    const string Ns = "com.bitmapbureau.terminator.";
    const string TransitionType = Ns + "Transition", GameType = Ns + "game.Game", MapType = Ns + "game.GameMap", MainType = Ns + "Main";
    const string AppNs = Ns + "apps.";
    public const string Icall = "Radical.TexturePack::Preload(System.String,System.Int32)";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition transition = module.GetType(TransitionType), game = module.GetType(GameType), map = module.GetType(MapType);
        TypeDefinition main = module.GetType(MainType);
        if (transition == null || game == null || map == null || main == null)
        {
            errors.Add("scene preload: NO MATCH (Transition, Game, GameMap or Main is missing)");
            return 0;
        }
        MethodDefinition getApp = One(transition, "getApp", 1, errors), start = One(transition, "start", 3, errors);
        MethodDefinition update = One(transition, "update", 0, errors);
        MethodDefinition loadScript = One(game, "loadScriptByLevelID", 1, errors), loadFile = One(map, "loadFile", 2, errors);
        FieldDefinition app = main.Fields.FirstOrDefault(f => f.Name == "app" && f.IsStatic);
        if (app == null) errors.Add("scene preload: NO MATCH (Main.app)");
        if (errors.Count > 0) return 0;
        if (!getApp.IsStatic || !start.IsStatic || !loadScript.IsStatic || !loadFile.IsStatic ||
            start.Parameters.Any(p => p.ParameterType.MetadataType != MetadataType.Int32) ||
            loadScript.Parameters[0].ParameterType.MetadataType != MetadataType.Int32 ||
            loadFile.Parameters.Any(p => p.ParameterType.MetadataType != MetadataType.Int32) ||
            start.ReturnType.MetadataType != MetadataType.Void || loadFile.ReturnType.MetadataType != MetadataType.Void)
        {
            errors.Add("scene preload: Transition.start, Game.loadScriptByLevelID or GameMap.loadFile changed shape");
            return 0;
        }

        // The App table, checked against getApp's switch and Transition.update's use of 7.
        Dictionary<int, string> made = GetAppTable(getApp, errors);
        if (made == null) return 0;
        var names = new string[45];
        foreach (object[] row in Apps)
        {
            int id = (int)row[0];
            string cls = (string)row[1];
            int asked = id == 7 ? 15 : id;
            string got;
            if (!made.TryGetValue(asked, out got) || got != AppNs + cls && got != Ns + "cutscenes." + cls)
            {
                errors.Add(string.Format("scene preload: getApp({0}) makes {1}, not {2}", asked, got ?? "nothing it can tell", cls));
                continue;
            }
            if (module.GetType(got) == null) errors.Add("scene preload: no class " + got);
            names[id] = "app:" + cls;
        }
        if (!update.Body.Instructions.Any(i => i.OpCode.Code == Code.Ldc_I4_S && (sbyte)i.Operand == 15 && i.Next != null &&
                                               i.Next.OpCode == OpCodes.Call && ((MethodReference)i.Next.Operand).Name == "getApp"))
            errors.Add("scene preload: Transition.update no longer hands 7 to getApp as 15");
        if (errors.Count > 0) return 0;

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

        var hooks = new TypeDefinition("Radical", "ScenePreload",
            TypeAttributes.Public | TypeAttributes.Abstract | TypeAttributes.Sealed, module.TypeSystem.Object);
        module.Types.Add(hooks);
        var appsField = new FieldDefinition("apps", FieldAttributes.Private | FieldAttributes.Static | FieldAttributes.InitOnly,
                                            new ArrayType(str));
        var off = new FieldDefinition("off", FieldAttributes.Private | FieldAttributes.Static, module.TypeSystem.Boolean);
        hooks.Fields.Add(appsField);
        hooks.Fields.Add(off);

        // static ScenePreload() { apps = new string[45]; apps[2] = "app:ReefLogo"; ... }
        var cctor = new MethodDefinition(".cctor", MethodAttributes.Private | MethodAttributes.Static | MethodAttributes.HideBySig |
                                         MethodAttributes.SpecialName | MethodAttributes.RTSpecialName, voidT);
        ILProcessor c = cctor.Body.GetILProcessor();
        c.Emit(OpCodes.Ldc_I4, names.Length);
        c.Emit(OpCodes.Newarr, str);
        for (int k = 0; k < names.Length; k++)
        {
            if (names[k] == null) continue;
            c.Emit(OpCodes.Dup);
            c.Emit(OpCodes.Ldc_I4, k);
            c.Emit(OpCodes.Ldstr, names[k]);
            c.Emit(OpCodes.Stelem_Ref);
        }
        c.Emit(OpCodes.Stsfld, appsField);
        c.Emit(OpCodes.Ret);
        hooks.Methods.Add(cctor);

        // static void Hint(string group, int priority) { if (off) return; try { Preload(group, priority); } catch { off = true; } }
        var hint = new MethodDefinition("Hint", MethodAttributes.Private | MethodAttributes.Static | MethodAttributes.HideBySig, voidT);
        hint.Parameters.Add(new ParameterDefinition("group", ParameterAttributes.None, str));
        hint.Parameters.Add(new ParameterDefinition("priority", ParameterAttributes.None, i32));
        {
            ILProcessor h = hint.Body.GetILProcessor();
            Instruction ret = h.Create(OpCodes.Ret);
            Instruction tryStart = h.Create(OpCodes.Ldarg_0);
            Instruction leaveTry = h.Create(OpCodes.Leave, ret);
            Instruction handlerStart = h.Create(OpCodes.Pop);
            Instruction leaveHandler = h.Create(OpCodes.Leave, ret);
            h.Emit(OpCodes.Ldsfld, off);
            h.Emit(OpCodes.Brtrue, ret);
            h.Append(tryStart);
            h.Emit(OpCodes.Ldarg_1);
            h.Emit(OpCodes.Call, preload);
            h.Emit(OpCodes.Pop);
            h.Append(leaveTry);
            h.Append(handlerStart);
            h.Emit(OpCodes.Ldc_I4_1);
            h.Emit(OpCodes.Stsfld, off);
            h.Append(leaveHandler);
            h.Append(ret);
            hint.Body.ExceptionHandlers.Add(new ExceptionHandler(ExceptionHandlerType.Catch)
            {
                TryStart = tryStart, TryEnd = handlerStart, HandlerStart = handlerStart, HandlerEnd = ret,
                CatchType = module.TypeSystem.Object,
            });
        }
        hooks.Methods.Add(hint);

        // static void Next(int nextApp) { if ((uint)nextApp < (uint)apps.Length && apps[nextApp] != null) Hint(apps[nextApp], 0); }
        var next = new MethodDefinition("Next", MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.HideBySig, voidT);
        next.Parameters.Add(new ParameterDefinition("nextApp", ParameterAttributes.None, i32));
        {
            ILProcessor n = next.Body.GetILProcessor();
            Instruction ret = n.Create(OpCodes.Ret);
            n.Emit(OpCodes.Ldarg_0);
            n.Emit(OpCodes.Ldsfld, appsField);
            n.Emit(OpCodes.Ldlen);
            n.Emit(OpCodes.Conv_I4);
            n.Emit(OpCodes.Bge_Un, ret);
            n.Emit(OpCodes.Ldsfld, appsField);
            n.Emit(OpCodes.Ldarg_0);
            n.Emit(OpCodes.Ldelem_Ref);
            n.Emit(OpCodes.Brfalse, ret);
            n.Emit(OpCodes.Ldsfld, appsField);
            n.Emit(OpCodes.Ldarg_0);
            n.Emit(OpCodes.Ldelem_Ref);
            n.Emit(OpCodes.Ldc_I4_0);
            n.Emit(OpCodes.Call, hint);
            n.Append(ret);
        }
        hooks.Methods.Add(next);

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

        // static void Level(int levelID) { App a = Main.app; if (a is Game) Hint("level:" + id, 0);
        //   else if (a is MissionBriefing || a is LevelControls) Hint("level:" + id, 1); }
        TypeDefinition briefing = module.GetType(AppNs + "MissionBriefing"), controls = module.GetType(AppNs + "LevelControls");
        if (briefing == null || controls == null)
        {
            errors.Add("scene preload: NO MATCH (MissionBriefing or LevelControls)");
            return 0;
        }
        var level = new MethodDefinition("Level", MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.HideBySig, voidT);
        level.Parameters.Add(new ParameterDefinition("levelID", ParameterAttributes.None, i32));
        {
            ILProcessor l = level.Body.GetILProcessor();
            Instruction ret = l.Create(OpCodes.Ret), later = l.Create(OpCodes.Nop);
            l.Emit(OpCodes.Ldsfld, app);
            l.Emit(OpCodes.Isinst, game);
            l.Emit(OpCodes.Brfalse, later);
            keyOfArg0(l, "level:");
            l.Emit(OpCodes.Ldc_I4_0);
            l.Emit(OpCodes.Call, hint);
            l.Emit(OpCodes.Ret);
            l.Append(later);
            Instruction named = l.Create(OpCodes.Nop);
            l.Emit(OpCodes.Ldsfld, app);
            l.Emit(OpCodes.Isinst, briefing);
            l.Emit(OpCodes.Brtrue, named);
            l.Emit(OpCodes.Ldsfld, app);
            l.Emit(OpCodes.Isinst, controls);
            l.Emit(OpCodes.Brfalse, ret);
            l.Append(named);
            keyOfArg0(l, "level:");
            l.Emit(OpCodes.Ldc_I4_1);
            l.Emit(OpCodes.Call, hint);
            l.Append(ret);
        }
        hooks.Methods.Add(level);

        // static void Map(int map) { Hint("map:" + map, 0); }
        var mapHook = new MethodDefinition("Map", MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.HideBySig, voidT);
        mapHook.Parameters.Add(new ParameterDefinition("map", ParameterAttributes.None, i32));
        {
            ILProcessor m = mapHook.Body.GetILProcessor();
            keyOfArg0(m, "map:");
            m.Emit(OpCodes.Ldc_I4_0);
            m.Emit(OpCodes.Call, hint);
            m.Emit(OpCodes.Ret);
        }
        hooks.Methods.Add(mapHook);

        // static void Briefing(MissionBriefing b) { if (Game.showTutorials && b.forceControlsExplanation) Hint("app:LevelControls", 1); }
        FieldDefinition showTutorials = game.Fields.FirstOrDefault(f => f.Name == "showTutorials" && f.IsStatic &&
                                                                         f.FieldType.MetadataType == MetadataType.Boolean);
        FieldDefinition force = briefing.Fields.FirstOrDefault(f => f.Name == "forceControlsExplanation" && !f.IsStatic &&
                                                                    f.FieldType.MetadataType == MetadataType.Boolean);
        MethodDefinition briefingStart = One(briefing, "start", 0, errors);
        if (showTutorials == null || force == null || briefingStart == null || names[33] != "app:LevelControls")
        {
            errors.Add("scene preload: NO MATCH (Game.showTutorials, MissionBriefing.forceControlsExplanation or .start)");
            return 0;
        }
        var briefingHook = new MethodDefinition("Briefing", MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.HideBySig, voidT);
        briefingHook.Parameters.Add(new ParameterDefinition("briefing", ParameterAttributes.None, briefing));
        {
            ILProcessor b = briefingHook.Body.GetILProcessor();
            Instruction ret = b.Create(OpCodes.Ret);
            b.Emit(OpCodes.Ldsfld, showTutorials);
            b.Emit(OpCodes.Brfalse, ret);
            b.Emit(OpCodes.Ldarg_0);
            b.Emit(OpCodes.Ldfld, force);
            b.Emit(OpCodes.Brfalse, ret);
            b.Emit(OpCodes.Ldstr, names[33]);
            b.Emit(OpCodes.Ldc_I4_1);
            b.Emit(OpCodes.Call, hint);
            b.Append(ret);
        }
        hooks.Methods.Add(briefingHook);

        // The calls.
        int sites = 0;
        // Transition.start: before the last instruction, its only ret after the fade is set up.
        {
            IList<Instruction> all = start.Body.Instructions;
            Instruction last = all[all.Count - 1];
            Instruction before = all.Count > 1 ? all[all.Count - 2] : null;
            FieldDefinition nextApp = transition.Fields.FirstOrDefault(f => f.Name == "nextApp" && f.IsStatic);
            if (last.OpCode != OpCodes.Ret || before == null || before.OpCode != OpCodes.Stsfld || before.Operand != (object)nextApp ||
                Targeted(start.Body, last))
                errors.Add("scene preload: Transition.start no longer ends with `nextApp = <arg 0>; ret` that nothing branches to");
            else
            {
                ILProcessor p = start.Body.GetILProcessor();
                p.InsertBefore(last, p.Create(OpCodes.Ldarg_1));
                p.InsertBefore(last, p.Create(OpCodes.Ldc_I4_1));
                p.InsertBefore(last, p.Create(OpCodes.Bne_Un, last));
                p.InsertBefore(last, p.Create(OpCodes.Ldarg_0));
                p.InsertBefore(last, p.Create(OpCodes.Call, next));
                log.Add("SCENE-PRELOAD " + Repairs.Engine.Name(start) + ": before its last ret, if (dir == 1) Radical.ScenePreload.Next(nextApp)");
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
        foreach (MethodDefinition changedMethod in new[] { start, loadScript, loadFile, briefingStart, cctor, hint, next, level, mapHook, briefingHook })
        {
            string bad = Repairs.StackCheck.Check(changedMethod);
            if (bad != null) errors.Add("scene preload: " + Repairs.Engine.Name(changedMethod) + ": " + bad);
        }
        log.Add(string.Format("SCENE-PRELOAD Radical.TexturePack::Preload (InternalCall) and Radical.ScenePreload added; {0} App groups",
                              names.Count(n => n != null)));
        return sites;
    }

    static void Prepend(MethodDefinition target, MethodDefinition hook, List<string> log, string what)
    {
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

    // getApp(id)'s switch on id - 2: for each id, the class whose `newobj` its case reaches first, following
    // unconditional branches and falling through conditional ones (a nested switch or a ret first: none).
    static Dictionary<int, string> GetAppTable(MethodDefinition getApp, List<string> errors)
    {
        Instruction sw = getApp.Body.Instructions.FirstOrDefault(i => i.OpCode == OpCodes.Switch);
        Instruction prev = sw == null ? null : sw.Previous;
        if (sw == null || prev == null || prev.OpCode != OpCodes.Add || prev.Previous == null ||
            !(prev.Previous.OpCode == OpCodes.Ldc_I4_S && (sbyte)prev.Previous.Operand == -2))
        {
            errors.Add("scene preload: Transition.getApp no longer switches on id - 2");
            return null;
        }
        var table = new Dictionary<int, string>();
        Instruction[] cases = (Instruction[])sw.Operand;
        for (int k = 0; k < cases.Length; k++)
        {
            Instruction at = cases[k];
            for (int steps = 0; at != null && steps < 400; steps++)
            {
                if (at.OpCode == OpCodes.Newobj) { table[k + 2] = ((MethodReference)at.Operand).DeclaringType.FullName; break; }
                if (at.OpCode == OpCodes.Switch || at.OpCode == OpCodes.Ret) break;
                at = at.OpCode == OpCodes.Br || at.OpCode == OpCodes.Br_S ? (Instruction)at.Operand : at.Next;
            }
        }
        return table;
    }
}
