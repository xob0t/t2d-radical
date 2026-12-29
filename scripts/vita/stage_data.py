"""Copies the user's own T2D data, Radical's type-tree schemas and T2D's texture pack to the Vita host's emulated
ux0, for T2D's Vita build (scripts/vita/build.py) and Radical's Vita engine probes (Radical's
tools/vita-engine/emu.sh --data t2d). It replaces Radical's tools/vita-engine/stage_data.sh, which had no build
identity check.

    python -I scripts/vita/stage_data.py [--game "<T2D folder>"] [--schemas <radical>/work/typetrees] [--dry-run]
                                         [--console <host>]
                                         [--force] [--keep N] [--texture-pack <manifest> | --no-texture-pack]

First Radical's build identity check, as the recovered build makes it (Radical's tools/recovered/build.py check_game,
with this repo's game pack): GameAssembly.dll and global-metadata.dat must match a build the pack lists, by SHA-256. If
it fails, nothing is read or sent. Then Terminator 2D NO FATE_Data without il2cpp_data and Plugins (the engine-only
probes run no managed code; the Vita build's code is dn2cpp's C++, compiled into its VPK) goes where the game pack's vita.data says,
ux0:radical-data/t2d/Data (<root>/data/Vita3K/ux0/radical-data/t2d/Data on the Vita host), and the 6000.0.60f1 and
6000.0.51f1 schemas (the game's, and its built-in resources') to radical-data/typetrees. Every file is resolved, and
must be a regular file inside the data folder: a link or junction out of it stops the copy. --dry-run checks and
lists, and sends nothing.

The texture pack (docs/atlas-repack.md; Radical's docs/texture-pack.md): the manifest tools/atlas-repack/pack.py
wrote (work/texture-pack/rgba4444/manifest.bin by default) and the files it lists (its container, pages.bin), and
nothing else, go to the folder of the pack's vita.texture_pack (ux0:radical-data/t2d/texture-pack-f8), the manifest
under that path's file name. The game host opens it from there (radical-game.txt's texture_pack). The manifest is read once: the files to send are the ones those bytes list, the
SHA-256 of those bytes is what the manifest file must still have when it is sent (and on the Vita host), and the pack's
report.json must record that SHA-256 (manifest_sha256) and name the build the build identity check just passed. The manifest
must pass Radical's checks (its tools/texture-pack/manifest.py makes the engine's, and reads format 8 only), and be
the format its folder names: vita.texture_pack's folder is <name>-f<N> (texture-pack-f8), and only a format N manifest is published there, so a VPK
always finds a pack its host reads (docs/vita.md, "One folder per manifest format"). Each page is checked as Radical
checks it (Radical's verify_pack): each file a regular file in the manifest's folder, opened once, its size on that
handle the manifest's; each page's stored bytes (its range of the container) of the manifest's SHA-256;
and an LZ4 block decoded to exactly the page's texels. Each file is then sent with the SHA-256 of the very bytes its
pages were checked in, so a file changed since can't be sent. Otherwise nothing is sent: the pack is checked before the
data and the schemas go. --no-texture-pack leaves the staged pack as it is.

Where it writes: only inside radical-data/t2d/ (this port's; vita.data must be there) and radical-data/typetrees (the
schemas Radical's Vita host reads). Any other destination is refused, and so are two destinations of which one is the
other, is inside the other, or is in the other's version namespace (<dest>.v-..., <dest>.link-new): the game's data
and the texture pack can't replace each other. All of it is checked before anything is read or sent.

How it publishes: a staged folder is a link to a version folder, <dest>.v-<digest>, which is never changed once there.
A new version is unpacked into a folder of its own, checked file by file against the manifest sent with it (every
name, size and SHA-256, and no other file), and only then put in place by renaming a new link over the old one, so a
run never sees half of it. Each staging copies and verifies into a folder of its own (<version>.tmp-<random>); the
publish (the rename, the link and the cleanup) runs under a lock on the Vita host per destination (flock, held by
Radical's tools/recovered/vita.py remote_lock), so two publishes of one folder wait for each other, and a run can
take its hold while a new version uploads. The cleanup leaves other stagings' .tmp- folders alone. A destination
whose version record (.radical-stage) matches is not sent again; --force sends it anyway.

Versions a run uses: a run reads one version from start to end. scripts/vita/build.py --run takes a hold on the
texture pack before it starts (hold_texture_pack): under the destination's lock it reads which version the link names,
takes a shared flock on <version>.hold, and gives the run that version's own folder and its manifest's SHA-256
(Radical's game host opens only that manifest). The hold lasts as long as the run's ssh session. After a publish, the
newest --keep versions stay (2 by default: the one in place and the one before it), and so does every version a run
holds; the rest go, each only if an exclusive flock on its .hold can be taken at once. Holds are taken and versions
deleted only under the destination's lock, so a version can't go between being chosen and being held.

Nothing goes into a repository. The game folder is only read. The Vita host may be shared: this only writes
radical-data, which no instance's run deletes.

The Vita host (an ssh destination) and its folder (<root>) come from the local config, outside this repository:
Radical's tools/local_config.py and docs/local-config.md (vita_host.ssh and vita_host.root, or RADICAL_VITA_HOST and
RADICAL_VITA_ROOT). Without them, staging to the Vita host stops before any ssh.

On a PS Vita console (--console HOST, the console's address, with no default): the same destinations
(ux0:radical-data/t2d/Data, ux0:radical-data/typetrees, ux0:radical-data/t2d/texture-pack-f8), the same checks, over
vitacompanion's FTP, with Radical's console tools (tools/vita-console: device.py and its console agent).
- The host and its lock: Radical's device.py drives only the consoles its local config lists (docs/local-config.md,
  "consoles") and binds each to its own lock file (device.lock_file); any other address, a typo, or a missing config
  stops this before any lock is taken. Each part (the data, the schemas, the
  pack) is staged by this script again inside that lock (Radical's `tools/vita-console/lock.py run vita-device`,
  started with VITA_DEVICE_LOCK set to the host's lock file), one at a time, and every path option goes to it
  resolved. Inside, device.py checks the lock receipt before every connection.
- --dry-run is local: the checks and what would go where, with no lock and no connection. --dry-run --probe also
  reads staging records and file sizes over FTP under the lock. Free space is checked only for a live upload.
- Free space: before anything is sent, the agent asks the console how much of ux0: is free (sceAppMgrGetDevInfo; FTP
  can't say). The upload, a 128 KiB cluster per file and 256 MiB spare must fit, or nothing is sent.
- Verified on the console: the copy goes into <dest>.v-<digest>.tmp-console, which first gets the stager's marker
  (.radical-stager), and the agent hashes every file in it there (SHA-256, the whole file). Every name, size and
  SHA-256 must be the manifest's, with no other file; files that differ are sent again once and the folder hashed
  again. Then the version record is written.
- Published by renaming, since a console has no links (Radical's device.publish): no app may be running (run markers
  a console run left are settled, perf must show no app, then every app is quit, which ends a paused one too). The
  intent is journalled on the console, the folder in place goes aside as <dest>.v-<its digest> (with
  .radical-retired, the time), and the verified copy takes the destination's name. A lost FTP reply is checked over
  a new connection and the publish finished or undone; a staging cut off between the renames is settled by the next
  staging or console run (device.reconcile), before anything else. Then all but the newest --keep versions go, but
  only versions this stager wrote and verified (its marker and a matching version record), and its own interrupted
  uploads; anything else is kept and named. Console runs take the same lock, so none reads during the renames.
- An interrupted upload resumes: the .tmp-console folder stays, and files already there at the right size are not
  sent again (they are hashed with the rest).
"""

import argparse
import contextlib
import functools
import hashlib
import importlib.util
import json
import os
import posixpath
import re
import secrets
import shlex
import stat
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import locate  # noqa: E402

RADICAL = locate.radical_tools("recovered", "vita", exe=False,
                               needs=("pipeline", "vita_target", "vita_staging", "texture_pack"))
import build  # noqa: E402  (Radical's tools/recovered/build.py: the build identity check)
import pack as packs  # noqa: E402
import vita_staging as staging  # noqa: E402
import vita  # noqa: E402

# Load the texture-pack reader separately from the staging manifest helpers.
_tp_spec = importlib.util.spec_from_file_location("radical_texture_pack_manifest",
                                                  RADICAL / "tools" / "texture-pack" / "manifest.py")
tp_manifest = importlib.util.module_from_spec(_tp_spec)
_tp_spec.loader.exec_module(tp_manifest)

# The Vita host (an ssh destination) and its emulated ux0: (<root>/data/Vita3K/ux0) come from the local config
# (Radical's tools/local_config.py and docs/local-config.md), read when first needed: --help and a console staging
# need no Vita host. UX0, DEST, PORT_DEST, SCHEMAS_DEST and HOST are module attributes computed on use (__getattr__).
CONSOLE_UX0 = "/ux0"   # the destinations' internal prefix when staging to a console (console_path strips it)
_console_paths = False  # main() sets it for --console
_local_config = None


def local_config():
    """Radical's tools/local_config.py: the Vita host and its folder (docs/local-config.md)."""
    global _local_config
    if _local_config is None:
        f = RADICAL / "tools" / "local_config.py"
        if not f.is_file():
            sys.exit(f"{RADICAL} has no tools/local_config.py: the Vita host comes from Radical's local config "
                     "(its vita_target 10)")
        spec = importlib.util.spec_from_file_location("radical_local_config", f)
        _local_config = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_local_config)
    return _local_config


def vita_host():
    """The Vita host's ssh destination (RADICAL_VITA_HOST, else the local config's vita_host.ssh); exits when unset."""
    lc = local_config()
    try:
        return lc.vita_ssh()
    except lc.Missing as e:
        sys.exit(f"stage_data.py: {e}")


def ux0():
    """The emulated ux0: on the Vita host (<vita_host.root>/data/Vita3K/ux0), or CONSOLE_UX0 when staging to a
    console."""
    return CONSOLE_UX0 if _console_paths else f"{radical_root()}/data/Vita3K/ux0"


def use_console_paths(console):
    """For --console the destinations are console paths: the Vita host's folder isn't needed."""
    global _console_paths
    _console_paths = bool(console)


def radical_root():
    """The Vita host's folder (RADICAL_VITA_ROOT, else the local config's vita_host.root); exits when unset."""
    lc = local_config()
    try:
        return lc.vita_root()
    except lc.Missing as e:
        sys.exit(f"stage_data.py: {e}")


def radical_dir():
    """<vita_host.root>/radical on the Vita host: Radical's builds and locks there (Radical's vita.py)."""
    return f"{radical_root()}/radical"


def dest():
    return f"{ux0()}/radical-data"


def port_dest():
    return f"{dest()}/t2d"  # this port's staging subtree


def schemas_dest():
    return f"{dest()}/typetrees"


def __getattr__(name):
    lazy = {"HOST": vita_host, "UX0": ux0, "DEST": dest, "PORT_DEST": port_dest, "SCHEMAS_DEST": schemas_dest}
    if name in lazy:
        return lazy[name]()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


SCHEMAS = ("6000.0.60f1", "6000.0.51f1")
LEFT_OUT = ("il2cpp_data", "Plugins")
KEEP = staging.KEEP  # versions kept per destination: the one in place and the one before it (and any a run holds)
TEXTURE_PACK = locate.WORK / "texture-pack" / "rgba4444" / "manifest.bin"  # tools/atlas-repack/pack.py's default
PAGE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")

def data_files(root, data):
    """The data folder's files, but LEFT_OUT, each resolved inside it: (resolved file, name in the archive)."""
    data = data.resolve(strict=True)
    if not build.is_under(data, root):
        sys.exit(f"{data} is outside the install {root}")
    out = []
    for dirpath, dirnames, filenames in os.walk(data):
        d = Path(dirpath)
        if d == data:
            dirnames[:] = [n for n in dirnames if n not in LEFT_OUT]
        for n in sorted(dirnames):
            r = (d / n).resolve()
            if not build.is_under(r, data):
                sys.exit(f"{d / n} resolves to {r}, outside {data}")
        for n in sorted(filenames):
            f = d / n
            r = f.resolve(strict=True)
            if not build.is_under(r, data) or not stat.S_ISREG(os.stat(r).st_mode):
                sys.exit(f"{f} resolves to {r}: not a regular file inside {data}")
            out.append((r, (d / n).relative_to(data).as_posix()))
    return out


file_sha256 = staging.file_sha256


def remote_dir(vita_path):
    """The folder on the Vita host for the pack's vita.data: a plain ux0: path (Radical's pack check, matched whole)
    inside this port's staging subtree."""
    if not packs.VITA_DIR.fullmatch(vita_path or "") or not vita_path.startswith("ux0:"):
        sys.exit(f"the pack's vita.data {vita_path!r} is not a plain folder on ux0:")
    remote = checked_dest(f"{ux0()}/{vita_path[len('ux0:'):]}")
    if not remote.startswith(port_dest() + "/"):
        sys.exit(f"the pack's vita.data {vita_path} is outside this port's staging folder (ux0:radical-data/t2d/)")
    return remote


def texture_pack_remote(vita_path):
    """The folder on the Vita host for the pack's vita.texture_pack (the manifest's path on the Vita), inside this
    port's staging subtree, and the manifest's file name there."""
    if (not packs.VITA_DIR.fullmatch(vita_path or "") or not vita_path.startswith("ux0:") or "/" not in vita_path
            or ".." in vita_path.split("/")):
        sys.exit(f"the pack's vita.texture_pack {vita_path!r} is not a plain file path on ux0:")
    folder, name = vita_path.rsplit("/", 1)
    remote = checked_dest(f"{ux0()}/{folder[len('ux0:'):]}")
    if not remote.startswith(port_dest() + "/"):
        sys.exit(f"the pack's vita.texture_pack {vita_path} is outside this port's staging folder "
                 "(ux0:radical-data/t2d/)")
    return remote, name


ENDPOINT = re.compile(r"[A-Za-z0-9_.-]+-f([1-9][0-9]*)")


def endpoint_format(remote):
    """The manifest format a texture pack folder is for: N for a folder named <name>-f<N> (texture-pack-f8), else None.
    A VPK names one folder (its radical-game.txt's texture_pack, from vita.texture_pack), and only a manifest of that
    folder's format is ever published there, so a VPK finds a pack its host reads even after a newer format is staged
    for a newer VPK, which names a folder of its own. A folder with no format in its name (texture-pack, which held
    format 4 before formats were named) is never published to."""
    m = ENDPOINT.fullmatch(posixpath.basename(remote or ""))
    return int(m.group(1)) if m else None


def checked_disjoint(dests):
    """Refuses destinations of which one would replace or hold another: the same folder, one inside the other, or one
    in the other's version namespace (a publish writes <dest>.v-..., <dest>.link-new and <dest>.v-old-... beside it).
    Run before anything is read or sent."""
    dests = [d for d in dests if d]
    for i, a in enumerate(dests):
        for b in dests[i + 1:]:
            for x, y in ((a, b), (b, a)):
                if x == y or x.startswith(y + "/") or x.startswith(y + "."):
                    sys.exit(f"refusing to stage: {x} and {y} overlap (the same folder, one inside the other, or one in "
                             "the other's versions); the game pack's vita.data and vita.texture_pack must be apart")
    return dests


def texture_pack_files(manifest_path, name, build_name, fmt=None):
    """The texture pack to send: [(file, name)], the manifest first (as `name`), then every file it lists (its
    containers); and {name: SHA-256} for the manifest and those files, which send() checks against what it hashes. The
    manifest is read once: its files are the ones those bytes list, and its own entry is the SHA-256 of those bytes, so
    the file sent must be the one parsed. It must pass Radical's manifest checks (its tools/texture-pack/manifest.py
    makes the engine's, and reads format 8 only), and be format `fmt` if given (the destination's, endpoint_format).
    The manifest and each file must be a regular file right in the manifest's folder (no link out of it), and each
    page is checked as the engine checks it before upload (Radical's verify_pack): its container opened once, its size
    on that handle the manifest's, the page's stored bytes (its range of the container) of the manifest's SHA-256, and
    an LZ4 page's block decoded to exactly the page's texels (the lz4 package is needed for that). Each file's entry is
    the SHA-256 of the bytes its pages were checked in. The pack's report.json (tools/atlas-repack/pack.py) must record
    that manifest SHA-256 and name build_name, the build the build identity check passed, and hold source_identity,
    each source's size, SHA-256 and XXH3-128 recomputed from the game's bytes, which must be the manifest's source
    records (check_source_proof)."""
    manifest_path = Path(manifest_path)
    if not manifest_path.is_file():
        sys.exit(f"no texture pack at {manifest_path}: build it with python -I -B tools/atlas-repack/pack.py "
                 "(scripts/vita/build.py does when it is missing), or pass --no-texture-pack")
    folder = manifest_path.parent.resolve(strict=True)

    def regular(f):
        r = f.resolve(strict=True)
        if r.parent != folder or not stat.S_ISREG(os.stat(r).st_mode):
            sys.exit(f"{f} resolves to {r}: not a regular file in {folder}")
        return r

    m = regular(manifest_path)
    data = m.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    try:
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        sys.exit(f"texture pack {folder}: no readable report.json ({e}); rebuild it with tools/atlas-repack/pack.py")
    if report.get("build") != build_name:
        sys.exit(f"texture pack {folder} was built for {report.get('build')!r}, not {build_name!r}: rebuild it")
    if report.get("manifest_sha256") != digest:
        sys.exit(f"texture pack {folder}: its report.json records manifest SHA-256 {report.get('manifest_sha256')!r}, "
                 f"the manifest is {digest}: the two aren't one build of the pack; rebuild it")
    # The engine identifies a source by its size and XXH3-128 alone, so a record with another's would give an atlas
    # the other's pages. The pack must show those were recomputed from the game's own bytes and are the manifest's
    # records (pack.py's source_identity, Radical's check_source_proof). A manifest of a format Radical's tools don't
    # read (anything but 8) stops here too.
    try:
        version = tp_manifest.version_of(data)
        pages, _, sources = tp_manifest.read(data)
        why = tp_manifest.check_source_proof(data, report.get("source_identity"))
    except (ValueError, struct.error, UnicodeDecodeError) as e:
        sys.exit(f"{m}: not a texture pack manifest Radical's tools read: {e}")
    if why:
        sys.exit(f"texture pack {folder}: format {version}, and its report.json doesn't show each source's size, "
                 f"SHA-256 and XXH3-128 were checked against the game's bytes ({why}); rebuild it with "
                 "tools/atlas-repack/pack.py")
    if fmt is not None and version != fmt:
        sys.exit(f"{m} is manifest format {version}, and its destination is for format {fmt}: a VPK that names that "
                 f"folder reads format {fmt}. Publish a format {version} pack to a folder of its own (vita.texture_pack "
                 f"ux0:.../<name>-f{version}/manifest.bin), with a VPK built to name it")
    lz4_pages = sum(1 for p in pages if p["codec"] == tp_manifest.CODEC_LZ4)
    decompress = tp_manifest.lz4_decoder()
    if lz4_pages and decompress is None:
        sys.exit(f"{m}: {lz4_pages} LZ4 pages, and no lz4 package to check that they decode; install it "
                 "(tools/atlas-repack/requirements.txt)")
    out, want = [(m, name)], {name: digest}
    listed = tp_manifest.pack_files(data)
    for file, _size in listed:
        if not PAGE_NAME.fullmatch(file) or file == name or file in want:
            sys.exit(f"{m}: file name {file!r} is not a plain, distinct file name")
        out.append((regular(folder / file), file))
        want[file] = None
    digests = {}  # each file's SHA-256, hashed from the bytes its pages were checked in (one page held at a time)
    bad = tp_manifest.verify_pack(folder, data, decompress, digests)
    if bad:
        i, why = bad[0]
        p = pages[i]
        sys.exit(f"{m}: page {i}: {why} (the manifest says {p['stored']} bytes{', LZ4' if p['codec'] else ''}); "
                 f"{len(bad)} pages fail; nothing was sent")
    for file, _size in listed:
        want[file] = digests[file]  # the bytes its pages were checked in
    boxes = f" in {len(listed)} container{'s' if len(listed) != 1 else ''}"
    print(f"texture pack {m}: format {version}, {len(sources)} sources, {len(pages)} pages{boxes}, "
          f"{sum(p['bytes'] for p in pages) / 2**20:.1f} MiB of texels in "
          f"{sum(p['stored'] for p in pages) / 2**20:.1f} MiB stored ({lz4_pages} LZ4, each decoded to its size), "
          f"built for {build_name}")
    return out, want


def checked_dest(remote):
    """A destination on the Vita host: normalized, made of plain names, and one of this tool's (PORT_DEST/...,
    SCHEMAS_DEST)."""
    norm = posixpath.normpath(remote)
    if norm != remote or not re.fullmatch(r"/[A-Za-z0-9_./-]+", remote) or ".." in remote.split("/"):
        sys.exit(f"refusing to stage to {remote!r}: not a plain path")
    if not (remote == schemas_dest() or remote.startswith(port_dest() + "/")):
        sys.exit(f"refusing to stage to {remote}: only {port_dest()}/... and {schemas_dest()} are this tool's")
    return remote


def ssh(command, stdin=None, check=True):
    return staging.ssh(vita_host(), command, stdin, check)


def publish_script(remote, version, tmp, keep=KEEP):
    """Run under the lock, after the version folder is verified: the link goes over the destination in one rename.
    Then old versions go, but the newest `keep` and every one a run holds (a shared flock on <version>.hold)."""
    q, v, t = shlex.quote(remote), shlex.quote(version), shlex.quote(tmp)
    name = shlex.quote(posixpath.basename(version))
    base = shlex.quote(posixpath.basename(remote))
    return (f"set -e; if [ -e {v} ]; then rm -rf {t}; else mv -T {t} {v}; fi; "
            f"ln -sfn {name} {q}.link-new && "
            # A real folder from before versions (or a first staging) is moved aside first; a link is replaced whole.
            f"if [ -d {q} ] && [ ! -L {q} ]; then mv -T {q} {q}.v-old-$$; fi; mv -T {q}.link-new {q}; "
            # Old versions go, but the newest `keep` and those a run holds; a real folder moved aside goes too.
            f"cd {shlex.quote(posixpath.dirname(remote))}; "
            f"for old in $(ls -1dt {base}.v-* 2>/dev/null | grep -v -e '[.]hold$' -e '[.]tmp-' | grep -vx {name} | "
            f"tail -n +{keep}); do "
            f"if ( flock -n -x 9 || exit 1; rm -rf \"$old\" \"$old.hold\" ) 9>>\"$old.hold\"; then "
            f"echo \"removed $old\"; else echo \"kept $old: a run holds it\"; fi; done; du -shL {q}")


HOLD = r"""
set -e
exec 8>"$LOCK"; flock -w 1800 8
target=$(readlink "$DEST" || true)
case "$target" in
  *.v-*) ;;
  *) echo "NOVERSION ${target:-none}"; exit 3 ;;
esac
version="$(dirname "$DEST")/$target"
[ -f "$version/.radical-stage" ] && [ -f "$version/$NAME" ] || { echo "UNVERIFIED $target"; exit 3; }
exec 9>>"$version.hold"; flock -s 9
echo "HELD $target $(sha256sum "$version/$NAME" | cut -d' ' -f1)"
flock -u 8; exec 8>&-
exec cat >/dev/null
"""


class Held:
    def __init__(self, version, manifest, sha256):
        self.version = version    # the version folder's name on the Vita host (texture-pack.v-<digest>)
        self.manifest = manifest  # its manifest's path on the Vita (ux0:.../texture-pack.v-<digest>/manifest.bin)
        self.sha256 = sha256      # the SHA-256 of that manifest


@contextlib.contextmanager
def hold_texture_pack(pack=None, vita_path=None):
    """Holds the texture pack's published version while the block runs: yields a Held (None when no texture_pack is
    named). vita_path: the manifest's path on the Vita the VPK names (its radical-game.txt's texture_pack; "" for none),
    which build.py --run passes so the run holds the folder of the format its VPK reads, not the one the game pack
    names now; by default the game pack's vita.texture_pack. Under the destination's lock, the version the link names
    is held with a shared flock on <version>.hold by a process on the Vita host that lives as long as this ssh
    session, then the lock goes; a publish then neither touches nor deletes it. Exits if nothing verified is
    published."""
    if pack is None:
        try:
            pack = packs.load(REPO / "recovered", dict(os.environ, T2D_PORT=str(locate.port())))
        except packs.PackError as e:
            sys.exit(f"bad game pack: {e}")
    if vita_path is None:
        vita_path = pack.vita.texture_pack if pack.vita else None
    if not vita_path:
        yield None
        return
    remote, name = texture_pack_remote(vita_path)
    host, locks = vita_host(), f"{radical_dir()}/locks"
    lock = f"{locks}/{lock_name(remote)}.lock"
    env = " ".join(f"{k}={shlex.quote(v)}" for k, v in (("LOCK", lock), ("DEST", remote), ("NAME", name)))
    proc = subprocess.Popen(["ssh", host, f"mkdir -p {shlex.quote(locks)} && {env} bash -c {shlex.quote(HOLD)}"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    line = proc.stdout.readline().decode("utf-8", "replace").split()
    if len(line) != 3 or line[0] != "HELD" or not re.fullmatch(r"[0-9a-f]{64}", line[2]):
        proc.kill()
        proc.wait()
        sys.exit(f"no published texture pack to hold at {host}:{remote} ({' '.join(line) or 'no answer'}): stage it "
                 "(scripts/vita/stage_data.py)")
    version, digest = line[1], line[2]
    folder = vita_path.rsplit("/", 1)[0].rsplit("/", 1)[0]
    try:
        yield Held(version, f"{folder}/{version}/{name}", digest)
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()


def lock_name(remote):
    """The destination's lock on the Vita host (Radical's vita.remote_lock names it), shared by send() and the holds."""
    return "stage-" + remote[len(dest()) + 1:].replace("/", "-")


def send(files, remote, dry_run, force=False, expect=None, keep=KEEP):
    """expect: {name: SHA-256} that some of the files must have (a texture pack's manifest, as parsed, and its pages,
    by that manifest), checked before anything is sent."""
    remote = checked_dest(remote)
    total = sum(f.stat().st_size for f, _ in files)
    m = staging.manifest(files, expect)
    want = m["digest"]
    host = vita_host()
    have = ssh(f"cat {shlex.quote(remote)}/{staging.RECORD} 2>/dev/null || true").strip()
    if have == want and not force:
        print(f"{len(files)} files, {total / 2**20:.1f} MiB: already on {host}:{remote} (sha256 {want[:16]})")
        return
    print(f"{len(files)} files, {total / 2**20:.1f} MiB -> {host}:{remote}")
    if dry_run:
        return
    version = f"{remote}.v-{want[:16]}"
    tmp = f"{version}.tmp-{secrets.token_hex(6)}"
    # The copy and its check go to a folder of this staging's own, outside the destination's lock, so a run can take
    # its hold (hold_texture_pack) while a new version uploads. Only the publish takes the lock.
    staging.upload(host, files, m, tmp, compress=False)
    try:
        with vita.remote_lock(host, lock_name(remote)):
            print(ssh(publish_script(remote, version, tmp, keep)).strip())
    except vita.Failed as e:
        ssh(f"rm -rf {shlex.quote(tmp)}", check=False)
        sys.exit(str(e))


# ---- A PS Vita console (--console HOST) ----
# The same destinations as on the Vita host, as console paths; the same checks before anything is read or sent. A
# console has no links, so the destination itself is the published version: a new version is uploaded over FTP into
# <dest>.v-<digest>.tmp-console, hashed file by file on the console by Radical's console agent
# (tools/vita-console/device.py), and only then put in place by Radical's device.publish: the intent is journalled on
# the console, the folder in place goes aside as <dest>.v-<its digest> and the new one takes its name, and a lost FTP
# reply, or a staging cut off between the two renames, is finished or undone from what is there (device.reconcile, run
# by every staging and every console run before anything else). Each destination is staged inside the console's own
# lock (Radical's tools/vita-console/lock.py run vita-device, started with device.wrapper_env), which every console run
# takes too;
# publishing also waits for no app to run (device.require_idle: run markers settled, perf, quit). An interrupted upload
# resumes in its .tmp-console folder (files of the right size are kept, and every file is hashed on the console anyway).
CONSOLE_PARTS = ("data", "schemas", "pack")
CONSOLE_OWNER = "t2d-radical scripts/vita/stage_data.py"  # the stager marker's owner: --keep prunes only its versions


def console_path(remote):
    """The console's path for a Vita host destination (checked_dest's), ux0:radical-data/..."""
    return "ux0:" + remote[len(ux0()) + 1:]


# Also used by build.py and the save test.
console_device = staging.console_device
console_lock_env = staging.console_lock_env
console_lock_command = lock_command = staging.lock_command
inside_lock = staging.inside_lock


def console_send(c, files, remote, dry_run, force=False, expect=None, keep=KEEP):
    dest = console_path(checked_dest(remote))
    staging.console_send(c, files, dest, dry_run, owner=CONSOLE_OWNER, force=force, expect=expect, keep=keep)


def console_main(a):
    """--console, outside the lock: each part is staged by this script again inside the console's own lock (lock.py
    run vita-device, with Radical's device.wrapper_env for the host), so the lock is held for one destination at a
    time. The paths are resolved here, so the run inside doesn't depend on a working directory. Returns False when
    this process stages itself: inside the lock, or a dry run without --probe (all local)."""
    if inside_lock():
        return False
    if a.dry_run and not a.probe:
        return False
    parts = [a.only] if a.only else [p for p in CONSOLE_PARTS if p != "pack" or not a.no_texture_pack]
    staging.locked_parts(a.console, __file__, console_args(a), parts, CONSOLE_OWNER)
    return True


def console_args(a):
    """The options for the run inside the lock, every path absolute (resolved against this process's directory)."""
    out = ["--console", a.console, "--schemas", str(Path(a.schemas).resolve()),
           "--texture-pack", str(Path(a.texture_pack).resolve()), "--keep", str(a.keep)]
    if a.game:
        out += ["--game", str(Path(a.game).resolve())]
    for flag, on in (("--dry-run", a.dry_run), ("--probe", a.probe), ("--force", a.force),
                     ("--no-texture-pack", a.no_texture_pack)):
        if on:
            out.append(flag)
    return out


def verify_schema(path, expected_version):
    """Validate an RTTS v1 type-tree schema file (Radical's tools/typetrees/gen_schema.py and
    runtime/serialize/schema.cpp Schema::load_memory): magic, version, expected Unity version, string table, common
    string table, class table, node string indices, and exact EOF. Exits on any corruption."""
    if not path.is_file():
        sys.exit(f"no {path}; run Radical's tools/typetrees/gen_schema.py {' '.join(SCHEMAS)}")
    try:
        data = path.read_bytes()
    except OSError as e:
        sys.exit(f"bad schema {path}: {e}")
    n = len(data)
    pos = 0

    def fail(why):
        sys.exit(f"bad schema {path}: {why}; regenerate with Radical's tools/typetrees/gen_schema.py {' '.join(SCHEMAS)}")

    def need(k):
        if pos + k > n:
            fail("truncated schema")

    def u32():
        nonlocal pos
        need(4)
        (v,) = struct.unpack_from("<I", data, pos)
        pos += 4
        return v

    def read_str():
        nonlocal pos
        length = u32()
        if length > n - pos:
            fail("truncated string")
        raw = data[pos:pos + length]
        pos += length
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            fail("invalid UTF-8 string")

    if n < 8 or data[:4] != b"RTTS":
        fail("not an RTTS schema")
    pos = 4
    fmt_ver = u32()
    if fmt_ver != 1:
        fail(f"unsupported schema format version {fmt_ver}")
    unity_ver = read_str()
    if unity_ver != expected_version:
        fail(f"schema Unity version is {unity_ver!r}, not {expected_version!r}")
    read_str()  # source description

    nstr = u32()
    if nstr > (n - pos) // 4:
        fail("bad string table")
    for _ in range(nstr):
        read_str()

    ncommon = u32()
    if ncommon > (n - pos) // 8:
        fail("bad common string table")
    for _ in range(ncommon):
        _, sidx = struct.unpack_from("<II", data, pos)
        pos += 8
        if sidx >= nstr:
            fail("bad common string index")

    nclass = u32()
    if nclass == 0 or nclass > (n - pos) // 28:
        fail("bad class table")
    for _ in range(nclass):
        need(28)
        _, name_idx, base_idx, _, _, node_count = struct.unpack_from("<iIIIQI", data, pos)
        pos += 28
        if name_idx >= nstr or base_idx >= nstr:
            fail("bad class string index")
        if node_count > (n - pos) // 20:
            fail("bad node count")
        for _ in range(node_count):
            _, _, _, typ_idx, field_idx, _, _ = struct.unpack_from("<BBhIIiI", data, pos)
            pos += 20
            if typ_idx >= nstr or field_idx >= nstr:
                fail("bad node string index")

    if pos != n:
        fail(f"{n - pos} trailing byte(s) after class table")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], allow_abbrev=False)
    ap.add_argument("--console", metavar="HOST",
                    help="stage to this PS Vita console (its address; no default) instead of the Vita host, each "
                         "part inside the console's lock")
    ap.add_argument("--only", choices=CONSOLE_PARTS, help=argparse.SUPPRESS)
    ap.add_argument("--game", help="the T2D install (default: the pack's game.install)")
    ap.add_argument("--schemas", type=Path, default=RADICAL / "work" / "typetrees")
    ap.add_argument("--dry-run", action="store_true",
                    help="check and list, send nothing; with --console it stays local unless --probe")
    ap.add_argument("--probe", action="store_true",
                    help="with --console --dry-run: inside the console's lock, read what is staged over FTP. "
                         "nothing is written")
    ap.add_argument("--force", action="store_true", help="send even what is already there")
    ap.add_argument("--texture-pack", type=Path, default=TEXTURE_PACK,
                    help="the texture pack's manifest (default: work/texture-pack/rgba4444/manifest.bin)")
    ap.add_argument("--no-texture-pack", action="store_true", help="don't stage the texture pack")
    ap.add_argument("--keep", type=int, default=KEEP,
                    help=f"versions kept per destination after a publish, the new one included ({KEEP}); versions a "
                         "run holds are kept too")
    argv = sys.argv[1:] if argv is None else list(argv)
    a = ap.parse_args(argv)
    if a.keep < 1:
        sys.exit("--keep is at least 1: the version in place")
    if a.only and not a.console:
        sys.exit("--only is for --console")
    if a.probe and not (a.console and a.dry_run):
        sys.exit("--probe is for --console --dry-run")
    # For --console outside the lock, refuse an unknown host (one the local config doesn't list) before reading
    # anything; then validate all
    # parts locally (game, schemas, texture pack, data files) before spawning the locked per-part uploads, so a bad
    # texture pack stops before data or schemas are uploaded and published.
    if a.console and not inside_lock():
        console_lock_env(a.console)
    use_console_paths(a.console)
    try:
        pack = packs.load(REPO / "recovered", dict(os.environ, T2D_PORT=str(locate.port())))
        game = Path(a.game).resolve() if a.game else pack.install()
    except packs.PackError as e:
        sys.exit(f"bad game pack: {e}")
    if not pack.vita:
        sys.exit("the game pack has no vita section (recovered/game-pack.json): nowhere to stage the data")
    data_remote = remote_dir(pack.vita.data)  # checked before the game is read
    parts = [a.only] if a.only else list(CONSOLE_PARTS)
    stage_pack = not a.no_texture_pack and pack.vita.texture_pack is not None and "pack" in parts
    if not a.no_texture_pack and pack.vita.texture_pack is None and "pack" in parts:
        print("the game pack's vita section names no texture_pack: no texture pack staged")
    pack_remote, pack_name = texture_pack_remote(pack.vita.texture_pack) if stage_pack else (None, None)
    # Before anything is read or sent: no destination may replace another. The pack's destination is checked even
    # when it isn't staged this time, since it is still published beside the data.
    other_pack = texture_pack_remote(pack.vita.texture_pack)[0] if pack.vita.texture_pack else None
    checked_disjoint([data_remote, schemas_dest(), other_pack])
    pack_format = endpoint_format(pack_remote) if stage_pack else None
    if stage_pack and pack_format is None:
        sys.exit(f"the pack's vita.texture_pack {pack.vita.texture_pack} names no manifest format: its folder must be "
                 "<name>-f<format> (texture-pack-f8), so a VPK built for it always finds a pack of the format its host "
                 "reads (docs/vita.md, \"One folder per manifest format\"); nothing was read or sent")
    locate.radical(needs=("pipeline", "vita_target", "vita_staging", "texture_pack"), exe=False)
    try:
        checked = build.check_game(game, pack)
    except build.Refused as e:
        sys.exit(f"refusing to read the game: {e}")
    print(f"{game} is {checked.build}")
    schemas = [a.schemas / f"{v}.bin" for v in SCHEMAS]
    if "schemas" in parts:
        for v, s in zip(SCHEMAS, schemas):
            verify_schema(s, v)
    # The pack is checked whole (its format, every page as the engine reads it) before anything is sent, to the Vita
    # host or to a console (console_send publishes it with Radical's device.publish, and --keep prunes with
    # device.prune, per folder: texture-pack-f8's versions are texture-pack-f8.v-..., apart from texture-pack's).
    if stage_pack:
        files, want = texture_pack_files(a.texture_pack, pack_name, checked.build, pack_format)
    root = build.install_root(game)
    dfiles = data_files(root, root / pack.data) if "data" in parts else None
    if a.console and console_main(a):
        return
    session = (staging.console_session(a.console, dry_run=a.dry_run, probe=a.probe)
               if a.console else contextlib.nullcontext())
    with session as c:
        to = functools.partial(console_send, c) if a.console else send
        if "data" in parts:
            to(dfiles, data_remote, a.dry_run, a.force, keep=a.keep)
        if "schemas" in parts:
            to([(s.resolve(), s.name) for s in schemas], schemas_dest(), a.dry_run, a.force, keep=a.keep)
        if stage_pack:
            to(files, pack_remote, a.dry_run, a.force, expect=want, keep=a.keep)


if __name__ == "__main__":
    main()
