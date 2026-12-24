"""Check what remains after trimming a self-crossing shell."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

BOB = os.environ.get("BOB", Path(__file__).resolve().parents[1] / "bazel-bin" / "bob")


class Shell(unittest.TestCase):
    def evaluate(self, source, *flags):
        r = subprocess.run([BOB, "eval", "--full", *flags, "-"], input=source,
                           text=True, capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_no_pinched_vertices_on_export(self):
        # Seed 8141. Two pairs of distinct indices used to occupy the same two points.
        body = "p = cyl(0.25, 2, segs=7, rot=(-102.336,105.428,-110.092), at=(-0.5,-0.25,-0.25)) | mirror(z)"
        with TemporaryDirectory() as d:
            obj = Path(d) / "wall.obj"
            result = self.evaluate(body + " | shell(0.05)\n", "--out", obj)
            vertices = [tuple(map(float, row.split()[1:])) for row in obj.read_text().splitlines() if row.startswith("v ")]
            self.assertEqual(len(set(vertices)), len(vertices))
            self.assertTrue(result["parts"]["p"]["watertight"])
            if result["parts"]["p"]["volume"] == self.evaluate(body + "\n")["parts"]["p"]["volume"]:
                self.assertTrue(any("part left solid" in w for w in result["warnings"]))

    def test_subtraction_can_remove_the_pinch(self):
        # Seed 15042. Testing the offset before subtracting it would discard a valid shell.
        result = self.evaluate("""_c = cyl(0.75, 1, segs=12, axis=x, rot=(0,90,180), at=(0.75,-0.75,-0.25))
_b = box(1.5, 0.75, 1, rot=(20.434,-124.325,164.303), at=(0.75,-0.5,0.25))
p = _c | cut(_b) | shell(0.02)
""")
        self.assertFalse(result["warnings"])
        self.assertTrue(result["parts"]["p"]["watertight"])
        self.assertAlmostEqual(result["parts"]["p"]["volume"], 0.15765676, places=5)


if __name__ == "__main__":
    unittest.main()
