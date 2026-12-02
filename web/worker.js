// T2D Pyodide Web Worker. Generic Pyodide boot, WORKERFS mounting and RPC dispatch come from
// Radical's tools/web-builder/worker_helpers.js (staged alongside this file).
import { loadPyodide } from 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs';
import { bindWorkerApi, createPyodideRunner, mountFilesByRole } from './worker_helpers.js';

const OUT_DIR = '/out';
const GENERATED_FILES = [
  'manifest.bin',
  'pages.bin',
  'icon0.png',
  'bg0.png',
  'startup.png',
  'pic0.png',
];

const pythonReady = createPyodideRunner({
  loadPyodide,
  packages: ['lz4', 'numpy', 'pillow', 'xxhash'],
  scripts: [
    'builder.py',
    '../tools/port.py',
    '../tools/atlas-repack/packs.py',
    '../tools/atlas-repack/pack.py',
    '../tools/texture-pack/manifest.py',
    '../tools/web-builder/livearea.py',
  ],
  baseFiles: {
    'game-pack.json': '../recovered/game-pack.json',
    'frametable.json.gz': 'base/frametable.json.gz',
    'scenes.json': 'base/scenes.json',
    'passes.json': 'base/passes.json',
  },
  dirs: ['/py', '/base', OUT_DIR],
  initCode: 'import sys\nsys.path.insert(0, "/py")\nimport builder',
  missingHint: 'Run python -I scripts/vita/stage_web.py first.',
});

let verifiedBuild = null;
let mountedPaths = null;

bindWorkerApi({
  async ping() {
    await pythonReady();
    return { ok: true };
  },

  async check(files) {
    verifiedBuild = null;
    mountedPaths = null;
    const py = await pythonReady();
    mountedPaths = mountFilesByRole(py, files, '/game');
    const verdict = py.globals.get('builder')
      .inspect(mountedPaths.binary, mountedPaths.metadata, '/base/game-pack.json')
      .toJs({ dict_converter: Object.fromEntries });
    if (verdict.ok) verifiedBuild = verdict.build;
    return verdict;
  },

  async build() {
    if (!verifiedBuild || !mountedPaths) {
      throw new Error('Select and verify the game folder first.');
    }
    const py = await pythonReady();
    const summary = py.globals.get('builder')
      .build(
        mountedPaths.resourcesAssets,
        '/base',
        OUT_DIR,
        verifiedBuild,
        (text) => self.postMessage({ event: 'line', text }),
        (fraction, text) => self.postMessage({ event: 'step', fraction, text }),
      )
      .toJs({ dict_converter: Object.fromEntries });

    const artifacts = {};
    const transfer = [];
    for (const name of GENERATED_FILES) {
      const full = OUT_DIR + '/' + name;
      const bytes = py.FS.readFile(full);
      py.FS.unlink(full);
      const copy = new Uint8Array(bytes.byteLength);
      copy.set(bytes);
      artifacts[name] = copy.buffer;
      transfer.push(copy.buffer);
    }
    return { summary, artifacts, transfer };
  },
});
