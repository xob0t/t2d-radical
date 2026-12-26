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
UNITY_MODULE_SHA256 = {
    'UnityEngine.AssetBundleModule.dll': 'fa40bfb473070cd718e27b277653a556c6d7407fa2eaf19546d5b65aaee3c99d',
    'UnityEngine.AudioModule.dll': 'a19a8ee503b3ed52a02796966a9153a5d55037057c1c96b5a886deb2a2d6b2c7',
    'UnityEngine.CoreModule.dll': '8345ec537f7d053663d2e208f2526556058d9d6c7485a04bf2d192c348bfe43f',
    'UnityEngine.ImageConversionModule.dll': '06488100aa7936aa28bb277dce6e348231bd43e23a84b1b9548b55517709c5c8',
    'UnityEngine.InputLegacyModule.dll': 'ac7278da0895302001ccd10576b080d3d406e3434ac981005e38d2f76f001f95',
    'UnityEngine.SharedInternalsModule.dll': 'efb1290e4af8b959195d452feee5c3ec1961f4aecd4a0068da2db1c749c693f3',
    'UnityEngine.TextRenderingModule.dll': '4c2ad785b9cf7a31baa243f20a75e393570fe9cfc862f6e5d6d93c3dd3607d31',
    'UnityEngine.UnityWebRequestAudioModule.dll': '20e55d62ae94b7415c17249682d9794628165eb1e721a68e577547c52ea0b435',
    'UnityEngine.UnityWebRequestModule.dll': '0e03bafd7e5b4e91f12c5dcc19f85677883d5f65dd043fb4c9814493da308f5f',
}
UNITY_6000_MODULES = tuple(UNITY_MODULE_SHA256.keys())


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


def verify_modules(managed_dir: Path, expected_digests: dict[str, str] | None = None) -> dict[str, str]:
    """Verifies every required Unity 6000.0.60f1 engine module exists and matches its pinned SHA-256."""
    managed = Path(managed_dir)
    digests = UNITY_MODULE_SHA256 if expected_digests is None else expected_digests
    verified = {}
    for name, want_sha in digests.items():
        p = managed / name
        if not p.is_file():
            raise FileNotFoundError(f'Missing Unity {UNITY_VERSION} module {p}')
        got_sha = _digest(p, 'sha256')
        if got_sha != want_sha:
            raise ValueError(
                f'Unity {UNITY_VERSION} module {p} SHA-256 mismatch: got {got_sha}, expected {want_sha}'
            )
        verified[name] = got_sha
    return verified


def extract_modules(out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    managed = out_dir / 'Managed'
    try:
        verify_modules(managed)
        return managed
    except (FileNotFoundError, ValueError):
        pass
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
                        got_sha = hashlib.sha256(data).hexdigest()
                        want_sha = UNITY_MODULE_SHA256[bn]
                        if got_sha != want_sha:
                            raise ValueError(
                                f'{pkg}: extracted {bn} SHA-256 mismatch: got {got_sha}, expected {want_sha}'
                            )
                        (managed / bn).write_bytes(data)
                        extracted[bn] = got_sha
    missing = sorted(wanted - set(extracted))
    if missing:
        raise ValueError(f'{pkg}: missing required Unity modules: {", ".join(missing)}')
    verify_modules(managed)
    (out_dir / 'manifest.json').write_text(
        json.dumps({'unity_version': UNITY_VERSION, 'pkg_sha256': PKG_SHA256, 'files': extracted}, indent=2, sort_keys=True) + '\n',
        encoding='utf-8',
    )
    print(f'extracted and verified {len(extracted)} Unity {UNITY_VERSION} modules into {managed}', flush=True)
    return managed


def main():
    if len(sys.argv) != 2:
        sys.exit('usage: python -I tools/unity_runtime.py <out_dir>')
    extract_modules(Path(sys.argv[1]))


if __name__ == '__main__':
    main()
