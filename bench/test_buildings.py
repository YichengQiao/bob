"""Walls of windows, brick, grime and the houses of examples/buildings.pipe.
Run with BOB=/path/to/bob python3 bench/test_buildings.py."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from test_shaders import dark

ROOT = Path(__file__).resolve().parents[1]
BOB = os.environ.get("BOB", ROOT / "bazel-bin" / "bob")
HOUSES = (ROOT / "examples/buildings.pipe").read_text().split("\n# The street.")[0] + "\n"
NIGHT = "world(color=(0.02,0.02,0.03))\n"
FRONT = "camera((0,-60,15), look=(0,0,15), fov=30)\n"


def run(source, *args):
    return subprocess.run([BOB, "eval", *args, "-"], input=source, text=True, capture_output=True, timeout=60)


def picture(source, *args):
    with TemporaryDirectory() as d:
        path = Path(d) / "a.png"
        r = run(source, "-q", "--size", "96x96", "--spp", "4", "--render", path, *args)
        assert r.returncode == 0, r.stderr
        return path.read_bytes()


class Windows(unittest.TestCase):
    def tower(self, look="", rest=NIGHT):
        return f'x = box(20,20,30,z0=0) | mat("windows", {look})\n{FRONT}{rest}'

    def test_more_lit_windows_are_brighter(self):
        few, half, all = (dark(self.tower(f"lit={x}")) for x in (0.02, 0.5, 1))
        self.assertGreater(few, half + 0.1)
        self.assertGreater(half, all + 0.1)

    def test_lamps_are_weak_by_day(self):
        # Only the sun counts here: without it the same lamps burn at full strength.
        sun = "world(color=(0,0,0), sun=(0,1,1), sun_strength=%s)\nrender(ground=false, exposure=0)\n"
        self.assertGreater(dark(self.tower("lit=1", sun % 5)), dark(self.tower("lit=1", sun % 0.001)) + 0.1)

    def test_bay_changes_the_width_of_a_window(self):
        self.assertNotEqual(picture(self.tower("bay=0.5")), picture(self.tower("bay=2")))
        self.assertEqual(picture(self.tower("bay=1")), picture(self.tower()))

    def test_pattern_turns_with_an_upright_part(self):
        for look in ('"windows", lit=1', '"brick", scale=1'):
            with self.subTest(look):
                source = f'x = box(20,20,30,z0=0) | mat({look}) | rot(0,0,%s)\n{NIGHT}light("sun", dir=%s, power=2)\ncamera(%s, look=(0,0,15), fov=30)\n'
                a = dark(source % (0, "(0.2,1,-0.5)", "(0,-60,15)"))
                b = dark(source % (90, "(-1,0.2,-0.5)", "(60,0,15)"))
                self.assertAlmostEqual(a, b, delta=0.02)

    def test_same_picture_on_any_number_of_threads(self):
        self.assertEqual(picture("render(threads=1)\n" + self.tower()), picture("render(threads=3)\n" + self.tower()))


class Grime(unittest.TestCase):
    def test_makes_walls_darker(self):
        for look in ('"brick"', '"concrete"', '"windows", color="#aaaaaa", scale=0.05, lit=0.01'):
            with self.subTest(look):
                wall = f'x = box(20,2,30,z0=0) | mat({look}, grime=%s)\n{FRONT}world(color=(0.55,0.55,0.55))\n'
                self.assertGreater(dark(wall % 1), dark(wall % 0))


class Houses(unittest.TestCase):
    def test_every_style_makes_closed_parts(self):
        for style, floors in (("shop", 1), ("shop", 2), ("flats", 3), ("brick", 9), ("brick", 3), ("concrete", 6), ("glass", 20)):
            with self.subTest(style=style, floors=floors):
                r = run(HOUSES + f'building("a", 20, 18, {floors}, "{style}", seed=3)', "--json")
                self.assertEqual(r.returncode, 0, r.stderr)
                parts = json.loads(r.stdout)["parts"]
                self.assertTrue(all(p["watertight"] for p in parts.values()))
                self.assertLessEqual({"a_walls_0", "a_trim_0", "a_roof_0", "a_metal_0", "a_doors_0", "a_frames_0"}, set(parts))
                self.assertEqual("a_glass_0" in parts, floors > 1)
                self.assertLess(sum(p["faces"] for p in parts.values()), 5000)
                self.assertAlmostEqual(parts["a_walls_0"]["bbox_max"][0] * 2, 20, delta=2.5)

    def test_seeds_places_and_names(self):
        both = HOUSES + 'building("a", 16, 16, 5, "brick", seed=1, at=[(0,0,0),(40,0,0)], rot=90)\nbuilding("b", 16, 16, 5, "brick", seed=1, cut=[box(8,99,99,at=(8,0,0))])'
        parts = json.loads(run(both, "--json").stdout)["parts"]
        self.assertAlmostEqual(parts["a_walls_1"]["bbox_min"][0] - parts["a_walls_0"]["bbox_min"][0], 40, places=2)
        self.assertLess(parts["b_walls_0"]["volume"], parts["a_walls_1"]["volume"] * 0.9)
        for style in ("shop", "flats", "brick", "concrete", "glass"):
            r = run(HOUSES + f'building("b", 16, 16, 6, "{style}", seed=1, cut=[box(8,99,99,at=(8.03,0,0))])', "--json")
            self.assertTrue(all(p["watertight"] for p in json.loads(r.stdout)["parts"].values()), style)
        one = 'building("a", 16, 16, 5, "brick", seed=%s)\n' + FRONT
        self.assertNotEqual(picture(HOUSES + one % 1), picture(HOUSES + one % 2))

    def test_unknown_style_is_an_error(self):
        self.assertNotEqual(run(HOUSES + 'building("a", 16, 16, 5, "castle")').returncode, 0)


if __name__ == "__main__":
    unittest.main()
