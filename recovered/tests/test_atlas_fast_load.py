"""Tests for the atlas fast-load pass (recovered/passes/AtlasFastLoad.cs) on synthetic IL, through Radical's repair
driver as this repo's game pack builds it. No game file is read and nothing is run against a game.

    python -I -m unittest discover -s recovered/tests -v

The driver must be built first: `python -I recovered/build.py tools` writes
work/recovered/bin/RecoveredRepairs/RecoveredRepairs.exe with the pack's rules and passes. Without it these tests are
skipped.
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

UNITY_STUB = """
namespace UnityEngine {
  public class Texture2D {
    public string LoadedBy = "";
    public bool MarkNonReadable;
  }
  public class TextAsset {
    public string Name;
    public int BytesReads;
    public byte[] bytes {
      get { BytesReads++; return new byte[] { 1, 2, 3 }; }
    }
  }
  public static class ImageConversion {
    public static int Calls;
    public static bool LoadImage(Texture2D tex, byte[] data, bool markNonReadable) {
      Calls++;
      tex.LoadedBy = "ImageConversion:" + data.Length;
      tex.MarkNonReadable = markNonReadable;
      return true;
    }
  }
}
"""

GAME_SRC = """
using System;
using UnityEngine;
namespace com.twissgreen.engine.display {
  public static class Recorder {
    public static int IcallAttempts;
    public static bool ReturnTrue = true;
    public static bool Throw;
    public static bool Handle(Texture2D tex, TextAsset asset, bool markNonReadable) {
      IcallAttempts++;
      if (Throw) throw new InvalidOperationException("no icall");
      if (!ReturnTrue) return false;
      tex.LoadedBy = "TexturePack:" + asset.Name;
      tex.MarkNonReadable = markNonReadable;
      return true;
    }
  }
  public static class BitmapData {
    public static Texture2D[] texpack = new Texture2D[4];
    public static TextAsset NextAsset;
    public static void loadTexturePacks(int idx) {
      if (texpack == null || texpack.Length <= idx) return;
      var tex = new Texture2D();
      var ta = NextAsset;
      if (ta == null) return;
#if DRIFT
      tex.LoadedBy = "drift";
#else
      ImageConversion.LoadImage(tex, ta.bytes, true);
#endif
      texpack[idx] = tex;
    }
  }
}
#if HAS_PACK_TYPE
namespace Radical {
  public static class TexturePack {
    public static int Preload(string group, int priority) { return 1; }
  }
}
#endif
"""

SHAPER = """
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;
static class Shaper {
  static int Main(string[] a) {
    using (var asm = AssemblyDefinition.ReadAssembly(a[0], new ReaderParameters { InMemory = true })) {
      var m = asm.MainModule;
      var pack = m.GetType("Radical.TexturePack");
      var icall = pack.Methods.Single(x => x.Name == "LoadImage");
      var rec = m.GetType("com.twissgreen.engine.display.Recorder").Methods.Single(x => x.Name == "Handle");
      icall.ImplAttributes = MethodImplAttributes.IL | MethodImplAttributes.Managed;
      icall.Body = new MethodBody(icall);
      var il = icall.Body.GetILProcessor();
      il.Emit(OpCodes.Ldarg_0);
      il.Emit(OpCodes.Ldarg_1);
      il.Emit(OpCodes.Ldarg_2);
      il.Emit(OpCodes.Call, rec);
      il.Emit(OpCodes.Ret);
      asm.Write(a[1]);
    }
    return 0;
  }
}
"""

HARNESS = """
using System;
using UnityEngine;
using com.twissgreen.engine.display;
static class Harness {
  static int Main(string[] a) {
    string mode = a[0];
    Recorder.ReturnTrue = mode == "fast";
    Recorder.Throw = mode == "throw";
    var a0 = new TextAsset { Name = "pack0" };
    var a1 = new TextAsset { Name = "pack1" };
    BitmapData.NextAsset = a0;
    BitmapData.loadTexturePacks(0);
    BitmapData.NextAsset = a1;
    BitmapData.loadTexturePacks(1);
    Console.WriteLine("attempts={0} bytes={1},{2} ic={3} t0={4}:{5} t1={6}:{7}",
      Recorder.IcallAttempts, a0.BytesReads, a1.BytesReads, ImageConversion.Calls,
      BitmapData.texpack[0].LoadedBy, BitmapData.texpack[0].MarkNonReadable,
      BitmapData.texpack[1].LoadedBy, BitmapData.texpack[1].MarkNonReadable);
    return 0;
  }
}
"""


def fresh(name):
    d = OUT / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    return d


def csc(out, sources, refs=(), defines=(), target="library"):
    cmd = [str(CSC), "/nologo", "/nostdlib-", f"/target:{target}", f"/out:{out}"]
    cmd += [f"/r:{r}" for r in refs]
    cmd += [f"/d:{d}" for d in defines]
    cmd += [str(s) for s in sources]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError(f"csc failed ({out}):\n{r.stdout}\n{r.stderr}")


class AtlasFastLoadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.driver = BIN / "RecoveredRepairs.exe"
        cls.cecil = BIN / "Mono.Cecil.dll"
        if not cls.driver.is_file():
            raise unittest.SkipTest(f"no {cls.driver} (run `python -I recovered/build.py tools`)")
        cls.dir = fresh("atlas_fast_load")
        cls.unity = cls.dir / "UnityEngine.dll"
        unity_cs = cls.dir / "UnityEngine.cs"
        unity_cs.write_text(UNITY_STUB, encoding="utf-8")
        csc(cls.unity, [unity_cs])

        cls.shaper = cls.dir / "Shaper.exe"
        shaper_cs = cls.dir / "Shaper.cs"
        shaper_cs.write_text(SHAPER, encoding="utf-8")
        csc(cls.shaper, [shaper_cs], refs=[cls.cecil], target="exe")
        shutil.copy2(cls.cecil, cls.dir / "Mono.Cecil.dll")

        game_cs = cls.dir / "Game.cs"
        game_cs.write_text(GAME_SRC, encoding="utf-8")
        for name, defs in (("plain", ()), ("withpack", ("HAS_PACK_TYPE",)), ("drift", ("DRIFT",))):
            sub = cls.dir / name
            sub.mkdir()
            csc(sub / "Assembly-CSharp.dll", [game_cs], refs=[cls.unity], defines=defs)

    def run_pass(self, variant):
        src = self.dir / variant / "Assembly-CSharp.dll"
        out_dll = self.dir / f"out-{variant}.dll"
        if out_dll.exists():
            out_dll.unlink()
        r = subprocess.run([str(self.driver), "pass", "AtlasFastLoad", str(src), str(out_dll)],
                           capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr, out_dll

    def run_harness(self, dll, mode):
        shaped = self.dir / f"shaped-{dll.stem}-{mode}.dll"
        r = subprocess.run([str(self.shaper), str(dll), str(shaped)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        exe = self.dir / f"harness-{dll.stem}-{mode}.exe"
        cs = self.dir / f"harness-{dll.stem}-{mode}.cs"
        cs.write_text(HARNESS, encoding="utf-8")
        # Copy shaped dll next to harness as Assembly-CSharp.dll in an isolated folder.
        run_dir = self.dir / f"run-{dll.stem}-{mode}"
        if run_dir.exists():
            shutil.rmtree(run_dir)
        run_dir.mkdir()
        shutil.copy2(self.unity, run_dir / "UnityEngine.dll")
        shutil.copy2(shaped, run_dir / "Assembly-CSharp.dll")
        exe = run_dir / "Harness.exe"
        csc(exe, [cs], refs=[run_dir / "UnityEngine.dll", run_dir / "Assembly-CSharp.dll"], target="exe")
        r = subprocess.run([str(exe), mode], capture_output=True, text=True, cwd=str(run_dir))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.strip()

    def test_fast_path_skips_text_asset_bytes(self):
        rc, out, dll = self.run_pass("plain")
        self.assertEqual(rc, 0, out)
        res = self.run_harness(dll, "fast")
        self.assertEqual(res, "attempts=2 bytes=0,0 ic=0 t0=TexturePack:pack0:True t1=TexturePack:pack1:True")

    def test_fallback_when_icall_returns_false(self):
        rc, out, dll = self.run_pass("plain")
        self.assertEqual(rc, 0, out)
        res = self.run_harness(dll, "fallback")
        self.assertEqual(res, "attempts=2 bytes=1,1 ic=2 t0=ImageConversion:3:True t1=ImageConversion:3:True")

    def test_fallback_and_latch_when_icall_throws(self):
        rc, out, dll = self.run_pass("plain")
        self.assertEqual(rc, 0, out)
        res = self.run_harness(dll, "throw")
        self.assertEqual(res, "attempts=1 bytes=1,1 ic=2 t0=ImageConversion:3:True t1=ImageConversion:3:True")

    def test_coexists_with_existing_radical_texture_pack_type(self):
        rc, out, dll = self.run_pass("withpack")
        self.assertEqual(rc, 0, out)
        res = self.run_harness(dll, "fast")
        self.assertEqual(res, "attempts=2 bytes=0,0 ic=0 t0=TexturePack:pack0:True t1=TexturePack:pack1:True")

    def test_drift_fails_pass_and_writes_nothing(self):
        rc, out, dll = self.run_pass("drift")
        self.assertEqual(rc, 1, out)
        self.assertIn("TextAsset.bytes + ImageConversion.LoadImage site(s), not 1", out)
        self.assertFalse(dll.exists())


if __name__ == "__main__":
    unittest.main()
