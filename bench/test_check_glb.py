#!/usr/bin/env python3
import json
import os
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_glb

POS = struct.pack('<9f', 0, 0, 0, 1, 0, 0, 0, 1, 0)
MINIMAL = {
    'asset': {'version': '2.0'},
    'buffers': [{'byteLength': len(POS)}],
    'bufferViews': [{'buffer': 0, 'byteOffset': 0, 'byteLength': len(POS)}],
    'accessors': [{'bufferView': 0, 'componentType': 5126, 'count': 3, 'type': 'VEC3',
                   'min': [0, 0, 0], 'max': [1, 1, 0]}],
    'meshes': [{'primitives': [{'attributes': {'POSITION': 0}}]}],
    'nodes': [{'mesh': 0}],
    'scenes': [{'nodes': [0]}],
    'scene': 0,
}


def glb(obj, bin_=None):
    jb = json.dumps(obj).encode()
    jb += b' ' * (-len(jb) % 4)
    chunks = struct.pack('<II', len(jb), 0x4E4F534A) + jb
    if bin_ is not None:
        bin_ += b'\0' * (-len(bin_) % 4)
        chunks += struct.pack('<II', len(bin_), 0x004E4942) + bin_
    return struct.pack('<III', 0x46546C67, 2, 12 + len(chunks)) + chunks


class CheckGlbTest(unittest.TestCase):
    def check_bytes(self, data):
        with tempfile.NamedTemporaryFile(suffix='.glb', delete=False) as f:
            f.write(data)
            path = f.name
        try:
            return check_glb.check(path)
        finally:
            os.unlink(path)

    def test_valid_without_materials(self):
        errs, _ = self.check_bytes(glb(MINIMAL, POS))
        self.assertEqual(errs, [])

    def test_triangle_counts_in_meshes_and_nodes(self):
        # Two indexed triangles plus one unindexed triangle, drawn by two nodes.
        doc = json.loads(json.dumps(MINIMAL))
        data = POS + struct.pack('<6H', 0, 1, 2, 2, 1, 0)
        doc['buffers'][0]['byteLength'] = len(data)
        doc['bufferViews'].append({'buffer': 0, 'byteOffset': len(POS), 'byteLength': 12})
        doc['accessors'].append({'bufferView': 1, 'componentType': 5123, 'count': 6, 'type': 'SCALAR'})
        doc['meshes'][0]['primitives'].append({'attributes': {'POSITION': 0}, 'indices': 1})
        doc['nodes'].extend([{'mesh': 0}, {'name': 'empty'}])
        doc['scenes'][0]['nodes'] = [0, 1, 2]
        errs, notes = self.check_bytes(glb(doc, data))
        self.assertEqual(errs, [])
        self.assertIn('triangles: 3 in meshes, 6 across mesh nodes', notes)
        doc['meshes'][0]['primitives'][1]['indices'] = 99
        errs, notes = self.check_bytes(glb(doc, data))
        self.assertTrue(errs)
        self.assertFalse(any(n.startswith('triangles:') for n in notes))

    def test_no_triangle_total_for_other_primitive_modes(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['meshes'][0]['primitives'][0]['mode'] = 0
        _, notes = self.check_bytes(glb(doc, POS))
        self.assertFalse(any(n.startswith('triangles:') for n in notes))

    def interleaved(self):
        doc = json.loads(json.dumps(MINIMAL))
        # Each 24-byte vertex contains a position followed by a normal.
        normal = (0, 0, 1)
        data = b''.join(struct.pack('<6f', *p, *normal)
                        for p in [(0, 0, 0), (1, 0, 0), (0, 1, 0)])
        doc['buffers'][0]['byteLength'] = len(data)
        doc['bufferViews'][0].update(byteLength=len(data), byteStride=24, target=34962)
        doc['accessors'].append({'bufferView': 0, 'byteOffset': 12, 'componentType': 5126,
                                 'count': 3, 'type': 'VEC3'})
        doc['meshes'][0]['primitives'][0]['attributes']['NORMAL'] = 1
        return doc, data

    def test_interleaved_position_and_normal(self):
        doc, data = self.interleaved()
        errs, _ = self.check_bytes(glb(doc, data))
        self.assertEqual(errs, [])

    def test_interleaved_last_element_fits_in_its_view(self):
        doc, data = self.interleaved()
        # Truncate the final normal by one component without shrinking the BIN chunk.
        doc['bufferViews'][0]['byteLength'] -= 4
        errs, _ = self.check_bytes(glb(doc, data))
        self.assertIn('accessor 1 overruns its bufferView', errs)
        self.assertNotIn('accessor 0 overruns its bufferView', errs)

    def test_interleaved_invalid_stride(self):
        doc, data = self.interleaved()
        for bad in (8, 13, 256, "24", None):
            with self.subTest(stride=bad):
                doc['bufferViews'][0]['byteStride'] = bad
                errs, _ = self.check_bytes(glb(doc, data))
                self.assertIn('accessor 0 has invalid byte stride', errs)

    def test_material_index_checked_only_when_present(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['materials'] = [{'pbrMetallicRoughness': {}}]
        doc['meshes'][0]['primitives'][0]['material'] = 1
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertTrue(any('material index' in e for e in errs))
        doc['meshes'][0]['primitives'][0]['material'] = 0
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertEqual(errs, [])

    def test_truncated_file_is_reported(self):
        errs, _ = self.check_bytes(b'glTF')
        self.assertTrue(errs)

    def test_missing_bin_chunk_is_reported_not_raised(self):
        doc = {'asset': {'version': '2.0'}, 'buffers': [{'byteLength': 12}]}
        errs, _ = self.check_bytes(glb(doc))
        self.assertTrue(any('byteLength' in e for e in errs))

    def test_zero_length_buffer_is_rejected(self):
        doc = {'asset': {'version': '2.0'}, 'buffers': [{'byteLength': 0}]}
        for data in (None, b''):
            with self.subTest(binary=data):
                errs, _ = self.check_bytes(glb(doc, data))
                self.assertTrue(any('byteLength' in e for e in errs))

    def test_bad_json_is_reported(self):
        jb = b'{not json'
        jb += b' ' * (-len(jb) % 4)
        data = struct.pack('<III', 0x46546C67, 2, 12 + 8 + len(jb)) + struct.pack('<II', len(jb), 0x4E4F534A) + jb
        errs, _ = self.check_bytes(data)
        self.assertTrue(any('JSON' in e for e in errs))

    def test_out_of_range_indexes_are_reported_not_raised(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['accessors'][0]['bufferView'] = 5
        doc['nodes'][0]['mesh'] = 9
        doc['scene'] = 4
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertTrue(any('bufferView' in e for e in errs))
        self.assertTrue(any('mesh out of range' in e for e in errs))
        self.assertTrue(any('scene index' in e for e in errs))

    def test_group_hierarchy(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['nodes'] = [{'mesh': 0}, {'name': 'g', 'translation': [1, 0, 0], 'children': [0]}]
        doc['scenes'] = [{'nodes': [1]}]
        self.assertEqual(self.check_bytes(glb(doc, POS))[0], [])
        doc['scenes'] = [{'nodes': [0, 1]}]
        self.assertTrue(any('also a child' in e for e in self.check_bytes(glb(doc, POS))[0]))
        doc['nodes'][0]['children'] = [1]
        self.assertTrue(any('cycle' in e for e in self.check_bytes(glb(doc, POS))[0]))

    def test_missing_scenes_is_ok(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc.pop('scenes')
        doc.pop('scene')
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertEqual(errs, [])

    def test_sparse_accessor_is_rejected_not_skipped(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['accessors'][0].pop('bufferView')
        doc['accessors'][0]['sparse'] = {
            'count': 1,
            'indices': {'bufferView': 0, 'componentType': 5123},
            'values': {'bufferView': 0},
        }
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertTrue(any('sparse' in e for e in errs))

    def test_bin_chunk_without_buffer_is_rejected(self):
        doc = {'asset': {'version': '2.0'}}
        errs, _ = self.check_bytes(glb(doc, b'\0\0\0\0'))
        self.assertTrue(any('BIN chunk present' in e for e in errs))
        errs, _ = self.check_bytes(glb(doc))
        self.assertEqual(errs, [])

    def test_explicit_null_collection_is_rejected(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['meshes'] = None
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertTrue(any('meshes must be an array' in e for e in errs))

    def test_huge_number_is_reported_not_raised(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['nodes'][0]['translation'] = [10 ** 400, 0, 0]
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertTrue(any('translation' in e for e in errs))

    def test_unhashable_accessor_type_is_reported_not_raised(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['accessors'][0]['type'] = [0, 0, 0]
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertTrue(any('componentType/type' in e for e in errs))

    def test_unhashable_index_component_type_is_reported_not_raised(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['accessors'].append({'bufferView': 0, 'componentType': [5123], 'count': 3, 'type': 'SCALAR'})
        doc['meshes'][0]['primitives'][0]['indices'] = 1
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertTrue(any('indices accessor' in e for e in errs))

    def test_huge_buffer_view_offset_is_reported_not_raised(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['buffers'][0]['byteLength'] = 10 ** 20
        doc['bufferViews'][0]['byteOffset'] = 10 ** 20
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertTrue(any('bufferView' in e for e in errs))
        self.assertTrue(any('past the end of the BIN chunk' in e for e in errs))

    def test_sparse_accessor_with_buffer_view_is_rejected(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['accessors'][0]['sparse'] = {
            'count': 1,
            'indices': {'bufferView': 0, 'componentType': 5123},
            'values': {'bufferView': 0},
        }
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertTrue(any('sparse' in e for e in errs))

    def test_negative_and_boolean_indexes_are_rejected(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['extensionsUsed'] = ['KHR_lights_punctual']
        doc['extensions'] = {'KHR_lights_punctual': {'lights': [{'type': 'point', 'intensity': 1}]}}
        doc['nodes'][0]['mesh'] = -1
        doc['nodes'][0]['extensions'] = {'KHR_lights_punctual': {'light': -1}}
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertIn('node 0 mesh out of range', errs)
        self.assertIn('node 0 light out of range', errs)

        doc = json.loads(json.dumps(MINIMAL))
        doc['nodes'][0]['mesh'] = False
        doc['accessors'][0]['bufferView'] = False
        doc['scene'] = False
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertIn('node 0 mesh out of range', errs)
        self.assertIn('accessor 0 bufferView index out of range', errs)
        self.assertTrue(any('scene index' in e for e in errs))

    def test_negative_or_misaligned_offsets_are_rejected(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['bufferViews'][0]['byteOffset'] = -4
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertIn('bufferView 0 out of range', errs)

        doc = json.loads(json.dumps(MINIMAL))
        doc['accessors'][0]['byteOffset'] = -4
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertIn('accessor 0 has invalid byteOffset', errs)

        doc = json.loads(json.dumps(MINIMAL))
        doc['accessors'][0]['byteOffset'] = 2
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertIn('accessor 0 byteOffset misaligned', errs)

    def test_malformed_numeric_fields_and_attribute_types_are_reported(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['materials'] = [{'pbrMetallicRoughness': {'metallicFactor': 'bad', 'baseColorFactor': [1, 'x', 0, 1]}}]
        doc['extensionsUsed'] = ['KHR_lights_punctual']
        doc['extensions'] = {'KHR_lights_punctual': {'lights': [{'type': 'spot', 'intensity': 'high',
                                                                 'spot': {'innerConeAngle': 'a', 'outerConeAngle': 1}}]}}
        doc['cameras'] = [{'type': 'perspective', 'perspective': {'yfov': 'wide', 'znear': 0.1}}]
        doc['nodes'][0].update(camera=0, rotation=['x', 0, 0, 1], translation='origin')
        doc['meshes'][0]['primitives'][0]['indices'] = 0  # VEC3 float, invalid as indices
        errs, _ = self.check_bytes(glb(doc, POS))
        self.assertIn('material 0 metallicFactor out of [0,1]', errs)
        self.assertIn('material 0 baseColorFactor out of [0,1]', errs)
        self.assertIn('light 0 invalid intensity', errs)
        self.assertTrue(any('spot angles' in e for e in errs))
        self.assertIn('camera yfov/znear must be > 0', errs)
        self.assertIn('node 0 rotation not unit', errs)
        self.assertTrue(any('indices accessor must be unsigned integer SCALAR' in e for e in errs))

    def test_invalid_position_count_with_indices(self):
        doc = json.loads(json.dumps(MINIMAL))
        data = POS + bytes([0, 1, 2])
        doc['buffers'][0]['byteLength'] = len(data)
        doc['bufferViews'].append({'buffer': 0, 'byteOffset': len(POS), 'byteLength': 3})
        doc['accessors'].append({'bufferView': 1, 'componentType': 5121, 'count': 3, 'type': 'SCALAR'})
        doc['meshes'][0]['primitives'][0]['indices'] = 1
        for count in (None, '3', False, 0):
            with self.subTest(count=count):
                doc['accessors'][0]['count'] = count
                errs, _ = self.check_bytes(glb(doc, data))
                self.assertEqual(errs, ['accessor 0 count < 1'])

    def test_huge_rotation_component_is_reported_not_raised(self):
        doc = json.loads(json.dumps(MINIMAL))
        doc['nodes'][0]['rotation'] = [10 ** 200, 0, 0, 1]
        errs, _ = self.check_bytes(glb(doc))
        self.assertIn('node 0 rotation not unit', errs)

    def test_non_vec3_normal_accessor_is_reported(self):
        doc = json.loads(json.dumps(MINIMAL))
        data = POS + struct.pack('<6f', 0, 1, 0, 1, 0, 1)
        doc['buffers'][0]['byteLength'] = len(data)
        doc['bufferViews'].append({'buffer': 0, 'byteOffset': len(POS), 'byteLength': 24})
        doc['accessors'].append({'bufferView': 1, 'componentType': 5126, 'count': 3, 'type': 'VEC2'})
        doc['meshes'][0]['primitives'][0]['attributes']['NORMAL'] = 1
        errs, _ = self.check_bytes(glb(doc, data))
        self.assertIn('mesh 0 NORMAL accessor must be VEC3', errs)


if __name__ == '__main__':
    unittest.main()
