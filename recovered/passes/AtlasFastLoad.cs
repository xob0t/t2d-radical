using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

// The atlas fast-load pass: routes BitmapData.loadTexturePacks's ImageConversion.LoadImage(tex, textAsset.bytes, true)
// through Radical.TexturePack.LoadImage(tex, textAsset, true) (radical#62), falling back to ImageConversion.LoadImage
// whenever no texture pack is open, the asset isn't a pack source, or an older Radical lacks the icall.
//
// Why: when a texture pack is open, TextAsset.bytes otherwise allocates and reads all 12 PNGs (~47 MB) into managed
// byte[] arrays at startup (costing ~5.7 s and ~27 MiB GC heap on Vita), even though the pack immediately discards the
// pixels and replaces the Texture2D with a stand-in. Calling Radical.TexturePack.LoadImage directly adopts the stand-in
// from Radical's verified source-cache.bin (or streams its digest once) with zero managed allocation.
//
// What it adds to Assembly-CSharp:
// - Radical.TexturePack.LoadImage(UnityEngine.Texture2D, UnityEngine.TextAsset, bool), an extern InternalCall method
//   added to the existing Radical.TexturePack type (or created if ScenePreload hasn't run).
// - Radical.AtlasFastLoad.LoadImage(Texture2D, TextAsset, bool), a guarded helper with no static constructor:
//     try { if (!off && Radical.TexturePack.LoadImage(tex, asset, markNonReadable)) return true; }
//     catch (object) { try { off = true; } catch (object) { } }
//     return ImageConversion.LoadImage(tex, asset.bytes, markNonReadable);
// - Rewrites the single `callvirt TextAsset::get_bytes(); ldc.i4.{0,1}; call ImageConversion::LoadImage(...)` sequence
//   in BitmapData.loadTexturePacks(int) to push the same bool and call Radical.AtlasFastLoad::LoadImage.
//
// C# 5 and Mono.Cecil 0.10.0-beta6, like the port's other passes.
static class AtlasFastLoad
{
    const string BitmapDataType = "com.twissgreen.engine.display.BitmapData";
    const string GetBytesSig = "System.Byte[] UnityEngine.TextAsset::get_bytes()";
    const string LoadImageSig = "System.Boolean UnityEngine.ImageConversion::LoadImage(UnityEngine.Texture2D,System.Byte[],System.Boolean)";
    public const string IcallSig = "System.Boolean Radical.TexturePack::LoadImage(UnityEngine.Texture2D,UnityEngine.TextAsset,System.Boolean)";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition bmp = module.GetType(BitmapDataType);
        if (bmp == null)
        {
            errors.Add("atlas fast load: NO MATCH (" + BitmapDataType + " is missing)");
            return 0;
        }
        MethodDefinition[] found = bmp.Methods.Where(m => m.Name == "loadTexturePacks" && m.Parameters.Count == 1 && m.HasBody).ToArray();
        if (found.Length != 1)
        {
            errors.Add("atlas fast load: " + BitmapDataType + "::loadTexturePacks(1): " + found.Length + " matches, not 1");
            return 0;
        }
        MethodDefinition loadPacks = found[0];
        if (!loadPacks.IsStatic || loadPacks.Parameters[0].ParameterType.MetadataType != MetadataType.Int32 ||
            loadPacks.ReturnType.MetadataType != MetadataType.Void)
        {
            errors.Add("atlas fast load: " + Repairs.Engine.Name(loadPacks) + " changed shape");
            return 0;
        }

        // Find the exact sequence: callvirt TextAsset::get_bytes(); ldc.i4.{0,1}; call ImageConversion::LoadImage(...)
        IList<Instruction> ins = loadPacks.Body.Instructions;
        var matches = new List<int>();
        for (int i = 0; i + 2 < ins.Count; i++)
        {
            var m0 = ins[i].Operand as MethodReference;
            var m2 = ins[i + 2].Operand as MethodReference;
            if (ins[i].OpCode == OpCodes.Callvirt && m0 != null && m0.FullName == GetBytesSig &&
                (ins[i + 1].OpCode == OpCodes.Ldc_I4_0 || ins[i + 1].OpCode == OpCodes.Ldc_I4_1) &&
                ins[i + 2].OpCode == OpCodes.Call && m2 != null && m2.FullName == LoadImageSig)
                matches.Add(i);
        }
        if (matches.Count != 1)
        {
            errors.Add("atlas fast load: " + Repairs.Engine.Name(loadPacks) + ": " + matches.Count +
                       " TextAsset.bytes + ImageConversion.LoadImage site(s), not 1");
            return 0;
        }

        int at = matches[0];
        Instruction iBytes = ins[at], iBool = ins[at + 1], iLoad = ins[at + 2];
        var inner = new HashSet<Instruction> { iBool, iLoad };
        if (Targeted(loadPacks.Body, inner))
        {
            errors.Add("atlas fast load: a branch or exception handler lands inside the LoadImage sequence");
            return 0;
        }

        var getBytesRef = (MethodReference)iBytes.Operand;
        var loadImageRef = (MethodReference)iLoad.Operand;
        TypeReference tex2dRef = loadImageRef.Parameters[0].ParameterType;
        TypeReference textAssetRef = getBytesRef.DeclaringType;
        TypeReference boolT = module.TypeSystem.Boolean;

        // Reuse Radical.TexturePack if another pass (ScenePreload) already declared it; otherwise create it.
        TypeDefinition packType = module.GetType("Radical.TexturePack");
        if (packType == null)
        {
            packType = new TypeDefinition("Radical", "TexturePack",
                TypeAttributes.Public | TypeAttributes.Abstract | TypeAttributes.Sealed | TypeAttributes.BeforeFieldInit,
                module.TypeSystem.Object);
            module.Types.Add(packType);
        }
        if (packType.Methods.Any(m => m.FullName == IcallSig))
        {
            errors.Add("atlas fast load: " + IcallSig + " already exists");
            return 0;
        }
        var icall = new MethodDefinition("LoadImage",
            MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.HideBySig, boolT);
        icall.ImplAttributes = MethodImplAttributes.InternalCall | MethodImplAttributes.Managed;
        icall.Parameters.Add(new ParameterDefinition("tex", ParameterAttributes.None, tex2dRef));
        icall.Parameters.Add(new ParameterDefinition("asset", ParameterAttributes.None, textAssetRef));
        icall.Parameters.Add(new ParameterDefinition("markNonReadable", ParameterAttributes.None, boolT));
        packType.Methods.Add(icall);
        if (icall.FullName != IcallSig)
        {
            errors.Add("atlas fast load: icall signature '" + icall.FullName + "' != '" + IcallSig + "'");
            return 0;
        }

        // Guarded helper class (no static constructor).
        if (module.GetType("Radical.AtlasFastLoad") != null)
        {
            errors.Add("atlas fast load: Radical.AtlasFastLoad already exists");
            return 0;
        }
        var helperType = new TypeDefinition("Radical", "AtlasFastLoad",
            TypeAttributes.Public | TypeAttributes.Abstract | TypeAttributes.Sealed | TypeAttributes.BeforeFieldInit,
            module.TypeSystem.Object);
        module.Types.Add(helperType);
        var off = new FieldDefinition("off", FieldAttributes.Private | FieldAttributes.Static, boolT);
        helperType.Fields.Add(off);

        var helper = new MethodDefinition("LoadImage",
            MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.HideBySig, boolT);
        helper.Parameters.Add(new ParameterDefinition("tex", ParameterAttributes.None, tex2dRef));
        helper.Parameters.Add(new ParameterDefinition("asset", ParameterAttributes.None, textAssetRef));
        helper.Parameters.Add(new ParameterDefinition("markNonReadable", ParameterAttributes.None, boolT));
        helperType.Methods.Add(helper);

        ILProcessor p = helper.Body.GetILProcessor();
        Instruction tryStart = p.Create(OpCodes.Ldsfld, off);
        Instruction retTrue = p.Create(OpCodes.Ldc_I4_1);
        Instruction fallback = p.Create(OpCodes.Ldarg_0);
        Instruction leaveFallback = p.Create(OpCodes.Leave, fallback);
        Instruction leaveRetTrue = p.Create(OpCodes.Leave, retTrue);
        Instruction handler = p.Create(OpCodes.Pop);
        Instruction innerTry = p.Create(OpCodes.Ldc_I4_1);
        Instruction innerHandler = p.Create(OpCodes.Pop);
        Instruction handlerEnd = p.Create(OpCodes.Leave, fallback);

        p.Append(tryStart);
        p.Emit(OpCodes.Brtrue, leaveFallback);
        p.Emit(OpCodes.Ldarg_0);
        p.Emit(OpCodes.Ldarg_1);
        p.Emit(OpCodes.Ldarg_2);
        p.Emit(OpCodes.Call, icall);
        p.Emit(OpCodes.Brtrue, leaveRetTrue);
        p.Append(leaveFallback);
        p.Append(leaveRetTrue);
        p.Append(handler);
        p.Append(innerTry);
        p.Emit(OpCodes.Stsfld, off);
        p.Emit(OpCodes.Leave, handlerEnd);
        p.Append(innerHandler);
        p.Emit(OpCodes.Leave, handlerEnd);
        p.Append(handlerEnd);
        p.Append(retTrue);
        p.Emit(OpCodes.Ret);
        p.Append(fallback);
        p.Emit(OpCodes.Ldarg_1);
        p.Emit(OpCodes.Callvirt, getBytesRef);
        p.Emit(OpCodes.Ldarg_2);
        p.Emit(OpCodes.Call, loadImageRef);
        p.Emit(OpCodes.Ret);

        TypeReference any = module.TypeSystem.Object;
        helper.Body.ExceptionHandlers.Add(new ExceptionHandler(ExceptionHandlerType.Catch)
        {
            TryStart = innerTry, TryEnd = innerHandler, HandlerStart = innerHandler, HandlerEnd = handlerEnd, CatchType = any,
        });
        helper.Body.ExceptionHandlers.Add(new ExceptionHandler(ExceptionHandlerType.Catch)
        {
            TryStart = tryStart, TryEnd = handler, HandlerStart = handler, HandlerEnd = retTrue, CatchType = any,
        });

        // Rewrite `callvirt get_bytes; ldc.i4.{0,1}; call ImageConversion.LoadImage` -> `ldc.i4.{0,1}; call AtlasFastLoad.LoadImage`.
        // Keep iBytes in place (re-opcoded to iBool) so any branch landing at iBytes stays valid.
        Repairs.Cleanup.LongBranches(loadPacks.Body);
        iBytes.OpCode = iBool.OpCode;
        iBytes.Operand = iBool.Operand;
        iLoad.Operand = helper;
        loadPacks.Body.GetILProcessor().Remove(iBool);

        if (helperType.Methods.Any(m => m.IsConstructor && m.IsStatic))
            errors.Add("atlas fast load: Radical.AtlasFastLoad has a static constructor");
        foreach (MethodDefinition m in new[] { loadPacks, helper })
        {
            string bad = Repairs.StackCheck.Check(m);
            if (bad != null) errors.Add("atlas fast load: " + Repairs.Engine.Name(m) + ": " + bad);
        }
        log.Add("ATLAS-FAST-LOAD " + Repairs.Engine.Name(loadPacks) + ": routed through Radical.AtlasFastLoad.LoadImage (" + IcallSig + " with fallback)");
        return 1;
    }

    static bool Targeted(MethodBody body, HashSet<Instruction> instructions)
    {
        foreach (Instruction instruction in body.Instructions)
        {
            if (instruction.Operand is Instruction && instructions.Contains((Instruction)instruction.Operand)) return true;
            var targets = instruction.Operand as Instruction[];
            if (targets != null && targets.Any(instructions.Contains)) return true;
        }
        return body.ExceptionHandlers.Any(h => instructions.Contains(h.TryStart) || instructions.Contains(h.TryEnd) ||
            instructions.Contains(h.HandlerStart) || instructions.Contains(h.HandlerEnd) ||
            (h.FilterStart != null && instructions.Contains(h.FilterStart)));
    }
}
