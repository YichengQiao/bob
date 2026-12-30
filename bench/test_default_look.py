#!/usr/bin/env python3
"""The look of a part that says little: shading without smooth(), colours in material names, the
default camera and the exposure."""
import json
import math
import os
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import unittest
import zlib

BOB = Path(os.environ.get("BOB", Path(__file__).resolve().parents[1] / "bazel-bin/bob")).resolve()


def run(script, name):
    with TemporaryDirectory() as directory:
        out = Path(directory) / name
        subprocess.run([str(BOB), "eval", "-q", "--render" if name.endswith("png") else "--out", str(out), "-"],
                       input=script, text=True, capture_output=True, timeout=60, check=True)
        return out.read_bytes()


def tilts(script):
    """How far the corner normals of the GLB lean from their faces, in degrees: (face, tilt)."""
    data = run(script, "a.glb")
    n = struct.unpack_from("<I", data, 12)[0]
    j, body = json.loads(data[20:20 + n]), data[28 + n:]
    mesh = j["meshes"][0]["primitives"][0]

    def read(i):
        a = j["accessors"][i]
        view = j["bufferViews"][a["bufferView"]]
        k, t = {"SCALAR": 1, "VEC3": 3}[a["type"]], {5126: "f", 5125: "I", 5123: "H", 5121: "B"}[a["componentType"]]
        x = struct.unpack_from("<%d%s" % (a["count"] * k, t), body, view.get("byteOffset", 0) + a.get("byteOffset", 0))
        return [x[i:i + k] for i in range(0, len(x), k)] if k > 1 else x

    pos, nor, ids = read(mesh["attributes"]["POSITION"]), read(mesh["attributes"]["NORMAL"]), read(mesh["indices"])
    for i in range(0, len(ids), 3):
        a, b, c = (pos[k] for k in ids[i:i + 3])
        u, v = [q - p for p, q in zip(a, b)], [q - p for p, q in zip(a, c)]
        f = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        size = math.hypot(*f)
        for k in ids[i:i + 3]:
            cos = sum(p * q for p, q in zip(f, nor[k])) / size
            yield tuple(x / size for x in f), math.degrees(math.acos(max(-1, min(1, cos))))


def picture(script):
    """The rows of RGB pixels of a small quick render."""
    return pixels(run(script + "\nrender(size=(80,60),spp=16,seed=3)\n", "a.png"))


def pixels(data):
    w, h = struct.unpack_from(">II", data, 16)
    i, z = 8, b""
    while i < len(data):
        n, kind = struct.unpack_from(">I4s", data, i)
        if kind == b"IDAT":
            z += data[i + 8:i + 8 + n]
        i += 12 + n
    raw, rows, last = zlib.decompress(z), [], bytes(3 * w)
    for y in range(h):
        kind, line = raw[y * (3 * w + 1)], bytearray(raw[y * (3 * w + 1) + 1:(y + 1) * (3 * w + 1)])
        for x in range(3 * w):
            a, b, c = line[x - 3] if x > 2 else 0, last[x], last[x - 3] if x > 2 else 0
            p = a + b - c
            paeth = min((abs(p - a), 0, a), (abs(p - b), 1, b), (abs(p - c), 2, c))[2]
            line[x] = (line[x] + (0, a, b, (a + b) // 2, paeth)[kind]) & 255
        rows.append([tuple(line[x:x + 3]) for x in range(0, 3 * w, 3)])
        last = bytes(line)
    return rows


class DefaultLook(unittest.TestCase):
    def test_edges_stay_sharp(self):
        for shape in ("box(1)", "box(1) | bevel(all,0.1)", "polygon(8,1,1)", 'text3d("BOB",0.5,0.1)',
                      "extrude2d([(-2,0),(2,0),(0,0.5)],3)", "cyl(1,2) | flat()", "cyl(1,2) | smooth(0)"):
            with self.subTest(shape=shape):
                self.assertLess(max(t for _, t in tilts("a = " + shape)), 0.05)
        self.assertLess(max(t for _, t in tilts("flat()\na = cyl(1,2)")), 0.05)

    def test_round_sides_are_smooth_and_their_caps_flat(self):
        # GLB is Y up.
        for shape in ("cyl(1,2)", "cyl(1,2) | cut(box(1,1,3))"):
            with self.subTest(shape=shape):
                t = list(tilts("a = " + shape))
                self.assertLess(max(x for f, x in t if abs(f[1]) > 0.99), 0.05)
                self.assertGreater(max(x for f, x in t if abs(f[1]) < 0.01), 4)

    def test_colour_words_in_names(self):
        def colour(mat):
            data = run("a = box(1) | mat(%s)" % mat, "a.glb")
            return json.loads(data[20:20 + struct.unpack_from("<I", data, 12)[0]])["materials"][0]["pbrMetallicRoughness"]["baseColorFactor"][:3]
        r, g, b = colour('"red_plastic"')
        self.assertGreater(r, 4 * max(g, b))
        r, g, b = colour('"Navy Blue paint"')
        self.assertGreater(b, 2 * r)
        self.assertLess(colour('"dark red"')[0], colour('"red"')[0])
        # The words of a metal's name leave its colour, and a colour that is given counts.
        self.assertEqual(colour('"dark_steel"'), colour('"steel"'))
        self.assertEqual(colour('"red", color=(0,0,1)'), [0, 0, 1])
        # Words, not letters: a "coloured" thing has no red.
        self.assertEqual(colour('"coloured"'), colour('"thing"'))
        # Nor is a cloak of oak. What is of oak still is.
        for name in ("cloak", "soaked"):
            self.assertEqual(colour('"%s"' % name), colour('"thing"'))
        for name in ("old_oak", "Oak-2", "fumed oak"):
            self.assertEqual(colour('"%s"' % name), colour('"oak"'))

    def test_the_part_fills_the_picture(self):
        for shape in ("sphere(1)", "box(0.1,0.1,3)", "box(5,1,0.1) | move(40,0,7)"):
            with self.subTest(shape=shape):
                rows = picture('a = %s | mat("neon", color=(1,0,0))\nworld(color=(0,0,0))\nrender(ground=false,bloom=0)' % shape)
                hit = [(x, y) for y, r in enumerate(rows) for x, p in enumerate(r) if p[0] > 40]
                x, y = [p[0] for p in hit], [p[1] for p in hit]
                wide, high = (max(x) - min(x) + 1) / 80, (max(y) - min(y) + 1) / 60
                self.assertAlmostEqual(max(wide, high), 0.8, delta=0.05)
                self.assertAlmostEqual((max(x) + min(x)) / 2, 39.5, delta=4)
                self.assertAlmostEqual((max(y) + min(y)) / 2, 29.5, delta=4)

    def test_a_film_holds_its_camera_and_ground(self):
        script = """render(frames=5, size=(80,60), spp=8, bloom=0)
still = box(0.4) | move(0,0,0.2) | mat("neon", color=(1,0,0))
ball = sphere(0.3) | move(0.2*frame,1.2,0.3+(%s)) | mat("neon", color=(0,0,1))
"""
        for up in ("0.3*frame", "-0.02*frame"):
            with TemporaryDirectory() as directory, self.subTest(up=up):
                subprocess.run([str(BOB), "eval", "-q", "--render", directory + "/f.png", "-"], input=script % up,
                               text=True, capture_output=True, timeout=60, check=True)
                places = []
                for f in sorted(Path(directory).iterdir()):
                    rows = pixels(f.read_bytes())
                    hit = [(x, y) for y, r in enumerate(rows) for x, p in enumerate(r) if p[0] > 200 > 2 * p[2]]
                    places.append([sum(p[k] for p in hit) / len(hit) for k in (0, 1)])
                self.assertEqual(len(places), 5)
                for p in places[:2]:
                    self.assertAlmostEqual(p[0], places[4][0], delta=0.6)
                    self.assertAlmostEqual(p[1], places[4][1], delta=0.6)

    def test_a_picture_that_shines(self):
        # Left half red, right half blue: as light, in its reflection, and in the GLB.
        with TemporaryDirectory() as directory:
            d = Path(directory)
            raw = b"".join(b"\0" + b"\xff\0\0" * 8 + b"\0\0\xff" * 8 for _ in range(16))
            chunk = lambda k, x: struct.pack(">I", len(x)) + k + x + struct.pack(">I", zlib.crc32(k + x))
            (d / "sign.png").write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0))
                                         + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
            (d / "quad.obj").write_text("v -1 0 0\nv 1 0 0\nv 1 0 1\nv -1 0 1\nvt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nf 1/1 2/2 3/3 4/4\n")
            # On the box one tile of the picture starts at x = 0, so there blue is on the left.
            for part, tile in (("box(2,0.1,1) | move(0,0,0.5)", ", tscale=2"), ('load("quad.obj")', "")):
                with self.subTest(part=part):
                    script = d / "a.pipe"
                    script.write_text("sign = " + part + ' | mat("sign", texture="sign.png", emissive=(1,1,1), emission=2%s)' % tile + """
floor = box(9,9,0.1) | move(0,0,-0.06) | mat("gloss", color=(0,0,0), roughness=0.02)
camera(at=(0,-6,1), look=(0,0,0), fov=30)
world(top=(0,0,0), horizon=(0,0,0))
render(size=(80,60), spp=16, seed=3, bloom=0)
""")
                    subprocess.run([str(BOB), "eval", "-q", "--scene", "--render", str(d / "a.png"), "--out", str(d / "a.glb"),
                                    str(script)], cwd=d, capture_output=True, timeout=60, check=True)
                    rows = pixels((d / "a.png").read_bytes())
                    for y in (22, 38):  # the sign, and the floor in front of it
                        left, right = rows[y][28], rows[y][52]
                        if tile:
                            left, right = right, left
                        self.assertGreater(left[0], 4 * left[2] + 20, y)
                        self.assertGreater(right[2], 4 * right[0] + 20, y)
                    data = (d / "a.glb").read_bytes()
                    j = json.loads(data[20:20 + struct.unpack_from("<I", data, 12)[0]])
                    sign = [m for m in j["materials"] if m["name"] == "sign"][0]
                    self.assertEqual(sign.get("emissiveTexture"), sign["pbrMetallicRoughness"].get("baseColorTexture"))
                    self.assertEqual("emissiveTexture" in sign, not tile)
                    self.assertLessEqual(len(j.get("images", [])), 1)

    def test_too_much_light_is_exposed_for(self):
        def mean(end):
            rows = picture('a = box(1)\ncamera((3,-3,2),(0,0,0))\nworld(color=(1,1,1),strength=4)\n' + end)
            return sum(sum(p) for r in rows for p in r) / (3 * 80 * 60)
        self.assertGreater(mean("render(exposure=0)"), 245)
        self.assertLess(mean(""), 215)


if __name__ == "__main__":
    unittest.main()
