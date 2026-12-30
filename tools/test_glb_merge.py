"""Run with python3 tools/test_glb_merge.py. Needs Bob (BOB, else bazel-bin/bob) and the stdlib."""
from collections import Counter
import os
import struct
import subprocess
import sys
import tempfile
import unittest

import glb_merge
from glb_shapes import append, numbers
from glb_uv import places, placed, read_glb

HERE = os.path.dirname(os.path.abspath(__file__))
BOB = os.environ.get('BOB', os.path.join(HERE, '..', 'bazel-bin', 'bob'))
CHECK = os.path.join(HERE, '..', 'bench', 'check_glb.py')


def triangles(doc, binary):
    """The triangles of the scene, each with its material and the places and normals of its corners."""
    out = Counter()
    for mesh, spots in zip(doc['meshes'], places(doc)):
        for prim in mesh['primitives']:
            pos, nrm, idx = (numbers(doc, binary, i) for i in (prim['attributes']['POSITION'], prim['attributes']['NORMAL'], prim['indices']))
            for m, nodes in spots:
                p, n = placed(m, pos, nrm)
                c = [tuple(round(x, 4) + 0.0 for x in p[i] + n[i]) for i, in idx]
                for k in range(0, len(c), 3):
                    out[(prim.get('material'), *c[k:k + 3])] += len(nodes)
    return out


def apart(path):
    """The size of the file if each mesh had numbers of its own: Bob stores equal normals and triangles once."""
    doc, binary = read_glb(path)
    size, seen = os.path.getsize(path), set()
    for mesh in doc['meshes']:
        for prim in mesh['primitives']:
            for i in (*prim['attributes'].values(), prim['indices']):
                if i in seen:
                    # The numbers, and an accessor and a view in the JSON.
                    size += doc['bufferViews'][doc['accessors'][i]['bufferView']]['byteLength'] + 120
                seen.add(i)
    return size


class Merge(unittest.TestCase):
    def test_normalized_attributes_stay_apart_from_raw_ones(self):
        from test_glb_shapes import glb, sheet, flat

        doc, binary = glb([(name, sheet(flat, 1)[0]) for name in ('normalized', 'raw', 'default')])
        for mesh in doc['meshes']:
            attrs = mesh['primitives'][0]['attributes']
            attrs['_DATA'] = attrs.pop('COLOR_0')
            acc = doc['accessors'][attrs['_DATA']]
            if mesh['name'] == 'raw':
                acc['normalized'] = False
            if mesh['name'] == 'default':
                del acc['normalized']
        glb_merge.merge(doc, binary)
        self.assertEqual(['mesh' in node for node in doc['nodes']], [True, False, False, True])
        for mesh, normalized in zip(doc['meshes'], (True, False)):
            index = mesh['primitives'][0]['attributes']['_DATA']
            self.assertEqual(doc['accessors'][index].get('normalized', False), normalized)

    def test_sparse_accessors_survive_other_merges(self):
        from test_glb_shapes import glb, sheet, flat

        for field, raw in [('COLOR_0', b'\xff\x00\x00\xff'), ('indices', b'\x02\x00')]:
            with self.subTest(field=field):
                doc, binary = glb([(name, sheet(flat, 1)[0]) for name in ('a', 'b', 'sparse')])
                prim = doc['meshes'][2]['primitives'][0]
                holder = prim if field == 'indices' else prim['attributes']
                sparse = {'count': 1, 'indices': {'componentType': 5121}, 'values': {}}
                doc['accessors'][holder[field]]['sparse'] = sparse
                data = {'indices': b'\x01', 'values': raw}
                for key, payload in data.items():
                    sparse[key]['bufferView'] = append(doc, binary, payload)
                    del doc['bufferViews'][-1]['target']
                doc['buffers'][0]['byteLength'] = len(binary)
                binary = glb_merge.merge(doc, binary)
                self.assertEqual(['mesh' in node for node in doc['nodes']], [False, False, True, True])
                sparse = doc['accessors'][holder[field]]['sparse']
                for key, payload in data.items():
                    view = doc['bufferViews'][sparse[key]['bufferView']]
                    start = view['byteOffset']
                    self.assertEqual(binary[start:start + view['byteLength']], payload)

    def test_normalized_positions_before_placement(self):
        from test_glb_shapes import quantized

        doc, binary = quantized(['a', 'b'])
        doc['nodes'][1].update(translation=[5, 0, 0], scale=[2, 3, 1])
        binary = glb_merge.merge(doc, binary)
        mesh, = doc['meshes']
        pos = mesh['primitives'][0]['attributes']['POSITION']
        self.assertEqual(numbers(doc, binary, pos),
                         [(-1, 0, 0), (1, 0, 0), (0, 1, 0), (3, 0, 0), (7, 0, 0), (5, 3, 0)])

    def test_root_shared_between_scenes_keeps_its_mesh(self):
        from test_glb_shapes import glb, sheet, flat

        doc, binary = glb([(name, sheet(flat, 1)[0]) for name in ('shared', 'a', 'b')])
        doc['scenes'].append({'nodes': [0]})
        binary = glb_merge.merge(doc, binary)
        self.assertEqual(doc['scenes'][1]['nodes'], [0])
        self.assertEqual(doc['meshes'][doc['nodes'][0]['mesh']]['name'], 'shared')
        self.assertEqual(sum('mesh' in doc['nodes'][i] for i in doc['scenes'][0]['nodes']), 2)

    def run_on(self, text):
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, 'a.glb'), os.path.join(d, 'b.glb')
            subprocess.run([BOB, 'eval', '-q', '--scene', '--out', a, '-'], input=text, text=True, check=True, capture_output=True)
            subprocess.run([sys.executable, glb_merge.__file__, a, b], check=True, capture_output=True)
            subprocess.run([sys.executable, CHECK, b], check=True, capture_output=True)
            old, new = read_glb(a), read_glb(b)
            self.assertEqual(triangles(*old), triangles(*new))
            self.assertEqual([n.get('name') for n in old[0]['nodes']], [n.get('name') for n in new[0]['nodes']][:len(old[0]['nodes'])])
            self.assertLessEqual(os.path.getsize(b), apart(a) + 200)
            return new[0], sum('mesh' in n for n in old[0]['nodes']), sum('mesh' in n for n in new[0]['nodes'])

    def test_one_draw_call_for_each_material(self):
        text = ''.join(f'p{i} = sphere(0.4, segs=12, rings=6, at=({i},0,0)) | mat("{m}")\n' for i, m in enumerate(['steel', 'gold', 'steel', 'steel', 'gold', 'glass']))
        doc, before, after = self.run_on(text)
        self.assertEqual((before, after), (6, 3))
        self.assertEqual([n['name'] for n in doc['nodes'][6:]], ['steel', 'gold'])

    def test_see_through_parts_stay_apart(self):
        text = ''.join(f'p{i} = box(1, 0.1, 1, at=(0, {i}, 0)) | color({c}, 0.5)\n' for i, c in enumerate(('1, 0, 0', '0, 0, 1', '1, 0, 0')))
        doc, _, _ = self.run_on(text + ''.join(f's{i} = box(1, at=({i + 3}, 0, 0)) | mat("steel")\n' for i in range(3)))
        self.assertEqual(sum('mesh' in n for n in doc['nodes']), 4)

    def test_transmissive_parts_stay_apart_even_at_full_alpha(self):
        text = '''left = box(1) | mat("clear", transmission=0.85, alpha=1)
right = box(1, at=(2,0,0)) | mat("clear", transmission=0.85, alpha=1)
a = box(1, at=(4,0,0)) | mat("steel")
b = box(1, at=(6,0,0)) | mat("steel")
'''
        doc, before, after = self.run_on(text)
        self.assertEqual((before, after), (4, 3))
        self.assertEqual([n['name'] for n in doc['nodes'] if 'mesh' in n], ['left', 'right', 'steel'])

    def test_groups_and_copies_keep_their_places(self):
        text = '''a = box(1) | mat("steel")
b = box(1, at=(3,0,0)) | mat("steel")
c = box(1, at=(3,6,0)) | mat("steel") | pivot((3,6,0))
d = box(1, at=(3,9,0)) | mat("steel")
group("rig", ["c","d"], pivot=(1,0,0))
s = box(0.2, at=(0,0,4)) | mat("steel")
inst(s, at=[(0,0,2),(1,0,2)])
'''
        _, before, after = self.run_on(text)
        self.assertEqual((before, after), (7, 4))

    def test_what_a_clip_moves_stays(self):
        text = '''a = box(1) | mat("steel")
b = box(1, at=(3,0,0)) | mat("steel")
c = box(1, at=(0,0,2+t)) | mat("steel")
render(frames=8, fps=8)
'''
        doc, before, after = self.run_on(text)
        self.assertEqual((before, after), (3, 2))
        self.assertTrue(doc['animations'])
        for clip in doc['animations']:
            for channel in clip['channels']:
                self.assertEqual(doc['nodes'][channel['target']['node']]['name'], 'c')

    def test_tangents_follow_the_surface(self):
        from test_glb_shapes import glb, sheet, flat

        for kind, form, pair, unit in ((5126, 'f', 2**-0.5, 1), (5120, 'b', 90, 127), (5122, 'h', 23170, 32767)):
            with self.subTest(kind=kind):
                doc, binary = glb([(name, sheet(flat, 1)[0]) for name in ('a', 'b')])
                # Rotate about Y after scaling X and Y differently. Translation must not affect directions.
                doc['nodes'][1]['matrix'] = [0, 0, -3, 0, 0, 4, 0, 0, 1, 0, 0, 0, 7, 8, 9, 1]
                for mesh, sign in zip(doc['meshes'], (1, -1)):
                    raw = struct.pack('<4' + form, pair, pair, 0, sign * unit) * 4
                    mesh['primitives'][0]['attributes']['TANGENT'] = len(doc['accessors'])
                    doc['accessors'].append(dict(bufferView=append(doc, binary, raw), componentType=kind,
                                                 normalized=kind != 5126, type='VEC4', count=4))
                binary = glb_merge.merge(doc, binary)
                self.assertEqual(len(doc['meshes']), 1)
                attrs = doc['meshes'][0]['primitives'][0]['attributes']
                got = numbers(doc, binary, attrs['TANGENT'])
                self.assertEqual(len(got), 8)
                for tangent in got[4:]:
                    for x, want in zip(tangent, (0, 0.8, -0.6, -1)):
                        self.assertAlmostEqual(x, want)
                self.assertEqual([t[3] for t in got[:4]], [1] * 4)

    def test_translation_keeps_byte_tangents_packed(self):
        from test_glb_shapes import glb, sheet, flat

        doc, binary = glb([(name, sheet(flat, 1)[0]) for name in ('a', 'b')])
        doc['nodes'][1]['translation'] = [7, 8, 9]
        raw = struct.pack('<4b', 127, 0, 0, -128) * 4
        for mesh in doc['meshes']:
            mesh['primitives'][0]['attributes']['TANGENT'] = len(doc['accessors'])
            doc['accessors'].append(dict(bufferView=append(doc, binary, raw), componentType=5120,
                                         normalized=True, type='VEC4', count=4))
        binary = glb_merge.merge(doc, binary)
        index = doc['meshes'][0]['primitives'][0]['attributes']['TANGENT']
        self.assertEqual(doc['accessors'][index]['componentType'], 5120)
        self.assertEqual(numbers(doc, binary, index), [(1, 0, 0, -1)] * 8)

    def test_nothing_to_merge(self):
        _, before, after = self.run_on('a = box(1) | mat("steel")\nb = box(1, at=(2,0,0)) | mat("gold")\n')
        self.assertEqual((before, after), (2, 2))


if __name__ == '__main__':
    unittest.main()
