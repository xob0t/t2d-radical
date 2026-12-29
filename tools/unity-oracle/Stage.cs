using System;
using System.IO;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

class Stage
{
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
        var touched = new System.Collections.Generic.HashSet<ModuleDefinition>();
        foreach (string input in args)
        {
            var module = ModuleDefinition.ReadModule(input, new ReaderParameters { AssemblyResolver = resolver });
            // Rewind retains calls inlined into the game by IL2CPP. Expose the referenced
            // members in the private Mono facade only, keeping the actual Unity implementations.
            foreach (var member in module.GetMemberReferences())
            {
                string scope = member.DeclaringType.Scope.Name;
                if (!scope.StartsWith("UnityEngine.") && scope != "mscorlib" && scope != "System") continue;
                var target = member.Resolve();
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
                var awake = module.GetType("com.twissgreen.unity.UnityMain").Methods.Single(m => m.Name == "Awake");
                var il = awake.Body.GetILProcessor();
                il.InsertBefore(awake.Body.Instructions.Last(), il.Create(OpCodes.Call, replay("Init")));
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
                    switch (call.DeclaringType.FullName + "." + call.Name)
                    {
                        case "UnityEngine.Application.get_systemLanguage": ins.Operand = replay("Language"); break;
                        case "UnityEngine.Application.get_persistentDataPath": ins.Operand = replay("Saves"); break;
                        case "UnityEngine.Input.GetKey": ins.Operand = replay("Key"); break;
                        case "UnityEngine.Input.GetJoystickNames": ins.Operand = replay("Pads"); break;
                        case "UnityEngine.Cursor.set_visible":
                        case "UnityEngine.Screen.set_fullScreen": ins.OpCode = OpCodes.Pop; ins.Operand = null; break;
                        case "UnityEngine.Screen.SetResolution": ins.Operand = replay("Resolution"); break;
                    }
                }
            }
            module.Write(Path.Combine("Managed", Path.GetFileName(input)));
        }
        foreach (var module in touched)
        {
            string output = Path.Combine("Managed", module.Name);
            module.Write(output + ".tmp");
            module.Dispose();

        }
    }
}
