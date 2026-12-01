using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

// The batched sprite renderer pass, adapted from the T2D Vita port's SpriteBatch (t2d-no-fate-vita, MIT,
// (c) 2026 xob0t: tools/downgrade/spritebatch/compat/SpriteBatch.cs and rewriter/SpriteBatchPatches.cs).
// Paired with xob0t/radical#66 (Radical.QuadBatch).
//
// What it does (rules R7 to R10, each strictly checked so a changed game shape fails the pass):
// - R7  BitmapData.CreateMultiMeshFrames(TextureFrames): returns `new Mesh[tframes.uvx.Length * 4]` instead
//       of creating ~153,710 Mesh objects at startup (~5-6 s Frame 0 + ~36 MiB permanent C heap saved).
// - R8  BitmapData.unityDraw and BitmapData.unityDrawClippedWidth: compute the placed sprite quad directly
//       from BitmapData's frame tables (exact same geometry, flip, align, position, rotation and scale as
//       T2D's meshes) and submit it to Radical.QuadBatch.Push (screen) or Radical.QuadBatch.DrawNow
//       (RenderTexture). Radical redirects stand-in textures to packed pages and merges consecutive runs
//       into ring-buffer draws sorted by z alongside fillRect / colorTransform.
// - R9  UnityMain.OnRenderObject: wraps Main.draw() in try { Main.draw(); } catch (Exception) {
//       Radical.QuadBatch.Discard(); throw; } and calls Radical.QuadBatch.Flush(UnityMain.m_RenderCamera)
//       right after Main.draw().
// - R10 Gfx.saturateImage(BitmapData, double): returns `image` directly (after R8 nothing reads bmfilter,
//       eliminating per-frame ColorMatrixFilter / double[20] garbage on locked achievement icons).
//
// C# 5 and Mono.Cecil 0.10.0-beta6, like the port's other passes.
static class SpriteBatch
{
    const string BitmapDataType = "com.twissgreen.engine.display.BitmapData";
    const string FramesType = "com.twissgreen.engine.display.TextureFrames";
    const string ColorTransformType = "com.twissgreen.engine.geom.ColorTransform";
    const string UnityMainType = "com.twissgreen.unity.UnityMain";
    const string MainType = "com.bitmapbureau.terminator.Main";
    const string GfxType = "com.bitmapbureau.terminator.Gfx";

    static readonly string[] DrawParams =
    {
        BitmapDataType, "System.Double", "System.Double", "System.Int32", "System.Int32", "System.Int32", "System.Int32",
        ColorTransformType, "System.Boolean", "System.Boolean", "System.Int32", "System.Int32",
        "com.twissgreen.engine.display.BlendMode", "System.Boolean", "System.Double", "System.Double", "System.Double",
    };
    static readonly string[] ClippedParams =
    {
        BitmapDataType, "System.Double", "System.Double", "System.Int32", "System.Int32", "System.Int32", "System.Int32",
        ColorTransformType, "System.Double",
    };

    const string PushSig = "System.Void Radical.QuadBatch::Push(UnityEngine.Texture,UnityEngine.Material,System.Single[],System.Int32,System.Int32)";
    const string DrawNowSig = "System.Void Radical.QuadBatch::DrawNow(UnityEngine.RenderTexture,UnityEngine.Texture,UnityEngine.Material,System.Single[],System.Int32,System.Int32)";
    const string FlushSig = "System.Void Radical.QuadBatch::Flush(UnityEngine.Camera)";
    const string DiscardSig = "System.Void Radical.QuadBatch::Discard()";

    public static int Run(ModuleDefinition module, List<string> log, List<string> errors)
    {
        TypeDefinition bmp = module.GetType(BitmapDataType);
        TypeDefinition frames = module.GetType(FramesType);
        TypeDefinition ct = module.GetType(ColorTransformType);
        TypeDefinition unityMain = module.GetType(UnityMainType);
        TypeDefinition main = module.GetType(MainType);
        TypeDefinition gfx = module.GetType(GfxType);
        if (bmp == null || frames == null || ct == null || unityMain == null || main == null || gfx == null)
        {
            errors.Add("spritebatch: NO MATCH (BitmapData, TextureFrames, ColorTransform, UnityMain, Main or Gfx is missing)");
            return 0;
        }

        // Validate target methods.
        MethodDefinition draw = FindExact(bmp, "unityDraw", DrawParams, errors);
        MethodDefinition clipped = FindExact(bmp, "unityDrawClippedWidth", ClippedParams, errors);
        MethodDefinition makeMeshes = FindExact(bmp, "CreateMultiMeshFrames", new[] { FramesType }, errors);
        MethodDefinition renderObj = FindExact(unityMain, "OnRenderObject", new string[0], errors);
        MethodDefinition saturate = FindExact(gfx, "saturateImage", new[] { BitmapDataType, "System.Double" }, errors);
        if (errors.Count > 0) return 0;

        if (draw.IsStatic || draw.ReturnType.MetadataType != MetadataType.Void ||
            clipped.IsStatic || clipped.ReturnType.MetadataType != MetadataType.Void)
        {
            errors.Add("spritebatch: R8: unityDraw or unityDrawClippedWidth is not an instance void method");
            return 0;
        }
        foreach (MethodDefinition m in new[] { draw, clipped })
        {
            int meshDraws = CountCalls(m, "Graphics", "DrawMesh");
            int nowDraws = CountCalls(m, "Graphics", "DrawMeshNow");
            int meshReads = CountField(m, BitmapDataType, "meshes", OpCodes.Ldfld);
            int zSteps = CountField(m, BitmapDataType, "zorder", OpCodes.Stsfld);
            if (meshDraws != 1 || nowDraws < 1 || meshReads < 1 || zSteps != 1)
                errors.Add("spritebatch: R8: " + m.Name + " changed shape (DrawMesh " + meshDraws + ", DrawMeshNow " +
                           nowDraws + ", meshes " + meshReads + ", zorder " + zSteps + ")");
        }
        if (!makeMeshes.IsStatic || makeMeshes.ReturnType.FullName != "UnityEngine.Mesh[]" ||
            CountCalls(makeMeshes, "Mesh", ".ctor") < 1 || CountCalls(makeMeshes, "Mesh", "MarkDynamic") < 1)
            errors.Add("spritebatch: R7: CreateMultiMeshFrames changed shape");

        // Ensure nothing outside unityDraw / unityDrawClippedWidth reads BitmapData.meshes, and nothing reads bmfilter.
        foreach (TypeDefinition t in AssemblyRefs.AllTypes(module.Types))
            foreach (MethodDefinition m in t.Methods.Where(x => x.HasBody))
            {
                if (m != draw && m != clipped && m != makeMeshes &&
                    m.Body.Instructions.Any(i => (i.OpCode == OpCodes.Ldfld || i.OpCode == OpCodes.Ldflda) &&
                                                 UsesField(i, BitmapDataType, "meshes")))
                    errors.Add("spritebatch: R7: " + Repairs.Engine.Name(m) + " reads BitmapData.meshes");
                if (m.Body.Instructions.Any(i => (i.OpCode == OpCodes.Ldfld || i.OpCode == OpCodes.Ldflda) &&
                                                 UsesField(i, BitmapDataType, "bmfilter")))
                    errors.Add("spritebatch: R10: " + Repairs.Engine.Name(m) + " reads BitmapData.bmfilter");
            }
        if (!saturate.IsStatic || saturate.ReturnType.FullName != BitmapDataType ||
            CountCalls(saturate, "BitmapData", "applyFilter") != 1)
            errors.Add("spritebatch: R10: Gfx.saturateImage changed shape");

        // Validate fields.
        FieldDefinition fUvxFrames = Field(frames, "uvx", "System.Double[]", errors);
        FieldDefinition fScreen = Field(bmp, "screen", "System.Boolean", errors);
        FieldDefinition fRentex = Field(bmp, "rentex", "UnityEngine.RenderTexture", errors);
        FieldDefinition fWidthHalf = Field(bmp, "width_half", "System.Double", errors);
        FieldDefinition fHeightHalf = Field(bmp, "height_half", "System.Double", errors);
        FieldDefinition fWidth = Field(bmp, "width", "System.Int32", errors);
        FieldDefinition fHeight = Field(bmp, "height", "System.Int32", errors);
        FieldDefinition fMeshHalfW = Field(bmp, "mesh_half_width", "System.Double", errors);
        FieldDefinition fMeshHalfH = Field(bmp, "mesh_half_height", "System.Double", errors);
        FieldDefinition fTexpackTex = Field(bmp, "texpack_tex", "System.Int32[]", errors);
        FieldDefinition fUvx = Field(bmp, "texpack_uvx", "System.Double[]", errors);
        FieldDefinition fUvy = Field(bmp, "texpack_uvy", "System.Double[]", errors);
        FieldDefinition fUvw = Field(bmp, "texpack_uvw", "System.Double[]", errors);
        FieldDefinition fUvh = Field(bmp, "texpack_uvh", "System.Double[]", errors);
        FieldDefinition fFrw = Field(bmp, "texpack_frw", "System.Int32[]", errors);
        FieldDefinition fFrh = Field(bmp, "texpack_frh", "System.Int32[]", errors);
        FieldDefinition fOfx = Field(bmp, "texpack_ofx", "System.Int32[]", errors);
        FieldDefinition fOfy = Field(bmp, "texpack_ofy", "System.Int32[]", errors);
        FieldDefinition fSfw = Field(bmp, "texpack_sfw", "System.Int32", errors);
        FieldDefinition fSfh = Field(bmp, "texpack_sfh", "System.Int32", errors);
        FieldDefinition fTexpack = Field(bmp, "texpack", "UnityEngine.Texture2D[]", errors);
        FieldDefinition fMainMat = Field(bmp, "main_material", "UnityEngine.Material", errors);
        FieldDefinition fCtMat = Field(bmp, "ct_material", "UnityEngine.Material", errors);
        FieldDefinition fZorder = Field(bmp, "zorder", "System.Double", errors);
        FieldDefinition fStrColor = Field(bmp, "STR_Color", "System.Int32", errors);
        FieldDefinition fStrColoff = Field(bmp, "STR_Coloff", "System.Int32", errors);
        FieldDefinition fMatUsed = Field(bmp, "matused", "System.Int32", errors);
        FieldDefinition fTexUsed = Field(bmp, "texused", "System.Int32", errors);
        FieldDefinition fMatUnknown = Field(bmp, "MATERIAL_UNKNOWN", "System.Int32", errors);
        FieldDefinition fTexUnknown = Field(bmp, "TEXTURE_UNKNOWN", "System.Int32", errors);
        FieldDefinition fColmul = Field(ct, "colmul", "UnityEngine.Color", errors);
        FieldDefinition fColoff = Field(ct, "coloff", "UnityEngine.Vector4", errors);
        FieldDefinition fRenderCam = Field(unityMain, "m_RenderCamera", "UnityEngine.Camera", errors);
        if (errors.Count > 0) return 0;

        if (module.GetType("Radical.QuadBatch") != null || module.GetType("Radical.SpriteBatch") != null)
        {
            errors.Add("spritebatch: Radical.QuadBatch or Radical.SpriteBatch already exists");
            return 0;
        }

        // Resolve UnityEngine.CoreModule / mscorlib references directly from existing module references.
        TypeReference voidT = module.TypeSystem.Void;
        TypeReference boolT = module.TypeSystem.Boolean;
        TypeReference i32 = module.TypeSystem.Int32;
        TypeReference f32 = module.TypeSystem.Single;
        TypeReference f64 = module.TypeSystem.Double;
        TypeReference f32Arr = new ArrayType(f32);
        IMetadataScope coreScope = fMainMat.FieldType.Scope;
        TypeReference texRef = new TypeReference("UnityEngine", "Texture", module, coreScope);
        TypeReference rtRef = fRentex.FieldType;
        TypeReference matRef = fMainMat.FieldType;
        TypeReference camRef = fRenderCam.FieldType;
        TypeReference colorRef = fColmul.FieldType;
        TypeReference vec4Ref = fColoff.FieldType;
        TypeReference mathRef = new TypeReference("System", "Math", module, module.TypeSystem.CoreLibrary);
        TypeReference excRef = new TypeReference("System", "Exception", module, module.TypeSystem.CoreLibrary);

        var texGetW = new MethodReference("get_width", i32, texRef) { HasThis = true };
        var texGetH = new MethodReference("get_height", i32, texRef) { HasThis = true };
        var mathSin = new MethodReference("Sin", f64, mathRef) { HasThis = false };
        mathSin.Parameters.Add(new ParameterDefinition(f64));
        var mathCos = new MethodReference("Cos", f64, mathRef) { HasThis = false };
        mathCos.Parameters.Add(new ParameterDefinition(f64));

        var colR = new FieldReference("r", f32, colorRef);
        var colG = new FieldReference("g", f32, colorRef);
        var colB = new FieldReference("b", f32, colorRef);
        var colA = new FieldReference("a", f32, colorRef);
        var vecX = new FieldReference("x", f32, vec4Ref);
        var vecY = new FieldReference("y", f32, vec4Ref);
        var vecZ = new FieldReference("z", f32, vec4Ref);
        var vecW = new FieldReference("w", f32, vec4Ref);

        // Declare Radical.QuadBatch icalls.
        var qbType = new TypeDefinition("Radical", "QuadBatch",
            TypeAttributes.Public | TypeAttributes.Abstract | TypeAttributes.Sealed | TypeAttributes.BeforeFieldInit,
            module.TypeSystem.Object);
        module.Types.Add(qbType);

        var qbPush = MakeIcall("Push", voidT, new[] {
            new ParameterDefinition("tex", ParameterAttributes.None, texRef),
            new ParameterDefinition("mat", ParameterAttributes.None, matRef),
            new ParameterDefinition("coords", ParameterAttributes.None, f32Arr),
            new ParameterDefinition("colorPropId", ParameterAttributes.None, i32),
            new ParameterDefinition("vecPropId", ParameterAttributes.None, i32),
        });
        var qbDrawNow = MakeIcall("DrawNow", voidT, new[] {
            new ParameterDefinition("target", ParameterAttributes.None, rtRef),
            new ParameterDefinition("tex", ParameterAttributes.None, texRef),
            new ParameterDefinition("mat", ParameterAttributes.None, matRef),
            new ParameterDefinition("coords", ParameterAttributes.None, f32Arr),
            new ParameterDefinition("colorPropId", ParameterAttributes.None, i32),
            new ParameterDefinition("vecPropId", ParameterAttributes.None, i32),
        });
        var qbFlush = MakeIcall("Flush", voidT, new[] {
            new ParameterDefinition("camera", ParameterAttributes.None, camRef),
        });
        var qbDiscard = MakeIcall("Discard", voidT, new ParameterDefinition[0]);
        qbType.Methods.Add(qbPush);
        qbType.Methods.Add(qbDrawNow);
        qbType.Methods.Add(qbFlush);
        qbType.Methods.Add(qbDiscard);
        if (qbPush.FullName != PushSig || qbDrawNow.FullName != DrawNowSig ||
            qbFlush.FullName != FlushSig || qbDiscard.FullName != DiscardSig)
        {
            errors.Add("spritebatch: Radical.QuadBatch icall signature mismatch");
            return 0;
        }

        // Add Radical.SpriteBatch helper class (no static constructor).
        var sbType = new TypeDefinition("Radical", "SpriteBatch",
            TypeAttributes.Public | TypeAttributes.Abstract | TypeAttributes.Sealed | TypeAttributes.BeforeFieldInit,
            module.TypeSystem.Object);
        module.Types.Add(sbType);
        var fCoords = new FieldDefinition("coords", FieldAttributes.Private | FieldAttributes.Static, f32Arr);
        sbType.Fields.Add(fCoords);

        // ---- Radical.SpriteBatch.SubmitQuad ----
        // Parameters:
        //   0: target (BitmapData), 1: source (BitmapData), 2: tex (Texture), 3: ct (ColorTransform),
        //   4: x (double), 5: y (double), 6: w (double), 7: h (double), 8: align (int),
        //   9: rotation (double), 10: hscale (double), 11: vscale (double),
        //   12: x0 (float), 13: x2 (float), 14: y0 (float), 15: y1 (float),
        //   16: u0 (float), 17: u2 (float), 18: v0 (float), 19: v1 (float)
        var submitQuad = new MethodDefinition("SubmitQuad",
            MethodAttributes.Private | MethodAttributes.Static | MethodAttributes.HideBySig, voidT);
        ParameterDefinition pTarget = Param(submitQuad, "target", bmp);
        ParameterDefinition pSource = Param(submitQuad, "source", bmp);
        ParameterDefinition pTex = Param(submitQuad, "tex", texRef);
        ParameterDefinition pCt = Param(submitQuad, "ct", ct);
        ParameterDefinition pX = Param(submitQuad, "x", f64);
        ParameterDefinition pY = Param(submitQuad, "y", f64);
        ParameterDefinition pW = Param(submitQuad, "w", f64);
        ParameterDefinition pH = Param(submitQuad, "h", f64);
        ParameterDefinition pAlign = Param(submitQuad, "align", i32);
        ParameterDefinition pRot = Param(submitQuad, "rotation", f64);
        ParameterDefinition pHs = Param(submitQuad, "hscale", f64);
        ParameterDefinition pVs = Param(submitQuad, "vscale", f64);
        ParameterDefinition pX0 = Param(submitQuad, "x0", f32);
        ParameterDefinition pX2 = Param(submitQuad, "x2", f32);
        ParameterDefinition pY0 = Param(submitQuad, "y0", f32);
        ParameterDefinition pY1 = Param(submitQuad, "y1", f32);
        ParameterDefinition pU0 = Param(submitQuad, "u0", f32);
        ParameterDefinition pU2 = Param(submitQuad, "u2", f32);
        ParameterDefinition pV0 = Param(submitQuad, "v0", f32);
        ParameterDefinition pV1 = Param(submitQuad, "v1", f32);
        sbType.Methods.Add(submitQuad);

        {
            submitQuad.Body.InitLocals = true;
            var vPx = Loc(submitQuad, f32);
            var vPy = Loc(submitQuad, f32);
            var vM00 = Loc(submitQuad, f32);
            var vM01 = Loc(submitQuad, f32);
            var vM10 = Loc(submitQuad, f32);
            var vM11 = Loc(submitQuad, f32);
            var vHalf = Loc(submitQuad, f32);
            var vQz = Loc(submitQuad, f32);
            var vQw = Loc(submitQuad, f32);
            var vZ2 = Loc(submitQuad, f32);
            var vZz = Loc(submitQuad, f32);
            var vWz = Loc(submitQuad, f32);
            var vC = Loc(submitQuad, f32Arr);
            var vMat = Loc(submitQuad, matRef);
            var vCp = Loc(submitQuad, i32);
            var vVp = Loc(submitQuad, i32);

            ILProcessor il = submitQuad.Body.GetILProcessor();

            // 1. Align(align, w, h, hscale, vscale, ref x, ref y)
            Instruction afterAlign = il.Create(OpCodes.Nop);
            Instruction checkRight = il.Create(OpCodes.Nop);
            Instruction checkV = il.Create(OpCodes.Nop);
            Instruction checkBottom = il.Create(OpCodes.Nop);

            il.Emit(OpCodes.Ldarg, pAlign);
            il.Emit(OpCodes.Ldc_I4_M1);
            il.Emit(OpCodes.Beq, afterAlign);

            // if ((align & 16) != 0) x -= w * 0.5 * hscale;
            il.Emit(OpCodes.Ldarg, pAlign);
            il.Emit(OpCodes.Ldc_I4, 16);
            il.Emit(OpCodes.And);
            il.Emit(OpCodes.Brfalse, checkRight);
            il.Emit(OpCodes.Ldarg, pX);
            il.Emit(OpCodes.Ldarg, pW);
            il.Emit(OpCodes.Ldc_R8, 0.5);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Ldarg, pHs);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Sub);
            il.Emit(OpCodes.Starg, pX);
            il.Emit(OpCodes.Br, checkV);

            // else if ((align & 2) != 0) x -= w * hscale;
            il.Append(checkRight);
            il.Emit(OpCodes.Ldarg, pAlign);
            il.Emit(OpCodes.Ldc_I4_2);
            il.Emit(OpCodes.And);
            il.Emit(OpCodes.Brfalse, checkV);
            il.Emit(OpCodes.Ldarg, pX);
            il.Emit(OpCodes.Ldarg, pW);
            il.Emit(OpCodes.Ldarg, pHs);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Sub);
            il.Emit(OpCodes.Starg, pX);

            // if ((align & 32) != 0) y -= h * 0.5 * vscale;
            il.Append(checkV);
            il.Emit(OpCodes.Ldarg, pAlign);
            il.Emit(OpCodes.Ldc_I4, 32);
            il.Emit(OpCodes.And);
            il.Emit(OpCodes.Brfalse, checkBottom);
            il.Emit(OpCodes.Ldarg, pY);
            il.Emit(OpCodes.Ldarg, pH);
            il.Emit(OpCodes.Ldc_R8, 0.5);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Ldarg, pVs);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Sub);
            il.Emit(OpCodes.Starg, pY);
            il.Emit(OpCodes.Br, afterAlign);

            // else if ((align & 4) != 0) y -= h * vscale;
            il.Append(checkBottom);
            il.Emit(OpCodes.Ldarg, pAlign);
            il.Emit(OpCodes.Ldc_I4_4);
            il.Emit(OpCodes.And);
            il.Emit(OpCodes.Brfalse, afterAlign);
            il.Emit(OpCodes.Ldarg, pY);
            il.Emit(OpCodes.Ldarg, pH);
            il.Emit(OpCodes.Ldarg, pVs);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Sub);
            il.Emit(OpCodes.Starg, pY);

            il.Append(afterAlign);

            // 2. Position -> (vPx, vPy):
            //    px = (float)(x - (target.width_half - source.mesh_half_width * hscale))
            //    py = (float)(source.mesh_half_height * vscale + target.height_half - h * vscale - y)
            il.Emit(OpCodes.Ldarg, pX);
            il.Emit(OpCodes.Ldarg, pTarget);
            il.Emit(OpCodes.Ldfld, fWidthHalf);
            il.Emit(OpCodes.Ldarg, pSource);
            il.Emit(OpCodes.Ldfld, fMeshHalfW);
            il.Emit(OpCodes.Ldarg, pHs);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Sub);
            il.Emit(OpCodes.Sub);
            il.Emit(OpCodes.Conv_R4);
            il.Emit(OpCodes.Stloc, vPx);

            il.Emit(OpCodes.Ldarg, pSource);
            il.Emit(OpCodes.Ldfld, fMeshHalfH);
            il.Emit(OpCodes.Ldarg, pVs);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Ldarg, pTarget);
            il.Emit(OpCodes.Ldfld, fHeightHalf);
            il.Emit(OpCodes.Add);
            il.Emit(OpCodes.Ldarg, pH);
            il.Emit(OpCodes.Ldarg, pVs);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Sub);
            il.Emit(OpCodes.Ldarg, pY);
            il.Emit(OpCodes.Sub);
            il.Emit(OpCodes.Conv_R4);
            il.Emit(OpCodes.Stloc, vPy);

            // 3. Place (rotation, hscale, vscale) -> m00, m01, m10, m11
            il.Emit(OpCodes.Ldarg, pHs);
            il.Emit(OpCodes.Conv_R4);
            il.Emit(OpCodes.Stloc, vM00);
            il.Emit(OpCodes.Ldc_R4, 0f);
            il.Emit(OpCodes.Stloc, vM01);
            il.Emit(OpCodes.Ldc_R4, 0f);
            il.Emit(OpCodes.Stloc, vM10);
            il.Emit(OpCodes.Ldarg, pVs);
            il.Emit(OpCodes.Conv_R4);
            il.Emit(OpCodes.Stloc, vM11);

            Instruction afterRot = il.Create(OpCodes.Nop);
            il.Emit(OpCodes.Ldarg, pRot);
            il.Emit(OpCodes.Ldc_R8, 0.0);
            il.Emit(OpCodes.Beq, afterRot);

            // float angle = (float)(0.0 - (180.0 / Math.PI) * rotation);
            // float half = angle * (float)(Math.PI / 180.0) * 0.5f;
            il.Emit(OpCodes.Ldc_R8, 0.0);
            il.Emit(OpCodes.Ldc_R8, 180.0 / Math.PI);
            il.Emit(OpCodes.Ldarg, pRot);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Sub);
            il.Emit(OpCodes.Conv_R4);
            il.Emit(OpCodes.Ldc_R4, (float)(Math.PI / 180.0));
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Ldc_R4, 0.5f);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Stloc, vHalf);

            il.Emit(OpCodes.Ldloc, vHalf);
            il.Emit(OpCodes.Conv_R8);
            il.Emit(OpCodes.Call, mathSin);
            il.Emit(OpCodes.Conv_R4);
            il.Emit(OpCodes.Stloc, vQz);

            il.Emit(OpCodes.Ldloc, vHalf);
            il.Emit(OpCodes.Conv_R8);
            il.Emit(OpCodes.Call, mathCos);
            il.Emit(OpCodes.Conv_R4);
            il.Emit(OpCodes.Stloc, vQw);

            // z2 = qz * 2f; zz = qz * z2; wz = qw * z2;
            il.Emit(OpCodes.Ldloc, vQz);
            il.Emit(OpCodes.Ldc_R4, 2f);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Stloc, vZ2);

            il.Emit(OpCodes.Ldloc, vQz);
            il.Emit(OpCodes.Ldloc, vZ2);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Stloc, vZz);

            il.Emit(OpCodes.Ldloc, vQw);
            il.Emit(OpCodes.Ldloc, vZ2);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Stloc, vWz);

            // m00 = (1f - zz) * sx; m10 = wz * sx; m01 = -wz * sy; m11 = (1f - zz) * sy;
            il.Emit(OpCodes.Ldc_R4, 1f);
            il.Emit(OpCodes.Ldloc, vZz);
            il.Emit(OpCodes.Sub);
            il.Emit(OpCodes.Ldarg, pHs);
            il.Emit(OpCodes.Conv_R4);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Stloc, vM00);

            il.Emit(OpCodes.Ldloc, vWz);
            il.Emit(OpCodes.Ldarg, pHs);
            il.Emit(OpCodes.Conv_R4);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Stloc, vM10);

            il.Emit(OpCodes.Ldloc, vWz);
            il.Emit(OpCodes.Neg);
            il.Emit(OpCodes.Ldarg, pVs);
            il.Emit(OpCodes.Conv_R4);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Stloc, vM01);

            il.Emit(OpCodes.Ldc_R4, 1f);
            il.Emit(OpCodes.Ldloc, vZz);
            il.Emit(OpCodes.Sub);
            il.Emit(OpCodes.Ldarg, pVs);
            il.Emit(OpCodes.Conv_R4);
            il.Emit(OpCodes.Mul);
            il.Emit(OpCodes.Stloc, vM11);

            il.Append(afterRot);

            // 4. Lazy init coords = new float[27]
            Instruction haveCoords = il.Create(OpCodes.Nop);
            il.Emit(OpCodes.Ldsfld, fCoords);
            il.Emit(OpCodes.Stloc, vC);
            il.Emit(OpCodes.Ldloc, vC);
            il.Emit(OpCodes.Brtrue, haveCoords);
            il.Emit(OpCodes.Ldc_I4, 27);
            il.Emit(OpCodes.Newarr, f32);
            il.Emit(OpCodes.Dup);
            il.Emit(OpCodes.Stsfld, fCoords);
            il.Emit(OpCodes.Stloc, vC);
            il.Append(haveCoords);

            // Store transformed 4 corners into c[0..7]: 0=(x0,y0), 1=(x0,y1), 2=(x2,y0), 3=(x2,y1)
            EmitCorner(il, vC, 0, pX0, pY0, vM00, vM01, vM10, vM11, vPx, vPy);
            EmitCorner(il, vC, 2, pX0, pY1, vM00, vM01, vM10, vM11, vPx, vPy);
            EmitCorner(il, vC, 4, pX2, pY0, vM00, vM01, vM10, vM11, vPx, vPy);
            EmitCorner(il, vC, 6, pX2, pY1, vM00, vM01, vM10, vM11, vPx, vPy);

            // c[8] = target.screen ? (float)BitmapData.zorder : 0f
            Instruction zZero = il.Create(OpCodes.Ldc_R4, 0f);
            Instruction zStore = il.Create(OpCodes.Stelem_R4);
            il.Emit(OpCodes.Ldloc, vC);
            il.Emit(OpCodes.Ldc_I4_8);
            il.Emit(OpCodes.Ldarg, pTarget);
            il.Emit(OpCodes.Ldfld, fScreen);
            il.Emit(OpCodes.Brfalse, zZero);
            il.Emit(OpCodes.Ldsfld, fZorder);
            il.Emit(OpCodes.Conv_R4);
            il.Emit(OpCodes.Br, zStore);
            il.Append(zZero);
            il.Append(zStore);

            // Store 4 UVs into c[9..16]: (u0,v0), (u0,v1), (u2,v0), (u2,v1)
            EmitSetF(il, vC, 9, pU0); EmitSetF(il, vC, 10, pV0);
            EmitSetF(il, vC, 11, pU0); EmitSetF(il, vC, 12, pV1);
            EmitSetF(il, vC, 13, pU2); EmitSetF(il, vC, 14, pV0);
            EmitSetF(il, vC, 15, pU2); EmitSetF(il, vC, 16, pV1);

            // 5. Material + optional ColorTransform properties into c[17..24]
            Instruction noCt = il.Create(OpCodes.Nop);
            Instruction afterCt = il.Create(OpCodes.Nop);
            il.Emit(OpCodes.Ldarg, pCt);
            il.Emit(OpCodes.Brfalse, noCt);

            EmitSetCtField(il, vC, 17, pCt, fColmul, colR);
            EmitSetCtField(il, vC, 18, pCt, fColmul, colG);
            EmitSetCtField(il, vC, 19, pCt, fColmul, colB);
            EmitSetCtField(il, vC, 20, pCt, fColmul, colA);
            EmitSetCtField(il, vC, 21, pCt, fColoff, vecX);
            EmitSetCtField(il, vC, 22, pCt, fColoff, vecY);
            EmitSetCtField(il, vC, 23, pCt, fColoff, vecZ);
            EmitSetCtField(il, vC, 24, pCt, fColoff, vecW);
            il.Emit(OpCodes.Ldsfld, fCtMat);
            il.Emit(OpCodes.Stloc, vMat);
            il.Emit(OpCodes.Ldsfld, fStrColor);
            il.Emit(OpCodes.Stloc, vCp);
            il.Emit(OpCodes.Ldsfld, fStrColoff);
            il.Emit(OpCodes.Stloc, vVp);
            il.Emit(OpCodes.Br, afterCt);

            il.Append(noCt);
            il.Emit(OpCodes.Ldsfld, fMainMat);
            il.Emit(OpCodes.Stloc, vMat);
            il.Emit(OpCodes.Ldc_I4_M1);
            il.Emit(OpCodes.Stloc, vCp);
            il.Emit(OpCodes.Ldc_I4_M1);
            il.Emit(OpCodes.Stloc, vVp);
            il.Append(afterCt);

            // 6. Push (screen) or DrawNow (!screen)
            Instruction offscreen = il.Create(OpCodes.Nop);
            Instruction finish = il.Create(OpCodes.Nop);
            il.Emit(OpCodes.Ldarg, pTarget);
            il.Emit(OpCodes.Ldfld, fScreen);
            il.Emit(OpCodes.Brfalse, offscreen);

            il.Emit(OpCodes.Ldarg, pTex);
            il.Emit(OpCodes.Ldloc, vMat);
            il.Emit(OpCodes.Ldloc, vC);
            il.Emit(OpCodes.Ldloc, vCp);
            il.Emit(OpCodes.Ldloc, vVp);
            il.Emit(OpCodes.Call, qbPush);
            il.Emit(OpCodes.Ldsfld, fZorder);
            il.Emit(OpCodes.Ldc_R8, 0.25);
            il.Emit(OpCodes.Sub);
            il.Emit(OpCodes.Stsfld, fZorder);
            il.Emit(OpCodes.Br, finish);

            il.Append(offscreen);
            il.Emit(OpCodes.Ldloc, vC);
            il.Emit(OpCodes.Ldc_I4, 25);
            il.Emit(OpCodes.Ldarg, pTarget);
            il.Emit(OpCodes.Ldfld, fWidthHalf);
            il.Emit(OpCodes.Conv_R4);
            il.Emit(OpCodes.Stelem_R4);

            il.Emit(OpCodes.Ldloc, vC);
            il.Emit(OpCodes.Ldc_I4, 26);
            il.Emit(OpCodes.Ldarg, pTarget);
            il.Emit(OpCodes.Ldfld, fHeightHalf);
            il.Emit(OpCodes.Conv_R4);
            il.Emit(OpCodes.Stelem_R4);

            il.Emit(OpCodes.Ldarg, pTarget);
            il.Emit(OpCodes.Ldfld, fRentex);
            il.Emit(OpCodes.Ldarg, pTex);
            il.Emit(OpCodes.Ldloc, vMat);
            il.Emit(OpCodes.Ldloc, vC);
            il.Emit(OpCodes.Ldloc, vCp);
            il.Emit(OpCodes.Ldloc, vVp);
            il.Emit(OpCodes.Call, qbDrawNow);

            il.Append(finish);
            il.Emit(OpCodes.Ldsfld, fMatUnknown);
            il.Emit(OpCodes.Stsfld, fMatUsed);
            il.Emit(OpCodes.Ldsfld, fTexUnknown);
            il.Emit(OpCodes.Stsfld, fTexUsed);
            il.Emit(OpCodes.Ret);
        }

        // ---- Radical.SpriteBatch.Draw ----
        var sbDraw = new MethodDefinition("Draw",
            MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.HideBySig, voidT);
        ParameterDefinition dTarget = Param(sbDraw, "target", bmp);
        ParameterDefinition dSource = Param(sbDraw, "source", bmp);
        ParameterDefinition dX = Param(sbDraw, "x", f64);
        ParameterDefinition dY = Param(sbDraw, "y", f64);
        ParameterDefinition dFrame = Param(sbDraw, "frame", i32);
        ParameterDefinition dHframes = Param(sbDraw, "hframes", i32);
        ParameterDefinition dVframes = Param(sbDraw, "vframes", i32);
        ParameterDefinition dAlign = Param(sbDraw, "align", i32);
        ParameterDefinition dCt = Param(sbDraw, "ct", ct);
        ParameterDefinition dHflip = Param(sbDraw, "hflip", boolT);
        ParameterDefinition dVflip = Param(sbDraw, "vflip", boolT);
        ParameterDefinition dWidth = Param(sbDraw, "width", i32);
        ParameterDefinition dHeight = Param(sbDraw, "height", i32);
        ParameterDefinition dRot = Param(sbDraw, "rotation", f64);
        ParameterDefinition dHs = Param(sbDraw, "hscale", f64);
        ParameterDefinition dVs = Param(sbDraw, "vscale", f64);
        sbType.Methods.Add(sbDraw);

        {
            sbDraw.Body.InitLocals = true;
            var vTex = Loc(sbDraw, texRef);
            var vFw = Loc(sbDraw, i32);
            var vFh = Loc(sbDraw, i32);
            var vOx = Loc(sbDraw, i32);
            var vOy = Loc(sbDraw, i32);
            var vSfw = Loc(sbDraw, i32);
            var vSfh = Loc(sbDraw, i32);
            var vUx = Loc(sbDraw, f64);
            var vUy = Loc(sbDraw, f64);
            var vUw = Loc(sbDraw, f64);
            var vUh = Loc(sbDraw, f64);
            var vCx = Loc(sbDraw, f64);
            var vCy = Loc(sbDraw, f64);
            var vLeft = Loc(sbDraw, f64);
            var vRight = Loc(sbDraw, f64);
            var vTop = Loc(sbDraw, f64);
            var vBottom = Loc(sbDraw, f64);
            var vX0 = Loc(sbDraw, f32);
            var vX2 = Loc(sbDraw, f32);
            var vY0 = Loc(sbDraw, f32);
            var vY1 = Loc(sbDraw, f32);
            var vU0 = Loc(sbDraw, f32);
            var vU2 = Loc(sbDraw, f32);
            var vV0 = Loc(sbDraw, f32);
            var vV1 = Loc(sbDraw, f32);
            var vPage = Loc(sbDraw, i32);
            var vW = Loc(sbDraw, f64);
            var vH = Loc(sbDraw, f64);

            ILProcessor il = sbDraw.Body.GetILProcessor();
            Instruction done = il.Create(OpCodes.Ret);
            Instruction hasRentex = il.Create(OpCodes.Nop);
            Instruction haveFrame = il.Create(OpCodes.Nop);

            // if (source == null) return;
            il.Emit(OpCodes.Ldarg, dSource);
            il.Emit(OpCodes.Brfalse, done);

            // if (source.rentex != null) goto hasRentex;
            il.Emit(OpCodes.Ldarg, dSource);
            il.Emit(OpCodes.Ldfld, fRentex);
            il.Emit(OpCodes.Brtrue, hasRentex);

            // Atlas branch: check texpack_tex, frame bounds, BitmapData.texpack
            il.Emit(OpCodes.Ldarg, dSource);
            il.Emit(OpCodes.Ldfld, fTexpackTex);
            il.Emit(OpCodes.Brfalse, done);
            il.Emit(OpCodes.Ldarg, dFrame);
            il.Emit(OpCodes.Ldc_I4_0);
            il.Emit(OpCodes.Blt, done);
            il.Emit(OpCodes.Ldarg, dFrame);
            il.Emit(OpCodes.Ldarg, dSource);
            il.Emit(OpCodes.Ldfld, fTexpackTex);
            il.Emit(OpCodes.Ldlen);
            il.Emit(OpCodes.Conv_I4);
            il.Emit(OpCodes.Bge, done);

            il.Emit(OpCodes.Ldarg, dSource);
            il.Emit(OpCodes.Ldfld, fTexpackTex);
            il.Emit(OpCodes.Ldarg, dFrame);
            il.Emit(OpCodes.Ldelem_I4);
            il.Emit(OpCodes.Stloc, vPage);

            il.Emit(OpCodes.Ldsfld, fTexpack);
            il.Emit(OpCodes.Brfalse, done);
            il.Emit(OpCodes.Ldloc, vPage);
            il.Emit(OpCodes.Ldc_I4_0);
            il.Emit(OpCodes.Blt, done);
            il.Emit(OpCodes.Ldloc, vPage);
            il.Emit(OpCodes.Ldsfld, fTexpack);
            il.Emit(OpCodes.Ldlen);
            il.Emit(OpCodes.Conv_I4);
            il.Emit(OpCodes.Bge, done);

            il.Emit(OpCodes.Ldsfld, fTexpack);
            il.Emit(OpCodes.Ldloc, vPage);
            il.Emit(OpCodes.Ldelem_Ref);
            il.Emit(OpCodes.Stloc, vTex);
            il.Emit(OpCodes.Ldloc, vTex);
            il.Emit(OpCodes.Brfalse, done);

            LoadElemI4(il, dSource, fFrw, dFrame, vFw);
            LoadElemI4(il, dSource, fFrh, dFrame, vFh);
            LoadElemI4(il, dSource, fOfx, dFrame, vOx);
            LoadElemI4(il, dSource, fOfy, dFrame, vOy);
            il.Emit(OpCodes.Ldarg, dSource); il.Emit(OpCodes.Ldfld, fSfw); il.Emit(OpCodes.Stloc, vSfw);
            il.Emit(OpCodes.Ldarg, dSource); il.Emit(OpCodes.Ldfld, fSfh); il.Emit(OpCodes.Stloc, vSfh);
            LoadElemR8(il, dSource, fUvx, dFrame, vUx);
            LoadElemR8(il, dSource, fUvy, dFrame, vUy);
            LoadElemR8(il, dSource, fUvw, dFrame, vUw);
            LoadElemR8(il, dSource, fUvh, dFrame, vUh);
            il.Emit(OpCodes.Br, haveFrame);

            // RenderTexture branch:
            il.Append(hasRentex);
            il.Emit(OpCodes.Ldarg, dFrame);
            il.Emit(OpCodes.Brtrue, done);  // only frame 0
            il.Emit(OpCodes.Ldarg, dSource); il.Emit(OpCodes.Ldfld, fRentex); il.Emit(OpCodes.Stloc, vTex);
            il.Emit(OpCodes.Ldarg, dSource); il.Emit(OpCodes.Ldfld, fWidth); il.Emit(OpCodes.Dup); il.Emit(OpCodes.Stloc, vFw); il.Emit(OpCodes.Stloc, vSfw);
            il.Emit(OpCodes.Ldarg, dSource); il.Emit(OpCodes.Ldfld, fHeight); il.Emit(OpCodes.Dup); il.Emit(OpCodes.Stloc, vFh); il.Emit(OpCodes.Stloc, vSfh);
            il.Emit(OpCodes.Ldc_I4_0); il.Emit(OpCodes.Stloc, vOx);
            il.Emit(OpCodes.Ldc_I4_0); il.Emit(OpCodes.Stloc, vOy);
            il.Emit(OpCodes.Ldc_R8, 0.0); il.Emit(OpCodes.Stloc, vUx);
            il.Emit(OpCodes.Ldc_R8, 0.0); il.Emit(OpCodes.Stloc, vUy);
            il.Emit(OpCodes.Ldloc, vFw); il.Emit(OpCodes.Conv_R8);
            il.Emit(OpCodes.Ldloc, vTex); il.Emit(OpCodes.Callvirt, texGetW); il.Emit(OpCodes.Conv_R8);
            il.Emit(OpCodes.Div); il.Emit(OpCodes.Stloc, vUw);
            il.Emit(OpCodes.Ldloc, vFh); il.Emit(OpCodes.Conv_R8);
            il.Emit(OpCodes.Ldloc, vTex); il.Emit(OpCodes.Callvirt, texGetH); il.Emit(OpCodes.Conv_R8);
            il.Emit(OpCodes.Div); il.Emit(OpCodes.Stloc, vUh);

            // FrameQuad:
            il.Append(haveFrame);
            il.Emit(OpCodes.Ldloc, vSfw); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Ldc_R8, 0.5); il.Emit(OpCodes.Mul); il.Emit(OpCodes.Stloc, vCx);
            il.Emit(OpCodes.Ldloc, vSfh); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Ldc_R8, 0.5); il.Emit(OpCodes.Mul); il.Emit(OpCodes.Stloc, vCy);
            il.Emit(OpCodes.Ldloc, vOx); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Ldloc, vCx); il.Emit(OpCodes.Sub); il.Emit(OpCodes.Stloc, vLeft);
            il.Emit(OpCodes.Ldloc, vFw); il.Emit(OpCodes.Ldloc, vOx); il.Emit(OpCodes.Add); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Ldloc, vCx); il.Emit(OpCodes.Sub); il.Emit(OpCodes.Stloc, vRight);
            il.Emit(OpCodes.Ldloc, vCy); il.Emit(OpCodes.Ldloc, vOy); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Sub); il.Emit(OpCodes.Stloc, vTop);
            il.Emit(OpCodes.Ldloc, vFh); il.Emit(OpCodes.Ldloc, vOy); il.Emit(OpCodes.Add); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Ldloc, vCy); il.Emit(OpCodes.Sub); il.Emit(OpCodes.Neg); il.Emit(OpCodes.Stloc, vBottom);

            // Horizontal flip: x0, x2, u0, u2
            Instruction hNo = il.Create(OpCodes.Nop), hDone = il.Create(OpCodes.Nop);
            il.Emit(OpCodes.Ldarg, dHflip);
            il.Emit(OpCodes.Brfalse, hNo);
            il.Emit(OpCodes.Ldloc, vLeft); il.Emit(OpCodes.Neg); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vX0);
            il.Emit(OpCodes.Ldloc, vRight); il.Emit(OpCodes.Neg); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vX2);
            il.Emit(OpCodes.Ldloc, vUx); il.Emit(OpCodes.Ldc_R8, 1.0); il.Emit(OpCodes.Sub); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vU0);
            il.Emit(OpCodes.Ldloc, vUw); il.Emit(OpCodes.Ldloc, vUx); il.Emit(OpCodes.Add); il.Emit(OpCodes.Ldc_R8, 1.0); il.Emit(OpCodes.Sub); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vU2);
            il.Emit(OpCodes.Br, hDone);
            il.Append(hNo);
            il.Emit(OpCodes.Ldloc, vRight); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vX0);
            il.Emit(OpCodes.Ldloc, vLeft); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vX2);
            il.Emit(OpCodes.Ldloc, vUw); il.Emit(OpCodes.Ldloc, vUx); il.Emit(OpCodes.Add); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vU0);
            il.Emit(OpCodes.Ldloc, vUx); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vU2);
            il.Append(hDone);

            // Vertical flip: y0, y1, v0, v1
            Instruction vNo = il.Create(OpCodes.Nop), vDone = il.Create(OpCodes.Nop);
            il.Emit(OpCodes.Ldarg, dVflip);
            il.Emit(OpCodes.Brfalse, vNo);
            il.Emit(OpCodes.Ldloc, vBottom); il.Emit(OpCodes.Neg); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vY0);
            il.Emit(OpCodes.Ldloc, vTop); il.Emit(OpCodes.Neg); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vY1);
            il.Emit(OpCodes.Ldloc, vUy); il.Emit(OpCodes.Ldc_R8, 1.0); il.Emit(OpCodes.Sub); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vV0);
            il.Emit(OpCodes.Ldloc, vUh); il.Emit(OpCodes.Ldloc, vUy); il.Emit(OpCodes.Add); il.Emit(OpCodes.Ldc_R8, 1.0); il.Emit(OpCodes.Sub); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vV1);
            il.Emit(OpCodes.Br, vDone);
            il.Append(vNo);
            il.Emit(OpCodes.Ldloc, vTop); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vY0);
            il.Emit(OpCodes.Ldloc, vBottom); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vY1);
            il.Emit(OpCodes.Ldloc, vUh); il.Emit(OpCodes.Ldloc, vUy); il.Emit(OpCodes.Add); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vV0);
            il.Emit(OpCodes.Ldloc, vUy); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vV1);
            il.Append(vDone);

            // w = width != -1 ? (double)width : (double)(source.width / hframes)
            Instruction wDefault = il.Create(OpCodes.Nop), wDone = il.Create(OpCodes.Nop);
            il.Emit(OpCodes.Ldarg, dWidth);
            il.Emit(OpCodes.Ldc_I4_M1);
            il.Emit(OpCodes.Beq, wDefault);
            il.Emit(OpCodes.Ldarg, dWidth);
            il.Emit(OpCodes.Conv_R8);
            il.Emit(OpCodes.Stloc, vW);
            il.Emit(OpCodes.Br, wDone);
            il.Append(wDefault);
            il.Emit(OpCodes.Ldarg, dSource); il.Emit(OpCodes.Ldfld, fWidth);
            il.Emit(OpCodes.Ldarg, dHframes); il.Emit(OpCodes.Div); il.Emit(OpCodes.Conv_R8);
            il.Emit(OpCodes.Stloc, vW);
            il.Append(wDone);

            // h = height != -1 ? (double)height : (double)(source.height / vframes)
            Instruction hDefault = il.Create(OpCodes.Nop), hDone2 = il.Create(OpCodes.Nop);
            il.Emit(OpCodes.Ldarg, dHeight);
            il.Emit(OpCodes.Ldc_I4_M1);
            il.Emit(OpCodes.Beq, hDefault);
            il.Emit(OpCodes.Ldarg, dHeight);
            il.Emit(OpCodes.Conv_R8);
            il.Emit(OpCodes.Stloc, vH);
            il.Emit(OpCodes.Br, hDone2);
            il.Append(hDefault);
            il.Emit(OpCodes.Ldarg, dSource); il.Emit(OpCodes.Ldfld, fHeight);
            il.Emit(OpCodes.Ldarg, dVframes); il.Emit(OpCodes.Div); il.Emit(OpCodes.Conv_R8);
            il.Emit(OpCodes.Stloc, vH);
            il.Append(hDone2);

            // SubmitQuad(...)
            il.Emit(OpCodes.Ldarg, dTarget);
            il.Emit(OpCodes.Ldarg, dSource);
            il.Emit(OpCodes.Ldloc, vTex);
            il.Emit(OpCodes.Ldarg, dCt);
            il.Emit(OpCodes.Ldarg, dX);
            il.Emit(OpCodes.Ldarg, dY);
            il.Emit(OpCodes.Ldloc, vW);
            il.Emit(OpCodes.Ldloc, vH);
            il.Emit(OpCodes.Ldarg, dAlign);
            il.Emit(OpCodes.Ldarg, dRot);
            il.Emit(OpCodes.Ldarg, dHs);
            il.Emit(OpCodes.Ldarg, dVs);
            il.Emit(OpCodes.Ldloc, vX0);
            il.Emit(OpCodes.Ldloc, vX2);
            il.Emit(OpCodes.Ldloc, vY0);
            il.Emit(OpCodes.Ldloc, vY1);
            il.Emit(OpCodes.Ldloc, vU0);
            il.Emit(OpCodes.Ldloc, vU2);
            il.Emit(OpCodes.Ldloc, vV0);
            il.Emit(OpCodes.Ldloc, vV1);
            il.Emit(OpCodes.Call, submitQuad);
            il.Append(done);
        }

        // ---- Radical.SpriteBatch.DrawClipped ----
        var sbClipped = new MethodDefinition("DrawClipped",
            MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.HideBySig, voidT);
        ParameterDefinition cTarget = Param(sbClipped, "target", bmp);
        ParameterDefinition cSource = Param(sbClipped, "source", bmp);
        ParameterDefinition cX = Param(sbClipped, "x", f64);
        ParameterDefinition cY = Param(sbClipped, "y", f64);
        ParameterDefinition cFrame = Param(sbClipped, "frame", i32);
        ParameterDefinition cHframes = Param(sbClipped, "hframes", i32);
        ParameterDefinition cVframes = Param(sbClipped, "vframes", i32);
        ParameterDefinition cAlign = Param(sbClipped, "align", i32);
        ParameterDefinition cCt = Param(sbClipped, "ct", ct);
        ParameterDefinition cFwArg = Param(sbClipped, "frameWidth", f64);
        sbType.Methods.Add(sbClipped);

        {
            sbClipped.Body.InitLocals = true;
            var vTex = Loc(sbClipped, texRef);
            var vPage = Loc(sbClipped, i32);
            var vFw = Loc(sbClipped, i32);
            var vFh = Loc(sbClipped, i32);
            var vOx = Loc(sbClipped, i32);
            var vOy = Loc(sbClipped, i32);
            var vCx = Loc(sbClipped, f64);
            var vCy = Loc(sbClipped, f64);
            var vUx = Loc(sbClipped, f64);
            var vUy = Loc(sbClipped, f64);
            var vUw = Loc(sbClipped, f64);
            var vUh = Loc(sbClipped, f64);
            var vX0 = Loc(sbClipped, f32);
            var vX2 = Loc(sbClipped, f32);
            var vY0 = Loc(sbClipped, f32);
            var vY1 = Loc(sbClipped, f32);
            var vU0 = Loc(sbClipped, f32);
            var vU2 = Loc(sbClipped, f32);
            var vV0 = Loc(sbClipped, f32);
            var vV1 = Loc(sbClipped, f32);
            var vW = Loc(sbClipped, f64);
            var vKept = Loc(sbClipped, f64);

            ILProcessor il = sbClipped.Body.GetILProcessor();
            Instruction done = il.Create(OpCodes.Ret);

            il.Emit(OpCodes.Ldarg, cSource); il.Emit(OpCodes.Brfalse, done);
            il.Emit(OpCodes.Ldarg, cSource); il.Emit(OpCodes.Ldfld, fOfx); il.Emit(OpCodes.Brfalse, done);
            il.Emit(OpCodes.Ldarg, cSource); il.Emit(OpCodes.Ldfld, fTexpackTex); il.Emit(OpCodes.Brfalse, done);
            il.Emit(OpCodes.Ldarg, cFrame); il.Emit(OpCodes.Ldc_I4_0); il.Emit(OpCodes.Blt, done);
            il.Emit(OpCodes.Ldarg, cFrame); il.Emit(OpCodes.Ldarg, cSource); il.Emit(OpCodes.Ldfld, fTexpackTex); il.Emit(OpCodes.Ldlen); il.Emit(OpCodes.Conv_I4); il.Emit(OpCodes.Bge, done);

            il.Emit(OpCodes.Ldarg, cSource); il.Emit(OpCodes.Ldfld, fTexpackTex); il.Emit(OpCodes.Ldarg, cFrame); il.Emit(OpCodes.Ldelem_I4); il.Emit(OpCodes.Stloc, vPage);
            il.Emit(OpCodes.Ldsfld, fTexpack); il.Emit(OpCodes.Brfalse, done);
            il.Emit(OpCodes.Ldloc, vPage); il.Emit(OpCodes.Ldc_I4_0); il.Emit(OpCodes.Blt, done);
            il.Emit(OpCodes.Ldloc, vPage); il.Emit(OpCodes.Ldsfld, fTexpack); il.Emit(OpCodes.Ldlen); il.Emit(OpCodes.Conv_I4); il.Emit(OpCodes.Bge, done);
            il.Emit(OpCodes.Ldsfld, fTexpack); il.Emit(OpCodes.Ldloc, vPage); il.Emit(OpCodes.Ldelem_Ref); il.Emit(OpCodes.Stloc, vTex);
            il.Emit(OpCodes.Ldloc, vTex); il.Emit(OpCodes.Brfalse, done);

            LoadElemI4(il, cSource, fFrw, cFrame, vFw);
            LoadElemI4(il, cSource, fFrh, cFrame, vFh);
            LoadElemI4(il, cSource, fOfx, cFrame, vOx);
            LoadElemI4(il, cSource, fOfy, cFrame, vOy);

            // if (frameWidth <= ox) return;
            il.Emit(OpCodes.Ldarg, cFwArg);
            il.Emit(OpCodes.Ldloc, vOx); il.Emit(OpCodes.Conv_R8);
            il.Emit(OpCodes.Ble, done);

            LoadElemR8(il, cSource, fUvx, cFrame, vUx);
            LoadElemR8(il, cSource, fUvy, cFrame, vUy);
            LoadElemR8(il, cSource, fUvw, cFrame, vUw);
            LoadElemR8(il, cSource, fUvh, cFrame, vUh);

            il.Emit(OpCodes.Ldarg, cSource); il.Emit(OpCodes.Ldfld, fSfw); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Ldc_R8, 0.5); il.Emit(OpCodes.Mul); il.Emit(OpCodes.Stloc, vCx);
            il.Emit(OpCodes.Ldarg, cSource); il.Emit(OpCodes.Ldfld, fSfh); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Ldc_R8, 0.5); il.Emit(OpCodes.Mul); il.Emit(OpCodes.Stloc, vCy);

            il.Emit(OpCodes.Ldloc, vCy); il.Emit(OpCodes.Ldloc, vOy); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Sub); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vY0);
            il.Emit(OpCodes.Ldloc, vFh); il.Emit(OpCodes.Ldloc, vOy); il.Emit(OpCodes.Add); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Ldloc, vCy); il.Emit(OpCodes.Sub); il.Emit(OpCodes.Neg); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vY1);
            il.Emit(OpCodes.Ldloc, vOx); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Ldloc, vCx); il.Emit(OpCodes.Sub); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vX2);
            il.Emit(OpCodes.Ldloc, vUx); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vU2);
            il.Emit(OpCodes.Ldloc, vUh); il.Emit(OpCodes.Ldloc, vUy); il.Emit(OpCodes.Add); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vV0);
            il.Emit(OpCodes.Ldloc, vUy); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vV1);

            // if ((double)(fw + ox) <= frameWidth) -> unclipped; else clipped
            Instruction isClipped = il.Create(OpCodes.Nop), clipDone = il.Create(OpCodes.Nop);
            il.Emit(OpCodes.Ldloc, vFw); il.Emit(OpCodes.Ldloc, vOx); il.Emit(OpCodes.Add); il.Emit(OpCodes.Conv_R8);
            il.Emit(OpCodes.Ldarg, cFwArg);
            il.Emit(OpCodes.Bgt, isClipped);

            // Unclipped: x0 = (float)((fw + ox) - cx); u0 = (float)(ux + uw); w = (double)(source.width / hframes);
            il.Emit(OpCodes.Ldloc, vFw); il.Emit(OpCodes.Ldloc, vOx); il.Emit(OpCodes.Add); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Ldloc, vCx); il.Emit(OpCodes.Sub); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vX0);
            il.Emit(OpCodes.Ldloc, vUx); il.Emit(OpCodes.Ldloc, vUw); il.Emit(OpCodes.Add); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vU0);
            il.Emit(OpCodes.Ldarg, cSource); il.Emit(OpCodes.Ldfld, fWidth); il.Emit(OpCodes.Ldarg, cHframes); il.Emit(OpCodes.Div); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Stloc, vW);
            il.Emit(OpCodes.Br, clipDone);

            // Clipped: kept = frameWidth - ox; x0 = (float)(ox + kept - cx); u0 = (float)(uw * (kept / fw) + ux); w = frameWidth;
            il.Append(isClipped);
            il.Emit(OpCodes.Ldarg, cFwArg); il.Emit(OpCodes.Ldloc, vOx); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Sub); il.Emit(OpCodes.Stloc, vKept);
            il.Emit(OpCodes.Ldloc, vOx); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Ldloc, vKept); il.Emit(OpCodes.Add); il.Emit(OpCodes.Ldloc, vCx); il.Emit(OpCodes.Sub); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vX0);
            il.Emit(OpCodes.Ldloc, vUw); il.Emit(OpCodes.Ldloc, vKept); il.Emit(OpCodes.Ldloc, vFw); il.Emit(OpCodes.Conv_R8); il.Emit(OpCodes.Div); il.Emit(OpCodes.Mul); il.Emit(OpCodes.Ldloc, vUx); il.Emit(OpCodes.Add); il.Emit(OpCodes.Conv_R4); il.Emit(OpCodes.Stloc, vU0);
            il.Emit(OpCodes.Ldarg, cFwArg); il.Emit(OpCodes.Stloc, vW);
            il.Append(clipDone);

            il.Emit(OpCodes.Ldarg, cTarget);
            il.Emit(OpCodes.Ldarg, cSource);
            il.Emit(OpCodes.Ldloc, vTex);
            il.Emit(OpCodes.Ldarg, cCt);
            il.Emit(OpCodes.Ldarg, cX);
            il.Emit(OpCodes.Ldarg, cY);
            il.Emit(OpCodes.Ldloc, vW);
            il.Emit(OpCodes.Ldarg, cSource); il.Emit(OpCodes.Ldfld, fHeight); il.Emit(OpCodes.Ldarg, cVframes); il.Emit(OpCodes.Div); il.Emit(OpCodes.Conv_R8);
            il.Emit(OpCodes.Ldarg, cAlign);
            il.Emit(OpCodes.Ldc_R8, 0.0);
            il.Emit(OpCodes.Ldc_R8, 1.0);
            il.Emit(OpCodes.Ldc_R8, 1.0);
            il.Emit(OpCodes.Ldloc, vX0);
            il.Emit(OpCodes.Ldloc, vX2);
            il.Emit(OpCodes.Ldloc, vY0);
            il.Emit(OpCodes.Ldloc, vY1);
            il.Emit(OpCodes.Ldloc, vU0);
            il.Emit(OpCodes.Ldloc, vU2);
            il.Emit(OpCodes.Ldloc, vV0);
            il.Emit(OpCodes.Ldloc, vV1);
            il.Emit(OpCodes.Call, submitQuad);
            il.Append(done);
        }

        // ---- Apply R7: BitmapData.CreateMultiMeshFrames -> return new Mesh[tframes.uvx.Length * 4] ----
        {
            ReplaceBody(makeMeshes, il =>
            {
                il.Emit(OpCodes.Ldarg_0);
                il.Emit(OpCodes.Ldfld, fUvxFrames);
                il.Emit(OpCodes.Ldlen);
                il.Emit(OpCodes.Conv_I4);
                il.Emit(OpCodes.Ldc_I4_4);
                il.Emit(OpCodes.Mul);
                il.Emit(OpCodes.Newarr, ((ArrayType)makeMeshes.ReturnType).ElementType);
                il.Emit(OpCodes.Ret);
            });
            log.Add("SPRITEBATCH R7 " + Repairs.Engine.Name(makeMeshes) + ": returns empty Mesh[uvx.Length * 4]");
        }

        // ---- Apply R8: unityDraw & unityDrawClippedWidth -> Radical.SpriteBatch.{Draw,DrawClipped} ----
        {
            ReplaceBody(draw, il =>
            {
                il.Emit(OpCodes.Ldarg_0);
                for (int a = 0; a <= 11; a++) il.Emit(OpCodes.Ldarg, draw.Parameters[a]);
                // Skip parameters[12] (BlendMode) and parameters[13] (smooth)
                il.Emit(OpCodes.Ldarg, draw.Parameters[14]);
                il.Emit(OpCodes.Ldarg, draw.Parameters[15]);
                il.Emit(OpCodes.Ldarg, draw.Parameters[16]);
                il.Emit(OpCodes.Call, sbDraw);
                il.Emit(OpCodes.Ret);
            });
            ReplaceBody(clipped, il =>
            {
                il.Emit(OpCodes.Ldarg_0);
                for (int a = 0; a < clipped.Parameters.Count; a++) il.Emit(OpCodes.Ldarg, clipped.Parameters[a]);
                il.Emit(OpCodes.Call, sbClipped);
                il.Emit(OpCodes.Ret);
            });
            log.Add("SPRITEBATCH R8 BitmapData.unityDraw & unityDrawClippedWidth: routed to Radical.SpriteBatch");
        }

        // ---- Apply R9: UnityMain.OnRenderObject -> try { Main.draw(); } catch (Exception) { Discard(); throw; } Flush(m_RenderCamera); ----
        {
            Instruction[] draws = renderObj.Body.Instructions.Where(i =>
            {
                var mr = i.Operand as MethodReference;
                return (i.OpCode == OpCodes.Call || i.OpCode == OpCodes.Callvirt) && mr != null && mr.Name == "draw" &&
                       mr.Parameters.Count == 0 && mr.DeclaringType.FullName == MainType;
            }).ToArray();
            if (draws.Length != 1)
            {
                errors.Add("spritebatch: R9: UnityMain.OnRenderObject calls Main.draw() " + draws.Length + " times, not 1");
                return 0;
            }
            Instruction callDraw = draws[0];
            Instruction tryStart = callDraw;
            if (((MethodReference)callDraw.Operand).HasThis)
            {
                tryStart = callDraw.Previous;
                Code c = tryStart == null ? Code.Nop : tryStart.OpCode.Code;
                bool simple = c == Code.Ldloc || c == Code.Ldloc_S || c == Code.Ldloc_0 || c == Code.Ldloc_1 ||
                              c == Code.Ldloc_2 || c == Code.Ldloc_3 || c == Code.Ldsfld;
                if (!simple)
                {
                    errors.Add("spritebatch: R9: Main.draw() receiver is not loaded by one ldloc or ldsfld");
                    return 0;
                }
            }
            if (tryStart != callDraw &&
                renderObj.Body.Instructions.Any(i => i.Operand == callDraw || (i.Operand is Instruction[] && ((Instruction[])i.Operand).Contains(callDraw))))
            {
                errors.Add("spritebatch: R9: a branch targets Main.draw() directly");
                return 0;
            }
            Repairs.Cleanup.LongBranches(renderObj.Body);
            ILProcessor il = renderObj.Body.GetILProcessor();
            Instruction after = il.Create(OpCodes.Ldsfld, fRenderCam);
            Instruction callFlush = il.Create(OpCodes.Call, qbFlush);
            Instruction leaveAfter = il.Create(OpCodes.Leave, after);
            Instruction handler = il.Create(OpCodes.Pop);
            Instruction callDiscard = il.Create(OpCodes.Call, qbDiscard);
            Instruction rethrow = il.Create(OpCodes.Rethrow);
            il.InsertAfter(callDraw, leaveAfter);
            il.InsertAfter(leaveAfter, handler);
            il.InsertAfter(handler, callDiscard);
            il.InsertAfter(callDiscard, rethrow);
            il.InsertAfter(rethrow, after);
            il.InsertAfter(after, callFlush);
            renderObj.Body.ExceptionHandlers.Add(new ExceptionHandler(ExceptionHandlerType.Catch)
            {
                TryStart = tryStart,
                TryEnd = handler,
                HandlerStart = handler,
                HandlerEnd = after,
                CatchType = excRef,
            });
            log.Add("SPRITEBATCH R9 UnityMain.OnRenderObject: try { Main.draw(); } catch { Discard(); throw; } Flush(m_RenderCamera)");
        }

        // ---- Apply R10: Gfx.saturateImage -> return image; ----
        {
            ReplaceBody(saturate, il =>
            {
                il.Emit(OpCodes.Ldarg_0);
                il.Emit(OpCodes.Ret);
            });
            log.Add("SPRITEBATCH R10 " + Repairs.Engine.Name(saturate) + ": returns image unchanged");
        }

        if (sbType.Methods.Any(m => m.IsConstructor && m.IsStatic))
            errors.Add("spritebatch: Radical.SpriteBatch has a static constructor");

        foreach (MethodDefinition m in new[] { makeMeshes, draw, clipped, renderObj, saturate, submitQuad, sbDraw, sbClipped })
        {
            string bad = Repairs.StackCheck.Check(m);
            if (bad != null) errors.Add("spritebatch: " + Repairs.Engine.Name(m) + ": " + bad);
        }
        return 5;
    }

    static MethodDefinition MakeIcall(string name, TypeReference ret, ParameterDefinition[] ps)
    {
        var m = new MethodDefinition(name, MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.HideBySig, ret);
        m.ImplAttributes = MethodImplAttributes.InternalCall | MethodImplAttributes.Managed;
        foreach (ParameterDefinition p in ps) m.Parameters.Add(p);
        return m;
    }

    static ParameterDefinition Param(MethodDefinition m, string name, TypeReference type)
    {
        var p = new ParameterDefinition(name, ParameterAttributes.None, type);
        m.Parameters.Add(p);
        return p;
    }

    static VariableDefinition Loc(MethodDefinition m, TypeReference type)
    {
        var v = new VariableDefinition(type);
        m.Body.Variables.Add(v);
        return v;
    }

    static void EmitCorner(ILProcessor il, VariableDefinition c, int idx, ParameterDefinition x, ParameterDefinition y,
                           VariableDefinition m00, VariableDefinition m01, VariableDefinition m10, VariableDefinition m11,
                           VariableDefinition px, VariableDefinition py)
    {
        // c[idx] = m00 * x + m01 * y + px
        il.Emit(OpCodes.Ldloc, c);
        il.Emit(OpCodes.Ldc_I4, idx);
        il.Emit(OpCodes.Ldloc, m00); il.Emit(OpCodes.Ldarg, x); il.Emit(OpCodes.Mul);
        il.Emit(OpCodes.Ldloc, m01); il.Emit(OpCodes.Ldarg, y); il.Emit(OpCodes.Mul);
        il.Emit(OpCodes.Add);
        il.Emit(OpCodes.Ldloc, px);
        il.Emit(OpCodes.Add);
        il.Emit(OpCodes.Stelem_R4);
        // c[idx + 1] = m10 * x + m11 * y + py
        il.Emit(OpCodes.Ldloc, c);
        il.Emit(OpCodes.Ldc_I4, idx + 1);
        il.Emit(OpCodes.Ldloc, m10); il.Emit(OpCodes.Ldarg, x); il.Emit(OpCodes.Mul);
        il.Emit(OpCodes.Ldloc, m11); il.Emit(OpCodes.Ldarg, y); il.Emit(OpCodes.Mul);
        il.Emit(OpCodes.Add);
        il.Emit(OpCodes.Ldloc, py);
        il.Emit(OpCodes.Add);
        il.Emit(OpCodes.Stelem_R4);
    }

    static void EmitSetF(ILProcessor il, VariableDefinition c, int idx, ParameterDefinition val)
    {
        il.Emit(OpCodes.Ldloc, c);
        il.Emit(OpCodes.Ldc_I4, idx);
        il.Emit(OpCodes.Ldarg, val);
        il.Emit(OpCodes.Stelem_R4);
    }

    static void EmitSetCtField(ILProcessor il, VariableDefinition c, int idx, ParameterDefinition ct,
                               FieldDefinition structField, FieldReference compField)
    {
        il.Emit(OpCodes.Ldloc, c);
        il.Emit(OpCodes.Ldc_I4, idx);
        il.Emit(OpCodes.Ldarg, ct);
        il.Emit(OpCodes.Ldflda, structField);
        il.Emit(OpCodes.Ldfld, compField);
        il.Emit(OpCodes.Stelem_R4);
    }

    static void LoadElemI4(ILProcessor il, ParameterDefinition src, FieldDefinition arrField, ParameterDefinition idx, VariableDefinition dst)
    {
        il.Emit(OpCodes.Ldarg, src);
        il.Emit(OpCodes.Ldfld, arrField);
        il.Emit(OpCodes.Ldarg, idx);
        il.Emit(OpCodes.Ldelem_I4);
        il.Emit(OpCodes.Stloc, dst);
    }

    static void LoadElemR8(ILProcessor il, ParameterDefinition src, FieldDefinition arrField, ParameterDefinition idx, VariableDefinition dst)
    {
        il.Emit(OpCodes.Ldarg, src);
        il.Emit(OpCodes.Ldfld, arrField);
        il.Emit(OpCodes.Ldarg, idx);
        il.Emit(OpCodes.Ldelem_R8);
        il.Emit(OpCodes.Stloc, dst);
    }

    static void ReplaceBody(MethodDefinition m, Action<ILProcessor> build)
    {
        m.Body = new MethodBody(m) { InitLocals = false };
        build(m.Body.GetILProcessor());
    }

    static MethodDefinition FindExact(TypeDefinition type, string name, string[] paramTypes, List<string> errors)
    {
        MethodDefinition[] found = type.Methods.Where(m => m.Name == name && m.HasBody).ToArray();
        if (found.Length != 1)
        {
            errors.Add("spritebatch: " + type.Name + "." + name + ": " + found.Length + " bodies, not 1");
            return null;
        }
        string[] actual = found[0].Parameters.Select(p => p.ParameterType.FullName).ToArray();
        if (!actual.SequenceEqual(paramTypes))
        {
            errors.Add("spritebatch: " + type.Name + "." + name + "(" + string.Join(", ", actual) + ") changed signature");
            return null;
        }
        return found[0];
    }

    static FieldDefinition Field(TypeDefinition type, string name, string fieldType, List<string> errors)
    {
        FieldDefinition f = type.Fields.FirstOrDefault(x => x.Name == name);
        if (f == null || f.FieldType.FullName != fieldType)
            errors.Add("spritebatch: " + type.Name + "." + name + " (" + fieldType + ") missing or changed type");
        return f;
    }

    static int CountCalls(MethodDefinition m, string typeName, string name)
    {
        return m.Body.Instructions.Count(i =>
        {
            var mr = i.Operand as MethodReference;
            return (i.OpCode == OpCodes.Call || i.OpCode == OpCodes.Callvirt || i.OpCode == OpCodes.Newobj) &&
                   mr != null && mr.Name == name && mr.DeclaringType.Name == typeName;
        });
    }

    static bool UsesField(Instruction i, string typeFullName, string name)
    {
        var fr = i.Operand as FieldReference;
        return fr != null && fr.Name == name && fr.DeclaringType.FullName == typeFullName;
    }

    static int CountField(MethodDefinition m, string typeFullName, string name, OpCode op)
    {
        return m.Body.Instructions.Count(i => i.OpCode == op && UsesField(i, typeFullName, name));
    }
}
