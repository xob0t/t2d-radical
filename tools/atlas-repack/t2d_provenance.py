"""The Rewind output the frame table is read from, bound to the checked game build through Radical's recovery
provenance (Radical's docs/recovered.md, "Pipeline"; docs/game-pack.md).

Radical's recover stage, run with this repo's game pack (`python -I recovered/build.py recover`), writes
work/recovered/rewind/assemblies and, beside it, provenance.json. The record names the pack, the build it checked
(its name and the SHA-256 of GameAssembly.dll and global-metadata.dat) and the SHA-256 of every assembly it wrote.
Rewind reads those two files and nothing else of the game, so an Assembly-CSharp.dll the record lists, from a record
of this build, is the recovered code of the build the build identity check just passed.

assembly_bytes() reads the assembly once, as a regular file, checks it against the record and returns the bytes it
checked: the frame table is read from those bytes, not from the path again. A folder without a record (the Vita
port's work/recover/assemblies, a copy, a hand-made DLL) is refused: nothing says which build it came from.
"""

import hashlib
import json
import os
import stat
from pathlib import Path

import port

PACK_NAME = 't2d'  # recovered/game-pack.json's name
ASSEMBLY = 'Assembly-CSharp.dll'


class Refused(Exception):
    pass


def default_assembly():
    return port.WORK / 'recovered' / 'rewind' / 'assemblies' / ASSEMBLY


def _regular(path):
    """The file's stat if it is a regular file and no link or other reparse point."""
    try:
        st = os.lstat(path)
    except OSError as e:
        raise Refused(f'{path}: {e.strerror}') from None
    if not stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode) or getattr(st, 'st_file_attributes', 0) & 0x400:
        raise Refused(f'{path}: not a regular file (a link, a reparse point or a folder)')
    return st


def assembly_bytes_with_record_sha256(asm, build):
    """Like assembly_bytes(), also returning the SHA-256 of the exact provenance.json bytes that verified the assembly."""
    asm = Path(asm) if asm else default_assembly()
    hashes = [h for h, name in port.KNOWN_BUILDS.items() if name == build]
    if len(hashes) != 1:
        raise Refused(f'{build}: not one of the builds these tools know')
    binary, metadata = hashes[0]
    folder = asm.parent
    record_path = folder.parent / 'provenance.json'
    if folder.name != 'assemblies' or asm.name != ASSEMBLY:
        raise Refused(f"{asm}: not <recover stage>/assemblies/{ASSEMBLY}")
    for d in (folder, folder.parent):
        st = os.lstat(d)
        if stat.S_ISLNK(st.st_mode) or getattr(st, 'st_file_attributes', 0) & 0x400:
            raise Refused(f'{d}: a link or reparse point')
    rec_before = _regular(record_path)
    try:
        record_bytes = record_path.read_bytes()
    except OSError as e:
        raise Refused(f'{record_path}: unreadable ({e})') from None
    rec_after = _regular(record_path)
    if (rec_before.st_size, rec_before.st_mtime_ns) != (rec_after.st_size, rec_after.st_mtime_ns) or len(record_bytes) != rec_before.st_size:
        raise Refused(f'{record_path}: changed while it was read')
    try:
        record = json.loads(record_bytes.decode('utf-8'))
    except ValueError as e:
        raise Refused(f'{record_path}: unreadable ({e})') from None
    record_sha = hashlib.sha256(record_bytes).hexdigest()
    want = {
        'format': 1,
        'stage': 'recover',
    }
    for k, v in want.items():
        if record.get(k) != v:
            raise Refused(f'{record_path}: {k} is {record.get(k)!r}, not {v!r}')
    if (record.get('pack') or {}).get('name') != PACK_NAME:
        raise Refused(f"{record_path}: made with pack {(record.get('pack') or {}).get('name')!r}, not {PACK_NAME!r}")
    game = record.get('game') or {}
    if game.get('build') != build or game.get('binary') != binary or game.get('metadata') != metadata:
        raise Refused(f"{record_path}: recovered from {game.get('build')!r} (GameAssembly.dll {game.get('binary')}, "
                      f"global-metadata.dat {game.get('metadata')}), not the checked {build}")
    listed = (record.get('outputs') or {}).get('assemblies/' + ASSEMBLY)
    if not listed:
        raise Refused(f'{record_path}: lists no assemblies/{ASSEMBLY}')
    before = _regular(asm)
    data = asm.read_bytes()
    after = _regular(asm)
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or len(data) != before.st_size:
        raise Refused(f'{asm}: changed while it was read')
    digest = hashlib.sha256(data).hexdigest()
    if digest != listed:
        raise Refused(f'{asm}: SHA-256 {digest}, but the recover stage wrote {listed}')
    return data, record_path, record_sha


def assembly_bytes(asm, build):
    """The verified bytes of the recover stage's Assembly-CSharp.dll for `build` (the name check_game returned)."""
    data, record_path, _record_sha = assembly_bytes_with_record_sha256(asm, build)
    return data, record_path
