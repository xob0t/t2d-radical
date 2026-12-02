// The builder, off the main thread. Pyodide runs web/builder.py alongside the repository's own
// tools/ scripts on the user's Steam T2D files, mounted zero-copy via WORKERFS.
//
// The page calls functions in `api` by name: {id, fn, args} -> {id, result} | {id, failure}.
// While a build runs, {event: 'line', text} and {event: 'step', fraction, text} arrive in between.
import { loadPyodide } from 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs';

const SCRIPTS = [
  'builder.py',
  '../tools/port.py',
  '../tools/atlas-repack/il.py',
  '../tools/atlas-repack/frametable.py',
  '../tools/atlas-repack/packs.py',
  '../tools/atlas-repack/programs.py',
  '../tools/atlas-repack/provenance.py',
  '../tools/atlas-repack/pack.py',
  '../tools/texture-pack/manifest.py',
];

const BASE_FILES = {
  'game-pack.json': '../recovered/game-pack.json',
  'frametable.json.gz': 'base/frametable.json.gz',
  'scenes.json': 'base/scenes.json',
};

const OUT_DIR = '/out';
const GENERATED_FILES = [
  'manifest.bin',
  'pages.bin',
  'radical-game.txt',
  'icon0.png',
  'bg0.png',
  'startup.png',
  'pic0.png',
];

let python = null;
let verifiedBuild = null;

async function download(url) {
  const response = await fetch(url, { cache: 'no-cache' });
  if (!response.ok) {
    throw new Error(`Could not download ${url} (HTTP ${response.status}). Run scripts/vita/stage_web.py first.`);
  }
  return new Uint8Array(await response.arrayBuffer());
}

async function startPython() {
  const py = await loadPyodide();
  const failed = [];
  await py.loadPackage(['lz4', 'numpy', 'pillow', 'xxhash'], {
    messageCallback() {},
    errorCallback: (m) => failed.push(m),
  });
  if (failed.length) {
    throw new Error(`Could not load builder packages. Check your connection and retry. (${failed[0]})`);
  }
  for (const dir of ['/py', '/base', OUT_DIR]) py.FS.mkdirTree(dir);
  for (const url of SCRIPTS) {
    py.FS.writeFile('/py/' + url.split('/').pop(), await download(url));
  }
  for (const [name, url] of Object.entries(BASE_FILES)) {
    py.FS.writeFile('/base/' + name, await download(url));
  }
  py.runPython('import sys\nsys.path.insert(0, "/py")\nimport builder');
  return py;
}

function pythonReady() {
  python ??= startPython().catch((e) => { python = null; throw e; });
  return python;
}

function mountGameFiles(py, files) {
  py.FS.mkdirTree('/game');
  // WORKERFS mounts each File by its .name; mount each role in its own subdir to avoid name collisions.
  const entries = {};
  for (const [role, file] of Object.entries(files)) {
    const dir = '/game/' + role;
    if (py.FS.analyzePath(dir).exists) {
      try { py.FS.unmount(dir); } catch { /* not mounted */ }
    } else {
      py.FS.mkdirTree(dir);
    }
    py.FS.mount(py.FS.filesystems.WORKERFS, { files: [file] }, dir);
    entries[role] = dir + '/' + file.name;
  }
  return entries;
}

let mountedPaths = null;

const api = {
  async check(files) {
    verifiedBuild = null;
    mountedPaths = null;
    const py = await pythonReady();
    mountedPaths = mountGameFiles(py, files);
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
        '/base/game-pack.json',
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
      // Copy into a tight standalone ArrayBuffer before transferring to the main thread.
      const copy = new Uint8Array(bytes.byteLength);
      copy.set(bytes);
      artifacts[name] = copy.buffer;
      transfer.push(copy.buffer);
    }
    return { summary, artifacts, transfer };
  },
};

self.onmessage = async ({ data: { id, fn, args } }) => {
  try {
    const res = await api[fn](...args);
    if (res && Array.isArray(res.transfer)) {
      const { transfer, ...payload } = res;
      self.postMessage({ id, result: payload }, transfer);
    } else {
      self.postMessage({ id, result: res });
    }
  } catch (e) {
    let failure = (e && e.message) || String(e);
    if (failure.includes('Traceback (most recent call last)')) {
      self.postMessage({ event: 'line', text: failure });
      failure = failure.trim().split('\n').pop();
    }
    self.postMessage({ id, failure });
  }
};
