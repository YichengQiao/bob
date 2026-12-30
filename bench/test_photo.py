#!/usr/bin/env python3
"""What makes a render look like a photograph: photo(), pieces and copies that differ, wood that runs
along each piece, an uneven finish, rounded edges. None of it may reach the geometry."""
import os
from pathlib import Path
import runpy
import subprocess
import unittest

_look = runpy.run_path(str(Path(__file__).with_name("test_default_look.py")))
run, pixels = _look["run"], _look["pixels"]
BOB = Path(os.environ.get("BOB", Path(__file__).resolve().parents[1] / "bazel-bin/bob")).resolve()
# Seen from above in even light, 80 x 60 pixels over 8 x 6 units.
ABOVE = """
camera((0,-0.001,20), (0,0,0), fov=17.06)
world(color=(1,1,1))
render(size=(80,60), spp=%d, ground=false, denoise=false, exposure=0, bloom=0)
"""


def above(script, spp=64):
    return pixels(run(script + ABOVE % spp, "a.png"))


def spread(values):
    mean = sum(values) / len(values)
    return (sum((v - mean) ** 2 for v in values) / len(values)) ** 0.5


class Photo(unittest.TestCase):
    def test_pieces_differ(self):
        def colours(n, more):
            row = "a = join([box(1,1,0.2) | bevel(all,0.01) | move(1.4*i-2.8,0,0) for i in range(%d)]) | mat(color=(0.6,0.3,0.2), round=0%s)"
            seen = []
            for c in [above(row % (n, more))[30][12 + 14 * i] for i in range(n)]:
                if all(max(abs(p - q) for p, q in zip(c, d)) > 2 for d in seen):
                    seen.append(c)
            return seen
        self.assertEqual(len(colours(5, ", vary=0")), 1)
        self.assertGreaterEqual(len(colours(5, "")), 4)
        # Two may be a pair: they stay alike.
        self.assertEqual(len(colours(2, "")), 1)

    def test_wood_runs_along_the_piece(self):
        # Along the grain the colour changes less than across it, whichever way the piece lies.
        for turn in (0, 90):
            with self.subTest(turn=turn):
                rows = above('a = box(7,4,0.3) | rot(0,0,%d) | mat("wood", bump=0, wear=0, round=0)' % turn)
                middle = [[rows[y][x][0] for x in range(25, 55)] for y in range(15, 45)]
                along, across = sum(spread(r) for r in middle), sum(spread(c) for c in zip(*middle))
                if turn:
                    along, across = across, along
                self.assertLess(1.2 * along, across)

    def test_presets_are_uneven_unless_wear_is_0(self):
        def unevenness(more):
            rows = above('a = box(7,5,0.3) | mat("ceramic", color=(0.5,0.5,0.5), round=0%s)' % more)
            # Means of 5 x 5 pixels, so that what is left of the noise counts little.
            return spread([sum(rows[y + j][x + i][0] for i in range(5) for j in range(5)) / 25
                           for y in range(10, 50, 5) for x in range(10, 70, 5)])
        self.assertGreater(unevenness(""), 2 * unevenness(", wear=0") + 0.3)

    def test_edges_are_rounded_by_default(self):
        script = """a = box(4,4,1) | mat(color=(0.02,0.02,0.02), roughness=0.3%s)
light("sun", dir=(-1,0,-0.03), power=9)
camera((0,-0.001,20), (0,0,0), fov=17.06)
world(color=(0,0,0))
render(size=(320,240), spp=16, ground=false, denoise=false, exposure=0, bloom=0)
"""
        edge = lambda more: max(p[0] for p in pixels(run(script % more, "a.png"))[120][230:250])
        self.assertGreater(edge(""), edge(", round=0") + 15)

    def test_highlight_crosses_the_diagonals_of_a_thin_rim(self):
        # The two sides of this lip are closer than the default rounding radius.
        script = """units("m")
bowl = revolve([(0.030,0),(0.048,0.030),(0.060,0.056),(0.059,0.0562),(0.047,0.032),(0.029,0.004)], segs=64) | mat("glaze", color=(0.03,0.03,0.035), roughness=0.1, clearcoat=0.8%s) | smooth(60)
light("area", at=(-0.4,0.35,0.4), look=(0,0,0.04), power=9, size=0.25)
world(color=(0.55,0.55,0.55), strength=0.4)
camera((0,-0.30,0.15), (0,0,0.04), fov=26)
ground(color=(0.18,0.17,0.16), roughness=0.6)
render(size=(450,320), spp=16, studio=false, tonemap=agx)
"""
        def lit_columns(more):
            rows = pixels(run(script % more, "rim.png"))
            return sum(max(row[x][0] for row in rows[143:165]) > 150 for x in range(98, 126))

        # The glint on the near left runs through the strip, including the half of
        # each quad away from the outer edge. Switching off rounding leaves the sharp profile.
        self.assertGreaterEqual(lit_columns(""), 25)
        self.assertLessEqual(lit_columns(", round=0"), 3)

    def test_the_lens_is_focused_on_the_part(self):
        script = """near = box(0.05) | mat("neon", color=(1,1,1))
far = box(0.45,0.05,1.5) | move(0.35,1,0) | mat("neon", color=(1,1,1))
camera((0,-0.3,0), (0,0,0), fov=40%s)
world(color=(0,0,0))
photo(size=(160,120), spp=64, ground=false, denoise=false, bloom=0, lens=0, exposure=0)
"""
        def greys(more):
            rows = pixels(run(script % more, "a.png"))
            return [sum(30 < p[0] < 200 for p in row) for row in (rows[10], rows[60][:80])]
        (far, near), (sharp, _) = greys(""), greys(", aperture=0")
        self.assertGreater(far, sharp + 1)
        self.assertLessEqual(near, 3)

    def test_a_photo_is_lit_from_the_left_of_the_camera(self):
        for at in ("(0,-6,1)", "(6,0,1)"):
            with self.subTest(at=at):
                rows = pixels(run("a = sphere(1) | mat(color=(0.7,0.7,0.7))\ncamera(%s,(0,0,0),fov=30)\nphoto(size=(80,60),spp=16)\n" % at, "a.png"))
                self.assertGreater(rows[28][30][0], rows[28][50][0] + 25)

    def test_geometry_stays(self):
        script = 'a = join([cyl(0.2,1,z0=0) | move(i,0,0) for i in range(4)]) | mat("wood"%s)\n'
        plain = script % ", vary=0, wear=0, round=0"
        for name in ("a.stl", "a.obj"):
            with self.subTest(name=name):
                self.assertEqual(run(script % "" + "photo()\n", name), run(plain, name))
        report = lambda s: subprocess.run([str(BOB), "eval", "-"], input=s, text=True, capture_output=True, check=True).stdout.split("\n", 1)[1]
        self.assertEqual(report(script % "" + "photo()\n"), report(plain))


if __name__ == "__main__":
    unittest.main()
