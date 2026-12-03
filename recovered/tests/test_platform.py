"""Tests for the Steam removal: the platform pass (recovered/passes/Platform.cs) on synthetic IL, through Radical's
repair driver as this repo's game pack builds it. No game file is read and nothing is run against a game.

    python -I -m unittest discover -s recovered/tests -v

The driver must be built first: `python -I recovered/build.py tools` (or any repair run) writes
work/recovered/bin/RecoveredRepairs/RecoveredRepairs.exe with the pack's rules and passes. Without it these tests are
skipped.

The platform pass runs on a synthetic Assembly-CSharp built against a synthetic Steamworks whose every method throws
(it stands in for nothing: it only gives the game code something to name). After the pass the assembly names
Steamworks nowhere and has no reference to it, and a harness run with no Steamworks.dll beside it shows the behaviour:
UnityMain.Start runs Main.main without Steam, initUtils sets STEAM_BUILD and STEAM_DECK false, the game's own
achievement unlock stays, systemLanguageSteam is systemLanguageStandalone. A drifted game (the Steam check written
differently) and a Steamworks call no rule covers each fail the pass, which then writes nothing. The pass runs as the
pack runs it: `pass Platform` with the pack's --forbid Steamworks and --forbid-native steam_api.

Radical's own tests cover the build identity check, the driver's pass and forbid hooks and the bind check on synthetic
packs (tools/recovered/tests there).

Everything is written under work/tests/.
"""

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
# As the pack runs the pass on Assembly-CSharp (recovered/game-pack.json).
FORBID = ["--forbid", "Steamworks", "--forbid-native", "steam_api"]


def fresh(name):
    d = OUT / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    return d


# Steamworks.NET's shape, as the game names it; every body throws.
STEAMWORKS = """
namespace Steamworks {
  public static class SteamUserStats {
    public static bool SetAchievement(string name) { throw new System.NotSupportedException(); }
    public static bool SetStat(string name, int value) { throw new System.NotSupportedException(); }
    public static bool StoreStats() { throw new System.NotSupportedException(); }
  }
  public static class SteamFriends {
    public static string GetPersonaName() { throw new System.NotSupportedException(); }
  }
  public static class InteropHelp {
    public static void TestIfAvailableClient() { throw new System.NotSupportedException(); }
    public static string PtrToStringUTF8(System.IntPtr p) { throw new System.NotSupportedException(); }
  }
  public static class CSteamAPIContext {
    public static System.IntPtr GetSteamUtils() { throw new System.NotSupportedException(); }
    public static System.IntPtr GetSteamApps() { throw new System.NotSupportedException(); }
  }
  public static class NativeMethods {
    public static bool ISteamUtils_IsSteamRunningOnSteamDeck(System.IntPtr p) { throw new System.NotSupportedException(); }
    public static System.IntPtr ISteamApps_GetCurrentGameLanguage(System.IntPtr p) { throw new System.NotSupportedException(); }
    public static bool ISteamApps_BIsDlcInstalled(System.IntPtr p, uint id) { throw new System.NotSupportedException(); }
  }
  public static class SteamAPI {
    public static bool InitEx() { throw new System.NotSupportedException(); }
    public static bool RestartAppIfNecessary(uint id) { throw new System.NotSupportedException(); }
  }
  public struct SteamLeaderboard_t { public ulong m; }
  public struct GameOverlayActivated_t { public byte m; }
  public struct LeaderboardFindResult_t { public SteamLeaderboard_t h; }
  public struct LeaderboardScoreUploaded_t { public int m; }
  public struct LeaderboardScoresDownloaded_t { public int m; }
  public delegate void SteamAPIWarningMessageHook_t(int severity, System.Text.StringBuilder text);
  public sealed class Callback<T> {
    public delegate void DispatchDelegate(T param);
    public static Callback<T> Create(DispatchDelegate d) { throw new System.NotSupportedException(); }
  }
  public sealed class CallResult<T> {
    public delegate void APIDispatchDelegate(T param, bool failure);
    public static CallResult<T> Create(APIDispatchDelegate d) { throw new System.NotSupportedException(); }
  }
}
"""

# The game's Steam code, as Rewind's output and the port's repairs leave it (the shapes Platform.cs's rules name).
# DRIFT: UnityMain.Start checks Steam another way. EXTRA: a Steamworks call no rule covers. OVERLOAD: a setSteamDeck(int)
# beside setSteamDeck(). SIGDRIFT: setSteamDeck takes an int. ATTRS: Steamworks types in attribute arguments.
GAME = """
using System.Collections.Generic;
using Steamworks;
namespace AOT { public class MonoPInvokeCallbackAttribute : System.Attribute { public MonoPInvokeCallbackAttribute(System.Type t) {} } }
public class TypesAttribute : System.Attribute { public TypesAttribute(System.Type[] t) {} }
public class BoxAttribute : System.Attribute { public BoxAttribute(object o) {} public object[] Many; }
#if ATTRS
// Steamworks types inside attribute arguments: a Type[], a boxed typeof, and an object[] named argument.
[Types(new[] { typeof(SteamLeaderboard_t) })] public class TaggedArray {}
[Box(typeof(GameOverlayActivated_t))] public class TaggedBoxed {}
[Box(1, Many = new object[] { 2, typeof(LeaderboardFindResult_t) })] public class TaggedNamed {}
#endif
namespace com.twissgreen.engine.utils {
  public static class Utils {
    public static bool CONSOLE_BUILD, STEAM_BUILD, STEAM_DECK, VIBRATION_BUILD, FULL_SCREEN, NO_EXIT;
    public static int language = -2;
    public static void initUtils() {
      STEAM_BUILD = true;
      InteropHelp.TestIfAvailableClient();
      STEAM_DECK = NativeMethods.ISteamUtils_IsSteamRunningOnSteamDeck(CSteamAPIContext.GetSteamUtils());
      FULL_SCREEN = true;
      NO_EXIT = false;
      VIBRATION_BUILD = true;
    }
#if SIGDRIFT
    public static void setSteamDeck(int v) {
#else
    public static void setSteamDeck() {
#endif
      InteropHelp.TestIfAvailableClient();
      STEAM_DECK = NativeMethods.ISteamUtils_IsSteamRunningOnSteamDeck(CSteamAPIContext.GetSteamUtils());
    }
#if OVERLOAD
    // Not Steam's: the stub rule names setSteamDeck() by its signature and leaves this one alone.
    public static void setSteamDeck(int v) { STEAM_DECK = v != 0; }
#endif
    public static int systemLanguageSteam() {
      InteropHelp.TestIfAvailableClient();
      string s = InteropHelp.PtrToStringUTF8(NativeMethods.ISteamApps_GetCurrentGameLanguage(CSteamAPIContext.GetSteamApps()));
      if (s == "english") return 0;
      return systemLanguageStandalone();
    }
    public static int systemLanguageStandalone() { return 7; }
  }
}
namespace com.twissgreen.unity {
  public class LeaderboardState { public string Name; public SteamLeaderboard_t Handle; public int[] topTenScore = new int[10]; }
  public class SteamManager {
    public bool m_bInitialized;
    static SteamManager s_instance;
    static Dictionary<string, LeaderboardState> _boards = new Dictionary<string, LeaderboardState>();
    static List<CallResult<LeaderboardFindResult_t>> _pendingFinds = new List<CallResult<LeaderboardFindResult_t>>();
    static List<CallResult<LeaderboardScoreUploaded_t>> _pendingUploads = new List<CallResult<LeaderboardScoreUploaded_t>>();
    static List<CallResult<LeaderboardScoresDownloaded_t>> _pendingDownloads = new List<CallResult<LeaderboardScoresDownloaded_t>>();
    Callback<GameOverlayActivated_t> m_GameOverlayActivated;
    SteamAPIWarningMessageHook_t m_SteamAPIWarningMessageHook;
    public static SteamManager getInstance() { if (s_instance == null) s_instance = new SteamManager(); return s_instance; }
    [AOT.MonoPInvokeCallback(typeof(SteamAPIWarningMessageHook_t))]
    static void SteamAPIDebugTextHook(int severity, System.Text.StringBuilder text) { }
    void Awake() {
      if (SteamAPI.RestartAppIfNecessary(1)) { System.Environment.Exit(1); return; }
      m_bInitialized = SteamAPI.InitEx();
      if (!m_bInitialized) System.Environment.Exit(1);
    }
    void OnEnable() {
      m_GameOverlayActivated = Callback<GameOverlayActivated_t>.Create(OnGameOverlayActivated);
      m_SteamAPIWarningMessageHook = SteamAPIDebugTextHook;
    }
    void OnGameOverlayActivated(GameOverlayActivated_t p) { }
    public static bool FindLeaderboard(string name) {
      var cr = CallResult<LeaderboardFindResult_t>.Create((r, f) => { _boards[name] = new LeaderboardState { Handle = r.h }; });
      _pendingFinds.Add(cr);
      return true;
    }
    public static string persona() { return SteamFriends.GetPersonaName(); }
  }
  public class UnityMain {
#if DRIFT
    public void Start() { SteamManager m = SteamManager.getInstance(); if (m == null || !m.m_bInitialized) return; com.bitmapbureau.terminator.Main.main(); }
#else
    // SHAPER rewrites it in Rewind's shape of `if (!SteamManager.getInstance().m_bInitialized) return; Main.main();`
    public void Start() { SteamManager.getInstance(); com.bitmapbureau.terminator.Main.main(); }
#endif
    public bool dlcSteamFound(int id) { InteropHelp.TestIfAvailableClient(); return NativeMethods.ISteamApps_BIsDlcInstalled(CSteamAPIContext.GetSteamApps(), (uint)id); }
  }
  public static class Platform {
    public static void awardTrophy(int id, int x) {
      string n = (id + 1) + "_ACHIEVEMENT";
      if (n == null) return;
#if SHORTBR
      // Pad so a br.s across SetAchievement sits near the +127 limit; LongBranches widens it before mutating.
      int pad = id;
      for (int i = 0; i < 40; i++) pad = (pad * 3 + i) ^ 7;
      if (pad == 1234567) return;
#endif
      SteamUserStats.SetAchievement(n);
      SteamUserStats.StoreStats();
    }
    public static void mapTrophiesAndAward(int id, int x) { if (id == -1) return; string n = (id + 1) + "_ACHIEVEMENT"; SteamUserStats.SetAchievement(n); SteamUserStats.StoreStats(); }
    public static void sendEventTotalKills(int kills, int x) { SteamUserStats.SetStat("total_kills", kills); }
    public static void sendEventCompleteGame(int time, int count) { SteamUserStats.SetStat("quickest_completion_time", time); SteamUserStats.SetStat("total_completions", count); }
#if EXTRA
    public static string who() { return SteamFriends.GetPersonaName(); }
#endif
  }
}
namespace com.bitmapbureau.terminator { public class Main { public static bool started; public static void main() { started = true; } } }
namespace com.bitmapbureau.terminator.savedata {
  public class SaveStats {
    public static SaveStats sti = new SaveStats();
    public static bool nextLoadOk = true;
    public bool[] achievementUnlocked = new bool[32];
    public static bool setAchievementUnlocked(int id, bool val, bool save) {
      if (sti != null && sti.achievementUnlocked != null && id >= 0 && id < sti.achievementUnlocked.Length)
        sti.achievementUnlocked[id] = val;
      return val;
    }
    public static bool loadStats() {
      if (!nextLoadOk) return false;
      return true;
    }
  }
}
namespace com.bitmapbureau.terminator.ui {
  public static class Achievements {
    public static int banners;
    public static void unlock(int id, int x) {
      if (com.bitmapbureau.terminator.game.Game.mode == 8) return;
      if (com.bitmapbureau.terminator.savedata.SaveStats.sti.achievementUnlocked[id]) return;
      com.bitmapbureau.terminator.savedata.SaveStats.setAchievementUnlocked(id, true, false);
      if (!com.twissgreen.engine.utils.Utils.STEAM_BUILD) banners++;
      string n = (id + 1) + "_ACHIEVEMENT";
      SteamUserStats.SetAchievement(n);
      SteamUserStats.StoreStats();
    }
  }
}
namespace com.bitmapbureau.terminator.game {
  public static class Game {
    public static int mode;
    public static void storyModeCompleted() { SteamUserStats.SetStat("story_a", 1); SteamUserStats.SetStat("story_b", 2); }
  }
}
"""

# Writes UnityMain.Start as Rewind recovers it from the game (`m_bInitialized == 0`, then brtrue past the start-up),
# which csc doesn't emit: "plain". "reversed" is the check the other way round (`if (m_bInitialized) return;`,
# brfalse), and "swapped" keeps the instructions but swaps the arms (the branch goes to Main.main, the fall-through
# returns). Both must fail the pass.
SHAPER = """
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;
static class S {
  static int Main(string[] a) {
    var m = ModuleDefinition.ReadModule(a[0]);
    var start = m.GetType("com.twissgreen.unity.UnityMain").Methods.Single(x => x.Name == "Start");
    var get = m.GetType("com.twissgreen.unity.SteamManager").Methods.Single(x => x.Name == "getInstance");
    var flag = m.GetType("com.twissgreen.unity.SteamManager").Fields.Single(x => x.Name == "m_bInitialized");
    var main = m.GetType("com.bitmapbureau.terminator.Main").Methods.Single(x => x.Name == "main");
    start.Body = new MethodBody(start);
    var il = start.Body.GetILProcessor();
    Instruction end = il.Create(OpCodes.Nop), call = il.Create(OpCodes.Call, main);
    il.Emit(OpCodes.Nop);
    il.Emit(OpCodes.Call, get);
    il.Emit(OpCodes.Ldfld, flag);
    il.Emit(OpCodes.Ldc_I4_0);
    il.Emit(OpCodes.Ceq);
    if (a[2] == "swapped") {
      il.Emit(OpCodes.Brtrue_S, call);
      il.Emit(OpCodes.Nop);
      il.Emit(OpCodes.Ret);
    } else {
      il.Emit(a[2] == "reversed" ? OpCodes.Brfalse_S : OpCodes.Brtrue_S, end);
      il.Emit(OpCodes.Nop);
    }
    il.Append(call);
    il.Append(end);
    il.Emit(OpCodes.Ret);
    m.Write(a[1]);
    return 0;
  }
}
"""

# Runs the passed assembly with no Steamworks.dll beside it; prints what it saw.
HARNESS = """
using com.twissgreen.engine.utils;
using com.twissgreen.unity;
using com.bitmapbureau.terminator.ui;
using com.bitmapbureau.terminator.savedata;
using com.bitmapbureau.terminator.game;
static class H {
  static int Main() {
    new UnityMain().Start();
    Utils.initUtils();
    // Mode 8 must skip both SaveStats and trophy unlock.
    Game.mode = 8;
    Achievements.unlock(5, 0);
    Game.mode = 0;
    Achievements.unlock(2, 0);
    // Repeated unlock on already-unlocked achievement skips setAchievementUnlocked.
    Achievements.unlock(2, 0);
    // loadStats returning false must not sync trophies.
    SaveStats.sti.achievementUnlocked[7] = true;
    SaveStats.nextLoadOk = false;
    bool loadFail = SaveStats.loadStats();
    // loadStats returning true syncs all unlocked entries (2 and 7 -> trophy IDs 3 and 8).
    SaveStats.nextLoadOk = true;
    bool loadOk = SaveStats.loadStats();
    // Null sti / null achievementUnlocked on loadStats() == true must be guarded safely.
    var saved = SaveStats.sti;
    SaveStats.sti = new SaveStats { achievementUnlocked = null };
    SaveStats.loadStats();
    SaveStats.sti = null;
    SaveStats.loadStats();
    SaveStats.sti = saved;
    Platform.sendEventTotalKills(5, 0);
    Game.storyModeCompleted();
    Platform.awardTrophy(1, 0);
    System.Console.WriteLine("started=" + com.bitmapbureau.terminator.Main.started + " steam_build=" + Utils.STEAM_BUILD + " steam_deck=" + Utils.STEAM_DECK +
      " full_screen=" + Utils.FULL_SCREEN + " no_exit=" + Utils.NO_EXIT +
      " vibration=" + Utils.VIBRATION_BUILD + " unlocked2=" + SaveStats.sti.achievementUnlocked[2] +
      " unlocked5=" + SaveStats.sti.achievementUnlocked[5] + " banners=" + Achievements.banners +
      " loadFail=" + loadFail + " loadOk=" + loadOk +
      " language=" + Utils.systemLanguageSteam() + " dlc=" + new UnityMain().dlcSteamFound(3) +
      " instance=" + (SteamManager.getInstance() == null ? "null" : "set"));
    return 0;
  }
}
"""

# Makes Radical.Runtime::Target and Radical.Trophy::Unlock managed methods for testing without Radical.
TARGET_SHAPER = """
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;
static class T {
  static int Main(string[] a) {
    var m = ModuleDefinition.ReadModule(a[0]);
    var target = m.GetType("Radical.Runtime").Methods.Single(x => x.Name == "Target");
    target.ImplAttributes = MethodImplAttributes.IL | MethodImplAttributes.Managed;
    target.Body = new MethodBody(target);
    var il = target.Body.GetILProcessor();
    if (a[2] == "throw") {
      var ctor = m.ImportReference(typeof(System.MissingMethodException).GetConstructor(System.Type.EmptyTypes));
      il.Emit(OpCodes.Newobj, ctor);
      il.Emit(OpCodes.Throw);
    } else {
      il.Emit(OpCodes.Ldstr, a[2]);
      il.Emit(OpCodes.Ret);
    }

    var trophy = m.GetType("Radical.Trophy").Methods.Single(x => x.Name == "Unlock");
    trophy.ImplAttributes = MethodImplAttributes.IL | MethodImplAttributes.Managed;
    trophy.Body = new MethodBody(trophy);
    var til = trophy.Body.GetILProcessor();
    if (a[2] == "throw") {
      var ctor = m.ImportReference(typeof(System.MissingMethodException).GetConstructor(System.Type.EmptyTypes));
      til.Emit(OpCodes.Newobj, ctor);
      til.Emit(OpCodes.Throw);
    } else {
      var writeLine = m.ImportReference(typeof(System.Console).GetMethod("WriteLine", new[] { typeof(string) }));
      var concat = m.ImportReference(typeof(string).GetMethod("Concat", new[] { typeof(object), typeof(object) }));
      til.Emit(OpCodes.Ldstr, "TROPHY:");
      til.Emit(OpCodes.Ldarg_0);
      til.Emit(OpCodes.Box, m.TypeSystem.Int32);
      til.Emit(OpCodes.Call, concat);
      til.Emit(OpCodes.Call, writeLine);
      til.Emit(OpCodes.Ldc_I4_1);
      til.Emit(OpCodes.Ret);
    }
    m.Write(a[1]);
    return 0;
  }
}
"""


class PlatformPass(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exe = BIN / "RecoveredRepairs.exe"
        cls.ildump = BIN / "ILDump.exe"
        if not cls.exe.is_file() or not CSC.is_file():
            raise unittest.SkipTest("RecoveredRepairs.exe isn't built (python -I recovered/build.py tools)")
        cls.dir = fresh("platform")
        (cls.dir / "Steamworks.cs").write_text(STEAMWORKS, encoding="utf-8")
        (cls.dir / "Game.cs").write_text(GAME, encoding="utf-8")
        (cls.dir / "H.cs").write_text(HARNESS, encoding="utf-8")
        (cls.dir / "Shaper.cs").write_text(SHAPER, encoding="utf-8")
        (cls.dir / "TargetShaper.cs").write_text(TARGET_SHAPER, encoding="utf-8")
        cls.csc(cls.dir / "Steamworks.dll", cls.dir / "Steamworks.cs")
        shutil.copy2(BIN / "Mono.Cecil.dll", cls.dir)
        cls.csc(cls.dir / "Shaper.exe", cls.dir / "Shaper.cs", f"-r:{cls.dir / 'Mono.Cecil.dll'}")
        cls.csc(cls.dir / "TargetShaper.exe", cls.dir / "TargetShaper.cs", f"-r:{cls.dir / 'Mono.Cecil.dll'}")
        # variant: (define, the shape SHAPER gives UnityMain.Start; None keeps csc's)
        variants = {"plain": (None, "plain"), "drift": ("DRIFT", None), "extra": ("EXTRA", "plain"),
                    "reversed": (None, "reversed"), "swapped": (None, "swapped"), "overload": ("OVERLOAD", "plain"),
                    "sigdrift": ("SIGDRIFT", "plain"), "attrs": ("ATTRS", "plain"), "shortbr": ("SHORTBR", "plain")}
        for variant, (define, shape) in variants.items():
            d = cls.dir / variant
            d.mkdir()
            shutil.copy2(cls.dir / "Steamworks.dll", d)
            raw = (d / "csc" if shape else d) / "Assembly-CSharp.dll"  # the assembly's name is the file's
            raw.parent.mkdir(exist_ok=True)
            cls.csc(raw, cls.dir / "Game.cs", f"-r:{d / 'Steamworks.dll'}", *([f"-define:{define}"] if define else []))
            if shape:
                r = subprocess.run([str(cls.dir / "Shaper.exe"), str(raw), str(d / "Assembly-CSharp.dll"), shape],
                                   capture_output=True, text=True, cwd=d, timeout=60)
                assert r.returncode == 0, r.stdout + r.stderr
                shutil.rmtree(raw.parent)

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
        r = subprocess.run([str(self.exe), "pass", "Platform", str(d / "Assembly-CSharp.dll"),
                            str(out / "Assembly-CSharp.dll"), *FORBID], capture_output=True, text=True)
        return r.returncode, r.stdout, out / "Assembly-CSharp.dll"

    def refs(self, dll):
        r = subprocess.run([str(self.exe), "refs", str(dll), "Steamworks"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)
        return r.stdout.strip()

    def test_input_names_steamworks(self):
        self.assertNotIn(" 0 members at 0 sites", self.refs(self.dir / "plain" / "Assembly-CSharp.dll"))

    def test_pass_removes_every_reference(self):
        rc, out, dll = self.run_pass("plain")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.refs(dll), "Steamworks: 0 members at 0 sites in 0 methods; 0 other references")
        self.assertIn("PLATFORM assembly reference Steamworks", out)
        self.assertIn("PLATFORM prune field com.twissgreen.unity.LeaderboardState::Handle", out)
        self.assertIn("PLATFORM prune attribute [AOT.MonoPInvokeCallbackAttribute]", out)
        self.assertNotIn(b"Steamworks", dll.read_bytes())

    def test_behaviour_without_steamworks(self):
        rc, out, dll = self.run_pass("plain")
        self.assertEqual(rc, 0, out)
        # Check PC, Vita, and missing/throwing icall runtime behavior.
        cases = [
            ("pc", "True", "False"),
            ("vita", "False", "True"),
            ("throw", "True", "False"),
        ]
        for mode, want_fs, want_ne in cases:
            with self.subTest(mode=mode):
                run_dir = dll.parent / f"run-{mode}"
                if run_dir.exists():
                    shutil.rmtree(run_dir)
                run_dir.mkdir()
                shaped = run_dir / "Assembly-CSharp.dll"
                r = subprocess.run([str(self.dir / "TargetShaper.exe"), str(dll), str(shaped), mode],
                                   capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                harness = run_dir / "H.exe"
                self.csc(harness, self.dir / "H.cs", f"-r:{shaped}")
                self.assertFalse((run_dir / "Steamworks.dll").exists())
                r = subprocess.run([str(harness)], capture_output=True, text=True, cwd=run_dir, timeout=60)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                lines = r.stdout.strip().splitlines()
                trophy_lines = [ln for ln in lines if ln.startswith("TROPHY:")]
                summary_lines = [ln for ln in lines if not ln.startswith("TROPHY:")]
                self.assertEqual(len(summary_lines), 1, r.stdout)
                if mode == "throw":
                    self.assertEqual(trophy_lines, [])
                else:
                    # Live unlock(2) -> trophy 3, then loadStats()==true syncs unlocked[2]=3 and unlocked[7]=8.
                    self.assertEqual(trophy_lines, ["TROPHY:3", "TROPHY:3", "TROPHY:8"])
                self.assertEqual(
                    summary_lines[0],
                    f"started=True steam_build=False steam_deck=False full_screen={want_fs} no_exit={want_ne} "
                    f"vibration=True unlocked2=True unlocked5=False banners=1 loadFail=False loadOk=True "
                    f"language=7 dlc=False instance=null",
                )

    def test_drifted_game_fails(self):
        rc, out, dll = self.run_pass("drift")
        self.assertEqual(rc, 1, out)
        self.assertIn("platform sequence in com.twissgreen.unity.UnityMain::Start: 0 matches", out)
        self.assertFalse(dll.exists())

    def test_reversed_condition_fails(self):
        # `if (m_bInitialized) return;`: made true, the game would never start. The pinned brtrue doesn't match.
        rc, out, dll = self.run_pass("reversed")
        self.assertEqual(rc, 1, out)
        self.assertIn("platform sequence in com.twissgreen.unity.UnityMain::Start: 0 matches", out)
        self.assertFalse(dll.exists())

    def test_swapped_arms_fail(self):
        # The same instructions, but the branch goes to Main.main and the fall-through returns: the continuation
        # check sees that true wouldn't reach Main.main.
        rc, out, dll = self.run_pass("swapped")
        self.assertEqual(rc, 1, out)
        self.assertIn("platform sequence in com.twissgreen.unity.UnityMain::Start: doesn't reach "
                      "call System.Void com.bitmapbureau.terminator.Main::main() with 1", out)
        self.assertFalse(dll.exists())

    def test_overload_left_alone(self):
        rc, out, dll = self.run_pass("overload")
        self.assertEqual(rc, 0, out)
        self.assertIn("PLATFORM stub com.twissgreen.engine.utils.Utils::setSteamDeck()", out.splitlines())
        self.assertNotIn("setSteamDeck(Int32)", out)
        dump = subprocess.run([str(self.ildump), str(dll), "Utils::setSteamDeck(Int32)"], capture_output=True, text=True)
        self.assertIn("stsfld System.Boolean com.twissgreen.engine.utils.Utils::STEAM_DECK", dump.stdout)

    def test_changed_signature_fails(self):
        rc, out, dll = self.run_pass("sigdrift")
        self.assertEqual(rc, 1, out)
        self.assertIn("platform stub System.Void com.twissgreen.engine.utils.Utils::setSteamDeck(): NO MATCH; "
                      "com.twissgreen.engine.utils.Utils has System.Void com.twissgreen.engine.utils.Utils::setSteamDeck(System.Int32)", out)
        self.assertFalse(dll.exists())

    def test_attribute_arguments_fail(self):
        # Before the pass: refs sees all three. The pass doesn't prune attributes on types, so it must refuse.
        tsv = self.dir / "attrs" / "refs.tsv"
        r = subprocess.run([str(self.exe), "refs", str(self.dir / "attrs" / "Assembly-CSharp.dll"), "Steamworks", str(tsv)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)
        found = tsv.read_text(encoding="utf-8")
        rc, out, dll = self.run_pass("attrs")
        self.assertEqual(rc, 1, out)
        for owner, attribute in (("TaggedArray", "TypesAttribute"), ("TaggedBoxed", "BoxAttribute"), ("TaggedNamed", "BoxAttribute")):
            self.assertIn(f"attribute\t{owner} [{attribute}]", found)
            self.assertIn(f"still names Steamworks: attribute\t{owner} [{attribute}]", out)
        self.assertFalse(dll.exists())

    def test_closure(self):
        # What Radical's build.py --rewind-output copies: the named assembly and what it references, not the rest.
        d = self.dir / "closure"
        if d.exists():
            shutil.rmtree(d)
        d.mkdir()
        shutil.copy2(self.dir / "plain" / "Assembly-CSharp.dll", d)
        shutil.copy2(self.dir / "Steamworks.dll", d)
        shutil.copy2(self.dir / "Steamworks.dll", d / "Unrelated.dll")
        r = subprocess.run([str(self.exe), "closure", str(d), "Assembly-CSharp"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(r.stdout.splitlines(), ["Assembly-CSharp", "Steamworks", "missing mscorlib"])

    def test_uncovered_call_fails(self):
        rc, out, dll = self.run_pass("extra")
        self.assertEqual(rc, 1, out)
        self.assertIn("still names Steamworks: Steamworks.SteamFriends::GetPersonaName() in com.twissgreen.unity.Platform::who()", out)
        self.assertFalse(dll.exists())

    def test_short_branches_widened(self):
        rc, out, dll = self.run_pass("shortbr")
        self.assertEqual(rc, 0, out)
        dump = subprocess.run([str(self.ildump), str(dll), "Platform::awardTrophy"], capture_output=True, text=True)
        self.assertEqual(dump.returncode, 0, dump.stdout)
        for line in dump.stdout.splitlines():
            for tok in line.split():
                self.assertFalse(tok.endswith(".s") and (tok.startswith("b") or tok == "leave.s"),
                                 "short branch left in mutated method: " + line)


if __name__ == "__main__":
    unittest.main()
