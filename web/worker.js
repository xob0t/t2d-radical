// T2D Pyodide Web Worker. Generic Pyodide boot, WORKERFS mounting and RPC dispatch come from
// Radical's tools/web-builder/worker_helpers.js (staged alongside this file).
import { loadPyodide } from 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs';
import { bindWorkerApi, createPyodideRunner, downloadBytes, mountFilesByRole } from './worker_helpers.js';

const OUT_DIR = '/out';
const GENERATED_FILES = [
  'manifest.bin',
  'pages.bin',
  'icon0.png',
  'bg0.png',
  'startup.png',
  'pic0.png',
  'TROPHY.TRP',
  'cg-jobs.bin',
];
// Open-source metadata verified against base-manifest.json (frametable.json is computed client-side
// by T2dAotWasm directly from the user's recovered Assembly-CSharp.dll).
const VERIFIED_BASE_FILES = ['scenes.json', 'passes.json', 'builtin-cg.json'];
const STEAM_APP_ID = 1718460;
const STEAM_STORE_CDNS = [
  `https://cdn.akamai.steamstatic.com/steam/apps/${STEAM_APP_ID}/`,
  `https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/${STEAM_APP_ID}/`,
];
const STEAM_STORE_ART = [
  ['hero_2x.jpg', 'library_hero_2x.jpg'],
  ['logo_2x.png', 'logo_2x.png'],
];
const MISSING_HINT = 'Run python -I scripts/vita/stage_web.py --stage-open-base first.';

const basePythonReady = createPyodideRunner({
  loadPyodide,
  packages: ['lz4', 'numpy', 'pillow', 'xxhash', 'brotli', 'attrs', 'fsspec'],
  scripts: [
    'builder.py',
    '../tools/port.py',
    '../tools/t2d_livearea.py',
    '../tools/t2d_trophies.py',
    '../tools/atlas-repack/packs.py',
    '../tools/atlas-repack/pack.py',
    '../tools/texture-pack/manifest.py',
    '../tools/web-builder/livearea.py',
    '../tools/web-builder/trp.py',
    '../tools/web-builder/cg_jobs.py',
    '../tools/recovered/unityfs.py',
    '../tools/recovered/persistent_calls.py',
    '../tools/recovered/engine_classes.py',
  ],
  baseFiles: {
    'game-pack.json': '../recovered/game-pack.json',
  },
  dirs: ['/py', '/base', '/base/cg', '/base/store', '/gamedata', OUT_DIR],
  initCode: 'import sys\nsys.path.insert(0, "/py")\nimport builder',
  missingHint: MISSING_HINT,
});

let packagesLoadedPromise = null;

async function pythonReady() {
  const py = await basePythonReady();
  packagesLoadedPromise ??= (async () => {
    const listingBytes = await downloadBytes('py/files.json', MISSING_HINT);
    const listing = JSON.parse(new TextDecoder().decode(listingBytes));
    for (const f of listing.files || []) {
      const bytes = await downloadBytes(`py/${f.path}`, MISSING_HINT);
      if (bytes.byteLength !== f.size) {
        throw new Error(`py/${f.path} changed size (${bytes.byteLength} != ${f.size}); reload the page and retry.`);
      }
      const got = await sha256Hex(bytes);
      if (got !== f.sha256) {
        throw new Error(`py/${f.path} SHA-256 mismatch (${got.slice(0, 12)}... != ${f.sha256.slice(0, 12)}...); reload the page and retry.`);
      }
      if (f.path === 'packages.zip') {
        py.unpackArchive(bytes, 'zip', { extractDir: '/py' });
      }
    }
  })().catch((e) => {
    packagesLoadedPromise = null;
    throw e;
  });
  await packagesLoadedPromise;
  return py;
}

async function sha256Hex(bytes) {
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

async function fetchVerifiedBaseFiles(py, expectedBase) {
  if (!expectedBase || !expectedBase.files || !expectedBase.radicalSources) {
    throw new Error('Missing pinned base-manifest identity; reload the page and try again.');
  }
  const cgFiles = Object.keys(expectedBase.files)
    .filter((rel) => rel === 'cg/cg-programs.txt' || (rel.startsWith('cg/') && rel.endsWith('.cg')))
    .sort();
  if (!cgFiles.includes('cg/cg-programs.txt')) {
    throw new Error('base-manifest.json is missing cg/cg-programs.txt; re-stage the site.');
  }
  py.runPython('import shutil\nshutil.rmtree("/base/cg", ignore_errors=True)');
  py.FS.mkdirTree('/base/cg');
  for (const rel of [...VERIFIED_BASE_FILES, ...cgFiles]) {
    const spec = expectedBase.files[rel];
    if (!spec || typeof spec.size !== 'number' || typeof spec.sha256 !== 'string') {
      throw new Error(`base-manifest.json is missing ${rel}; re-stage the site.`);
    }
    const bytes = await downloadBytes(`base/${rel}`, MISSING_HINT);
    if (bytes.byteLength !== spec.size) {
      throw new Error(`base/${rel} changed size (${bytes.byteLength} != ${spec.size}); reload the page and retry.`);
    }
    const got = await sha256Hex(bytes);
    if (got !== spec.sha256) {
      throw new Error(`base/${rel} SHA-256 changed (${got.slice(0, 12)}... != ${spec.sha256.slice(0, 12)}...); reload the page and retry.`);
    }
    const dst = `/base/${rel}`;
    const slash = dst.lastIndexOf('/');
    if (slash > 0) py.FS.mkdirTree(dst.slice(0, slash));
    py.FS.writeFile(dst, bytes);
  }
}

async function fetchSteamStoreArt(py) {
  // Best-effort CORS fetch of Steam store art (hero + logo) so browser-built VPKs match CLI LiveArea parity.
  // Zero store art is hosted on GitHub; if offline or blocked, t2d_livearea falls back to in-game title art.
  for (const [localName, remoteName] of STEAM_STORE_ART) {
    const dst = `/base/store/${localName}`;
    try {
      py.FS.unlink(dst);
    } catch {
      // ignore if absent
    }
    let fetched = null;
    for (const base of STEAM_STORE_CDNS) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 15000);
      try {
        const resp = await fetch(base + remoteName, { mode: 'cors', signal: controller.signal });
        if (resp.ok) {
          fetched = new Uint8Array(await resp.arrayBuffer());
          break;
        }
      } catch {
        // try next CDN or fall back
      } finally {
        clearTimeout(timer);
      }
    }
    if (fetched && fetched.byteLength > 0) {
      py.FS.writeFile(dst, fetched);
    } else {
      self.postMessage({
        event: 'line',
        text: `note: could not fetch Steam store art ${localName}; falling back to in-game LiveArea art`,
      });
    }
  }
}

let verifiedBuild = null;
let mountedPaths = null;

function mountDataTree(py, dataFiles) {
  // Mount the full _Data tree (including Resources/unity default resources & unity_builtin_extra)
  // read-only at /gamedata via WORKERFS for persistent_calls, engine_classes, and cg-jobs.bin generation.
  try {
    py.FS.unmount('/gamedata');
  } catch {
    // ignore if not mounted
  }
  py.FS.mkdirTree('/gamedata');
  py.FS.mount(
    py.FS.filesystems.WORKERFS,
    { blobs: dataFiles.map(({ relPath, file }) => ({ name: relPath, data: file })) },
    '/gamedata',
  );
}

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

  async scanData(dataFiles) {
    const py = await pythonReady();
    mountDataTree(py, dataFiles);
    try {
      const res = py.globals.get('builder')
        .scan_data('/gamedata')
        .toJs({ dict_converter: Object.fromEntries });
      const pc = new Uint8Array(res.persistent_calls);
      const ec = new Uint8Array(res.engine_classes);
      const pcBuf = pc.buffer.slice(pc.byteOffset, pc.byteOffset + pc.byteLength);
      const ecBuf = ec.buffer.slice(ec.byteOffset, ec.byteOffset + ec.byteLength);
      return {
        persistentCalls: pcBuf,
        engineClasses: ecBuf,
        targets: res.targets,
        classes: res.classes,
        transfer: [pcBuf, ecBuf],
      };
    } finally {
      try { py.FS.unmount('/gamedata'); } catch { /* ignore */ }
    }
  },

  async build({ expectedBase, frametableJson, dataFiles }) {
    if (!verifiedBuild || !mountedPaths) {
      throw new Error('Select and verify the game folder first.');
    }
    if (!frametableJson || frametableJson.byteLength === 0) {
      throw new Error('Missing client-extracted frametable.json from browser AOT stage.');
    }
    if (!Array.isArray(dataFiles) || dataFiles.length === 0) {
      throw new Error('Missing mounted game data files for first-launch shader job generation.');
    }
    const py = await pythonReady();
    // Write client-computed frametable.json (and remove any stale .gz copy)
    try { py.FS.unlink('/base/frametable.json.gz'); } catch { /* ignore */ }
    py.FS.writeFile('/base/frametable.json', new Uint8Array(frametableJson));

    // Fetch and verify open-source T2D metadata (scenes.json, passes.json, builtin-cg.json, cg/*) against base-manifest.json
    await fetchVerifiedBaseFiles(py, expectedBase);
    await fetchSteamStoreArt(py);
    mountDataTree(py, dataFiles);
    let summary;
    try {
      summary = py.globals.get('builder')
        .build(
          mountedPaths.resourcesAssets,
          '/base',
          OUT_DIR,
          verifiedBuild,
          (text) => self.postMessage({ event: 'line', text }),
          (fraction, text) => self.postMessage({ event: 'step', fraction, text }),
          256,
          1,
          8,
          0.5,
          'lz4',
          'groups',
          expectedBase.radicalSources,
          '/gamedata',
        )
        .toJs({ dict_converter: Object.fromEntries });
    } finally {
      try { py.FS.unmount('/gamedata'); } catch { /* ignore */ }
    }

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
    return {
      summary,
      artifacts,
      baseIdentity: {
        radicalSources: expectedBase.radicalSources,
      },
      transfer,
    };
  },
});
