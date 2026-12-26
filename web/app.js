// Terminator 2D: NO FATE PS Vita browser builder (Chrome / Chromium File System Access API).
// 100% open-source, zero-encryption browser AOT pipeline:
//   GameAssembly.dll + global-metadata.dat -> .NET 11 WASM (Rewind + Frametable + InControl + Repairs + dn2cpp)
//   -> llvm.wasm + Prebuilt Engine SDK -> vita-elf-create.wasm -> relpack.js -> fself.js -> eboot.bin
//   -> Pyodide RGBA 4444 texture pack + LiveArea + TROPHY.TRP -> ZipStreamWriter -> Terminator2D.vpk
import { ZipStreamWriter } from './zip_stream.js';

const el = typeof document !== 'undefined'
  ? Object.fromEntries([...document.querySelectorAll('[id]')].map((node) => [node.id, node]))
  : {};

const DATA_DIR_NAME = 'Terminator 2D NO FATE_Data';
const EXCLUDED_DATA_DIRS = new Set(['il2cpp_data', 'plugins']);
const REQUIRED_DATA_FILES = [
  'globalgamemanagers',
  'level0',
  'resources.assets',
  'resources.resource',
  'sharedassets0.assets',
  'Resources/unity default resources',
  'Resources/unity_builtin_extra',
];

// Open-source base files staged by scripts/vita/stage_web.py (format 3, aot_mode: "browser").
// eboot.bin and frametable.json are NEVER hosted: both are built client-side in the browser.
const CORE_BASE_VPK_ENTRIES = [
  ['sce_sys/param.sfo', 'param.sfo'],
  ['sce_sys/livearea/contents/template.xml', 'template.xml'],
  ['radical-game.txt', 'radical-game.txt'],
  ['typetrees/6000.0.60f1.bin', 'typetrees/6000.0.60f1.bin'],
  ['typetrees/6000.0.51f1.bin', 'typetrees/6000.0.51f1.bin'],
];

const REQUIRED_AOT_FILES = [
  'aot/sources.tar.gz',
  'aot/unity-6000.tar.gz',
  'aot/bcl-win-11.tar.gz',
  'aot/headers.tar.gz',
  'aot/sdk.tar.gz',
  'aot/llvm.wasm.gz',
  'aot/vita-elf-create.wasm',
];

const WORKER_BASE_FILES = ['scenes.json', 'passes.json', 'builtin-cg.json'];

const ALLOWED_EXACT_BASE_PATHS = new Set([
  'param.sfo',
  'template.xml',
  'radical-game.txt',
  'version.txt',
  'game-pack.json',
  'scenes.json',
  'passes.json',
  'builtin-cg.json',
  'cg/cg-programs.txt',
  'typetrees/6000.0.60f1.bin',
  'typetrees/6000.0.51f1.bin',
  ...REQUIRED_AOT_FILES,
]);

const FORBIDDEN_BASENAMES = new Set([
  'eboot.bin',
  'eboot.bin.enc',
  'frametable.json',
  'frametable.json.gz',
  'global-metadata.dat',
  'mscorlib.dll-resources.dat',
  'shader-cache.bin',
  'shader-cache.bin.enc',
  'cg-jobs.bin',
  'cg-jobs.bin.enc',
  'plan.json',
]);

const GENERATED_VPK_ENTRIES = [
  ['sce_sys/icon0.png', 'icon0.png'],
  ['sce_sys/pic0.png', 'pic0.png'],
  ['sce_sys/livearea/contents/bg0.png', 'bg0.png'],
  ['sce_sys/livearea/contents/startup.png', 'startup.png'],
  ['sce_sys/trophy/TNFR00001_00/TROPHY.TRP', 'TROPHY.TRP'],
  ['texture-pack-f8/manifest.bin', 'manifest.bin'],
  ['texture-pack-f8/pages.bin', 'pages.bin'],
  ['cg-jobs.bin', 'cg-jobs.bin'],
];

const CHROMIUM_SUPPORTED = typeof window !== 'undefined' && typeof window.showSaveFilePicker === 'function';

const ui = {
  state: CHROMIUM_SUPPORTED ? 'idle' : 'unsupported',
  note: CHROMIUM_SUPPORTED
    ? null
    : ['err', 'This builder needs desktop Chrome, Edge, or another Chromium browser to stream the 600 MB VPK to disk.'],
  step: [0, ''],
  started: 0,
  dataFiles: null,
  baseManifest: null,
  ebootBytes: null,
  artifacts: null,
  summary: null,
  log: [],
};

const MB = (bytes) => `${(bytes / 1048576).toFixed(bytes >= 100 * 1048576 ? 0 : 1)} MB`;

function clock(ms) {
  const t = Math.max(0, Math.floor(ms / 1000));
  const mm = String(Math.floor(t / 60) % 60).padStart(2, '0');
  const ss = String(t % 60).padStart(2, '0');
  return `${Math.floor(t / 3600)}:${mm}:${ss}`;
}

function accepting() {
  return ['idle', 'rejected', 'failed', 'saved'].includes(ui.state);
}

function setNote(node, value) {
  node.hidden = !value;
  if (value) {
    node.classList.toggle('err', value[0] === 'err');
    if (node.textContent !== value[1]) node.textContent = value[1];
  }
}

function renderProgress() {
  el.meter.value = ui.step[0];
  el.step.textContent = ui.step[1];
  const percent = Math.floor(el.meter.value * 100);
  el.counter.textContent = `${percent}% · ${clock(Date.now() - ui.started)}`;
}

function render() {
  const { state } = ui;
  const working = state === 'building' || state === 'saving';
  const icon = working ? 'favicon-rec.svg?v=7' : 'favicon.svg?v=7';
  if (!el.favicon.href.endsWith(icon)) el.favicon.href = icon;

  el.heading.textContent = {
    unsupported: 'Open in a desktop browser',
    idle: 'Build your VPK',
    scanning: 'Checking game files',
    rejected: 'Check your game folder',
    building: 'Building your VPK',
    ready: 'Ready to save',
    saving: 'Saving your VPK',
    saved: 'VPK saved',
    failed: 'Build failed',
  }[state];
  el.hint.hidden = state !== 'idle';
  setNote(el.status, ui.note);

  el.drop.hidden = !accepting();
  el['drop-label'].textContent = state === 'saved' ? 'Select another folder' : 'Select game folder';
  el['drag-hint'].hidden = !accepting() || state === 'saved';
  el.save.hidden = state !== 'ready' && state !== 'saved';
  el['save-label'].textContent = state === 'saved' ? 'Save another copy' : 'Save VPK';

  el.progress.hidden = !working;
  if (working) renderProgress();

  el['log-box'].hidden = ui.log.length === 0;
  el.log.textContent = ui.log.join('\n');
}

// --- Pyodide worker bridge ---------------------------------------------------------------------------------------

let worker = null;
const waiting = new Map();
let lastId = 0;

function onWorkerMessage({ data }) {
  if (data.event === 'line') {
    ui.log.push(data.text);
  } else if (data.event === 'step') {
    ui.step = [0.55 + 0.45 * data.fraction, data.text];
  } else {
    const entry = waiting.get(data.id);
    waiting.delete(data.id);
    if ('failure' in data) entry.reject(new Error(data.failure));
    else entry.resolve(data.result);
    return;
  }
  render();
}

function onWorkerCrash(event) {
  const reason = `The builder worker stopped (${event.message || 'no details'}). Close other tabs and try again.`;
  for (const { reject } of waiting.values()) reject(new Error(reason));
  waiting.clear();
  if (worker) worker.terminate();
  worker = null;
}

function callPy(fn, args, transfer = []) {
  if (!worker) {
    worker = new Worker('worker.js?v=7', { type: 'module' });
    worker.addEventListener('message', onWorkerMessage);
    worker.addEventListener('error', onWorkerCrash);
  }
  const id = ++lastId;
  return new Promise((resolve, reject) => {
    waiting.set(id, { resolve, reject });
    worker.postMessage({ id, fn, args }, transfer);
  });
}

// --- AOT worker bridge (always terminated after every build so MEMFS / static state never leaks) -----------------

let aotWorker = null;
const aotWaiting = new Map();
let aotLastId = 0;

function terminateAotWorker(reason = null) {
  if (aotWorker) {
    try { aotWorker.terminate(); } catch { /* ignore */ }
    aotWorker = null;
  }
  if (reason && aotWaiting.size > 0) {
    for (const { reject } of aotWaiting.values()) reject(new Error(reason));
    aotWaiting.clear();
  }
}

function onAotMessage({ data }) {
  if (data.event === 'line') {
    ui.log.push(data.text);
  } else if (data.event === 'step') {
    ui.step = [0.02 + 0.53 * data.fraction, data.text];
  } else {
    const entry = aotWaiting.get(data.id);
    aotWaiting.delete(data.id);
    if ('failure' in data) entry.reject(new Error(data.failure));
    else entry.resolve(data.result);
    return;
  }
  render();
}

function callAot(fn, payload, transfer = []) {
  terminateAotWorker('Replaced by a new AOT build');
  aotWorker = new Worker('aot_t2d_worker.js?v=7', { type: 'module' });
  aotWorker.addEventListener('message', onAotMessage);
  aotWorker.addEventListener('error', (event) => {
    terminateAotWorker(`The AOT compiler worker stopped (${event.message || 'no details'}). Close other tabs and try again.`);
  });
  const id = ++aotLastId;
  return new Promise((resolve, reject) => {
    aotWaiting.set(id, { resolve, reject });
    aotWorker.postMessage({ id, fn, args: [payload] }, transfer);
  });
}

// --- folder scanning ---------------------------------------------------------------------------------------------

function scanFileEntries(rootName, fileEntries) {
  const byLower = new Map();
  for (const entry of fileEntries) {
    byLower.set(entry.relPath.toLowerCase(), entry);
  }

  const binaryEntry = byLower.get('gameassembly.dll');
  if (!binaryEntry) {
    if (byLower.has('globalgamemanagers')) {
      throw new Error('You selected the inner "_Data" folder. Please select the parent "Terminator 2D NO FATE" folder instead.');
    }
    throw new Error('GameAssembly.dll not found. Select your Steam "Terminator 2D NO FATE" folder.');
  }

  const dataDirs = new Map();
  for (const { relPath } of fileEntries) {
    const slash = relPath.indexOf('/');
    if (slash <= 0) continue;
    const top = relPath.slice(0, slash);
    if (top.toLowerCase().endsWith('_data')) {
      dataDirs.set(top.toLowerCase(), top);
    }
  }
  let dataDir = dataDirs.get(DATA_DIR_NAME.toLowerCase());
  if (!dataDir && dataDirs.size === 1) {
    dataDir = [...dataDirs.values()][0];
  }
  if (!dataDir) {
    throw new Error(`Could not find "${DATA_DIR_NAME}" inside "${rootName}".`);
  }

  const dataPrefixLower = `${dataDir.toLowerCase()}/`;
  const metaEntry = byLower.get(`${dataPrefixLower}il2cpp_data/metadata/global-metadata.dat`);
  if (!metaEntry) {
    throw new Error(`Missing ${dataDir}/il2cpp_data/Metadata/global-metadata.dat.`);
  }

  const dataFiles = [];
  const dataByLower = new Map();
  for (const { relPath, file } of fileEntries) {
    if (!relPath.toLowerCase().startsWith(dataPrefixLower)) continue;
    const inner = relPath.slice(dataDir.length + 1);
    const firstSeg = inner.split('/', 1)[0].toLowerCase();
    if (EXCLUDED_DATA_DIRS.has(firstSeg)) continue;
    const item = { relPath: inner, file };
    dataFiles.push(item);
    dataByLower.set(inner.toLowerCase(), item);
  }
  dataFiles.sort((a, b) => a.relPath.localeCompare(b.relPath));

  const missing = REQUIRED_DATA_FILES.filter((p) => !dataByLower.has(p.toLowerCase()));
  if (missing.length) {
    throw new Error(`Incomplete game data folder (missing ${missing.slice(0, 3).join(', ')}).`);
  }

  return {
    binary: binaryEntry.file,
    metadata: metaEntry.file,
    resourcesAssets: dataByLower.get('resources.assets').file,
    dataFiles,
  };
}

function entriesFromFileList(fileList) {
  const files = [...fileList];
  if (!files.length) return null;
  const firstRel = (files[0].webkitRelativePath || files[0].name).replace(/\\/g, '/');
  const rootName = firstRel.includes('/') ? firstRel.split('/', 1)[0] : 'selected folder';
  const entries = [];
  for (const file of files) {
    const raw = (file.webkitRelativePath || file.name).replace(/\\/g, '/');
    const slash = raw.indexOf('/');
    const relPath = slash >= 0 ? raw.slice(slash + 1) : raw;
    if (relPath) entries.push({ relPath, file });
  }
  return { rootName, entries };
}

function readAllDirEntries(dirReader) {
  return new Promise((resolve, reject) => {
    const out = [];
    function next() {
      dirReader.readEntries((batch) => {
        if (!batch.length) resolve(out);
        else {
          out.push(...batch);
          next();
        }
      }, reject);
    }
    next();
  });
}

function entryToFile(fileEntry) {
  return new Promise((resolve, reject) => fileEntry.file(resolve, reject));
}

async function walkDroppedDir(dirEntry, prefix, out) {
  const children = await readAllDirEntries(dirEntry.createReader());
  for (const child of children) {
    const relPath = prefix ? `${prefix}/${child.name}` : child.name;
    if (child.isDirectory) {
      await walkDroppedDir(child, relPath, out);
    } else if (child.isFile) {
      out.push({ relPath, file: await entryToFile(child) });
    }
  }
}

async function sha256Hex(bytes) {
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

const SHA256_RE = /^[0-9a-f]{64}$/;
const SAFE_PATH_RE = /^[A-Za-z0-9_.-]+(\/[A-Za-z0-9_.-]+)*$/;
const FLAT_CG_RE = /^cg\/[A-Za-z0-9_.-]+\.cg$/;
const FLAT_FW_RE = /^aot\/t2d-aot-wasm\/_framework\/[A-Za-z0-9_.-]+\.(?:js|wasm)$/;

export function parseDeclaredCgPrograms(text) {
  const declared = new Set();
  const seenPrograms = new Set();
  let sawHeader = false;
  for (const rawLine of String(text || '').replace(/\r\n/g, '\n').split('\n')) {
    if (!rawLine || rawLine.startsWith('#')) continue;
    if (!sawHeader) {
      if (rawLine !== 'radical-cg-programs 1') {
        throw new Error(`Invalid cg/cg-programs.txt header: ${rawLine}`);
      }
      sawHeader = true;
      continue;
    }
    const cols = rawLine.split('\t');
    if ((cols.length !== 6 && cols.length !== 7) || cols[0] !== 'program') {
      throw new Error(`Malformed cg/cg-programs.txt row: ${rawLine}`);
    }
    const shader = cols[1];
    const passStr = cols[2];
    const kwsStr = cols[3];
    if (!shader || shader.length > 256 || shader !== shader.trim()) {
      throw new Error(`Invalid shader name in cg/cg-programs.txt: ${shader}`);
    }
    if (!/^(?:0|[1-9][0-9]{0,2})$/.test(passStr) || Number(passStr) > 255) {
      throw new Error(`Invalid pass index in cg/cg-programs.txt: ${passStr}`);
    }
    let kwKey = '-';
    if (kwsStr !== '-') {
      const kws = kwsStr.split(' ');
      if (kws.some((k) => !/^[A-Za-z0-9_]{1,128}$/.test(k)) || new Set(kws).size !== kws.length) {
        throw new Error(`Invalid keywords in cg/cg-programs.txt: ${kwsStr}`);
      }
      kwKey = [...kws].sort().join(' ');
    }
    const progKey = `${shader}\0${Number(passStr)}\0${kwKey}`;
    if (seenPrograms.has(progKey)) {
      throw new Error(`Duplicate program declaration in cg/cg-programs.txt: ${shader} pass ${passStr}`);
    }
    seenPrograms.add(progKey);
    for (const fname of [cols[4], cols[5]]) {
      const rel = `cg/${fname}`;
      if (!FLAT_CG_RE.test(rel)) {
        throw new Error(`Unsafe shader filename in cg/cg-programs.txt: ${fname}`);
      }
      declared.add(rel);
    }
  }
  if (!sawHeader) throw new Error('cg/cg-programs.txt is missing header "radical-cg-programs 1"');
  if (seenPrograms.size === 0) throw new Error('cg/cg-programs.txt declares zero shader programs');
  return declared;
}

export function readOpenBaseManifest(manifest) {
  const prov = manifest && manifest.provenance;
  if (!manifest || manifest.format !== 3 || manifest.aot_mode !== 'browser') {
    throw new Error('base/base-manifest.json must be format 3 with aot_mode="browser".');
  }
  if (manifest.encryption) {
    throw new Error('base/base-manifest.json must not declare encrypted assets.');
  }
  if (manifest.aot_backend !== 'dn2cpp') {
    throw new Error(`base/base-manifest.json must declare aot_backend="dn2cpp", got ${manifest.aot_backend}.`);
  }
  if (manifest.title_id !== 'TNFR00001') {
    throw new Error(`base/base-manifest.json has unexpected title_id "${manifest.title_id}".`);
  }
  if (!prov || typeof prov.radical_sources !== 'string' || !SHA256_RE.test(prov.radical_sources)) {
    throw new Error('base/base-manifest.json is missing provenance.radical_sources.');
  }
  const tc = manifest.aot_toolchain;
  const uncomp = tc && tc.llvm_uncompressed;
  if (!uncomp || !Number.isSafeInteger(uncomp.size) || uncomp.size <= 0
    || typeof uncomp.sha256 !== 'string' || !SHA256_RE.test(uncomp.sha256)) {
    throw new Error('base/base-manifest.json is missing a valid aot_toolchain.llvm_uncompressed digest.');
  }
  if (!Array.isArray(manifest.files) || manifest.files.length === 0) {
    throw new Error('base/base-manifest.json has no files list.');
  }

  const files = {};
  const seenLower = new Set();
  for (const entry of manifest.files) {
    if (!entry || typeof entry.path !== 'string' || !Number.isSafeInteger(entry.size) || entry.size < 0
      || typeof entry.sha256 !== 'string' || !SHA256_RE.test(entry.sha256)) {
      throw new Error('base/base-manifest.json contains a malformed file entry.');
    }
    if (entry.encrypted) {
      throw new Error(`base/base-manifest.json must not contain encrypted entry ${entry.path}.`);
    }
    const rel = entry.path;
    if (!SAFE_PATH_RE.test(rel) || rel.split('/').some((seg) => seg === '.' || seg === '..')) {
      throw new Error(`base/base-manifest.json has unsafe path ${rel}.`);
    }
    const lower = rel.toLowerCase();
    if (seenLower.has(lower)) {
      throw new Error(`base/base-manifest.json has duplicate path ${rel}.`);
    }
    seenLower.add(lower);
    const baseName = lower.split('/').pop();
    if (lower.endsWith('.enc') || lower.startsWith('il2cpp_data/') || FORBIDDEN_BASENAMES.has(baseName)) {
      throw new Error(`base/base-manifest.json contains forbidden game-derived path ${rel}.`);
    }
    if (!ALLOWED_EXACT_BASE_PATHS.has(rel) && !FLAT_CG_RE.test(rel) && !FLAT_FW_RE.test(rel)) {
      throw new Error(`base/base-manifest.json contains unlisted path ${rel}.`);
    }
    files[rel] = { size: entry.size, sha256: entry.sha256 };
  }

  for (const rel of [...ALLOWED_EXACT_BASE_PATHS]) {
    if (!files[rel]) throw new Error(`base/base-manifest.json doesn't list required ${rel}.`);
  }
  if (!files['aot/t2d-aot-wasm/_framework/dotnet.js']) {
    throw new Error('base/base-manifest.json is missing aot/t2d-aot-wasm/_framework/dotnet.js.');
  }

  const cgEntries = Object.keys(files).filter((p) => p.startsWith('cg/')).sort().map((p) => [p, p]);
  const vpkEntries = [...CORE_BASE_VPK_ENTRIES, ...cgEntries];
  return {
    aotBackend: 'dn2cpp',
    aotToolchain: tc,
    vpkEntries,
    titleId: manifest.title_id,
    radicalSources: prov.radical_sources,
    files,
  };
}

async function loadPinnedBaseManifest() {
  const res = await fetch('base/base-manifest.json', { cache: 'no-cache' });
  if (!res.ok) {
    throw new Error(
      `Open-source Vita base manifest is missing (base/base-manifest.json HTTP ${res.status}). `
      + 'Stage the site with: python -I scripts/vita/stage_web.py --stage-open-base',
    );
  }
  let manifest;
  try {
    manifest = await res.json();
  } catch (e) {
    throw new Error(`Invalid base/base-manifest.json: ${e.message}`);
  }
  return readOpenBaseManifest(manifest);
}

// --- build & save actions ----------------------------------------------------------------------------------------

async function startFromEntries(rootName, fileEntries) {
  if (!fileEntries || !fileEntries.length || !accepting()) return;
  Object.assign(ui, {
    state: 'scanning',
    note: ['', `Scanning "${rootName}". The first build downloads open-source AOT tools and Pyodide.`],
    step: [0, ''],
    dataFiles: null,
    baseManifest: null,
    ebootBytes: null,
    artifacts: null,
    summary: null,
    log: [],
  });
  render();

  let scanned;
  let pinnedBase;
  try {
    pinnedBase = await loadPinnedBaseManifest();
    scanned = scanFileEntries(rootName, fileEntries);
  } catch (e) {
    Object.assign(ui, { state: 'rejected', note: ['err', e.message] });
    render();
    return;
  }

  const dataTotal = scanned.dataFiles.reduce((acc, f) => acc + f.file.size, 0);
  ui.log.push(`Base manifest: ${pinnedBase.titleId} · browser dn2cpp AOT (zero encryption, Radical ${pinnedBase.radicalSources.slice(0, 12)}...)`);
  ui.log.push(`Folder "${rootName}": ${scanned.dataFiles.length} data files (${MB(dataTotal)})`);
  ui.note = ['', 'Verifying Steam build SHA-256...'];
  render();

  let verdict;
  try {
    verdict = await callPy('check', [{
      binary: scanned.binary,
      metadata: scanned.metadata,
      resourcesAssets: scanned.resourcesAssets,
    }]);
  } catch (e) {
    verdict = { ok: false, error: e.message };
  }
  if (!verdict.ok) {
    Object.assign(ui, { state: 'rejected', note: ['err', verdict.error] });
    render();
    return;
  }

  ui.dataFiles = scanned.dataFiles;
  ui.baseManifest = pinnedBase;
  ui.log.push(`Verified ${verdict.build} (GameAssembly.dll ${verdict.binary_sha256.slice(0, 12)}...)`);

  Object.assign(ui, {
    state: 'building',
    note: ['ok', `${verdict.build} verified. Keep this tab open while eboot.bin is compiled and textures are repacked.`],
    step: [0.02, 'Scanning Unity scene metadata'],
    started: Date.now(),
  });
  const tick = setInterval(renderProgress, 250);
  render();

  try {
    // 1. Scan persistent-calls.tsv + engine-classes.txt from user's _Data/
    const scanRes = await callPy('scanData', [scanned.dataFiles]);
    ui.log.push(`Scanned data: ${scanRes.targets} persistent calls, ${scanRes.classes} native engine classes`);

    // 2. Compile eboot.bin + extract frametable.json in the browser AOT worker (terminated in finally)
    const [binBuf, metaBuf] = await Promise.all([
      scanned.binary.arrayBuffer(),
      scanned.metadata.arrayBuffer(),
    ]);
    let aotRes;
    try {
      aotRes = await callAot(
        'buildEboot',
        {
          baseFolder: 'base',
          filesMap: pinnedBase.files,
          aotSpec: pinnedBase.aotToolchain,
          gameBinary: binBuf,
          metadata: metaBuf,
          persistentCalls: scanRes.persistentCalls,
          engineClasses: scanRes.engineClasses,
        },
        [binBuf, metaBuf, scanRes.persistentCalls, scanRes.engineClasses],
      );
    } finally {
      terminateAotWorker();
    }

    ui.ebootBytes = new Uint8Array(aotRes.eboot);

    // 3. Repack RGBA 4444 textures, draw LiveArea art, pack TROPHY.TRP, and build first-launch cg-jobs.bin
    const { summary, artifacts, baseIdentity } = await callPy(
      'build',
      [{ expectedBase: pinnedBase, frametableJson: aotRes.frametableJson, dataFiles: scanned.dataFiles }],
      [aotRes.frametableJson],
    );
    if (!baseIdentity || baseIdentity.radicalSources !== pinnedBase.radicalSources) {
      throw new Error('Worker build identity does not match the pinned base manifest.');
    }
    const converted = {};
    for (const [name, buf] of Object.entries(artifacts)) {
      converted[name] = new Uint8Array(buf);
    }
    ui.artifacts = converted;
    ui.summary = summary;
    const baseTotal = pinnedBase.vpkEntries.reduce((acc, [, rel]) => acc + pinnedBase.files[rel].size, 0);
    const estBytes = dataTotal + ui.ebootBytes.byteLength + summary.pages_bytes + summary.manifest_bytes
      + (summary.trophy_bytes || 0) + (summary.cg_jobs_bytes || 0) + baseTotal;
    ui.log.push(`Texture pack verified (${summary.pages} pages, ${summary.rects} frames)`);
    if (summary.cg_jobs) {
      ui.log.push(`First-launch shader jobs ready (${summary.cg_jobs} jobs, ${MB(summary.cg_jobs_bytes || 0)})`);
    }
    Object.assign(ui, {
      state: 'ready',
      step: [1, 'VPK ready'],
      note: ['ok', `Terminator2D.vpk · About ${MB(estBytes)}`],
    });
  } catch (e) {
    Object.assign(ui, {
      state: 'failed',
      note: ['err', `${e.message} Select the game folder again to retry.`],
    });
  } finally {
    clearInterval(tick);
    render();
  }
}

async function fetchVerifiedBase(relPath, pinnedBase) {
  const spec = pinnedBase.files[relPath];
  if (!spec) throw new Error(`base-manifest.json does not list ${relPath}.`);
  const url = `base/${relPath}`;
  const res = await fetch(url, { cache: 'no-cache' });
  if (!res.ok) throw new Error(`Could not fetch ${url} (HTTP ${res.status}).`);
  const bytes = new Uint8Array(await res.arrayBuffer());
  if (bytes.byteLength !== spec.size) {
    throw new Error(`${url} changed on the server (${bytes.byteLength} != ${spec.size} bytes). Reload the page and rebuild.`);
  }
  const got = await sha256Hex(bytes);
  if (got !== spec.sha256) {
    throw new Error(`${url} SHA-256 mismatch (${got.slice(0, 12)}... != ${spec.sha256.slice(0, 12)}...). Reload the page and rebuild.`);
  }
  return bytes;
}

async function saveVpk() {
  if (!ui.ebootBytes || !ui.artifacts || !ui.dataFiles || !ui.baseManifest || ui.state === 'saving') return;
  let fileHandle;
  try {
    fileHandle = await window.showSaveFilePicker({
      suggestedName: 'Terminator2D.vpk',
      types: [{ description: 'PS Vita Package (.vpk)', accept: { 'application/octet-stream': ['.vpk'] } }],
    });
  } catch (e) {
    if (e && e.name === 'AbortError') return;
    Object.assign(ui, { note: ['err', `Could not open save dialog: ${e.message}`] });
    render();
    return;
  }

  Object.assign(ui, {
    state: 'saving',
    step: [0, 'Verifying open-source base files'],
    note: ['', `Writing ${fileHandle.name} to disk…`],
    started: Date.now(),
  });
  const tick = setInterval(renderProgress, 250);
  render();

  let writable = null;
  try {
    // Verify cg/ manifest files match cg/cg-programs.txt strictly before writing anything to the VPK.
    const cgManifestBytes = await fetchVerifiedBase('cg/cg-programs.txt', ui.baseManifest);
    const declaredCg = parseDeclaredCgPrograms(new TextDecoder('utf-8').decode(cgManifestBytes));
    const baseCgFiles = ui.baseManifest.vpkEntries.map(([, rel]) => rel).filter((r) => r.startsWith('cg/') && r !== 'cg/cg-programs.txt');
    for (const rel of baseCgFiles) {
      if (!declaredCg.has(rel)) {
        throw new Error(`base-manifest.json contains undeclared shader file ${rel}`);
      }
    }
    for (const rel of declaredCg) {
      if (!ui.baseManifest.files[rel]) {
        throw new Error(`base-manifest.json is missing declared shader file ${rel}`);
      }
    }

    const seenPaths = new Set();
    const reserve = (dst) => {
      const k = dst.toLowerCase();
      if (seenPaths.has(k)) throw new Error(`Duplicate VPK entry path: ${dst}`);
      seenPaths.add(k);
    };

    writable = await fileHandle.createWritable();
    const zip = new ZipStreamWriter(writable);

    // 1. Browser-compiled eboot.bin
    reserve('eboot.bin');
    await zip.addBytes('eboot.bin', ui.ebootBytes);

    // 2. Open-source base files, each size- and SHA-256-verified against the pinned baseManifest
    const baseEntries = ui.baseManifest.vpkEntries;
    for (let i = 0; i < baseEntries.length; i++) {
      const [dst, rel] = baseEntries[i];
      reserve(dst);
      ui.step = [0.02 + 0.08 * (i / baseEntries.length), `Adding ${dst}`];
      render();
      const bytes = rel === 'cg/cg-programs.txt' ? cgManifestBytes : await fetchVerifiedBase(rel, ui.baseManifest);
      await zip.addBytes(dst, bytes);
    }

    // 3. Generated texture pack, LiveArea art, TROPHY.TRP
    for (let i = 0; i < GENERATED_VPK_ENTRIES.length; i++) {
      const [dst, key] = GENERATED_VPK_ENTRIES[i];
      reserve(dst);
      ui.step = [0.10 + 0.08 * (i / GENERATED_VPK_ENTRIES.length), `Adding ${dst}`];
      render();
      await zip.addBytes(dst, ui.artifacts[key]);
    }

    // 4. Game data files streamed directly from the user's disk in 4 MiB chunks
    const totalDataBytes = ui.dataFiles.reduce((acc, f) => acc + f.file.size, 0);
    let processed = 0;
    let lastRender = 0;
    for (const { relPath, file } of ui.dataFiles) {
      const dst = `data/${relPath}`;
      reserve(dst);
      await zip.addBlob(dst, file, (_phase, n) => {
        processed += n;
        const now = performance.now();
        if (now - lastRender > 120) {
          lastRender = now;
          const frac = 0.18 + 0.80 * (processed / Math.max(1, totalDataBytes * 2));
          ui.step = [frac, `Streaming ${relPath}`];
          render();
        }
      });
    }

    ui.step = [0.99, 'Finalizing VPK'];
    render();
    const totalSize = await zip.finish();
    writable = null;

    ui.log.push(`Wrote ${fileHandle.name}: ${MB(totalSize)} (${zip.entries.length} entries)`);
    Object.assign(ui, {
      state: 'saved',
      step: [1, 'Done'],
      note: ['ok', `${fileHandle.name} saved (${MB(totalSize)}). Copy it to ux0:VPK/ and install in VitaShell. Install libshacccg.suprx before playing. The first launch prepares shaders.`],
    });
  } catch (e) {
    if (writable) {
      try { await writable.abort(); } catch { /* ignore */ }
    }
    Object.assign(ui, {
      state: 'ready',
      note: ['err', `Failed to write VPK: ${e.message}. Click Save again to retry.`],
    });
  } finally {
    clearInterval(tick);
    render();
  }
}

// --- event wiring (guarded for Node.js unit-test imports where document is absent) -------------------------------

if (typeof document !== 'undefined' && el.drop) {
  el.drop.addEventListener('click', () => {
    if (!accepting()) return;
    el['dir-input'].click();
  });

  el['dir-input'].addEventListener('change', async () => {
    const picked = entriesFromFileList(el['dir-input'].files);
    el['dir-input'].value = '';
    if (picked) await startFromEntries(picked.rootName, picked.entries);
  });

  el.save.addEventListener('click', () => { saveVpk(); });

  let dragDepth = 0;
  function setDragging(on) {
    document.body.classList.toggle('dragging', on);
  }

  document.addEventListener('dragenter', (e) => {
    if (!accepting() || ![...e.dataTransfer.types].includes('Files')) return;
    dragDepth += 1;
    setDragging(true);
  });

  document.addEventListener('dragleave', () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) setDragging(false);
  });

  document.addEventListener('dragover', (e) => e.preventDefault());

  document.addEventListener('drop', async (e) => {
    e.preventDefault();
    dragDepth = 0;
    setDragging(false);
    if (!accepting()) return;
    const item = [...(e.dataTransfer.items || [])].find((it) => it.kind === 'file');
    const entry = item && typeof item.webkitGetAsEntry === 'function' ? item.webkitGetAsEntry() : null;
    if (!entry || !entry.isDirectory) {
      Object.assign(ui, { state: 'rejected', note: ['err', 'Drop the "Terminator 2D NO FATE" folder itself, or click Select game folder.'] });
      render();
      return;
    }
    try {
      const collected = [];
      await walkDroppedDir(entry, '', collected);
      await startFromEntries(entry.name, collected);
    } catch (err) {
      Object.assign(ui, { state: 'rejected', note: ['err', err.message] });
      render();
    }
  });

  render();

  el.logo.decode().then(() => {
    el.logo.hidden = false;
    el['title-text'].hidden = true;
  }).catch(() => {});

  fetch('base/version.txt', { cache: 'no-cache' })
    .then((r) => (r.ok ? r.text() : ''))
    .then((v) => { if (v.trim()) el.version.textContent = v.trim(); })
    .catch(() => {});
}
