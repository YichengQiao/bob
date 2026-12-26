"""Run with python tools/test_glb_shapes.py. Only the stdlib is needed."""
import contextlib
import io
import math
import os
import struct
import subprocess
import sys
import tempfile
import unittest

from glb_shapes import add_shapes, items, main, numbers, partners
from glb_uv import add_uvs, read_glb, write_glb

CHECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'bench', 'check_glb.py')
N = 6


def flat(x, y):
    return x, y, 0.0


def wave(x, y):
    """Bends the sheet enough that some of its quads split along the other diagonal."""
    return x + 0.3 * y, y, 0.4 * math.sin(3 * x) * math.cos(2 * y)


def tilt(x, y):
    return x, y, 0.5 * x * y


def slope(x, y):
    return x, y, 0.3 * x


def turn(x, y):
    """Shears the first quads only."""
    return (x, y, 0.0) if x + y > 0.4 else (x - 0.5 * y, y, 0.0)


def sheet(place, n=N):
    """The corners of a sheet of n by n quads, split as Bob splits them, and the grid point of each."""
    spots, grid = [], []
    for j in range(n):
        for i in range(n):
            ring = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
            at = [place(a / n, b / n) for a, b in ring]
            s = 1 if math.dist(at[1], at[3]) < math.dist(at[0], at[2]) - 1e-9 else 0
            for k in (0, 1, 2, 0, 2, 3):
                spots.append(at[(k + s) % 4])
                grid.append(ring[(k + s) % 4])
    return spots, grid


def glb(parts, sharp=False):
    """A file as Bob writes it: one mesh, one list of triangles and one node for each named part."""
    binary, views, accessors, meshes = bytearray(), [], [], []

    def put(raw, kind, count, form, **more):
        binary.extend(b'\0' * (-len(binary) % 4))
        views.append({'buffer': 0, 'byteOffset': len(binary), 'byteLength': len(raw)})
        binary.extend(raw)
        accessors.append(dict({'bufferView': len(views) - 1, 'componentType': kind, 'count': count, 'type': form}, **more))
        return len(accessors) - 1

    for name, spots in parts:
        normals = []
        for t in range(0, len(spots), 3):
            a, b, c = spots[t:t + 3]
            u, v = [q - p for p, q in zip(a, b)], [q - p for p, q in zip(a, c)]
            w = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
            normals += [tuple(x / math.hypot(*w) for x in w)] * 3 if sharp else [(0.0, 0.0, 1.0)] * 3
        seen, order = {}, []
        for corner in zip(spots, normals):
            order.append(seen.setdefault(corner, len(seen)))
        pos = [struct.unpack('<3f', struct.pack('<3f', *p)) for p, _ in seen]
        attrs = {
            'POSITION': put(b''.join(struct.pack('<3f', *p) for p in pos), 5126, len(pos), 'VEC3',
                            min=[min(p[k] for p in pos) for k in range(3)], max=[max(p[k] for p in pos) for k in range(3)]),
            'NORMAL': put(b''.join(struct.pack('<3f', *q) for _, q in seen), 5126, len(pos), 'VEC3'),
            'COLOR_0': put(b''.join(struct.pack('<4B', i % 251, i // 251, 7, 255) for i in range(len(pos))), 5121, len(pos), 'VEC4', normalized=True)}
        idx = put(struct.pack(f'<{len(order)}H', *order), 5123, len(order), 'SCALAR')
        meshes.append({'name': name, 'primitives': [{'attributes': attrs, 'indices': idx, 'material': 0}]})
    doc = {'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': list(range(len(meshes)))}],
           'nodes': [{'name': m['name'], 'mesh': i} for i, m in enumerate(meshes)], 'meshes': meshes,
           'materials': [{'name': 'm', 'pbrMetallicRoughness': {}}], 'buffers': [{'byteLength': len(binary)}],
           'bufferViews': views, 'accessors': accessors}
    return doc, binary


def quantized(names, right=127):
    """A triangle with padded normalized byte positions and RGB colours."""
    doc, binary = glb([(name, [(-1, 0, 0), (1, 0, 0), (0, 1, 0)]) for name in names])
    doc['extensionsUsed'] = doc['extensionsRequired'] = ['KHR_mesh_quantization']
    for mesh in doc['meshes']:
        attrs = mesh['primitives'][0]['attributes']
        pos = doc['accessors'][attrs['POSITION']]
        pos.update(componentType=5120, normalized=True, min=[-128, 0, 0], max=[right, 127, 0])
        view = doc['bufferViews'][pos['bufferView']]
        view.update(byteStride=4, byteLength=12)
        struct.pack_into('<12b', binary, view['byteOffset'], -128, 0, 0, 0, right, 0, 0, 0, 0, 127, 0, 0)
        rgb = doc['accessors'][attrs['COLOR_0']]
        rgb['type'] = 'VEC3'
        doc['bufferViews'][rgb['bufferView']]['byteStride'] = 4
    return doc, binary


def shown(doc, binary, mesh, weights):
    """Where each corner is drawn with the shapes at these weights, and its normal."""
    prim = doc['meshes'][mesh]['primitives'][0]
    out = []
    for name in ('POSITION', 'NORMAL'):
        got = [list(v) for v in numbers(doc, binary, prim['attributes'][name])]
        for w, target in zip(weights, prim.get('targets', [])):
            for v, d in zip(got, numbers(doc, binary, target[name])):
                for k in range(3):
                    v[k] += w * d[k]
        out.append([got[i] for i, in numbers(doc, binary, prim['indices'])])
    return out


class Shapes(unittest.TestCase):
    def test_same_mesh_name_with_different_shapes(self):
        def pair(a, b):
            return glb([('panel', sheet(a)[0]), ('panel', sheet(b)[0])])

        doc, binary = pair(flat, flat)
        result = add_shapes(doc, binary, [('bend', *pair(tilt, flat)), ('raise', *pair(flat, slope))])
        self.assertEqual(result, {'panel': ['bend', 'raise']})
        self.assertEqual([m['extras']['targetNames'] for m in doc['meshes']], [['bend'], ['raise']])
        for i, place in enumerate((tilt, slope)):
            self.near(shown(doc, binary, i, [1])[0], [place(x, y) for x, y, _ in sheet(flat)[0]])

    def near(self, got, want, tol=1e-5):
        self.assertEqual(len(got), len(want))
        self.assertLess(max(math.dist(a, b) for a, b in zip(got, want)), tol)

    def test_normalized_shape_deltas_and_vertex_alignment(self):
        doc, binary = quantized(['a'])
        add_shapes(doc, binary, [('short', *quantized(['a'], 0))])
        prim = doc['meshes'][0]['primitives'][0]
        delta = numbers(doc, binary, prim['targets'][0]['POSITION'])
        self.assertEqual(delta, [(0, 0, 0), (-1, 0, 0), (0, 0, 0)])
        for key in ('POSITION', 'COLOR_0'):
            acc = doc['accessors'][prim['attributes'][key]]
            self.assertTrue(acc['normalized'])
            self.assertEqual(doc['bufferViews'][acc['bufferView']]['byteStride'], 4)
        self.assertEqual(items(doc, binary, prim['attributes']['COLOR_0']), [bytes((i, 0, 7)) for i in range(3)])

    def test_partners_follow_the_other_diagonal(self):
        (base, grid), (new, other) = sheet(flat), sheet(wave)
        self.assertNotEqual(grid, other)
        self.assertEqual([other[c] for c in partners(base, new)], grid)

    def test_partners_when_the_first_quad_changes(self):
        (base, grid), (new, other) = sheet(tilt), sheet(lambda x, y: (*turn(x, y)[:2], tilt(x, y)[2]))
        self.assertNotEqual(grid[:6], other[:6])
        self.assertEqual([other[c] for c in partners(base, new)], grid)

    def test_another_mesh_has_no_partners(self):
        base = sheet(flat)[0]
        self.assertIsNone(partners(base, sheet(flat, 5)[0]))
        mixed = base[:]
        mixed[30:33], mixed[90:93] = mixed[90:93], mixed[30:33]
        self.assertIsNone(partners(base, mixed))

    def test_a_shape_moves_every_corner_to_its_place(self):
        for sharp in (False, True):
            doc, binary = glb([('still', sheet(flat)[0]), ('face', sheet(flat)[0])], sharp)
            before = shown(doc, binary, 1, [])
            versions = [(f.__name__, *glb([('still', sheet(flat)[0]), ('face', sheet(f)[0])], sharp)) for f in (wave, tilt)]
            self.assertEqual(add_shapes(doc, binary, versions), {'face': ['wave', 'tilt']})
            grid = [(i / N, j / N) for i, j in sheet(flat)[1]]
            self.assertEqual(shown(doc, binary, 1, [0, 0]), before)
            self.near(shown(doc, binary, 1, [1, 0])[0], [wave(*g) for g in grid])
            self.near(shown(doc, binary, 1, [0, 1])[0], [tilt(*g) for g in grid])
            self.near(shown(doc, binary, 1, [0.5, 0])[0], [[(a + b) / 2 for a, b in zip(flat(*g), wave(*g))] for g in grid])
            for w in ([1, 0], [0, 1]):
                self.assertLess(max(abs(math.hypot(*n) - 1) for n in shown(doc, binary, 1, w)[1]), 1e-5)
            for target in doc['meshes'][1]['primitives'][0]['targets']:
                acc, got = doc['accessors'][target['POSITION']], numbers(doc, binary, target['POSITION'])
                self.assertEqual([acc['min'], acc['max']], [[f(v[k] for v in got) for k in range(3)] for f in (min, max)])
            self.assertNotIn('targets', doc['meshes'][0]['primitives'][0])
            self.assertEqual((doc['meshes'][1]['extras']['targetNames'], doc['meshes'][1]['weights']), (['wave', 'tilt'], [0, 0]))

    def test_normals_are_the_version_s(self):
        doc, binary = glb([('face', sheet(flat)[0])], sharp=True)
        other = glb([('face', sheet(slope)[0])], sharp=True)
        want = shown(*other, 0, [])[1]
        self.assertNotEqual(want, shown(doc, binary, 0, [])[1])
        add_shapes(doc, binary, [('slope', *other)])
        self.near(shown(doc, binary, 0, [1])[1], want)

    def test_other_attributes_stay_with_their_corner(self):
        doc, binary = glb([('face', sheet(flat)[0])])
        prim = doc['meshes'][0]['primitives'][0]

        def colours():
            return [items(doc, binary, prim['attributes']['COLOR_0'])[i] for i, in numbers(doc, binary, prim['indices'])]
        before, count = colours(), doc['accessors'][prim['attributes']['POSITION']]['count']
        add_shapes(doc, binary, [('tilt', *glb([('face', sheet(tilt)[0])], sharp=True))])
        self.assertGreater(doc['accessors'][prim['attributes']['POSITION']]['count'], count)
        self.assertEqual(colours(), before)

    def test_shapes_after_uvs_on_instances(self):
        def pair(place):
            doc, binary = glb([('panel', sheet(place, 1)[0])], sharp=True)
            doc['nodes'].append({'mesh': 0, 'translation': [10, 0, 0]})
            doc['scenes'][0]['nodes'].append(1)
            self.assertEqual(add_uvs(doc, binary), 2)
            return doc, binary

        doc, binary = pair(flat)
        bent = pair(lambda x, y: (x, y, 0.5 * x * (1 - y)))

        def uvs():
            result = []
            for mesh in doc['meshes']:
                prim = mesh['primitives'][0]
                uv = numbers(doc, binary, prim['attributes']['TEXCOORD_0'])
                result.append([uv[i] for i, in numbers(doc, binary, prim['indices'])])
            return result

        rest = [shown(doc, binary, i, []) for i in range(2)]
        before = uvs()
        self.assertNotEqual(before[0], before[1])
        self.assertEqual(add_shapes(doc, binary, [('bend', *bent)]), {'panel': ['bend']})
        self.assertEqual(uvs(), before)
        for i in range(2):
            self.assertEqual(shown(doc, binary, i, []), rest[i])
            for got, want in zip(shown(doc, binary, i, [1]), shown(*bent, i, [])):
                self.near(got, want)

    def test_refusals(self):
        def error(*versions):
            doc, binary = glb([('face', sheet(flat)[0])])
            with self.assertRaises(ValueError) as e:
                add_shapes(doc, binary, versions)
            return str(e.exception)
        moved = glb([('face', sheet(tilt)[0])])
        self.assertIn('not the same', error(('a', *glb([('face', sheet(tilt, 5)[0])]))))
        self.assertIn('not the same parts', error(('a', *glb([('nose', sheet(tilt)[0])]))))
        self.assertIn('moves nothing', error(('b', *moved), ('a', *glb([('face', sheet(flat)[0])]))))
        self.assertIn('one name', error(('a', *moved), ('a', *moved)))

    def test_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            def at(name):
                return os.path.join(tmp, name)
            for name, place, n in (('base', flat, N), ('wave', wave, N), ('other', wave, 5)):
                write_glb(at(name + '.glb'), *glb([('face', sheet(place, n)[0])], sharp=True))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main([at('base.glb'), at('out.glb'), 'wave=' + at('wave.glb')]), 0)
                self.assertEqual(main([at('base.glb'), at('bad.glb'), 'wave=' + at('other.glb')]), 1)
            self.assertFalse(os.path.exists(at('bad.glb')))
            self.assertEqual(read_glb(at('out.glb'))[0]['meshes'][0]['extras']['targetNames'], ['wave'])
            run = subprocess.run([sys.executable, CHECK, at('out.glb')], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


if __name__ == '__main__':
    unittest.main()
