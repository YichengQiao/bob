"""mesh(): polygons by the numbers of their corners, with a UV for each vertex."""
import unittest

import test_surfaces

V = "[(0,0,0),(2,0,0),(2,1,0),(0,1,0)]"
UV = "[(0,0),(1,0),(1,1),(0,1)]"


class IndexedMesh(unittest.TestCase):
    evaluate, corners = test_surfaces.Surfaces.evaluate, test_surfaces.Surfaces.corners

    def test_quad(self):
        p = self.evaluate(f"mesh(vertices={V},faces=[(0,1,2,3)],uvs={UV})")
        self.assertEqual((p["verts"], p["faces"], p["tris"], p["boundary_edges"], p["surface_area"]), (4, 1, 2, 4, 2))
        p = self.evaluate(f"mesh({V},[(0,1,2),(0,2,3)],{UV},at=(1,2,3)) | scale(2)")
        self.assertEqual((p["verts"], p["boundary_edges"], p["bbox_min"], p["bbox_max"]), (4, 4, [2, 4, 6], [6, 6, 6]))

    def test_uvs_of_polygons(self):
        # UVs that follow the place, so that each corner can be checked: concave, with a point on a side, clockwise.
        for points in [[(0,0), (2,0), (2,2), (1,1), (0,2)], [(0,0), (1,0), (2,0), (2,2), (0,2)], [(0,0), (0,2), (2,2), (2,0)]]:
            vertices, uv = [(x, y, 0) for x, y in points], [(0.1 + x / 4, 0.8 - y / 4) for x, y in points]
            corners, _ = self.corners(f"mesh({vertices},[{list(range(len(points)))}],uvs={uv}) | move(1,2,0)")
            for (x, y, z), n, (u, v) in corners:
                self.assertAlmostEqual(u, 0.1 + (x - 1) / 4, 6)
                self.assertAlmostEqual(v, 0.8 - (y - 2) / 4, 6)
                self.assertEqual(n[2], -1 if len(points) == 4 else 1)

    def test_closed(self):
        expr = "mesh([(0,0,0),(1,0,0),(0,1,0),(0,0,1)],[(0,2,1),(0,1,3),(1,2,3),(2,0,3)])"
        p = self.evaluate(expr)
        self.assertTrue(p["watertight"])
        self.assertAlmostEqual(p["volume"], 1 / 6)
        self.assertTrue(self.evaluate(expr + " | cut(box(0.25))")["watertight"])
        # Points in one place, as a seam of the UVs needs them, are one point.
        p = self.evaluate("mesh([(0,0,0),(1,0,0),(0,1,0),(0,0,1),(0,0,0),(1,0,0)],[(0,2,1),(4,5,3),(1,2,3),(2,0,3)])")
        self.assertEqual((p["verts"], p["watertight"]), (4, True))
        self.assertEqual(self.evaluate("mesh([(0,0,0),(9,9,9),(1,0,0),(0,1,0)],[(0,2,3)])")["bbox_max"], [1, 1, 0])

    def test_bad(self):
        for faces, i in [("[]", 0), ("[(0,1)]", 0), ("[(0,1,2),(0,1,-1)]", 1), ("[(0,1,4)]", 0), ("[(0,1,1.5)]", 0),
                         ('[(0,1,"2")]', 0), ("[(0,1,1e999)]", 0), ("[3]", 0), ("3", 0)]:
            self.evaluate(f"mesh({V},{faces})", error=f"mesh: faces[{i}] must be 3 or more")
        self.evaluate(f"mesh({V})", error="faces[0]")
        for vertices, i in [("[]", 0), (UV, 0), ("[(0,0,0),(0,1e999,0)]", 1), ("[(0,0,0),(1,0,0),(1e200,0,0)]", 2), ("[1,2,3]", 0), ("7", 0)]:
            self.evaluate(f"mesh({vertices},[(0,1,2)])", error=f"mesh: vertices[{i}] must be")
        for uvs, i in [(V, 0), ("[(0,0)]", 1), (UV[:-1] + ",(0,0),(0,0)]", 4), ("[(0,0),(1,0),(1,1e999),(0,1)]", 2)]:
            self.evaluate(f"mesh({V},[(0,1,2,3)],{uvs})", error=f"mesh: uvs[{i}] must be a (u,v)")

    def test_grid(self):
        p = self.evaluate("mesh([(x,y,0) for y in range(5) for x in range(5)],[(i,i+1,i+6,i+5) for i in range(20) if i%5 != 4])")
        self.assertEqual((p["verts"], p["faces"], p["boundary_edges"]), (25, 16, 16))


if __name__ == "__main__":
    unittest.main()
