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

    def test_different_material_names_keep_separate_meshes(self):
        doc = self.export("""
a = box(1) | mat("red",color=(1,0,0))
b = box(1,at=(2,0,0)) | mat("team_colour",color=(1,0,0))
c = box(1,at=(4,0,0)) | mat("red",color=(1,0,0))
""", "--scene", "--merge-materials")
        self.assertEqual([m["name"] for m in doc["materials"]], ["red", "team_colour"])
        self.assertEqual(doc["nodes"][0]["extras"]["bob_parts"], ["a", "c"])
        self.assertEqual(doc["nodes"][1]["name"], "b")

    def test_animated_node_and_pivot_after_merge(self):
        doc = self.export("""
render(frames=4,fps=4)
a = box(1)
b = box(1,at=(2,0,0))
door = box(1,at=(4,0,0)) | pivot((3.5,0,0))
car = box(1) | move(6+t,0,0)
""", "--scene", "--merge-materials")
        self.assertEqual([n["name"] for n in doc["nodes"]], ["a", "door", "car"])
        self.assertEqual(doc["nodes"][0]["extras"]["bob_parts"], ["a", "b"])
        self.assertEqual(doc["nodes"][1]["translation"], [3.5, 0, 0])
        targets = {c["target"]["node"] for c in doc["animations"][0]["channels"]}
        self.assertEqual(targets, {2})

    def test_default_pivot_keeps_independent_origins(self):
        src = 'pivot("center")\n' + THREE_STEEL
        self.assertEqual(self.export(src, "--scene", "--merge-materials"), self.export(src, "--scene"))

    def test_transmission_keeps_independent_meshes(self):
        src = THREE_STEEL.replace('"steel"', 'transmission=0.5')
        self.assertEqual(self.export(src, "--scene", "--merge-materials"), self.export(src, "--scene"))

    def test_same_name_with_distinct_uv_textures(self):
        from test_obj_uv import UNIT_QUAD_OBJ, png_bytes

        with TemporaryDirectory() as d:
            quad = Path(d, "quad.obj")
            quad.write_text(UNIT_QUAD_OBJ)
            red, blue = Path(d, "red.png"), Path(d, "blue.png")
            red.write_bytes(png_bytes(4, 4, 2, 8, lambda x, y: (255, 0, 0)))
            blue.write_bytes(png_bytes(4, 4, 2, 8, lambda x, y: (0, 0, 255)))
            src = "".join(f'p{i} = load("{quad.as_posix()}") | move({3*i},0,0) | mat("m",texture="{pic.as_posix()}")\n'
                          for i, pic in enumerate([red, blue, blue, red]))
            doc = self.export(src, "--scene", "--merge-materials")
        self.assertEqual([n["extras"]["bob_parts"] for n in doc["nodes"]], [["p0", "p3"], ["p1", "p2"]])
        self.assertEqual(len(doc["images"]), 2)
        for mesh in doc["meshes"]:
            attrs = mesh["primitives"][0]["attributes"]
            self.assertEqual(doc["accessors"][attrs["TEXCOORD_0"]]["count"],
                             doc["accessors"][attrs["POSITION"]]["count"])

    def test_world_space_instances_keep_their_nodes(self):
        src = """
_pin = cyl(1,3,segs=16) | smooth(angle=35)
inst(_pin, at=[(0,0,0),(5,0,0),(10,0,0)], scale=[(1,1,1),(2,1,1),(1,2,1)])
"""
        self.assertEqual(self.export(src, "--scene", "--merge-materials"), self.export(src, "--scene"))

    def test_single_instance_survives_until_reassigned(self):
        src = """
a = box(1)
_b = box(1)
inst(_b, at=[(2,0,0)])
c = box(1,at=(4,0,0))
"""
        doc = self.export(src, "--scene", "--merge-materials")
        self.assertEqual([n["name"] for n in doc["nodes"]], ["a", "b_0"])
        self.assertEqual(doc["nodes"][0]["extras"]["bob_parts"], ["a", "c"])
        doc = self.export(src + "b_0 = box(2)\n", "--scene", "--merge-materials")
        self.assertEqual(doc["nodes"][0]["extras"]["bob_parts"], ["a", "b_0", "c"])

    def test_last_part_only_export_is_unchanged(self):
        doc = self.export(THREE_STEEL, "--merge-materials")
        self.assertEqual(len(doc["meshes"]), 1)
        self.assertEqual(doc["nodes"][0]["name"], "p3")


if __name__ == "__main__":
    unittest.main()
