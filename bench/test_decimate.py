"""decimate: how many faces are left, how far the shape moves, and what stays exact."""
import json
import os
from collections import Counter
from pathlib import Path
import subprocess
import unittest
from tempfile import TemporaryDirectory

BOB = os.environ.get("BOB", Path(__file__).resolve().parents[1] / "bazel-bin" / "bob")
PLATE = "box(2,2,0.2) | cut(cyl(0.3,1,segs=64), at=[(-.5,-.5,0),(.5,-.5,0),(-.5,.5,0),(.5,.5,0)])"


class Decimate(unittest.TestCase):
    def run_bob(self, source, *flags):
        r = subprocess.run([BOB, "eval", "--full", "--json", *flags, "-"], input=source,
                           capture_output=True, text=True, timeout=60)
        return r, json.loads(r.stdout)

    def part(self, expression, *flags, closed=True):
        r, d = self.run_bob(f"p = {expression}\n", *flags)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        p = d["parts"]["p"]
        self.assertEqual(p["non_manifold_edges"], 0)
        if closed:
            self.assertTrue(p["watertight"])
            self.assertEqual(p["boundary_edges"], 0)
        return p

    def triangles(self, expression, tmp):
        path = Path(tmp) / "t.obj"
        self.part(expression, "--out", path, closed=False)
        faces = [l.split()[1:] for l in path.read_text().splitlines() if l.startswith("f ")]
        return sum(len(f) - 2 for f in faces)

    def test_shapes_and_ratios(self):
        # Shape, then the largest volume change and bounding box change (of its size) at
        # half, a fifth and a twentieth of the triangles.
        shapes = {
            "sphere(1,segs=64)": ((0.003, 0.003), (0.007, 0.005), (0.03, 0.015)),
            "box(1) | remesh(0.05)": ((1e-5, 1e-5), (1e-5, 1e-5), (0.01, 0.01)),
            "torus(1,0.35,segs=64,rings=32)": ((0.003, 0.003), (0.008, 0.005), (0.05, 0.02)),
            'text3d("BOB") | remesh(0.03)': ((0.03, 0.01), (0.06, 0.015), (0.3, 0.04)),
            PLATE + " | remesh(0.05)": ((0.01, 0.005), (0.01, 0.005), (0.02, 0.01)),
        }
        with TemporaryDirectory() as tmp:
            for shape, bounds in shapes.items():
                before = self.part(shape)
                n = self.triangles(shape, tmp)
                size = max(b - a for a, b in zip(before["bbox_min"], before["bbox_max"]))
                for ratio, (volume, box) in zip((0.5, 0.2, 0.05), bounds):
                    with self.subTest(shape=shape, ratio=ratio):
                        p = self.part(f"{shape} | decimate({ratio})")
                        self.assertLessEqual(p["faces"], round(n * ratio))
                        self.assertGreaterEqual(p["faces"], round(n * ratio) - 2)
                        self.assertEqual((p["components"], p["genus"]),
                                         (before["components"], before["genus"]))
                        self.assertLess(abs(p["volume"] / before["volume"] - 1), volume)
                        for k in ("bbox_min", "bbox_max"):
                            for a, b in zip(p[k], before[k]):
                                self.assertLess(abs(a - b) / size, box)

    def test_flat_faces_and_sharp_edges_stay_exact(self):
        # A cube of 6 x 8 x 8 squares goes back to its 12 triangles.
        n = 8
        ids, faces = {}, []
        for k in range(3):
            for side in (0, n):
                for i in range(n):
                    for j in range(n):
                        f = []
                        for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
                            q = [0, 0, 0]
                            q[k], q[(k + 1) % 3], q[(k + 2) % 3] = side, i + a, j + b
                            f.append(ids.setdefault(tuple(q), len(ids) + 1))
                        faces.append(f if side else f[::-1])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cube.obj"
            path.write_text("".join("v %g %g %g\n" % tuple(x / n for x in q) for q in ids) +
                            "".join("f %d %d %d %d\n" % tuple(f) for f in faces))
            for m in (300, 100, 12):
                p = self.part(f'load("{path.as_posix()}") | decimate(faces={m})')
                self.assertEqual((p["faces"], p["components"], p["genus"]), (m, 1, 0))
                self.assertAlmostEqual(p["volume"], 1, delta=1e-6)
            self.assertEqual(p["verts"], 8)

    def test_arguments(self):
        s = "sphere(1,segs=32)"
        half = self.part(f"{s} | decimate(0.5)")
        for same in ("decimate()", "decimate(ratio=0.5)", "lod(0.5)", f"decimate(faces={half['faces']})",
                     f"decimate(target_faces={half['faces']})"):
            self.assertEqual(self.part(f"{s} | {same}"), half, same)
        # The ratio is at least 0.05, and there are at least 4 faces.
        self.assertEqual(self.part(f"{s} | decimate(0.0001)"), self.part(f"{s} | decimate(0.05)"))
        self.assertEqual(self.part(f"{s} | decimate(faces=0)")["faces"], 4)
        # Nothing to do: the part stays as it is, quads too.
        self.assertEqual(self.part("box(1) | decimate(1)"), self.part("box(1)"))
        self.assertEqual(self.part("box(1) | decimate(faces=100)"), self.part("box(1)"))

    def test_no_number_keeps_the_shape(self):
        # Boxes and letters have no triangle to spare: they stay as they are.
        for shape in ("cube(1)", 'text3d("AGENT", size=1, depth=0.1)', 'text3d("AGENT", size=1, depth=0.01)', "cyl(1,1,segs=8)"):
            with self.subTest(shape=shape):
                r, d = self.run_bob(f"p = {shape} | decimate()\n")
                self.assertEqual(d["parts"]["p"], self.part(shape))
                self.assertIn("decimate stopped early", str(d["warnings"]))
        for shape in ("sphere(1)", "torus(1,0.35)", "gear(16)", PLATE):
            with self.subTest(shape=shape):
                r, d = self.run_bob(f"p = {shape} | decimate()\n")
                self.assertEqual(d["warnings"], [])
                self.assertAlmostEqual(d["parts"]["p"]["volume"] / self.part(shape)["volume"], 1, delta=0.01)

    def test_a_number_is_followed_but_the_loss_is_told(self):
        for shape, args, told in (("cube(1)", "0.5", True), ("cube(1)", "faces=6", True), ('text3d("AGENT", size=1, depth=0.01)', "0.5", True),
                                  ("sphere(1)", "0.05", True), ("sphere(1)", "0.2", False), ("box(1) | remesh(0.05)", "0.05", False)):
            with self.subTest(shape=shape, args=args):
                r, d = self.run_bob(f"p = {shape} | decimate({args})\n")
                self.assertEqual("line 1: decimate changed the shape" in str(d["warnings"]), told)

    def test_bad_arguments(self):
        for args, message in (("0", "ratio"), ("-1", "ratio"), ("1.5", "ratio"), ("faces=-3", "faces"),
                              ("0/0", ""), ("faces=1/0", ""), ('"a"', ""), ("half=1", "half")):
            with self.subTest(args=args):
                r, d = self.run_bob(f"p = sphere(1) | decimate({args})\n")
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(message, d["error"])

    def test_crossing_shells_block_a_collapse(self):
        shape = "join(box(2), box(2, at=(1,0.5,0.2)))"
        r, d = self.run_bob(f"p = {shape} | decimate(0.5)\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("simplify the parts before join", d["error"])
        self.assertEqual(self.part(shape + " | decimate(1)")["components"], 2)

    def test_touching_shells_are_not_crossing(self):
        shape = "join(box(2), box(2, at=(2,0.5,0.2)))"
        for turn in ("", " | rot(12,23,34)"):
            self.assertEqual(self.part(shape + turn + " | decimate(0.5)")["components"], 2)

    def test_tiny_shells_far_from_the_origin(self):
        # At this offset, rounding the transformed corners can exceed size * 1e-9.
        shape = "join(box(2), box(2, at=(%s,0.5,0.2))) | rot(11,19,7) | scale(0.001) | move(1e6,-1e6,1e6)"
        self.assertEqual(self.part((shape % "2") + " | decimate(0.5)")["components"], 2)
        r, d = self.run_bob("p = " + (shape % "1.999") + " | decimate(0.5)\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("faces already cross", d["error"])

    def test_unreachable_target(self):
        # Two shells of four faces at least.
        r, d = self.run_bob("p = join(sphere(1), sphere(1, at=(3,0,0))) | decimate(faces=4)\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(d["parts"]["p"]["faces"], 8)
        self.assertTrue(d["parts"]["p"]["watertight"])
        self.assertIn("decimate stopped early", r.stdout + r.stderr)

    def test_open_sheet(self):
        # A bumpy sheet whose outline is square: its border may not move.
        n = 20
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "sheet.obj"
            pts = [(x / n, y / n, 0.1 * (x * (n - x) * y * (n - y)) / n**4 * 16)
                   for y in range(n + 1) for x in range(n + 1)]
            quads = [(i, i + 1, i + n + 2, i + n + 1) for y in range(n) for i in range(y * (n + 1), y * (n + 1) + n)]
            path.write_text("".join("v %.9g %.9g %.9g\n" % p for p in pts) +
                            "".join("f " + " ".join(str(i + 1) for i in q) + "\n" for q in quads))
            out = Path(tmp) / "out.obj"
            p = self.part(f'load("{path.as_posix()}") | decimate(0.1)', "--no-strict", "--out", out, closed=False)
            self.assertEqual(p["faces"], 80)
            lines = [l.split() for l in out.read_text().splitlines()]
            vs = [tuple(map(float, l[1:4])) for l in lines if l[:1] == ["v"]]
            fs = [[int(x.split("/")[0]) - 1 for x in l[1:]] for l in lines if l[:1] == ["f"]]
            sides = Counter(frozenset((f[i], f[i - 1])) for f in fs for i in range(3))
            border = [s for s, k in sides.items() if k == 1]
            self.assertEqual(max(sides.values()), 2)
            for s in border:
                a, b = (vs[i] for i in s)
                self.assertTrue(any(abs(a[k] - e) < 1e-4 and abs(b[k] - e) < 1e-4
                                    for k in (0, 1) for e in (0, 1)), (a, b))
            self.assertAlmostEqual(sum(sum((vs[i][k] - vs[j][k])**2 for k in range(3))**0.5
                                       for i, j in map(tuple, border)), 4, delta=1e-4)

    def test_same_result_every_time(self):
        with TemporaryDirectory() as tmp:
            files = []
            for i in range(3):
                path = Path(tmp) / f"{i}.stl"
                self.part("gear(16) | remesh(0.4) | decimate(0.2)", "--out", path)
                files.append(path.read_bytes())
            self.assertEqual(files[0], files[1])
            self.assertEqual(files[0], files[2])

    def test_material_is_kept(self):
        with TemporaryDirectory() as tmp:
            found = []
            for op in ("", " | decimate(0.3)"):
                path = Path(tmp) / "m.glb"
                self.part(f'sphere(1) | mat("gold"){op}', "--out", path)
                data = path.read_bytes()
                self.assertGreaterEqual(len(data), 20, "Truncated GLB header")
                end = 20 + int.from_bytes(data[12:16], "little")
                self.assertLessEqual(end, len(data), "Truncated GLB JSON chunk")
                found.append(json.loads(data[20:end])["materials"])
            self.assertEqual(found[0], found[1])

    def test_bound_parts_keep_their_weights(self):
        # Two levels of detail of one body share its skeleton and its clip.
        from test_rig import BODY, Glb, gap, obj
        pose = "bind(pose(rig, arm_l=60*%s, chest=(0,20,40), thigh_r=50*%s))"
        src = (BODY + "render(frames=4, fps=8)\nhigh = _b | " + pose + "\nlow = _b | " + pose + " | decimate(0.2)\n")
        g = Glb(src % (("sin(2*pi*t)",) * 4))
        self.assertEqual((g.errors, g.out.stderr), ([], ""))
        self.assertEqual(["skin" in g.node(n) for n in ("high", "low")], [True, True])
        self.assertEqual((len(g.doc["skins"]), len(g.doc["animations"])), (1, 1))
        # Each frame has the faces of the first, moved as the viewer moves them.
        for k in (0, 1, 3):
            v, f = obj(src % (("sin(2*pi*%d/8)" % k,) * 4))
            self.assertLess(gap(g.skin("low", k / 8), v), 2e-6)
        # Bones that a part was not bound to stay without a share.
        g = Glb(BODY + 'low = _b | bind(pose(rig, arm_l=60), "head") | decimate(0.2)\n')
        self.assertLess(gap(g.skin("low"), obj(BODY + "low = _b | decimate(0.2)\n")[0]), 2e-6)

    @unittest.skipUnless(os.environ.get("SCULTA"), "set SCULTA for the strict check")
    def test_no_self_intersection(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.obj"
            for shape in ("terrain(4,4,1,res=64)", "box(1) | shell(0.02) | remesh(0.03)", 'text3d("BOB") | remesh(0.03)'):
                for ratio in (0.3, 0.05):
                    with self.subTest(shape=shape, ratio=ratio):
                        self.part(f"{shape} | decimate({ratio})", "--out", path)
                        r = subprocess.run([os.environ["SCULTA"], "eval", "--strict", "--json", "-"],
                                           input=f'p = load("{path.as_posix()}")\n', capture_output=True,
                                           text=True, timeout=60)
                        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
