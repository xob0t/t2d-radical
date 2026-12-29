using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

class Stage
{
    // Each replacement must have exactly the static signature of the Unity call.
    static readonly Dictionary<string, string> Hooks = new Dictionary<string, string>
    {
        { "UnityEngine.Application.get_systemLanguage", "Language" },
        { "UnityEngine.Application.get_persistentDataPath", "Saves" },
        { "UnityEngine.Input.GetKey", "Key" },
        { "UnityEngine.Input.GetJoystickNames", "Pads" },
        { "UnityEngine.Cursor.set_visible", "IgnoreFlag" },
        { "UnityEngine.Screen.set_fullScreen", "IgnoreFlag" },
        { "UnityEngine.Screen.SetResolution", "Resolution" }
    };

    static void InstallInit(ModuleDefinition module, MethodReference init)
    {
        var awake = module.GetType("com.twissgreen.unity.UnityMain").Methods.Single(m => m.Name == "Awake");
        var code = awake.Body.Instructions;
        // Keep the original frame-rate setup before Replay.Init. Do not let a branch skip the hook.
        if (awake.IsStatic || awake.HasParameters || awake.ReturnType.MetadataType != MetadataType.Void ||
            awake.Body.HasExceptionHandlers || code.Last().OpCode != OpCodes.Ret ||
            code.Take(code.Count - 1).Any(i => i.OpCode.FlowControl != FlowControl.Next &&
                                                i.OpCode.FlowControl != FlowControl.Call))
            throw new Exception("expected straight-line UnityMain.Awake() with one return");
        var il = awake.Body.GetILProcessor();
        il.InsertBefore(code.Last(), il.Create(OpCodes.Call, init));
    }

    // Recovered native register merges can assign an integer to an unused reference
    // local. Mono rejects the method before executing it. Keep evaluation of the
    // assigned value and discard it only if the local is never read or addressed.
    static void DiscardUnused(MethodDefinition method)
    {
        var vars = method.Body.Variables;
        var used = new bool[vars.Count];
        foreach (var ins in method.Body.Instructions)
        {
            if (ins.OpCode.Code >= Code.Ldloc_0 && ins.OpCode.Code <= Code.Ldloc_3)
                used[ins.OpCode.Code - Code.Ldloc_0] = true;
            else if (ins.Operand is VariableDefinition && !ins.OpCode.Name.StartsWith("stloc"))
                used[((VariableDefinition)ins.Operand).Index] = true;
        }
        foreach (var ins in method.Body.Instructions)
        {
            if (!ins.OpCode.Name.StartsWith("stloc")) continue;
            int v = ins.Operand == null ? ins.OpCode.Code - Code.Stloc_0 : ((VariableDefinition)ins.Operand).Index;
            if (used[v] || vars[v].VariableType.IsValueType) continue;
            ins.OpCode = OpCodes.Pop;
            ins.Operand = null;
        }
    }

    static void Main(string[] args)
    {
        var helper = ModuleDefinition.ReadModule("Managed/Replay.dll").GetType("Replay");
        var resolver = new DefaultAssemblyResolver();
        resolver.AddSearchDirectory(Path.GetFullPath("Managed"));
        var touched = new HashSet<ModuleDefinition>();
        var missing = new HashSet<string>(Hooks.Keys);
        bool initialized = false;
        foreach (string input in args)
        {
            var module = ModuleDefinition.ReadModule(input, new ReaderParameters { AssemblyResolver = resolver });
            // Rewind retains calls inlined into the game by IL2CPP. Expose the referenced
            // members in the private Mono facade only, keeping the actual Unity implementations.
            foreach (var member in module.GetMemberReferences())
            {
                string scope = member.DeclaringType.Scope.Name;
                if (!scope.StartsWith("UnityEngine.") && scope != "mscorlib" && scope != "System") continue;
                IMemberDefinition target;
                try { target = member.Resolve(); }
                catch (Exception ex) { throw new Exception("Cannot resolve " + member.FullName + " in " + scope, ex); }
                if (target == null) throw new Exception("Cannot resolve " + member.FullName + " in " + scope);
                var type = target.DeclaringType;
                if (type.Module.Name != scope + ".dll") throw new Exception(member.FullName);
                if (member.Name == "MemberwiseClone") continue;
                var field = target as FieldDefinition;
                var func = target as MethodDefinition;
                if ((type.IsPublic || type.IsNestedPublic) && (field != null ? field.IsPublic : func.IsPublic)) continue;
                Console.WriteLine("Mono binding: " + member.FullName);
                if (type.IsNested) type.IsNestedPublic = true;
                else type.IsPublic = true;
                if (field != null) field.IsPublic = true;
                else func.IsPublic = true;
                touched.Add(type.Module);
            }
            Func<string, MethodReference> replay = name => module.ImportReference(helper.Methods.Single(m => m.Name == name));
            if (module.Name == "Assembly-CSharp.dll")
            {
                InstallInit(module, replay("Init"));
                initialized = true;
            }
            foreach (var method in module.GetTypes().SelectMany(t => t.Methods))
            {
                if (method.IsPInvokeImpl) throw new Exception("native call " + method);
                if (method.IsInternalCall)
                {
                    method.ImplAttributes = MethodImplAttributes.IL;
                    var il = method.Body.GetILProcessor();
                    if (method.FullName == "System.String Radical.Runtime::Target()")
                        il.Emit(OpCodes.Ldstr, "pc");
                    else if (method.FullName == "System.Boolean Radical.Trophy::Unlock(System.Int32)")
                        il.Emit(OpCodes.Ldc_I4_0);
                    else throw new Exception("unexpected host call " + method);
                    il.Emit(OpCodes.Ret);
                }
                if (!method.HasBody) continue;
                DiscardUnused(method);
                foreach (var ins in method.Body.Instructions)
                {
                    var call = ins.Operand as MethodReference;
                    if (call == null) continue;
                    string key = call.DeclaringType.FullName + "." + call.Name;
                    string name;
                    if (!Hooks.TryGetValue(key, out name)) continue;
                    var replacement = replay(name);
                    if (ins.OpCode != OpCodes.Call || call.HasThis || replacement.HasThis ||
                        call.HasGenericParameters || call.IsGenericInstance ||
                        call.ReturnType.FullName != replacement.ReturnType.FullName ||
                        !call.Parameters.Select(p => p.ParameterType.FullName).SequenceEqual(
                            replacement.Parameters.Select(p => p.ParameterType.FullName)))
                        throw new Exception("Unexpected replay call in " + method.FullName + ": " + ins);
                    ins.Operand = replacement;
                    missing.Remove(key);
                }
            }
            module.Write(Path.Combine("Managed", Path.GetFileName(input)));
        }
        if (!initialized || missing.Count != 0)
            throw new Exception("Missing replay hooks: " + (initialized ? "" : "UnityMain.Awake ") + string.Join(", ", missing));
        foreach (var module in touched)
        {
            string output = Path.Combine("Managed", module.Name);
            module.Write(output + ".tmp");
            module.Dispose();
        }
    }
}
