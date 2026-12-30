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
from unittest.mock import patch

from glb_shapes import add_shapes, items, main, mesh_spots, numbers, partners, vectors
from glb_uv import add_uvs, placed, read_glb, write_glb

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
    def test_vectors_check_the_rounded_floats_before_appending(self):
        for bounds in (False, True):
            doc, binary = {'accessors': [], 'bufferViews': []}, bytearray()
            with self.assertRaises(OverflowError):
                vectors(doc, binary, [(0, 0, -4e38)], bounds=bounds)
            for x in (math.inf, -math.inf, math.nan):
                with self.assertRaisesRegex(ValueError, 'finite float32'):
                    vectors(doc, binary, [(0, x, 0)], bounds=bounds)
            self.assertEqual((doc['accessors'], doc['bufferViews'], binary), ([], [], b''))
            vectors(doc, binary, [(0, 0, 3.4e38)], bounds=bounds)
            self.assertEqual(binary, struct.pack('<3f', 0, 0, 3.4e38))

    def test_blink_skips_correspondence_on_unchanged_body(self):
        body = sheet(flat)[0]
        def character(eye):
            return glb([('body', body), ('eyes', sheet(eye)[0])])

        doc, binary = character(flat)
        with patch('glb_shapes.partners', wraps=partners) as match:
            result = add_shapes(doc, binary, [('blink', *character(slope))])
        self.assertEqual(result, {'eyes': ['blink']})
        self.assertTrue(all(a != b for (a, b), _ in match.call_args_list))
        self.assertNotIn('targets', doc['meshes'][0]['primitives'][0])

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

    def test_partners_follow_the_other_diagonal(self):
        (base, grid), (new, other) = sheet(flat), sheet(wave)
        self.assertNotEqual(grid, other)
        self.assertEqual([other[c] for c in partners(base, new)], grid)

    def test_partners_when_the_first_quad_changes(self):
        (base, grid), (new, other) = sheet(tilt), sheet(lambda x, y: (*turn(x, y)[:2], tilt(x, y)[2]))
        self.assertNotEqual(grid[:6], other[:6])
        self.assertEqual([other[c] for c in partners(base, new)], grid)

    def test_partners_retry_a_flipped_quad_at_the_centre_of_a_fan(self):
        # Point 0 is shared by the flipped quad and every triangle in the fan.
        # Only the last turn of the quad puts it back at the centre.
        fan = [p for i in range(3, 259) for p in (0, i, i + 1)]
        base = [0, 1, 2, 0, 2, 3] + fan
        new = [1, 2, 3, 1, 3, 0] + fan
        self.assertEqual(partners(base, new), [5, 0, 1, 5, 1, 2] + list(range(6, len(base))))
        new[-3] = -1
        self.assertIsNone(partners(base, new))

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

    def test_index_bounds_follow_split_vertices(self):
        doc, binary = glb([('face', sheet(flat, 1)[0])])
        prim = doc['meshes'][0]['primitives'][0]
        idx = doc['accessors'][prim['indices']]
        idx.update(min=[0], max=[3])
        add_shapes(doc, binary, [('tilt', *glb([('face', sheet(tilt, 1)[0])], sharp=True))])
        self.assertEqual(numbers(doc, binary, prim['indices']), [(i,) for i in range(6)])
        self.assertEqual((idx['min'], idx['max']), ([0], [5]))

    def test_bounds_drop_unused_vertices_in_stored_units(self):
        points = [(-9, 0, 0), (8, 0, 0), (0, 7, 0), (0, 0, 0), (1, 0, 0), (0, 1, 0)]
        doc, binary = glb([('face', points)])
        prim = doc['meshes'][0]['primitives'][0]
        idx = doc['accessors'][prim['indices']]
        idx.update(byteOffset=6, count=3, min=[3], max=[5])
        colour = doc['accessors'][prim['attributes']['COLOR_0']]
        colour.update(min=[0, 0, 7, 255], max=[5, 0, 7, 255])
        add_shapes(doc, binary, [('up', *glb([('face', [(x, y, 1) for x, y, _ in points[3:]])]))])
        pos = doc['accessors'][prim['attributes']['POSITION']]
        self.assertEqual((pos['min'], pos['max']), ([0, 0, 0], [1, 1, 0]))
        self.assertEqual((idx['min'], idx['max']), ([0], [2]))
        self.assertEqual((colour['min'], colour['max']), ([3, 0, 7, 255], [5, 0, 7, 255]))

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

    def test_empty_scene_moves_nothing(self):
        doc = {'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{}]}
        with self.assertRaisesRegex(ValueError, 'blink: moves nothing'):
            add_shapes(doc, bytearray(), [('blink', doc, bytearray())])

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

    def world_shown(self, doc, binary, node_index, weights):
        node = doc['nodes'][node_index]
        mesh = node['mesh']
        wm = dict((i, m) for i, _, m in mesh_spots(doc)[mesh])[node_index]
        pos, nrm = shown(doc, binary, mesh, weights)
        p, n = placed(wm, pos, nrm)
        a, b, c = wm[0:3], wm[4:7], wm[8:11]
        det = a[0] * (b[1] * c[2] - b[2] * c[1]) + a[1] * (b[2] * c[0] - b[0] * c[2]) + a[2] * (b[0] * c[1] - b[1] * c[0])
        sign = -1.0 if det < 0 else 1.0
        return p, [tuple(sign * x / (math.hypot(*v) or 1) for x in v) for v in n]

    def test_node_transforms_and_pivots_move_the_shape(self):
        # Pure node translation (e.g. move() with pivot(center)) and combined deformation + pivot shift.
        base = glb([('jaw', sheet(flat, 2)[0]), ('eye', sheet(flat, N)[0])], sharp=True)
        base[0]['nodes'][0]['translation'] = [0.0, 0.0, 0.0]
        base[0]['nodes'][1]['translation'] = [0.0, -0.1, 0.0]
        # Wrap under a units("um") root node (scale 1e-6) to verify scale-invariant matrix inversion.
        base[0]['nodes'].append({'name': 'units', 'scale': [1e-6, 1e-6, 1e-6], 'children': [0, 1]})
        base[0]['scenes'][0]['nodes'] = [2]

        ver = glb([('jaw', sheet(flat, 2)[0]), ('eye', sheet(wave, N)[0])], sharp=True)
        ver[0]['nodes'][0]['translation'] = [0.0, -5.0, 0.0]
        ver[0]['nodes'][1]['translation'] = [0.0, -0.05, 0.0]
        ver[0]['nodes'].append({'name': 'units', 'scale': [1e-6, 1e-6, 1e-6], 'children': [0, 1]})
        ver[0]['scenes'][0]['nodes'] = [2]

        got = add_shapes(*base, [('open', *ver)])
        self.assertEqual(got, {'jaw': ['open'], 'eye': ['open']})
        # Compare in base's corner order (wave flips quad diagonals, so ver's raw corner order differs).
        for ni, place, n, shift in ((0, flat, 2, (0.0, -5.0, 0.0)), (1, wave, N, (0.0, -0.05, 0.0))):
            p_got, n_got = self.world_shown(*base, ni, [1.0])
            grid = [(i / n, j / n) for i, j in sheet(flat, n)[1]]
            p_want = [tuple((a + b) * 1e-6 for a, b in zip(place(*g), shift)) for g in grid]
            self.near(p_got, p_want, tol=1e-10)
            self.assertLess(max(abs(math.hypot(*v) - 1) for v in n_got), 1e-5)

    def test_node_scale_rotation_and_reflection_keep_unit_normals(self):
        half = 0.5 ** 0.5
        for ver_node in (
            {'rotation': [0.0, half, 0.0, half], 'scale': [2.0, 0.5, 1.0], 'translation': [1.0, 2.0, -3.0]},
            {'scale': [-1.0, 1.0, 1.0], 'translation': [0.5, 0.0, 0.0]},
        ):
            with self.subTest(ver_node=ver_node):
                doc, binary = glb([('face', sheet(slope, 2)[0])], sharp=True)
                doc['nodes'][0]['scale'] = [2.0, 1.0, 1.0]
                ver = glb([('face', sheet(slope, 2)[0])], sharp=True)
                ver[0]['nodes'][0].update(ver_node)
                self.assertEqual(add_shapes(doc, binary, [('pose', *ver)]), {'face': ['pose']})
                p_got, n_got = self.world_shown(doc, binary, 0, [1.0])
                p_want, n_want = self.world_shown(*ver, 0, [])
                self.near(p_got, p_want)
                self.near(n_got, n_want, tol=1e-4)
                local_n = shown(doc, binary, 0, [1.0])[1]
                self.assertLess(max(abs(math.hypot(*v) - 1) for v in local_n), 1e-5)

    def test_shared_mesh_instances_split_when_placements_diverge(self):
        def scene(t0, t1, place=flat, sharp=False):
            doc, binary = glb([('box', sheet(place, 2)[0])], sharp=sharp)
            doc['nodes'] = [
                {'name': 'b_0', 'mesh': 0, 'translation': list(t0)},
                {'name': 'b_1', 'mesh': 0, 'translation': list(t1)},
            ]
            doc['scenes'][0]['nodes'] = [0, 1]
            return doc, binary

        # Only b_0 moves in shape a; b_1 stays still.
        base = scene((0, 0, 0), (3, 0, 0))
        a = scene((0, 1, 0), (3, 0, 0))
        b = scene((0, 0, 0), (3, 2, 0), place=tilt, sharp=True)
        rest = [self.world_shown(*base, i, []) for i in (0, 1)]
        self.assertEqual(add_shapes(*base, [('a', *a), ('b', *b)]), {'box': ['a', 'b']})
        self.assertEqual(len(base[0]['meshes']), 2)
        self.assertEqual(base[0]['meshes'][base[0]['nodes'][0]['mesh']]['extras']['targetNames'], ['a', 'b'])
        self.assertEqual(base[0]['meshes'][base[0]['nodes'][1]['mesh']]['extras']['targetNames'], ['b'])
        for i in (0, 1):
            self.assertEqual(self.world_shown(*base, i, [0, 0]), rest[i])
        self.near(self.world_shown(*base, 0, [1, 0])[0], self.world_shown(*a, 0, [])[0])
        self.near(self.world_shown(*base, 1, [0])[0], self.world_shown(*a, 1, [])[0])
        grid = [(i / 2, j / 2) for i, j in sheet(flat, 2)[1]]
        self.near(self.world_shown(*base, 0, [0, 1])[0], [tilt(*g) for g in grid])
        self.near(self.world_shown(*base, 1, [1])[0], [(p[0] + 3, p[1] + 2, p[2]) for p in (tilt(*g) for g in grid)])
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, 'split.glb')
            write_glb(out, *base)
            run = subprocess.run([sys.executable, CHECK, out], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_placement_and_singular_transform_refusals(self):
        base = glb([('face', sheet(flat, 2)[0])])
        ver = glb([('face', sheet(flat, 2)[0])])
        ver[0]['nodes'][0]['name'] = 'other'
        with self.assertRaisesRegex(ValueError, 'not the same placements'):
            add_shapes(*base, [('a', *ver)])

        base = glb([('face', sheet(flat, 2)[0])])
        base[0]['nodes'][0]['scale'] = [0.0, 1.0, 1.0]
        ver = glb([('face', sheet(flat, 2)[0])])
        ver[0]['nodes'][0]['translation'] = [1.0, 0.0, 0.0]
        with self.assertRaisesRegex(ValueError, 'singular node transform'):
            add_shapes(*base, [('a', *ver)])

    def test_bob_pivot_and_instances_if_binary_present(self):
        bob = os.environ.get('BOB') or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'dist', 'bob-linux-x86_64')
        try:
            subprocess.run([bob, 'version'], check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError):
            self.skipTest('no runnable bob binary here (set BOB=)')
        with tempfile.TemporaryDirectory() as tmp:
            for label, var, script in (
                ('pivot_move', 'open', 'open = 0\njaw = box(0.2, 0.1, 0.1) | move(0, 0, -0.05 * open) | pivot(center)\n'),
                ('pivot_scale', 'blink', 'blink = 0\neye = sphere(0.1, segs=12, rings=8) | scale(1, 1, 1 - 0.5 * blink) | pivot(base)\n'),
                ('inst_move', 'open', 'open = 0\n_b = box(1)\ninst(_b, at=[(0, 0, open), (3, 0, 0)])\n'),
            ):
                with self.subTest(label=label):
                    pipe = os.path.join(tmp, label + '.pipe')
                    base_p, ver_p, out_p = (os.path.join(tmp, label + s) for s in ('_b.glb', '_v.glb', '_o.glb'))
                    with open(pipe, 'w') as f:
                        f.write(script)
                    subprocess.run([bob, 'eval', '--scene', '--out', base_p, pipe], check=True, capture_output=True)
                    subprocess.run([bob, 'eval', '--scene', '--set', f'{var}=1', '--out', ver_p, pipe], check=True, capture_output=True)
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(main([base_p, out_p, f'{var}={ver_p}']), 0)
                    run = subprocess.run([sys.executable, CHECK, out_p], capture_output=True, text=True)
                    self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                    out_doc, out_bin = read_glb(out_p)
                    ver_doc, ver_bin = read_glb(ver_p)
                    for ni, nd in enumerate(out_doc['nodes']):
                        if 'mesh' not in nd:
                            continue
                        w = [1.0] if out_doc['meshes'][nd['mesh']]['primitives'][0].get('targets') else []
                        p_got, n_got = self.world_shown(out_doc, out_bin, ni, w)
                        p_want, n_want = self.world_shown(ver_doc, ver_bin, ni, [])
                        self.near(p_got, p_want)
                        self.near(n_got, n_want, tol=1e-4)


if __name__ == '__main__':
    unittest.main()
