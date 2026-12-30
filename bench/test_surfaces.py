"""One layer: plane and sheet with t=0, flip(), copies of open parts and what the files hold of them."""
import json
import os
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import unittest

BOB = Path(os.environ.get("BOB", Path(__file__).resolve().parents[1] / "bazel-bin/bob")).resolve()
GRID = "[[(0,0,0),(1,0,0),(2,0,0)],[(0,1,1),(1,1,0),(2,1,1)]]"


class Surfaces(unittest.TestCase):
    def evaluate(self, expr, *args, error=None):
        p = subprocess.run([BOB, "eval", "--strict", "--full", *args, "-"], text=True,
                           input=expr + "\n", capture_output=True, timeout=10)
        self.assertEqual(p.returncode, int(error is not None), (expr, p.stdout, p.stderr))
        result = json.loads(p.stdout)
        if error is not None:
            self.assertIn(error, result["error"])
        else:
            self.assertEqual(result.get("warnings", []), [], expr)
            return result["parts"]["result"]

    def surface(self, expr, verts, faces, boundary):
        p = self.evaluate(expr)
        self.assertFalse(p["watertight"], expr)
        self.assertEqual((p["verts"], p["faces"], p["boundary_edges"], p["non_manifold_edges"]), (verts, faces, boundary, 0), expr)
        return p

    def corners(self, expr):
        """Each corner of each triangle in the GLB as (point, normal, uv), Z up and v up."""
        with TemporaryDirectory() as d:
            path = Path(d, "a.glb")
            self.evaluate(expr, "--out", path)
            b = path.read_bytes()
        n = struct.unpack("<I", b[12:16])[0]
        doc, data = json.loads(b[20:20 + n]), b[28 + n:]

        def read(i, form):
            a = doc["accessors"][i]
            at = doc["bufferViews"][a["bufferView"]].get("byteOffset", 0) + a.get("byteOffset", 0)
            size = struct.calcsize(form)
            return [struct.unpack_from(form, data, at + size * k) for k in range(a["count"])]
        p, = doc["meshes"][0]["primitives"]
        at = p["attributes"]
        out = [((x, -z, y), (nx, -nz, ny), (u, 1 - v)) for (x, y, z), (nx, ny, nz), (u, v) in
               zip(read(at["POSITION"], "<3f"), read(at["NORMAL"], "<3f"), read(at["TEXCOORD_0"], "<2f"))]
        ids = read(p["indices"], "<H" if doc["accessors"][p["indices"]]["componentType"] == 5123 else "<I")
        return [out[i] for i, in ids], doc["materials"][0]

    def test_merge(self):
        for expr, both in [("plane(1,1,t=0)", True), ("box(2)", None)]:
            with TemporaryDirectory() as d:
                path = Path(d, "a.glb")
                self.evaluate(f"a = box(1)\nresult = {expr} | move(3,0,0)", "--merge", "--out", path)
                b = path.read_bytes()
            material, = json.loads(b[20:20 + struct.unpack("<I", b[12:16])[0]])["materials"]
            self.assertEqual(material.get("doubleSided"), both)

    def test_plane(self):
        p = self.surface("plane(2,3,t=0)", 4, 1, 4)
        self.assertEqual((p["tris"], p["surface_area"], p["bbox_min"]), (2, 6, [-1, -1.5, 0]))
        for op, up in [("", 1), (" | flip()", -1)]:
            corners, material = self.corners("plane(2,4,t=0)" + op)
            self.assertTrue(material["doubleSided"])
            self.assertEqual(len(corners), 6)
            for (x, y, z), n, uv in corners:
                self.assertEqual((z, n[2]), (0, up))
                self.assertEqual(uv, (0.5 + x / 2, 0.5 + y / 4))
        self.assertNotIn("doubleSided", self.corners("box(1) | unwrap()")[1])

    def test_sheet(self):
        self.surface(f"sheet({GRID},t=0)", 6, 2, 6)
        self.surface(f"sheet({GRID},t=0) | subsurf(1)", 15, 8, 12)
        tube = "sheet([[(0,0,z),(1,0,z),(1,1,z),(0,1,z)] for z in range(3)],t=0,wrap_u=true)"
        self.surface(tube, 12, 8, 8)
        corners, _ = self.corners(tube)
        for (x, y, z), _, (u, v) in corners:
            self.assertEqual(v, z / 2)
            self.assertIn(u, (0, 1) if (x, y) == (0, 0) else ((x + 3 * y - 2 * x * y) / 4,))
        for i in range(0, len(corners), 3):
            us = [c[2][0] for c in corners[i:i + 3]]
            self.assertEqual(max(us) - min(us), 0.25)
        cone = "sheet([[(1,0,0),(0,1,0),(-1,0,0),(0,-1,0)],[(0,0,1)]*4],t=0,wrap_u=true)".replace("[(0,0,1)]*4", "[(0,0,1) for i in range(4)]")
        self.surface(cone, 5, 4, 4)

    def test_solids_stay(self):
        self.assertEqual(self.evaluate("plane(1)")["volume"], 0.001)
        for expr in [f"sheet({GRID})", "plane(2,2,t=0.1) | cut(cyl(0.1,1))"]:
            self.assertTrue(self.evaluate(expr)["watertight"])

    def test_copies_stay_whole(self):
        for expr, n in [("plane(t=0,at=[(0,0,0),(0.5,0,0)])", 2), ("plane(t=0) | array(5,(0.5,0,0))", 5),
                        ("plane(t=0) | radial(6,0,axis=x)", 6), ("plane(t=0,at=(0.2,0,0)) | mirror(x)", 2),
                        ("plane(t=0) + plane(t=0,rot=(90,0,0))", 2), ("join(plane(t=0), plane(t=0,rot=(90,0,0)))", 2),
                        ("mesh([(0,0,0),(1,0,0),(1,1,0),(0,1,0)],[(0,1,2,3)]) | array(3,(0.5,0,0))", 3)]:
            self.assertEqual(self.surface(expr, 4 * n, n, 4 * n)["components"], n)
        corners, _ = self.corners("plane(2,t=0) | array(4,(0.5,0,0))")
        self.assertEqual({(x - 2 * u, y - 2 * v) for (x, y, _), _, (u, v) in corners}, {(k / 2 - 1, -1) for k in range(4)})
        # In a solid too, and it stays closed.
        p = self.evaluate("cyl(1,2,segs=8) | add(plane(t=0),at=[(0,0,0),(1,0,0)])")
        self.assertEqual((p["faces"], p["boundary_edges"]), (12, 8))

    def test_halves_close(self):
        half = "mesh([(0,0,0),(1,0,0),(1,1,0),(0,1,0),(0,0,1),(1,0,1),(1,1,1),(0,1,1)],[(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6)])"
        p = self.evaluate(half + " | mirror(x)")
        self.assertEqual((p["watertight"], p["volume"], p["verts"]), (True, 2, 12))

    def test_bad_args(self):
        for expr in [f"sheet({GRID},t=-1)", f"sheet({GRID},t=1e-7)", "sheet([[(1,0,1)],[]],t=0)",
                     "sheet([[(0,0,0) for x in range(2)] for y in range(2)],t=0)"]:
            self.evaluate(expr, error="sheet:")

    def test_formats(self):
        with TemporaryDirectory() as d:
            for ext in ["3mf", "step", "amf"]:
                path = Path(d, "card." + ext)
                self.evaluate("plane(t=0)", "--out", path, error="watertight")
                self.assertFalse(path.exists())
            for ext in ["glb", "obj", "stl", "ply"]:
                path = Path(d, "card." + ext)
                self.evaluate("plane(t=0)", "--out", path)
                p, = json.loads(subprocess.check_output([BOB, "inspect", "--json", path], timeout=10))["parts"].values()
                self.assertEqual((p["verts"], p["tris"], p["boundary_edges"]), (4, 2, 4))


if __name__ == "__main__":
    unittest.main()
