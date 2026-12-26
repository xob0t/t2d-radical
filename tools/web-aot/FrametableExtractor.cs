// Extracts T2D's frame table JSON directly from Rewind's pre-repair Assembly-CSharp.dll via Mono.Cecil,
// matching tools/atlas-repack/frametable.py + il.py (MIT, (c) 2026 xob0t).
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using Mono.Cecil;
using Mono.Cecil.Cil;

namespace T2dWebAot;

internal static class FrametableExtractor
{
    private const string PackTypeName = "com.bitmapbureau.terminator.AssetsPack";
    private const string AssetsTypeName = "com.bitmapbureau.terminator.Assets";
    private const int PackSize = 4096;

    private static readonly (string Key, string Method, string Field)[] Jagged =
    {
        ("tex", "staticInit5", "imagetexframes_tex"),
        ("uvx", "staticInit6", "imagetexframes_uvx"),
        ("uvy", "staticInit7", "imagetexframes_uvy"),
        ("uvw", "staticInit8", "imagetexframes_uvw"),
        ("uvh", "staticInit9", "imagetexframes_uvh"),
        ("frw", "staticInit10", "imagetexframes_frw"),
        ("frh", "staticInit11", "imagetexframes_frh"),
        ("ofx", "staticInit12", "imagetexframes_ofx"),
        ("ofy", "staticInit13", "imagetexframes_ofy"),
    };

    private static readonly string[] BlobFieldNames =
    {
        "imagewidth", "imageheight", "imagetexframes_sfw", "imagetexframes_sfh",
    };

    private sealed class UnknownVal
    {
        public readonly string What;
        public FieldDefinition BlobField;
        public UnknownVal(string what) { What = what; }
    }

    private sealed class FieldHandleVal
    {
        public readonly FieldDefinition Field;
        public FieldHandleVal(FieldDefinition field) { Field = field; }
    }

    public static string ExtractJson(string assemblyCSharpPath)
    {
        var resolver = new DefaultAssemblyResolver();
        resolver.AddSearchDirectory(Path.GetDirectoryName(Path.GetFullPath(assemblyCSharpPath)));
        using var module = ModuleDefinition.ReadModule(assemblyCSharpPath, new ReaderParameters
        {
            AssemblyResolver = resolver,
            ReadingMode = ReadingMode.Immediate,
            InMemory = true,
        });

        var assetsType = FindType(module, AssetsTypeName);
        var packType = FindType(module, PackTypeName);

        var consts = ReadConstants(assetsType);
        var initStatics = new Dictionary<(string, string), object>();
        foreach (var kv in consts)
            initStatics[(AssetsTypeName, kv.Key)] = kv.Value;

        var (statics2, _) = RunStraightLine(FindMethod(packType, "staticInit2"), initStatics);
        if (!statics2.TryGetValue((PackTypeName, "imageclassname"), out var clsObj) || clsObj is not object[] clsArr)
            throw new InvalidDataException("staticInit2: imageclassname is not stored as an array");
        int n = clsArr.Length;
        var cls = new int[n];
        for (int i = 0; i < n; i++) cls[i] = ToInt(clsArr[i]);

        var blobs = ReadBlobFields(packType);

        var tables = new Dictionary<string, object[][]>();
        var gaps = new Dictionary<string, (int Markers, int Unset)>();
        foreach (var (key, methodName, fieldName) in Jagged)
        {
            var (st, markers) = RunStraightLine(FindMethod(packType, methodName), new Dictionary<(string, string), object>());
            if (!st.TryGetValue((PackTypeName, fieldName), out var arrObj) || arrObj is not object[] outer)
                throw new InvalidDataException($"{methodName}: {fieldName} is not stored as an array");
            if (outer.Length != n)
                throw new InvalidDataException($"{fieldName} has {outer.Length} rows, imageclassname {n}");
            var rows = new object[n][];
            int holes = 0;
            for (int i = 0; i < n; i++)
            {
                if (outer[i] is not object[] inner)
                    throw new InvalidDataException($"{fieldName}: row {i} never stored");
                rows[i] = inner;
                for (int j = 0; j < inner.Length; j++)
                {
                    if (inner[j] == null) holes++;
                }
            }
            gaps[key] = (markers, holes);
            if (holes > 0 && markers > 0)
                throw new InvalidDataException($"{fieldName}: Rewind left {holes} gaps in {methodName}");
            for (int i = 0; i < n; i++)
            {
                for (int j = 0; j < rows[i].Length; j++)
                {
                    if (rows[i][j] == null) rows[i][j] = 0;
                }
            }
            tables[key] = rows;
        }

        var names = new Dictionary<int, string>();
        foreach (var kv in consts.OrderBy(kv => kv.Key, StringComparer.Ordinal))
        {
            if (kv.Key.StartsWith("IMAGE_", StringComparison.Ordinal)
                && !kv.Key.StartsWith("IMAGE_ARRAY_", StringComparison.Ordinal))
            {
                names.TryAdd(kv.Value, kv.Key);
            }
        }

        var problems = new List<string>();
        using var ms = new MemoryStream();
        using (var w = new Utf8JsonWriter(ms))
        {
            w.WriteStartObject();
            w.WriteNumber("rows", n);
            w.WriteNumber("pack_size", PackSize);
            w.WriteStartArray("images");
            for (int i = 0; i < n; i++)
            {
                w.WriteStartObject();
                w.WriteNumber("row", i);
                w.WriteNumber("id", cls[i]);
                w.WriteString("name", names.TryGetValue(cls[i], out var nm) ? nm : $"#{cls[i]}");
                w.WriteNumber("width", blobs["imagewidth"][i]);
                w.WriteNumber("height", blobs["imageheight"][i]);
                w.WriteNumber("sfw", blobs["imagetexframes_sfw"][i]);
                w.WriteNumber("sfh", blobs["imagetexframes_sfh"][i]);
                w.WriteStartArray("frames");
                int fcount = tables["tex"][i].Length;
                for (int j = 0; j < fcount; j++)
                {
                    double uvx = ToDouble(tables["uvx"][i][j]);
                    double uvy = ToDouble(tables["uvy"][i][j]);
                    double uvw = ToDouble(tables["uvw"][i][j]);
                    double uvh = ToDouble(tables["uvh"][i][j]);
                    int x = (int)Math.Round(uvx * PackSize, MidpointRounding.ToEven);
                    int y = (int)Math.Round(uvy * PackSize, MidpointRounding.ToEven);
                    int uw = (int)Math.Round(uvw * PackSize, MidpointRounding.ToEven);
                    int uh = (int)Math.Round(uvh * PackSize, MidpointRounding.ToEven);
                    if (Math.Abs(uvx * PackSize - x) > 1e-6) problems.Add($"row {i} frame {j}: uvx * 4096 = {uvx * PackSize}, not whole");
                    if (Math.Abs(uvy * PackSize - y) > 1e-6) problems.Add($"row {i} frame {j}: uvy * 4096 = {uvy * PackSize}, not whole");
                    if (Math.Abs(uvw * PackSize - uw) > 1e-6) problems.Add($"row {i} frame {j}: uvw * 4096 = {uvw * PackSize}, not whole");
                    if (Math.Abs(uvh * PackSize - uh) > 1e-6) problems.Add($"row {i} frame {j}: uvh * 4096 = {uvh * PackSize}, not whole");
                    int frw = ToInt(tables["frw"][i][j]);
                    int frh = ToInt(tables["frh"][i][j]);
                    if (uw != frw || uh != frh)
                        problems.Add($"row {i} frame {j}: uv size {uw}x{uh}, trimmed size {frw}x{frh}");
                    w.WriteStartObject();
                    w.WriteNumber("pack", ToInt(tables["tex"][i][j]));
                    w.WriteNumber("x", x);
                    w.WriteNumber("y", y);
                    w.WriteNumber("w", uw);
                    w.WriteNumber("h", uh);
                    w.WriteNumber("ox", ToInt(tables["ofx"][i][j]));
                    w.WriteNumber("oy", ToInt(tables["ofy"][i][j]));
                    w.WriteEndObject();
                }
                w.WriteEndArray();
                w.WriteEndObject();
            }
            w.WriteEndArray();

            w.WriteStartObject("constants");
            foreach (var kv in consts.OrderBy(kv => kv.Key, StringComparer.Ordinal))
                w.WriteNumber(kv.Key, kv.Value);
            w.WriteEndObject();

            w.WriteStartObject("gaps");
            foreach (var (key, _, _) in Jagged)
            {
                var g = gaps[key];
                w.WriteStartObject(key);
                w.WriteNumber("markers", g.Markers);
                w.WriteNumber("unset", g.Unset);
                w.WriteEndObject();
            }
            w.WriteEndObject();

            w.WriteStartArray("problems");
            foreach (string p in problems) w.WriteStringValue(p);
            w.WriteEndArray();
            w.WriteEndObject();
        }
        if (problems.Count > 0)
            throw new InvalidDataException($"Frame table has {problems.Count} problems (first: {problems[0]})");
        return System.Text.Encoding.UTF8.GetString(ms.ToArray());
    }

    private static TypeDefinition FindType(ModuleDefinition module, string fullName)
    {
        var t = module.GetType(fullName);
        if (t == null) throw new KeyNotFoundException($"Type not found: {fullName}");
        return t;
    }

    private static MethodDefinition FindMethod(TypeDefinition type, string name)
    {
        var matches = type.Methods.Where(m => m.Name == name).ToList();
        if (matches.Count != 1)
            throw new KeyNotFoundException($"{type.FullName}.{name}: {matches.Count} methods");
        return matches[0];
    }

    private static bool TryGetConstI4(Instruction ins, out int value)
    {
        switch (ins.OpCode.Code)
        {
            case Code.Ldc_I4_M1: value = -1; return true;
            case Code.Ldc_I4_0: value = 0; return true;
            case Code.Ldc_I4_1: value = 1; return true;
            case Code.Ldc_I4_2: value = 2; return true;
            case Code.Ldc_I4_3: value = 3; return true;
            case Code.Ldc_I4_4: value = 4; return true;
            case Code.Ldc_I4_5: value = 5; return true;
            case Code.Ldc_I4_6: value = 6; return true;
            case Code.Ldc_I4_7: value = 7; return true;
            case Code.Ldc_I4_8: value = 8; return true;
            case Code.Ldc_I4_S: value = (sbyte)ins.Operand; return true;
            case Code.Ldc_I4: value = (int)ins.Operand; return true;
            default: value = 0; return false;
        }
    }

    private static Dictionary<string, int> ReadConstants(TypeDefinition assetsType)
    {
        var outMap = new Dictionary<string, int>(StringComparer.Ordinal);
        var cctor = FindMethod(assetsType, ".cctor");
        Instruction prev = null;
        foreach (var ins in cctor.Body.Instructions)
        {
            if (ins.OpCode.Code == Code.Stsfld && prev != null && ins.Operand is FieldReference fr)
            {
                if (fr.DeclaringType.FullName == AssetsTypeName
                    && (fr.Name.StartsWith("IMAGE_", StringComparison.Ordinal)
                        || fr.Name.StartsWith("MAP_", StringComparison.Ordinal))
                    && TryGetConstI4(prev, out int v))
                {
                    outMap[fr.Name] = v;
                }
            }
            prev = ins;
        }
        return outMap;
    }

    private static Dictionary<string, int[]> ReadBlobFields(TypeDefinition packType)
    {
        var outMap = new Dictionary<string, int[]>(StringComparer.Ordinal);
        var m = FindMethod(packType, "staticInit");
        FieldDefinition token = null;
        foreach (var ins in m.Body.Instructions)
        {
            if (ins.OpCode.Code == Code.Ldtoken && ins.Operand is FieldReference fr)
            {
                token = fr.Resolve();
            }
            else if (ins.OpCode.Code == Code.Stsfld && ins.Operand is FieldReference sf && token != null)
            {
                if (sf.DeclaringType.FullName == PackTypeName && BlobFieldNames.Contains(sf.Name))
                {
                    byte[] raw = token.InitialValue;
                    if (raw == null || (raw.Length % 4) != 0)
                        throw new InvalidDataException($"Invalid blob for {sf.Name}");
                    var ints = new int[raw.Length / 4];
                    for (int i = 0; i < ints.Length; i++)
                        ints[i] = BitConverter.ToInt32(raw, i * 4);
                    outMap[sf.Name] = ints;
                    token = null;
                }
            }
        }
        foreach (string b in BlobFieldNames)
        {
            if (!outMap.ContainsKey(b))
                throw new InvalidDataException($"AssetsPack.staticInit: no blob for {b}");
        }
        return outMap;
    }

    private static (Dictionary<(string, string), object> Statics, int Markers) RunStraightLine(
        MethodDefinition method,
        Dictionary<(string, string), object> statics)
    {
        var stack = new Stack<object>();
        var locs = new Dictionary<int, object>();
        int markers = 0;

        foreach (var ins in method.Body.Instructions)
        {
            var code = ins.OpCode.Code;
            if (ins.OpCode.FlowControl is FlowControl.Branch or FlowControl.Cond_Branch)
                throw new InvalidDataException($"IL_{ins.Offset:X4}: a branch; straight-line evaluator only");

            if (code == Code.Nop) continue;
            if (TryGetConstI4(ins, out int i4)) { stack.Push(i4); continue; }
            switch (code)
            {
                case Code.Ldc_I8: stack.Push((long)ins.Operand); break;
                case Code.Ldc_R4: stack.Push((double)(float)ins.Operand); break;
                case Code.Ldc_R8: stack.Push((double)ins.Operand); break;
                case Code.Ldnull: stack.Push(null); break;
                case Code.Ldstr: stack.Push((string)ins.Operand); break;
                case Code.Ldloc_0: stack.Push(locs.GetValueOrDefault(0)); break;
                case Code.Ldloc_1: stack.Push(locs.GetValueOrDefault(1)); break;
                case Code.Ldloc_2: stack.Push(locs.GetValueOrDefault(2)); break;
                case Code.Ldloc_3: stack.Push(locs.GetValueOrDefault(3)); break;
                case Code.Ldloc_S:
                case Code.Ldloc:
                    stack.Push(locs.GetValueOrDefault(((VariableDefinition)ins.Operand).Index));
                    break;
                case Code.Stloc_0: locs[0] = stack.Pop(); break;
                case Code.Stloc_1: locs[1] = stack.Pop(); break;
                case Code.Stloc_2: locs[2] = stack.Pop(); break;
                case Code.Stloc_3: locs[3] = stack.Pop(); break;
                case Code.Stloc_S:
                case Code.Stloc:
                    locs[((VariableDefinition)ins.Operand).Index] = stack.Pop();
                    break;
                case Code.Dup: stack.Push(stack.Peek()); break;
                case Code.Pop: stack.Pop(); break;
                case Code.Conv_I1: stack.Push(ConvertInt(stack.Pop(), 8, true)); break;
                case Code.Conv_I2: stack.Push(ConvertInt(stack.Pop(), 16, true)); break;
                case Code.Conv_I4: stack.Push(ConvertInt(stack.Pop(), 32, true)); break;
                case Code.Conv_I8:
                case Code.Conv_I: stack.Push(ConvertInt(stack.Pop(), 64, true)); break;
                case Code.Conv_U1: stack.Push(ConvertInt(stack.Pop(), 8, false)); break;
                case Code.Conv_U2: stack.Push(ConvertInt(stack.Pop(), 16, false)); break;
                case Code.Conv_U4: stack.Push(ConvertInt(stack.Pop(), 32, false)); break;
                case Code.Conv_U8:
                case Code.Conv_U: stack.Push(ConvertInt(stack.Pop(), 64, false)); break;
                case Code.Conv_R4:
                case Code.Conv_R8:
                case Code.Conv_R_Un:
                    {
                        var v = stack.Pop();
                        stack.Push(v is int or long ? Convert.ToDouble(v) : v);
                        break;
                    }
                case Code.Newarr:
                    {
                        var nObj = stack.Pop();
                        stack.Push(nObj is int n ? new object[n] : new UnknownVal("newarr"));
                        break;
                    }
                case Code.Stelem_Any:
                case Code.Stelem_I:
                case Code.Stelem_I1:
                case Code.Stelem_I2:
                case Code.Stelem_I4:
                case Code.Stelem_I8:
                case Code.Stelem_R4:
                case Code.Stelem_R8:
                case Code.Stelem_Ref:
                    {
                        var val = stack.Pop();
                        var idxObj = stack.Pop();
                        var arrObj = stack.Pop();
                        if (arrObj is object[] arr && idxObj is int idx)
                            arr[idx] = val;
                        break;
                    }
                case Code.Ldsfld:
                    {
                        var fr = (FieldReference)ins.Operand;
                        var key = (fr.DeclaringType.FullName, fr.Name);
                        stack.Push(statics.TryGetValue(key, out var v) ? v : new UnknownVal($"{key.Item1}.{key.Item2}"));
                        break;
                    }
                case Code.Stsfld:
                    {
                        var fr = (FieldReference)ins.Operand;
                        statics[(fr.DeclaringType.FullName, fr.Name)] = stack.Pop();
                        break;
                    }
                case Code.Ldtoken:
                    if (ins.Operand is FieldReference tfr)
                        stack.Push(new FieldHandleVal(tfr.Resolve()));
                    else
                        stack.Push(new UnknownVal("token"));
                    break;
                case Code.Call:
                case Code.Callvirt:
                case Code.Newobj:
                    {
                        var mr = (MethodReference)ins.Operand;
                        int popCount = mr.Parameters.Count + (mr.HasThis && code != Code.Newobj ? 1 : 0);
                        var args = new object[popCount];
                        for (int k = popCount - 1; k >= 0; k--) args[k] = stack.Pop();
                        string owner = mr.DeclaringType.FullName;
                        if (owner == "__Rewind") markers++;
                        if (owner == "System.Runtime.CompilerServices.RuntimeHelpers" && mr.Name == "InitializeArray")
                        {
                            InitializeArray(args[0], ((FieldHandleVal)args[1]).Field);
                        }
                        if (code == Code.Newobj || mr.ReturnType.MetadataType != MetadataType.Void)
                            stack.Push(new UnknownVal($"{owner}.{mr.Name}"));
                        break;
                    }
                case Code.Ret:
                    return (statics, markers);
                default:
                    throw new InvalidDataException($"IL_{ins.Offset:X4}: opcode {ins.OpCode.Name} not handled");
            }
        }
        return (statics, markers);
    }

    private static object ConvertInt(object v, int bits, bool signed)
    {
        if (v is not int && v is not long) return v;
        ulong u = unchecked((ulong)Convert.ToInt64(v));
        if (bits < 64)
        {
            ulong mask = (1UL << bits) - 1;
            u &= mask;
            if (signed && ((u >> (bits - 1)) & 1) != 0)
                return unchecked((int)(u | ~mask));
            return (int)u;
        }
        return signed ? unchecked((long)u) : (object)u;
    }

    private static void InitializeArray(object target, FieldDefinition field)
    {
        if (target is UnknownVal u)
        {
            u.BlobField = field;
            return;
        }
        var arr = (object[])target;
        byte[] raw = field.InitialValue;
        int n = arr.Length;
        if (raw.Length == 4 * n)
        {
            for (int i = 0; i < n; i++) arr[i] = BitConverter.ToInt32(raw, i * 4);
        }
        else if (raw.Length == 8 * n)
        {
            for (int i = 0; i < n; i++) arr[i] = BitConverter.ToDouble(raw, i * 8);
        }
        else
        {
            throw new InvalidDataException($"InitializeArray: {raw.Length} bytes for {n} elements");
        }
    }

    private static int ToInt(object v) => v switch
    {
        int i => i,
        long l => (int)l,
        double d => (int)d,
        null => 0,
        _ => Convert.ToInt32(v),
    };

    private static double ToDouble(object v) => v switch
    {
        double d => d,
        float f => f,
        int i => i,
        long l => l,
        null => 0.0,
        _ => Convert.ToDouble(v),
    };
}
