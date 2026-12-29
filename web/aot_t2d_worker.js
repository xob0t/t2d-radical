// Terminator 2D: NO FATE browser builder: zero-encryption PS Vita AOT Web Worker.
// Runs:
//   1. .NET 11 Browser WASM (T2dAotWasm: Rewind IL2CPP recovery -> FrametableExtractor ->
//      Roslyn InControl.dll -> Repairs Engine + 18 rules + 4 passes + shape passes + Bind ->
//      RadicalDn2Cpp -> C++17)
//   2. Radical's open-source llvm.wasm (Clang PCH + parallel ARMv7-A TUs + ld.lld --target2=rel)
//      -> vita-elf-create.wasm -> relpack.js -> fself.js -> eboot.bin
// Every fetched AOT artifact (including uncompressed llvm.wasm and every .NET _framework/ file)
// is verified against base-manifest.json sizes and SHA-256 digests.
'use strict';

import { bindWorkerApi, downloadBytes } from './worker_helpers.js';
import { verifyArtifactBytes } from './aot_tar.js';
import { compileTranslated, unpackToolArchive } from './browser_compile.js?v=9';
import { loadT2dAotWasm } from './t2d_aot_wasm.mjs?v=9';

const HINT = 'Stage the site with: python -I scripts/vita/stage_web.py --stage-open-base';
const fetchBytes = (url) => downloadBytes(url, HINT);
const log = (text) => self.postMessage({ event: 'line', text });
const progress = (fraction, text) => self.postMessage({ event: 'step', fraction, text });

const AOT_ARTIFACTS = [
  'aot/sources.tar.gz',
  'aot/unity-6000.tar.gz',
  'aot/bcl-win-11.tar.gz',
  'aot/headers.tar.gz',
  'aot/sdk.tar.gz',
  'aot/llvm.wasm.gz',
  'aot/vita-elf-create.wasm',
];

async function fetchVerified(baseFolder, filesMap, rel) {
  const spec = filesMap && filesMap[rel];
  if (!spec) throw new Error(`base-manifest.json is missing required AOT artifact ${rel}`);
  const bytes = await fetchBytes(`${baseFolder}/${rel}`);
  await verifyArtifactBytes(bytes, spec, rel);
  return bytes;
}

async function loadToolchain(baseFolder, filesMap, aotSpec) {
  if (!aotSpec || !aotSpec.llvm_uncompressed || !aotSpec.llvm_uncompressed.sha256) {
    throw new Error('base-manifest.json is missing required aot_toolchain.llvm_uncompressed digest');
  }
  progress(0.02, 'Downloading open-source AOT toolchain');
  log('Fetching open-source PS Vita AOT toolchain (LLVM, Engine SDK, .NET BCL, Unity 6000.0 modules)...');

  const [
    sourcesGz,
    unityGz,
    bclGz,
    headersGz,
    sdkGz,
    llvmGz,
    vecWasm,
  ] = await Promise.all(AOT_ARTIFACTS.map((rel) => fetchVerified(baseFolder, filesMap, rel)));

  progress(0.08, 'Unpacking AOT toolchain');
  const [sourcesMap, unityMap, bclMap] = await Promise.all([
    unpackToolArchive('sources', sourcesGz),
    unpackToolArchive('unity', unityGz),
    unpackToolArchive('bcl', bclGz),
  ]);

  const signaturesBytes = sourcesMap.get('signatures/unity-6000.0.60f1-windows-x64.sig');
  const gateBytes = sourcesMap.get('gate.txt');
  const stepsBytes = sourcesMap.get('steps.json');
  if (!signaturesBytes || !gateBytes || !stepsBytes) {
    throw new Error('aot/sources.tar.gz is missing signatures, steps.json or gate.txt');
  }
  const incontrolSources = [];
  for (const [k, v] of sourcesMap.entries()) {
    if (k.startsWith('incontrol/')) incontrolSources.push([k.slice('incontrol/'.length), v]);
  }
  const unity6000Dlls = [];
  for (const [k, v] of unityMap.entries()) {
    if (k.startsWith('unity-6000/')) unity6000Dlls.push([k.slice('unity-6000/'.length), v]);
  }

  return {
    signaturesBytes,
    stepsBytes,
    gateBytes,
    incontrolSources,
    unity6000Dlls,
    bclDlls: Array.from(bclMap.entries()),
    compiler: { headersGz, sdkGz, llvmGz, vecWasm, llvmUncomp: aotSpec.llvm_uncompressed },
  };
}

bindWorkerApi({
  async buildManaged({
    baseFolder,
    filesMap,
    aotSpec = null,
    gameBinary,
    metadata,
    persistentCalls = null,
    engineClasses = null,
  }) {
    const tc = await loadToolchain(baseFolder, filesMap, aotSpec);

    progress(0.10, 'Starting .NET WebAssembly AOT transpiler');
    const frameworkUrl = new URL(`${baseFolder}/aot/t2d-aot-wasm/_framework/`, self.location.href).href;
    const fwPrefix = 'aot/t2d-aot-wasm/_framework/';
    const frameworkJsNames = Object.keys(filesMap || {})
      .filter((p) => p.startsWith(fwPrefix) && p.endsWith('.js'))
      .map((p) => p.slice(fwPrefix.length))
      .sort();
    const verifyFrameworkResource = async (name, uri) => {
      const baseName = String(name || '').replace(/^.*\//, '');
      const rel = `${fwPrefix}${baseName}`;
      const spec = filesMap && filesMap[rel];
      if (!spec) {
        throw new Error(`Unmanifested .NET framework resource requested: ${rel}`);
      }
      const bytes = await fetchBytes(uri);
      await verifyArtifactBytes(bytes, spec, rel);
      return bytes;
    };

    const t2dWasm = await loadT2dAotWasm(frameworkUrl, {
      verifyResource: verifyFrameworkResource,
      frameworkJsNames,
      onStdout: (line) => {
        if (line && (line.startsWith('[') || line.startsWith('ERROR') || line.startsWith('pass ') || line.startsWith('dn2cpp: ') || line.startsWith('InControl:'))) {
          log(`aot: ${line}`);
        }
        if (line.startsWith('[1/5]')) progress(0.14, 'Decompiling GameAssembly.dll (Rewind)');
        else if (line.startsWith('[2/5]')) progress(0.32, 'Extracting sprite frame table');
        else if (line.startsWith('[3/5]')) progress(0.35, 'Compiling InControl replacement');
        else if (line.startsWith('[4/5]')) progress(0.38, 'Applying T2D IL repairs and Vita passes');
        else if (line.startsWith('[5/5]')) progress(0.42, 'Transpiled managed IL to C++17');
      },
      onStderr: (line) => {
        if (line && !line.includes('reflection target not recognized:') && !line.trimStart().startsWith('fix:')) {
          log(`aot: ${line}`);
        }
      },
    });

    const { frametableJson, generatedH, cppFiles } = t2dWasm.runPipeline({
      gameBinaryBytes: new Uint8Array(gameBinary),
      metadataBytes: new Uint8Array(metadata),
      signaturesBytes: tc.signaturesBytes,
      unity6000Dlls: tc.unity6000Dlls,
      bclDlls: tc.bclDlls,
      incontrolSources: tc.incontrolSources,
      gateBytes: tc.gateBytes,
      stepsBytes: tc.stepsBytes,
      persistentCallsBytes: persistentCalls ? new Uint8Array(persistentCalls) : null,
      engineClassesBytes: engineClasses ? new Uint8Array(engineClasses) : null,
    });
    log(`aot: emitted generated.h (${(generatedH.byteLength / 1048576).toFixed(1)} MiB) + ${cppFiles.size} C++ TUs + frametable.json (${(frametableJson.byteLength / 1024).toFixed(0)} KiB)`);

    const { headersGz, sdkGz, llvmGz, vecWasm } = tc.compiler;
    return {
      ...tc.compiler, generatedH, cppFiles, frametableJson: frametableJson.buffer,
      transfer: [frametableJson, generatedH, ...cppFiles.values(), headersGz, sdkGz, llvmGz, vecWasm]
        .map(bytes => bytes.buffer),
    };
  },

  buildEboot(sources) {
    return compileTranslated(sources, { line: log, step: progress });
  },
});
