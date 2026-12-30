#!/usr/bin/env python3
"""Pictures inside loaded glTF models and holes in PNG textures: path traced, --fast and in GLB files.
All models and pictures are made here.

Run with: BOB=/path/to/bob python3 bench/test_textures.py
"""

import base64
import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import zlib

from test_obj_uv import BOB

RED, GREEN, BLUE, WHITE = (230, 20, 20), (20, 200, 20), (20, 20, 230), (240, 240, 240)


def png(w, h, at, depth=8, kind=6, pal=None, clear=None, lace=0):
    """A PNG of what `at(x, y)` gives for each pixel."""
    px = lambda v: b"".join(struct.pack(">H", c * 257) if depth == 16 else bytes([c]) for c in v)
    raw = b"".join(b"\0" + b"".join(px(at(x, y)) for x in range(w)) for y in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, kind, 0, 0, lace))
            + (chunk(b"PLTE", bytes(pal)) if pal else b"") + (chunk(b"tRNS", bytes(clear)) if clear else b"")
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def unpng(d):
    """(width, height, channels, rows) of an 8-bit PNG as Bob writes them."""
    w, h, _, kind = struct.unpack_from(">IIBB", d, 16)
    n = {2: 3, 6: 4}[kind]
    i, z = 8, b""
    while i < len(d):
        k = struct.unpack_from(">I", d, i)[0]
        if d[i + 4:i + 8] == b"IDAT":
            z += d[i + 8:i + 8 + k]
        i += k + 12
    raw, rows, up = zlib.decompress(z), [], bytes(w * n)
    for y in range(h):
        f, r = raw[y * (w * n + 1)], bytearray(raw[y * (w * n + 1) + 1:(y + 1) * (w * n + 1)])
        for x in range(len(r)):
            a, b, c = (r[x - n] if x >= n else 0), up[x], (up[x - n] if x >= n else 0)
            q = a + b - c
            r[x] = (r[x] + (0, a, b, (a + b) // 2, min((a, b, c), key=lambda v: abs(q - v)))[f]) & 255
        rows.append([tuple(r[x:x + n]) for x in range(0, len(r), n)])
        up = bytes(r)
    return w, h, n, rows


def corners(x, y, n=8):
    """Red top left, green top right, blue bottom left, white bottom right."""
    return ((RED, GREEN), (BLUE, WHITE))[y >= n / 2][x >= n / 2]


QUAD = png(8, 8, corners, kind=2)
UV = ((0, 1), (1, 1), (1, 0), (0, 0))  # bottom left first; v runs down


def ramps(x, y):
    return 15 * x, 20 * y, 128 + 7 * (x - y)


def grey(x, y):
    return (8 * x + 9 * y,) * 3


# JPEG pictures, 17 x 13, by Pillow: what they show, and how far they may be from it.
JPEGS = {
    "plain": (ramps, 6,
        "/9j/2wBDAAIBAQIBAQICAgICAgICAwUDAwMDAwYEBAMFBwYHBwcGBwcICQsJCAgKCAcHCg0KCgsMDAwMBwkODw0MDgsMDAz/2wBDAQICAgMDAwYDAwYMCAcIDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA"
        "wMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAz/wAARCAANABEDAREAAhEBAxEB/8QAFgABAQEAAAAAAAAAAAAAAAAACAcG/8QAJRAAAAMGBgMAAAAAAAAAAAAAAAEHBQgiJEJRExcYIzOiUmSS/8QA"
        "GQEAAwADAAAAAAAAAAAAAAAABQcIBgkK/8QAIhEAAQIFBAMAAAAAAAAAAAAAAAQGByJRYqEBFhcyIVLw/9oADAMBAAIRAxEAPwAOI+5xxStqRQCaLt+TCWBEfrMKpH3OOKVtSD6aLmvuW8wIj9Zyv6"
        "NvU6gly5fkfvI9xtUeQdj7UPQhqoTPhf8AanOEwHUsl8ipR9B2OeFDaggfTPhfXJbrAdayUr+RTH8S+CBHe6+uR/bqV1yf/9k="),
    "half": (ramps, 16,  # colour at half size, a marker after each unit
        "/9j/2wBDAAIBAQIBAQICAgICAgICAwUDAwMDAwYEBAMFBwYHBwcGBwcICQsJCAgKCAcHCg0KCgsMDAwMBwkODw0MDgsMDAz/2wBDAQICAgMDAwYDAwYMCAcIDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA"
        "wMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAz/wAARCAANABEDASIAAhEBAxEB/8QAFwABAQEBAAAAAAAAAAAAAAAACAAGCf/EACUQAAECBAQHAAAAAAAAAAAAAAABBwUIQlEiJDOiExcYI1Jkkv/E"
        "ABcBAAMBAAAAAAAAAAAAAAAAAAMFBgj/xAAjEQABAQUJAAAAAAAAAAAAAAAABAECByGhBQgXGCIjQVFS/90ABAAB/9oADAMBAAIRAxEAPwAOM/JxpZW1Iqmfk40srakSjPMPB+1h2IKln2Hg68LDah"
        "Adm3pFktT1SHgBH9TtTbwf/9DTdG3qbSOnvIqD+KfCEPs0iz09U1pj8p7af//Z"),
    "steps": (ramps, 10,  # progressive, colour half as wide
        "/9j/2wBDAAIBAQIBAQICAgICAgICAwUDAwMDAwYEBAMFBwYHBwcGBwcICQsJCAgKCAcHCg0KCgsMDAwMBwkODw0MDgsMDAz/2wBDAQICAgMDAwYDAwYMCAcIDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA"
        "wMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAz/wgARCAANABEDASEAAhEBAxEB/8QAFwAAAwEAAAAAAAAAAAAAAAAAAAYHBf/EABYBAQEBAAAAAAAAAAAAAAAAAAUHCP/aAAwDAQACEAMQAAABhtVo"
        "7jgI3baquW8MN4jdv//EABkQAAMBAQEAAAAAAAAAAAAAAAADBQYVFv/aAAgBAQABBQKPjiPjjxpHgpI8FJwkn//EAB0RAAECBwAAAAAAAAAAAAAAAAADBgUVFiEiMmH/2gAIAQMBAT8BYDj1uVH0YE"
        "VWxJqqf//EABsRAAEEAwAAAAAAAAAAAAAAAAADBAVhBhUW/9oACAECAQE/AW2XWddY2nFzdrn/xAAYEAADAQEAAAAAAAAAAAAAAAAAASIQMv/aAAgBAQAGPwJSKTkQs//EABoQAAICAwAAAAAAAAAA"
        "AAAAAAChQfERYfD/2gAIAQEAAT8hpSlOcEAiARoR/9oADAMBAAIAAwAAABDzvf/EABcRAAMBAAAAAAAAAAAAAAAAAAAQoWH/2gAIAQMBAT8QnqmmtP/EABoRAAICAwAAAAAAAAAAAAAAAAAhEaExYf"
        "D/2gAIAQIBAT8QwnmRF2b7P//EABwQAAEDBQAAAAAAAAAAAAAAAAABEKFBYYGR4f/aAAgBAQABPxCGEMzclFGKktNT/9k="),
    "grey": (grey, 3,
        "/9j/2wBDAAIBAQIBAQICAgICAgICAwUDAwMDAwYEBAMFBwYHBwcGBwcICQsJCAgKCAcHCg0KCgsMDAwMBwkODw0MDgsMDAz/wAALCAANABEBAREA/8QAFQABAQAAAAAAAAAAAAAAAAAACAn/xAAgEA"
        "AABQQDAQAAAAAAAAAAAAAACCRCUQUHITQXGKJk/9oACAEBAAA/AJ2ltK3rpoaKAFtK3rpoaEh1b+byDoW2ztLT4hooAW2ztLT4hoSHDtLjyP/Z"),
    "rgb": (ramps, 3,  # red, green and blue, by an Adobe head
        "/9j/7gAOQWRvYmUAZAAAAAAA/9sAQwACAQECAQECAgICAgICAgMFAwMDAwMGBAQDBQcGBwcHBgcHCAkLCQgICggHBwoNCgoLDAwMDAcJDg8NDA4LDAwM/8AAEQgADQARA1IRAEcRAEIRAP/EABgAAA"
        "MBAQAAAAAAAAAAAAAAAAAICQoH/8QALBAAAQAFCgYDAAAAAAAAAAAAAAgJGFGjAQUGGSNEUmWC0QcXITNBQmOhov/aAAwDUgBHAEIAAD8AmiruuOkReqSyyGCP6QHYt3eS8Cu646QqksshjwI/pAdi"
        "3d5KHBVJZZDO/NAfP9mRFXdcdJpEYkolghSbmdZH/ibOFh1d7F4Fd1x0gxJRLBCk3HgR/wCJs4WHV3sUOBiSiWCFJud+5mzg/wDR/9k="),
}


class Model:
    """A glTF file with one square 2 x 2, that looks toward -y in Bob, for each material."""

    def __init__(self):
        self.bin, self.doc = b"", {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": []}], "nodes": [], "meshes": [],
                                   "materials": [], "accessors": [], "bufferViews": [], "textures": [], "images": [], "samplers": []}

    def view(self, data, pad=0):
        self.bin += b"\0" * (-len(self.bin) % 4 + pad)
        self.doc["bufferViews"].append({"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(data)})
        self.bin += data
        return len(self.doc["bufferViews"]) - 1

    def add(self, key, v):
        self.doc[key].append(v)
        return len(self.doc[key]) - 1

    def picture(self, data, pad=0, **sampler):
        """A texture; `data` is a PNG or JPEG, or the uri of one."""
        im = {"uri": data} if isinstance(data, str) else {"mimeType": "image/png", "bufferView": self.view(data, pad)}
        t = {"source": self.add("images", im)}
        if sampler:
            t["sampler"] = self.add("samplers", sampler)
        return {"index": self.add("textures", t)}

    def square(self, material, at=0.0, uvs=(UV,), name=None):
        pos = [(at - 1, -1, 0), (at + 1, -1, 0), (at + 1, 1, 0), (at - 1, 1, 0)]
        attr = {"POSITION": self.add("accessors", {"bufferView": self.view(struct.pack("<12f", *sum(pos, ()))), "componentType": 5126,
                                                   "count": 4, "type": "VEC3", "min": [at - 1, -1, 0], "max": [at + 1, 1, 0]})}
        for i, uv in enumerate(uvs):
            attr[f"TEXCOORD_{i}"] = self.add("accessors", {"bufferView": self.view(struct.pack("<8f", *(c for t in uv for c in t))),
                                                           "componentType": 5126, "count": 4, "type": "VEC2"})
        i = self.add("accessors", {"bufferView": self.view(struct.pack("<6H", 0, 1, 2, 0, 2, 3)), "componentType": 5123, "count": 6, "type": "SCALAR"})
        mesh = self.add("meshes", {"primitives": [{"attributes": attr, "indices": i, "material": material if isinstance(material, int) else self.add("materials", material)}]})
        self.doc["scenes"][0]["nodes"].append(self.add("nodes", {"mesh": mesh, "name": name or f"part{mesh}"}))
        return self

    def json(self, **buffer):
        doc = {k: v for k, v in self.doc.items() if v != []}
        doc["buffers"] = [{"byteLength": len(self.bin), **buffer}]
        return json.dumps(doc).encode()

    def glb(self):
        self.bin += b"\0" * (-len(self.bin) % 4)
        j = self.json()
        j += b" " * (-len(j) % 4)
        return (struct.pack("<III", 0x46546C67, 2, 28 + len(j) + len(self.bin)) + struct.pack("<II", len(j), 0x4E4F534A) + j
                + struct.pack("<II", len(self.bin), 0x004E4942) + self.bin)


def uri(data, kind="image/png"):
    return f"data:{kind};base64," + base64.b64encode(data).decode()


def base(t, **more):
    mat = {"pbrMetallicRoughness": {"baseColorTexture": t, "metallicFactor": 0, "roughnessFactor": 1}}
    mat.update(more)
    return mat


# A plate with the picture once on it.
PLATE = b"v -1 0 -1\nv 1 0 -1\nv 1 0 1\nv -1 0 1\nvt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nf 1/1 2/2 3/3 4/4\n"

VIEW = """
world(color=(1,1,1), strength=1)
camera((%s,-6,0), (%s,0,0), fov=%s)
render(size=(%d,%d), spp=16, bounces=%d, ground=false, denoise=false, tonemap=none)
"""


class Textures(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def write(self, name, data):
        (self.dir / name).write_bytes(data)

    def run_bob(self, *args, ok=True):
        run = subprocess.run([str(BOB), *args], cwd=self.dir, capture_output=True, text=True, timeout=60)
        if ok:
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        return run

    def shot(self, body, fast=False, x=0, fov=24, size=(64, 64), bounces=1, say=None):
        """The rows of the picture of a script, seen from -y."""
        (self.dir / "s.pipe").write_text(body + VIEW % (x, x, fov, *size, bounces))
        run = self.run_bob("render", *(["--fast"] if fast else []), "--out", "s.png", "s.pipe")
        for s in [say] if isinstance(say, str) else say or []:
            self.assertIn(s, run.stdout + run.stderr)
        if say is None:
            self.assertNotIn("left out", run.stdout + run.stderr)
        return unpng((self.dir / "s.png").read_bytes())[3]

    def like(self, got, want):
        """Whether a pixel has the hue of a colour."""
        top = max(*got, 90)
        self.assertTrue(all((g > top * 0.7) == (w > 150) for g, w in zip(got, want)), f"{got} is not like {want}")

    def four(self, rows, want=(RED, GREEN, BLUE, WHITE)):
        for (x, y), c in zip(((16, 16), (48, 16), (16, 48), (48, 48)), want):
            self.like(rows[y][x], c)

    def glb(self, body):
        """The document of the GLB file of a script, and its pictures."""
        (self.dir / "g.pipe").write_text(body)
        self.run_bob("eval", "--scene", "--out", "g.glb", "g.pipe")
        return self.open("g.glb")

    def open(self, name):
        d = (self.dir / name).read_bytes()
        n = struct.unpack_from("<I", d, 12)[0]
        doc = json.loads(d[20:20 + n])
        views = [doc["bufferViews"][i["bufferView"]] for i in doc.get("images", [])]
        return doc, [unpng(d[28 + n + v["byteOffset"]:][:v["byteLength"]]) for v in views]

    # Pictures in models.

    def test_every_place_of_a_picture(self):
        shots = []
        for pad in range(3):
            m = Model()
            m.square(base(m.picture(QUAD, pad)))
            self.write("m.glb", m.glb())
            shots.append(self.shot('load("m.glb")'))
            # The same with all data in the text, and beside it.
            self.write("m.gltf", m.json(uri=uri(m.bin, "application/octet-stream")))
            shots.append(self.shot('load("m.gltf")'))
            self.write("m.bin", m.bin)
            self.write("m.gltf", m.json(uri="m.bin"))
            shots.append(self.shot('load("m.gltf")'))
        self.write("a quad.png", QUAD)
        for u in (uri(QUAD), "a%20quad.png", "a quad.png"):
            m = Model()
            m.square(base(m.picture(u)))
            self.write("n.glb", m.glb())
            shots.append(self.shot('load("n.glb")'))
        self.four(shots[0])
        for s in shots[1:]:
            self.assertEqual(s, shots[0])
        self.four(self.shot('load("m.glb")', fast=True))

    def test_factor(self):
        m = Model()
        mat = base(m.picture(QUAD))
        mat["pbrMetallicRoughness"]["baseColorFactor"] = [1, 0, 1, 1]
        self.write("m.glb", m.square(mat).glb())
        for fast in (False, True):
            self.four(self.shot('load("m.glb")', fast), (RED, (0, 0, 0), BLUE, (240, 0, 240)))

    def test_wrap(self):
        far = tuple((u * 2 - 0.5, v * 2 - 0.5) for u, v in UV)  # -0.5..1.5
        want = {10497: (WHITE, BLUE, GREEN, RED), 33071: (RED, GREEN, BLUE, WHITE), 33648: (RED, GREEN, BLUE, WHITE)}
        for way, c in want.items():
            m = Model()
            m.square(base(m.picture(QUAD, wrapS=way, wrapT=way)), uvs=(far,))
            self.write("m.glb", m.glb())
            rows = self.shot('load("m.glb")')
            for (x, y), w in zip(((12, 12), (52, 12), (12, 52), (52, 52)), c):
                self.like(rows[y][x], w)
            doc, _ = self.glb('load("m.glb")')
            self.assertEqual([(s["wrapS"], s["wrapT"]) for s in doc.get("samplers", [])], [] if way == 10497 else [(way, way)])
        # Mirrored and held differ further out; one way each.
        wide = tuple((u * 3, v) for u, v in UV)
        for way, c in ((33071, (RED, GREEN, GREEN, GREEN, GREEN, GREEN)), (33648, (RED, GREEN, GREEN, RED, RED, GREEN)), (10497, (RED, GREEN) * 3)):
            m = Model()
            self.write("m.glb", m.square(base(m.picture(QUAD, wrapS=way, wrapT=33071)), uvs=(wide,)).glb())
            for fast in (False, True):
                rows = self.shot('load("m.glb")', fast)
                for i, w in enumerate(c):
                    self.like(rows[16][11 + i * 42 // 5], w)

    def test_transform_and_second_uvs(self):
        plain = self.moved({}, UV)
        self.four(plain)
        off, turn, by = (0.25, 0.125), 0.5, (0.5, 0.75)
        c, s = math.cos(turn), math.sin(turn)
        baked = tuple((c * by[0] * u + s * by[1] * v + off[0], -s * by[0] * u + c * by[1] * v + off[1]) for u, v in UV)
        a = self.moved({"KHR_texture_transform": {"offset": off, "rotation": turn, "scale": by}}, UV)
        b = self.moved({}, baked)
        far = sum(abs(p - q) for r, t in zip(a, b) for x, y in zip(r, t) for p, q in zip(x, y)) / (64 * 64 * 3)
        self.assertLess(far, 0.5)
        self.assertNotEqual(a, plain)
        # Another set of UVs, and one that the extension names.
        turned = tuple((1 - u, v) for u, v in UV)
        want = (GREEN, RED, WHITE, BLUE)
        self.four(self.moved({}, UV, turned, 1), want)
        self.four(self.moved({"KHR_texture_transform": {"texCoord": 1}}, UV, turned), want)

    def moved(self, ext, uv, other=None, coord=0):
        m = Model()
        t = {**m.picture(QUAD), "texCoord": coord}
        if ext:
            t["extensions"] = ext
        self.write("m.glb", m.square(base(t), uvs=(uv, other) if other else (uv,)).glb())
        return self.shot('load("m.glb")')

    def test_several_materials(self):
        m = Model()
        flip = png(8, 8, lambda x, y: corners(7 - x, y), kind=2)
        m.square(base(m.picture(QUAD), name="a"), -1.1).square(base(m.picture(flip), name="b"), 1.1)
        m.square({"name": "c", "pbrMetallicRoughness": {"baseColorFactor": [0, 0, 1, 1], "metallicFactor": 0}}, 3.3)
        self.write("m.glb", m.glb())
        for fast in (False, True):
            rows = self.shot('load("m.glb", parts=true)', fast, x=1.1, fov=60, size=(192, 64))
            at = lambda x, z: rows[round(32 - z * 32 / 3.464)][round(96 + (x - 1.1) * 32 / 3.464)]
            for x, z, c in ((-1.6, .5, RED), (-.6, .5, GREEN), (-1.6, -.5, BLUE), (.6, .5, GREEN), (1.6, .5, RED), (1.6, -.5, BLUE), (3.3, 0, BLUE)):
                self.like(at(x, z), c)
        self.four(self.shot('load("m.glb", part="part1") | move((-1.1,0,0))'), (GREEN, RED, WHITE, BLUE))
        # All in one part cannot have several looks: said, and no wrong picture.
        rows = self.shot('load("m.glb")', x=-1.1, say="parts=true")
        self.assertLess(max(abs(p - q) for p, q in zip(rows[16][16], rows[16][48])), 4)
        # Of one material it can.
        m = Model()
        self.write("m.glb", m.square(base(m.picture(QUAD)), -1.1).square(0, 1.1).glb())
        self.four(self.shot('load("m.glb")', x=-1.1))
        self.four(self.shot('load("m.glb")', x=1.1))
        doc, pics = self.glb('load("m.glb")')
        self.assertEqual(len(pics), 1)
        # A look of its own takes them away.
        rows = self.shot('load("m.glb") | mat("m", color=(1,0,0))', x=1.1)
        self.four(rows, (RED,) * 4)

    def test_what_cannot_be_read(self):
        jpeg = b"\xff\xd8\xff\xe0" + bytes(200)
        laced = png(8, 8, corners, kind=2, lace=1)
        bits = QUAD[:24] + b"\4\3" + QUAD[26:]
        self.write("up.png", QUAD)
        (self.dir / "in").mkdir()
        for bad in (jpeg, laced, bits, uri(jpeg, "image/jpeg"), "gone.png", "../up.png", "/up.png", "https://x.org/up.png", "data:", "data:,", "%", "%2e%2e/up.png", "%2fup.png", QUAD[:20], b""):
            m = Model()
            mat = base(m.picture(bad))
            mat["pbrMetallicRoughness"]["baseColorFactor"] = [1, 0, 0, 1]
            mat["emissiveFactor"], mat["emissiveTexture"] = [0, 0, 1], m.picture(QUAD)
            self.write("in/m.glb", m.square(mat).glb())
            with self.subTest(bad=bad[:40]):
                rows = self.shot('load("in/m.glb")', say="left out")
                self.like(rows[48][16], (240, 0, 240))
        # Numbers that point nowhere.
        for change in ({"byteOffset": 1 << 50}, {"byteOffset": -5}, {"byteLength": 1 << 60}, {"byteLength": 9}, {"buffer": 7}, {"byteOffset": 1e300}):
            m = Model()
            t = m.picture(QUAD)
            m.square(base(t))
            m.doc["bufferViews"][0].update(change)
            self.write("m.glb", m.glb())
            (self.dir / "s.pipe").write_text('load("m.glb")\nrender(size=(16,16), spp=1)\n')
            run = self.run_bob("render", "--out", "s.png", "s.pipe", ok=False)
            self.assertIn(run.returncode, (0, 1), change)
        for key, v in (("textures", {"source": 99}), ("textures", {"source": -1}), ("textures", {}), ("images", {}), ("images", {"bufferView": 99})):
            m = Model()
            m.square(base(m.picture(QUAD)))
            m.doc[key][0] = v
            self.write("m.glb", m.glb())
            with self.subTest(key=key, v=v):
                self.shot('load("m.glb")', say="left out")
        # No UVs, and maps that lie in several ways.
        m = Model()
        self.write("m.glb", m.square(base(m.picture(QUAD)), uvs=()).glb())
        self.shot('load("m.glb")', say="left out")
        m = Model()
        t = m.picture(QUAD)
        mat = base({**t, "extensions": {"KHR_texture_transform": {"offset": [0.5, 0]}}}, emissiveFactor=[1, 1, 1], emissiveTexture=t)
        self.write("m.glb", m.square(mat).glb())
        self.shot('load("m.glb")', say="left out")

    def test_maps_come_back_out(self):
        m = Model()
        orm = png(8, 8, lambda x, y: (9, 40 + x * 20, 255 * (y > 3)), kind=2)
        bump = png(8, 8, lambda x, y: (128 + x * 5, 128, 250), kind=2)
        glow = png(8, 8, lambda x, y: (0, 255 * (x > 3), 0), kind=2)
        mat = {"name": "all", "pbrMetallicRoughness": {"baseColorTexture": m.picture(QUAD), "metallicRoughnessTexture": m.picture(orm), "roughnessFactor": 0.5, "metallicFactor": 0.75},
               "normalTexture": {**m.picture(bump), "scale": 0.5}, "emissiveTexture": m.picture(glow), "emissiveFactor": [1, 1, 1]}
        self.write("m.glb", m.square(mat).glb())
        shots = [self.shot('load("m.glb")', f, bounces=3) for f in (False, True)]
        for s in shots:
            self.assertGreater(s[48][44][1], s[48][20][1] + 60)
        for turn in range(2):
            doc, pics = self.glb('load("m.glb")')
            got = doc["materials"][doc["meshes"][0]["primitives"][0]["material"]]
            pbr = got["pbrMetallicRoughness"]
            self.assertAlmostEqual(pbr["roughnessFactor"], 0.5, 5)
            self.assertAlmostEqual(pbr["metallicFactor"], 0.75, 5)
            self.assertAlmostEqual(got["normalTexture"]["scale"], 0.5, 5)
            pic = lambda t: pics[doc["textures"][t["index"]]["source"]]
            for t, want in ((pbr["baseColorTexture"], QUAD), (pbr["metallicRoughnessTexture"], orm), (got["normalTexture"], bump), (got["emissiveTexture"], glow)):
                self.assertEqual(pic(t), unpng(want))
            self.write("m.glb", (self.dir / "g.glb").read_bytes())
            again = self.shot('load("m.glb")', bounces=3)
            far = sum(abs(p - q) for r, t in zip(again, shots[0]) for x, y in zip(r, t) for p, q in zip(x, y)) / (64 * 64 * 3)
            self.assertLess(far, 1)

    def test_jpeg(self):
        self.write("plate.obj", PLATE)
        for name, (at, far, d) in JPEGS.items():
            d = base64.b64decode(d)
            m = Model()
            t = m.picture(uri(d, "image/jpeg"))
            maps = lambda m, t: {"pbrMetallicRoughness": {"baseColorTexture": t, "metallicRoughnessTexture": m.picture(d) if t["index"] == 0 else t},
                                 "normalTexture": {**t, "scale": 0.5}, "emissiveTexture": t, "emissiveFactor": [0.5, 0.5, 0.5]}
            self.write("m.glb", m.square(maps(m, t)).glb())
            self.write("t.jpg", d)
            _, pics = self.glb('load("m.glb")')
            _, (pic,) = self.glb('p = load("plate.obj") | mat("m", texture="t.jpg")')
            with self.subTest(name=name):
                w, h, n, rows = pic
                self.assertEqual((w, h, n), (17, 13, 3))
                self.assertLessEqual(max(abs(p - q) for y in range(h) for x in range(w) for p, q in zip(rows[y][x], at(x, y))), far)
                self.assertIn(pic, pics)
                # The same as a PNG gives the same picture.
                same = png(w, h, lambda x, y: rows[y][x], kind=2)
                self.write("t.png", same)
                n = Model()
                t = n.picture(same)
                n.add("textures", {"source": 0})
                self.write("n.glb", n.square(maps(n, {"index": 1})).glb())
                for fast in (False, True):
                    self.assertEqual(self.shot('load("m.glb")', fast, bounces=3), self.shot('load("n.glb")', fast, bounces=3))
                look = 'p = load("plate.obj") | mat("m", texture="t.%s", rough_tex="t.%s", bump_tex="t.%s", bump=1)\n'
                self.assertEqual(*[self.shot(look % (e, e, e), bounces=3) for e in ("jpg", "png")])

    def test_damaged_jpeg(self):
        self.write("plate.obj", PLATE)
        for name in ("plain", "steps"):
            d = base64.b64decode(JPEGS[name][2])
            at = d.index(b"\xff\xc0" if name == "plain" else b"\xff\xc2")
            put = lambda i, *v: d[:i] + bytes(v) + d[i + len(v):]
            # 12 bits, no height, no width, 4 colours, three wide, far too large, other ways to pack it; no end, half of it, no tables.
            heads = [put(at + 4, 12), put(at + 5, 0, 0), put(at + 7, 0, 0), put(at + 9, 4), put(at + 11, 0x31), put(at + 5, *b"\xff" * 4), put(at + 1, 0xC3), put(at + 1, 0xC9)]
            for bad in heads + [d[:-2], d[:len(d) // 2], d[:2] + d[at:], d.replace(b"\xff\xc4", b"\xff\xe5"), d[:3]]:
                self.write("t.jpg", bad)
                (self.dir / "s.pipe").write_text('p = load("plate.obj") | mat("m", texture="t.jpg")')
                run = self.run_bob("eval", "--out", "s.glb", "s.pipe", ok=False)
                self.assertEqual(run.returncode, 1)
                self.assertIn("can't read the picture t.jpg: not a whole", run.stdout + run.stderr)
            for bad in heads:
                m = Model()
                self.write("m.glb", m.square(base(m.picture(bad))).glb())
                self.shot('load("m.glb")', say="left out")
            for i in range(2, len(d), 5):
                self.write("t.jpg", put(i, d[i] ^ 1 << i % 8))
                self.assertIn(self.run_bob("eval", "--out", "s.glb", "s.pipe", ok=False).returncode, (0, 1), i)

    def test_rough_and_metal(self):
        # Of a map over the whole square and of the factors alone the same picture comes.
        for g, b, rough, metal in ((255, 255, 0.3, 1), (128, 0, 1, 1), (51, 255, 1, 0.5)):
            m = Model()
            pbr = {"metallicRoughnessTexture": m.picture(png(4, 4, lambda x, y: (200, g, b), kind=2)), "roughnessFactor": rough, "metallicFactor": metal, "baseColorFactor": [1, 0.5, 0.2, 1]}
            self.write("m.glb", m.square({"pbrMetallicRoughness": pbr}).glb())
            n = Model()
            pbr = {"roughnessFactor": rough * g / 255, "metallicFactor": metal * b / 255, "baseColorFactor": [1, 0.5, 0.2, 1]}
            self.write("n.glb", n.square({"pbrMetallicRoughness": pbr}).glb())
            for fast in (False, True):
                a, b2 = [self.shot(f'load("{x}.glb")', fast) for x in "mn"]
                self.assertLess(max(abs(p - q) for p, q in zip(a[32][32], b2[32][32])), 4)

    # Holes.

    def alpha(self, mode, a=128, **more):
        """A square whose picture is opaque on the left and has alpha `a` on the right."""
        m = Model()
        t = m.picture(png(8, 8, lambda x, y: (*RED, 255 if x < 4 else a)))
        return m.square(base(t, **({"alphaMode": mode} if mode else {}), **more)).glb()

    def test_alpha_modes(self):
        behind = '\nb = box(4,0.1,4,at=(0,1,0)) | mat("b", color=(0,0,1))\n'
        self.write("m.glb", self.alpha(None, 0))
        for fast in (False, True):
            self.four(self.shot('load("m.glb")' + behind, fast), (RED,) * 4)
        doc, pics = self.glb('load("m.glb")')
        self.assertNotIn("alphaMode", doc["materials"][0])
        self.assertEqual(pics[0][2], 3)
        for a, cutoff, hole in ((100, None, True), (150, None, False), (150, 0.7, True), (30, 0.1, False)):
            self.write("m.glb", self.alpha("MASK", a, **({"alphaCutoff": cutoff} if cutoff else {})))
            for fast in (False, True):
                right = BLUE if hole else RED
                self.four(self.shot('load("m.glb")' + behind, fast), (RED, right, RED, right))
            doc, pics = self.glb('load("m.glb")')
            mat = doc["materials"][0]
            self.assertEqual(mat["alphaMode"], "MASK")
            self.assertAlmostEqual(mat["alphaCutoff"], cutoff or 0.5, 5)
            self.assertEqual({p[3] for p in pics[0][3][0]}, {255, a})
        self.write("m.glb", self.alpha("BLEND"))
        for fast in (False, True):
            rows = self.shot('load("m.glb")' + behind, fast)
            self.like(rows[16][16], RED)
            r, g, b = rows[16][48]
            self.assertTrue(min(r, b) > 60 and g < min(r, b), rows[16][48])
        doc, _ = self.glb('load("m.glb")')
        self.assertEqual(doc["materials"][0]["alphaMode"], "BLEND")

    HOLED = 'p = box(2,0.02,2) | unwrap() | mat("m", texture="%s", roughness=1)\n'

    def test_texture_with_holes(self):
        ring = lambda x, y: (*GREEN, 255 if 3 < math.hypot(x - 7.5, y - 7.5) < 7 else 0)
        pal = lambda x, y: ((0,), (1,))[ring(x, y)[3] > 0]
        self.write("ring.png", png(16, 16, ring))
        self.write("ring16.png", png(16, 16, ring, depth=16))
        self.write("pal.png", png(16, 16, pal, kind=3, pal=(0, 0, 0, *GREEN), clear=(0,)))
        plate = 'p = load("plate.obj") | mat("m", texture="%s", roughness=1)\n'
        self.write("plate.obj", PLATE)
        behind = 'b = box(9,0.1,9,at=(0,2,0)) | mat("b", color=(0,0,1))\n'
        for fast in (False, True):
            shots = [self.shot(plate % f + behind, fast) for f in ("ring.png", "ring16.png", "pal.png")]
            for s in shots:
                self.like(s[32][32], BLUE)
                self.like(s[4][4], BLUE)
                self.like(s[32][11], GREEN)
                self.like(s[11][32], GREEN)
            self.assertEqual(shots[0], shots[1])
        doc, pics = self.glb(plate % "ring.png")
        mat = doc["materials"][0]
        self.assertEqual((mat["alphaMode"], mat["alphaCutoff"], mat["doubleSided"], pics[0][2]), ("MASK", 0.5, True, 4))
        self.assertEqual([[p[3] for p in r] for r in pics[0][3]], [[ring(x, y)[3] for x in range(16)] for y in range(16)])

    def test_shadow_has_the_holes(self):
        self.write("half.png", png(8, 8, lambda x, y: (*GREEN, 255 * (x < 4))))
        (self.dir / "roof.obj").write_text("v -1 -1 1\nv 1 -1 1\nv 1 1 1\nv -1 1 1\nvt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nf 1/1 2/2 3/3 4/4\n")
        for fast in (False, True):
            (self.dir / "s.pipe").write_text('roof = load("roof.obj") | mat("m", texture="half.png")\nfloor = box(6,6,0.1,at=(0,0,-0.05)) | mat("f", color=(0.8,0.8,0.8))\n'
                                            "sun((0,0,-1), strength=3)\nworld(color=(1,1,1), strength=0.05)\ncamera((0,-6,0.9),(0,0,0),fov=30)\n"
                                            "render(size=(96,48), spp=32, ground=false, denoise=false, tonemap=none)\n")
            self.run_bob("render", *(["--fast"] if fast else []), "--out", "s.png", "s.pipe")
            rows = unpng((self.dir / "s.png").read_bytes())[3]
            self.assertGreater(sum(rows[24][55]), sum(rows[24][41]) * 2)

    def test_films_keep_the_holes(self):
        """What stands still is kept from picture to picture of a film; one that starts later has nothing from before."""
        self.write("holes.png", png(16, 16, lambda x, y: (200, 120, 40, 255 * ((x // 4 + y // 4) % 2))))
        self.write("full.png", png(16, 16, lambda x, y: (40, 120, 200, 255)))
        self.write("m.glb", self.alpha("MASK"))
        scene = """S = 0
f = round(t * 24) + S
render(size=(96,64), spp=4, bounces=2, fps=24, frames=6, exposure=-1, studio=false, tonemap="filmic")
camera((0,-7,2), (0,0,0.5), fov=40)
floor = box(8,8,0.1) | move(0,0,-1.1)
model = load("m.glb")
sheet = box(1,0.02,1) | mat("s", texture="holes.png") | move(-1.5,0,0)
turns = box(1,0.02,1) | mat("u", texture="holes.png" if f < 3 or f > 4 else "full.png") | move(-1.5,-0.5,1.2)
ball = sphere(0.3) | mat("b", color=(0.8,0.1,0.1)) | move(1.5 - 0.2*f,-1.5,0)
"""
        def film(first, *more):
            r = subprocess.run([str(BOB), "eval", "-q", "--set", f"S={first}", *more, "--render", "f.y4m", "-"], input=scene, text=True, capture_output=True, timeout=60, cwd=self.dir)
            self.assertEqual(r.returncode, 0, r.stderr)
            return (self.dir / "f.y4m").read_bytes().split(b"FRAME\n")[1:]
        for more in ((), ("--fast",)):
            whole = film(0, *more)
            self.assertEqual(len(whole), 6)
            for k in (3, 5):
                self.assertNotEqual(whole[k - 1], whole[k])
                self.assertEqual(whole[k], film(k, *more)[0], (k, more))

    def test_opaque_pictures_as_before(self):
        self.write("a.png", QUAD)
        self.write("b.png", png(8, 8, lambda x, y: (*corners(x, y), 255)))
        for fast in (False, True):
            a, b = [self.shot(self.HOLED % f, fast) for f in ("a.png", "b.png")]
            self.assertEqual(a, b)
        got = []
        for f in ("a.png", "b.png"):
            self.glb(self.HOLED % f)
            got.append((self.dir / "g.glb").read_bytes())
        self.assertEqual(*got)


if __name__ == "__main__":
    unittest.main()
