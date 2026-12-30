"""CPU checks for the CUDA model exporter. No GPU required."""

import io
import json
import struct
import unittest

import numpy as np

import modeling


class ExportTests(unittest.TestCase):
    def test_glb_crosses_batch_boundary(self):
        sizes = []

        class Sink(io.BytesIO):
            def write(self, b):
                sizes.append(memoryview(b).nbytes)
                return super().write(b)

        # A final triangle straddles the batch boundary and changes the bounds.
        p = np.tile([[1, 2, 3], [4, -2, 0], [-1, 1, 0]], (21846, 1)).astype("f8")
        p[-1] = [-9, 7, 8]
        n = np.tile([0, 1, 0], (len(p), 1)).astype("f4")
        n[-2:] = [[1, 0, 0], [0, 0, 1]]
        stream = Sink()
        modeling._glb(stream, {"vertices": p, "normals": n, "materials": [{}]}, "mesh")
        blob = stream.getvalue()
        size = struct.unpack_from("<I", blob, 12)[0]
        doc = json.loads(blob[20 : 20 + size])
        self.assertEqual(doc["accessors"][0]["min"], [-9, 0, -7])
        self.assertEqual(doc["accessors"][0]["max"], [4, 8, 2])
        body = blob[28 + size :]
        self.assertEqual(len(body), doc["buffers"][0]["byteLength"])
        expected = p[:, [0, 2, 1]] * [1, 1, -1]
        np.testing.assert_array_equal(np.frombuffer(body, "<f4", p.size).reshape(-1, 3), expected)
        normals = np.frombuffer(body, "<f4", n.size, 12 * len(p)).reshape(-1, 3)
        np.testing.assert_array_equal(normals, n[:, [0, 2, 1]] * [1, 1, -1])
        indices = np.frombuffer(body, "<u4", offset=24 * len(p))
        np.testing.assert_array_equal(indices, np.arange(len(p)))
        self.assertLessEqual(max(sizes), 65536 * 12)
