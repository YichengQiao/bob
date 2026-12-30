"""Run with python tools/test_glb_uv.py. Only the stdlib is needed."""
import math
import os
import struct
import subprocess
import sys
import tempfile
import unittest

from glb_uv import add_uvs, main, read_glb, write_glb

HERE = os.path.dirname(os.path.abspath(__file__))
CHECK = os.path.join(HERE, '..', 'bench', 'check_glb.py')


def tiny_glb(path, tscale=None, with_uv=False):
    """Two triangles in glTF y-up: one facing up (Bob +z), one facing +x."""
    pos = [(0.5, 2.0, -0.25), (1.5, 2.0, -0.25), (0.5, 2.0, -1.25),
           (3.0, 0.4, -0.6), (3.0, 1.4, -0.6), (3.0, 0.4, -1.6)]
    nrm = [(0, 1, 0)] * 3 + [(1, 0, 0)] * 3
    idx = [0, 2, 1, 3, 4, 5]
    binary = bytearray()
    for p in pos:
        binary += struct.pack('<3f', *p)
    for n in nrm:
        binary += struct.pack('<3f', *n)
    for i in idx:
        binary += struct.pack('<H', i)
    binary += b'\0' * (-len(binary) % 4)
    mat = {'name': 'm', 'pbrMetallicRoughness': {'baseColorFactor': [1, 1, 1, 1]}}
    if tscale:
        mat['extras'] = {'bob_tscale': tscale}
    attrs = {'POSITION': 0, 'NORMAL': 1}
    doc = {
        'asset': {'version': '2.0', 'generator': 'test'},
        'scene': 0, 'scenes': [{'nodes': [0]}], 'nodes': [{'mesh': 0, 'name': 'p'}],
        'meshes': [{'name': 'p', 'primitives': [{'attributes': attrs, 'indices': 2, 'material': 0}]}],
        'materials': [mat],
        'buffers': [{'byteLength': len(binary)}],
        'bufferViews': [
            {'buffer': 0, 'byteOffset': 0, 'byteLength': 72, 'target': 34962},
            {'buffer': 0, 'byteOffset': 72, 'byteLength': 72, 'target': 34962},
            {'buffer': 0, 'byteOffset': 144, 'byteLength': 12, 'target': 34963}],
        'accessors': [
            {'bufferView': 0, 'componentType': 5126, 'count': 6, 'type': 'VEC3',
             'min': [min(p[k] for p in pos) for k in range(3)], 'max': [max(p[k] for p in pos) for k in range(3)]},
            {'bufferView': 1, 'componentType': 5126, 'count': 6, 'type': 'VEC3', 'min': [0, 0, 0], 'max': [1, 1, 0]},
            {'bufferView': 2, 'componentType': 5123, 'count': 6, 'type': 'SCALAR', 'min': [0], 'max': [5]}],
    }
    if with_uv:
        binary += struct.pack('<12f', *([0.0] * 12))
        doc['bufferViews'].append({'buffer': 0, 'byteOffset': 156, 'byteLength': 48, 'target': 34962})
        doc['accessors'].append({'bufferView': 3, 'componentType': 5126, 'count': 6, 'type': 'VEC2', 'min': [0, 0], 'max': [0, 0]})
        attrs['TEXCOORD_0'] = 3
        doc['buffers'][0]['byteLength'] = len(binary)
    write_glb(path, doc, binary)


def uvs_of(path):
    doc, binary = read_glb(path)
    acc = doc['accessors'][doc['meshes'][0]['primitives'][0]['attributes']['TEXCOORD_0']]
    view = doc['bufferViews'][acc['bufferView']]
    start = view['byteOffset'] + acc.get('byteOffset', 0)
    return doc, [struct.unpack_from('<2f', binary, start + 8 * i) for i in range(acc['count'])]


class UvTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.dir.name, 'in.glb')
        self.dst = os.path.join(self.dir.name, 'out.glb')

    def tearDown(self):
        self.dir.cleanup()

    def test_uv_overflow_keeps_destination(self):
        tiny_glb(self.src)
        with open(self.dst, 'wb') as f:
            f.write(b'keep')
        with self.assertRaises(OverflowError):
            main([self.src, self.dst, '--scale', '1e-39'])
        with open(self.dst, 'rb') as f:
            self.assertEqual(f.read(), b'keep')

    def test_nonfinite_uvs_leave_the_mesh_alone(self):
        tiny_glb(self.src)
        doc, binary = read_glb(self.src)
        for x, scale in ((math.inf, 1), (-math.inf, 1), (math.nan, 1), (1, 1e-310)):
            struct.pack_into('<f', binary, 0, x)
            before = bytes(binary)
            with self.assertRaisesRegex(ValueError, 'finite float32'):
                add_uvs(doc, binary, scale)
            self.assertEqual(binary, before)
        self.assertEqual(doc, read_glb(self.src)[0])

    def test_projection_matches_renderer_axes(self):
        tiny_glb(self.src)
        self.assertEqual(main([self.src, self.dst]), 0)
        doc, uvs = uvs_of(self.dst)
        # Faces up in Bob (+z): u = x, v = y (Bob y = -glTF z), v flipped for glTF.
        self.assertEqual(uvs[0], (0.5, -0.25))
        self.assertEqual(uvs[1], (1.5, -0.25))
        self.assertEqual(uvs[2], (0.5, -1.25))
        # Faces +x: u = Bob y, v = Bob z (= glTF y), v flipped.
        self.assertEqual(uvs[3], (0.6000000238418579, -0.4000000059604645))
        self.assertEqual(uvs[4], (0.6000000238418579, -1.399999976158142))
        self.assertEqual(uvs[5], (1.600000023841858, -0.4000000059604645))
        self.assertNotIn('doubleSided', doc['materials'][0])

    def test_tile_scale_from_material(self):
        tiny_glb(self.src, tscale=0.5)
        main([self.src, self.dst])
        _, uvs = uvs_of(self.dst)
        self.assertEqual(uvs[1], (3.0, -0.5))

    def test_tiles_of_a_script_in_millimetres(self):
        tiny_glb(self.src, tscale=0.5)
        doc, binary = read_glb(self.src)
        doc['nodes'].append({'name': 'units', 'scale': [0.001] * 3, 'children': [0]})
        doc['scenes'][0]['nodes'] = [1]
        for skin in (False, True):
            with self.subTest(skin=skin):
                if skin:
                    doc['nodes'][0].update(skin=0, translation=[9, 9, 9])
                write_glb(self.src, doc, binary)
                main([self.src, self.dst])
                for got, want in zip(uvs_of(self.dst)[1][1], (3.0, -0.5)):
                    self.assertAlmostEqual(got, want, places=5)

    def test_one_of_several_roots_named_units_does_not_change_the_tile_size(self):
        tiny_glb(self.src, tscale=0.5)
        doc, binary = read_glb(self.src)
        doc['nodes'].insert(0, {'name': 'units', 'scale': [0.001] * 3})
        doc['scenes'][0]['nodes'] = [0, 1]
        write_glb(self.src, doc, binary)
        main([self.src, self.dst])
        self.assertEqual(uvs_of(self.dst)[1][1], (3.0, -0.5))

    def test_nodes_place_the_projection(self):
        tiny_glb(self.src)
        doc, binary = read_glb(self.src)
        half = 0.5 ** 0.5
        doc['nodes'] = [
            {'name': 'group', 'translation': [10, 0, 0], 'children': [1]},
            {'name': 'a', 'mesh': 0, 'translation': [0, 0, -2]},
            {'name': 'b', 'mesh': 0, 'matrix': [0, 0, -1, 0, 0, 1, 0, 0, 1, 0, 0, 0, 5, 0, 0, 1]},  # +x turned to -z
            {'name': 'c', 'mesh': 0, 'rotation': [0, half, 0, half], 'translation': [5, 0, 0]},  # the same
            {'name': 'd', 'mesh': 0, 'scale': [2, 1, 1]},
            {'name': 'e', 'mesh': 0, 'translation': [9, 9, 9], 'skin': 0}]  # a skin leaves its node behind
        doc['scenes'] = [{'nodes': [0, 2, 3, 4, 5]}]
        self.assertGreaterEqual(add_uvs(doc, binary), 4)
        got = {}
        for node in doc['nodes'][1:]:
            attrs = doc['meshes'][node['mesh']]['primitives'][0]['attributes']
            self.assertEqual((attrs['POSITION'], attrs['NORMAL']), (0, 1))
            start = doc['bufferViews'][doc['accessors'][attrs['TEXCOORD_0']]['bufferView']]['byteOffset']
            got[node['name']] = [struct.unpack_from('<2f', binary, start + 8 * i) for i in (0, 3)]
        # In glTF axes the first corner is (0.5, 2, -0.25) facing +y, the fourth (3, 0.4, -0.6) facing +x.
        want = {
            'a': [(10.5, -2.25), (2.6, -0.4)],
            'b': [(4.75, -0.5), (4.4, -0.4)],
            'c': [(4.75, -0.5), (4.4, -0.4)],
            'd': [(1.0, -0.25), (0.6, -0.4)],
            'e': [(0.5, -0.25), (0.6, -0.4)]}
        for name, uvs in want.items():
            for g, w in zip(got[name], uvs):
                self.assertAlmostEqual(g[0], w[0], places=5, msg=name)
                self.assertAlmostEqual(g[1], w[1], places=5, msg=name)

    def test_transformless_groups_inherit_the_translated_ancestor(self):
        tiny_glb(self.src)
        doc, binary = read_glb(self.src)
        doc['nodes'] = [
            {'translation': [10, 0, 7], 'children': [1]},
            {'children': [2]},
            {'mesh': 0},
        ]
        write_glb(self.src, doc, binary)
        self.assertEqual(main([self.src, self.dst]), 0)
        self.assertEqual(uvs_of(self.dst)[1][0], (10.5, 6.75))

    def test_double_sided_and_existing_uvs_kept(self):
        tiny_glb(self.src, with_uv=True)
        main([self.src, self.dst, '--double-sided'])
        doc, uvs = uvs_of(self.dst)
        self.assertTrue(doc['materials'][0]['doubleSided'])
        self.assertEqual(uvs, [(0.0, 0.0)] * 6)
        self.assertEqual(len(doc['accessors']), 4)

    def test_a_file_that_is_cut_short_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'a.glb')
            write_glb(path, {'asset': {'version': '2.0'}, 'buffers': [{'byteLength': 8}]}, bytearray(8))
            read_glb(path)
            data = open(path, 'rb').read()
            with open(path, 'wb') as f:
                f.write(data[:-4])
            with self.assertRaisesRegex(ValueError, 'cut short'):
                read_glb(path)

    def test_camera_only_scene_stays_json_only(self):
        doc = {
            'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': [0]}],
            'nodes': [{'camera': 0, 'translation': [0, 1, 2]}],
            'cameras': [{'type': 'perspective', 'perspective': {'yfov': 0.8, 'znear': 0.1}}],
        }
        write_glb(self.src, doc, b'')
        self.assertEqual(main([self.src, self.dst]), 0)
        self.assertEqual(read_glb(self.dst), (doc, bytearray()))
        done = subprocess.run([sys.executable, CHECK, self.dst], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_output_passes_structural_check(self):
        tiny_glb(self.src, tscale=2.0)
        main([self.src, self.dst, '--double-sided'])
        done = subprocess.run([sys.executable, CHECK, self.dst], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def require_bob(self):
        bob = os.environ.get('BOB') or os.path.join(HERE, '..', 'dist', 'bob-linux-x86_64')
        try:
            subprocess.run([bob, 'version'], check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError):
            self.skipTest('no runnable bob binary here (set BOB=)')
        return bob

    def test_skin_and_still_have_the_same_tile_size(self):
        bob = self.require_bob()
        for texture in ('', ', texture="tile.hdr", tscale=5'):
            with self.subTest(texture=texture):
                script = f'''units("mm")
rig = skeleton([("upper",(0,0,0),(0,0,10)), ("lower",(0,0,10),(0,0,20),"upper")])
_part = box(10,8,20,z0=0) | mat("m"{texture})
still = _part
arm = _part | bind(rig)
'''
                subprocess.run([bob, 'eval', '--scene', '--out', self.src, '-'], input=script,
                               text=True, check=True, capture_output=True)
                doc, binary = read_glb(self.src)
                self.assertEqual(sum('skin' in n for n in doc['nodes']), 1)
                self.assertEqual(add_uvs(doc, binary), 2)
                for mesh in doc['meshes']:
                    uv = mesh['primitives'][0]['attributes']['TEXCOORD_0']
                    # The 20 mm side spans four 5 mm tiles or 0.02 default metre tiles.
                    self.assertAlmostEqual(-doc['accessors'][uv]['min'][1], 4 if texture else 0.02)

    def test_bob_glb_if_binary_present(self):
        bob = self.require_bob()
        pipe = os.path.join(self.dir.name, 'p.pipe')
        with open(pipe, 'w') as f:
            f.write('p = box(1, 1, 1) | bevel(vertical, 0.1, segs=3) | mat("m", tscale=0.25)\n')
        raw = os.path.join(self.dir.name, 'raw.glb')
        subprocess.run([bob, 'eval', '--out', raw, pipe], check=True, capture_output=True)
        main([raw, self.dst])
        doc, uvs = uvs_of(self.dst)
        self.assertGreater(len(uvs), 0)
        done = subprocess.run([sys.executable, CHECK, self.dst], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        # Copies of one mesh, with a pivot and in a group: valid, and still one set of positions.
        with open(pipe, 'w') as f:
            f.write('_p = box(1, 1, 1) | pivot(base)\ninst(_p, at=[(i, 0, 0) for i in range(3)])\ngroup("g", ["p_1"], pivot=(1, 2, 3))\n')
        subprocess.run([bob, 'eval', '--scene', '--out', raw, pipe], check=True, capture_output=True)
        main([raw, self.dst])
        doc, _ = uvs_of(self.dst)
        used = [doc['meshes'][n['mesh']]['primitives'][0]['attributes'] for n in doc['nodes'] if 'mesh' in n]
        self.assertEqual(len({a['TEXCOORD_0'] for a in used}), 3)
        self.assertEqual(len({a['POSITION'] for a in used}), 1)
        done = subprocess.run([sys.executable, CHECK, self.dst], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == '__main__':
    unittest.main()
