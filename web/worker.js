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
];
const VERIFIED_BASE_FILES = ['frametable.json.gz', 'scenes.json', 'passes.json'];
const STEAM_APP_ID = 1718460;
const STEAM_STORE_CDNS = [
  `https://cdn.akamai.steamstatic.com/steam/apps/${STEAM_APP_ID}/`,
  `https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/${STEAM_APP_ID}/`,
];
const STEAM_STORE_ART = [
  ['hero_2x.jpg', 'library_hero_2x.jpg'],
  ['logo_2x.png', 'logo_2x.png'],
  ['library.jpg', 'library_600x900_2x.jpg'],
];
const MISSING_HINT = 'Run python -I scripts/vita/stage_web.py first.';

const pythonReady = createPyodideRunner({
  loadPyodide,
  packages: ['lz4', 'numpy', 'pillow', 'xxhash'],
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
  ],
  baseFiles: {
    'game-pack.json': '../recovered/game-pack.json',
  },
  dirs: ['/py', '/base', '/base/store', OUT_DIR],
  initCode: 'import sys\nsys.path.insert(0, "/py")\nimport builder',
  missingHint: MISSING_HINT,
});

async function sha256Hex(bytes) {
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

async function fetchVerifiedBaseFiles(py, expectedBase) {
  if (!expectedBase || !expectedBase.files || !expectedBase.radicalSources) {
    throw new Error('Missing pinned base-manifest identity; reload the page and try again.');
  }
  for (const rel of VERIFIED_BASE_FILES) {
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
    py.FS.writeFile(`/base/${rel}`, bytes);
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

  async build(expectedBase) {
    if (!verifiedBuild || !mountedPaths) {
      throw new Error('Select and verify the game folder first.');
    }
    const py = await pythonReady();
    // Always fetch and verify T2D metadata against the pinned base-manifest snapshot for this build.
    await fetchVerifiedBaseFiles(py, expectedBase);
    await fetchSteamStoreArt(py);
    const summary = py.globals.get('builder')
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
    return {
      summary,
      artifacts,
      baseIdentity: {
        vpkSha256: expectedBase.vpkSha256,
        radicalSources: expectedBase.radicalSources,
      },
      transfer,
    };
  },
});
