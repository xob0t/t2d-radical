"""Tests for the sprite batch pass (recovered/passes/SpriteBatch.cs) on synthetic IL, through Radical's repair
driver as this repo's game pack builds it. No game file is read and nothing is run against a game.

    python -I -m unittest discover -s recovered/tests -v

The driver must be built first: `python -I recovered/build.py tools` writes
work/recovered/bin/RecoveredRepairs/RecoveredRepairs.exe with the pack's rules and passes. Without it these tests are
skipped.
"""

import math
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
  public struct Color {
    public float r, g, b, a;
    public Color(float r, float g, float b, float a) { this.r = r; this.g = g; this.b = b; this.a = a; }
  }
  public struct Vector4 {
    public float x, y, z, w;
    public Vector4(float x, float y, float z, float w) { this.x = x; this.y = y; this.z = z; this.w = w; }
  }
  public class Texture {
    public string Name;
    public int _w, _h;
    public virtual int width { get { return _w; } }
    public virtual int height { get { return _h; } }
  }
  public class Texture2D : Texture {}
  public class RenderTexture : Texture {}
  public class Material {
    public string Name;
  }
  public class Camera {
    public string Name;
  }
  public class Mesh {
    public static int CtorCalls;
    public Mesh() { CtorCalls++; }
    public void MarkDynamic() {}
  }
  public static class Graphics {
    public static void DrawMesh(Mesh m, Material mat) {}
    public static void DrawMeshNow(Mesh m) {}
  }
}
"""

GAME_SRC = """
using System;
using System.Collections.Generic;
using System.Globalization;
using UnityEngine;

namespace com.twissgreen.engine.geom {
  public class ColorTransform {
    public Color colmul;
    public Vector4 coloff;
  }
}

namespace com.twissgreen.engine.display {
  public enum BlendMode { NORMAL }
  public class TextureFrames {
    public double[] uvx;
  }
  public static class Recorder {
    public static readonly List<string> Events = new List<string>();
    public static void Push(Texture tex, Material mat, float[] coords, int cp, int vp) {
      var parts = new string[25];
      for (int i = 0; i < 25; i++) parts[i] = coords[i].ToString("R", CultureInfo.InvariantCulture);
      Events.Add("PUSH|" + (tex != null ? tex.Name : "null") + "|" + (mat != null ? mat.Name : "null") +
                 "|" + cp + "|" + vp + "|" + string.Join(",", parts));
    }
    public static void DrawNow(RenderTexture target, Texture tex, Material mat, float[] coords, int cp, int vp) {
      var parts = new string[27];
      for (int i = 0; i < 27; i++) parts[i] = coords[i].ToString("R", CultureInfo.InvariantCulture);
      Events.Add("NOW|" + (target != null ? target.Name : "null") + "|" + (tex != null ? tex.Name : "null") +
                 "|" + (mat != null ? mat.Name : "null") + "|" + cp + "|" + vp + "|" + string.Join(",", parts));
    }
    public static void Flush(Camera cam) {
      Events.Add("FLUSH|" + (cam != null ? cam.Name : "null"));
    }
    public static void Discard() {
      Events.Add("DISCARD");
    }
  }
  public class BitmapData {
    public bool screen;
    public RenderTexture rentex;
    public double width_half;
    public double height_half;
    public int width;
    public int height;
    public double mesh_half_width;
    public double mesh_half_height;
    public int[] texpack_tex;
    public double[] texpack_uvx;
    public double[] texpack_uvy;
    public double[] texpack_uvw;
    public double[] texpack_uvh;
    public int[] texpack_frw;
    public int[] texpack_frh;
    public int[] texpack_ofx;
    public int[] texpack_ofy;
    public int texpack_sfw;
    public int texpack_sfh;
    public Mesh[] meshes;
    public object bmfilter;
    public static Texture2D[] texpack;
    public static Material main_material;
    public static Material ct_material;
    public static double zorder;
    public static int STR_Color = 101;
    public static int STR_Coloff = 102;
    public static int matused = 7;
    public static int texused = 8;
    public static int MATERIAL_UNKNOWN = -1;
    public static int TEXTURE_UNKNOWN = -2;
    public static int ApplyFilterCalls;

    public static Mesh[] CreateMultiMeshFrames(TextureFrames tframes) {
      var m = new Mesh();
      m.MarkDynamic();
      return new Mesh[tframes.uvx.Length * 4];
    }

    public void unityDraw(BitmapData source, double x, double y, int frame, int hframes, int vframes, int align,
                          com.twissgreen.engine.geom.ColorTransform ct, bool hflip, bool vflip, int width, int height,
                          BlendMode bm, bool smooth, double rotation, double hscale, double vscale) {
#if DRIFT_DRAW
      zorder -= 0.25;
#else
      Mesh m = source.meshes[0];
      if (screen) { Graphics.DrawMesh(m, main_material); zorder -= 0.25; }
      else { Graphics.DrawMeshNow(m); }
#endif
    }

    public void unityDrawClippedWidth(BitmapData source, double x, double y, int frame, int hframes, int vframes,
                                      int align, com.twissgreen.engine.geom.ColorTransform ct, double frameWidth) {
      Mesh m = source.meshes[0];
      if (screen) { Graphics.DrawMesh(m, main_material); zorder -= 0.25; }
      else { Graphics.DrawMeshNow(m); }
    }

    public void applyFilter() { ApplyFilterCalls++; }

#if EXTRA_MESH_READ
    public Mesh[] LeakMeshes() { return this.meshes; }
#endif
#if EXTRA_FILTER_READ
    public object LeakFilter() { return this.bmfilter; }
#endif
  }
}

namespace com.bitmapbureau.terminator {
  using com.twissgreen.engine.display;
  public static class Main {
    public static bool ShouldThrow;
    public static int DrawCalls;
    public static void draw() {
      DrawCalls++;
      Recorder.Events.Add("DRAW");
      if (ShouldThrow) throw new InvalidOperationException("boom");
    }
  }
  public static class Gfx {
    public static BitmapData saturateImage(BitmapData image, double sat) {
      image.applyFilter();
      return image;
    }
  }
}

namespace com.twissgreen.unity {
  using com.bitmapbureau.terminator;
  public class UnityMain {
    public static Camera m_RenderCamera;
    public static bool Skip;
    public void OnRenderObject() {
      if (Skip) return;
      Main.draw();
    }
  }
}
"""

SHAPER = """
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;
static class Shaper {
  static void Wire(MethodDefinition icall, MethodDefinition target) {
    icall.ImplAttributes = MethodImplAttributes.IL | MethodImplAttributes.Managed;
    icall.Body = new MethodBody(icall);
    var il = icall.Body.GetILProcessor();
    for (int i = 0; i < icall.Parameters.Count; i++) il.Emit(OpCodes.Ldarg, icall.Parameters[i]);
    il.Emit(OpCodes.Call, target);
    il.Emit(OpCodes.Ret);
  }
  static int Main(string[] a) {
    using (var asm = AssemblyDefinition.ReadAssembly(a[0], new ReaderParameters { InMemory = true })) {
      var m = asm.MainModule;
      var qb = m.GetType("Radical.QuadBatch");
      var rec = m.GetType("com.twissgreen.engine.display.Recorder");
      Wire(qb.Methods.Single(x => x.Name == "Push"), rec.Methods.Single(x => x.Name == "Push"));
      Wire(qb.Methods.Single(x => x.Name == "DrawNow"), rec.Methods.Single(x => x.Name == "DrawNow"));
      Wire(qb.Methods.Single(x => x.Name == "Flush"), rec.Methods.Single(x => x.Name == "Flush"));
      Wire(qb.Methods.Single(x => x.Name == "Discard"), rec.Methods.Single(x => x.Name == "Discard"));
      asm.Write(a[1]);
    }
    return 0;
  }
}
"""

HARNESS = """
using System;
using System.Globalization;
using UnityEngine;
using com.twissgreen.engine.display;
using com.twissgreen.engine.geom;
using com.twissgreen.unity;
using com.bitmapbureau.terminator;

static class Harness {
  static BitmapData MakeTarget(bool screen) {
    return new BitmapData {
      screen = screen,
      rentex = screen ? null : new RenderTexture { Name = "rt_dst", _w = 256, _h = 128 },
      width = 480, height = 270,
      width_half = 240.0, height_half = 135.0,
    };
  }
  static BitmapData MakeAtlasSource() {
    return new BitmapData {
      width = 64, height = 32,
      mesh_half_width = 16.0, mesh_half_height = 16.0,
      texpack_tex = new[] { 0, 1 },
      texpack_uvx = new[] { 0.125, 0.5 },
      texpack_uvy = new[] { 0.25, 0.0 },
      texpack_uvw = new[] { 0.25, 0.125 },
      texpack_uvh = new[] { 0.5, 0.25 },
      texpack_frw = new[] { 20, 16 },
      texpack_frh = new[] { 24, 16 },
      texpack_ofx = new[] { 4, 0 },
      texpack_ofy = new[] { 2, 0 },
      texpack_sfw = 32,
      texpack_sfh = 32,
    };
  }
  static int Main(string[] a) {
    BitmapData.main_material = new Material { Name = "main_mat" };
    BitmapData.ct_material = new Material { Name = "ct_mat" };
    BitmapData.texpack = new[] {
      new Texture2D { Name = "atlas0", _w = 512, _h = 512 },
      new Texture2D { Name = "atlas1", _w = 512, _h = 512 },
    };
    UnityMain.m_RenderCamera = new Camera { Name = "main_cam" };
    BitmapData.zorder = 100.0;
    BitmapData.matused = 5;
    BitmapData.texused = 6;
    string mode = a[0];

    if (mode == "r7") {
      var meshes = BitmapData.CreateMultiMeshFrames(new TextureFrames { uvx = new double[7] });
      int nonNull = 0;
      foreach (var m in meshes) if (m != null) nonNull++;
      Console.WriteLine("len={0} nonnull={1} ctors={2}", meshes.Length, nonNull, Mesh.CtorCalls);
    } else if (mode == "r10") {
      var b = new BitmapData();
      var r = Gfx.saturateImage(b, 0.0);
      Console.WriteLine("same={0} apply={1}", object.ReferenceEquals(b, r), BitmapData.ApplyFilterCalls);
    } else if (mode == "r9_ok") {
      var um = new UnityMain();
      UnityMain.Skip = false;
      com.bitmapbureau.terminator.Main.ShouldThrow = false;
      um.OnRenderObject();
      Console.WriteLine(string.Join(";", Recorder.Events.ToArray()));
    } else if (mode == "r9_skip") {
      var um = new UnityMain();
      UnityMain.Skip = true;
      com.bitmapbureau.terminator.Main.ShouldThrow = false;
      um.OnRenderObject();
      Console.WriteLine("events=" + Recorder.Events.Count);
    } else if (mode == "r9_throw") {
      var um = new UnityMain();
      UnityMain.Skip = false;
      com.bitmapbureau.terminator.Main.ShouldThrow = true;
      bool caught = false;
      try { um.OnRenderObject(); } catch (InvalidOperationException) { caught = true; }
      Console.WriteLine("caught=" + caught + "|" + string.Join(";", Recorder.Events.ToArray()));
    } else if (mode == "draw_basic") {
      var dst = MakeTarget(true);
      var src = MakeAtlasSource();
      dst.unityDraw(src, 10.0, 20.0, 0, 2, 1, -1, null, false, false, -1, -1, BlendMode.NORMAL, false, 0.0, 1.0, 1.0);
      Console.WriteLine(Recorder.Events[0]);
      Console.WriteLine(string.Format(CultureInfo.InvariantCulture, "z={0:R} mat={1} tex={2}",
        BitmapData.zorder, BitmapData.matused, BitmapData.texused));
    } else if (mode == "draw_flips_ct_rot_align") {
      var dst = MakeTarget(true);
      var src = MakeAtlasSource();
      var ct = new ColorTransform { colmul = new Color(0.5f, 0.25f, 0.75f, 0.9f), coloff = new Vector4(0.1f, 0.2f, 0.3f, 0.4f) };
      dst.unityDraw(src, 100.0, 50.0, 0, 2, 1, 16 | 4, ct, true, true, 40, 30, BlendMode.NORMAL, false, Math.PI / 2.0, 2.0, 1.5);
      Console.WriteLine(Recorder.Events[0]);
      Console.WriteLine(string.Format(CultureInfo.InvariantCulture, "z={0:R}", BitmapData.zorder));
    } else if (mode == "draw_rentex_offscreen") {
      var dst = MakeTarget(false);
      var rtSrc = new BitmapData {
        rentex = new RenderTexture { Name = "rt_src", _w = 128, _h = 64 },
        width = 96, height = 48,
        mesh_half_width = 48.0, mesh_half_height = 24.0,
      };
      dst.unityDraw(rtSrc, 12.0, 8.0, 1, 1, 1, -1, null, false, false, -1, -1, BlendMode.NORMAL, false, 0.0, 1.0, 1.0);
      dst.unityDraw(rtSrc, 12.0, 8.0, 0, 1, 1, 2 | 32, null, false, false, -1, -1, BlendMode.NORMAL, false, 0.0, 1.0, 1.0);
      Console.WriteLine("count=" + Recorder.Events.Count);
      Console.WriteLine(Recorder.Events[0]);
      Console.WriteLine(string.Format(CultureInfo.InvariantCulture, "z={0:R}", BitmapData.zorder));
    } else if (mode == "draw_guards") {
      var dst = MakeTarget(true);
      var src = MakeAtlasSource();
      dst.unityDraw(null, 0, 0, 0, 1, 1, -1, null, false, false, -1, -1, BlendMode.NORMAL, false, 0, 1, 1);
      dst.unityDraw(src, 0, 0, -1, 1, 1, -1, null, false, false, -1, -1, BlendMode.NORMAL, false, 0, 1, 1);
      dst.unityDraw(src, 0, 0, 5, 1, 1, -1, null, false, false, -1, -1, BlendMode.NORMAL, false, 0, 1, 1);
      Console.WriteLine("count=" + Recorder.Events.Count);
    } else if (mode == "clipped") {
      var dst = MakeTarget(true);
      var src = MakeAtlasSource();
      // frame 0: ox=4, fw=20 -> frameWidth=4 skips; frameWidth=30 unclipped; frameWidth=14 clipped (kept=10, half of fw)
      dst.unityDrawClippedWidth(src, 10.0, 20.0, 0, 2, 1, -1, null, 4.0);
      dst.unityDrawClippedWidth(src, 10.0, 20.0, 0, 2, 1, -1, null, 30.0);
      dst.unityDrawClippedWidth(src, 10.0, 20.0, 0, 2, 1, 2, null, 14.0);
      Console.WriteLine("count=" + Recorder.Events.Count);
      Console.WriteLine(Recorder.Events[0]);
      Console.WriteLine(Recorder.Events[1]);
    }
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


def parse_event(line):
    parts = line.split("|")
    kind = parts[0]
    if kind == "PUSH":
        return kind, parts[1], parts[2], int(parts[3]), int(parts[4]), [float(x) for x in parts[5].split(",")]
    if kind == "NOW":
        return kind, parts[1], parts[2], parts[3], int(parts[4]), int(parts[5]), [float(x) for x in parts[6].split(",")]
    raise AssertionError(f"unexpected event: {line}")


class SpriteBatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.driver = BIN / "RecoveredRepairs.exe"
        cls.cecil = BIN / "Mono.Cecil.dll"
        if not cls.driver.is_file():
            raise unittest.SkipTest(f"no {cls.driver} (run `python -I recovered/build.py tools`)")
        cls.dir = fresh("sprite_batch")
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
        for name, defs in (
            ("plain", ()),
            ("drift_draw", ("DRIFT_DRAW",)),
            ("extra_mesh", ("EXTRA_MESH_READ",)),
            ("extra_filter", ("EXTRA_FILTER_READ",)),
        ):
            sub = cls.dir / name
            sub.mkdir()
            csc(sub / "Assembly-CSharp.dll", [game_cs], refs=[cls.unity], defines=defs)

        cls.harness_cs = cls.dir / "Harness.cs"
        cls.harness_cs.write_text(HARNESS, encoding="utf-8")

        # Run the pass once on the valid synthetic assembly and shape a reusable test harness.
        cls.plain_out = cls.dir / "out-plain.dll"
        r = subprocess.run([str(cls.driver), "pass", "SpriteBatch",
                            str(cls.dir / "plain" / "Assembly-CSharp.dll"), str(cls.plain_out)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise AssertionError(f"SpriteBatch pass failed:\n{r.stdout}\n{r.stderr}")
        cls.pass_output = r.stdout + r.stderr

        cls.run_dir = cls.dir / "run"
        cls.run_dir.mkdir()
        shutil.copy2(cls.unity, cls.run_dir / "UnityEngine.dll")
        shaped = cls.run_dir / "Assembly-CSharp.dll"
        r = subprocess.run([str(cls.shaper), str(cls.plain_out), str(shaped)], capture_output=True, text=True)
        if r.returncode != 0:
            raise AssertionError(f"Shaper failed:\n{r.stdout}\n{r.stderr}")
        cls.harness_exe = cls.run_dir / "Harness.exe"
        csc(cls.harness_exe, [cls.harness_cs],
            refs=[cls.run_dir / "UnityEngine.dll", shaped], target="exe")

    def run_harness(self, mode):
        r = subprocess.run([str(self.harness_exe), mode], capture_output=True, text=True, cwd=str(self.run_dir))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.strip().splitlines()

    def run_pass(self, variant):
        src = self.dir / variant / "Assembly-CSharp.dll"
        out_dll = self.dir / f"out-{variant}.dll"
        if out_dll.exists():
            out_dll.unlink()
        r = subprocess.run([str(self.driver), "pass", "SpriteBatch", str(src), str(out_dll)],
                           capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr, out_dll

    def test_r7_create_multi_mesh_frames_allocates_no_meshes(self):
        self.assertEqual(self.run_harness("r7"), ["len=28 nonnull=0 ctors=0"])

    def test_r10_saturate_image_returns_input(self):
        self.assertEqual(self.run_harness("r10"), ["same=True apply=0"])

    def test_r9_on_render_object_flush_discard_and_skip(self):
        self.assertEqual(self.run_harness("r9_ok"), ["DRAW;FLUSH|main_cam"])
        self.assertEqual(self.run_harness("r9_skip"), ["events=0"])
        self.assertEqual(self.run_harness("r9_throw"), ["caught=True|DRAW;DISCARD"])

    def test_r8_draw_basic_atlas_geometry_and_state(self):
        lines = self.run_harness("draw_basic")
        kind, tex, mat, cp, vp, c = parse_event(lines[0])
        self.assertEqual((kind, tex, mat, cp, vp), ("PUSH", "atlas0", "main_mat", -1, -1))
        # Source frame 0: sfw=32, sfh=32 -> cx=16, cy=16; ox=4, oy=2, fw=20, fh=24
        # left = 4-16 = -12, right = 24-16 = 8, top = 16-2 = 14, bottom = -(26-16) = -10
        # Target: wh=240, hh=135; src mesh_half = (16, 16); w=32, h=32; x=10, y=20
        # px = 10 - (240 - 16) = -214; py = 16 + 135 - 32 - 20 = 99
        # Unflipped: x0=right=8, x2=left=-12, y0=top=14, y1=bottom=-10
        expected_pos = [(-214 + 8, 99 + 14), (-214 + 8, 99 - 10), (-214 - 12, 99 + 14), (-214 - 12, 99 - 10)]
        for i, (ex, ey) in enumerate(expected_pos):
            self.assertAlmostEqual(c[2 * i], ex, places=4)
            self.assertAlmostEqual(c[2 * i + 1], ey, places=4)
        self.assertAlmostEqual(c[8], 100.0, places=4)
        # u0 = 0.125+0.25 = 0.375, u2 = 0.125, v0 = 0.25+0.5 = 0.75, v1 = 0.25
        expected_uv = [(0.375, 0.75), (0.375, 0.25), (0.125, 0.75), (0.125, 0.25)]
        for i, (eu, ev) in enumerate(expected_uv):
            self.assertAlmostEqual(c[9 + 2 * i], eu, places=5)
            self.assertAlmostEqual(c[9 + 2 * i + 1], ev, places=5)
        self.assertEqual(lines[1], "z=99.75 mat=-1 tex=-2")

    def test_r8_draw_flips_align_rotation_scale_and_color_transform(self):
        lines = self.run_harness("draw_flips_ct_rot_align")
        kind, tex, mat, cp, vp, c = parse_event(lines[0])
        self.assertEqual((kind, tex, mat, cp, vp), ("PUSH", "atlas0", "ct_mat", 101, 102))
        # align = 16 (center-x) | 4 (bottom), w=40, h=30, hs=2.0, vs=1.5
        # x = 100 - 40*0.5*2.0 = 60; y = 50 - 30*1.5 = 5
        # px = 60 - (240 - 16*2) = -148; py = 16*1.5 + 135 - 30*1.5 - 5 = 109
        # rot = pi/2 -> angle = -90 deg -> cos=-0, sin=-1 -> m00=0, m10=-2, m01=1.5, m11=0
        # Flipped: x0=-left=12, x2=-right=-8, y0=-bottom=10, y1=-top=-14
        px, py = -148.0, 109.0
        for i, (lx, ly) in enumerate([(12.0, 10.0), (12.0, -14.0), (-8.0, 10.0), (-8.0, -14.0)]):
            self.assertAlmostEqual(c[2 * i], 1.5 * ly + px, places=3)
            self.assertAlmostEqual(c[2 * i + 1], -2.0 * lx + py, places=3)
        # Flipped UVs: u0 = ux - 1 = -0.875, u2 = ux+uw-1 = -0.625; v0 = uy-1 = -0.75, v1 = uy+uh-1 = -0.25
        for i, (eu, ev) in enumerate([(-0.875, -0.75), (-0.875, -0.25), (-0.625, -0.75), (-0.625, -0.25)]):
            self.assertAlmostEqual(c[9 + 2 * i], eu, places=5)
            self.assertAlmostEqual(c[9 + 2 * i + 1], ev, places=5)
        self.assertAlmostEqual(c[17], 0.5, places=5)
        self.assertAlmostEqual(c[18], 0.25, places=5)
        self.assertAlmostEqual(c[19], 0.75, places=5)
        self.assertAlmostEqual(c[20], 0.9, places=5)
        self.assertAlmostEqual(c[21], 0.1, places=5)
        self.assertAlmostEqual(c[22], 0.2, places=5)
        self.assertAlmostEqual(c[23], 0.3, places=5)
        self.assertAlmostEqual(c[24], 0.4, places=5)
        self.assertEqual(lines[1], "z=99.75")

    def test_r8_draw_rentex_and_offscreen_draw_now(self):
        lines = self.run_harness("draw_rentex_offscreen")
        self.assertEqual(lines[0], "count=1")  # frame 1 skipped for rentex
        kind, rt, tex, mat, cp, vp, c = parse_event(lines[1])
        self.assertEqual((kind, rt, tex, mat, cp, vp), ("NOW", "rt_dst", "rt_src", "main_mat", -1, -1))
        self.assertAlmostEqual(c[8], 0.0, places=5)
        self.assertAlmostEqual(c[25], 240.0, places=5)
        self.assertAlmostEqual(c[26], 135.0, places=5)
        # rentex UV: uw = 96/128 = 0.75, uh = 48/64 = 0.75
        self.assertAlmostEqual(c[9], 0.75, places=5)
        self.assertAlmostEqual(c[10], 0.75, places=5)
        self.assertAlmostEqual(c[15], 0.0, places=5)
        self.assertAlmostEqual(c[16], 0.0, places=5)
        self.assertEqual(lines[2], "z=100")  # off-screen DrawNow does not decrement zorder

    def test_r8_guards_skip_invalid_draws(self):
        self.assertEqual(self.run_harness("draw_guards"), ["count=0"])

    def test_r8_clipped_width_skip_unclipped_and_clipped(self):
        lines = self.run_harness("clipped")
        self.assertEqual(lines[0], "count=2")
        # Unclipped (frameWidth=30 >= ox+fw=24): same right edge as basic draw
        _, _, _, _, _, c_un = parse_event(lines[1])
        self.assertAlmostEqual(c_un[0], -214.0 + 8.0, places=4)
        self.assertAlmostEqual(c_un[9], 0.375, places=5)
        # Clipped (frameWidth=14, ox=4, fw=20 -> kept=10): x0 = 4+10-16 = -2, u0 = 0.25*0.5+0.125 = 0.25
        # align=2 (right) with clipped w=14 -> x = 10 - 14 = -4 -> px = -4 - (240 - 16) = -228
        _, _, _, _, _, c_cl = parse_event(lines[2])
        self.assertAlmostEqual(c_cl[0], -228.0 - 2.0, places=4)
        self.assertAlmostEqual(c_cl[4], -228.0 - 12.0, places=4)
        self.assertAlmostEqual(c_cl[9], 0.25, places=5)
        self.assertAlmostEqual(c_cl[13], 0.125, places=5)

    def test_drift_checks_fail_pass_and_write_nothing(self):
        for variant, msg in (
            ("drift_draw", "unityDraw changed shape"),
            ("extra_mesh", "reads BitmapData.meshes"),
            ("extra_filter", "reads BitmapData.bmfilter"),
        ):
            rc, out, dll = self.run_pass(variant)
            self.assertEqual(rc, 1, f"{variant}: {out}")
            self.assertIn(msg, out)
            self.assertFalse(dll.exists())


if __name__ == "__main__":
    unittest.main()
