"""A bored spur gear must stay one gear, not split into tooth fragments."""
import json
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


BOB = os.environ.get("BOB", Path(__file__).resolve().parents[1] / "bazel-bin" / "bob")


class GearBore(unittest.TestCase):
    def eval(self, teeth, radius, *flags, angle=20):
        with TemporaryDirectory() as directory:
            out = Path(directory) / "gear.stl"
            r = subprocess.run([BOB, "eval", "--full", "--json", *flags, "--out", out, "-"],
                               input=f"gear_part=gear({teeth},h=2,pressure_angle={angle},bore={radius})\n",
                               text=True, capture_output=True, timeout=10)
            return r.returncode, json.loads(r.stdout), out.exists()

    def test_crossing_the_profile_is_rejected_before_export(self):
        for teeth, radius in ((4, 0.7425), (4, 0.73595), (5, 1.2375), (12, 4.74166)):
            for flags in ((), ("--no-strict",)):
                with self.subTest(teeth=teeth, radius=radius, flags=flags):
                    status, report, written = self.eval(teeth, radius, *flags)
                    self.assertNotEqual(status, 0)
                    self.assertFalse(report["ok"])
                    self.assertIn("bore touches or crosses the tooth-root outline", report["error"])
                    self.assertFalse(written)

    def test_valid_32_sided_bore_keeps_one_closed_gear(self):
        # The two tight controls fit the actual polygon but exceed the smallest
        # root-chord distance, so testing against a round hole would reject them.
        cases = [(4, 0.675, 20), (4, 0.735946, 20), (5, 1.23, 20), (12, 4.7416, 20), (20, 8.73, 20)]
        # A valid bore can still lose the thin web at the root during the cut.
        cases.extend([(16, 6.7499325, 35), (16, 6.7499325, 45), (200, 98.7490125, 5)])
        # The same cut can lose a very small bore far from the root.
        cases.append((64, 0.00001, 20))
        for teeth, radius, angle in cases:
            with self.subTest(teeth=teeth, radius=radius, angle=angle):
                status, report, written = self.eval(teeth, radius, angle=angle)
                base_status, base, _ = self.eval(teeth, 0, angle=angle)
                self.assertEqual((status, base_status), (0, 0), report)
                self.assertTrue(written)
                part = report["parts"]["gear_part"]
                self.assertTrue(part["watertight"])
                self.assertEqual((part["components"], part["genus"]), (1, 1))
                hole_volume = 2 * 16 * radius * radius * math.sin(math.tau / 32)
                self.assertAlmostEqual(base["parts"]["gear_part"]["volume"] - part["volume"], hole_volume,
                                       places=7)


if __name__ == "__main__":
    unittest.main()
