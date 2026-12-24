"""inset() takes a flat side as one, however many faces it is made of. Run with BOB=/path/to/bob."""
import json
import os
from pathlib import Path
import subprocess
import unittest

BOB = os.environ.get("BOB", Path(__file__).resolve().parents[1] / "bazel-bin" / "bob")


def run(source):
    r = subprocess.run([BOB, "eval", "--json", "--full", "-"], input=source, text=True, capture_output=True, timeout=30)
    return json.loads(r.stdout)


class Inset(unittest.TestCase):
    def parts(self, source):
        d = run(source)
        self.assertTrue(d["ok"], d)
        for p in d["parts"].values():
            self.assertTrue(p["watertight"])
        return d["parts"]

    def test_faces_of_one_plane_are_one_side(self):
        p = self.parts("""
joined = (box(2,2,.2) + box(1,2,.2, at=(1.5,0,0))) | inset(top, .1, -.05)
whole = box(3,2,.2, at=(0.5,3,0)) | inset(top, .1, -.05)
turned = (box(2,2,.2) + box(1,2,.2, at=(1.5,0,0))) | rot(20,30,40) | inset(top, .1, -.05)
twice = box(1) | inset(top, .1) | inset(top, .02, .2)
once = box(1) | inset(top, .02, .2)
""")
        for a, b in (("joined", "whole"), ("turned", "whole"), ("twice", "once")):
            self.assertAlmostEqual(p[a]["volume"], p[b]["volume"], places=9)

    def test_hole_gets_a_border_too(self):
        p = self.parts("""
flat = (box(2,2,.2) - box(.6,.6,1)) | inset(top, .05)
low = (box(2,2,.2) - box(.6,.6,1)) | inset(top, .05, -.1)
round = (box(2,2,.2) - cyl(.3,1)) | inset(top, .05)
two = (box(2,2,.2) - box(.3,.3,1) - box(.3,.3,1,at=(.6,.6,0))) | inset(top, .05, .1)
""")
        self.assertAlmostEqual(p["flat"]["volume"], .728, places=9)
        # Frusta of height 0.1: from 2 to 1.9 wide outside, from 0.6 to 0.7 inside.
        cone = lambda a, b: .1 / 3 * (a * a + a * b + b * b)
        self.assertAlmostEqual(p["low"]["volume"], .728 - cone(1.9, 2) + cone(.6, .7), places=9)
        self.assertEqual([p[k]["genus"] for k in ("flat", "low", "round", "two")], [1, 1, 1, 2])

    def test_border_after_oblique_chamfer(self):
        # A chamfer of width .1 leaves room for a .036 border even at the
        # sloping end. A short edge left by a misplaced corner used to fold.
        for end in ("", "(3,2.8),"):
            for turn in ("", " | rot(17,31,42)"):
                with self.subTest(end=end, turn=turn):
                    p = self.parts(f"""
a = extrude2d([(0,0),(4,0),(4,3),{end}(0,2)],0,1){turn} | bevel(all,.1)
b = a | inset(all,.036)
""")
                    for key in ("volume", "surface_area"):
                        self.assertAlmostEqual(p["a"][key], p["b"][key], places=9)
                    if not end:
                        self.assertAlmostEqual(p["b"]["volume"], 9.85440207728443, places=9)

    def test_no_room(self):
        for s in ("(box(2,2,.2) - cyl(.3,1)) | inset(top, .36)", "(box(2,2,.2) - cyl(.3,1)) | inset(top, .9)",
                  "(box(2,2,.2) - cyl(.3,1,at=(-.35,0,0)) - cyl(.3,1,at=(.35,0,0))) | inset(top, .06)", "box(1) | inset(top, .6)"):
            d = run("p = " + s + "\n")
            self.assertFalse(d["ok"], s)
            self.assertIn("no room for a border this wide", d["error"])


if __name__ == "__main__":
    unittest.main()
