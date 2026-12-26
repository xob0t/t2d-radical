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
import { gunzipBytes, unpackTarGz, verifyArtifactBytes } from './aot_tar.js';
import { buildVitaEboot, recommendWorkerCount } from './aot_compile.js';
import { createBrowserCompilePool } from './aot_pool.js';
import { loadT2dAotWasm } from './t2d_aot_wasm.mjs';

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

let cachedToolchain = null;
let cachedToolchainKey = null;

function toolchainCacheKey(baseFolder, filesMap, aotSpec) {
  const parts = [baseFolder, aotSpec && aotSpec.llvm_uncompressed && aotSpec.llvm_uncompressed.sha256];
  for (const rel of AOT_ARTIFACTS) {
    const spec = filesMap && filesMap[rel];
    parts.push(`${rel}:${spec ? spec.sha256 : ''}`);
  }
  return parts.join('|');
}

async function fetchVerified(baseFolder, filesMap, rel) {
  const spec = filesMap && filesMap[rel];
  if (!spec) throw new Error(`base-manifest.json is missing required AOT artifact ${rel}`);
  const bytes = await fetchBytes(`${baseFolder}/${rel}`);
  await verifyArtifactBytes(bytes, spec, rel);
  return bytes;
}

async function ensureToolchain(baseFolder, filesMap, aotSpec) {
  if (!aotSpec || !aotSpec.llvm_uncompressed || !aotSpec.llvm_uncompressed.sha256) {
    throw new Error('base-manifest.json is missing required aot_toolchain.llvm_uncompressed digest');
  }
  const cacheKey = toolchainCacheKey(baseFolder, filesMap, aotSpec);
  if (cachedToolchain && cachedToolchainKey === cacheKey) return cachedToolchain;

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
  const llvmBytes = await gunzipBytes(llvmGz, null, { maxBytes: 128 << 20 });
  await verifyArtifactBytes(llvmBytes, aotSpec.llvm_uncompressed, 'aot/llvm.wasm');

  const [
    sourcesMap,
    unityMap,
    bclMap,
    headersMap,
    sdkMap,
    llvmModule,
    vitaElfCreateModule,
  ] = await Promise.all([
    unpackTarGz(sourcesGz, { maxTotalBytes: 32 << 20, maxArchiveBytes: 40 << 20 }),
    unpackTarGz(unityGz, { maxTotalBytes: 32 << 20, maxArchiveBytes: 40 << 20 }),
    unpackTarGz(bclGz, { maxTotalBytes: 256 << 20, maxArchiveBytes: 280 << 20 }),
    unpackTarGz(headersGz, { maxTotalBytes: 64 << 20, maxArchiveBytes: 80 << 20 }),
    unpackTarGz(sdkGz, { maxTotalBytes: 256 << 20, maxArchiveBytes: 280 << 20 }),
    WebAssembly.compile(llvmBytes),
    WebAssembly.compile(vecWasm),
  ]);

  const signaturesBytes = sourcesMap.get('signatures/unity-6000.0.60f1-windows-x64.sig');
  const gateBytes = sourcesMap.get('gate.txt');
  if (!signaturesBytes || !gateBytes) {
    throw new Error('aot/sources.tar.gz is missing signatures or gate.txt');
  }
  const incontrolSources = [];
  for (const [k, v] of sourcesMap.entries()) {
    if (k.startsWith('incontrol/')) incontrolSources.push([k.slice('incontrol/'.length), v]);
  }
  const unity6000Dlls = [];
  for (const [k, v] of unityMap.entries()) {
    if (k.startsWith('unity-6000/')) unity6000Dlls.push([k.slice('unity-6000/'.length), v]);
  }

  cachedToolchain = {
    signaturesBytes,
    gateBytes,
    incontrolSources,
    unity6000Dlls,
    bclDlls: Array.from(bclMap.entries()),
    headers: headersMap,
    sdkFiles: sdkMap,
    llvmModule,
    vitaElfCreateModule,
  };
  cachedToolchainKey = cacheKey;
  return cachedToolchain;
}

bindWorkerApi({
  async buildEboot({
    baseFolder,
    filesMap,
    aotSpec = null,
    gameBinary,
    metadata,
    persistentCalls = null,
    engineClasses = null,
  }) {
    const t0 = performance.now();
    const tc = await ensureToolchain(baseFolder, filesMap, aotSpec);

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
        if (line && (line.startsWith('[') || line.startsWith('pass ') || line.startsWith('dn2cpp: ') || line.startsWith('InControl:'))) {
          log(`aot: ${line}`);
        }
        if (line.startsWith('[1/5]')) progress(0.14, 'Decompiling GameAssembly.dll (Rewind)');
        else if (line.startsWith('[2/5]')) progress(0.32, 'Extracting sprite frame table');
        else if (line.startsWith('[3/5]')) progress(0.35, 'Compiling InControl replacement');
        else if (line.startsWith('[4/5]')) progress(0.38, 'Applying T2D IL repairs and Vita passes');
        else if (line.startsWith('[5/5]')) progress(0.50, 'Transpiled managed IL to C++17');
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
      persistentCallsBytes: persistentCalls ? new Uint8Array(persistentCalls) : null,
      engineClassesBytes: engineClasses ? new Uint8Array(engineClasses) : null,
    });
    log(`aot: emitted generated.h (${(generatedH.byteLength / 1048576).toFixed(1)} MiB) + ${cppFiles.size} C++ TUs + frametable.json (${(frametableJson.byteLength / 1024).toFixed(0)} KiB)`);

    // Cap workers to 4 when SharedArrayBuffer is unavailable (e.g. GitHub Pages without COOP/COEP)
    // so multi-worker WASM Clang stays comfortably within ~1.5-2.0 GiB browser RAM.
    const maxWorkers = globalThis.crossOriginIsolated === true ? 8 : 4;
    const workerCount = recommendWorkerCount({ maxWorkers });
    log(`aot: compiling ${cppFiles.size} ARMv7-A C++ TUs with ${workerCount} worker(s)`);

    const compilePool = createBrowserCompilePool({
      llvmModule: tc.llvmModule,
      headers: tc.headers,
      generatedH,
      workerUrl: new URL('./aot_worker.js', import.meta.url),
      workerCount,
    });

    const res = await buildVitaEboot({
      llvmModule: tc.llvmModule,
      vitaElfCreateModule: tc.vitaElfCreateModule,
      headers: tc.headers,
      sdkFiles: tc.sdkFiles,
      generatedH,
      cppFiles,
      compilePool,
      onProgress: ({ fraction, text }) => {
        progress(0.52 + 0.48 * fraction, text);
      },
    });

    const elapsedSec = ((performance.now() - t0) / 1000).toFixed(1);
    log(
      `aot: built eboot.bin (${(res.ebootBytes.byteLength / 1048576).toFixed(2)} MiB) in ${elapsedSec} s `
      + `(PCH ${(res.stats.pchMs / 1000).toFixed(1)} s, compile ${(res.stats.compileWallMs / 1000).toFixed(1)} s, `
      + `link ${(res.stats.linkMs / 1000).toFixed(1)} s)`,
    );

    const ebootBuf = res.ebootBytes.buffer.slice(
      res.ebootBytes.byteOffset,
      res.ebootBytes.byteOffset + res.ebootBytes.byteLength,
    );
    const ftBuf = frametableJson.buffer.slice(
      frametableJson.byteOffset,
      frametableJson.byteOffset + frametableJson.byteLength,
    );
    return {
      eboot: ebootBuf,
      frametableJson: ftBuf,
      stats: res.stats,
      transfer: [ebootBuf, ftBuf],
    };
  },
});
