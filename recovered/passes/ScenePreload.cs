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
// The App table (Apps), and how it is checked. Next names the App that getApp(nextApp) makes, but the game decides
// it at the cut, in Transition.update, which hands nextApp to getApp for most ids, 15 for 7 (the next level's
// briefing) and nothing for 0, 6, 10 and 24 (quit; the level's next scene, whose map GameMap.loadFile names; the
// level's own states). So every build follows the game's own data flow (Flow, below) rather than matching its code's
// shape:
//   - Next reads Transition.nextApp and Transition.dir right after Transition.start stores them, so it names what start
//     set up whatever start stores (the game's copies of start's set-up elsewhere aren't hooked: their cuts aren't
//     named, and the log lists them);
//   - Transition.update, run with nextApp = id, for each id 0 to 44: on every path, what it hands getApp. That must
//     be exactly the table's id (15 for 7) on every path that calls getApp, and nothing for 0, 6, 10 and 24;
//   - Transition.getApp, run with that argument: on every path, what it returns. That must be exactly the table's
//     class, newly made.
// A changed switch input or a rerouted id fails the pass. Only Apps the texture pack has a
// group for are listed (the scene data's app keys, tools/atlas-repack/pack.py's named groups); Game's scenes are named
// by Level and Map.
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
    const int Ids = 45;  // nextApp 0 to 44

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
        FieldDefinition nextApp = transition.Fields.FirstOrDefault(f => f.Name == "nextApp" && f.IsStatic &&
                                                                         f.FieldType.MetadataType == MetadataType.Int32);
        FieldDefinition dir = transition.Fields.FirstOrDefault(f => f.Name == "dir" && f.IsStatic &&
                                                                     f.FieldType.MetadataType == MetadataType.Int32);
        if (app == null) errors.Add("scene preload: NO MATCH (Main.app)");
        if (nextApp == null || dir == null) errors.Add("scene preload: NO MATCH (static int Transition.nextApp or Transition.dir)");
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
        // the method goes on to use, so nothing in it stores to that argument.
        foreach (MethodDefinition m in new[] { loadScript, loadFile })
            if (m.Body.Instructions.Any(i => (i.OpCode.Code == Code.Starg || i.OpCode.Code == Code.Starg_S) &&
                                             ((ParameterDefinition)i.Operand).Index == 0))
                errors.Add("scene preload: " + Repairs.Engine.Name(m) + " stores to its first argument");

        // The App table, checked against the game's data flow.
        string[] names = CheckApps(module, transition, start, update, getApp, nextApp, log, errors);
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

        // static void Next() { guarded: if (Transition.dir != 1) return; switch (Transition.nextApp) { case k: Preload(name k, 0) } }
        MethodDefinition next = Guarded(hooks, "Next", off, voidT, null, (n, exit) =>
        {
            n.Emit(OpCodes.Ldsfld, dir);
            n.Emit(OpCodes.Ldc_I4_1);
            n.Emit(OpCodes.Bne_Un, exit);
            Instruction call = n.Create(OpCodes.Ldc_I4_0);
            var targets = new Instruction[Ids];
            var loads = new List<Instruction>();
            for (int k = 0; k < Ids; k++)
            {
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
        if (showTutorials == null || force == null || briefingStart == null || names[33] != "app:LevelControls")
        {
            errors.Add("scene preload: NO MATCH (Game.showTutorials, MissionBriefing.forceControlsExplanation or .start)");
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
        log.Add(string.Format("SCENE-PRELOAD Radical.TexturePack::Preload (InternalCall) and Radical.ScenePreload added; {0} App groups, " +
                              "checked against Transition.update's and getApp's data flow for ids 0 to {1}",
                              names.Count(n => n != null), Ids - 1));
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

    // The App table against the game's data flow (the file's header). Returns names[id] = "app:<Class>", or null.
    static string[] CheckApps(ModuleDefinition module, TypeDefinition transition, MethodDefinition start, MethodDefinition update,
                              MethodDefinition getApp, FieldDefinition nextApp, List<string> log, List<string> errors)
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

        var table = new Dictionary<int, string>();
        foreach (object[] row in Apps) table[(int)row[0]] = (string)row[1];
        var names = new string[Ids];
        string why;
        for (int id = 0; id < Ids; id++)
        {
            // What update hands getApp, on every path, with nextApp = id.
            var handed = new SortedSet<string>();
            var fields = new Dictionary<string, Flow.Val> { { nextApp.FullName, Flow.Val.Int(id) } };
            bool ok = Flow.Explore(update, new Flow.Val[0], fields, (call, args) =>
            {
                MethodReference r = (MethodReference)call.Operand;
                if (r.Name == "getApp" && r.DeclaringType.FullName == transition.FullName)
                    handed.Add(args[0].Kind == Flow.Kind.Int ? args[0].I.ToString() : "?");
            }, null, out why);
            if (!ok)
            {
                errors.Add(string.Format("scene preload: Transition.update with nextApp = {0}: {1}", id, why));
                continue;
            }
            string cls;
            bool listed = table.TryGetValue(id, out cls);
            string want = !listed ? null : (id == 7 ? "15" : id.ToString());
            if (NotGetApp.Contains(id) && id != 7)
            {
                if (handed.Count > 0)
                    errors.Add(string.Format("scene preload: Transition.update hands getApp {{{0}}} for nextApp = {1}, not nothing", string.Join(", ", handed), id));
                continue;
            }
            if (!listed) continue;
            if (handed.Count != 1 || handed.First() != want)
            {
                errors.Add(string.Format("scene preload: Transition.update hands getApp {{{0}}} for nextApp = {1}, not {{{2}}}",
                                         string.Join(", ", handed), id, want));
                continue;
            }
            // What getApp returns, on every path, for that argument.
            int asked = int.Parse(want);
            var made = new SortedSet<string>();
            ok = Flow.Explore(getApp, new[] { Flow.Val.Int(asked) }, new Dictionary<string, Flow.Val>(), null,
                              v => made.Add(v.Kind == Flow.Kind.Obj ? v.Type : v.Kind == Flow.Kind.Null ? "null" : "?"), out why);
            if (!ok)
            {
                errors.Add(string.Format("scene preload: Transition.getApp({0}): {1}", asked, why));
                continue;
            }
            string a = AppNs + cls, c = Ns + "cutscenes." + cls;
            if (made.Count != 1 || made.First() != a && made.First() != c)
            {
                errors.Add(string.Format("scene preload: getApp({0}) returns {{{1}}}, not a new {2}", asked, string.Join(", ", made), cls));
                continue;
            }
            if (module.GetType(made.First()) == null) errors.Add("scene preload: no class " + made.First());
            names[id] = "app:" + cls;
        }
        foreach (int id in table.Keys)
            if (id < 0 || id >= Ids) errors.Add("scene preload: the table's id " + id + " is past " + (Ids - 1));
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
        public enum Kind { Unknown, Int, Null, Obj }
        public sealed class Val
        {
            public Kind Kind;
            public int I;
            public string Type;
            public static readonly Val U = new Val { Kind = Kind.Unknown }, NullV = new Val { Kind = Kind.Null };
            public static Val Int(int i) { return new Val { Kind = Kind.Int, I = i }; }
            public static Val Obj(string type) { return new Val { Kind = Kind.Obj, Type = type }; }
            public override string ToString()
            {
                return Kind == Kind.Int ? "i" + I : Kind == Kind.Obj ? "o" + Type : Kind == Kind.Null ? "n" : "u";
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

        public static bool Explore(MethodDefinition m, Val[] args, Dictionary<string, Val> fields, Action<Instruction, Val[]> onCall,
                                   Action<Val> onRet, out string why)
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
                    string bad = Step(m, s, work, onCall, onRet, out s);
                    if (bad != null) { why = bad; return false; }
                }
            }
            return true;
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
        static string Step(MethodDefinition m, State s, Stack<State> work, Action<Instruction, Val[]> onCall, Action<Val> onRet, out State next)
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
                    case Code.Ldfld: case Code.Ldflda: Pop(s); Push(s, Val.U); return null;
                    case Code.Stfld: Pop(s); Pop(s); return null;
                    case Code.Dup: { Val v = Pop(s); Push(s, v); Push(s, v); return null; }
                    case Code.Pop: Pop(s); return null;
                    case Code.Add: case Code.Sub: case Code.Mul: case Code.And: case Code.Or: case Code.Xor:
                    case Code.Shl: case Code.Shr: case Code.Shr_Un: case Code.Div: case Code.Rem: case Code.Div_Un: case Code.Rem_Un:
                    case Code.Add_Ovf: case Code.Add_Ovf_Un: case Code.Sub_Ovf: case Code.Sub_Ovf_Un: case Code.Mul_Ovf: case Code.Mul_Ovf_Un:
                    {
                        Val b = Pop(s), a = Pop(s);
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
                        Push(s, Compare(i.OpCode.Code, a, b));
                        return null;
                    }
                    case Code.Conv_I4: case Code.Conv_U4: case Code.Conv_I: case Code.Conv_U: case Code.Conv_Ovf_I4: case Code.Conv_Ovf_U4:
                    case Code.Conv_Ovf_I4_Un: case Code.Conv_Ovf_U4_Un:
                    {
                        Val a = Pop(s);
                        Push(s, a.Kind == Kind.Int ? a : Val.U);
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
                        int truth = a.Kind == Kind.Int ? (a.I != 0 ? 1 : 0) : a.Kind == Kind.Null ? 0 : a.Kind == Kind.Obj ? 1 : -1;
                        Branch(s, work, (Instruction)i.Operand, truth < 0 ? -1 : (truth == 1) == (Long(i.OpCode.Code) == Code.Brtrue) ? 1 : 0, ref next);
                        return null;
                    }
                    case Code.Beq: case Code.Bne_Un: case Code.Bge: case Code.Bge_Un: case Code.Bgt: case Code.Bgt_Un:
                    case Code.Ble: case Code.Ble_Un: case Code.Blt: case Code.Blt_Un:
                    {
                        Val b = Pop(s), a = Pop(s);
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
                        if (i.OpCode.Code == Code.Newobj) { Push(s, Val.Obj(r.DeclaringType.FullName)); return null; }
                        if (onCall != null) onCall(i, r.HasThis ? callArgs.Skip(1).ToArray() : callArgs);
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
            bool aRef = a.Kind == Kind.Null || a.Kind == Kind.Obj, bRef = b.Kind == Kind.Null || b.Kind == Kind.Obj;
            if (aRef && bRef && (a.Kind == Kind.Null || b.Kind == Kind.Null))
            {
                // A new object against null: never equal; `obj > null` (cgt.un) is the C# compiler's `obj != null`.
                bool equal = a.Kind == b.Kind;
                if (op == Code.Ceq) return Val.Int(equal ? 1 : 0);
                if (op == Code.Cgt_Un) return Val.Int(a.Kind == Kind.Obj && b.Kind == Kind.Null ? 1 : 0);
            }
            return Val.U;
        }
    }
}
