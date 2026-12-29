"""Tests for the saved-bindings reader of InControl's replacement (recovered/incontrol, SavedBindings.Parse),
which PlayerActionSet.Load runs on the controller strings of the game's settings before it changes any action.
Synthetic blobs only; no game file is read.

    python -I -m unittest discover -s recovered/tests -v

The replacement is compiled as the build compiles it (Radical's build.build_replacement with this repo's game pack:
Unity's class libraries and engine modules from the T2D Vita port's Unity extraction). A small driver on the .NET
Framework calls the reader by reflection: the reader touches no Unity API. A blob in InControl's format (base64 of "BIND", version, actions, bindings) loads; one with a key
combination of -1 or 9 keys, a negative or impossible action or binding count, an unknown binding type, or cut short
is refused, so Load keeps the default bindings instead of throwing later where the menu reads a binding's name.

Everything is written under work/tests/recovered/incontrol.
"""

import base64
import os
import shutil
import struct
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_platform import CSC, fresh, locate  # noqa: E402

locate.radical_tools("recovered", exe=False)
import build  # noqa: E402  (Radical's tools/recovered/build.py)
import pack as packs  # noqa: E402

DRIVER = r"""
using System;
using System.Collections;
using System.IO;
using System.Reflection;

static class Driver
{
    static int Main(string[] args)
    {
        Assembly a = Assembly.LoadFrom(args[0]);
        if (args[1] == "boundto") return CheckBoundTo(a);
        MethodInfo parse = a.GetType("InControl.SavedBindings").GetMethod("Parse", BindingFlags.Static | BindingFlags.NonPublic);
        foreach (string line in File.ReadAllLines(args[1]))
        {
            try
            {
                var actions = (IList)parse.Invoke(null, new object[] { line });
                int bindings = 0;
                foreach (object entry in actions)
                    bindings += ((ICollection)entry.GetType().GetProperty("Value").GetValue(entry, null)).Count;
                Console.WriteLine("ok " + actions.Count + " " + bindings);
            }
            catch (TargetInvocationException e)
            {
                Console.WriteLine("refused " + e.InnerException.GetType().Name + ": " + e.InnerException.Message);
            }
        }
        return 0;
    }

    static void Assert(bool ok, string msg)
    {
        if (!ok) throw new Exception(msg);
    }

    // Drives PlayerAction.Detect via DeviceListener using a synthetic InputDevice (pure C#, no Unity API).
    static void DriveDetect(Type deviceType, object action, object device, object controlType, ref ulong tick)
    {
        MethodInfo update = action.GetType().GetMethod("Update", BindingFlags.Instance | BindingFlags.NonPublic);
        MethodInfo getControl = deviceType.GetMethod("GetControl");
        object ctrl = getControl.Invoke(device, new object[] { controlType });
        MethodInfo commit = ctrl.GetType().GetMethod("CommitWithValue", BindingFlags.Instance | BindingFlags.Public);
        // phase 0 -> 1 (nothing held)
        update.Invoke(action, new object[] { ++tick, device });
        // phase 1 -> 2 (control pressed)
        commit.Invoke(ctrl, new object[] { 1f, ++tick });
        update.Invoke(action, new object[] { tick, device });
        // phase 2 -> detected (control released)
        commit.Invoke(ctrl, new object[] { 0f, ++tick });
        update.Invoke(action, new object[] { tick, device });
    }

    static int CheckBoundTo(Assembly a)
    {
        Type padType = a.GetType("InControl.Pad");
        padType.GetField("vita", BindingFlags.Static | BindingFlags.NonPublic).SetValue(null, (bool?)false);
        Type setType = a.GetType("InControl.PlayerActionSet");
        Type actionType = a.GetType("InControl.PlayerAction");
        Type keyType = a.GetType("InControl.Key");
        Type keySrcType = a.GetType("InControl.KeyBindingSource");
        Type devSrcType = a.GetType("InControl.DeviceBindingSource");
        Type ctrlType = a.GetType("InControl.InputControlType");
        Type deviceType = a.GetType("InControl.InputDevice");
        PropertyInfo boundTo = a.GetType("InControl.BindingSource").GetProperty("BoundTo");

        // Dynamic subclass of abstract PlayerActionSet isn't needed if we compile against InControl,
        // or we can instantiate FormatterServices.GetUninitializedObject + call ctor; use reflection on our helper below?
        // Actually we pass UnityEngine.CoreModule + InControl.dll to csc? No, keep Driver reflection-only using a
        // helper? Wait: PlayerActionSet's ctor is protected, so invoke it via TypeBuilder or FormatterServices?
        // Even simpler: PlayerActionSet is abstract, so create a tiny TypeBuilder subclass at runtime.
        var an = new AssemblyName("DynSet");
        var ab = AppDomain.CurrentDomain.DefineDynamicAssembly(an, System.Reflection.Emit.AssemblyBuilderAccess.Run);
        var mb = ab.DefineDynamicModule("DynSet");
        var tb = mb.DefineType("TestSet", TypeAttributes.Public, setType);
        var ctor = tb.DefineConstructor(MethodAttributes.Public, CallingConventions.Standard, Type.EmptyTypes);
        var il = ctor.GetILGenerator();
        il.Emit(System.Reflection.Emit.OpCodes.Ldarg_0);
        il.Emit(System.Reflection.Emit.OpCodes.Call, setType.GetConstructor(BindingFlags.Instance | BindingFlags.NonPublic, null, Type.EmptyTypes, null));
        il.Emit(System.Reflection.Emit.OpCodes.Ret);
        object set = Activator.CreateInstance(tb.CreateType());

        object action = Activator.CreateInstance(actionType, new object[] { "Jump", set });
        object keyA = Activator.CreateInstance(keySrcType, new object[] { Array.CreateInstance(keyType, 1) });
        Array keysB = Array.CreateInstance(keyType, 1);
        keysB.SetValue(Enum.ToObject(keyType, 47), 0);
        object keyB = Activator.CreateInstance(keySrcType, new object[] { keysB });
        Array keysC = Array.CreateInstance(keyType, 1);
        keysC.SetValue(Enum.ToObject(keyType, 48), 0);
        object keyC = Activator.CreateInstance(keySrcType, new object[] { keysC });

        MethodInfo add = actionType.GetMethod("AddBinding");
        MethodInfo addDefault = actionType.GetMethod("AddDefaultBinding", new[] { a.GetType("InControl.BindingSource") });
        MethodInfo remove = actionType.GetMethod("RemoveBinding");
        MethodInfo clear = actionType.GetMethod("ClearBindings");
        MethodInfo reset = actionType.GetMethod("ResetBindings");

        // 1. AddBinding & RemoveBinding (by equal copy)
        add.Invoke(action, new[] { keyB });
        Assert(boundTo.GetValue(keyB, null) == action, "AddBinding should set BoundTo");
        object keyBCopy = Activator.CreateInstance(keySrcType, new object[] { keysB });
        remove.Invoke(action, new[] { keyBCopy });
        Assert(boundTo.GetValue(keyB, null) == null, "RemoveBinding should clear BoundTo");
        remove.Invoke(action, new object[] { null }); // null-safe

        // 2. ClearBindings
        add.Invoke(action, new[] { keyB });
        add.Invoke(action, new[] { keyC });
        clear.Invoke(action, null);
        Assert(boundTo.GetValue(keyB, null) == null && boundTo.GetValue(keyC, null) == null, "ClearBindings should clear BoundTo");

        // 3. ResetBindings clears non-default bindings and keeps defaults bound
        addDefault.Invoke(action, new[] { keyB });
        add.Invoke(action, new[] { keyC });
        reset.Invoke(action, null);
        Assert(boundTo.GetValue(keyC, null) == null, "ResetBindings should clear evicted binding BoundTo");
        Assert(boundTo.GetValue(keyB, null) == action, "ResetBindings should re-bind default");

        // 4. Detect: replace, MaxAllowedBindingsPerType, MaxAllowedBindings
        Type readerType = a.GetType("InControl.Pad+Reader");
        object reader = System.Runtime.Serialization.FormatterServices.GetUninitializedObject(readerType);
        Type styleType = a.GetType("InControl.InputDeviceStyle");
        object device = Activator.CreateInstance(deviceType, BindingFlags.Instance | BindingFlags.NonPublic, null,
            new object[] { "Pad", Enum.Parse(styleType, "XboxOne"), reader }, null);
        object options = setType.GetProperty("ListenOptions").GetValue(set, null);
        options.GetType().GetField("IncludeKeys").SetValue(options, false);
        options.GetType().GetField("IncludeControllers").SetValue(options, true);
        object a1 = Enum.Parse(ctrlType, "Action1");
        object a2 = Enum.Parse(ctrlType, "Action2");
        object a3 = Enum.Parse(ctrlType, "Action3");

        clear.Invoke(action, null);
        object dev1 = Activator.CreateInstance(devSrcType, new object[] { a1 });
        add.Invoke(action, new[] { dev1 });
        Assert(boundTo.GetValue(dev1, null) == action, "dev1 should be bound");

        ulong tick = 0;
        // 4a. Replace dev1 with a2
        actionType.GetMethod("ListenForBindingReplacing").Invoke(action, new[] { dev1 });
        DriveDetect(deviceType, action, device, a2, ref tick);
        Assert(boundTo.GetValue(dev1, null) == null, "Detect replace should clear old BoundTo");
        var bindings = (IList)actionType.GetProperty("Bindings").GetValue(action, null);
        Assert(bindings.Count == 1 && boundTo.GetValue(bindings[0], null) == action, "Detect replace should bind new");
        object dev2 = bindings[0];

        // 4b. MaxAllowedBindingsPerType = 1 evicts dev2 when a3 is detected (keyB stays)
        add.Invoke(action, new[] { keyB });
        options.GetType().GetField("MaxAllowedBindingsPerType").SetValue(options, (uint)1);
        actionType.GetMethod("ListenForBinding").Invoke(action, null);
        DriveDetect(deviceType, action, device, a3, ref tick);
        Assert(boundTo.GetValue(dev2, null) == null, "Detect MaxAllowedBindingsPerType should clear evicted BoundTo");
        Assert(boundTo.GetValue(keyB, null) == action, "Detect MaxAllowedBindingsPerType should keep other type");

        // 4c. MaxAllowedBindings = 1 evicts remaining bindings when a1 is detected
        object dev3 = bindings[1];
        options.GetType().GetField("MaxAllowedBindingsPerType").SetValue(options, (uint)0);
        options.GetType().GetField("MaxAllowedBindings").SetValue(options, (uint)1);
        actionType.GetMethod("ListenForBinding").Invoke(action, null);
        DriveDetect(deviceType, action, device, a1, ref tick);
        Assert(boundTo.GetValue(keyB, null) == null && boundTo.GetValue(dev3, null) == null,
               "Detect MaxAllowedBindings should clear evicted BoundTo");
        Assert(bindings.Count == 1 && boundTo.GetValue(bindings[0], null) == action, "Detect MaxAllowedBindings should bind new");

        // 5. Single ownership: a binding already owned by action cannot be stolen or cleared by action2
        object action2 = Activator.CreateInstance(actionType, new object[] { "Shoot", set });
        Array keysD = Array.CreateInstance(keyType, 1);
        keysD.SetValue(Enum.ToObject(keyType, 49), 0);
        object shared = Activator.CreateInstance(keySrcType, new object[] { keysD });
        clear.Invoke(action, null);
        Assert((bool)add.Invoke(action, new[] { shared }), "action.AddBinding(shared) should succeed");
        Assert(boundTo.GetValue(shared, null) == action, "shared should be bound to action");
        Assert(!(bool)add.Invoke(action2, new[] { shared }), "action2.AddBinding(shared) must refuse already-bound source");
        var bindings2 = (IList)actionType.GetProperty("Bindings").GetValue(action2, null);
        Assert(bindings2.Count == 0, "action2 must not hold a binding owned by action");
        Assert(boundTo.GetValue(shared, null) == action, "failed AddBinding must preserve action's BoundTo");
        addDefault.Invoke(action2, new[] { shared });
        Assert(bindings2.Count == 0 && boundTo.GetValue(shared, null) == action,
               "AddDefaultBinding must not steal a binding already owned by action");
        remove.Invoke(action2, new[] { shared });
        Assert(boundTo.GetValue(shared, null) == action, "action2.RemoveBinding must not clear action's BoundTo");
        remove.Invoke(action, new[] { shared });
        Assert(boundTo.GetValue(shared, null) == null, "action.RemoveBinding should clear BoundTo");
        Assert((bool)add.Invoke(action2, new[] { shared }), "action2.AddBinding should succeed after action released it");
        Assert(boundTo.GetValue(shared, null) == action2, "shared should now be bound to action2");

        setType.GetMethod("Destroy").Invoke(set, null);
        Console.WriteLine("boundto ok");
        return 0;
    }
}
"""

UNITY_CORE_STUB = r"""
namespace UnityEngine
{
    public enum RuntimePlatform { WindowsPlayer = 2 }
    public static class Application { public static RuntimePlatform platform { get { return RuntimePlatform.WindowsPlayer; } } }
    public static class Debug { public static void Log(object m) {} public static void LogWarning(object m) {} public static void LogError(object m) {} }
    public static class Time { public static float realtimeSinceStartup { get { return 0f; } } public static int frameCount { get { return 0; } } }
    public struct Vector2
    {
        public float x, y;
        public static readonly Vector2 zero = new Vector2();
        public Vector2(float x, float y) { this.x = x; this.y = y; }
        public float magnitude { get { return (float)System.Math.Sqrt(x * x + y * y); } }
    }
    public static class Mathf
    {
        public static float Clamp01(float v) { return v < 0f ? 0f : (v > 1f ? 1f : v); }
        public static float Clamp(float v, float a, float b) { return v < a ? a : (v > b ? b : v); }
        public static float Abs(float v) { return v < 0f ? -v : v; }
    }
    public enum KeyCode { None = 0, Joystick1Button0 = 350 }
}
"""

UNITY_INPUT_STUB = r"""
namespace UnityEngine
{
    public static class Input
    {
        public static string[] GetJoystickNames() { return new string[0]; }
        public static bool GetKey(KeyCode key) { return false; }
        public static float GetAxisRaw(string axis) { return 0f; }
    }
}
"""

DEVICE, KEY, MOUSE, UNKNOWN = 1, 2, 3, 4


def string(s):
    b = s.encode("utf-8")
    assert len(b) < 128
    return bytes([len(b)]) + b


def combo(include=(), include_size=None, exclude_size=0, version=2):
    data = 0
    for i, k in enumerate(include):
        data |= k << (8 * i)
    out = struct.pack("<iQ", len(include) if include_size is None else include_size, data)
    if version == 2:
        out += struct.pack("<iQ", exclude_size, 0)
    return out


def blob(actions, version=2, count=None):
    """actions: [(name, [binding bytes...], binding count or None)]"""
    out = b"BIND" + struct.pack("<H", version) + struct.pack("<i", len(actions) if count is None else count)
    for name, bindings, n in actions:
        out += string(name) + struct.pack("<i", len(bindings) if n is None else n) + b"".join(bindings)
    return base64.b64encode(out).decode("ascii")


def device(control):
    return struct.pack("<ii", DEVICE, control)


def key(*keys, **kw):
    return struct.pack("<i", KEY) + combo(keys, **kw)


GOOD = blob([("Melee", [key(47), device(21)], None), ("Jump", [key(61)], None), ("Look", [struct.pack("<iii", UNKNOWN, 3, 1), struct.pack("<ii", MOUSE, 1)], None)])
GOOD_V1 = blob([("Melee", [struct.pack("<i", KEY) + combo((47,), version=1)], None)], version=1)


class SavedBindings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            pk = packs.load(HERE.parent, dict(os.environ, T2D_PORT=str(locate.port())))
        except (packs.PackError, SystemExit) as e:
            raise unittest.SkipTest(f"the game pack doesn't load here ({e})")
        p = build.Paths(type("A", (), {"arch": "x64", "config": "Release"}), pk)
        if not CSC.is_file() or not (p.bcl / "mscorlib.dll").is_file() or not (p.engine_managed / "UnityEngine.CoreModule.dll").is_file():
            raise unittest.SkipTest("no csc or no Unity 6000.0.60f1 extraction in the T2D port")
        cls.dir = fresh("incontrol")
        p.root = cls.dir  # build_replacement logs to <root>/InControl-build.log
        cls.dll = cls.dir / "InControl.dll"
        build.build_replacement(p, pk.assembly("InControl"), cls.dll, selected={"InControl"}, produced={})
        (cls.dir / "CoreStub.cs").write_text(UNITY_CORE_STUB, encoding="utf-8")
        (cls.dir / "InputStub.cs").write_text(UNITY_INPUT_STUB, encoding="utf-8")
        r = subprocess.run([str(CSC), "-nologo", "-target:library", f"-out:{cls.dir / 'UnityEngine.CoreModule.dll'}", str(cls.dir / "CoreStub.cs")], capture_output=True, text=True)
        assert r.returncode == 0, r.stdout
        r = subprocess.run([str(CSC), "-nologo", "-target:library", f"-out:{cls.dir / 'UnityEngine.InputLegacyModule.dll'}", f"-r:{cls.dir / 'UnityEngine.CoreModule.dll'}", str(cls.dir / "InputStub.cs")], capture_output=True, text=True)
        assert r.returncode == 0, r.stdout
        (cls.dir / "Driver.cs").write_text(DRIVER, encoding="utf-8")
        cls.driver = cls.dir / "Driver.exe"
        r = subprocess.run([str(CSC), "-nologo", f"-out:{cls.driver}", str(cls.dir / "Driver.cs")], capture_output=True, text=True)
        assert r.returncode == 0, r.stdout

    def parse(self, *blobs):
        (self.dir / "blobs.txt").write_text("\n".join(blobs) + "\n", encoding="ascii")
        r = subprocess.run([str(self.driver), str(self.dll), str(self.dir / "blobs.txt")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.strip().splitlines()

    def test_good_blobs_load(self):
        self.assertEqual(self.parse(GOOD, GOOD_V1), ["ok 3 5", "ok 1 1"])

    def test_include_size_minus_one(self):
        out = self.parse(blob([("Melee", [key(47, include_size=-1)], None)]))
        self.assertEqual(out, ["refused InvalidDataException: A key combination's include size is -1, not 0 to 8."])

    def test_include_size_nine(self):
        out = self.parse(blob([("Melee", [key(47, include_size=9)], None)]))
        self.assertEqual(out, ["refused InvalidDataException: A key combination's include size is 9, not 0 to 8."])

    def test_exclude_size_minus_one(self):
        out = self.parse(blob([("Melee", [key(47, exclude_size=-1)], None)]))
        self.assertEqual(out, ["refused InvalidDataException: A key combination's exclude size is -1, not 0 to 8."])

    def test_bad_counts(self):
        out = self.parse(blob([("Melee", [key(47)], None)], count=-1),
                         blob([("Melee", [key(47)], None)], count=0x7FFFFFFF),
                         blob([("Melee", [key(47)], -1)]),
                         blob([("Melee", [key(47)], 0x7FFFFFFF)]))
        self.assertEqual(len(out), 4)
        for line in out:
            self.assertRegex(line, r"^refused InvalidDataException: The (action|binding) count is -?\d+, more than the \d+ bytes left hold\.$")

    def test_bad_binding_type_and_short_data(self):
        out = self.parse(blob([("Melee", [struct.pack("<ii", 9, 0)], None)]), GOOD[:-12] + "AAAA", "not base64!")
        self.assertEqual(out[0], "refused InvalidDataException: Don't know how to load BindingSourceType: 9")
        self.assertTrue(out[1].startswith("refused EndOfStreamException") or out[1].startswith("refused InvalidDataException"), out[1])
        self.assertTrue(out[2].startswith("refused FormatException"), out[2])

    def test_a_late_error_refuses_the_whole_blob(self):
        # The first action is fine, the second is bad: nothing is returned, so Load changes no action.
        out = self.parse(blob([("Jump", [key(61)], None), ("Melee", [key(47, include_size=-1)], None)]))
        self.assertTrue(out[0].startswith("refused InvalidDataException"), out[0])

    def test_bound_to_cleared_on_remove_clear_reset_and_detect(self):
        r = subprocess.run([str(self.driver), str(self.dll), "boundto"], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), "boundto ok")


if __name__ == "__main__":
    unittest.main()
