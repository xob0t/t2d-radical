"""Copies the user's own T2D data, Radical's type-tree schemas and T2D's texture pack to green's emulated ux0, for
T2D's Vita build (scripts/vita/build.py) and Radical's Vita engine probes (Radical's tools/vita-engine/emu.sh --data
t2d). It replaces Radical's tools/vita-engine/stage_data.sh, which had no ownership check.

    python -I scripts/vita/stage_data.py [--game "<T2D folder>"] [--schemas <radical>/work/typetrees] [--dry-run]
                                         [--force] [--keep N] [--texture-pack <manifest> | --no-texture-pack]

First Radical's ownership check, as the recovered build makes it (Radical's tools/recovered/build.py check_game, with
this repo's game pack): Valve's steam_api64.dll beside the metadata, and Steam build 24040403 by SHA-256. If it fails,
nothing is read or sent. Then Terminator 2D NO FATE_Data without il2cpp_data and Plugins (the engine-only probes run no
managed code; the Vita build reads its own il2cpp_data from its VPK) goes where the game pack's vita.data says,
ux0:radical-data/t2d/Data (/opt/vita3k/data/Vita3K/ux0/radical-data/t2d/Data on green), and the 6000.0.60f1 and
6000.0.51f1 schemas (the game's, and its built-in resources') to radical-data/typetrees. Every file is resolved, and
must be a regular file inside the data folder: a link or junction out of it stops the copy. --dry-run checks and
lists, and sends nothing.

The texture pack (docs/atlas-repack.md; Radical's docs/texture-pack.md): the manifest tools/atlas-repack/pack.py
wrote (work/texture-pack/rgba4444/manifest.bin by default) and every page it lists, and nothing else, go to the folder
of the pack's vita.texture_pack (ux0:radical-data/t2d/texture-pack), the manifest under that path's file name. The
game host opens it from there (radical-game.txt's texture_pack). The manifest is read once: the pages to send are
the ones those bytes list, the SHA-256 of those bytes is what the manifest file must still have when it is sent (and
on green), and the pack's report.json must record that SHA-256 (manifest_sha256) and name the build the ownership check
just passed. The manifest must pass Radical's checks (its tools/texture-pack/manifest.py makes the engine's), and be the
format its folder names: vita.texture_pack's folder is <name>-f<N> (texture-pack-f5), and only a format N manifest is
published there, so a VPK always finds a pack its host reads (docs/vita.md, "One folder per manifest format"). Each page
is checked as Radical checks it: a regular file in the manifest's folder, opened once, its size on that handle and its
SHA-256 the manifest's, and an LZ4 block decoded to exactly the page's texels. Otherwise nothing is sent: the pack is
checked before the data and the schemas go. --no-texture-pack leaves the staged pack as it is.

Where it writes: only inside radical-data/t2d/ (this port's; vita.data must be there) and radical-data/typetrees (the
schemas Radical's Vita host reads). Any other destination is refused, and so are two destinations of which one is the
other, is inside the other, or is in the other's version namespace (<dest>.v-..., <dest>.link-new): the game's data
and the texture pack can't replace each other. All of it is checked before anything is read or sent.

How it publishes: a staged folder is a link to a version folder, <dest>.v-<digest>, which is never changed once there.
A new version is unpacked into a folder of its own, checked file by file against the manifest sent with it (every
name, size and SHA-256, and no other file), and only then put in place by renaming a new link over the old one, so a
run never sees half of it. Each staging copies and verifies into a folder of its own (<version>.tmp-<random>); the
publish (the rename, the link and the cleanup) runs under a lock on green per destination (flock, held by Radical's
tools/recovered/vita.py remote_lock), so two publishes of one folder wait for each other, and a run can take its hold
while a new version uploads. The cleanup leaves other stagings' .tmp- folders alone. A destination whose version
record (.radical-stage) matches is not sent again; --force sends it anyway.

Versions a run uses: a run reads one version from start to end. scripts/vita/build.py --run takes a hold on the
texture pack before it starts (hold_texture_pack): under the destination's lock it reads which version the link names,
takes a shared flock on <version>.hold, and gives the run that version's own folder and its manifest's SHA-256
(Radical's game host opens only that manifest). The hold lasts as long as the run's ssh session. After a publish, the
newest --keep versions stay (2 by default: the one in place and the one before it), and so does every version a run
holds; the rest go, each only if an exclusive flock on its .hold can be taken at once. Holds are taken and versions
deleted only under the destination's lock, so a version can't go between being chosen and being held.

Nothing goes into a repository. The game folder is only read. green is shared: this only writes radical-data, which
no instance's run deletes.
"""

import argparse
import contextlib
import hashlib
import importlib.util
import io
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
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import locate  # noqa: E402

RADICAL = locate.radical_tools("recovered")
locate.radical(needs=("pipeline", "vita_target"))  # Radical's tools/recovered/vita.py: remote_lock
import build  # noqa: E402  (Radical's tools/recovered/build.py: the ownership check)
import pack as packs  # noqa: E402
import vita  # noqa: E402

# Radical's reader of texture-pack manifests (its tools/texture-pack/manifest.py), under a name of its own: this file
# has a manifest() of its own.
_tp_spec = importlib.util.spec_from_file_location("radical_texture_pack_manifest",
                                                  RADICAL / "tools" / "texture-pack" / "manifest.py")
tp_manifest = importlib.util.module_from_spec(_tp_spec)
_tp_spec.loader.exec_module(tp_manifest)

HOST = "green"
UX0 = "/opt/vita3k/data/Vita3K/ux0"
DEST = f"{UX0}/radical-data"
PORT_DEST = f"{DEST}/t2d"  # this port's staging subtree
SCHEMAS_DEST = f"{DEST}/typetrees"
RECORD = ".radical-stage"
MANIFEST = ".radical-stage.json"
SCHEMAS = ("6000.0.60f1", "6000.0.51f1")
LEFT_OUT = ("il2cpp_data", "Plugins")
KEEP = 2  # versions kept per destination: the one in place and the one before it (and any a run holds)
TEXTURE_PACK = locate.WORK / "texture-pack" / "rgba4444" / "manifest.bin"  # tools/atlas-repack/pack.py's default
PAGE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")

# Run on green: python3 -c VERIFY <folder>. The folder must hold exactly the files its manifest lists, each with the
# listed size and SHA-256; then the version record is written. Exit 0 or 1.
VERIFY = r"""
import hashlib, json, os, sys
d = sys.argv[1]
m = json.load(open(os.path.join(d, ".radical-stage.json")))
want = {f["name"]: f for f in m["files"]}
have = set()
for root, dirs, files in os.walk(d):
    for n in files:
        rel = os.path.relpath(os.path.join(root, n), d).replace(os.sep, "/")
        if rel != ".radical-stage.json":
            have.add(rel)
bad = sorted(have ^ set(want))
for name, f in want.items():
    p = os.path.join(d, name)
    if name in have and (os.path.islink(p) or os.path.getsize(p) != f["size"]):
        bad.append(name)
    elif name in have:
        h = hashlib.sha256()
        with open(p, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != f["sha256"]:
            bad.append(name)
if bad:
    print("staged copy differs from its manifest: " + ", ".join(bad[:10]))
    sys.exit(1)
open(os.path.join(d, ".radical-stage"), "w").write(m["digest"] + "\n")
"""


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


def file_sha256(f):
    h = hashlib.sha256()
    with open(f, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest(files):
    """{"digest", "files": [{"name", "size", "sha256"}]}: each file in order, and a digest of the whole list."""
    entries = [{"name": name, "size": f.stat().st_size, "sha256": file_sha256(f)} for f, name in files]
    h = hashlib.sha256()
    for e in entries:
        h.update(f"{e['name']}\0{e['size']}\0{e['sha256']}\n".encode("utf-8"))
    return {"digest": h.hexdigest(), "files": entries}


def remote_dir(vita_path):
    """The folder on green for the pack's vita.data: a plain ux0: path (Radical's pack check, matched whole) inside
    this port's staging subtree."""
    if not packs.VITA_DIR.fullmatch(vita_path or "") or not vita_path.startswith("ux0:"):
        sys.exit(f"the pack's vita.data {vita_path!r} is not a plain folder on ux0:")
    remote = checked_dest(f"{UX0}/{vita_path[len('ux0:'):]}")
    if not remote.startswith(PORT_DEST + "/"):
        sys.exit(f"the pack's vita.data {vita_path} is outside this port's staging folder (ux0:radical-data/t2d/)")
    return remote


def texture_pack_remote(vita_path):
    """The folder on green for the pack's vita.texture_pack (the manifest's path on the Vita), inside this port's
    staging subtree, and the manifest's file name there."""
    if (not packs.VITA_DIR.fullmatch(vita_path or "") or not vita_path.startswith("ux0:") or "/" not in vita_path
            or ".." in vita_path.split("/")):
        sys.exit(f"the pack's vita.texture_pack {vita_path!r} is not a plain file path on ux0:")
    folder, name = vita_path.rsplit("/", 1)
    remote = checked_dest(f"{UX0}/{folder[len('ux0:'):]}")
    if not remote.startswith(PORT_DEST + "/"):
        sys.exit(f"the pack's vita.texture_pack {vita_path} is outside this port's staging folder "
                 "(ux0:radical-data/t2d/)")
    return remote, name


ENDPOINT = re.compile(r"[A-Za-z0-9_.-]+-f([1-9][0-9]*)")


def endpoint_format(remote):
    """The manifest format a texture pack folder is for: N for a folder named <name>-f<N> (texture-pack-f5), else None.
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
    """The texture pack to send: [(file, name)], the manifest first (as `name`), then every page it lists; and
    {name: SHA-256} for the manifest and the pages, which send() checks against what it hashes. The manifest is read
    once: its pages are the ones those bytes list, and its own entry is the SHA-256 of those bytes, so the file sent
    must be the one parsed. It must pass Radical's manifest checks (its tools/texture-pack/manifest.py makes the
    engine's), and be format `fmt` if given (the destination's, endpoint_format). The manifest and each page must be a
    regular file right in the manifest's folder (no link out of it), and each page is checked as the engine checks it
    before upload: opened once, its size on that handle the stored size the manifest gives, its SHA-256 the
    manifest's, and an LZ4 page's block decoded to exactly the page's texels (the lz4 package is needed for that). The
    pack's report.json (tools/atlas-repack/pack.py) must record that manifest SHA-256 and name build_name, the build
    the ownership check passed."""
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
    try:
        version = tp_manifest.version_of(data)
        pages, _, sources = tp_manifest.read(data)
    except (ValueError, struct.error, UnicodeDecodeError) as e:
        sys.exit(f"{m}: not a texture pack manifest Radical's tools read: {e}")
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
    for p in pages:
        if not PAGE_NAME.fullmatch(p["file"]) or p["file"] == name or p["file"] in want:
            sys.exit(f"{m}: page name {p['file']!r} is not a plain, distinct file name")
        f = regular(folder / p["file"])
        body, why = tp_manifest.read_page_file(folder, p["file"], p["stored"])
        why = why or tp_manifest.check_page_bytes(p, body, decompress)
        if why:
            sys.exit(f"{f}: {why} (the manifest says {p['stored']} bytes{', LZ4' if p['codec'] else ''}); "
                     "nothing was sent")
        out.append((f, p["file"]))
        want[p["file"]] = p["sha256"]
    print(f"texture pack {m}: format {version}, {len(sources)} sources, {len(pages)} pages, "
          f"{sum(p['bytes'] for p in pages) / 2**20:.1f} MiB of texels in "
          f"{sum(p['stored'] for p in pages) / 2**20:.1f} MiB of files ({lz4_pages} LZ4, each decoded to its size), "
          f"built for {build_name}")
    return out, want


def checked_dest(remote):
    """A destination on green: normalized, made of plain names, and one of this tool's (PORT_DEST/..., SCHEMAS_DEST)."""
    norm = posixpath.normpath(remote)
    if norm != remote or not re.fullmatch(r"/[A-Za-z0-9_./-]+", remote) or ".." in remote.split("/"):
        sys.exit(f"refusing to stage to {remote!r}: not a plain path")
    if not (remote == SCHEMAS_DEST or remote.startswith(PORT_DEST + "/")):
        sys.exit(f"refusing to stage to {remote}: only {PORT_DEST}/... and {SCHEMAS_DEST} are this tool's")
    return remote


def ssh(command, stdin=None, check=True):
    r = subprocess.run(["ssh", HOST, command], input=stdin, capture_output=True)
    if check and r.returncode != 0:
        sys.exit(f"ssh {HOST}: exit {r.returncode}: {(r.stdout + r.stderr).decode('utf-8', 'replace').strip()}")
    return r.stdout.decode("utf-8", "replace")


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
        self.version = version    # the version folder's name on green (texture-pack.v-<digest>)
        self.manifest = manifest  # its manifest's path on the Vita (ux0:.../texture-pack.v-<digest>/manifest.bin)
        self.sha256 = sha256      # the SHA-256 of that manifest


@contextlib.contextmanager
def hold_texture_pack(pack=None, vita_path=None):
    """Holds the texture pack's published version while the block runs: yields a Held (None when no texture_pack is
    named). vita_path: the manifest's path on the Vita the VPK names (its radical-game.txt's texture_pack; "" for none),
    which build.py --run passes so the run holds the folder of the format its VPK reads, not the one the game pack
    names now; by default the game pack's vita.texture_pack. Under the destination's lock, the version the link names
    is held with a shared flock on <version>.hold by a process on green that lives as long as this ssh session, then
    the lock goes; a publish then neither touches nor deletes it. Exits if nothing verified is published."""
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
    lock = f"{vita.REMOTE}/locks/{lock_name(remote)}.lock"
    env = " ".join(f"{k}={shlex.quote(v)}" for k, v in (("LOCK", lock), ("DEST", remote), ("NAME", name)))
    proc = subprocess.Popen(["ssh", HOST, f"mkdir -p {shlex.quote(vita.REMOTE)}/locks && {env} bash -c {shlex.quote(HOLD)}"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    line = proc.stdout.readline().decode("utf-8", "replace").split()
    if len(line) != 3 or line[0] != "HELD" or not re.fullmatch(r"[0-9a-f]{64}", line[2]):
        proc.kill()
        proc.wait()
        sys.exit(f"no published texture pack to hold at {HOST}:{remote} ({' '.join(line) or 'no answer'}): stage it "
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
    """The destination's lock on green (Radical's vita.remote_lock names it), shared by send() and the holds."""
    return "stage-" + remote[len(DEST) + 1:].replace("/", "-")


def send(files, remote, dry_run, force=False, expect=None, keep=KEEP):
    """expect: {name: SHA-256} that some of the files must have (a texture pack's manifest, as parsed, and its pages,
    by that manifest), checked before anything is sent."""
    remote = checked_dest(remote)
    total = sum(f.stat().st_size for f, _ in files)
    m = manifest(files)
    for e in m["files"]:
        if expect and e["name"] in expect and e["sha256"] != expect[e["name"]]:
            sys.exit(f"{e['name']}: SHA-256 {e['sha256'][:16]}..., not the {expect[e['name']][:16]}... its manifest "
                     "gives; nothing was sent")
    want = m["digest"]
    have = ssh(f"cat {shlex.quote(remote)}/{RECORD} 2>/dev/null || true").strip()
    if have == want and not force:
        print(f"{len(files)} files, {total / 2**20:.1f} MiB: already on {HOST}:{remote} (sha256 {want[:16]})")
        return
    print(f"{len(files)} files, {total / 2**20:.1f} MiB -> {HOST}:{remote}")
    if dry_run:
        return
    version = f"{remote}.v-{want[:16]}"
    tmp = f"{version}.tmp-{secrets.token_hex(6)}"
    # The copy and its check go to a folder of this staging's own, outside the destination's lock, so a run can take
    # its hold (hold_texture_pack) while a new version uploads. Only the publish takes the lock.
    proc = subprocess.Popen(["ssh", HOST, f"mkdir -p {shlex.quote(tmp)} && tar xf - -C {shlex.quote(tmp)}"],
                            stdin=subprocess.PIPE)
    with tarfile.open(fileobj=proc.stdin, mode="w|") as tar:
        for f, name in files:
            tar.add(str(f), arcname=name, recursive=False)
        data = json.dumps(m).encode("utf-8")
        info = tarfile.TarInfo(MANIFEST)
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    proc.stdin.close()
    if proc.wait() != 0:
        ssh(f"rm -rf {shlex.quote(tmp)}", check=False)
        sys.exit(f"ssh {HOST}: the copy failed (exit {proc.returncode})")
    r = subprocess.run(["ssh", HOST, f"python3 -c {shlex.quote(VERIFY)} {shlex.quote(tmp)}"])
    if r.returncode != 0:
        ssh(f"rm -rf {shlex.quote(tmp)}", check=False)
        sys.exit(f"the copy on {HOST} didn't verify; nothing was replaced")
    try:
        with vita.remote_lock(HOST, lock_name(remote)):
            print(ssh(publish_script(remote, version, tmp, keep)).strip())
    except vita.Failed as e:
        ssh(f"rm -rf {shlex.quote(tmp)}", check=False)
        sys.exit(str(e))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], allow_abbrev=False)
    ap.add_argument("--game", help="the T2D install (default: the pack's game.install)")
    ap.add_argument("--schemas", type=Path, default=RADICAL / "work" / "typetrees")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="send even what is already there")
    ap.add_argument("--texture-pack", type=Path, default=TEXTURE_PACK,
                    help="the texture pack's manifest (default: work/texture-pack/rgba4444/manifest.bin)")
    ap.add_argument("--no-texture-pack", action="store_true", help="don't stage the texture pack")
    ap.add_argument("--keep", type=int, default=KEEP,
                    help=f"versions kept per destination after a publish, the new one included ({KEEP}); versions a "
                         "run holds are kept too")
    a = ap.parse_args(argv)
    if a.keep < 1:
        sys.exit("--keep is at least 1: the version in place")
    try:
        pack = packs.load(REPO / "recovered", dict(os.environ, T2D_PORT=str(locate.port())))
        game = Path(a.game).resolve() if a.game else pack.install()
    except packs.PackError as e:
        sys.exit(f"bad game pack: {e}")
    if not pack.vita:
        sys.exit("the game pack has no vita section (recovered/game-pack.json): nowhere to stage the data")
    data_remote = remote_dir(pack.vita.data)  # checked before the game is read
    stage_pack = not a.no_texture_pack and pack.vita.texture_pack is not None
    if not a.no_texture_pack and pack.vita.texture_pack is None:
        print("the game pack's vita section names no texture_pack: no texture pack staged")
    pack_remote, pack_name = texture_pack_remote(pack.vita.texture_pack) if stage_pack else (None, None)
    # Before anything is read or sent: no destination may replace another. The pack's destination is checked even
    # when it isn't staged this time, since it is still published beside the data.
    other_pack = texture_pack_remote(pack.vita.texture_pack)[0] if pack.vita.texture_pack else None
    checked_disjoint([data_remote, SCHEMAS_DEST, other_pack])
    pack_format = endpoint_format(pack_remote) if stage_pack else None
    if stage_pack and pack_format is None:
        sys.exit(f"the pack's vita.texture_pack {pack.vita.texture_pack} names no manifest format: its folder must be "
                 "<name>-f<format> (texture-pack-f5), so a VPK built for it always finds a pack of the format its host "
                 "reads (docs/vita.md, \"One folder per manifest format\"); nothing was read or sent")
    try:
        checked = build.check_game(game, pack)
    except build.Refused as e:
        sys.exit(f"refusing to read the game: {e}")
    print(f"{game} is {checked.build}, with Valve's steam_api64.dll ({checked.steam_api})")
    schemas = [a.schemas / f"{v}.bin" for v in SCHEMAS]
    for s in schemas:
        if not s.is_file():
            sys.exit(f"no {s}; run Radical's tools/typetrees/gen_schema.py {' '.join(SCHEMAS)}")
    # The pack is checked whole (its format, every page as the engine reads it) before anything is sent.
    if stage_pack:
        files, want = texture_pack_files(a.texture_pack, pack_name, checked.build, pack_format)
    root = build.install_root(game)
    send(data_files(root, root / pack.data), data_remote, a.dry_run, a.force, keep=a.keep)
    send([(s.resolve(), s.name) for s in schemas], SCHEMAS_DEST, a.dry_run, a.force, keep=a.keep)
    if stage_pack:
        send(files, pack_remote, a.dry_run, a.force, expect=want, keep=a.keep)


if __name__ == "__main__":
    main()
