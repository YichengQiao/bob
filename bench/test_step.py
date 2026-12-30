"""STEP files, read by a small parser of their own, and by OpenCascade where its bindings are installed."""
import math
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unittest

BOB = Path(os.environ.get("BOB", Path(__file__).resolve().parents[1] / "bazel-bin/bob")).resolve()


class Step:
    """The entities of a file: self[n] is (kind, arguments); a reference is an int, a text a str."""

    def __init__(self, text):
        assert text.startswith("ISO-10303-21;") and text.endswith("END-ISO-10303-21;\n")
        self.all = {}
        for n, body in re.findall(r"#(\d+)=((?:'[^']*'|[^;'])*);", text.split("DATA;", 1)[1]):
            kind, rest = re.match(r"(\w*)\((.*)\)$", body, re.S).groups()
            assert int(n) not in self.all, n
            self.all[int(n)] = (kind, self.args(rest) if kind else rest)

    def args(self, s):
        out, stack = [], []
        for t in re.findall(r"'(?:[^']|'')*'|#\d+|[(),]|[^'#(),]+", s):
            if t == "(":
                stack.append(out)
                out = []
            elif t == ")":
                stack[-1].append(out)
                out = stack.pop()
            elif t != ",":
                out.append(int(t[1:]) if t[0] == "#" else t[1:-1].replace("''", "'") if t[0] == "'" else t)
        return out

    def __getitem__(self, n):
        return self.all[n]

    def of(self, kind):
        return {n: a for n, (k, a) in self.all.items() if k == kind}

    def point(self, n):
        kind, a = self[n]
        if kind == "VERTEX_POINT":
            return self.point(a[1])
        assert all("." in x for x in a[1]), a
        return tuple(float(x) for x in a[1])


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def shell_volume(s, shell):
    """The volume in a closed shell, whose faces must fit together and lie in their planes."""
    used, six = {}, 0
    for face in s[shell][1][1]:
        _, bounds, plane, same = s[face][1]
        assert same == ".T."
        _, at, normal, along = s[s[plane][1][1]][1]
        at, normal = s.point(at), s.point(normal)
        assert along == "$" and abs(dot(normal, normal) - 1) < 1e-6
        bounds = sorted(bounds, key=lambda b: s[b][0], reverse=True)
        assert [s[b][0] for b in bounds] == ["FACE_OUTER_BOUND"] + ["FACE_BOUND"] * (len(bounds) - 1)
        for k, b in enumerate(bounds):
            ps, last = [], None
            for o in s[s[b][1][1]][1][1]:
                edge, way = s[o][1][3], s[o][1][4]
                assert (edge, way) not in used
                used[edge, way] = True
                _, v0, v1, line, _ = s[edge][1]
                p, q = s.point(v0), s.point(v1)
                direction = s.point(s[s[line][1][2]][1][1])
                length = math.dist(p, q)
                assert all(abs(p[i] + direction[i] * length - q[i]) < 1e-5 * max(1, length) for i in range(3))
                if way == ".F.":
                    p, q = q, p
                assert last in (None, p), (last, p)
                last = q
                ps.append(p)
                assert abs(dot([a - b for a, b in zip(p, at)], normal)) < 1e-3
            assert ps[0] == last
            area = [sum(cross(p, q)[i] for p, q in zip(ps, ps[1:] + ps[:1])) for i in range(3)]
            assert (dot(area, normal) > 0) == (k == 0)
            six += dot(ps[0], area)
    assert all((e, ".F." if w == ".T." else ".T.") in used for e, w in used)
    return six / 6


class StepExport(unittest.TestCase):
    def write(self, script, *opts):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "out.step"
            run = subprocess.run([BOB, "eval", "--scene", *opts, "--out", path, "-"], input=script, text=True,
                                 capture_output=True, timeout=60)
            self.assertEqual(run.returncode, 0, run.stderr)
            return path.read_bytes()

    def export(self, script, *opts):
        data = self.write(script, *opts)
        self.opencascade(data)
        return Step(data.decode("ascii"))

    def opencascade(self, data):
        try:
            import sys
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
            import OCP  # noqa: F401
            from bob_cad import inspect_step
        except ImportError:
            return
        read = inspect_step(data)
        ours = Step(data.decode("ascii"))
        volumes = sum(shell_volume(ours, n) for n in ours.of("CLOSED_SHELL"))
        self.assertAlmostEqual(sum(b["volume"] for b in read["solids"]) / volumes, 1, places=6)

    def solids(self, s):
        out = {}
        for kind in ("MANIFOLD_SOLID_BREP", "BREP_WITH_VOIDS"):
            for a in s.of(kind).values():
                shells = [a[1]] + [s[o][1][2] for o in (a[2] if len(a) > 2 else [])]
                out.setdefault(a[0], []).append([shell_volume(s, x) for x in shells])
        return out

    def test_a_block_has_six_faces(self):
        s = self.export('units("mm"); b = box(2,3,2,at=(0,0,-1)) | add(box(2,3,2,at=(0,0,1)))')
        self.assertEqual(len(s.of("ADVANCED_FACE")), 6)
        self.assertEqual(len(s.of("EDGE_CURVE")), 12)
        self.assertEqual(len(s.of("VERTEX_POINT")), 8)
        self.assertAlmostEqual(self.solids(s)["b"][0][0], 24)
        self.assertFalse(s.of("NEXT_ASSEMBLY_USAGE_OCCURRENCE"))

    def test_holes_are_bounds_of_their_faces(self):
        s = self.export('units("mm"); p = box(20,20,4) | cut(cyl(r=2,h=9,segs=16), at=[(-5,0,0),(5,0,0)])')
        self.assertEqual(sorted(len(a[1]) for a in s.of("ADVANCED_FACE").values()), [1] * 36 + [3, 3])
        hole = 16 / 2 * 4 * math.sin(math.tau / 16) * 4
        self.assertAlmostEqual(self.solids(s)["p"][0][0], 1600 - 2 * hole, places=5)

    def test_units_names_colours_and_assembly(self):
        s = self.export('units("in"); red = box(1) | color(1,0,0); half = box(1,1,2,at=(3,0,0)) | color(0,0.5,0)')
        solids = self.solids(s)
        self.assertEqual(set(solids), {"red", "half"})
        self.assertAlmostEqual(solids["red"][0][0], 25.4 ** 3, places=5)
        self.assertAlmostEqual(solids["half"][0][0], 2 * 25.4 ** 3, places=5)
        looks = {}
        for _, (style,), item in s.of("STYLED_ITEM").values():
            while s[style][0] != "COLOUR_RGB":
                style = next(x[0] if isinstance(x, list) else x for x in s[style][1] if isinstance(x, (int, list)))
            looks[s[item][1][0]] = [round(float(x), 2) for x in s[style][1][1:]]
        self.assertEqual(looks, {"red": [1, 0, 0], "half": [0, 0.5, 0]})
        self.assertEqual([a[1] for a in s.of("NEXT_ASSEMBLY_USAGE_OCCURRENCE").values()], ["red", "half"])
        self.assertEqual([a[0] for a in s.of("PRODUCT").values()], ["assembly", "red", "half"])

    def test_hollows_and_pieces(self):
        s = self.export('units("mm"); h = box(10) | cut(box(4)); two = join(box(1,at=(20,0,0)), box(2,at=(30,0,0)))')
        solids = self.solids(s)
        self.assertEqual([[round(v, 6) for v in x] for x in solids["h"]], [[1000, -64]])
        self.assertEqual(sorted(round(x[0], 6) for x in solids["two"]), [1, 8])

    def test_curved_parts_close(self):
        s = self.export('units("mm"); a = torus(10,3) | cut(box(9,9,9,at=(10,0,0))); b = sphere(4,at=(0,0,20)) | add(cyl(r=1,h=12,at=(0,0,20)))')
        self.assertEqual({len(x) for x in self.solids(s).values()}, {1})

    def test_analytic_cylinder(self):
        def cylinder(n):
            return self.write(f'units("mm"); pin = cyl(10,20,segs={n},analytic=true)')

        data = cylinder(32)
        self.assertEqual(data, cylinder(96))
        s = Step(data.decode("ascii"))
        self.assertEqual(len(s.of("PLANE")), 2)
        self.assertEqual(len(s.of("ADVANCED_FACE")), 3)
        self.assertEqual([float(a[2]) for a in s.of("CIRCLE").values()], [10, 10])
        for kind in ("CYLINDRICAL_SURFACE", "CLOSED_SHELL", "MANIFOLD_SOLID_BREP"):
            self.assertEqual(len(s.of(kind)), 1)
        edges = [(a[3], a[4]) for a in s.of("ORIENTED_EDGE").values()]
        self.assertCountEqual(edges, [(e, d) for e in s.of("EDGE_CURVE") for d in (".T.", ".F.")])
        self.assertEqual(len(s.of("EDGE_CURVE")), 3)

    def test_cylinder_placement_in_assembly(self):
        try:
            import OCP  # noqa: F401
        except ImportError:
            self.skipTest("requires OpenCascade")
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
        from bob_cad import inspect_step
        for n in (7, 32, 96):
            data = self.write(f'units("cm"); pin = cyl(1,2,segs={n},axis=x,at=(1,2,3),analytic=true) | color(1,0,0); b = box(1)')
            parts = {p["path"][-1]: p for p in inspect_step(data)["solids"]}
            self.assertAlmostEqual(parts["b"]["volume"], 1000)
            pin = parts["pin"]
            self.assertAlmostEqual(pin["volume"], math.pi * 2000)
            self.assertLess(math.dist(pin["center"], (10, 20, 30)), 1e-7)
            wall, = (f for f in pin["surfaces"] if f["type"] == "Cylinder")
            self.assertFalse(wall["internal"])
            self.assertAlmostEqual(wall["angle"], math.tau)
            self.assertAlmostEqual(wall["diameter"], 20)
            self.assertAlmostEqual(wall["length"], 20)
            self.assertLess(math.dist(wall["axis"], (1, 0, 0)), 1e-7)
            self.assertLess(math.dist(wall["origin"], (0, 20, 30)), 1e-7)

    def test_cylinder_fallback(self):
        for edit in (" | scale(2,1,1)", " | cut(box(4,4,30))", " | bevel(top_rim,0.5)"):
            part = 'units("mm"); p = cyl(10,20,segs=16{})' + edit
            self.assertEqual(self.write(part.format(",analytic=true")), self.write(part.format("")))
        s = self.export('units("mm"); p = cyl(10,20,segs=6)')
        self.assertEqual(len(s.of("PLANE")), 8)
        self.assertFalse(s.of("CIRCLE"))

    def test_open_parts_are_errors(self):
        with TemporaryDirectory() as folder:
            mesh = Path(folder) / "open.obj"
            mesh.write_text("v 0 0 0\nv 0 1 0\nv 1 0 0\nf 1 2 3\n")
            run = subprocess.run([BOB, "eval", "--out", Path(folder) / "x.stp", "-"], input=f'a = box(1,1,1); p = load("{mesh.as_posix()}")', text=True,
                                 capture_output=True, timeout=10)
        self.assertEqual(run.returncode, 1)
        self.assertIn("STEP: part 'p' is not watertight", run.stderr)


if __name__ == "__main__":
    unittest.main()
