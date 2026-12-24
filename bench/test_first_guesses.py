#!/usr/bin/env python3
"""What people write first works: signs in text3d, water in a glass, GIFs that keep their time."""
import json
import os
import re
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BOB = os.path.abspath(os.environ.get("BOB", os.path.join(HERE, "..", "bazel-bin", "bob")))


def bob(*args, src):
    return subprocess.run([BOB, "eval", *args, "-"], input=src, capture_output=True, text=True, timeout=60)


class FirstGuesses(unittest.TestCase):
    def test_signs_in_text(self):
        for c in "&!?',/+()":
            r = bob("--json", src='a = text3d("%s", size=0.7, depth=0.1)\n' % c)
            self.assertEqual(r.returncode, 0, c + r.stdout + r.stderr)
            self.assertGreater(json.loads(r.stdout)["parts"]["a"]["volume"], 0, c)
        self.assertNotEqual(bob(src='a = text3d("A%B")\n').returncode, 0)

    def bounces(self, src):
        with tempfile.TemporaryDirectory() as d:
            r = bob("--full", "--render", os.path.join(d, "a.png"), src=src)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return int(re.search(r"bounces=(\d+)", r.stdout + r.stderr).group(1))

    def test_glass_gets_more_bounces(self):
        s = 'a = box(1,1,1) | mat("%s")\nrender(size=(16,16), spp=1%s)\n'
        self.assertEqual(self.bounces(s % ("water", "")), 12)
        self.assertEqual(self.bounces(s % ("gold", "")), 6)
        self.assertEqual(self.bounces(s % ("water", ", bounces=3")), 3)

    def test_a_picture_type_bob_cannot_write(self):
        with tempfile.TemporaryDirectory() as d:
            for f, ok in [("a.jpg", False), ("a.mp4", False), ("a.exr", False), ("a.JPG", False), ("a.png.tmp", True), ("a.b/c", False), ("noext", True), ("a.PNG", True)]:
                p = os.path.join(d, f)
                r = bob("--size", "8x8", "--spp", "1", "--render", p, src="a = box(1,1,1)")
                self.assertEqual((r.returncode == 0, os.path.exists(p)), (ok, ok), f + r.stderr)
                if f.endswith(("jpg", "mp4", "exr")):
                    self.assertIn(".y4m", r.stderr)

    def test_gif_keeps_its_time(self):
        for frames, fps, want in ((24, 12, 200), (30, 30, 100), (24, 24, 100)):
            with tempfile.TemporaryDirectory() as d:
                f = os.path.join(d, "a.gif")
                r = bob("--render", f, src="a = box(1,1,1)\nrender(size=(8,8), spp=1, frames=%d, fps=%d)\n" % (frames, fps))
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                with open(f, "rb") as g:
                    b = g.read()
            t = [int.from_bytes(m.group(1), "little") for m in re.finditer(rb"\x21\xf9\x04\x04(..)\x00\x00\x2c", b, re.S)]
            self.assertEqual((len(t), sum(t)), (frames, want))


if __name__ == "__main__":
    unittest.main()
