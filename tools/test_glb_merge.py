"""Run with python3 tools/test_glb_merge.py. Needs Bob (BOB, else bazel-bin/bob) and the stdlib."""
from collections import Counter
import os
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

    def test_rgb_bytes_stay_on_four_byte_boundaries(self):
        from test_glb_shapes import glb, sheet, flat

        doc, binary = glb([(name, sheet(flat, 1)[0]) for name in ('a', 'b')])
        expected = []
        for mesh in doc['meshes']:
            # Use the fourth byte of each colour as padding instead of alpha.
            index = mesh['primitives'][0]['attributes']['COLOR_0']
            acc = doc['accessors'][index]
            acc['type'] = 'VEC3'
            doc['bufferViews'][acc['bufferView']]['byteStride'] = 4
            expected.extend(numbers(doc, binary, index))
        binary = glb_merge.merge(doc, binary)
        self.assertEqual(len(doc['meshes']), 1)
        index = doc['meshes'][0]['primitives'][0]['attributes']['COLOR_0']
        acc = doc['accessors'][index]
        self.assertEqual(doc['bufferViews'][acc['bufferView']].get('byteStride', 3), 4)
        self.assertTrue(acc['normalized'])
        self.assertEqual(numbers(doc, binary, index), expected)

    def test_interleaved_attributes_with_different_offsets(self):
        from test_glb_shapes import glb, sheet, flat
        from glb_shapes import items

        doc, binary = glb([(name, sheet(flat, 1)[0]) for name in ('a', 'b')])
        for j, mesh in enumerate(doc['meshes']):
            attrs = mesh['primitives'][0]['attributes']
            # A colour and a pair of normalized UVs in opposite orders. Leave nonzero padding.
            rgb, uv = bytes([10, 20, j, 255]), bytes([30, j, 99, 99])
            view = append(doc, binary, (uv + rgb if j else rgb + uv) * 4)
            doc['bufferViews'][view]['byteStride'] = 8
            colour = doc['accessors'][attrs['COLOR_0']]
            colour.update(bufferView=view, byteOffset=4 * j)
            attrs['TEXCOORD_0'] = len(doc['accessors'])
            doc['accessors'].append(dict(colour, type='VEC2', byteOffset=4 * (1 - j)))
        binary = glb_merge.merge(doc, binary)
        attrs = doc['meshes'][0]['primitives'][0]['attributes']
        self.assertEqual(items(doc, binary, attrs['COLOR_0']), [bytes([10, 20, j, 255]) for j in (0, 1) for _ in range(4)])
        uv = doc['accessors'][attrs['TEXCOORD_0']]
        view = doc['bufferViews'][uv['bufferView']]
        self.assertEqual(view['byteStride'], 4)
        start = view['byteOffset']
        self.assertEqual(binary[start:start + view['byteLength']], b''.join(bytes([30, j, 0, 0]) * 4 for j in (0, 1)))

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

    def test_index_width_counts_all_parts(self):
        from test_glb_shapes import glb, sheet, flat

        # Two lots of 32766 vertices, then a triangle or a quad. Index 65535 needs a uint.
        block = [(2 * i + x, y, 0) for i in range(10922) for x, y in ((0, 0), (1, 0), (0, 1))]
        for last, kind in ((block[:3], 5123), (sheet(flat, 1)[0], 5125)):
            with self.subTest(kind=kind):
                doc, binary = glb([('a', block), ('b', block), ('c', last)])
                binary = glb_merge.merge(doc, binary)
                prim = doc['meshes'][0]['primitives'][0]
                self.assertEqual(doc['accessors'][prim['indices']]['componentType'], kind)
                indices = [x for x, in numbers(doc, binary, prim['indices'])]
                self.assertEqual(indices[-len(last):], [65532, 65533, 65534, 65532, 65534, 65535][:len(last)])

    def test_nothing_to_merge(self):
        _, before, after = self.run_on('a = box(1) | mat("steel")\nb = box(1, at=(2,0,0)) | mat("gold")\n')
        self.assertEqual((before, after), (2, 2))


if __name__ == '__main__':
    unittest.main()
