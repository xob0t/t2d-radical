"""The shader passes this port declares to Radical's texture substitution, and the check that the install's programs
are the ones the declarations were written for.

Radical redirects a draw from a stand-in to a page only through a pass the manifest declares (Radical's
runtime/render/texture_pack_manifest.h, docs/texture-pack.md, format 3). A declaration names a pair of the game's
programs by SHA-256, and the pair of Cg programs Radical runs for them on GXM by their Cg digests, and says what the
port knows about both. kSamplesUV0 covers every use of _MainTex and of the mesh's uv0 in the pass: _MainTex is sampled
once, with its own sampler, at an interpolant the vertex program writes from TEXCOORD0 (as it is, or through
_MainTex_ST); uv0 reaches nothing else, neither the position nor another interpolant nor another texture's
coordinate; and the output depends on _MainTex only through that sample.

Checked on 2026-11-30 against the disassembly of the game's DXBC (d3dcompiler_47's D3DDisassemble, through
t2d-no-fate-vita's tools/downgrade/shaders/extract.py; output kept in work/) and against the Cg programs GXM runs for
them (this port's recovered/cg for the game's two, Radical's built-in program for Hidden/BlitCopy):

  Unlit/NormalShader          vs: o0 (SV_POSITION) from v0 (POSITION) and cb0/cb1 alone; `mov o1.xy, v1.xyxx`,
                              v1 = TEXCOORD0, its only use. ps: `sample o0, v1.xy, t0, s0`, v1's only use; t0/s0
                              are _MainTex and its sampler, the only texture. Cg: o_texcoord = texcoord;
                              tex2D(_MainTex, texcoord).
  Unlit/ColorTransformShader  vs: NormalShader's (the same DXBC). ps: `sample r0, v1.xy, t0, s0` then
                              `mad o0, r0, cb0[2] (_Color), cb0[3] (_Coloff)`: v1 and t0 used once each; with _Color 0
                              in all four components the output is _Coloff whatever the texture holds
                              (BitmapData.fillRect). Cg: saturate(tex2D(_MainTex, texcoord) * _Color + _Coloff), the
                              same uses (saturate is D3D11's UNORM clamp, and keeps the independence).
  Hidden/BlitCopy             vs: o0 from v0 alone; `mad o1.xy, v1.xy, cb0[2].xy, cb0[2].zw` (_MainTex_ST), v1's
                              only use. ps: `sample r0, v1.xy, t0, s0` then `mul o0, r0, cb0[3]` (_Color).
                              Cg: texcoord * _MainTex_ST.xy + _MainTex_ST.zw; tex2D(_MainTex, texcoord) * _Color.
                              Declared for Radical's draw check (--probe texture-pack draws with it).

Unlit/CRTShader samples at coordinates it computes, and isn't declared: its draws decode their source (it only ever
draws the camera's render texture).

The DXBC digests are Steam build 24040403's; the Cg digests are those of the Cg programs as Radical computes them
(radical.exe --probe programs --cg-programs recovered/cg/cg-programs.txt prints both). read() asks Radical for the
install's and the build fails if any isn't pinned here: a declaration must not name programs it wasn't checked against.
A change to one of the Cg programs (recovered/cg, or Radical's built-in Hidden/BlitCopy) changes its digest, and the
pack can't be built until the program is checked again and its digest pinned.
"""

import csv
import hashlib
import json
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


# The Cg programs of the declared passes (recovered/cg, byte for byte what Radical's runtime/render/vita_programs.cpp
# held at xob0t/radical PR #22; Hidden/BlitCopy is Radical's built-in program): the vertex and fragment Cg digests
# radical.exe --probe programs prints for build 24040403's variants (the digest covers the program's source, its defines
# and the binding layout, which come from the game's reflection data).
PINNED_CG = {
    'Steam build 24040403': {
        'Unlit/NormalShader': ('e576a4c111c49403d2fd4e5dad0d0bc3721ae6ff0b2d35313e0c0a4478ebab7a',
                               'e01c0d242076537e5958d6032653cb435454035d878e6db616d941f6b54b677f'),
        'Unlit/ColorTransformShader': ('e576a4c111c49403d2fd4e5dad0d0bc3721ae6ff0b2d35313e0c0a4478ebab7a',
                                       '1926ba1934736d4d6e467a332f141f9ddb442aca21a11dfca2701b6888dd099d'),
        'Hidden/BlitCopy': ('b8179f83d7ac33aed48c85872d2a22b8c4b7330d211eefa7a07f0e04297f384f',
                            '6c97234b94d30570bee26a952a4fa65d18d59ee7879a686e790380317e633996'),
    },
}


# T2D's Cg programs (the game pack's vita.cg_programs), which radical.exe loads to compute the digests GXM would run.
CG_PROGRAMS = Path(__file__).resolve().parents[2] / 'recovered' / 'cg' / 'cg-programs.txt'


class Mismatch(Exception):
    pass


def probe_assembly(build):
    """The host loads GameAssembly even for a one-frame probe. Only use a matching offline package."""
    base = port.WORK / 'recovered-build'
    configured = os.environ.get('T2D_PROBE_BUILD')
    for package in ([Path(configured).resolve()] if configured else [base / 'x64-dn2cpp', base / 'x64']):
        info = package / 'build-info.json'
        if not info.is_file():
            continue
        record = json.loads(info.read_text(encoding='utf-8'))
        if (record.get('pack'), record.get('arch'), record.get('game_build')) != ('t2d', 'x64', build):
            continue
        dll = package / 'GameAssembly.dll'
        files = [dll]
        args = ['--game-assembly', str(dll)]
        if record.get('backend') != 'dn2cpp':
            data = package / 'Data' / 'il2cpp_data'
            files.append(data / 'Metadata' / 'global-metadata.dat')
            args.extend(['--il2cpp-data', str(data)])
        if all(p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == record.get(p.name) for p in files):
            return args
    raise Mismatch('shader probe needs a recovered T2D PC package matching this build. Run '
                   'python -I recovered/build.py --arch x64 --backend dn2cpp or set T2D_PROBE_BUILD to its directory')


def read(game, build, radical=None, schemas=None, timeout=300):
    """The declarations, as (vs, ps, cg_vs, cg_ps, kind, mask, property) with digests as bytes, after checking that
    the install's programs and Radical's Cg programs for them are the pinned ones. Runs radical.exe --probe programs
    (hidden, silent, one frame) in work/programs."""
    pinned, pinned_cg = PINNED.get(build), PINNED_CG.get(build)
    if not pinned or not pinned_cg:
        raise Mismatch(f'no program digests pinned for {build}')
    root = port.radical_root(radical)
    exe = port.radical_exe(radical)
    # radical.exe takes --cg-programs from vita_target 8 on (xob0t/radical#86); an older one would refuse the option, or
    # (before it built T2D's programs out) give digests of programs this port no longer pins.
    try:
        vita_target = json.loads((root / 'tools' / 'api.json').read_text(encoding='utf-8')).get('vita_target')
    except (OSError, ValueError) as e:
        raise Mismatch(f'{root}: no readable tools/api.json ({e})') from None
    if not isinstance(vita_target, int) or vita_target < 8:
        raise Mismatch(f'Radical at {root} has vita_target API {vita_target}: --probe programs needs 8 or later, whose '
                       "radical.exe loads this port's Cg programs (--cg-programs); update Radical")
    schemas = Path(schemas) if schemas else root / 'work' / 'typetrees'
    if not (schemas / '6000.0.60f1.bin').is_file():
        raise Mismatch(f'no type-tree schemas in {schemas} (Radical: python -I tools/typetrees/gen_schema.py 6000.0.60f1 '
                       '6000.0.51f1), or pass --schemas')
    assembly = probe_assembly(build)
    work = port.inside_work(port.WORK / 'programs')
    if work.exists():
        shutil.rmtree(work)
    env = dict(os.environ, RADICAL_WINDOW='hidden', RADICAL_AUDIO='null',
               RADICAL_PROGRAMS_SHADERS=','.join(name for name, *_ in DECLARED))
    r = subprocess.run([str(exe), '--game', str(game), *assembly, '--frames', '1', '--work', str(work), '--schemas', str(schemas),
                        '--cg-programs', str(CG_PROGRAMS), '--probe', 'programs'],
                       env=env, capture_output=True, text=True, errors='replace', timeout=timeout)
    tsv = work / 'run' / 'programs.tsv'
    if r.returncode != 0 or not tsv.is_file():
        tail = (r.stdout + r.stderr).strip().splitlines()[-5:]
        raise Mismatch(f'radical.exe --probe programs: exit {r.returncode}: ' + ' | '.join(tail))
    found = {}
    with open(tsv, encoding='utf-8', newline='') as fh:
        for row in csv.DictReader(fh, delimiter='\t'):
            if row['pass'] == '0' and row['keywords'] == '':
                found[row['shader']] = ((row['vertex_sha256'], row['fragment_sha256']),
                                        (row.get('vertex_cg_sha256', ''), row.get('fragment_cg_sha256', '')))
    out = []
    for name, kind, mask, prop in DECLARED:
        dxbc, cg = found.get(name, (None, None))
        if dxbc != pinned[name]:
            raise Mismatch(f'{name}: the install has programs {dxbc}, the declaration was written for {pinned[name]}')
        if cg != pinned_cg[name]:
            raise Mismatch(f"{name}: the Cg programs for it are {cg}, the declaration was checked against "
                           f"{pinned_cg[name]}: check the changed program (recovered/cg, or Radical's built-in "
                           'Hidden/BlitCopy) and pin it')
        (vs, ps), (cg_vs, cg_ps) = pinned[name], pinned_cg[name]
        out.append((bytes.fromhex(vs), bytes.fromhex(ps), bytes.fromhex(cg_vs), bytes.fromhex(cg_ps), kind, mask, prop))
    return out
