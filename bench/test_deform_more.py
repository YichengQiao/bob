#!/usr/bin/env python3
"""deform(shear|noise), noise(), scatter(), sweep and tube with cap=, up= and scales=, repair(): against
formulas, with random input, and with input that must give an error. Runs in some seconds.

Usage: BOB=path/to/bob python3 bench/test_deform_more.py [seeds]"""
import json, math, os, random, subprocess, sys, tempfile

BOB = os.environ.get("BOB", "bob")
bad = 0
DIR = tempfile.TemporaryDirectory()


def run(script):
    r = subprocess.run([BOB, "eval", "--json", "-"], input=script, capture_output=True, text=True, timeout=120, cwd=DIR.name)
    if r.returncode < 0:
        return {"ok": False, "error": "crash %d" % r.returncode}
    return json.loads(r.stdout.strip().splitlines()[-1])


def check(ok, what):
    global bad
    if not ok:
        bad += 1
        print("FAIL", what)


def part(expr, pre=""):
    j = run("%s\np = %s" % (pre, expr))
    check(j["ok"], "%s: %s" % (expr, j.get("error")))
    return j["parts"]["p"] if j["ok"] else {"volume": 0, "bbox_min": [0] * 3, "bbox_max": [0] * 3, "watertight": False, "faces": 0}


def near(a, b, rel=1e-3):
    return abs(a - b) <= rel * max(1e-9, abs(b))


def ngon(n, r):
    return n * r * r * math.sin(2 * math.pi / n) / 2


# Bend and twist keep the volume, and a taper by k makes a box 1 + k + k * k / 3 times as large. Faces are
# cut across the axis only as far as they turn or bend.
for shape, v in (("box(0.7,0.7,3)", 1.47), ("cyl(0.4,3,axis=z,segs=24)", ngon(24, 0.4) * 3), ("cyl(0.4,1.2,axis=x,segs=24)", ngon(24, 0.4) * 1.2),
                 ("box(0.6,0.5,3) | cut(cyl(0.1,2,axis=y))", 0.9 - ngon(64, 0.1) * 0.5), ("box(0.4,0.6,1.5) | rotate((20,30,40))", 0.36)):
    for how in ('"twist", axis=%s, angle=90', '"bend", axis=%s, angle=-60', '"taper", axis=%s, factor=0.8'):
        for ax in "xyz":
            q = part("%s | deform(%s)" % (shape, how % ax))
            check(q["watertight"] and ("taper" in how or near(q["volume"], v, 0.006)), "%s %s: %s, not %s" % (shape, how % ax, q["volume"], v))
            check(q["faces"] <= 8000, "%s %s: %d faces" % (shape, how % ax, q["faces"]))
q = part('box(0.8,0.8,3) | deform("taper", axis=z, factor=0.6)')
check(near(q["volume"], 1.92 * (1 + 0.6 + 0.36 / 3), 1e-3) and q["faces"] <= 200, "taper: %s, %d faces" % (q["volume"], q["faces"]))

# Shear moves each height sideways: the volume stays, the box gets wider by height x tan(angle).
for args, wide in [('"shear", angle=30', 2 * math.tan(math.radians(30))), ('"shear", factor=0.25, dir=x', 0.5), ('"shear", angle=-45, dir=-x', 2)]:
    p = part("box(1, 1, 2) | deform(%s)" % args)
    check(near(p["volume"], 2) and p["watertight"] and near(p["bbox_max"][0] - p["bbox_min"][0], 1 + wide), "%s: %s" % (args, p))

# A straight sweep with ends: prism, half balls (as polygons, a little less), and the smooth scale.
area = ngon(32, 1)
for cap, ends in [("flat", 0), ("round_tip", 1), ("round", 2)]:
    p = part('sweep(circle2d(1), [(0,0,0), (0,0,5)], cap="%s")' % cap)
    ball = ends * 2 / 3 * math.pi
    check(p["watertight"] and 5 * area + 0.93 * ball <= p["volume"] + 0.01 and p["volume"] <= 5 * area + ball + 0.01, "cap %s: %s" % (cap, p))
    check(near(p["bbox_max"][2], 5 + (ends > 0)) and near(p["bbox_min"][2] - 1, -(ends > 1) - 1), "cap %s: %s" % (cap, p))
p = part('tube([(0,0,0), (0,0,5)], 0.5, segs=32, cap="round")')
check(p["watertight"] and near(p["bbox_max"][2], 5.5), "round tube %s" % p)
p = part("sweep(rect2d(2, 2), [(0,0,0), (0,0,3)], scale_end=0)")
check(p["watertight"] and near(p["volume"], 4), "a pyramid: %s" % p)
# up= keeps the profile's y on that side, whatever way the path goes; each bend is mitred.
p = part("sweep(rect2d(0.4, 0.2), [(0,0,0), (3,0,0), (3,3,0), (6,3,0)], up=(0,0,1))")
check(p["watertight"] and near(p["volume"], 0.08 * 9) and near(p["bbox_max"][2], 0.1), "up: %s" % p)
p = part("sweep(rect2d(0.4, 0.2), [(0,0,0), (1,1,1), (0,2,2), (-1,1,3)], up=(0,0,1))")
check(p["watertight"] and near(p["volume"], 0.08 * 3 * math.sqrt(3), 0.1), "up on a winding path: %s" % p)

# Noise: closed, no point farther than amount=, and the same for the same seed.
a = part("sphere(1, segs=48) | deform(\"noise\", amount=0.1, scale=2, seed=3)")
b = part("sphere(1, segs=48) | deform(\"noise\", amount=0.1, scale=2, seed=3)")
c = part("sphere(1, segs=48) | deform(\"noise\", amount=0.1, scale=2, seed=4)")
check(a == b and a != c and a["watertight"] and max(a["bbox_max"]) < 1.1001 and 0.9 ** 3 < a["volume"] / 4.17 < 1.1 ** 3, "noise %s %s" % (a, c))
p = part("box(1, 1, 1) | deform(\"noise\", amount=0.05, subdivs=16)")
check(p["watertight"] and p["faces"] > 1000 and near(p["volume"], 1, 0.1), "noise on a box: %s" % p)
j = run("xs = [noise(i * 0.37, i * 0.11, 5) for i in range(500)]\nassert min(xs) >= 0\nassert max(xs) <= 1\nassert max(xs) - min(xs) > 0.4\na = box(1,1,1)")
check(j["ok"], "noise(): %s" % j.get("error"))

# scatter() puts each place on the faces asked for, as many by area.
j = run('b = box(4, 2, 1)\nps = scatter(b, 400, seed=2, faces="top")\nassert min([p[2] for p in ps]) == 0.5\nassert max([p[2] for p in ps]) == 0.5\n'
        "assert len(ps) == 400\nassert abs(len([p for p in ps if p[0] > 1]) - 100) < 20\nq = scatter(b, 7)\nassert len(q) == 7\n"
        "c = sphere(0.05, at=ps[0])\nassert clearance(b, c) < 0")
check(j["ok"], "scatter(): %s" % j.get("error"))

# repair(): a random solid, as a file with its faces shuffled, some turned over, twice, missing or with
# a fin, and each with corners of its own. A missing flat face can be closed exactly.
SOLIDS = ["box(1, 2, 3)", "cyl(1, 2, segs=12)", "prism(rect2d(3, 3) | cut2d(circle2d(1, segs=8)), 0, 1)", "gear(8)",
          "box(2, 2, 2) | bevel(all, 0.2)", "box(3, 3, 1) | cut(box(1, 1, 3))", "torus(1, 0.3, segs=12, rings=8)"]
for seed in range(int(sys.argv[1]) if len(sys.argv) > 1 else 40):
    r = random.Random(seed)
    expr = r.choice(SOLIDS)
    path = os.path.join(DIR.name, "s.obj")
    subprocess.run([BOB, "eval", "-", "--out", path], input="p = " + expr, capture_output=True, text=True, timeout=60, cwd=DIR.name)
    want = part(expr)
    vs, fs = [], []
    for line in open(path):
        w = line.split()
        if w and w[0] == "v":
            vs.append([float(x) for x in w[1:4]])
        if w and w[0] == "f":
            fs.append([int(x.split("/")[0]) - 1 for x in w[1:]])
    r.shuffle(fs)
    flat = "torus" not in expr and "gear" not in expr
    fault = r.choice(["turned", "twice", "fin", "missing" if flat else "turned"])
    if fault == "missing":
        fs.pop()
    if fault == "twice":
        fs.append(list(r.choice(fs)))
    out, faces = [], []
    for f in fs:
        if fault == "turned" and r.random() < 0.3:
            f = f[::-1]
        faces.append(range(len(out) + 1, len(out) + len(f) + 1))
        out += [vs[i] for i in f]
    if fault == "fin":
        f = r.choice(fs)
        faces.append(range(len(out) + 1, len(out) + 4))
        out += [vs[f[0]], vs[f[1]], [9, 9, 9]]
    with open(os.path.join(DIR.name, "bad.obj"), "w") as o:
        o.write("".join("v %r %r %r\n" % tuple(v) for v in out) + "".join("f %s\n" % " ".join(map(str, f)) for f in faces))
    p = part('load("bad.obj") | repair()')
    check(p["watertight"] and near(p["volume"], want["volume"], 2e-3) and p["bbox_max"] == want["bbox_max"], "seed %d: %s with a fault (%s): %s, not %s" % (seed, expr, fault, p, want))

# A bent face of four points and one of three of them are not the same face, also where the fourth is the first of all.
with open(os.path.join(DIR.name, "bent.obj"), "w") as o:
    o.write("v 0 0 0\nv 1 0 0.5\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\nf 2 4 3\nf 1 4 2\n")
p = part('load("bent.obj") | repair(fill_holes=false)')
check(p["watertight"] and p["faces"] == 3, "repair() of a solid with a bent face: %s" % p)

# subsurf(crease=true): edges of more than 20 degrees stay, as in Sculta 0.5.0.
for turn, sharp in ((18, False), (22, True)):
    r = 5 + 4 * math.tan(math.radians(turn / 2))
    p = part("revolve([(0,0), (5,0), (%r,4), (5,8), (0,8)], segs=32) | subsurf(crease=true)" % r)
    check(near(p["bbox_max"][0], r * (0.75 + 0.25 * math.cos(math.pi / 16)), 1e-3) == sharp, "crease=true with %d degrees: %s" % (turn, p))

# Random numbers: a closed part or an error, never a crash.
for seed in range(int(sys.argv[1]) if len(sys.argv) > 1 else 40):
    r = random.Random(seed)
    num = lambda: r.choice([0, 1, -1, 0.3, 2.5, 1e-9, 1e9, -7, 45, 90])
    pts = "[%s]" % ", ".join("(%g, %g, %g)" % tuple(r.randint(-2, 2) for _ in range(3)) for _ in range(r.randint(1, 5)))
    s = r.choice([
        lambda: "box(1,1,1) | deform(\"shear\", axis=%s, dir=%s, angle=%g)" % (r.choice("xyz"), r.choice(["x", "y", "z", "-x", "-z"]), num()),
        lambda: "sphere(1) | deform(\"noise\", amount=%g, scale=%g, seed=%g, octaves=%g, subdivs=%g)" % (num(), num(), num(), num(), num()),
        lambda: "sweep(rect2d(0.2, 0.1), %s, up=(%g, %g, %g), cap=\"%s\", closed=%s, scales=[%g, 1, %g])" % (pts, num(), num(), num(), r.choice(["flat", "round", "round_tip"]), r.choice(["true", "false"]), num(), num()),
        lambda: "tube(%s, %g, cap=\"%s\", scale_end=%g)" % (pts, num(), r.choice(["flat", "round", "round_tip"]), num()),
        lambda: "sphere(0.1, at=scatter(cyl(1, 1), %g, seed=%g)[0])" % (num(), num()),
        lambda: "box(1,1,1) | repair(weld_tol=%g)" % num(),
    ])()
    j = run("p = " + s)
    check("crash" not in str(j.get("error")) and (j["ok"] or len(j["error"]) > 10), "%s: %s" % (s, j.get("error")))

for s, say in [('box(1,1,1) | deform("shear", angle=89)', "shear"), ('box(1,1,1) | deform("shear", dir=z)', "shear"), ('box(1,1,1) | deform("shear", angle=5, factor=1)', "not both"),
               ('box(1,1,1) | deform("swirl")', "noise"), ("box(1,1,1) | repair(weld_tol=-1)", "weld_tol"), ("sweep(rect2d(1,1), [(0,0,0),(0,0,1)], up=z)", "up"),
               ("sweep(rect2d(1,1), [(0,0,0),(0,0,1)], up=(0,0,1))", "up="), ("sweep(rect2d(1,1), [(0,0,0),(0,0,1)], scales=[1,0,1])", "scales"),
               ('sweep(rect2d(1,1), [(0,0,0),(0,0,1)], cap="square")', "round_tip"), ("sphere(1, at=scatter(box(1,1,1), 0))", "count")]:
    j = run("p = " + s)
    check(not j["ok"] and say in j["error"], "%s: %s" % (s, j.get("error")))

# What only colours or marks a part leaves its shape as it is, and says so.
for s, warned in [("vcolor(color=(1,0,0), faces=top)", True), ('tangents(mode="mikk")', True), ('decal_anchor("label", size=(1,1))', True), ('intent("open")', False)]:
    j = run("p = box(1,1,1) | " + s)
    check(j["ok"] and j["parts"]["p"]["volume"] == 1 and any("left out" in w for w in j.get("warnings", [])) == warned, "%s: %s" % (s, j))

print("ok" if not bad else "%d failed" % bad)
sys.exit(1 if bad else 0)
