"""GLB --merge-materials joins parts that share a material into one mesh and primitive."""
import json
import os
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import unittest


BOB = os.environ.get("BOB", Path(__file__).resolve().parents[1] / "bazel-bin" / "bob")

THREE_STEEL = """
p1 = box(1,1,1) | mat("steel")
p2 = box(1,1,1, at=(2,0,0)) | mat("steel")
p3 = box(1,1,1, at=(4,0,0)) | mat("steel")
"""


class MergeMaterials(unittest.TestCase):
    def export(self, source, *flags):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "scene.glb"
            result = subprocess.run([BOB, "eval", *flags, "--out", path, "-"], input=source,
                                    text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            raw = path.read_bytes()
        magic, version, length, json_length, kind = struct.unpack_from("<4sIII4s", raw)
        self.assertEqual((magic, version, length, kind), (b"glTF", 2, len(raw), b"JSON"))
        return json.loads(raw[20:20 + json_length])

    def test_three_steel_parts_become_one_draw(self):
        doc = self.export(THREE_STEEL, "--scene", "--merge-materials")
        self.assertEqual(len(doc["materials"]), 1)
        self.assertEqual(doc["materials"][0]["name"], "steel")
        self.assertEqual(len(doc["meshes"]), 1)
        mesh = doc["meshes"][0]
        self.assertEqual(mesh["name"], "p1")
        self.assertEqual(len(mesh["primitives"]), 1)
        self.assertEqual(mesh["primitives"][0]["material"], 0)
        self.assertEqual(doc["nodes"][0]["name"], "p1")
        self.assertEqual(doc["nodes"][0]["mesh"], 0)
        self.assertEqual(doc["nodes"][0]["extras"], {"bob_parts": ["p1", "p2", "p3"]})
        pos = doc["accessors"][0]
        self.assertEqual(pos["min"], [-0.5, -0.5, -0.5])
        self.assertEqual(pos["max"], [4.5, 0.5, 0.5])
        self.assertEqual(pos["count"], 72)
        self.assertEqual(doc["accessors"][2]["count"], 108)

    def test_without_flag_each_part_keeps_its_mesh(self):
        doc = self.export(THREE_STEEL, "--scene")
        self.assertEqual(len(doc["nodes"]), 3)
        self.assertEqual(len(doc["meshes"]), 3)
        self.assertEqual(len(doc["materials"]), 1)
        self.assertEqual([len(m["primitives"]) for m in doc["meshes"]], [1, 1, 1])
        self.assertTrue(all("extras" not in n for n in doc["nodes"]))

    def test_only_parts_with_equal_material_merge(self):
        doc = self.export("""
p1 = box(1,1,1) | mat("steel")
p2 = box(1,1,1, at=(2,0,0)) | mat("steel")
p3 = box(1,1,1, at=(4,0,0)) | mat("steel", roughness=0.5)
p4 = box(1,1,1, at=(6,0,0)) | mat("aluminum")
""", "--scene", "--merge-materials")
        self.assertEqual(len(doc["meshes"]), 3)
        self.assertEqual(len(doc["materials"]), 3)
        self.assertEqual([n["name"] for n in doc["nodes"]], ["p1", "p3", "p4"])
        self.assertEqual(doc["nodes"][0]["extras"], {"bob_parts": ["p1", "p2"]})
        self.assertTrue(all("extras" not in n for n in doc["nodes"][1:]))
        self.assertEqual([n["mesh"] for n in doc["nodes"]], [0, 1, 2])
        self.assertEqual([m["primitives"][0]["material"] for m in doc["meshes"]], [0, 1, 2])

    def test_grouped_parts_stay_separate(self):
        doc = self.export(THREE_STEEL + 'group("g", ["p1", "p2"], pivot=(1,0,0))\n',
                          "--scene", "--merge-materials")
        self.assertEqual(len(doc["meshes"]), 3)
        self.assertEqual(len(doc["materials"]), 1)
        self.assertTrue(all("extras" not in n for n in doc["nodes"]))
        roots = [doc["nodes"][i] for i in doc["scenes"][doc["scene"]]["nodes"]]
        self.assertIn("g", [n["name"] for n in roots])

    def test_group_before_matching_parts(self):
        doc = self.export("""
anchor = box(1) | mat("aluminum")
a = box(1, at=(3,0,0)) | mat("steel")
b = box(1, at=(6,0,0)) | mat("steel")
group("rig", ["anchor"], pivot=(1,0,0))
""", "--scene", "--merge-materials")
        anchor, a, rig = doc["nodes"]
        self.assertEqual(rig["children"], [0])
        self.assertNotIn("extras", anchor)
        self.assertEqual(a["extras"]["bob_parts"], ["a", "b"])
        self.assertEqual(doc["accessors"][2]["count"], 36)
        self.assertEqual(doc["accessors"][5]["count"], 72)

    def test_instances_before_matching_parts(self):
        doc = self.export("""
_pin = box(1) | mat("aluminum")
inst(_pin, at=[(0,0,0),(1,0,0)])
a = box(1, at=(3,0,0)) | mat("steel")
b = box(1, at=(6,0,0)) | mat("steel")
""", "--scene", "--merge-materials")
        first, second, a = doc["nodes"]
        self.assertEqual(first["mesh"], second["mesh"])
        self.assertNotIn("extras", first)
        self.assertEqual(a["extras"]["bob_parts"], ["a", "b"])
        self.assertEqual(doc["accessors"][0]["max"], [0.5, 0.5, 0.5])
        self.assertEqual(doc["accessors"][5]["count"], 72)

    def test_blended_parts_share_material_but_sort_separately(self):
        doc = self.export("""
rear = box(1,0.05,1,at=(0,1,0)) | mat(color=(1,0,0),alpha=0.5)
middle = box(1,0.05,1,at=(0,0,0)) | mat(color=(0,0,1),alpha=0.5)
front = box(1,0.05,1,at=(0,-0.5,0)) | mat(color=(1,0,0),alpha=0.5)
a = box(1,at=(3,0,0)) | mat("steel")
b = box(1,at=(6,0,0)) | mat("steel")
""", "--scene", "--merge-materials")
        self.assertEqual([n["name"] for n in doc["nodes"]], ["rear", "middle", "front", "a"])
        self.assertEqual(doc["nodes"][3]["extras"]["bob_parts"], ["a", "b"])
        self.assertEqual([m["primitives"][0]["material"] for m in doc["meshes"]], [0, 1, 0, 2])
        self.assertEqual(doc["materials"][0]["alphaMode"], "BLEND")

    def test_last_part_only_export_is_unchanged(self):
        doc = self.export(THREE_STEEL, "--merge-materials")
        self.assertEqual(len(doc["meshes"]), 1)
        self.assertEqual(doc["nodes"][0]["name"], "p3")


if __name__ == "__main__":
    unittest.main()
