"""Read back the bevels from #155. Set BOB and SCULTA to the two executables.

The translated torus fails on 1.3.1. The other two seeds exercise meshes
that can regress when a fill is removed. Keep the transform on each primitive.
"""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


TORUS = "torus(1, 0.4, segs=16, rings=12, rot=(90,30,0), at=(0.25,-0.5,-0.25)) | mirror(x)"
RADIAL = """\
_part = torus(500,200,segs=24,rings=12,rot=(106.37,73.202,-61.503),at=(-250,0,-500)) | radial(4,r=750) | rot(0,0,90)
p = _part | bevel(all, 20)
"""
SHELL = """\
_a = box(0.25,1.5,0.25,at=(0.5,-0.5,0.25)) {turn}
_b = sphere(0.75,segs=12,rings=6,rot=(0,90,180),at=(0.25,0.75,0)) {turn}
_c = _a | add(_b) | bevel(all,0.1,2)
_d = cyl(0.5,1,segs=7,axis=y,at=(0,0,0.75)) {turn}
_e = _c | add(_d)
_f = torus(1,0.25,segs=16,rings=4,at=(0.25,0,0.5)) | radial(4,r=0.25) {turn}
p = _e | intersect(_f) | bevel(all,0.05,2)
"""


class BevelFill(unittest.TestCase):
    def evaluate(self, exe, script, *args):
        r = subprocess.run([os.environ[exe], "eval", "--full" if exe == "BOB" else "--json", *args, "-"], input=script,
                           capture_output=True, text=True, timeout=90)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        part = json.loads(r.stdout)["parts"]["p"]
        self.assertTrue(part["watertight"])
        return part

    def read_back(self, script):
        with TemporaryDirectory() as tmp:
            paths = [Path(tmp) / ("part." + ext) for ext in ("obj", "stl")]
            part = self.evaluate("BOB", script, "--out", paths[0], "--out", paths[1])
            for path in paths:
                with self.subTest(format=path.suffix):
                    loaded = self.evaluate("SCULTA", f'p = load("{path.as_posix()}")\n', "--strict")
                    self.assertEqual(loaded["genus"], part["genus"])
                    self.assertEqual(loaded["components"], part["components"])
            return part

    def test_435(self):
        a = self.read_back(f"p = {TORUS} | bevel(all,0.05)\n")
        b = self.read_back(f"p = {TORUS} | move(1,1,1) | bevel(all,0.05) | move(-1,-1,-1)\n")
        self.assertEqual((a["genus"], a["components"]), (1, 1))
        self.assertAlmostEqual(b["volume"], a["volume"], delta=a["volume"] * 1e-5)

    def test_2269(self):
        self.read_back(RADIAL)

    def test_5389(self):
        for turn in ("| rot(0,0,90)", "| move(.5,.25,.125)", "| rot(0,0,37)"):
            with self.subTest(turn=turn):
                self.read_back(SHELL.format(turn=turn))


if __name__ == "__main__":
    unittest.main()
