// The verified .NET loader and temporary filesystem come from Radical.
import { loadDotnetAot } from './dotnet_aot.mjs';

export function loadT2dAotWasm(frameworkBaseUrl, options) {
  return loadDotnetAot(frameworkBaseUrl, ({
    exports, writeTree, inDir, workDir, outDir, persistentCallsPath, engineClassesPath,
  }, { gameBinaryBytes, metadataBytes, signaturesBytes, gateBytes, stepsBytes, unity6000Dlls, incontrolSources }) => {
    const sig = 'unity-6000.0.60f1-windows-x64.sig';
    writeTree(inDir, [
      ['GameAssembly.dll', gameBinaryBytes],
      ['global-metadata.dat', metadataBytes],
      [sig, signaturesBytes],
      ['gate.txt', gateBytes],
      ['steps.json', stepsBytes],
    ]);
    writeTree(`${inDir}/unity6000`, unity6000Dlls);
    writeTree(`${inDir}/InControl`, incontrolSources);
    const frametableJson = `${outDir}/frametable.json`;
    const rc = exports.T2dAotExports.RunFullT2dManagedPipeline(
      `${inDir}/GameAssembly.dll`, `${inDir}/global-metadata.dat`, `${inDir}/${sig}`,
      `${inDir}/unity6000`, `${inDir}/bcl`, `${inDir}/InControl`, `${inDir}/gate.txt`,
      workDir, outDir, frametableJson, persistentCallsPath, engineClassesPath,
    );
    return { rc, outputs: { frametableJson } };
  }, options);
}
