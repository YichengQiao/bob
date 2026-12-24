"""section: the area and loops of a cut, also where corners of the mesh lie on the plane."""
import json
import math
import os
import re
from pathlib import Path
import subprocess
import unittest

BOB = os.environ.get("BOB", Path(__file__).resolve().parents[1] / "bazel-bin" / "bob")


class Section(unittest.TestCase):
    def cut(self, shape, *heights):
        lines = [f"p = {shape}"] + [f"section(p, {z!r})" for z in heights]
        r = subprocess.run([BOB, "eval", "--json", "-"], input="\n".join(lines) + "\n",
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        found = re.findall(r"area=([-\d.]+) loops=(\d+)", " ".join(json.loads(r.stdout)["log"]))
        self.assertEqual(len(found), len(heights))
        return [(float(area), int(loops)) for area, loops in found]

    def test_corners_on_the_plane(self):
        # Shape, a height with corners on it, and how many loops the cut has.
        for shape, z, loops in (
            ("sphere(1)", 0.0, 1),
            ("icosphere(1)", 0.0, 1),
            ("torus(1, 0.3)", 0.0, 2),
            ("sphere(1) | move(0, 0, 0.5)", 0.5, 1),
            ("box(1) | cut(cyl(0.2, 2))", 0.5, 2),
            ("join(sphere(1), [sphere(1, at=(3, 0, 0))])", 0.0, 2),
        ):
            with self.subTest(shape=shape):
                on, below = self.cut(shape, z, z - 1e-9)
                self.assertEqual(on[1], loops)
                self.assertEqual(on, below)

    def test_torus_is_a_ring(self):
        # The ring between two regular polygons, not the hole in the middle.
        n = 48
        (area, loops), = self.cut(f"torus(1, 0.3, segs={n})", 0.0)
        self.assertEqual(loops, 2)
        self.assertAlmostEqual(area, n / 2 * math.sin(2 * math.pi / n) * (1.3 ** 2 - 0.7 ** 2), places=3)

    def test_flat_faces(self):
        # The cut runs just below the plane.
        self.assertEqual(self.cut("box(1)", 0.5, 0.0, -0.5), [(1.0, 1), (1.0, 1), (0.0, 0)])

    def test_one_corner_touches(self):
        self.assertEqual(self.cut("cone(0.5, 0, 1)", 0.5, 2.0), [(0.0, 0), (0.0, 0)])

    def test_between_corners_as_before(self):
        self.assertEqual(self.cut("box(1)", 0.25), [(1.0, 1)])
        self.assertEqual(self.cut("torus(1, 0.3)", 0.1)[0][1], 2)


if __name__ == "__main__":
    unittest.main()
