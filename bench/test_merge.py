#!/usr/bin/env python3
"""Check --merge and tools/glb_atlas.py: one mesh, one primitive, one material, and every point of a
part with the colour, metal, roughness, clearcoat and light that it had.

Run with BOB=/path/to/bob python3 bench/test_merge.py. Skipped without Pillow, which
glb_atlas.py needs.
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from PIL import Image
except ImportError:
    sys.exit(print('skip: needs Pillow'))

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import glb_atlas  # noqa: E402
from glb_shapes import numbers  # noqa: E402
from glb_uv import placed, places, read_glb, write_glb  # noqa: E402

BOB = Path(os.environ.get('BOB', ROOT / 'bazel-bin/bob')).resolve()

PLAIN = '''a = box(1,1,1) | mat("red", color=(0.8,0.1,0.1))
b = sphere(0.5, segs=12, rings=6) | move(2,0,0) | mat("gold")
c = cylinder(0.5, 1) | move(4,0,0) | mat("plastic", color=(0.1,0.5,0.2))
d = box(1,1,1) | move(6,0,0) | mat("lamp", color=(0,0,0), emissive=(1,0.5,0), emission=5)
e = box(1,1,1) | move(8,0,0) | mat("steel") | smooth(0)
f = box(1,1,1) | move(10,0,0) | mat("other red", color=(0.8,0.1,0.1)) | pivot("base")
'''
PICTURED = '''p = box(1,1,1) | move(0,3,0) | unwrap() | mat("sign", texture="sign.png")
q = cylinder(0.5, 1) | move(3,3,0) | unwrap() | mat("tint", color=(0.5,1,0.7), texture="sign.png", rough_tex="rough.png", metallic=0.4)
r = box(1,1,1) | move(6,3,0) | unwrap() | mat("bumps", color=(1,1,1), texture="tall.png", normal_tex="rough.png", bump=0.5)
s = box(1,1,1) | move(9,3,0) | unwrap() | mat("screen", texture="tall.png", emissive=(1,1,1), emission=3)
'''
REST = '''glass_part = box(1,1,1) | move(0,6,0) | mat("glass")
cloth_part = box(1,1,1) | move(3,6,0) | mat("velvet")
boxed_part = box(1,1,1) | move(6,6,0) | mat("x", texture="sign.png")
moving_part = box(1,1,1) | move(9,6,t) | mat("steel")
render(frames=4, fps=4)
'''


def linear(x):
    return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4


class Look:
    """The triangles of a GLB in the scene, and what it shows at a point of one."""

    def __init__(self, path):
        self.doc, self.binary = read_glb(path)
        self.images = {}
        self.triangles = {}
        for mesh, spots in zip(self.doc['meshes'], places(self.doc)):
            for prim in mesh['primitives']:
                at = prim['attributes']
                pos, nrm, idx = (numbers(self.doc, self.binary, i) for i in (at['POSITION'], at['NORMAL'], prim['indices']))
                uv = numbers(self.doc, self.binary, at['TEXCOORD_0']) if 'TEXCOORD_0' in at else [(0, 0)] * len(pos)
                material = self.doc['materials'][prim['material']]
                for m, nodes in spots:
                    p, n = placed(m, pos, nrm)
                    for k in range(0, len(idx), 3) if nodes else ():
                        c = [i for i, in idx[k:k + 3]]
                        self.triangles[tuple(tuple(round(x, 3) + 0.0 for x in p[i] + n[i]) for i in c)] = (material, [uv[i] for i in c])

    def texel(self, holder, key, uv, colour):
        if key not in holder:
            return (1, 1, 1)
        i = holder[key]['index']
        if i not in self.images:
            view = self.doc['bufferViews'][self.doc['images'][self.doc['textures'][i]['source']]['bufferView']]
            self.images[i] = Image.open(io.BytesIO(self.binary[view['byteOffset']:view['byteOffset'] + view['byteLength']])).convert('RGB')
        im = self.images[i]
        x, y = uv[0] * im.width - 0.5, uv[1] * im.height - 0.5
        out = [0, 0, 0]
        for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
            share = (x % 1 if dx else 1 - x % 1) * (y % 1 if dy else 1 - y % 1)
            c = im.getpixel(((int(x // 1) + dx) % im.width, (int(y // 1) + dy) % im.height))
            out = [o + share * (linear(v / 255) if colour else v / 255) for o, v in zip(out, c)]
        return out

    def at(self, triangle, weights):
        m, corners = self.triangles[triangle]
        uv = [sum(w * c[k] for w, c in zip(weights, corners)) for k in (0, 1)]
        pbr, ext = m['pbrMetallicRoughness'], m.get('extensions', {})
        coat = ext.get('KHR_materials_clearcoat', {})
        finish = self.texel(pbr, 'metallicRoughnessTexture', uv, False)
        power = ext.get('KHR_materials_emissive_strength', {}).get('emissiveStrength', 1)
        normal = [(x - 0.5) * m['normalTexture'].get('scale', 1) for x in self.texel(m, 'normalTexture', uv, False)[:2]] if 'normalTexture' in m else [0, 0]
        return ([f * x for f, x in zip(pbr.get('baseColorFactor', (1, 1, 1)), self.texel(pbr, 'baseColorTexture', uv, True))]
                + [finish[1] * pbr.get('roughnessFactor', 1), finish[2] * pbr.get('metallicFactor', 1)]
                + [coat.get('clearcoatFactor', 0) * self.texel(coat, 'clearcoatTexture', uv, False)[0]] + normal
                + [power * f * x for f, x in zip(m.get('emissiveFactor', (0, 0, 0)), self.texel(m, 'emissiveTexture', uv, True))])


class Merge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        for name, size, dot in (('sign.png', (48, 24), lambda x, y: (x * 5, y * 10, x * 7 % 256)), ('rough.png', (16, 16), lambda x, y: (100 + abs(x - 8) * 8,) * 3),
                                ('tall.png', (20, 60), lambda x, y: (255 - y * 4, x * 12, 60))):
            im = Image.new('RGB', size)
            im.putdata([dot(x, y) for y in range(size[1]) for x in range(size[0])])
            im.save(self.dir / name)

    def bob(self, *args, script):
        return subprocess.run([BOB, *args, '-'], input=script, text=True, capture_output=True, check=True, cwd=self.dir)

    def same_look(self, old, new):
        a, b = Look(old), Look(new)
        self.assertEqual(a.triangles.keys(), b.triangles.keys())
        for t in a.triangles:
            for w in ((0.98, 0.01, 0.01), (0.01, 0.98, 0.01), (0.01, 0.01, 0.98), (0.3, 0.3, 0.4), (0.6, 0.1, 0.3)):
                for x, y in zip(a.at(t, w), b.at(t, w)):
                    self.assertAlmostEqual(x, y, delta=0.012 * max(1, x))

    def one(self, path, name):
        doc, binary = read_glb(path)
        mesh = next(m for m in doc['meshes'] if m['name'] == name)
        self.assertEqual(len(mesh['primitives']), 1)
        self.assertEqual(sum(m['name'] == name for m in doc['meshes']), 1)
        self.assertEqual(len({p['material'] for m in doc['meshes'] for p in m['primitives']}), len(doc['materials']))
        subprocess.run([sys.executable, ROOT / 'bench/check_glb.py', path], check=True, capture_output=True)
        return doc, numbers(doc, binary, mesh['primitives'][0]['attributes']['TEXCOORD_0'])

    def closed(self, path):
        for part in json.loads(self.bob('eval', '--json', script=f'load("{path}", parts=true)').stdout)['parts'].values():
            self.assertTrue(part['watertight'])

    def test_plain_colours_become_one_mesh(self):
        self.bob('eval', '-q', '--scene', '--out', 'a.glb', script=PLAIN)
        done = self.bob('eval', '--merge', '--out', 'b.glb', script=PLAIN)
        self.assertNotIn('--merge', done.stderr)
        doc, uv = self.one(self.dir / 'b.glb', 'merged')
        self.assertEqual((len(doc['meshes']), len(doc['materials']), len(doc['nodes'])), (1, 1, 1))
        # Two parts look the same: five squares, so four in a row, with all UVs in their middles.
        self.assertEqual(len(set(uv)), 5)
        self.assertTrue(all(x * 4 % 1 == 0.5 for t in uv for x in t))
        self.same_look(self.dir / 'a.glb', self.dir / 'b.glb')
        self.closed('b.glb')

    def test_what_does_not_fit_is_named(self):
        done = self.bob('eval', '--merge', '--out', 'b.glb', script=PLAIN + PICTURED + REST)
        for name, why in (('glass_part', 'see-through'), ('cloth_part', 'sheen'), ('boxed_part', 'textured'), ('moving_part', 'moving'), ('p', 'textured')):
            self.assertIn(f'{name} ({why})', done.stderr)
        doc, _ = self.one(self.dir / 'b.glb', 'merged')
        self.assertEqual(len(doc['meshes']), 9)
        moved = {c['target']['node'] for a in doc['animations'] for c in a['channels']}
        self.assertEqual([doc['nodes'][i]['name'] for i in moved], ['moving_part'])

    def test_script_units_and_groups(self):
        script = 'units("mm")\n' + PLAIN + 'group("g", ["a", "b"], pivot=(1,0,0))\ns = box(0.3) | mat("steel")\ninst(s, at=[(0,0,3),(2,0,3)])\n'
        self.bob('eval', '-q', '--scene', '--out', 'a.glb', script=script)
        self.bob('eval', '-q', '--merge', '--out', 'b.glb', script=script)
        doc, _ = self.one(self.dir / 'b.glb', 'merged')
        self.assertEqual(sum('mesh' in n for n in doc['nodes']), 1)
        a, b = Look(self.dir / 'a.glb'), Look(self.dir / 'b.glb')
        self.assertEqual(a.triangles.keys(), b.triangles.keys())

    def test_solid_tile_fills_the_padding_without_pasting_each_pixel(self):
        colour = (173, 62, 95)
        im = Image.new('RGB', (1, 1), colour)
        # A solid map can take the size of a larger picture on the same part.
        for w, h, pad in ((1, 1, 8), (13, 27, 3)):
            with patch.object(Image.Image, 'paste', side_effect=AssertionError('unexpected paste')):
                tile = glb_atlas.tile(im, (w, h), pad)
            self.assertEqual(tile.size, (w + 2 * pad, h + 2 * pad))
            self.assertEqual(tile.tobytes(), bytes(colour) * tile.width * tile.height)

    def test_pictures_go_into_an_atlas(self):
        script = PLAIN + PICTURED
        self.bob('eval', '-q', '--scene', '--out', 'a.glb', script=script)
        for name, option in (('a.glb', '--scene'), ('m.glb', '--merge')):
            self.bob('eval', '-q', option, '--out', name, script=script)
            glb_atlas.main([str(self.dir / name), str(self.dir / 'b.glb')])
            doc, uv = self.one(self.dir / 'b.glb', 'atlas')
            self.assertEqual((len(doc['meshes']), len(doc['materials'])), (1, 1))
            self.assertTrue(all(0 < x < 1 for t in uv for x in t))
            self.same_look(self.dir / 'a.glb', self.dir / 'b.glb')
            self.closed('b.glb')

    def test_atlas_only_moves_meshes_exclusive_to_its_scene(self):
        self.bob('eval', '-q', '--scene', '--out', 'a.glb', script=PLAIN)
        doc, binary = read_glb(self.dir / 'a.glb')
        # Both scenes show a through a shared parent. Only the second shows c and d.
        parent = len(doc['nodes'])
        doc['nodes'].append({'children': [0]})
        doc.update(scene=1, scenes=[{'nodes': [parent, 1]}, {'nodes': [parent, 2, 3]}])
        binary, n, _, apart = glb_atlas.join(doc, binary)
        self.assertEqual(n, 2)
        self.assertEqual({name for name, _ in apart}, {'a', 'b', 'e', 'f'})
        self.assertEqual(doc['scenes'][0]['nodes'], [parent, 1])
        self.assertEqual(doc['scenes'][1]['nodes'], [parent, 2, 3, len(doc['nodes']) - 1])
        self.assertEqual([n['name'] for n in doc['nodes'] if 'mesh' in n], ['a', 'b', 'e', 'f', 'atlas'])
        glb_atlas.write_glb(self.dir / 'b.glb', doc, binary)
        self.same_look(self.dir / 'a.glb', self.dir / 'b.glb')

    def test_atlas_with_no_materials(self):
        self.bob('eval', '-q', '--scene', '--out', 'a.glb', script='part = box(1)\n')
        src, dst = self.dir / 'a.glb', self.dir / 'b.glb'
        doc, binary = read_glb(src)
        del doc['meshes'][0]['primitives'][0]['material']
        del doc['materials']
        write_glb(src, doc, binary)

        glb_atlas.main([str(src), str(dst)])
        result, _ = self.one(dst, 'atlas')
        self.assertEqual([m['name'] for m in result['materials']], ['atlas'])
        self.assertEqual(result['meshes'][0]['primitives'][0]['material'], 0)

    def sign_atlas(self, wrap, pad, extra=''):
        script = f'p = box(1) | unwrap() | mat("sign", texture="sign.png"{extra})'
        self.bob('eval', '-q', '--scene', '--out', 'a.glb', script=script)
        doc, binary = read_glb(self.dir / 'a.glb')
        doc['samplers'] = [wrap]
        base = doc['materials'][0]['pbrMetallicRoughness']['baseColorTexture']
        doc['textures'][base['index']]['sampler'] = 0
        binary, count, _, apart = glb_atlas.join(doc, binary, pad=pad)
        self.assertEqual((count, apart), (1, []))
        base = doc['materials'][0]['pbrMetallicRoughness']['baseColorTexture']
        image = doc['images'][doc['textures'][base['index']]['source']]
        view = doc['bufferViews'][image['bufferView']]
        start = view.get('byteOffset', 0)
        return Image.open(io.BytesIO(binary[start:start + view['byteLength']]))

    def test_atlas_padding_follows_each_sampler_axis(self):
        # glb_bake clamps both axes. Also check mixed modes and padding wider than the image.
        pad = 51
        with Image.open(self.dir / 'sign.png') as im:
            for wrap in ({'wrapS': 33071, 'wrapT': 33071}, {'wrapS': 33648}, {'wrapT': 33071}):
                with self.sign_atlas(wrap, pad) as atlas:
                    for x, y in ((-1, 3), (48, 24), (-51, 50), (98, -27)):
                        u = min(47, max(0, x)) if wrap.get('wrapS') == 33071 else x % 48
                        if wrap.get('wrapS') == 33648 and x // 48 % 2:
                            u = 47 - u
                        v = min(23, max(0, y)) if wrap.get('wrapT') == 33071 else y % 24
                        self.assertEqual(atlas.getpixel((pad + x, pad + y)), im.getpixel((u, v)))

    def test_clamp_also_applies_while_resizing_a_smaller_map(self):
        im = Image.new('RGB', (2, 1), 'red')
        im.putpixel((1, 0), (0, 0, 255))
        im.save(self.dir / 'sign.png')
        # The roughness map makes this a 16 by 16 tile.
        with self.sign_atlas({'wrapS': 33071}, 2, ', rough_tex="rough.png"') as atlas:
            self.assertEqual(atlas.getpixel((2, 2)), (255, 0, 0))
            self.assertEqual(atlas.getpixel((17, 2)), (0, 0, 255))

    def test_atlas_names_what_it_leaves(self):
        (self.dir / 'quad.obj').write_text('v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nvt 0 0\nvt 3 0\nvt 0 3\nf 1/1 3/3 2/2\nf 1/1 2/2 4/3\nf 2/1 3/2 4/3\nf 3/1 1/2 4/3\n')
        script = PLAIN + REST + 'tiled = load("quad.obj") | mat("t", texture="sign.png")\n'
        self.bob('eval', '-q', '--scene', '--out', 'a.glb', script=script)
        doc, binary = read_glb(self.dir / 'a.glb')
        _, n, _, apart = glb_atlas.join(doc, binary)
        self.assertEqual(n, 6)
        self.assertEqual({name: why.split(',')[0] for name, why in apart}, {
            'glass_part': 'see-through', 'cloth_part': 'sheen', 'boxed_part': 'boxed picture', 'moving_part': 'moves', 'tiled': 'picture repeats'})

    def test_atlas_keeps_normals_outward_after_reflection(self):
        self.bob('eval', '-q', '--scene', '--out', 'a.glb', script='a = box(1)')
        for scale in ((-2, 3, 1), (-2, -3, 1), (2, 3, 1)):
            with self.subTest(scale=scale):
                doc, binary = read_glb(self.dir / 'a.glb')
                doc['nodes'][0]['scale'] = scale
                binary, count, _, _ = glb_atlas.join(doc, binary)
                self.assertEqual(count, 1)
                at = doc['meshes'][0]['primitives'][0]['attributes']
                pos, normals = (numbers(doc, binary, at[k]) for k in ('POSITION', 'NORMAL'))
                # The box is centred on the origin. Every outward normal points away from it.
                for p, n in zip(pos, normals):
                    self.assertGreater(sum(x * y for x, y in zip(p, n)), 0)

    def test_atlas_without_room(self):
        self.bob('eval', '-q', '--scene', '--out', 'a.glb', script=PLAIN + PICTURED)
        doc, binary = read_glb(self.dir / 'a.glb')
        _, n, size, apart = glb_atlas.join(doc, binary, most=64)
        self.assertTrue(apart and all(why == 'no room' for _, why in apart))
        self.assertEqual(n + len(apart), 10)
        self.assertLessEqual(max(size), 64)


if __name__ == '__main__':
    unittest.main()
