// In-browser .NET 11 WebAssembly managed AOT pipeline for Terminator 2D: NO FATE:
//   Steam GameAssembly.dll + global-metadata.dat
//   -> Rewind IL2CPP recovery (Assembly-CSharp and metadata shells)
//   -> FrametableExtractor (client-side frametable.json from pre-repair Assembly-CSharp.dll)
//   -> Roslyn InControl.dll replacement
//   -> Radical Repairs Engine + 18 T2D rules + 4 T2D Cecil passes + shape passes + Bind + forbid check
//   -> RadicalDn2Cpp (C++17 emission into Emscripten MEMFS)
// Zero proprietary or game-specific binary bytes are embedded here.

using System.Diagnostics;
using System.Runtime.InteropServices.JavaScript;
using System.Runtime.Versioning;
using System.Text;
using T2dWebAot;

return;

[SupportedOSPlatform("browser")]
public static partial class T2dAotExports
{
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
        int rwRc = BrowserIl2Cpp.Recover(gameBinaryPath, metadataPath, signaturesPath, rewindDir,
                                         "6000.0.60f1", ["Assembly-CSharp"]);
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

        var steps = System.Text.Json.JsonSerializer.Deserialize<BrowserIl2Cpp.Step[]>(
            File.ReadAllText(Path.Combine(Path.GetDirectoryName(gatePath), "steps.json")));
        return BrowserIl2Cpp.Build(steps, rewindAsmDir, ilDir, bclDir, Path.GetDirectoryName(incontrolSrcDir),
                                  gatePath, cppOutDir, persistentCallsPath, engineClassesPath, trimReflection: true);
    }
}
