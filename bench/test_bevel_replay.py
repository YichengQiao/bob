"""A reduced version of fuzz seed 1443, with one unrelated box removed."""
import json
import os
from pathlib import Path
import subprocess
import unittest


BOB = os.environ.get("BOB", Path(__file__).resolve().parents[1] / "bazel-bin" / "bob")


class BevelReplayTests(unittest.TestCase):
    def part(self, transform):
        # Transform the primitives before the booleans, not the finished bevel.
        script = f"""
_a = box(0.5, 0.75, 1, at=(0.25, 0.5, -0.75)){transform}
_b = box(0.75, 1.5, 0.25, rot=(30, 30, 180), at=(-0.75, 0, 0.5)){transform}
_c = _b | shell(0.1)
_d = _a | add(_c)
_e = torus(0.5, 0.1, segs=16, rings=12, rot=(90, 0, 45), at=(0.25, 0.5, -0.75)) | mirror(z){transform}
p = _d | cut(_e) | bevel(all, 0.1)
"""
        run = subprocess.run([BOB, "eval", "--full", "-"], input=script, text=True,
                             capture_output=True, check=True, timeout=20)
        part = json.loads(run.stdout)["parts"]["p"]
        self.assertTrue(part["watertight"])
        self.assertEqual((part["components"], part["genus"]), (3, 4))
        self.assertAlmostEqual(part["volume"], 0.52879338, delta=1e-6)
        return part

    def test_bevel_across_shells(self):
        base = self.part("")
        for transform in (" | rot(0, 0, 90)", " | move(-1.4322, 1.5402, -1.5649)"):
            with self.subTest(transform=transform):
                other = self.part(transform)
                for key in ("volume", "surface_area"):
                    self.assertAlmostEqual(base[key], other[key], delta=base[key] * 1e-8)


if __name__ == "__main__":
    unittest.main()
