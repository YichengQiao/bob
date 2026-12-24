"""Run with python3 tools/test_glb_instances.py. Set BOB for the .pipe round trip."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from glb_instances import EXT, add_instances
from glb_uv import read_glb
from test_glb_uv import tiny_glb

TOOL = Path(__file__).with_name('glb_instances.py')


class Instances(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name, 'prototype.glb')
        self.dst = Path(tmp.name, 'out.glb')
        tiny_glb(self.src)

    def test_append_and_preserve(self):
        doc, binary = read_glb(self.src)
        old = bytes(binary)
        node = doc['nodes'][0]
        node.update(extras={'id': 7}, translation=[2, 3, 4])
        doc['extensionsUsed'] = ['KHR_lights_punctual']
        data = {'TRANSLATION': [2, 0, 1, -1, 5, 0], 'ROTATION': [0, 0, 0, 1, 0, 1, 0, 0],
                'SCALE': [1, 2, 3, 4, 5, 6], '_COLOR_0': [1, 0, 0, 1, 0, 0.5, 1, 1]}
        self.assertEqual(add_instances(doc, binary, dict(data, extras={'rate': 120})), 2)
        self.assertEqual(binary[:len(old)], old)
        self.assertEqual(doc['buffers'][0]['byteLength'], len(binary))
        self.assertEqual(doc['extensionsUsed'], ['KHR_lights_punctual', EXT])
        self.assertEqual(doc['extensionsRequired'], [EXT])
        self.assertEqual(node['extras'], {'id': 7, 'rate': 120})
        self.assertEqual(node['translation'], [2, 3, 4])
        attrs = node['extensions'][EXT]['attributes']
        self.assertEqual(set(attrs), set(data))
        for k, values in data.items():
            a = doc['accessors'][attrs[k]]
            view = doc['bufferViews'][a['bufferView']]
            self.assertEqual((a['type'], a['componentType'], a['count']), ('VEC%d' % (len(values) // 2), 5126, 2))
            self.assertEqual((view['byteOffset'] % 4, view['byteLength']), (0, 4 * len(values)))
            self.assertEqual(list(struct.unpack_from('<%df' % len(values), binary, view['byteOffset'])), values)
        with self.assertRaisesRegex(ValueError, 'already instanced'):
            add_instances(doc, binary, data)

    def test_optional_transforms(self):
        for key, vector in [('TRANSLATION', [0, 0, 0]), ('ROTATION', [0, 0, 0, 1]), ('SCALE', [1, 1, 1])]:
            doc, binary = read_glb(self.src)
            self.assertEqual(add_instances(doc, binary, {key: vector * 7}), 7)
            self.assertEqual(len(doc['nodes']), 1)

    def test_invalid_data_leaves_prototype_alone(self):
        valid = {'TRANSLATION': [0, 0, 0]}
        for data in [{}, {'TRANSLATION': []}, {'SCALE': [1]}, {'ROTATION': [0] * 4},
                     {'ROTATION': [0, 0, 0, 2]}, {'SCALE': [1, True, 1]},
                     {'TRANSLATION': [1e48, 0, 0]}, {'TRANSLATION': [float('nan'), 0, 0]},
                     dict(valid, SCALE=[1] * 6), dict(valid, _COLOR_0=[1, 2, 3, 4]),
                     dict(valid, extra={}), dict(valid, extras=[]), dict(valid, extras={'id': 0}),
                     {'ok': False, 'log': []}, {'ok': True, 'log': ['instances.SCALE [1,1,1]'] * 2}]:
            with self.subTest(data=data):
                doc, binary = read_glb(self.src)
                doc['nodes'][0]['extras'] = {'id': 7}
                before = json.dumps(doc), bytes(binary)
                with self.assertRaises(ValueError):
                    add_instances(doc, binary, data)
                self.assertEqual((json.dumps(doc), binary), before)

    def test_reject_ambiguous_or_skinned_prototype(self):
        for nodes in [[], [{'mesh': 0}, {'mesh': 0}], [{'mesh': 0, 'skin': 0}]]:
            doc, binary = read_glb(self.src)
            doc['nodes'] = nodes
            with self.assertRaises(ValueError):
                add_instances(doc, binary, {'SCALE': [1, 1, 1]})

    def test_stdin_and_failed_write(self):
        cmd = [sys.executable, TOOL, self.src, '-', self.dst]
        subprocess.run(cmd, input=b'{"ROTATION":[0,0,0,1]}', check=True, capture_output=True)
        before = self.dst.read_bytes()
        r = subprocess.run(cmd, input=b'{"SCALE":[1,1]}', capture_output=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.dst.read_bytes(), before)

    @unittest.skipUnless(os.environ.get('BOB'), 'set BOB for the .pipe round trip')
    def test_print_from_bob(self):
        script = b"""particle=box(1)
print("ordinary output")
print("instances.TRANSLATION", [i for i in range(9)])
print('instances.extras', '{"emitter":{"rate":120}}')
"""
        report = subprocess.run([os.environ['BOB'], 'eval', '--full', '--out', self.src, '-'],
                                input=script, capture_output=True, check=True).stdout
        subprocess.run([sys.executable, TOOL, self.src, '-', self.dst], input=report, capture_output=True, check=True)
        doc, binary = read_glb(self.dst)
        node, = doc['nodes']
        self.assertEqual(node['extras'], {'emitter': {'rate': 120}})
        a = doc['accessors'][node['extensions'][EXT]['attributes']['TRANSLATION']]
        self.assertEqual(a['count'], 3)
        self.assertEqual(struct.unpack_from('<9f', binary, doc['bufferViews'][a['bufferView']]['byteOffset']), tuple(range(9)))


if __name__ == '__main__':
    unittest.main()
