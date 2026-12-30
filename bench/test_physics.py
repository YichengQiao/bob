"""drop(): parts fall, slide, roll, bounce and come to rest as the laws of motion say.

Films are read back from the GLB that they give. Run with BOB=bazel-bin/bob python3 bench/test_physics.py.
FUZZ=0:3000 tries that many random scenes (else 0:40) for crashes, hangs and numbers that are none.
"""
import json
import math
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
BOB = os.path.abspath(os.environ.get("BOB", ROOT / "bazel-bin/bob"))
G = 9.81
FILM = "render(frames=121, fps=60)\n"


def bob(script, *args, timeout=60):
    return subprocess.run([BOB, "eval", "--json", *args, "-"], input=script, capture_output=True, text=True, timeout=timeout)


def glb(script, *args):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "f.glb"
        r = bob(script, "--scene", "--out", str(f), *args)
        if r.returncode:
            raise AssertionError(r.stdout + r.stderr)
        return f.read_bytes(), json.loads(r.stdout)


def turned(q, p):
    x, y, z, w = q
    u = [y * p[2] - z * p[1] + w * p[0], z * p[0] - x * p[2] + w * p[1], x * p[1] - y * p[0] + w * p[2]]
    return [p[0] + 2 * (y * u[2] - z * u[1]), p[1] + 2 * (z * u[0] - x * u[2]), p[2] + 2 * (x * u[1] - y * u[0])]


def film(script, *args):
    """For each part that moves: the places (Z up) of the middle of its box and its turns, one a frame."""
    data, out = glb(script, *args)
    n = struct.unpack("<I", data[12:16])[0]
    j, b = json.loads(data[20 : 20 + n]), data[28 + n :]

    def read(i):
        a = j["accessors"][i]
        v = j["bufferViews"][a["bufferView"]]
        k = {"SCALAR": 1, "VEC3": 3, "VEC4": 4}[a["type"]]
        x = struct.unpack_from("<%d%s" % (a["count"] * k, {5126: "f", 5122: "h"}[a["componentType"]]), b, v.get("byteOffset", 0) + a.get("byteOffset", 0))
        x = [y / 32767 for y in x] if a["componentType"] == 5122 else x
        return [x[i : i + k] for i in range(0, len(x), k)]

    moves = {}
    for c in j["animations"][0]["channels"]:
        s = j["animations"][0]["samplers"][c["sampler"]]
        times, values = [t[0] for t in read(s["input"])], read(s["output"])
        every, k = [], 0
        for f in range(121):
            t = min(f / 60, times[-1])
            while k + 2 < len(times) and times[k + 1] < t:
                k += 1
            x = (t - times[k]) / (times[k + 1] - times[k]) if len(times) > 1 else 0
            every.append([p + (q - p) * x for p, q in zip(values[k], values[min(k + 1, len(values) - 1)])])
        moves.setdefault(j["nodes"][c["target"]["node"]]["name"], {})[c["target"]["path"]] = every
    paths = {}
    for name, m in moves.items():
        box = out["parts"][name]
        lo, hi = box["bbox_min"], box["bbox_max"]
        o = [(lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2, -(lo[1] + hi[1]) / 2]
        node = next(n for n in j["nodes"] if n.get("name") == name)
        ways = m.get("translation", [node.get("translation", (0, 0, 0))] * 121)
        # All start as they are modelled; the node is where the part turns about.
        o = [a - b for a, b in zip(o, ways[0])]
        turns = m.get("rotation", [(0, 0, 0, 1)] * 121)
        turns = [[x / math.hypot(*q) for x in q] for q in turns]
        at = [[a + b for a, b in zip(turned(q, o), p)] for q, p in zip(turns, ways)]
        paths[name] = [(x, -z, y) for x, y, z in at], [(x, -z, y, w) for x, y, z, w in turns]
    return paths, out


class Physics(unittest.TestCase):
    def test_free_fall_and_bounce(self):
        paths, _ = film(FILM + "ball = sphere(0.1, at=(0,0,2))\ndrop(ball, bounce=0.5)\n")
        z = [p[2] for p in paths["ball"][0]]
        for f in (6, 15, 30):
            self.assertAlmostEqual(z[f], 2 - G * (f / 60) ** 2 / 2, delta=0.008)
        low = z.index(min(z[:60]))
        self.assertAlmostEqual(low / 60, math.sqrt(2 * 1.9 / G), delta=0.02)
        # It turns back up to a sixth of a step early: at 6.1 m/s that is 17 mm, of which a half counts here.
        self.assertAlmostEqual(max(z[low:]) - 0.1, 1.9 * 0.25, delta=0.013)

    def test_a_perfect_bounce_neither_gains_nor_loses(self):
        for high in (1.0, 1.7):
            paths, _ = film(FILM + f"ball = sphere(0.1, at=(0,0,{high}))\ndrop(ball, bounce=1)\n")
            z = [p[2] for p in paths["ball"][0]]
            self.assertAlmostEqual(max(z[z.index(min(z[:50])):]), high, delta=0.005)

    def test_slides_as_far_as_friction_lets_it(self):
        for mu in (0.2, 0.5):
            paths, _ = film(FILM + f"b = box(0.2,0.2,0.2,z0=0)\ndrop(b, speed=(2,0,0), friction={mu})\n")
            self.assertAlmostEqual(paths["b"][0][-1][0], 4 / (2 * mu * G), delta=0.02 / mu * 0.5)

    def test_slope(self):
        for deg in (24, 26, 29, 32):
            paths, _ = film(FILM + f"r = box(8,2,0.2) | rot(0,{deg},0)\nb = box(0.2,0.2,0.2,at=(0,0,0.2)) | rot(0,{deg},0)\ndrop(b, friction=0.5, floor=-9)\n")
            p = paths["b"][0] if "b" in paths else [(0, 0, 0)]
            a = max(0, math.sin(math.radians(deg)) - 0.5 * math.cos(math.radians(deg))) * G
            self.assertAlmostEqual(math.dist(p[0], p[-1]), a * 2, delta=0.002 if a == 0 else 0.15)

    def test_rolls(self):
        paths, _ = film(FILM + "r = box(20,2,0.2) | rot(0,20,0)\nb = sphere(0.1) | move(0,0,0.2) | rot(0,20,0)\ndrop(b, friction=0.3, floor=-9)\n")
        way = math.dist(paths["b"][0][0], paths["b"][0][-1])
        full = 5 / 7 * G * math.sin(math.radians(20)) * 2
        self.assertLess(way, full * 1.005)
        self.assertGreater(way, full * 0.9)

    def test_a_floor_of_many_triangles_is_as_smooth_as_one(self):
        net = "g = sheet([[((i-20)*0.1+0.013*j,(j-10)*0.1,0) for i in range(41)] for j in range(21)]) | move(0,0,-0.01)\n"
        # A ball rolls less far on it: the edges ahead hold it a little.
        for part in ("box(0.1,0.1,0.1, at=(-1,0.03,0.05))", "cyl(0.1,0.02, at=(-1,0.03,0.01))"):
            script = f"b = {part}\ndrop(b, speed=(2,0.1,0), friction=0.2)\n"
            one, many = (json.loads(bob(x + script).stdout)["parts"]["b"]["bbox_min"] for x in ("", net))
            self.assertLess(math.dist(one, many), 0.12, part)

    def test_a_hit_keeps_the_momentum(self):
        paths, _ = film(FILM + "a = sphere(0.1, at=(-1,0,1))\nb = sphere(0.1, at=(0,0.05,1))\ndrop(a, speed=(2,0,0), bounce=1, mass=4, gravity=0, floor=-1000)\ndrop(b, bounce=1, mass=3, gravity=0)\n")
        m = {"a": 4, "b": 3}
        v = {k: [(paths[k][0][-1][i] - paths[k][0][-31][i]) * 2 for i in range(3)] for k in m}
        self.assertAlmostEqual(sum(m[k] * v[k][0] for k in m), m["a"] * 2, delta=0.02)
        self.assertAlmostEqual(sum(m[k] * v[k][1] for k in m), 0, delta=0.02)
        energy = sum(m[k] * sum(x * x for x in v[k]) for k in m) / 2
        self.assertLess(energy, m["a"] * 2 * 1.005)
        self.assertGreater(energy, m["a"] * 2 * 0.95)

    def test_a_free_spin_keeps_its_angular_momentum(self):
        s = (0.1, 0.2, 0.3)
        paths, _ = film("render(frames=121, fps=60)\nb = box(0.1,0.2,0.3)\ndrop(b, spin=(300,40,60), gravity=0, floor=-1000)\n")
        turns = paths["b"][1]
        inertia = [(sum(x * x for x in s) - x * x) / 12 for x in s]
        first = None
        for f in range(0, 119, 2):
            p, q = turns[f], turns[f + 2]
            if sum(a * b for a, b in zip(p, q)) < 0:
                q = [-x for x in q]
            # The turn from p to q, then what it spins as in between.
            inv = [-p[0], -p[1], -p[2], p[3]]
            x1, y1, z1, w1 = q
            x2, y2, z2, w2 = inv
            d = (w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2, w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2, w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2)
            k = 2 * math.asin(min(1, math.hypot(*d))) / max(math.hypot(*d), 1e-12) * 30
            w = [x * k for x in d]
            r = turns[f + 1]
            back = [-r[0], -r[1], -r[2], r[3]]
            inner = turned(back, w)
            spins = turned(r, [i * x for i, x in zip(inertia, inner)])
            energy = sum(i * x * x for i, x in zip(inertia, inner))
            if first is None:
                first = spins, energy
            self.assertLess(math.dist(spins, first[0]), 0.03 * math.hypot(*first[0]))
            self.assertAlmostEqual(energy, first[1], delta=0.04 * first[1])

    def test_a_stack_stands(self):
        for units, k in (("m", 1), ("mm", 1000)):
            script = f"units({units})\n_b = box({0.1 * k},{0.1 * k},{0.1 * k})\ninst(_b, name=\"b\", at=[(0,0,({0.05}+0.1*i)*{k}) for i in range(10)])\ndrop(\"b\")\n"
            r = bob(script)
            parts = json.loads(r.stdout)["parts"]
            for i in range(10):
                p = parts[f"b_{i}"]
                want = [-0.05, -0.05, 0.1 * i]
                for a, b in zip(p["bbox_min"], want):
                    self.assertAlmostEqual(a / k, b, delta=0.004)

    def test_comes_to_lie_in_a_bowl(self):
        r = bob("""bowl = revolve([(0,0),(0.09,0),(0.2,0.09),(0.24,0.16),(0.23,0.165),(0.185,0.1),(0.08,0.015),(0,0.015)])
_a = sphere(0.04)
inst(_a, name="apple", at=[(0.09*(i%3-1), 0.09*(i//3%3-1), 0.3+0.1*(i//9)) for i in range(20)])
drop("apple", friction=0.6)
""")
        out = json.loads(r.stdout)
        self.assertIn("at rest", out["log"][0])
        at = [[(a + b) / 2 for a, b in zip(p["bbox_min"], p["bbox_max"])] for n, p in out["parts"].items() if n != "bowl"]
        self.assertEqual(len(at), 20)
        self.assertGreaterEqual(sum(math.hypot(x, y) < 0.24 and z > 0.05 for x, y, z in at), 18)
        for i, a in enumerate(at):
            for b in at[:i]:
                self.assertGreater(math.dist(a, b), 0.079)

    def test_thin_and_fast(self):
        out = json.loads(bob("""table = box(1,1,0.002,z0=0.5)
a = box(0.1,0.1,0.1,at=(0.3,0,2))
b = sphere(0.02,at=(-0.3,0,2))
c = cyl(0.05,0.004,at=(0,0.3,0.6))
drop([a,b,c], speed=(0,0,-15), bounce=0)
""").stdout)
        for n in "abc":
            self.assertGreater(out["parts"][n]["bbox_min"][2], 0.5)

    def test_same_bytes(self):
        script = "render(frames=20, fps=20, size=(80,60))\n_b = box(0.1,0.12,0.14)\ninst(_b, name=\"b\", at=[(0.05*rand(i),0.05*rand(i,1),0.2+0.2*i) for i in range(12)])\ndrop(\"b\", spin=(100,20,0))\n"
        one = glb(script)[0]
        self.assertEqual(one, glb(script)[0])
        self.assertEqual(one, glb(script.replace("60))", "60), threads=1)"))[0])
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.pipe").write_text("ball = sphere(1, at=(0,0,3))\ndrop(ball)\n")
            (Path(d) / "b.pipe").write_text(script)
            subprocess.run([BOB, "eval", "-q", "--scene", "--out-dir", d, d + "/a.pipe", d + "/b.pipe"], check=True, capture_output=True)
            self.assertEqual(one, (Path(d) / "b.glb").read_bytes())

    def test_wrong_input_is_told(self):
        for line, want in (("drop()", "drop"), ('drop("nobody")', "nobody"), ("drop(b, bounce=2)", "bounce"), ("drop(b, density=0)", "density"),
                           ("drop(b, friction=-1)", "friction"), ("drop(b, mass=-1)", "mass"), ("drop(b, sped=(1,0,0))", "sped"),
                           ("drop(3)", "drop")):
            r = bob("b = box(1,1,1)\n" + line + "\n")
            out = json.loads(r.stdout)
            self.assertEqual((r.returncode, out["ok"]), (1, False), line)
            self.assertIn(want, out["error"], line)

    def test_piles_gain_no_energy_and_come_to_rest(self):
        kinds = ("box({a},{b},{c})", "cyl(0.005,{c},axis=x)", "cyl({a},0.006)", "box({c},{b},0.01)", "cone({a},0,{c})", "torus({a},0.012)", "sphere({b})")
        for kind in kinds + (None,):
            r = random.Random(str(kind))
            s = lambda k: round(k * r.uniform(0.5, 1), 4)
            shapes = [(kind or r.choice(kinds)).format(a=s(0.1), b=s(0.15), c=s(0.3)) for _ in range(12)]
            lines = [f"p{i} = {x} | rot({s(360)},{s(360)},{s(360)}) | move({s(0.2)},{s(0.2)},{0.3 + 0.2 * i:.2f})" for i, x in enumerate(shapes)]
            script = "\n".join(lines) + "\ndrop([" + ",".join(f"p{i}" for i in range(12)) + "], bounce=0.4)\n"
            paths, out = film(FILM + script)
            energy = [0] * 120
            for name, (at, _) in paths.items():
                for f in range(120):
                    v = [(b - a) * 60 for a, b in zip(at[f], at[f + 1])]
                    energy[f] += out["parts"][name]["volume"] * (G * (at[f][2] + at[f + 1][2]) / 2 + sum(x * x for x in v) / 2)
                # A thin rod that slaps down dips for a moment.
                self.assertGreater(min(p[2] for p in at), -0.01, (kind, name))
            self.assertLess(max(energy), energy[0] * 1.01, kind)
            out = json.loads(bob(script).stdout)
            if "sphere" not in (kind or "sphere"):
                # Balls roll for long.
                self.assertIn("at rest", out["log"][0], kind)
                self.assertGreater(min(p["bbox_min"][2] for p in out["parts"].values()), -0.004, kind)

    def test_falls_when_what_carries_it_goes(self):
        out = json.loads(bob("""top = box(0.2,0.1,0.1,at=(0,0,0.15))
low = box(0.2,0.1,0.1,at=(0,0,0.05))
ball = sphere(0.05,at=(0,-9,0.6))
drop([top,low], friction=0.1)
drop(ball, speed=(0,12,2.8), density=9000)
""").stdout)
        self.assertLess(out["parts"]["top"]["bbox_max"][2], 0.101)

    def test_random_scenes(self):
        a, b = map(int, os.environ.get("FUZZ", "0:40").split(":"))
        for seed in range(a, b):
            script = scene(seed)
            start = time.time()
            r = bob(script)
            took = time.time() - start
            why = f"seed {seed}, {took:.1f} s\n{script}\n{r.stdout[-300:]}{r.stderr[-300:]}"
            self.assertIn(r.returncode, (0, 1), why)
            out = json.loads(r.stdout)
            self.assertNotRegex(r.stdout, "nan|inf[^o]|null", why)
            if out["ok"]:
                for p in out["parts"].values():
                    self.assertTrue(all(abs(x) < 1e13 for x in p["bbox_min"] + p["bbox_max"]), why)
            self.assertLess(took, 40, why)
            if os.environ.get("FUZZ"):
                print(seed, round(took, 2), out.get("log", out.get("error")), flush=True)


def scene(seed):
    """A random scene: wild sizes, speeds and shapes, some of them flat, open, thin or in each other."""
    r = random.Random(seed)
    size = 10 ** r.uniform(-3, 2) if r.random() < 0.5 else 0.1
    s = lambda k=1.0: round(size * k * r.uniform(0.2, 1), 6)
    lines, falls = [f"units({r.choice(['mm', 'cm', 'm'])})"] if r.random() < 0.3 else [], []
    for i in range(r.choice((1, 2, 3, 5, 8, 20))):
        shape = r.choice((
            lambda: f"box({s()},{s()},{s()})", lambda: f"box({s()},{s()},{s(0.02)})", lambda: f"box({s(0.01)},{s(0.01)},{s()})",
            lambda: f"sphere({s()})", lambda: f"cyl({s()},{s()},axis={r.choice('xyz')})", lambda: f"cyl({s()},{s(0.05)})", lambda: f"cone({s()},{s()},0)",
            lambda: f"torus({s()},{s(0.2)})", lambda: f"icosphere({s()},2) | deform(noise,amount={s(0.3)},scale={round(3 / size, 6)})",
            lambda: f"box({s()},{s()},{s()}) | shell({s(0.05)})", lambda: f"plane({s()},{s()})", lambda: f"cone({s()},0,{s()},segs=3)",
            lambda: f"extrude2d([(0,0),({s()},0),(0,{s()})],{size * 1e-4:.12f})", lambda: f"tube([(0,0,0),({s()},0,0),({s()},{s()},0)],r={s(0.1)})",
            lambda: f"box({s()},{s()},{s()}) | scale({r.choice((1, -1, 0.001, 30))},1,1)"))()
        w = 1 if r.random() < 0.3 else 4
        lines.append(f"p{i} = {shape} | rot({r.randrange(360)},{r.randrange(360)},0) | move({s(w)},{s(w)},{s(w)})")
        if r.random() < 0.8:
            falls.append(f"p{i}")
    for f in ([falls] if r.random() < 0.6 else [[x] for x in falls]):
        if f:
            v = lambda k: "(%g,%g,%g)" % tuple(r.uniform(-1, 1) * k for _ in range(3))
            more = [o for o, p in ((f"speed={v(10 ** r.uniform(-2, 4))}", 0.4), (f"spin={v(10 ** r.uniform(1, 6))}", 0.4), (f"bounce={r.random():.3g}", 0.4), (f"friction={10 ** r.uniform(-3, 3):.3g}", 0.4),
                                   (f"density={10 ** r.uniform(-3, 5):.3g}", 0.3), (f"mass={10 ** r.uniform(-6, 6):.3g}", 0.2), (f"gravity={r.choice((0, 1e-3, 1.6, 9.81, 300))}", 0.2),
                                   (f"floor={r.choice((0, -1, 5))}", 0.2)) if r.random() < p]
            lines.append(f"drop([{','.join(f)}]" + "".join(", " + o for o in more) + ")")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "scene":
        print(scene(int(sys.argv[2])))
    else:
        unittest.main()
