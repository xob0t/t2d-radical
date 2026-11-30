# Adapted from the T2D Vita port (t2d-no-fate-vita, tools/downgrade/atlas/frametable.py at 5a6af17), MIT,
# (c) 2026 xob0t. Changed: no native.py fallback (the Rewind build.py pins leaves no gaps in the tables; a gap is
# an error here); read() takes the assembly's verified bytes; the command line runs the ownership check and reads
# only the recover stage's output its provenance record binds to the checked build, and writes only under work/.
# ruff: noqa: SIM115, TRY004, UP031
"""The game's frame table: for every image row of AssetsPack, its sheet size and, per frame, the texture pack, the
rect in that pack and the trim. Read from the IL of Rewind's Assembly-CSharp.dll (no C# text parsing):

  AssetsPack.staticInit2                 imageclassname (row -> Assets.IMAGE_* id)
  AssetsPack.staticInit                  imagewidth, imageheight, imagetexframes_sfw, imagetexframes_sfh (blobs)
  AssetsPack.staticInit5..13             imagetexframes_tex, uvx, uvy, uvw, uvh, frw, frh, ofx, ofy (jagged)
  Assets..cctor                          IMAGE_*, MAP_* constants

If Rewind left gaps in staticInit6..9 (calls to its __Rewind helpers in the method, elements nobody stored), the
read fails. Without gaps, an element nobody stored is 0, as the C# compiler leaves default values out of
initialisers.

Rects are in pack pixels, y from the bottom (Unity's UV origin); the PNG row of a rect's top is 4096 - y - h.

Usage: python -I -B tools/atlas-repack/frametable.py --out work/<file>.json [--game <T2D>] [--radical <checkout>]
           [--asm <recover stage>/assemblies/Assembly-CSharp.dll]

The default --asm is this repo's work/recovered/rewind/assemblies/Assembly-CSharp.dll, from
`python -I recovered/build.py recover`. pack.py reads the table the same way (provenance.py).
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import il  # noqa: E402

PACK = 'com.bitmapbureau.terminator.AssetsPack'
ASSETS = 'com.bitmapbureau.terminator.Assets'
PACK_SIZE = 4096
JAGGED = [
    ('tex', 'staticInit5', 'imagetexframes_tex'),
    ('uvx', 'staticInit6', 'imagetexframes_uvx'),
    ('uvy', 'staticInit7', 'imagetexframes_uvy'),
    ('uvw', 'staticInit8', 'imagetexframes_uvw'),
    ('uvh', 'staticInit9', 'imagetexframes_uvh'),
    ('frw', 'staticInit10', 'imagetexframes_frw'),
    ('frh', 'staticInit11', 'imagetexframes_frh'),
    ('ofx', 'staticInit12', 'imagetexframes_ofx'),
    ('ofy', 'staticInit13', 'imagetexframes_ofy'),
]
BLOBS = ['imagewidth', 'imageheight', 'imagetexframes_sfw', 'imagetexframes_sfh']


def constants(asm):
    """Assets' int constants: ldc.i4 then stsfld Assets::NAME, in its static constructor."""
    out = {}
    prev = None
    for ins in asm.body(asm.method(ASSETS, '.cctor')):
        if ins.op == 0x80 and prev is not None:
            _kind, (owner, name, _) = asm.token(ins.arg)
            if owner == ASSETS and (name.startswith(('IMAGE_', 'MAP_'))):
                if 0x16 <= prev.op <= 0x1E:
                    out[name] = prev.op - 0x16
                elif prev.op == 0x15:
                    out[name] = -1
                elif prev.op in (0x1F, 0x20):
                    out[name] = prev.arg
        prev = ins
    return out


def blob_fields(asm):
    """The int[] tables staticInit fills with InitializeArray: the field each ldtoken'd blob ends up in."""
    out = {}
    token = None
    for ins in asm.body(asm.method(PACK, 'staticInit')):
        if ins.op == 0xD0:
            kind, val = asm.token(ins.arg)
            if kind == 'field':
                token = val[2]
        elif ins.op == 0x80:
            kind, (owner, name, _) = asm.token(ins.arg)
            if owner == PACK and name in BLOBS and token is not None:
                out[name] = asm.blob_ints(token)
                token = None
    missing = [b for b in BLOBS if b not in out]
    if missing:
        raise ValueError(f'AssetsPack.staticInit: no blob for {missing}')
    return out


def jagged(asm, method, field):
    statics, markers = asm.run(asm.method(PACK, method))
    arr = statics.get((PACK, field))
    if not isinstance(arr, list):
        raise ValueError(f'{method}: {field} is not stored as an array')
    return arr, markers


def read(asm, log=print):
    """The table, from the assembly's bytes (or its path, for tests on synthetic assemblies)."""
    asm = il.Assembly(asm)
    consts = constants(asm)
    statics, _ = asm.run(asm.method(PACK, 'staticInit2'), {(ASSETS, k): v for k, v in consts.items()})
    cls = statics[(PACK, 'imageclassname')]
    n = len(cls)
    blobs = blob_fields(asm)
    tables, gaps = {}, {}
    for key, method, field in JAGGED:
        arr, markers = jagged(asm, method, field)
        if len(arr) != n:
            raise ValueError('%s has %d rows, imageclassname %d' % (field, len(arr), n))
        holes = [(i, j) for i, row in enumerate(arr) for j, v in enumerate(row or []) if v is None]
        if any(row is None for row in arr):
            raise ValueError(f'{field}: rows never stored: {[i for i, r in enumerate(arr) if r is None][:10]}')
        gaps[key] = {'markers': markers, 'unset': len(holes)}
        if holes and markers and key.startswith('uv'):
            raise SystemExit(
                '%s: Rewind left %d gaps in %s; this Rewind output cannot give the frame table (the T2D port native.py '
                'can fill them from GameAssembly.dll)' % (field, len(holes), method)
            )
        for row in arr:
            for j, v in enumerate(row):
                if v is None:
                    row[j] = 0
        tables[key] = arr
    names = {}
    for k, v in sorted(consts.items()):
        if k.startswith('IMAGE_') and not k.startswith('IMAGE_ARRAY_'):  # IMAGE_ARRAY_* index arrayentries
            names.setdefault(v, k)
    images, problems = [], []
    for i in range(n):
        frames = []
        for j in range(len(tables['tex'][i])):
            g = {k: tables[k][i][j] for k, _, _ in JAGGED}
            x, y, uw, uh = (round(g[k] * PACK_SIZE) for k in ('uvx', 'uvy', 'uvw', 'uvh'))
            for k, v in (('uvx', x), ('uvy', y), ('uvw', uw), ('uvh', uh)):
                if abs(g[k] * PACK_SIZE - v) > 1e-6:
                    problems.append('row %d frame %d: %s * 4096 = %r, not whole' % (i, j, k, g[k] * PACK_SIZE))
            if (uw, uh) != (g['frw'], g['frh']):
                problems.append(
                    'row %d frame %d: uv size %dx%d, trimmed size %dx%d' % (i, j, uw, uh, g['frw'], g['frh'])
                )
            frames.append({'pack': g['tex'], 'x': x, 'y': y, 'w': uw, 'h': uh, 'ox': g['ofx'], 'oy': g['ofy']})
        images.append(
            {
                'row': i,
                'id': cls[i],
                'name': names.get(cls[i], '#%d' % cls[i]),
                'width': blobs['imagewidth'][i],
                'height': blobs['imageheight'][i],
                'sfw': blobs['imagetexframes_sfw'][i],
                'sfh': blobs['imagetexframes_sfh'][i],
                'frames': frames,
            }
        )
    return {
        'rows': n,
        'pack_size': PACK_SIZE,
        'images': images,
        'constants': consts,
        'gaps': gaps,
        'problems': problems,
    }


def main():
    import port
    import provenance

    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--game', default=str(port.STEAM_GAME), help='T2D install (read only, after the ownership check)')
    ap.add_argument('--radical', help='Radical checkout, for radical.exe --check-steam-api (default: tools/port.py)')
    ap.add_argument('--asm', help="the recover stage's Assembly-CSharp.dll (default: work/recovered/rewind/assemblies)")
    ap.add_argument('--out', required=True, help='a file under work/')
    a = ap.parse_args()
    try:
        build = port.check_game(a.game, a.radical)
        data, record = provenance.assembly_bytes(a.asm, build)
    except (port.Refused, provenance.Refused) as e:
        sys.exit(f'refusing to read the frame table: {e}')
    out = port.inside_work(a.out)
    t = read(data)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, 'w', encoding='utf-8') as fh:
        json.dump(t, fh, separators=(',', ':'))
    print('%s, %s: rows %d, frames %d, problems %d' % (build, record, t['rows'], sum(len(i['frames']) for i in t['images']),
                                                       len(t['problems'])))
    for p in t['problems'][:20]:
        print('  ' + p)


if __name__ == '__main__':
    main()
