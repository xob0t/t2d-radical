"""Tests for the scene preload pass (recovered/passes/ScenePreload.cs) on synthetic IL, through Radical's repair driver
as this repo's game pack builds it. No game file is read and nothing is run against a game.

    python -I -m unittest discover -s recovered/tests -v

The driver must be built first: `python -I recovered/build.py tools` writes
work/recovered/bin/RecoveredRepairs/RecoveredRepairs.exe with the pack's rules and passes. Without it these tests are
skipped.

The synthetic Assembly-CSharp has T2D's shape where the pass looks: Transition.start, update and getApp, Main.app,
Game.loadScriptByLevelID, GameMap.loadFile, MissionBriefing.start, and every App class the pass's table names. Its
variants are the mutations of t2d-radical#17's review, each of which the pass accepted before:
  - CONSTSWITCH: getApp switches on a constant, not its argument;
  - REROUTE7: Transition.update sends 8 to getApp(15), and 7 to getApp(7), with the getApp(15) call still there;
  - STORED: Transition.start stores another value to nextApp than its argument.
The first two must fail the pass, which then writes nothing. The third must pass, and name what start stored: the pass
reads Transition.nextApp and Transition.dir, the fields update reads at the cut.

A harness runs the passed assembly with Radical.TexturePack.Preload made a managed method that records its calls (the
Shaper), and checks what each hook names. With Preload throwing, the first call fails and every later hook does nothing,
and the game's own code runs as without the pass (the review: hint work outside the hooks' catch could throw into the
game).

Everything is written under work/tests/.
"""

import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "scripts"))
import locate  # noqa: E402

WORK = locate.WORK
OUT = WORK / "tests" / "recovered"
BIN = WORK / "recovered" / "bin" / "RecoveredRepairs"
CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")

# { id: (namespace, class) }: as ScenePreload.Apps, with the namespace the game has each class in.
APPS = {
    2: ("apps", "ReefLogo"), 4: ("apps", "MainMenu"), 8: ("apps", "LevelSelect"), 9: ("apps", "EndScreen"),
    11: ("cutscenes", "GarageScene"), 12: ("cutscenes", "DysonExteriorScene"), 13: ("cutscenes", "DysonInteriorScene"),
    14: ("cutscenes", "DysonSpared"), 15: ("apps", "MissionBriefing"), 16: ("apps", "ContinueScreen"),
    19: ("apps", "Credits"), 22: ("apps", "MusicPlayer"), 23: ("apps", "HighscoreTable"), 25: ("apps", "InfiniteModeMenu"),
    26: ("apps", "BossRushMenu"), 27: ("apps", "InifiniteOrBossRushSummary"), 33: ("apps", "LevelControls"),
    34: ("cutscenes", "DesertTownIntro"), 35: ("apps", "Database"), 36: ("cutscenes", "ArcadeEnding"),
    37: ("cutscenes", "Attract"), 39: ("cutscenes", "DreamSequence"), 41: ("cutscenes", "DesertTownSpriteIntro"),
    42: ("cutscenes", "SteelMillSarahKillsDysonOutro"), 43: ("cutscenes", "SteelMillMonologue"), 44: ("apps", "Conclusion"),
}
OUTRO_CUTSCENES = [
    "FW1Outro", "T1000IntroCutscene", "InterrogationCutscene", "HospitalOutro", "FW2Outro", "CyberdyneHQOutro",
    "FreewayChaseOutro", "SteelMillOutro", "SarahSparesDysonEnding", "DesertTownOutro", "FactoryOutro",
    "FW4Outro", "SarahKillsDysonEnding", "T800KillsDysonEnding",
]


def game_source():
    classes = {"apps": [], "cutscenes": []}
    for ns, cls in APPS.values():
        if cls != "MissionBriefing":  # written out below, with its start
            classes[ns].append(f"  public class {cls} : com.bitmapbureau.terminator.apps.App {{ }}")
    for cls in OUTRO_CUTSCENES + ["CompoundScene"]:
        classes["cutscenes"].append(f"  public class {cls} : com.bitmapbureau.terminator.apps.App {{ }}")
    cases = "\n".join(f"        case {i}: return new {ns}.{cls}();" for i, (ns, cls) in sorted(APPS.items()))
    cases += """
        case 5: case 28: case 29: case 31: case 40: return new game.Game();
        case 18: return new StartEngagement();
        case 38: return new cutscenes.CompoundScene();
        case 30:
#if WRONGRECEIVER
          switch (game.Game.previousScript.levelID) {
#else
          switch (game.Game.script.levelID) {
#endif
            case 0: return new cutscenes.FW1Outro();
            case 1: return new cutscenes.T1000IntroCutscene();
            case 2: return new cutscenes.InterrogationCutscene();
            case 3: return new cutscenes.HospitalOutro();
            case 4: return new cutscenes.FW2Outro();
            case 5: case 6: case 7: return new cutscenes.CyberdyneHQOutro();
            case 8: return new cutscenes.FreewayChaseOutro();
#if BADOUTROPATH
            case 9: return (game.Game.path == -3 || game.Game.path == -2) ? (apps.App)new cutscenes.SteelMillMonologue() : new cutscenes.SteelMillOutro();
#else
            case 9: return game.Game.path == -3 ? (apps.App)new cutscenes.SteelMillMonologue() : new cutscenes.SteelMillOutro();
#endif
            case 10: return new cutscenes.SarahSparesDysonEnding();
            case 11: return new cutscenes.DesertTownOutro();
            case 12: return new cutscenes.FactoryOutro();
            case 15: return game.Game.path == -1 ? (apps.App)new cutscenes.SarahKillsDysonEnding()
                          : game.Game.path == -3 ? (apps.App)new cutscenes.FW4Outro() : null;
            case 18: return new cutscenes.T800KillsDysonEnding();
#if OUTROLEVEL19
            case 19: return new cutscenes.FW1Outro();
#endif
            default: return null;
          }"""
    return """
using System;
using System.Collections.Generic;
using System.Reflection;
namespace com.bitmapbureau.terminator {
  public class StartEngagement : apps.App { }
  public static class Log { public static List<string> Lines = new List<string>(); public static void Add(string s) { Lines.Add(s); } }
  // What Radical.TexturePack.Preload does in the harness (the Shaper makes it call Record).
  public static class Recorder {
    public static List<string> Calls = new List<string>();
    public static int Attempts;
    public static bool Throw;
    public static int Record(string group, int priority) {
      Attempts++;
      if (Throw) throw new System.InvalidOperationException("no icall");
      Calls.Add(group + "/" + priority);
      return 1;
    }
  }
  public static class Main { public static apps.App app; }
  sealed class EvilToString {
    public override string ToString() { Transition.nextApp = 4; return ""; }
  }
  public static class Transition {
    public static int nextApp, dir, style, hold, currentApp, prevApp;
    public static double progress, speed;
    static void ClobberNextApp() { nextApp = 4; }
    static void HelperForEach() { Array.ForEach(new[] { 0 }, _ => nextApp = 4); }
    public static void start(int n, int d, int s) {
      if (dir != 0 && (dir != -1 || d != 1)) return;  // a fade already running
      Log.Add("start " + n + " " + d);
      dir = d;
      style = s;
      speed = 0.02;
      progress = d == 1 ? 0.0 : 1.0;
      if (dir == 1) prevApp = currentApp;
#if STORED
      nextApp = n == 2 ? 4 : n;
#else
      nextApp = n;
#endif
    }
    public static apps.App getApp(int id) {
#if CONSTSWITCH
      int k = 4;
      switch (k) {
#else
      switch (id) {
#endif
CASES
#if NOGROUPDRIFT
        case 17: return new apps.MainMenu();
#endif
        default: return null;
      }
    }
    public static void update() {
      if (hold > 0) { hold--; return; }
      progress += dir * speed;
      if (dir == 1 && progress >= 1) {
        dir = 0;
#if CALLCLOBBER
        ClobberNextApp();
#elif OPAQUEREFLECT
        typeof(Transition).InvokeMember("ClobberNextApp", BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.InvokeMethod, null, null, null);
#elif OPAQUEVIRTUAL
        string.Concat((object)new EvilToString(), "");
#elif OPAQUEFOREACH
        HelperForEach();
#elif UPDATEMUTATESPATH
        game.Game.path = -3;
#endif
        int n = nextApp;
        if (n == 0) Log.Add("quit");
        else if (n == 6) Log.Add("next scene");
#if REROUTE7
        else if (n == 8) { currentApp = 5; Main.app = getApp(15); Main.app.start(); }
#else
        else if (n == 7) { currentApp = 5; Main.app = getApp(15); Main.app.start(); }
#endif
        else if (n == 10 || n == 24) Log.Add("state " + n);
        else { currentApp = n; Main.app = getApp(nextApp); if (Main.app != null) Main.app.start(); }
      }
    }
  }
}
namespace com.bitmapbureau.terminator.scripts {
  public class Script { public int levelID; }
}
namespace com.bitmapbureau.terminator.apps {
  public class App { public virtual void start() { } }
  public class MissionBriefing : App {
    public bool forceControlsExplanation;
#if STATICBRIEFING
    public new static void start() { Log.Add("briefing"); }
#elif INTBRIEFING
    public new int start() { Log.Add("briefing"); return 1; }
#else
    public override void start() { Log.Add(forceControlsExplanation ? "briefing, tutorial next" : "briefing"); }
#endif
  }
APPS
}
namespace com.bitmapbureau.terminator.cutscenes {
CUTSCENES
}
namespace com.bitmapbureau.terminator.game {
  public class Game : com.bitmapbureau.terminator.apps.App {
    public static bool showTutorials;
    public static int path;
    public static scripts.Script script;
    public static scripts.Script previousScript;
    static void Mutate(ref int x) { x = 99; }
    public static void loadScriptByLevelID(int levelID) {
#if LDARGA
      Mutate(ref levelID);
#endif
      Log.Add("script " + levelID);
    }
  }
  public static class GameMap {
    public static int loop0Left;
    public static void loadFile(int map, int level) {
#if LOOP0
    again:
      Log.Add("map " + map + " " + level);
      if (--loop0Left > 0) goto again;
#else
      Log.Add("map " + map + " " + level);
#endif
    }
  }
}
""".replace("CASES", cases).replace("APPS", "\n".join(classes["apps"])).replace(
        "CUTSCENES", "\n".join(classes["cutscenes"]))


# Makes Radical.TexturePack::Preload a managed method that calls Recorder.Record (the harness has no Radical).
SHAPER = """
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;
static class S {
  static int Main(string[] a) {
    var m = ModuleDefinition.ReadModule(a[0]);
    var preload = m.GetType("Radical.TexturePack").Methods.Single(x => x.Name == "Preload");
    var record = m.GetType("com.bitmapbureau.terminator.Recorder").Methods.Single(x => x.Name == "Record");
    preload.ImplAttributes = MethodImplAttributes.IL | MethodImplAttributes.Managed;
    preload.Body = new MethodBody(preload);
    var il = preload.Body.GetILProcessor();
    il.Emit(OpCodes.Ldarg_0);
    il.Emit(OpCodes.Ldarg_1);
    il.Emit(OpCodes.Call, record);
    il.Emit(OpCodes.Ret);
    m.Write(a[1]);
    return 0;
  }
}
"""

# Drives the hooks through the game's own methods; prints what Preload was called with and the game's log.
HARNESS = """
using com.bitmapbureau.terminator;
using com.bitmapbureau.terminator.apps;
using com.bitmapbureau.terminator.game;
using com.bitmapbureau.terminator.scripts;
static class H {
  static void Cut(int next, int d) { Transition.dir = 0; Transition.start(next, d, 0); }
  static int Main(string[] a) {
    Recorder.Throw = a.Length > 0 && a[0] == "throw";
    Cut(4, 1);            // app:MainMenu, for now
    Cut(7, 1);            // the next level's briefing: getApp(15)
    Cut(2, 1);            // app:ReefLogo (STORED: start stores 4)
    Cut(6, 1);            // the level's next scene: not named here (its map is)
    Cut(4, -1);           // a fade in: not named
    // id 30 (CLASS_CUTSCENE): outro by Game.script.levelID and Game.path
    Game.script = new Script { levelID = 5 }; Cut(30, 1);   // app:CyberdyneHQOutro
    Game.script = new Script { levelID = 9 }; Game.path = 0; Cut(30, 1);   // app:SteelMillOutro
    Game.script = new Script { levelID = 9 }; Game.path = -3; Cut(30, 1);  // app:SteelMillMonologue
    Game.script = new Script { levelID = 15 }; Game.path = -1; Cut(30, 1); // app:SarahKillsDysonEnding
    Game.script = new Script { levelID = 15 }; Game.path = -3; Cut(30, 1); // app:FW4Outro
    Game.script = new Script { levelID = 15 }; Game.path = 0; Cut(30, 1);  // null -> not named
    Game.script = null; Cut(30, 1);                                         // null script -> not named
    com.bitmapbureau.terminator.Main.app = new Game();
    Game.loadScriptByLevelID(3);
    com.bitmapbureau.terminator.Main.app = new MissionBriefing();
    Game.loadScriptByLevelID(5);
    com.bitmapbureau.terminator.Main.app = new MainMenu();
    Game.loadScriptByLevelID(6);  // a menu's preview: not named
    GameMap.loop0Left = (a.Length > 0 && a[0] == "loop2") ? 2 : 1;
    GameMap.loadFile(2, 1);
    Game.showTutorials = true;
    new MissionBriefing { forceControlsExplanation = true }.start();
    Game.showTutorials = false;
    new MissionBriefing { forceControlsExplanation = true }.start();
    // The cut itself: update runs getApp as the game does.
    Transition.dir = 0; Transition.start(4, 1, 0); Transition.progress = 1.0; Transition.update();
    System.Console.WriteLine("calls=" + string.Join(",", Recorder.Calls) + " attempts=" + Recorder.Attempts);
    System.Console.WriteLine("game=" + string.Join(",", Log.Lines) + " app=" + com.bitmapbureau.terminator.Main.app.GetType().Name);
    return 0;
  }
}
"""

PLAIN_CALLS = ("calls=app:MainMenu/0,app:MissionBriefing/0,app:ReefLogo/0,"
               "app:CyberdyneHQOutro/0,app:SteelMillOutro/0,app:SteelMillMonologue/0,"
               "app:SarahKillsDysonEnding/0,app:FW4Outro/0,"
               "level:3/0,level:5/1,map:2/0,app:LevelControls/1,app:MainMenu/0 attempts=13")
GAME_LOG = ("game=start 4 1,start 7 1,start 2 1,start 6 1,start 4 -1,"
            "start 30 1,start 30 1,start 30 1,start 30 1,start 30 1,start 30 1,start 30 1,"
            "script 3,script 5,script 6,map 2 1,"
            "briefing, tutorial next,briefing, tutorial next,start 4 1 app=MainMenu")


def fresh(name):
    d = OUT / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    return d


class ScenePreloadPass(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exe = BIN / "RecoveredRepairs.exe"
        cls.ildump = BIN / "ILDump.exe"
        if not cls.exe.is_file() or not CSC.is_file():
            raise unittest.SkipTest("RecoveredRepairs.exe isn't built (python -I recovered/build.py tools)")
        cls.dir = fresh("scene-preload")
        (cls.dir / "Game.cs").write_text(game_source(), encoding="utf-8")
        (cls.dir / "Shaper.cs").write_text(SHAPER, encoding="utf-8")
        (cls.dir / "H.cs").write_text(HARNESS, encoding="utf-8")
        shutil.copy2(BIN / "Mono.Cecil.dll", cls.dir)
        cls.csc(cls.dir / "Shaper.exe", cls.dir / "Shaper.cs", f"-r:{cls.dir / 'Mono.Cecil.dll'}")
        variants = {
            "plain": None, "constswitch": "CONSTSWITCH", "reroute7": "REROUTE7", "stored": "STORED",
            "callclobber": "CALLCLOBBER", "nogroupdrift": "NOGROUPDRIFT", "ldarga": "LDARGA",
            "staticbriefing": "STATICBRIEFING", "intbriefing": "INTBRIEFING", "loop0": "LOOP0",
            "opaquereflect": "OPAQUEREFLECT", "opaquevirtual": "OPAQUEVIRTUAL", "opaqueforeach": "OPAQUEFOREACH",
            "badoutropath": "BADOUTROPATH", "outrolevel19": "OUTROLEVEL19",
            "wrongreceiver": "WRONGRECEIVER", "updatemutatespath": "UPDATEMUTATESPATH",
        }
        for variant, define in variants.items():
            d = cls.dir / variant
            d.mkdir()
            cls.csc(d / "Assembly-CSharp.dll", cls.dir / "Game.cs", *([f"-define:{define}"] if define else []))

    @classmethod
    def csc(cls, out, src, *extra):
        target = "-target:exe" if str(out).endswith(".exe") else "-target:library"
        r = subprocess.run([str(CSC), "-nologo", "-optimize+", target, f"-out:{out}", *extra, str(src)],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stdout

    def run_pass(self, variant):
        d = self.dir / variant
        out = d / "out"
        if out.exists():
            shutil.rmtree(out)
        out.mkdir()
        r = subprocess.run([str(self.exe), "pass", "ScenePreload", str(d / "Assembly-CSharp.dll"), str(out / "Assembly-CSharp.dll")],
                           capture_output=True, text=True)
        return r.returncode, r.stdout, out / "Assembly-CSharp.dll"

    def harness(self, dll, *args):
        # Preload made managed, beside the harness.
        run = dll.parent / "run"
        if run.exists():
            shutil.rmtree(run)
        run.mkdir()
        r = subprocess.run([str(self.dir / "Shaper.exe"), str(dll), str(run / "Assembly-CSharp.dll")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.csc(run / "H.exe", self.dir / "H.cs", f"-r:{run / 'Assembly-CSharp.dll'}")
        r = subprocess.run([str(run / "H.exe"), *args], capture_output=True, text=True, cwd=run, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.strip().splitlines()

    def test_pass_hooks_four_sites(self):
        rc, out, dll = self.run_pass("plain")
        self.assertEqual(rc, 0, out)
        self.assertIn("Assembly-CSharp: pass ScenePreload, 4 sites", out)
        self.assertIn("SCENE-PRELOAD Radical.TexturePack::Preload (InternalCall) and Radical.ScenePreload added; 27 App entries + 15 outro cutscenes, "
                      "checked against Transition.update's and getApp's data flow for ids 0 to 44", out)
        self.assertTrue(dll.is_file())

    def test_hooks_name_the_scenes(self):
        rc, out, dll = self.run_pass("plain")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.harness(dll), [PLAIN_CALLS, GAME_LOG])

    def test_constant_switch_fails(self):
        # getApp switching on a constant: every id makes MainMenu. The old shape check (`ldc.i4.s -2; add; switch`
        # anywhere) and a first-newobj walk of the cases didn't look at the switch's input.
        rc, out, dll = self.run_pass("constswitch")
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR scene preload: getApp(2) returns {com.bitmapbureau.terminator.apps.MainMenu}, not a new ReefLogo", out)
        self.assertFalse(dll.exists())

    def test_rerouted_seven_fails(self):
        # 7 sent to getApp(7) and 8 to getApp(15): the getApp(15) call is still there, which the old check looked for.
        rc, out, dll = self.run_pass("reroute7")
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR scene preload: Transition.update hands getApp {7} for nextApp = 7, not {15}", out)
        self.assertIn("ERROR scene preload: Transition.update hands getApp {15} for nextApp = 8, not {8}", out)
        self.assertFalse(dll.exists())

    def test_changed_store_names_what_was_stored(self):
        # start stores 4 for 2: the hook reads Transition.nextApp, so it names MainMenu, which update will make, and
        # not ReefLogo, start's argument. Before, it passed start's argument.
        rc, out, dll = self.run_pass("stored")
        self.assertEqual(rc, 0, out)
        calls = self.harness(dll)[0]
        self.assertTrue(calls.startswith("calls=app:MainMenu/0,app:MissionBriefing/0,app:MainMenu/0,app:CyberdyneHQOutro/0"), calls)
        self.assertNotIn("ReefLogo", calls)

    def test_call_clobbering_nextapp_fails(self):
        # Flow.Step must invalidate tracked fields across calls that may write them.
        rc, out, dll = self.run_pass("callclobber")
        self.assertEqual(rc, 1, out)
        self.assertIn("Transition.update hands getApp {?, 15}", out)
        self.assertFalse(dll.exists())

    def test_nogroup_id_changing_fails(self):
        # NoGroup id 17 returning MainMenu instead of null must fail CheckApps.
        rc, out, dll = self.run_pass("nogroupdrift")
        self.assertEqual(rc, 1, out)
        self.assertIn("NoGroup getApp(17) returns {com.bitmapbureau.terminator.apps.MainMenu}, not null", out)
        self.assertFalse(dll.exists())

    def test_ldarga_on_arg0_fails(self):
        rc, out, dll = self.run_pass("ldarga")
        self.assertEqual(rc, 1, out)
        self.assertIn("stores to or takes the address of its first argument", out)
        self.assertFalse(dll.exists())

    def test_bad_briefing_start_signature_fails(self):
        for variant in ("staticbriefing", "intbriefing"):
            with self.subTest(variant=variant):
                rc, out, dll = self.run_pass(variant)
                self.assertEqual(rc, 1, out)
                self.assertIn("instance void .start()", out)
                self.assertFalse(dll.exists())

    def test_opaque_external_calls_clobber_nextapp(self):
        # Reflection (Type.InvokeMember), virtual dispatch via BCL (string.Concat -> ToString override), and
        # helper-wrapped delegate callbacks (Array.ForEach) must all clobber tracked fields and fail the pass.
        for variant in ("opaquereflect", "opaquevirtual", "opaqueforeach"):
            with self.subTest(variant=variant):
                rc, out, dll = self.run_pass(variant)
                self.assertEqual(rc, 1, out)
                self.assertIn("Transition.update hands getApp {?, 15}", out)
                self.assertFalse(dll.exists())

    def test_bad_outro_fallback_path_fails(self):
        # Adding a hidden route on path == -2 for level 9 (same return union, path 0 still returns fallback) must fail.
        rc, out, dll = self.run_pass("badoutropath")
        self.assertEqual(rc, 1, out)
        self.assertIn("getApp(30) levelID=9 path=-2 returns {com.bitmapbureau.terminator.cutscenes.SteelMillMonologue}, not SteelMillOutro", out)
        self.assertFalse(dll.exists())

    def test_outro_level_outside_range_fails(self):
        # Adding a new cutscene at levelID 19 (outside 0..18) must fail.
        rc, out, dll = self.run_pass("outrolevel19")
        self.assertEqual(rc, 1, out)
        self.assertIn("getApp(30) out-of-range levelID=19 returns {com.bitmapbureau.terminator.cutscenes.FW1Outro}, not null", out)
        self.assertFalse(dll.exists())

    def test_wrong_outro_script_receiver_fails(self):
        # Switching on Game.previousScript.levelID instead of Game.script.levelID must fail.
        rc, out, dll = self.run_pass("wrongreceiver")
        self.assertEqual(rc, 1, out)
        self.assertIn("getApp(30) levelID=0 returns {", out)
        self.assertFalse(dll.exists())

    def test_update_mutating_outro_inputs_fails(self):
        # Writing Game.path in Transition.update before getApp(30) must fail.
        rc, out, dll = self.run_pass("updatemutatespath")
        self.assertEqual(rc, 1, out)
        self.assertIn("Transition.update writes or clobbers Game.path, Game.script or Script.levelID before getApp(30)", out)
        self.assertFalse(dll.exists())

    def test_prepend_with_branch_to_first_instruction(self):
        # Verify the input genuinely branches to instruction 0 (IL_0000), and that Prepend keeps that branch on
        # the original instruction 0 rather than the prepended hook.
        before = subprocess.run([str(self.ildump), str(self.dir / "loop0" / "Assembly-CSharp.dll"), "GameMap::loadFile"],
                                capture_output=True, text=True).stdout
        self.assertRegex(before, r"\b(b[\w.]+)\s+IL_0000\b", before)
        rc, out, dll = self.run_pass("loop0")
        self.assertEqual(rc, 0, out)
        after = subprocess.run([str(self.ildump), str(dll), "GameMap::loadFile"], capture_output=True, text=True).stdout
        il_lines = [l.strip() for l in after.splitlines() if l.strip().startswith("IL_")]
        self.assertTrue(il_lines[0].startswith("IL_0000: ldarg.0"), after)
        self.assertIn("call System.Void Radical.ScenePreload::Map(System.Int32)", il_lines[1], after)
        orig0_label = il_lines[2].split(":", 1)[0]
        self.assertNotRegex(after, r"\b(b[\w.]+)\s+IL_0000\b", after)
        self.assertRegex(after, rf"\b(b[\w.]+)\s+{orig0_label}\b", after)
        # Runtime check: looping twice runs the body twice ("map 2 1,map 2 1") but calls the preload hook once.
        calls, game = self.harness(dll, "loop2")
        self.assertEqual(calls, PLAIN_CALLS)
        self.assertEqual(game, GAME_LOG.replace("map 2 1,", "map 2 1,map 2 1,"))

    def test_apps_and_outros_agree_with_scenes_json(self):
        # Every app:* key in the Vita port's scenes.json must be hooked by ScenePreload (Apps or Outros), except
        # app:BBSplash which Main.init instantiates directly at start-up without Transition.getApp.
        try:
            scenes_file = locate.port() / "tools" / "downgrade" / "atlas" / "scenes.json"
        except SystemExit as e:
            self.skipTest(f"no T2D port here ({e})")
        if not scenes_file.is_file():
            self.skipTest(f"no {scenes_file}")
        scenes = json.loads(scenes_file.read_text(encoding="utf-8"))
        scene_apps = {k[4:] for s in scenes["scenes"] for k in s.get("keys", []) if k.startswith("app:")}
        src = (HERE.parent / "passes" / "ScenePreload.cs").read_text(encoding="utf-8")
        apps_block = src.split("public static readonly object[][] Apps =")[1].split("};")[0]
        outros_block = src.split("public static readonly object[][] Outros =")[1].split("};")[0]
        hooked = set(re.findall(r'"([A-Za-z0-9_]+)"', apps_block)) | set(re.findall(r'"([A-Za-z0-9_]+)"', outros_block))
        self.assertEqual(hooked | {"BBSplash"}, scene_apps)
        self.assertNotIn("BBSplash", hooked)

    def test_failing_icall_never_reaches_the_game(self):
        # Preload throws: the first hook's call fails inside its try, every later hook does nothing (one attempt in
        # all, so no key is made either), and the game's own code runs exactly as it does when Preload works.
        rc, out, dll = self.run_pass("plain")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.harness(dll, "throw"), ["calls= attempts=1", GAME_LOG])

    def test_hooks_are_guarded_whole(self):
        # Every hook: a try that catches everything from its first instruction, its handler to the final ret; no
        # static constructor to run outside it.
        rc, out, dll = self.run_pass("plain")
        self.assertEqual(rc, 0, out)
        dump = subprocess.run([str(self.ildump), str(dll), "Radical.ScenePreload::"], capture_output=True, text=True).stdout
        self.assertNotIn(".cctor", dump)
        for hook in ("Next()", "Level(Int32)", "Map(Int32)", "Briefing(MissionBriefing)"):
            body = dump.split("== Radical.ScenePreload::" + hook)[1].split("\n== ")[0]
            lines = body.strip().splitlines()
            handlers = [l.strip() for l in lines if l.strip().startswith("handler")]
            self.assertEqual(len(handlers), 2, body)
            self.assertTrue(handlers[1].startswith("handler Catch try 0000.."), body)
            self.assertTrue(handlers[1].endswith("catch System.Object"), body)
            first = [l.strip() for l in lines if l.strip().startswith("IL_")]
            self.assertTrue(first[0].startswith("IL_0000: ldsfld System.Boolean Radical.ScenePreload::off"), body)
            self.assertTrue(first[-1].endswith(": ret"), body)
            self.assertEqual(sum(1 for l in first if l.endswith(": ret")), 1, body)


if __name__ == "__main__":
    unittest.main()
