"""The shader passes this port declares to Radical's texture substitution, and the check that the install's programs
are the ones the declarations were written for.

Radical redirects a draw from a stand-in to a page only through a pass the manifest declares (Radical's
runtime/render/texture_pack_manifest.h, docs/texture-pack.md). A declaration names a pair of the game's programs
by SHA-256 and says what the port knows about them, from the programs' disassembly (t2d-no-fate-vita's
docs/shaders.md, "Where they come from"):

  Unlit/NormalShader          o0 = tex2D(_MainTex, uv): it samples _MainTex once, with its own sampler, at the
                              vertex program's TEXCOORD0, which is the mesh's uv0 as it is (no _MainTex_ST).
  Unlit/ColorTransformShader  o0 = tex2D(_MainTex, uv) * _Color + _Coloff, all four channels; the same vertex
                              program. So it samples as NormalShader does, and with _Color 0 in all four
                              components the output is _Coloff whatever the texture holds (BitmapData.fillRect).
  Hidden/BlitCopy             Unity's: tex2D(_MainTex, TRANSFORM_TEX(uv, _MainTex)) * _Color. It samples at uv0
                              when _MainTex_ST is the identity, which Radical requires of any pass reading it.
                              Declared for Radical's draw check (--probe texture-pack draws with it).

Unlit/CRTShader samples at coordinates it computes, and isn't declared: its draws decode their source (it only ever
draws the camera's render texture).

The digests are Steam build 24040403's. read() asks Radical for the install's (radical.exe --probe programs, hidden
and silent) and the build fails if they aren't these: a declaration must not name programs it wasn't written for.
"""

import csv
import os
import shutil
import subprocess
from pathlib import Path

import port

SAMPLES_UV0, ZERO_INDEPENDENT = 1, 2
# (shader, kind, component mask, property): what each declaration says.
DECLARED = [
    ('Unlit/NormalShader', SAMPLES_UV0, 0, ''),
    ('Unlit/ColorTransformShader', SAMPLES_UV0 | ZERO_INDEPENDENT, 0xF, '_Color'),
    ('Hidden/BlitCopy', SAMPLES_UV0, 0, ''),
]
# Steam build 24040403: pass 0, no keywords (the shaders have none of their own), vertex and fragment SHA-256 of
# the DXBC, as radical.exe --probe programs prints them.
PINNED = {
    'Steam build 24040403': {
        'Unlit/NormalShader': ('3d618cd3050096736e64b83519ca3891cf5eca2ef7b2a25e681d06709a798af5',
                               '077c727e4bd5493ca828aedf81b3ff41795d9e2acdd3a3a776702c7b080555ed'),
        'Unlit/ColorTransformShader': ('3d618cd3050096736e64b83519ca3891cf5eca2ef7b2a25e681d06709a798af5',
                                       '108b688ce0d154ff81618b8840f85f002e4fdc563b755cb8bf1aa1a0921ecd75'),
        'Hidden/BlitCopy': ('22b5e3649275f591a3e9259be7f73193ad7e58556915be065a6c1aa2dcf813f4',
                            'a3e0427aec540a1619e169a5384330620e9620ee1f1a93fbf9c14b628867a904'),
    },
}


class Mismatch(Exception):
    pass


def read(game, build, radical=None, schemas=None, timeout=300):
    """The declarations, as (vs, ps, kind, mask, property) with digests as bytes, after checking that the install's
    programs are the pinned ones. Runs radical.exe --probe programs (hidden, silent, one frame) in work/programs."""
    pinned = PINNED.get(build)
    if not pinned:
        raise Mismatch(f'no program digests pinned for {build}')
    root = port.radical_root(radical)
    exe = port.radical_exe(radical)
    schemas = Path(schemas) if schemas else root / 'work' / 'typetrees'
    if not (schemas / '6000.0.60f1.bin').is_file():
        raise Mismatch(f'no type-tree schemas in {schemas} (Radical: python -I tools/typetrees/gen_schema.py 6000.0.60f1 '
                       '6000.0.51f1), or pass --schemas')
    work = port.inside_work(port.WORK / 'programs')
    if work.exists():
        shutil.rmtree(work)
    env = dict(os.environ, RADICAL_WINDOW='hidden', RADICAL_AUDIO='null',
               RADICAL_PROGRAMS_SHADERS=','.join(name for name, *_ in DECLARED))
    r = subprocess.run([str(exe), '--game', str(game), '--frames', '1', '--work', str(work), '--schemas', str(schemas),
                        '--probe', 'programs'], env=env, capture_output=True, text=True, errors='replace', timeout=timeout)
    tsv = work / 'run' / 'programs.tsv'
    if r.returncode != 0 or not tsv.is_file():
        tail = (r.stdout + r.stderr).strip().splitlines()[-5:]
        raise Mismatch(f'radical.exe --probe programs: exit {r.returncode}: ' + ' | '.join(tail))
    found = {}
    with open(tsv, encoding='utf-8', newline='') as fh:
        for row in csv.DictReader(fh, delimiter='\t'):
            if row['pass'] == '0' and row['keywords'] == '':
                found[row['shader']] = (row['vertex_sha256'], row['fragment_sha256'])
    out = []
    for name, kind, mask, prop in DECLARED:
        if found.get(name) != pinned[name]:
            raise Mismatch(f'{name}: the install has programs {found.get(name)}, the declaration was written for {pinned[name]}')
        vs, ps = pinned[name]
        out.append((bytes.fromhex(vs), bytes.fromhex(ps), kind, mask, prop))
    return out
