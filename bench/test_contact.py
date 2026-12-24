"""Renders where surfaces meet: a glass that stands on a table, and moving parts with nothing behind them."""
import os
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import unittest
import zlib

BOB = os.environ.get("BOB", Path(__file__).resolve().parents[1] / "bazel-bin" / "bob")


def pixels(source):
    """The pixels of the first picture of a script, as tuples of 3 or 4 bytes."""
    with TemporaryDirectory() as d:
        r = subprocess.run([BOB, "eval", "-q", "--render", Path(d) / "a.png", "-"], input=source, text=True, capture_output=True, timeout=120)
        assert r.returncode == 0, r.stdout + r.stderr
        data = sorted(Path(d).glob("a*.png"))[0].read_bytes()
    at, raw = 8, b""
    while at < len(data):
        n, kind = struct.unpack_from(">I4s", data, at)
        if kind == b"IHDR":
            w, h = struct.unpack_from(">II", data, at + 8)
            step = {2: 3, 6: 4}[data[at + 17]]
        if kind == b"IDAT":
            raw += data[at + 8:at + 8 + n]
        at += 12 + n
    raw, line, out = zlib.decompress(raw), bytes(w * step), []
    for y in range(h):
        kind, row = raw[y * (w * step + 1)], bytearray(raw[y * (w * step + 1) + 1:(y + 1) * (w * step + 1)])
        for i in range(len(row)):
            a, b, c = row[i - step] if i >= step else 0, line[i], line[i - step] if i >= step else 0
            p = a + b - c
            paeth = min((a, b, c), key=lambda v: abs(p - v))
            row[i] = (row[i] + (0, a, b, (a + b) // 2, paeth)[kind]) & 255
        line = bytes(row)
        out += [tuple(row[i:i + step]) for i in range(0, len(row), step)]
    return out


def apart(a, b):
    """The mean difference of two pictures."""
    return sum(abs(x - y) for p, q in zip(a, b) for x, y in zip(p, q)) / (3 * len(a))


class Contact(unittest.TestCase):
    def test_glass_on_a_table_touches_it(self):
        # Rounding used to say for every place and height anew whether there was a gap of air under the glass.
        def scene(x, y, top, sunk):
            return f"""table = box(1.2, 0.8, 0.06, at=(0.3,0.8,{top - 0.03})) | mat(color=(0.4,0.2,0.1))
cup = cyl(0.07, 0.16, at=({x},{y},{top + 0.08 - sunk}), segs=12) | mat("glass")
world(color=(0.8,0.8,0.8))
camera(({x},{y - 0.5},{top + 0.45}), ({x},{y},{top + 0.03}), fov=20)
render(size=(64,36), spp=8, denoise=false, threads=2)
"""
        for at in ((0.73, 0.65, 0.7), (0.4, 0.5, 0.9), (0.6, 0.7, 1.0)):
            touching, sunk, above = (pixels(scene(*at, k)) for k in (0, 0.0005, -0.0005))
            self.assertLess(apart(touching, sunk), 0.5, at)
            self.assertGreater(apart(touching, above), 5, at)

    def test_a_moving_part_keeps_its_colour_at_the_edges(self):
        # The moments of motion blur in which the part is elsewhere used to darken it, as if black were behind it.
        got = pixels("""ball = sphere(0.3, at=(-0.6 + 7*t,0,0.3), segs=48) | mat(color=(0.9,0.6,0.4), roughness=1)
world(color=(1,1,1))
camera((0,-3.5,0.3), (0,0,0.3), fov=35)
render(size=(96,54), spp=32, frames=1, fps=10, shutter=0.5, transparent=true, denoise=false, threads=2)
""")
        whole = [p[0] for p in got if p[3] == 255]
        edge = [p[0] for p in got if 40 < p[3] < 200]
        self.assertGreater(len(edge), 100)
        self.assertGreater(sum(edge) / len(edge), 0.85 * sum(whole) / len(whole))


if __name__ == "__main__":
    unittest.main()
