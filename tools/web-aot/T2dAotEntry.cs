// In-browser .NET 11 WebAssembly managed AOT pipeline for Terminator 2D: NO FATE:
//   Steam GameAssembly.dll + global-metadata.dat
//   -> Rewind IL2CPP recovery (Assembly-CSharp + transitive non-BCL Unity modules)
//   -> FrametableExtractor (client-side frametable.json from pre-repair Assembly-CSharp.dll)
//   -> Roslyn InControl.dll replacement
//   -> Radical Repairs Engine + 18 T2D rules + 4 T2D Cecil passes + shape passes + Bind + forbid check
//   -> RadicalDn2Cpp (C++17 emission into Emscripten MEMFS)
// Zero proprietary or game-specific binary bytes are embedded here.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices.JavaScript;
using System.Runtime.Versioning;
using System.Text;
using System.Text.RegularExpressions;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Mono.Cecil;
using Dn2Cpp;
using Dn2Cpp.Radical;
using Repairs;
using Rewind.Analysis;
using Rewind.Analysis.Hir;
using Rewind.Analysis.Recover;
using Rewind.Analysis.Runtime;
using Rewind.Binary;
using Rewind.Input;
using Rewind.Metadata;
using Rewind.Model;
using Rewind.Output;
using T2dWebAot;

return;

[SupportedOSPlatform("browser")]
public static partial class T2dAotExports
{
    private static readonly Regex PrivateImplGuidRe = new(
        @"(<PrivateImplementationDetails>\{)[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}(\})",
        RegexOptions.Compiled);

    private static bool IsDn2CppBcl(string stem)
    {
        if (string.Equals(stem, "mscorlib", StringComparison.OrdinalIgnoreCase)
            || string.Equals(stem, "netstandard", StringComparison.OrdinalIgnoreCase)
            || string.Equals(stem, "System", StringComparison.OrdinalIgnoreCase)
            || string.Equals(stem, "Mono.Security", StringComparison.OrdinalIgnoreCase)
            || string.Equals(stem, "WindowsBase", StringComparison.OrdinalIgnoreCase))
            return true;
        return stem.StartsWith("System.", StringComparison.OrdinalIgnoreCase)
            || stem.StartsWith("Microsoft.", StringComparison.OrdinalIgnoreCase);
    }

    private static bool IsRecoverySkipped(string asmName)
    {
        return IsDn2CppBcl(asmName)
            || string.Equals(asmName, "InControl", StringComparison.OrdinalIgnoreCase)
            || string.Equals(asmName, "Steamworks", StringComparison.OrdinalIgnoreCase)
            || string.Equals(asmName, "__Generated", StringComparison.OrdinalIgnoreCase);
    }

    private static bool TryComputeNonBclClosure(string dir, string[] roots, out HashSet<string> seen, out List<string> missing)
    {
        seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var missingSet = new SortedSet<string>(StringComparer.OrdinalIgnoreCase);
        var pending = new Stack<string>(roots);
        while (pending.Count > 0)
        {
            string name = pending.Pop();
            if (seen.Contains(name) || missingSet.Contains(name)) continue;
            if (IsDn2CppBcl(name)) continue;
            string file = Path.Combine(dir, name + ".dll");
            if (name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 || !File.Exists(file))
            {
                missingSet.Add(name);
                continue;
            }
            seen.Add(name);
            using var mod = ModuleDefinition.ReadModule(file, new ReaderParameters { ReadingMode = ReadingMode.Deferred, InMemory = true });
            foreach (var r in mod.AssemblyReferences)
            {
                if (!IsDn2CppBcl(r.Name)) pending.Push(r.Name);
            }
        }
        missing = missingSet.ToList();
        return missing.Count == 0;
    }

    private static MethodInst? SharedBody(Il2CppModel model, ProgramAnalysis program, MethodDef method)
    {
        static bool IsObject(TypeSig t) => t is PrimitiveSig { Element: Rewind.Runtime.Il2CppTypeEnum.Object };
        static bool IsFullyShared(TypeSig t) => t is TypeDefSig { Definition: { Namespace: "Unity.IL2CPP.Metadata" } d }
            && d.Name.StartsWith("__Il2CppFullyShared", StringComparison.Ordinal);
        ulong fullyShared = 0;
        foreach (MethodInst inst in program.InstsOf(method))
        {
            if (inst.Address == 0) continue;
            if (inst.ClassArguments.All(IsObject) && inst.MethodArguments.All(IsObject)) return Open(inst.Address);
            if (fullyShared == 0
                && inst.ClassArguments.Concat(inst.MethodArguments).All(a => IsObject(a) || IsFullyShared(a)))
                fullyShared = inst.Address;
        }
        return fullyShared == 0 ? null : Open(fullyShared);

        MethodInst Open(ulong address) => new MethodInst
        {
            Method = method,
            ClassArguments = method.DeclaringType.GenericParameters.Select(p => (TypeSig)model.Sigs.GenericParam(p)).ToArray(),
            MethodArguments = method.GenericParameters.Select(p => (TypeSig)model.Sigs.GenericParam(p)).ToArray(),
            Address = address,
        };
    }

    private static int RunRewind(string binaryPath, string metadataPath, string signaturesPath, string rewindOutDir)
    {
        var sw = Stopwatch.StartNew();
        byte[] binBytes = File.ReadAllBytes(binaryPath);
        byte[] metaBytes = File.ReadAllBytes(metadataPath);
        NativeImage image = NativeImage.Load(binBytes, Path.GetFileName(binaryPath));
        UnityVersion.TryParse("6000.0.60f1", out UnityVersion unity);
        Il2CppModel model = Il2CppModel.Load(image, metaBytes, unity, null);
        Console.WriteLine($"[1/5] Rewind loaded {model.Assemblies.Length} assemblies, {model.Methods.Length} methods ({sw.Elapsed.TotalSeconds:F2}s)");

        var found = HelperDiscovery.Discover(model, new[] { signaturesPath }, Console.WriteLine);
        Console.WriteLine($"[1/5] Rewind helpers: {found.Kinds} kinds ({found.Source})");
        if (found.Kinds < 20)
        {
            Console.Error.WriteLine($"t2d-aot-wasm: Rewind recognized only {found.Kinds} helper kinds from {signaturesPath}");
            return 11;
        }
        var program = new ProgramAnalysis(model, found.Helpers, found.Context);

        var emitter = new AssemblyEmitter(model);
        emitter.Build();
        foreach (PInvokeImport import in program.PInvokeDeclarations) emitter.SetImport(import);

        // Only recover method bodies for Assembly-CSharp (the 9 UnityEngine.*Module.dll engine
        // modules come cleanly from Unity 6000.0.60f1 without IL2CPP-inlined Mono internals, and
        // InControl is compiled cleanly from recovered/incontrol/*.cs).
        var selected = new HashSet<AssemblyModel>(
            model.Assemblies.Where(a => string.Equals(a.Name, "Assembly-CSharp", StringComparison.OrdinalIgnoreCase)));
        Console.WriteLine($"[1/5] Rewind target: {string.Join(", ", selected.Select(a => a.Name))}");

        var bodies = new BodyEmitter(emitter, model)
        {
            RawAllocator = program.RawAllocator,
            TypeFromHandle = program.TypeFromHandle,
        };

        var work = new List<(MethodDef Method, MethodInst? Shared)>();
        foreach (MethodDef method in model.Methods)
        {
            if (!selected.Contains(method.DeclaringType.Assembly)) continue;
            if (!AssemblyEmitter.HasIlBody(method)) continue;
            if (method.DeclaringType.GenericParameters.Length != 0 || method.GenericParameters.Length != 0)
            {
                if (SharedBody(model, program, method) is { } open) work.Add((method, open));
            }
            else if (method.Address != 0)
            {
                work.Add((method, null));
            }
        }

        int clean = 0, withGaps = 0, failed = 0;
        // Single-threaded in browser WASM (RecoveryThreads.Run(threads: 1) runs synchronously with zero Thread spawns).
        RecoveryThreads.Run(program, work.Count, 1,
            (pipeline, i) =>
            {
                try
                {
                    return (Recovered: work[i].Shared is { } open ? pipeline.Recover(open) : pipeline.Recover(work[i].Method), Failure: (Exception?)null);
                }
                catch (Exception e)
                {
                    return (Recovered: (HMethod?)null, Failure: e);
                }
            },
            (i, rec) =>
            {
                MethodDef method = work[i].Method;
                if (rec.Failure != null || rec.Recovered == null) { failed++; return; }
                try
                {
                    string? refused = bodies.Emit(method, rec.Recovered);
                    if (refused != null) failed++;
                    else if (rec.Recovered.Problems.Count == 0) clean++;
                    else withGaps++;
                }
                catch
                {
                    failed++;
                }
            });

        string asmDir = Path.Combine(rewindOutDir, "assemblies");
        emitter.Write(asmDir);
        Console.WriteLine($"[1/5] Rewind recovered {work.Count} bodies ({clean} clean, {withGaps} gaps, {failed} stubs) in {sw.Elapsed.TotalSeconds:F2}s");
        return 0;
    }

    private static int CompileInControl(string srcDir, string bclDir, string unity6000Dir, string outDll)
    {
        var csFiles = Directory.GetFiles(srcDir, "*.cs").OrderBy(f => f, StringComparer.Ordinal).ToList();
        if (csFiles.Count == 0)
        {
            Console.Error.WriteLine($"t2d-aot-wasm: no InControl .cs sources in {srcDir}");
            return 31;
        }
        var parseOpts = new CSharpParseOptions(LanguageVersion.CSharp5);
        var trees = csFiles.Select(f => CSharpSyntaxTree.ParseText(File.ReadAllText(f), parseOpts, path: f)).ToList();

        var refs = new List<MetadataReference>();
        var refNames = new[]
        {
            "System.Private.CoreLib.dll", "System.Runtime.dll", "mscorlib.dll",
            "System.dll", "System.Core.dll", "netstandard.dll",
            "System.Collections.dll", "System.Linq.dll", "System.Console.dll",
            "System.Threading.dll", "System.Text.RegularExpressions.dll",
        };
        foreach (string r in refNames)
        {
            string p = Path.Combine(bclDir, r);
            if (File.Exists(p)) refs.Add(MetadataReference.CreateFromFile(p));
        }
        foreach (string u in new[] { "UnityEngine.CoreModule.dll", "UnityEngine.InputLegacyModule.dll" })
        {
            string p = Path.Combine(unity6000Dir, u);
            if (!File.Exists(p))
            {
                Console.Error.WriteLine($"t2d-aot-wasm: missing Unity 6000.0 engine reference {p}");
                return 32;
            }
            refs.Add(MetadataReference.CreateFromFile(p));
        }

        var opts = new CSharpCompilationOptions(
            OutputKind.DynamicallyLinkedLibrary,
            optimizationLevel: OptimizationLevel.Release,
            deterministic: true,
            concurrentBuild: false,
            specificDiagnosticOptions: new Dictionary<string, ReportDiagnostic>
            {
                ["CS0618"] = ReportDiagnostic.Suppress,
                ["CS0649"] = ReportDiagnostic.Suppress,
                ["CS0414"] = ReportDiagnostic.Suppress,
                ["CS0169"] = ReportDiagnostic.Suppress,
                ["CS1701"] = ReportDiagnostic.Suppress,
                ["CS1702"] = ReportDiagnostic.Suppress,
            });
        var comp = CSharpCompilation.Create("InControl", trees, refs, opts);
        using (var fs = File.Create(outDll))
        {
            var res = comp.Emit(fs);
            if (!res.Success)
            {
                foreach (var d in res.Diagnostics.Where(d => d.Severity == DiagnosticSeverity.Error))
                    Console.Error.WriteLine($"roslyn InControl: {d}");
                return 33;
            }
        }
        // Normalize <PrivateImplementationDetails>{GUID} to match tools/recovered/build.py stable_private_impl_name.
        byte[] raw = File.ReadAllBytes(outDll);
        string ascii = Encoding.Latin1.GetString(raw);
        string fixedAscii = PrivateImplGuidRe.Replace(ascii, "$100000000-0000-0000-0000-000000000000$2");
        if (!ReferenceEquals(ascii, fixedAscii) && ascii != fixedAscii)
            File.WriteAllBytes(outDll, Encoding.Latin1.GetBytes(fixedAscii));
        return 0;
    }

    private static int RepairAssemblyCSharp(string inDll, string outDll, string gatePath, string ilDir, string bclDir)
    {
        var resolver = new DefaultAssemblyResolver();
        resolver.AddSearchDirectory(Path.GetDirectoryName(Path.GetFullPath(inDll)));
        resolver.AddSearchDirectory(ilDir);
        resolver.AddSearchDirectory(bclDir);
        var read = new ReaderParameters { AssemblyResolver = resolver, ReadingMode = ReadingMode.Immediate, InMemory = true };
        using var module = ModuleDefinition.ReadModule(inDll, read);

        var sw = Stopwatch.StartNew();
        Engine engine = Engine.Run(module, Mode.Strict, name => !name.StartsWith("InControl_", StringComparison.Ordinal), true);
        foreach (string w in engine.Warnings) Console.WriteLine("WARNING " + w);
        foreach (string e in engine.Errors) Console.Error.WriteLine("ERROR " + e);
        Console.WriteLine($"[4/5] Repairs: {engine.RuleCount} rules, {engine.SiteCount} sites, {engine.PatternsKept} pattern methods ({sw.ElapsedMilliseconds} ms)");
        if (engine.Errors.Count > 0 || engine.Pins.Count > 0)
            return 41;

        var passNames = new[] { "Platform", "ScenePreload", "AtlasFastLoad", "SpriteBatch" };
        foreach (string name in passNames)
        {
            Type type = typeof(T2dAotExports).Assembly.GetType(name);
            if (type == null)
            {
                Console.Error.WriteLine($"t2d-aot-wasm: missing pass class {name}");
                return 42;
            }
            var runMethod = type.GetMethod(
                "Run",
                BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic,
                null,
                new[] { typeof(ModuleDefinition), typeof(List<string>), typeof(List<string>) },
                null);
            if (runMethod == null || runMethod.ReturnType != typeof(int))
            {
                Console.Error.WriteLine($"t2d-aot-wasm: pass {name} has no static int Run(ModuleDefinition, List<string>, List<string>)");
                return 42;
            }
            var lines = new List<string>();
            var errors = new List<string>();
            int sites = (int)runMethod.Invoke(null, new object[] { module, lines, errors })!;
            foreach (string err in errors) Console.Error.WriteLine($"ERROR {name}: {err}");
            Console.WriteLine($"pass Assembly-CSharp.{name}: {sites} sites");
            if (errors.Count > 0) return 43;
        }

        // Radical's shape passes + compile gate (matching RecoveredRepairs.cs apply).
        var shapeLines = new List<string>();
        int sb = StructBits.Run(module, shapeLines);
        int to = Typing.TypeOfs(module, shapeLines);
        int sg = Typing.SelfGetTypes(module, shapeLines);
        int ns = Typing.NarrowStores(module, shapeLines);
        int dg = Delegates.Run(module, shapeLines);
        int st = ArrayStores.Run(module, shapeLines);
        Console.WriteLine($"[4/5] Shape passes: struct-bits={sb}, typeof={to}, self-gettype={sg}, narrow={ns}, delegates={dg}, array-stores={st}");

        var gateLines = new List<string>();
        var gateErrors = new List<string>();
        int gated = Gate.Run(module, "Assembly-CSharp", File.Exists(gatePath) ? gatePath : null, gateLines, gateErrors);
        foreach (string err in gateErrors) Console.Error.WriteLine("ERROR gate: " + err);
        if (gateErrors.Count > 0) return 44;
        Console.WriteLine($"[4/5] Compile gate: {gated} methods");

        module.Write(outDll);

        // Validate zero forbidden Steamworks refs and zero steam_api* P/Invokes on the written file.
        using (var written = ModuleDefinition.ReadModule(outDll, read))
        {
            var left = AssemblyRefs.Find(written, "Steamworks", Array.Empty<string>());
            if (left.Total > 0)
            {
                Console.Error.WriteLine($"ERROR Assembly-CSharp still names Steamworks ({left.Summary("Steamworks")})");
                File.Delete(outDll);
                return 45;
            }
            var pinvokes = AssemblyRefs.PInvokes(written, new[] { "steam_api" });
            if (pinvokes.Count > 0)
            {
                Console.Error.WriteLine($"ERROR Assembly-CSharp still P/Invokes steam_api*: {string.Join(", ", pinvokes)}");
                File.Delete(outDll);
                return 45;
            }
        }

        // Verify Assembly-CSharp binds cleanly to the replacement InControl.dll.
        int bindRc = Bind.Run(outDll, "InControl", ilDir);
        if (bindRc != 0)
        {
            Console.Error.WriteLine($"ERROR Bind Assembly-CSharp -> InControl failed (rc={bindRc})");
            return 46;
        }
        return 0;
    }

    [JSExport]
    public static int RunFullT2dManagedPipeline(
        string gameBinaryPath,
        string metadataPath,
        string signaturesPath,
        string unity6000Dir,
        string bclDir,
        string incontrolSrcDir,
        string gatePath,
        string workDir,
        string cppOutDir,
        string frametableOutPath,
        string persistentCallsPath,
        string engineClassesPath)
    {
        try
        {
            return RunCore(
                gameBinaryPath, metadataPath, signaturesPath, unity6000Dir, bclDir, incontrolSrcDir, gatePath,
                workDir, cppOutDir, frametableOutPath, persistentCallsPath, engineClassesPath);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"t2d-aot-wasm: fatal error: {ex}");
            return 99;
        }
    }

    private static int RunCore(
        string gameBinaryPath,
        string metadataPath,
        string signaturesPath,
        string unity6000Dir,
        string bclDir,
        string incontrolSrcDir,
        string gatePath,
        string workDir,
        string cppOutDir,
        string frametableOutPath,
        string persistentCallsPath,
        string engineClassesPath)
    {
        if (!File.Exists(gameBinaryPath) || !File.Exists(metadataPath) || !File.Exists(signaturesPath) || !Directory.Exists(unity6000Dir))
        {
            Console.Error.WriteLine("t2d-aot-wasm: missing GameAssembly.dll, global-metadata.dat, signatures file, or unity6000 directory");
            return 2;
        }
        string coreLibPath = Path.Combine(bclDir, "System.Private.CoreLib.dll");
        string runtimeShimPath = Path.Combine(bclDir, "Dn2Cpp.Runtime.dll");
        if (!File.Exists(coreLibPath) || !File.Exists(runtimeShimPath))
        {
            Console.Error.WriteLine($"t2d-aot-wasm: bclDir {bclDir} missing System.Private.CoreLib.dll or Dn2Cpp.Runtime.dll");
            return 3;
        }

        var sw = Stopwatch.StartNew();
        string rewindDir = Path.Combine(workDir, "rewind");
        string rewindAsmDir = Path.Combine(rewindDir, "assemblies");
        string ilDir = Path.Combine(workDir, "il");
        Directory.CreateDirectory(rewindDir);
        Directory.CreateDirectory(ilDir);

        // 1. Rewind IL2CPP recovery (Assembly-CSharp bodies + all metadata shells)
        int rwRc = RunRewind(gameBinaryPath, metadataPath, signaturesPath, rewindDir);
        if (rwRc != 0) return rwRc;

        string preRepairAsm = Path.Combine(rewindAsmDir, "Assembly-CSharp.dll");
        if (!File.Exists(preRepairAsm))
        {
            Console.Error.WriteLine("t2d-aot-wasm: Rewind did not emit Assembly-CSharp.dll");
            return 19;
        }

        // 2. Client-side frametable.json from pre-repair Assembly-CSharp.dll
        string ftJson = FrametableExtractor.ExtractJson(preRepairAsm);
        Directory.CreateDirectory(Path.GetDirectoryName(frametableOutPath)!);
        File.WriteAllText(frametableOutPath, ftJson, new UTF8Encoding(false));
        Console.WriteLine($"[2/5] Extracted frametable.json ({ftJson.Length / 1024} KiB, {sw.Elapsed.TotalSeconds:F2}s)");

        // Stage clean Unity 6000.0.60f1 engine modules into ilDir (matching CLI build.py stage_link).
        foreach (string f in Directory.GetFiles(rewindAsmDir, "*.dll"))
            File.Copy(f, Path.Combine(ilDir, Path.GetFileName(f)), true);
        foreach (string f in Directory.GetFiles(unity6000Dir, "*.dll"))
            File.Copy(f, Path.Combine(ilDir, Path.GetFileName(f)), true);

        // 3. Compile replacement InControl.dll against clean Unity 6000.0 engine modules
        string incontrolOut = Path.Combine(ilDir, "InControl.dll");
        int icRc = CompileInControl(incontrolSrcDir, bclDir, unity6000Dir, incontrolOut);
        if (icRc != 0) return icRc;
        Console.WriteLine($"[3/5] Compiled InControl.dll ({sw.Elapsed.TotalSeconds:F2}s)");

        // 4. Repair Assembly-CSharp.dll + passes + shape passes + Bind
        string repairedAsm = Path.Combine(ilDir, "Assembly-CSharp.dll");
        int repRc = RepairAssemblyCSharp(preRepairAsm, repairedAsm, gatePath, ilDir, bclDir);
        if (repRc != 0) return repRc;

        // 5. Closure + RadicalDn2Cpp -> cppOutDir
        if (!TryComputeNonBclClosure(ilDir, new[] { "Assembly-CSharp", "InControl" }, out var closure, out var missingRefs))
        {
            Console.Error.WriteLine($"t2d-aot-wasm: missing non-BCL assembly references: {string.Join(", ", missingRefs)}");
            return 47;
        }
        var refs = new List<string>();
        foreach (string name in closure.OrderBy(x => x, StringComparer.OrdinalIgnoreCase))
        {
            if (string.Equals(name, "Assembly-CSharp", StringComparison.OrdinalIgnoreCase)) continue;
            refs.Add(Path.Combine(ilDir, name + ".dll"));
        }
        refs.Add(coreLibPath);
        refs.Add(runtimeShimPath);

        Directory.CreateDirectory(cppOutDir);
        var linkXml = new List<string>();
        List<(string Assembly, string Type)>? persistentArgTypes = null;
        if (!string.IsNullOrEmpty(persistentCallsPath) && File.Exists(persistentCallsPath))
        {
            string? lx = PersistentCalls.WriteLinkXml(persistentCallsPath, refs.Prepend(repairedAsm), cppOutDir);
            if (lx != null) linkXml.Add(lx);
            persistentArgTypes = PersistentCalls.ReadArgTypes(persistentCallsPath);
        }

        string[]? engineClassList = (!string.IsNullOrEmpty(engineClassesPath) && File.Exists(engineClassesPath))
            ? File.ReadAllLines(engineClassesPath)
                .Select(l => l.Trim())
                .Where(l => l.Length > 0 && !l.StartsWith("#", StringComparison.Ordinal))
                .ToArray()
            : null;

        var options = new TranspileOptions
        {
            Input = repairedAsm,
            References = refs,
            OutDir = cppOutDir,
            SplitBytes = 1 << 20,
            AutoRef = true,
            DefaultRefDir = bclDir,
            UseILDiet = false,
            StrippingLevel = StrippingLevel.High,
            ReflectionTrimLevel = ReflectionTrimLevel.Conservative,
            FloatSemantics = FloatSemantics.Ieee32,
            LinkXmlFiles = linkXml,
            Backend = new RadicalBackend(
                rootAllAppMethods: true,
                rootAssemblies: new[] { "Assembly-CSharp", "InControl" },
                preserveListPaths: Array.Empty<string>(),
                trimEngineMetadata: true,
                invokerUnitDir: cppOutDir,
                stripUiToolkit: true,
                persistentCallArgTypes: persistentArgTypes,
                dataEngineClasses: engineClassList),
        };

        int rc = TranspileDriver.Run(options);
        Console.WriteLine($"[5/5] RadicalDn2Cpp done rc={rc} ({sw.Elapsed.TotalSeconds:F2}s)");
        return rc;
    }
}
