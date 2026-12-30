"""Opt-in static GLB export regressions. BOB=/path/to/bob python bench/test_glb_optimize_static.py."""
import binascii
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import zlib

from check_glb import check

BOB = os.environ.get("BOB", Path(__file__).resolve().parents[1] / "bazel-bin" / "bob")


def png(path):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", binascii.crc32(kind + data) & 0xffffffff)
    data = b"\0" + bytes((200, 20, 100, 255, 20, 200, 100, 0))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(data)) + chunk(b"IEND", b""))


def primitive(doc, name):
    node = next(n for n in doc["nodes"] if n["name"] == name)
    if "mesh" not in node:
        return None
    return doc["meshes"][node["mesh"]]["primitives"][0]


def triangles(doc, name):
    part = primitive(doc, name)
    return doc["accessors"][part["indices"]]["count"] // 3 if part else 0


def data(doc, binary, index):
    a = doc["accessors"][index]
    v = doc["bufferViews"][a["bufferView"]]
    width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
    size = {5121: 1, 5123: 2, 5125: 4, 5126: 4}[a["componentType"]] * width
    start = v.get("byteOffset", 0) + a.get("byteOffset", 0)
    stride = v.get("byteStride", size)
    return [binary[start + i * stride:start + i * stride + size] for i in range(a["count"])]


class OptimizeStatic(unittest.TestCase):
    def export(self, source, optimize=False, scene=True, ext="glb"):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            png(folder / "tile.png")
            path = folder / ("scene." + ext)
            args = [str(BOB), "eval", "--out", str(path), "-"]
            if scene:
                args.insert(2, "--scene")
            if optimize:
                args.insert(2, "--optimize-static")
            subprocess.run(args, cwd=folder, input=source, text=True, capture_output=True, check=True, timeout=30)
            raw = path.read_bytes()
            if ext != "glb":
                return raw
            self.assertEqual(check(path)[0], [])
        length = struct.unpack_from("<I", raw, 12)[0]
        doc = json.loads(raw[20:20 + length])
        return doc, raw[28 + length:], raw

    def same_part(self, a, b, name):
        da, ba, _ = a
        db, bb, _ = b
        pa, pb = primitive(da, name), primitive(db, name)
        self.assertEqual(set(pa["attributes"]), set(pb["attributes"]))
        self.assertEqual(da["materials"][pa["material"]], db["materials"][pb["material"]])
        self.assertEqual(data(da, ba, pa["indices"]), data(db, bb, pb["indices"]))
        for attr in pa["attributes"]:
            self.assertEqual(data(da, ba, pa["attributes"][attr]), data(db, bb, pb["attributes"][attr]))

    def test_adjacent_and_nested_solids(self):
        s = 'a=box(2,2,2) | mat("left",color=(.5,.4,.3))\nb=box(2,2,2,at=(2,0,0)) | mat("right",color=(.3,.4,.5))\ninner=box(.5,.5,.5,at=(0,0,.5))\n'
        orig, _, _ = self.export(s)
        opt, _, _ = self.export(s, optimize=True)
        self.assertEqual([triangles(orig, n) for n in ("a", "b", "inner")], [12,12,12])
        self.assertEqual([triangles(opt, n) for n in ("a", "b", "inner")], [10,10,0])
        self.assertEqual([n['name'] for n in opt['nodes'] if n['name'] in ('a','b','inner')], ['a','b','inner'])
        for name in ('a', 'b'):
            self.assertEqual(orig['materials'][primitive(orig,name)['material']], opt['materials'][primitive(opt,name)['material']])

    def test_far_box_does_not_hide_itself(self):
        # The outward offset rounds away at 1e9, but the GLB can still represent both faces.
        a = 'a=box(512,at=(1000000000,1000000000,1000000000))\n'
        b = 'b=box(512,at=(1000000512,1000000000,1000000000))\n'
        for scene, counts in ((a, [12]), (a + b, [10, 10])):
            with self.subTest(scene=scene):
                doc, _, _ = self.export(scene, optimize=True)
                self.assertEqual([triangles(doc, n) for n in "ab"[:len(counts)]], counts)

    def test_cell_boundary_and_overlapping_boxes(self):
        # At x=0 only the shared faces may go. The outermost box covers the small part
        # even when many coincident boxes make the grid fall back to a single cell.
        for copies in (1, 64):
            with self.subTest(copies=copies):
                boxes = "".join(f"left_{i}=box(2,at=(-1,0,0))\n" for i in range(copies))
                doc, _, _ = self.export(boxes + "right=box(2,at=(1,0,0))\ninside=box(.25,at=(-1,0,0))\n", optimize=True)
                self.assertEqual(triangles(doc, "inside"), 0)
                self.assertEqual(triangles(doc, "right"), 10)
                for i in range(copies):
                    self.assertEqual(triangles(doc, f"left_{i}"), 10)

    def test_share_only_matching_culled_layouts(self):
        source = ('a=box(2)\nb=box(2,at=(2,0,0)) | mat("steel")\n'
                  'c=box(2,at=(4,0,0)) | mat("gold")\nd=box(2,at=(6,0,0))\n')
        doc, _, _ = self.export(source, optimize=True)
        a, b, c, d = [primitive(doc, n) for n in "abcd"]
        self.assertEqual([triangles(doc, n) for n in "abcd"], [10, 8, 8, 10])
        self.assertNotEqual(b["attributes"]["POSITION"], c["attributes"]["POSITION"])
        self.assertNotEqual(b["material"], c["material"])
        self.assertEqual(b["attributes"]["NORMAL"], c["attributes"]["NORMAL"])
        self.assertEqual(b["indices"], c["indices"])
        # Equal counts, opposite missing faces.
        self.assertNotEqual(a["attributes"]["NORMAL"], d["attributes"]["NORMAL"])

    def test_preserve_gap_and_unproved_box(self):
        s = 'a=box(2,2,2)\nb=box(2,2,2,at=(2.0001,0,0))\nopen=mesh([(-4,-4,0),(4,-4,0),(4,4,8),(-4,4,8)],[(0,1,2,3)])\nnear=box(.5,.5,.5,at=(0,3,4))\n'
        a,_,_=self.export(s); b,_,_=self.export(s, optimize=True)
        for name in ('a','b','near','open'):
            self.assertEqual(triangles(a,name),triangles(b,name))

    def test_protected_material_and_uv_data(self):
        s = 'outer=box(6,6,6)\nuv=box(.5,.5,.5,at=(-1,0,1)) | unwrap()\ntexture=box(.5,.5,.5,at=(0,0,1)) | unwrap() | mat(texture="tile.png")\ntransparent=box(.5,.5,.5,at=(1,0,1)) | mat(alpha=.5)\nprocedural=box(.5,.5,.5,at=(0,1,1)) | mat(shader="wood")\n'
        a=self.export(s); b=self.export(s, optimize=True)
        for name in ('uv','texture','transparent','procedural'):
            self.same_part(a,b,name)
        self.assertIn('TEXCOORD_0', primitive(b[0],'uv')['attributes'])

    def test_instanced_scene_unchanged(self):
        s = '_p=box(2,2,2)\ninst(_p,at=[(0,0,0),(2,0,0)])\n'
        self.assertEqual(self.export(s)[2], self.export(s,optimize=True)[2])

    def test_rectangular_merge_inside_one_part(self):
        source = 'joined=join(box(2,2,2),box(2,2,2,at=(2,0,0)))\n'
        a,_,_=self.export(source); b,_,_=self.export(source,optimize=True)
        self.assertEqual(triangles(a,'joined'),24)
        self.assertEqual(triangles(b,'joined'),12)
        for doc in (a,b):
            i=primitive(doc,'joined')['attributes']['POSITION']
            self.assertEqual(doc['accessors'][i]['min'], [-1,-1,-1])
            self.assertEqual(doc['accessors'][i]['max'], [3,1,1])

    def test_animated_and_skinned_scene_unchanged(self):
        moving = 'render(frames=3,fps=3)\na=box(2)\nb=box(2,at=(2+t,0,0))\n'
        rigged = 'rig=skeleton([("root",(0,0,0),(0,0,1)),("tip",(0,0,1),(0,0,2),"root")])\npart=box(.5,.5,2) | bind(rig)\nouter=box(6)\n'
        for source, key in ((moving,'animations'),(rigged,'skins')):
            with self.subTest(key=key):
                a=self.export(source); b=self.export(source,optimize=True)
                self.assertIn(key,a[0])
                self.assertEqual(a[2],b[2])

    def test_help_discovers_flag(self):
        result=subprocess.run([str(BOB),'--help'],text=True,capture_output=True,check=True,timeout=10)
        self.assertIn('--optimize-static',result.stdout)

    def test_other_formats_and_last_part_unchanged(self):
        s = 'a=box(2)\nb=box(2,at=(2,0,0))\n'
        self.assertEqual(self.export(s,scene=False)[2], self.export(s,optimize=True,scene=False)[2])
        self.assertEqual(self.export(s,ext='obj'), self.export(s,optimize=True,ext='obj'))
        self.assertEqual(self.export(s,ext='stl'), self.export(s,optimize=True,ext='stl'))


if __name__ == '__main__':
    unittest.main()
