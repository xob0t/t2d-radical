"""Fetches the 9 Unity 6000.0.60f1 engine modules T2D's browser AOT pipeline links against.

Reads Unity's public "Windows Build Support (Mono)" .pkg (xar + gzip'd cpio) as data — no Unity Editor,
Hub, installer, or sign-in required. Pinned by exact size, MD5, and SHA-256.

Usage:
    python -I tools/unity_runtime.py <out_dir>
"""

import gzip
import hashlib
import io
import json
import struct
import sys
import urllib.request
import zlib
from pathlib import Path
from xml.etree import ElementTree

UNITY_VERSION = '6000.0.60f1'
UNITY_CHANGESET = '61dfb374e36f'
PKG_URL = (
    f'https://download.unity3d.com/download_unity/{UNITY_CHANGESET}/MacEditorTargetInstaller/'
    f'UnitySetup-Windows-Mono-Support-for-Editor-{UNITY_VERSION}.pkg'
)
PKG_SIZE = 309038710
PKG_MD5 = 'd7ca3fe5319e0ec3728f6d01fd7d3720'
PKG_SHA256 = '14939a6bfdb34795324dd43943fe6c159139a8ac85090d3014a994998b0d80ae'

MODULES_PREFIX = './Variations/win64_player_nondevelopment_mono/Data/Managed/'
UNITY_6000_MODULES = (
    'UnityEngine.AssetBundleModule.dll',
    'UnityEngine.AudioModule.dll',
    'UnityEngine.CoreModule.dll',
    'UnityEngine.ImageConversionModule.dll',
    'UnityEngine.InputLegacyModule.dll',
    'UnityEngine.SharedInternalsModule.dll',
    'UnityEngine.TextRenderingModule.dll',
    'UnityEngine.UnityWebRequestAudioModule.dll',
    'UnityEngine.UnityWebRequestModule.dll',
)


def _digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


class _Window(io.RawIOBase):
    def __init__(self, f, offset: int, length: int):
        self.f, self.start, self.end, self.pos = f, offset, offset + length, offset

    def readable(self):
        return True

    def readinto(self, b):
        n = min(len(b), self.end - self.pos)
        if n <= 0:
            return 0
        self.f.seek(self.pos)
        data = self.f.read(n)
        b[:len(data)] = data
        self.pos += len(data)
        return len(data)


def _xar_member(pkg: Path, member: str, f):
    magic, header_size, _, toc_len, _ = struct.unpack('>4sHHQQ', f.read(24))
    if magic != b'xar!':
        raise ValueError(f'{pkg}: not a xar archive')
    f.seek(header_size)
    toc = ElementTree.fromstring(zlib.decompress(f.read(toc_len)))
    heap = header_size + toc_len

    def find(node, parts):
        for child in node.findall('file'):
            if child.findtext('name') == parts[0]:
                return child if len(parts) == 1 else find(child, parts[1:])
        return None

    node = find(toc.find('toc'), member.split('/'))
    if node is None:
        raise ValueError(f'{pkg}: missing xar member {member}')
    data = node.find('data')
    if 'octet-stream' not in data.find('encoding').get('style', ''):
        raise ValueError(f'{pkg}: {member} is not stored uncompressed')
    return _Window(f, heap + int(data.findtext('offset')), int(data.findtext('length')))


def _cpio_files(stream):
    def read(n):
        b = stream.read(n)
        if len(b) != n:
            raise EOFError('truncated cpio')
        return b

    while True:
        m = read(6)
        if m == b'070707':
            h = read(70)
            namesize, filesize = int(h[53:59], 8), int(h[59:70], 8)
            name = read(namesize)[:-1].decode('utf-8')
            pad_name = pad_data = 0
        elif m in (b'070701', b'070702'):
            h = read(104)
            namesize, filesize = int(h[88:96], 16), int(h[48:56], 16)
            name = read(namesize)[:-1].decode('utf-8')
            pad_name, pad_data = (-(110 + namesize)) % 4, (-filesize) % 4
        else:
            raise ValueError(f'unknown cpio header {m!r}')
        if pad_name:
            read(pad_name)
        if name == 'TRAILER!!!':
            return
        data = read(filesize)
        if pad_data:
            read(pad_data)
        yield name, data


def fetch_pkg(downloads_dir: Path) -> Path:
    target = downloads_dir / PKG_URL.rsplit('/', 1)[1]
    if target.is_file() and target.stat().st_size == PKG_SIZE and _digest(target, 'sha256') == PKG_SHA256:
        return target
    downloads_dir.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + '.part')
    print(f'downloading {PKG_URL}', flush=True)
    req = urllib.request.Request(PKG_URL, headers={'User-Agent': 't2d-radical-runtime-fetch'})
    with urllib.request.urlopen(req) as resp, open(tmp, 'wb') as out_fh:
        while chunk := resp.read(1 << 20):
            out_fh.write(chunk)
    size = tmp.stat().st_size
    got_sha = _digest(tmp, 'sha256')
    got_md5 = _digest(tmp, 'md5')
    if size != PKG_SIZE or got_sha != PKG_SHA256 or got_md5 != PKG_MD5:
        tmp.unlink(missing_ok=True)
        raise ValueError(f'Unity {UNITY_VERSION} pkg mismatch: size={size} sha256={got_sha} md5={got_md5}')
    tmp.replace(target)
    return target


def extract_modules(out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    managed = out_dir / 'Managed'
    if all((managed / name).is_file() for name in UNITY_6000_MODULES):
        return managed
    pkg = fetch_pkg(out_dir / 'downloads')
    managed.mkdir(parents=True, exist_ok=True)
    wanted = set(UNITY_6000_MODULES)
    extracted = {}
    with open(pkg, 'rb') as f:
        payload = _xar_member(pkg, 'TargetSupport.pkg.tmp/Payload', f)
        with gzip.GzipFile(fileobj=payload) as gz:
            for name, data in _cpio_files(gz):
                if name.startswith(MODULES_PREFIX):
                    bn = name[len(MODULES_PREFIX):]
                    if bn in wanted:
                        (managed / bn).write_bytes(data)
                        extracted[bn] = hashlib.sha256(data).hexdigest()
    missing = sorted(wanted - set(extracted))
    if missing:
        raise ValueError(f'{pkg}: missing required Unity modules: {", ".join(missing)}')
    (out_dir / 'manifest.json').write_text(
        json.dumps({'unity_version': UNITY_VERSION, 'pkg_sha256': PKG_SHA256, 'files': extracted}, indent=2, sort_keys=True) + '\n',
        encoding='utf-8',
    )
    print(f'extracted {len(extracted)} Unity {UNITY_VERSION} modules into {managed}', flush=True)
    return managed


def main():
    if len(sys.argv) != 2:
        sys.exit('usage: python -I tools/unity_runtime.py <out_dir>')
    extract_modules(Path(sys.argv[1]))


if __name__ == '__main__':
    main()
