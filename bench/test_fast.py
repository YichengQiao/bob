#!/usr/bin/env python3
"""--fast: pictures drawn without rays. Close to the traced ones, the same on any number of threads, still where
nothing moves, and never an error."""
import os
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BOB = os.environ.get("BOB", str(ROOT / "bazel-bin/bob"))
decode = runpy.run_path(str(Path(__file__).with_name("test_default_look.py")))["pixels"]
SCENE = """
floor = box(12,12,0.2) | move(0,0,-0.1) | mat(color=(0.5,0.5,0.5))
a = box(2,2,2) | move(-1.5,0,1) | mat(color=(0.8,0.2,0.1))
b = sphere(1) | move(1.5,0,1) | mat("gold")
c = sphere(0.6) | move(0.2,-2,0.6) | mat("glass")
render(size=(160,90)%s)
"""


def pictures(script, *more, frames=1):
    """What Bob says, and each picture as a list of its values."""
    with TemporaryDirectory() as d:
        out = Path(d) / ("p%03d.png" if frames > 1 else "p.png")
        r = subprocess.run([BOB, "eval", *more, "--frames", str(frames), "--render", str(out), "-"], input=script,
                           text=True, capture_output=True, timeout=120, check=True)
        return r.stdout + r.stderr, [[v for row in decode(p.read_bytes()) for px in row for v in px[:3]]
                                     for p in sorted(Path(d).iterdir())]


def apart(a, b):
    return (sum((x - y) ** 2 for x, y in zip(a, b)) / len(a)) ** 0.5


class Fast(unittest.TestCase):
    def test_orthographic_eye_plane(self):
        def row(parts):
            scene = parts + """
camera((0,0,0), (0,1,0), ortho=true)
world(color=(0,0,0))
render(size=(96,64), ground=false, bloom=0, exposure=0)
"""
            _, (rgb,) = pictures(scene, "--fast")
            return [rgb[i:i + 3] for i in range(32 * 96 * 3, 33 * 96 * 3, 3)]

        red = ' | mat("neon", color=(1,0,0), emission=1)'
        # A red wall behind the eye must not hide the green one ahead.
        front = 'a = box(1,.2,1, at=(0,1,0)) | mat("neon", color=(0,1,0), emission=1)\n'
        r, g, _ = row(front + 'b = box(1,.2,1, at=(0,-1,0))' + red)[48]
        self.assertGreater(g, r)
        # One plate crosses the eye plane. Only its right half is visible.
        plate = row('p = box(2,.05,1) | rot(0,0,35)' + red)
        self.assertEqual(plate[38], [0, 0, 0])
        self.assertGreater(plate[58][0], 0)
        # Both depths round to 1 in the float32 buffer.
        thin = 'p = box(1000,.00002,1000, at=(0,%s,0))' + red
        self.assertGreater(row(thin % '.00004')[48][0], 0)
        self.assertEqual(row(thin % '-.00004')[48], [0, 0, 0])

    def test_orthographic_wall_ending_at_the_eye(self):
        scene = """
p = box(1,.2,1, at=(0,-.1,0)) | mat("neon", color=(1,0,0), emission=1)
camera((0,0,0), (0,1,0), ortho=true)
world(color=(0,0,0))
render(size=(95,63), ground=false, bloom=0, exposure=0)
"""
        _, (rgb,) = pictures(scene, "--fast")
        self.assertFalse(any(rgb))

    def test_close_to_the_traced_picture(self):
        said, (drawn,) = pictures(SCENE % "", "--fast")
        self.assertIn("drawn (--fast)", said)
        said, (traced,) = pictures(SCENE % "", "--spp", "64")
        self.assertNotIn("drawn", said)
        self.assertLess(apart(drawn, traced), 16)
        self.assertLess(abs(sum(drawn) - sum(traced)) / len(drawn), 8)

    def test_the_script_can_ask_for_it(self):
        self.assertEqual(pictures(SCENE % ", fast=true")[1], pictures(SCENE % "", "--fast")[1])

    def test_threads_do_not_matter(self):
        one, four = (pictures(SCENE % (", threads=%d" % n), "--fast")[1] for n in (1, 4))
        self.assertEqual(one, four)

    def test_a_film_is_still_where_nothing_moves(self):
        script = SCENE % "" + 'd = box(0.4,0.4,0.4) | move(-4+0.1*t*24,-3,0.2)\ncamera((0,-11,5), (0,0,1))\n'
        film = pictures(script, "--fast", frames=4)[1]
        self.assertNotEqual(film[0], film[1])
        # The upper third, which the box and its shadow do not reach.
        top = len(film[0]) // 3
        for a, b in zip(film, film[1:]):
            self.assertLess(max(abs(x - y) for x, y in zip(a[:top], b[:top])), 3)

    def test_what_it_cannot_draw_is_said_once(self):
        said = pictures(SCENE % ", shutter=0.5" + "camera((0,-11,5), (0,0,1), aperture=0.1)\n", "--fast")[0]
        self.assertEqual(said.count("--fast draws no"), 1)
        self.assertNotIn("--fast draws no", pictures(SCENE % "", "--fast")[0])


if __name__ == "__main__":
    unittest.main()
