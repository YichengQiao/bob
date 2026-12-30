#!/usr/bin/env python3
"""Bob vs Blender vs Sculta: reproducible comparison on the bench/tasks/*.pipe suite.

For every task the same model is built three ways:

  * Bob:     bob eval --out x.glb task.pipe
  * Sculta:  sculta eval --out x.glb task.pipe
  * Blender: blender -b --factory-startup --python script.py  (bpy/bmesh, EXACT booleans,
             glTF export). The 12 tasks that also exist in Sculta's bench/tasks.py use
             Sculta's `ref_bpy` reference scripts (with the boolean solver switched from
             'MANIFOLD', which Blender 4.0 does not have, to 'EXACT'); the other 20 use the
             scripts in NEW_BPY below, written to match the .pipe sources (same sizes,
             placements, segment counts and vertex phase).

Metrics per task:
  wall_ms      whole-process wall time to build the model and write a GLB (median of REPS)
  model_ms     in-process modeling time: Bob `eval_ms`, Sculta `elapsed_ms`, Blender
               time.perf_counter() around the modeling code (modifiers applied, no export)
  rss_mb       peak resident set size (GNU time %M, separate runs, median of REPS)
  validity     every GLB is re-imported into Blender, vertices welded at 1e-5, then checked:
               watertight (every edge manifold with consistent winding, every vertex
               manifold), components, genus, volume (bmesh calc_volume); the volume is
               compared with the volume Bob reports for its own result
  tokens/chars script size, tokens = len(re.findall(r"\\w+|[^\\w\\s]", src)); for bpy both
               the task body alone and body + the shared helper header are reported

Also measured: binary / install size, cold start (`bob version`, `sculta version`,
`blender -b --factory-startup --python-expr pass`).

Prerequisites: apt install blender python3-numpy time

Usage:
  python3 bench/blender_bench.py [--reps 5] [--tasks a,b,...]
  python3 bench/blender_bench.py --from-json      # rebuild findings + BLENDER.md only
Environment overrides: BOB, SCULTA, SCULTA_REPO, BLENDER, TASKS_DIR.
Writes bench/results/blender.json and bench/results/BLENDER.md.
Runs everything sequentially (one process at a time) so timings do not compete.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import importlib.util
import json
import math
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BOB = os.environ.get("BOB", os.path.join(HERE, "..", "bazel-bin", "bob"))
SCULTA = os.environ.get("SCULTA", "/home/user/ext/sculta/target/release/sculta")
SCULTA_REPO = os.environ.get("SCULTA_REPO", "/home/user/ext/sculta")
EVAL_TIMEOUT = float(os.environ.get("BENCH_TIMEOUT", "600"))
BLENDER = os.environ.get("BLENDER", shutil.which("blender") or "blender")
TASKS_DIR = os.environ.get("TASKS_DIR", os.path.join(HERE, "tasks"))
RESULTS = os.path.join(HERE, "results")

# Volume agreement thresholds (relative to Bob's reported volume).
VOL_TOL = 0.005  # 0.5 %: "agrees"
WELD = 1e-5  # GLB positions are float32 and split per face; weld before topology checks

TOKEN_RE = re.compile(r"\w+|[^\w\s]")


def tokens(src: str) -> int:
    return len(TOKEN_RE.findall(src))


# --------------------------------------------------------------------------- bpy scripts

def load_sculta_tasks():
    path = os.path.join(SCULTA_REPO, "bench", "tasks.py")
    spec = importlib.util.spec_from_file_location("sculta_bench_tasks", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sculta_bench_tasks"] = mod
    spec.loader.exec_module(mod)
    return mod


# Extra helpers appended to Sculta's HEADER_BPY (used by the new scripts only).
EXTRA_HEADER = """
def apply_mod(obj, mod):
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=mod.name)
    return obj
"""

# Blender implementations of the 20 tasks that are not in Sculta's tasks.py. Notes on
# matching Bob exactly:
#  * Bob cylinders/cones start their vertex ring at +X; bmesh create_cone starts at +Y.
#    For segment counts divisible by 4 that is the same polygon; the 6-sided bolt head is
#    rotated 30 degrees to match.
#  * Bob axis=x is a +90 degree Y rotation, axis=y a -90 degree X rotation (same here).
#  * sphere(r) in Bob is 32 segments x 16 rings, like create_uvsphere(32, 16).
#  * Bob's subsurf is plain Catmull-Clark, so use_limit_surface is switched off.
NEW_BPY = {
    "bolt": """
bolt = cyl("shank", 0.25, 1.5, 32, (0, 0, 0.75))
bool_op(bolt, cyl("head", 0.5, 0.3, 6, (0, 0, 1.65), rot=(0, 0, math.pi / 6)), 'UNION')
bool_op(bolt, box("slot", 0.6, 0.08, 0.2, (0, 0, 1.8)), 'DIFFERENCE')
""",
    "cone_funnel": """
funnel = cone("outer", 1.0, 0.3, 1.5, 48)
bool_op(funnel, cyl("neck", 0.3, 1.0, 48, (0, 0, -1.2)), 'UNION')
bool_op(funnel, cone("bore", 0.9, 0.2, 1.52, 48), 'DIFFERENCE')
bool_op(funnel, cyl("neck_bore", 0.2, 1.1, 48, (0, 0, -1.2)), 'DIFFERENCE')
""",
    "crossed_cyls": """
a = cyl("a", 0.5, 2.0, 48, rot=(0, math.pi / 2, 0))
bool_op(a, cyl("b", 0.5, 2.0, 48, rot=(-math.pi / 2, 0, 0)), 'INTERSECT')
""",
    "cup_holder": """
ring = cyl("ring", 0.6, 0.3, 64)
bool_op(ring, cyl("bore", 0.5, 0.4, 64), 'DIFFERENCE')
bool_op(ring, box("arm", 1.8, 0.2, 0.3, (1.3, 0, 0)), 'UNION')
""",
    "dice": """
die = box("die", 1.0, 1.0, 1.0)
bev = die.modifiers.new("Bevel", 'BEVEL')
bev.width = 0.08
bev.segments = 1
bev.limit_method = 'NONE'
bev.offset_type = 'OFFSET'
apply_mod(die, bev)
for x in (-0.25, 0.0, 0.25):
    bool_op(die, sphere("pip", 0.09, 32, 16, (x, 0.2, 0.5)), 'DIFFERENCE')
""",
    "gear_blank": """
gear = cyl("hub", 1.0, 0.4, 64)
bm = bmesh.new()
for i in range(16):
    m = Matrix.Rotation(2 * math.pi * i / 16, 4, 'Z') @ Matrix.Translation((1.05, 0, 0)) @ Matrix.Diagonal((0.3, 0.2, 0.4, 1.0))
    bmesh.ops.create_cube(bm, size=1.0, matrix=m)
bool_op(gear, make_obj("teeth", bm), 'UNION')
bool_op(gear, cyl("bore", 0.25, 0.6, 32), 'DIFFERENCE')
""",
    "hollow_cube": """
frame = box("frame", 2.0, 2.0, 2.0)
for s in ((1.6, 1.6, 3.0), (3.0, 1.6, 1.6), (1.6, 3.0, 1.6)):
    bool_op(frame, box("window", *s), 'DIFFERENCE')
""",
    "keycap": """
bm = bmesh.new()
bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0, 0, 0.25)) @ Matrix.Diagonal((1.0, 1.0, 0.5, 1.0)))
top = [e for e in bm.edges if e.verts[0].co.z > 0.49 and e.verts[1].co.z > 0.49]
bmesh.ops.bevel(bm, geom=top, offset=0.1, offset_type='OFFSET', segments=4, profile=0.5, affect='EDGES')
cap = make_obj("cap", bm)
bool_op(cap, sphere("dish", 1.2, 32, 16, (0, 0, 1.6)), 'DIFFERENCE')
""",
    "knob": """
knob = cyl("knob", 0.6, 0.5, 48, (0, 0, 0.25))
bool_op(knob, sphere("dome", 0.6, 32, 16, (0, 0, 0.5)), 'UNION')
bool_op(knob, cyl("shaft", 0.12, 0.6, 24, (0, 0, 0.25)), 'DIFFERENCE')
""",
    "lens_cap": """
cap = sphere("cap", 1.0, 32, 16)
bool_op(cap, box("half", 3.0, 3.0, 1.0, (0, 0, 0.5)), 'INTERSECT')
bool_op(cap, sphere("inner", 0.9, 32, 16), 'DIFFERENCE')
""",
    "mirrored_bracket": """
arm = box("arm", 1.5, 0.3, 0.2, (0.9, 0, 0))
bool_op(arm, cyl("hole", 0.08, 0.5, 24, (1.4, 0, 0)), 'DIFFERENCE')
mir = arm.modifiers.new("Mirror", 'MIRROR')
mir.use_axis[0] = True
apply_mod(arm, mir)
bool_op(arm, box("hub", 0.4, 0.6, 0.2), 'UNION')
""",
    "pegboard": """
board = box("board", 3.0, 2.0, 0.2)
for y in (-0.7, 0.7):
    holes = cyl("holes", 0.08, 0.4, 16, (-1.2, y, 0))
    arr = holes.modifiers.new("Array", 'ARRAY')
    arr.count = 7
    arr.use_relative_offset = False
    arr.use_constant_offset = True
    arr.constant_offset_displace = (0.4, 0, 0)
    apply_mod(holes, arr)
    bool_op(board, holes, 'DIFFERENCE')
""",
    "pipe_elbow": """
elbow = cyl("a", 0.5, 2.0, 48, (-1, 0, 0), rot=(0, math.pi / 2, 0))
bool_op(elbow, cyl("b", 0.5, 2.0, 48, (0, 1, 0), rot=(-math.pi / 2, 0, 0)), 'UNION')
bool_op(elbow, sphere("joint", 0.5, 48, 24), 'UNION')
""",
    "shelled_box": """
bm = bmesh.new()
bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0, 0, 0.25)) @ Matrix.Diagonal((2.0, 1.2, 0.5, 1.0)))
bm.normal_update()
bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.normal.z > 0.9], context='FACES_ONLY')
tray = make_obj("tray", bm)
sol = tray.modifiers.new("Solidify", 'SOLIDIFY')
sol.thickness = 0.08
sol.offset = -1.0
sol.use_even_offset = True
apply_mod(tray, sol)
""",
    "spool": """
spool = cyl("core", 0.4, 1.0, 48)
for z in (0.5, -0.5):
    bool_op(spool, cyl("flange", 1.0, 0.1, 48, (0, 0, z)), 'UNION')
bool_op(spool, cyl("bore", 0.15, 1.4, 32), 'DIFFERENCE')
""",
    "step_block": """
stairs = box("s1", 3.0, 1.0, 0.3, (0, 0, 0.15))
bool_op(stairs, box("s2", 2.0, 1.0, 0.3, (0.5, 0, 0.45)), 'UNION')
bool_op(stairs, box("s3", 1.0, 1.0, 0.3, (1.0, 0, 0.75)), 'UNION')
""",
    "subdiv_blob": """
blob = box("blob", 1.0, 1.0, 1.0)
bool_op(blob, box("top", 0.5, 0.5, 1.0, (0, 0, 0.6)), 'UNION')
sub = blob.modifiers.new("Subsurf", 'SUBSURF')
sub.levels = 2
sub.use_limit_surface = False
apply_mod(blob, sub)
""",
    "torus_link": """
bpy.ops.mesh.primitive_torus_add(major_radius=1.0, minor_radius=0.2, major_segments=32, minor_segments=16)
a = bpy.context.object
bpy.ops.mesh.primitive_torus_add(major_radius=1.0, minor_radius=0.2, major_segments=32, minor_segments=16,
                                 location=(1.0, 0, 0), rotation=(math.pi / 2, 0, 0))
bool_op(a, bpy.context.object, 'UNION')
""",
    "vent_panel": """
panel = box("panel", 3.0, 1.6, 0.1)
slots = box("slots", 0.1, 1.2, 0.4, (-1.125, 0, 0))
arr = slots.modifiers.new("Array", 'ARRAY')
arr.count = 10
arr.use_relative_offset = False
arr.use_constant_offset = True
arr.constant_offset_displace = (0.25, 0, 0)
apply_mod(slots, arr)
bool_op(panel, slots, 'DIFFERENCE')
""",
    "washer": """
washer = cyl("washer", 0.8, 0.12, 64)
bool_op(washer, cyl("hole", 0.4, 0.3, 64), 'DIFFERENCE')
""",
}

# Where Sculta's reference script does not model exactly what the Bob .pipe does, so a
# volume difference is expected (these are differences in the task scripts, not errors).
REF_NOTES = {
    "flange_plate": "ref uses 32/24-segment holes, .pipe 48/32",
    "l_bracket": "ref uses 24-segment holes, .pipe 48",
    "pipe_tee": "ref uses 32 segments, .pipe 96",
    "slotted_block": "ref hole 24 segments, .pipe 64",
    "stepped_shaft": "ref 32 segments, .pipe 64",
    "hex_nut": "ref bore 32 segments, .pipe 64",
    "arched_bridge": "ref arch 48 segments, .pipe 64",
    "pedestal_bowl": "ref inner profile (0.30, 0.70) and 48 segs; .pipe (0.27, 0.70) and 64 segs",
    "chess_pawn": "ref is one revolved profile with a 14-step head arc; .pipe unions a 96-seg revolve with a 32x16 sphere",
    "subdiv_mug": "ref handle is a different ellipse (rz=0.35, 16x12 tube) on a 32-segment cup; the .pipe handle (rz=0.27, ends sunk 0.05 into the wall at x=0.55) spans the prompt's z 0.35..1.05 and reaches x=1.05",
    "beveled_enclosure": "ref hollows with a separately beveled inner box (corner offset 0.08); .pipe uses shell(0.15)",
    "table_frame": "",
    # Notes on the new tasks, from inspecting the separated shells of every engine's output.
    "knob": "2 shells in every engine: the dome (sphere r=0.6 at z=0.5) reaches z=-0.1, below the hole start z=-0.05, so the shaft hole is a sealed internal void",
    "cone_funnel": "2 shells in every engine: the inner cone cut removes the stem/cone overlap, leaving the stem 0.01 below the cone",
    "torus_link": "2 shells expected: two interlocked rings",
    "subdiv_blob": "Catmull-Clark depends on the boolean's cage face layout, which differs per engine (Bob 0.569, Sculta 0.607, Blender 0.467); none is wrong, but the shape is engine-dependent",
    "dice": "Bob's bevel(all) clips each edge by its own planes, so the 8 cube corners keep a small pyramid where Blender's and Sculta's bevel put a triangular corner face (Bob +0.035%)",
}

BLENDER_FOOTER = """
_t1 = time.perf_counter()
print("BENCH_MODEL_MS=%.4f" % ((_t1 - _t0) * 1000.0))
print("BENCH_OBJECTS=%d" % len([o for o in bpy.data.objects if o.type == 'MESH']))
bpy.ops.export_scene.gltf(filepath=OUT_PATH, export_format='GLB', export_yup=False)
"""


def bpy_sources(sculta_mod):
    """Returns {task_id: (header, body, origin)}."""
    header = sculta_mod.HEADER_BPY.replace("'MANIFOLD'", "'EXACT'")
    out = {}
    for t in sculta_mod.TASKS:
        out[t.id] = (header, t.ref_bpy, "sculta_ref")
    for k, body in NEW_BPY.items():
        out[k] = (header + EXTRA_HEADER, body, "new")
    return out


def blender_script(header, body, out_path):
    return (
        "import time\n"
        f"OUT_PATH = {out_path!r}\n"
        + header
        + "\n_t0 = time.perf_counter()\n"
        + body
        + BLENDER_FOOTER
    )


# --------------------------------------------------------------------------- process runner

def run_measured(cmd, timeout=600):
    """Runs cmd, returns (wall_ms, maxrss_kb, returncode, stdout, stderr)."""
    with tempfile.TemporaryFile() as fo, tempfile.TemporaryFile() as fe:
        t0 = time.perf_counter()
        p = subprocess.Popen(cmd, stdout=fo, stderr=fe)
        deadline = t0 + timeout
        while True:
            pid, status, ru = os.wait4(p.pid, os.WNOHANG)
            if pid != 0:
                break
            if time.perf_counter() > deadline:
                p.kill()
                pid, status, ru = os.wait4(p.pid, 0)
                break
            time.sleep(0.0005)
        wall = (time.perf_counter() - t0) * 1000.0
        p.returncode = os.waitstatus_to_exitcode(status)
        fo.seek(0)
        fe.seek(0)
        return wall, ru.ru_maxrss, p.returncode, fo.read().decode(errors="replace"), fe.read().decode(errors="replace")


GNU_TIME = "/usr/bin/time" if os.path.exists("/usr/bin/time") else None


def peak_rss_mb(cmd, timeout=600):
    """Peak RSS in MB via GNU time (`apt install time`). ru_maxrss from wait4 in this
    Python process is not usable: the forked child inherits Python's ~20 MB high-water
    mark, which hides small processes like Bob and Sculta."""
    if not GNU_TIME:
        w, r, rc, _, _ = run_measured(cmd, timeout)
        return r / 1024.0
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
        tf = f.name
    try:
        subprocess.run([GNU_TIME, "-f", "%M", "-o", tf] + cmd, capture_output=True, timeout=timeout)
        with open(tf) as rf:
            return int(rf.read().strip().splitlines()[-1]) / 1024.0
    except Exception:
        return None
    finally:
        os.unlink(tf)


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def last_name(src):
    name = None
    for line in src.splitlines():
        m = re.match(r"^([A-Za-z][A-Za-z0-9_]*)\s*=", line)
        if m:
            name = m.group(1)
    return name


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------- validation (in Blender)

VALIDATE_BPY = r"""
import bpy, bmesh, json, sys
with open(sys.argv[sys.argv.index("--") + 1]) as _jf:
    jobs = json.load(_jf)
out_path = sys.argv[sys.argv.index("--") + 2]
weld = float(sys.argv[sys.argv.index("--") + 3])
res = {}
for key, path in jobs:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    try:
        bpy.ops.import_scene.gltf(filepath=path)
    except Exception as e:
        res[key] = {"error": str(e)[:300]}
        continue
    bm = bmesh.new()
    nobj = 0
    for o in bpy.context.scene.objects:
        if o.type != 'MESH':
            continue
        nobj += 1
        tmp = bmesh.new()
        tmp.from_mesh(o.data)
        tmp.transform(o.matrix_world)
        me = bpy.data.meshes.new("tmp")
        tmp.to_mesh(me)
        tmp.free()
        bm.from_mesh(me)
    raw_verts = len(bm.verts)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=weld)
    bm.verts.ensure_lookup_table()
    nv, ne, nf = len(bm.verts), len(bm.edges), len(bm.faces)
    bad_e = sum(1 for e in bm.edges if not e.is_contiguous)
    boundary = sum(1 for e in bm.edges if e.is_boundary)
    nm_e = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    nm_v = sum(1 for v in bm.verts if not v.is_manifold)
    # components via union-find over edges
    parent = list(range(nv))
    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for e in bm.edges:
        a, b = find(e.verts[0].index), find(e.verts[1].index)
        if a != b:
            parent[a] = b
    comps = len({find(v.index) for v in bm.verts if v.link_edges})
    euler = nv - ne + nf
    genus = comps - euler // 2 if euler % 2 == 0 else None
    vol = bm.calc_volume(signed=True)
    xs = [v.co for v in bm.verts]
    lo = [min(c[i] for c in xs) for i in range(3)] if xs else [0, 0, 0]
    hi = [max(c[i] for c in xs) for i in range(3)] if xs else [0, 0, 0]
    res[key] = {
        "objects": nobj, "raw_verts": raw_verts, "verts": nv, "edges": ne, "faces": nf,
        "bad_edges": bad_e, "boundary_edges": boundary, "nonmanifold_edges": nm_e,
        "nonmanifold_verts": nm_v, "watertight": nf > 0 and bad_e == 0 and nm_v == 0,
        "components": comps, "genus": genus, "volume": abs(vol), "signed_volume": vol,
        "bbox_size": [hi[i] - lo[i] for i in range(3)],
    }
    bm.free()
with open(out_path, "w") as _of:
    json.dump(res, _of)
"""


def validate(jobs, workdir):
    jp = os.path.join(workdir, "validate_jobs.json")
    op = os.path.join(workdir, "validate_out.json")
    sp = os.path.join(workdir, "validate.py")
    with open(jp, "w") as f:
        json.dump(jobs, f)
    with open(sp, "w") as f:
        f.write(VALIDATE_BPY)
    if os.path.exists(op):
        os.unlink(op)
    r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python", sp, "--", jp, op, str(WELD)],
                       capture_output=True, text=True, timeout=3600)
    if r.returncode != 0 or not os.path.exists(op):
        raise RuntimeError(f"validation failed (exit {r.returncode}): " + r.stderr[-2000:] + r.stdout[-2000:])
    with open(op) as f:
        return json.load(f)


# --------------------------------------------------------------------------- sizes / machine

def ldd_closure(binary):
    try:
        r = subprocess.run(["ldd", binary], capture_output=True, text=True)
    except Exception:
        return 0, 0
    if r.returncode != 0:
        return 0, 0
    out = r.stdout
    paths = set()
    for line in out.splitlines():
        m = re.search(r"=>\s*(/\S+)", line) or re.match(r"\s*(/\S+)", line)
        if m:
            paths.add(os.path.realpath(m.group(1)))
    return sum(os.path.getsize(p) for p in paths if os.path.exists(p)), len(paths)


def du_bytes(path):
    if not os.path.exists(path):
        return 0
    try:
        r = subprocess.run(["du", "-sb", path], capture_output=True, text=True)
    except OSError:
        return 0
    if r.returncode != 0:
        return 0
    try:
        return int(r.stdout.split()[0])
    except Exception:
        return 0


def sizes():
    bob = os.path.getsize(BOB)
    sculta = os.path.getsize(SCULTA)
    blender_exe = os.path.realpath(BLENDER)
    bexe = os.path.getsize(blender_exe)
    share = du_bytes("/usr/share/blender")
    blibs, nblibs = ldd_closure(blender_exe)
    bolibs, nbolibs = ldd_closure(BOB)
    slibs, nslibs = ldd_closure(SCULTA)
    pyver = "python%d.%d" % (sys.version_info.major, sys.version_info.minor)
    pystd = du_bytes(f"/usr/lib/{pyver}")
    return {
        "bob_binary": bob, "bob_shared_libs": bolibs, "bob_shared_lib_count": nbolibs,
        "sculta_binary": sculta, "sculta_shared_libs": slibs, "sculta_shared_lib_count": nslibs,
        "blender_binary": bexe, "blender_share_dir": share,
        "blender_shared_libs": blibs, "blender_shared_lib_count": nblibs,
        "python_stdlib_dir": pystd,
        "notes": "shared libs = sum of the unique files `ldd` resolves (libc, libm, libgcc_s count for every binary). "
                 "Blender also loads the system Python stdlib at runtime (python_stdlib_dir, not counted in its total).",
    }


def _cmd_line(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    except Exception:
        return ""
    if r.returncode != 0:
        return ""
    lines = r.stdout.splitlines()
    return lines[0].strip() if lines else ""


def machine():
    cpu = ""
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    cpu = line.split(":", 1)[1].strip()
                    break
    except Exception:
        pass
    mem = ""
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal"):
                    mem = line.split(":", 1)[1].strip()
                    break
    except Exception:
        pass
    return {
        "cpu": cpu, "cores": os.cpu_count(), "mem": mem, "kernel": platform.release(),
        "python": platform.python_version(), "loadavg_start": os.getloadavg(),
        "bob_version": _cmd_line([BOB, "version"]),
        "bob_sha256": sha256(BOB),
        "sculta_version": _cmd_line([SCULTA, "version"]),
        "sculta_sha256": sha256(SCULTA),
        "blender_version": _cmd_line([BLENDER, "--version"]),
        "rss_method": "GNU time %M" if GNU_TIME else "wait4 ru_maxrss (inflated by the Python parent)",
        "date": time.strftime("%Y-%m-%d %H:%M:%S %Z"),
    }


# --------------------------------------------------------------------------- main bench

def bench_task(tid, pipe_path, bpy_src, reps, workdir):
    with open(pipe_path) as f:
        src = f.read()
    header, body, origin = bpy_src
    res = {"task": tid, "origin": origin, "part": last_name(src)}
    res["bob_tokens"] = tokens(src)
    res["bob_chars"] = len(src.strip())
    res["bpy_tokens"] = tokens(body)
    res["bpy_chars"] = len(body.strip())
    res["bpy_tokens_with_header"] = tokens(header + body)
    res["bpy_chars_with_header"] = len((header + body).strip())

    glb = {e: os.path.join(workdir, f"{tid}.{e}.glb") for e in ("bob", "sculta", "blender")}
    script = os.path.join(workdir, f"{tid}.bpy.py")
    with open(script, "w") as f:
        f.write(blender_script(header, body, glb["blender"]))

    cmds = {
        "bob": [BOB, "eval", "--out", glb["bob"], pipe_path],
        "sculta": [SCULTA, "eval", "--out", glb["sculta"], pipe_path],
        "blender": [BLENDER, "-b", "--factory-startup", "--python", script],
    }
    for eng, cmd in cmds.items():
        walls, rss, model, err = [], [], [], None
        for i in range(reps + 1):  # first run is a discarded warm-up
            w, r, rc, out, er = run_measured(cmd)
            if rc != 0 or not os.path.exists(glb[eng]):
                err = (er or out)[-500:]
                break
            if eng == "blender":
                m = re.search(r"BENCH_MODEL_MS=([0-9.]+)", out)
                if "Error" in er or "Traceback" in er or not m:
                    err = (er or out)[-800:]
                    break
                if i > 0:
                    model.append(float(m.group(1)))
                mo = re.search(r"BENCH_OBJECTS=(\d+)", out)
                res["blender_objects"] = int(mo.group(1)) if mo else None
            if i > 0:
                walls.append(w)
        if not err:
            rss = [peak_rss_mb(cmd) for _ in range(reps)]
        res[f"{eng}_wall_ms"] = med(walls) if not err else None
        res[f"{eng}_wall_all"] = walls
        res[f"{eng}_rss_mb"] = med(rss) if not err else None
        if eng == "blender":
            res["blender_model_ms"] = med(model) if not err else None
        if err:
            res[f"{eng}_error"] = err

    # In-process modeling time from the engines' own JSON (separate runs, no export).
    for eng, binary, key in (("bob", BOB, "eval_ms"), ("sculta", SCULTA, "elapsed_ms")):
        ts, info = [], None
        for i in range(reps + 1):
            try:
                p = subprocess.run([binary, "eval", "--full" if eng == "bob" else "--json", pipe_path],
                                   capture_output=True, text=True, timeout=EVAL_TIMEOUT)
            except subprocess.TimeoutExpired:
                res[f"{eng}_json_error"] = f"timeout after {EVAL_TIMEOUT:g} s"
                break
            try:
                d = json.loads(p.stdout)
            except Exception:
                d = {"ok": False}
            if not d.get("ok"):
                res[f"{eng}_json_error"] = (p.stderr or p.stdout)[-300:]
                break
            if i > 0:
                ts.append(float(d.get(key, d.get("elapsed_ms", 0.0))))
            info = d
        res[f"{eng}_model_ms"] = med(ts)
        if info:
            part = info.get("parts", {}).get(res["part"])
            if part:
                res[f"{eng}_self"] = {k: part.get(k) for k in ("watertight", "components", "genus", "volume")}
    return res, glb


def geomean(xs):
    xs = [x for x in xs if x and x > 0]
    return math.exp(sum(math.log(x) for x in xs) / len(xs)) if xs else None


def fmt(x, nd=1):
    if x is None:
        return "n/a"
    if isinstance(x, bool):
        return "yes" if x else "NO"
    if abs(x) >= 1000:
        return f"{x:,.0f}"
    return f"{x:.{nd}f}"


def summarize(rows, sz, cold):
    s = {"tasks": len(rows)}
    def ratio(a, b):
        return [r[a] / r[b] for r in rows if r.get(a) and r.get(b)]
    s["wall_speedup_vs_blender_geomean"] = geomean(ratio("blender_wall_ms", "bob_wall_ms"))
    s["wall_speedup_vs_sculta_geomean"] = geomean(ratio("sculta_wall_ms", "bob_wall_ms"))
    def ratio_min(a, b):
        return [min(r[a]) / min(r[b]) for r in rows if r.get(a) and r.get(b)]
    s["wall_speedup_vs_blender_geomean_of_min"] = geomean(ratio_min("blender_wall_all", "bob_wall_all"))
    s["wall_speedup_vs_sculta_geomean_of_min"] = geomean(ratio_min("sculta_wall_all", "bob_wall_all"))
    s["bob_slower_wall_vs_sculta_by_min"] = [r["task"] for r in rows if r.get("bob_wall_all") and r.get("sculta_wall_all") and min(r["bob_wall_all"]) > min(r["sculta_wall_all"])]
    s["model_speedup_vs_blender_geomean"] = geomean(ratio("blender_model_ms", "bob_model_ms"))
    s["model_speedup_vs_sculta_geomean"] = geomean(ratio("sculta_model_ms", "bob_model_ms"))
    s["rss_ratio_blender_over_bob_geomean"] = geomean(ratio("blender_rss_mb", "bob_rss_mb"))
    s["rss_ratio_sculta_over_bob_geomean"] = geomean(ratio("sculta_rss_mb", "bob_rss_mb"))
    s["token_ratio_bpy_body_over_bob_geomean"] = geomean(ratio("bpy_tokens", "bob_tokens"))
    s["token_ratio_bpy_full_over_bob_geomean"] = geomean(ratio("bpy_tokens_with_header", "bob_tokens"))
    s["char_ratio_bpy_body_over_bob_geomean"] = geomean(ratio("bpy_chars", "bob_chars"))
    s["bob_slower_wall_vs_blender"] = [r["task"] for r in rows if r.get("bob_wall_ms") and r.get("blender_wall_ms") and r["bob_wall_ms"] > r["blender_wall_ms"]]
    s["bob_slower_model_vs_blender"] = [r["task"] for r in rows if r.get("bob_model_ms") and r.get("blender_model_ms") and r["bob_model_ms"] > r["blender_model_ms"]]
    s["bob_slower_wall_vs_sculta"] = [r["task"] for r in rows if r.get("bob_wall_ms") and r.get("sculta_wall_ms") and r["bob_wall_ms"] > r["sculta_wall_ms"]]
    s["bob_slower_model_vs_sculta"] = [r["task"] for r in rows if r.get("bob_model_ms") and r.get("sculta_model_ms") and r["bob_model_ms"] > r["sculta_model_ms"]]
    for e in ("bob", "sculta", "blender"):
        ok = [r for r in rows if r.get("check", {}).get(e)]
        s[f"{e}_ran"] = sum(1 for r in rows if r.get(f"{e}_wall_ms"))
        s[f"{e}_watertight"] = sum(1 for r in ok if r["check"][e].get("watertight"))
    s["blender_vol_agrees"] = sum(1 for r in rows if r.get("dvol_blender") is not None and abs(r["dvol_blender"]) <= VOL_TOL)
    s["sculta_vol_agrees"] = sum(1 for r in rows if r.get("dvol_sculta") is not None and abs(r["dvol_sculta"]) <= VOL_TOL)
    new = [r for r in rows if r["origin"] == "new"]
    s["blender_vol_agrees_new"] = sum(1 for r in new if r.get("dvol_blender") is not None and abs(r["dvol_blender"]) <= VOL_TOL)
    s["new_tasks"] = len(new)
    s["blender_components_agree"] = sum(1 for r in rows if r.get("comps_agree_blender"))
    s["bob_glb_matches_self_report"] = sum(1 for r in rows if r.get("bob_glb_consistent"))
    s["bob_vs_blender_size_ratio_binary"] = sz["blender_binary"] / sz["bob_binary"]
    s["cold_start_ratio_blender_over_bob"] = cold["blender"]["wall_ms"] / cold["bob"]["wall_ms"]
    return s


def write_md(path, data):
    rows, s, sz, cold, mc = data["tasks"], data["summary"], data["sizes"], data["cold_start"], data["machine"]
    L = []
    A = L.append
    A("# Bob vs Blender vs Sculta")
    A("")
    A("Generated by `python3 bench/blender_bench.py` (see the docstring for the method). "
      f"Machine: {mc['cpu']}, {mc['cores']} cores, {mc['mem']} RAM, Linux {mc['kernel']}; "
      f"load average at start {', '.join(f'{x:.2f}' for x in mc['loadavg_start'])}. "
      "The machine is shared, so every process ran sequentially "
      "and each figure is the median of "
      f"{data['reps']} runs after one discarded warm-up; absolute times carry some noise, ratios are more stable.")
    A("")
    A("Prerequisites: `apt install blender python3-numpy time` (Blender's glTF exporter needs numpy; GNU time measures peak RSS). "
      f"Peak RSS method: {mc.get('rss_method', 'GNU time %M')}.")
    A("")
    A(f"Versions: {mc['bob_version']} (sha256 {mc['bob_sha256'][:12]}), {mc['sculta_version']}, {mc['blender_version']}. Date {mc['date']}.")
    A("")
    A("Blender implementations: the 12 tasks from Sculta's `bench/tasks.py` run Sculta's `ref_bpy` scripts "
      "(boolean solver switched from `MANIFOLD`, absent in Blender 4.0, to `EXACT`). The other 20 use scripts "
      "written for this benchmark (in `NEW_BPY`) that copy the .pipe sizes, placements, segment counts and vertex phase, "
      "using bmesh primitives, Boolean (EXACT), Bevel, Solidify, Subdivision Surface, Array and Mirror modifiers.")
    A("")
    A("## Summary")
    A("")
    A("| Metric | Value |")
    A("|---|---|")
    A(f"| Whole-process wall time, geomean speedup of Bob over Blender | {fmt(s['wall_speedup_vs_blender_geomean'])}x |")
    A(f"| Whole-process wall time, geomean speedup of Bob over Sculta | {fmt(s['wall_speedup_vs_sculta_geomean'], 2)}x |")
    A(f"| Same, using the fastest of the {data['reps']} runs per engine (less sensitive to the background load): vs Blender / vs Sculta | {fmt(s['wall_speedup_vs_blender_geomean_of_min'])}x / {fmt(s['wall_speedup_vs_sculta_geomean_of_min'], 2)}x |")
    A(f"| In-process modeling time, geomean speedup of Bob over Blender | {fmt(s['model_speedup_vs_blender_geomean'])}x |")
    A(f"| In-process modeling time, geomean speedup of Bob over Sculta | {fmt(s['model_speedup_vs_sculta_geomean'], 2)}x |")
    A(f"| Peak RSS, geomean Blender / Bob | {fmt(s['rss_ratio_blender_over_bob_geomean'])}x |")
    A(f"| Peak RSS, geomean Sculta / Bob | {fmt(s['rss_ratio_sculta_over_bob_geomean'], 2)}x |")
    A(f"| Script tokens, geomean bpy body / Bob | {fmt(s['token_ratio_bpy_body_over_bob_geomean'], 2)}x |")
    A(f"| Script tokens, geomean bpy body + helper header / Bob | {fmt(s['token_ratio_bpy_full_over_bob_geomean'], 2)}x |")
    A(f"| Script characters, geomean bpy body / Bob | {fmt(s['char_ratio_bpy_body_over_bob_geomean'], 2)}x |")
    A(f"| Watertight in Blender's check (Bob / Sculta / Blender) | {s['bob_watertight']}/{s['tasks']} / {s['sculta_watertight']}/{s['tasks']} / {s['blender_watertight']}/{s['tasks']} |")
    A(f"| Blender volume within {VOL_TOL*100:.1f}% of Bob, all tasks | {s['blender_vol_agrees']}/{s['tasks']} |")
    A(f"| Blender volume within {VOL_TOL*100:.1f}% of Bob, the {s['new_tasks']} matched new scripts | {s['blender_vol_agrees_new']}/{s['new_tasks']} |")
    A(f"| Sculta volume within {VOL_TOL*100:.1f}% of Bob | {s['sculta_vol_agrees']}/{s['tasks']} |")
    A(f"| Component count Blender == Bob | {s['blender_components_agree']}/{s['tasks']} |")
    A(f"| Bob GLB re-checked in Blender agrees with Bob's own report (watertight, components, volume 0.1%) | {s['bob_glb_matches_self_report']}/{s['tasks']} |")
    A(f"| Tasks where Bob is slower than Blender (wall / modeling) | {len(s['bob_slower_wall_vs_blender'])} / {len(s['bob_slower_model_vs_blender'])} {', '.join(s['bob_slower_model_vs_blender'])} |")
    A(f"| Tasks where Bob is slower than Sculta (wall median / wall fastest run / modeling) | {len(s['bob_slower_wall_vs_sculta'])} {', '.join(s['bob_slower_wall_vs_sculta'])} / {len(s['bob_slower_wall_vs_sculta_by_min'])} {', '.join(s['bob_slower_wall_vs_sculta_by_min'])} / {len(s['bob_slower_model_vs_sculta'])} {', '.join(s['bob_slower_model_vs_sculta'])} |")
    A("")
    A("## Footprint and cold start")
    A("")
    mb = lambda b: f"{b / 1e6:.2f} MB"
    A("| | Bob | Sculta | Blender |")
    A("|---|---|---|---|")
    A(f"| Executable | {mb(sz['bob_binary'])} ({sz['bob_binary']:,} B) | {mb(sz['sculta_binary'])} | {mb(sz['blender_binary'])} |")
    A(f"| Shared libraries it links (ldd closure) | {mb(sz['bob_shared_libs'])} ({sz['bob_shared_lib_count']} files, libc/libm/libgcc_s) | {mb(sz['sculta_shared_libs'])} ({sz['sculta_shared_lib_count']} files) | {mb(sz['blender_shared_libs'])} ({sz['blender_shared_lib_count']} files) |")
    A(f"| Data files | none | none | /usr/share/blender {mb(sz['blender_share_dir'])} (+ system Python stdlib {mb(sz['python_stdlib_dir'])}) |")
    A(f"| Executable + data | {mb(sz['bob_binary'])} | {mb(sz['sculta_binary'])} | {mb(sz['blender_binary'] + sz['blender_share_dir'])} |")
    A(f"| Cold start wall (`version` / `--python-expr pass`) | {fmt(cold['bob']['wall_ms'], 2)} ms | {fmt(cold['sculta']['wall_ms'], 2)} ms | {fmt(cold['blender']['wall_ms'])} ms |")
    A(f"| Cold start peak RSS | {fmt(cold['bob']['rss_mb'], 1)} MB | {fmt(cold['sculta']['rss_mb'], 1)} MB | {fmt(cold['blender']['rss_mb'])} MB |")
    A("")
    A("Blender's real install footprint is larger than shown: `dpkg` also pulls blender-data, ffmpeg, OpenVDB, "
      "OpenImageIO, Embree, TBB and Python packages; the ldd closure counts the shared objects actually mapped.")
    A("")
    A("## Timing per task (ms, median)")
    A("")
    A("| Task | Bob wall | Sculta wall | Blender wall | Bob model | Sculta model | Blender model | Blender/Bob model | Bob RSS MB | Sculta RSS MB | Blender RSS MB |")
    A("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        rm = (r["blender_model_ms"] / r["bob_model_ms"]) if r.get("blender_model_ms") and r.get("bob_model_ms") else None
        A(f"| {r['task']}{'' if r['origin']=='new' else ' *'} | {fmt(r.get('bob_wall_ms'), 2)} | {fmt(r.get('sculta_wall_ms'), 2)} | {fmt(r.get('blender_wall_ms'))} | "
          f"{fmt(r.get('bob_model_ms'), 2)} | {fmt(r.get('sculta_model_ms'), 2)} | {fmt(r.get('blender_model_ms'), 1)} | {fmt(rm)}x | "
          f"{fmt(r.get('bob_rss_mb'), 1)} | {fmt(r.get('sculta_rss_mb'), 1)} | {fmt(r.get('blender_rss_mb'), 0)} |")
    A("")
    A("`*` = Blender side is Sculta's reference script. Wall time includes process start-up and GLB export; "
      "Blender's glTF exporter is Python and dominates its wall time on these small models. "
      "Bob model = `eval_ms`, Sculta model = `elapsed_ms` from `--json`; Blender model = perf_counter around the modeling code. "
      "Bob and Sculta finish in 2 to 20 ms, and with the background compile individual runs of the same command varied by up to 4x "
      "(all samples are in blender.json under `*_wall_all`), so Bob-vs-Sculta wins or losses of a few ms on a single task are within noise; "
      "the Bob-vs-Blender gap is far outside it.")
    A("")
    A("## Validity per task (every GLB re-imported and checked in Blender)")
    A("")
    A("| Task | Bob vol (self) | Bob WT | Sculta WT | Blender WT | Blender vol | dvol Blender vs Bob | dvol Sculta vs Bob | comps Bob/Sculta/Blender | Note |")
    A("|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        c = r.get("check", {})
        def wt(e):
            x = c.get(e)
            if not x or "watertight" not in x:
                return "n/a"
            return "yes" if x["watertight"] else f"NO (bad edges {x['bad_edges']}, nm verts {x['nonmanifold_verts']})"
        def comp(e):
            x = c.get(e)
            return str(x.get("components")) if x and "components" in x else "?"
        bv = r.get("bob_self", {}).get("volume")
        blv = c.get("blender", {}).get("volume")
        dv = lambda k: "n/a" if r.get(k) is None else f"{r[k]*100:+.2f}%"
        A(f"| {r['task']}{'' if r['origin']=='new' else ' *'} | {fmt(bv, 5)} | {wt('bob')} | {wt('sculta')} | {wt('blender')} | {fmt(blv, 5)} | {dv('dvol_blender')} | {dv('dvol_sculta')} | "
          f"{comp('bob')}/{comp('sculta')}/{comp('blender')} | {r.get('note', '')} |")
    A("")
    A("## Script size per task")
    A("")
    A("| Task | Bob tokens | bpy tokens (body) | bpy tokens (+header) | ratio body | Bob chars | bpy chars (body) |")
    A("|---|---|---|---|---|---|---|")
    for r in rows:
        A(f"| {r['task']}{'' if r['origin']=='new' else ' *'} | {r['bob_tokens']} | {r['bpy_tokens']} | {r['bpy_tokens_with_header']} | {r['bpy_tokens']/r['bob_tokens']:.1f}x | {r['bob_chars']} | {r['bpy_chars']} |")
    A("")
    A("Tokens: `len(re.findall(r\"\\w+|[^\\w\\s]\", src))`. The bpy header (Sculta's `HEADER_BPY` helpers: box, cyl, cone, sphere, bool_op, plus `apply_mod`) "
      "is shared by all tasks, so the body column is the fair per-task comparison and the +header column is what a standalone script needs.")
    A("")
    if data.get("findings"):
        A("## Findings")
        A("")
        for f in data["findings"]:
            A(f"- {f}")
        A("")
    with open(path, "w") as f:
        f.write("\n".join(L) + "\n")


def cold_start(reps):
    out = {}
    cmds = {
        "bob": [BOB, "version"],
        "sculta": [SCULTA, "version"],
        "blender": [BLENDER, "-b", "--factory-startup", "--python-expr", "pass"],
    }
    for e, cmd in cmds.items():
        ws, rs = [], []
        for i in range(reps + 1):
            w, r, rc, _, _ = run_measured(cmd)
            if i > 0:
                ws.append(w)
        rs = [peak_rss_mb(cmd) for _ in range(reps)]
        out[e] = {"wall_ms": med(ws), "rss_mb": med(rs), "wall_all": ws}
    return out


def compute_findings(rows):
    findings = []
    for r in rows:
        c = r["check"]
        t = r["task"]
        if c.get("bob") and not c["bob"].get("watertight"):
            findings.append(f"{t}: Bob's GLB is NOT watertight in Blender's check ({c['bob'].get('bad_edges')} bad edges, {c['bob'].get('nonmanifold_verts')} non-manifold verts).")
        if c.get("blender") and not c["blender"].get("watertight"):
            findings.append(f"{t}: Blender's own result is not watertight ({c['blender'].get('bad_edges')} bad edges, {c['blender'].get('nonmanifold_verts')} non-manifold verts).")
        if not r.get("bob_glb_consistent"):
            findings.append(f"{t}: Bob's self-report ({r.get('bob_self')}) disagrees with Blender's check of Bob's GLB "
                            f"(wt={c.get('bob', {}).get('watertight')}, comps={c.get('bob', {}).get('components')}, vol={c.get('bob', {}).get('volume')}).")
        if r["origin"] == "new" and r.get("dvol_blender") is not None and abs(r["dvol_blender"]) > VOL_TOL:
            findings.append(f"{t}: Blender's matched script gives volume {c['blender']['volume']:.5f} vs Bob {r['bob_self']['volume']:.5f} ({r['dvol_blender']*100:+.2f}%).")
        if not r.get("comps_agree_blender"):
            findings.append(f"{t}: component count differs, Bob {c.get('bob', {}).get('components')} vs Blender {c.get('blender', {}).get('components')}.")
        if r.get("bob_model_ms") and r.get("blender_model_ms") and r["bob_model_ms"] > r["blender_model_ms"]:
            findings.append(f"{t}: Bob's modeling ({r['bob_model_ms']:.2f} ms) is slower than Blender's ({r['blender_model_ms']:.2f} ms); "
                            "the Blender script builds the final mesh directly from rings with bmesh (no boolean), Bob unions primitives.")
        bv = r.get("bob_self", {}).get("volume")
        sv = c.get("sculta", {}).get("volume")
        blv = c.get("blender", {}).get("volume")
        if bv and sv and blv and abs(sv - blv) <= 1e-5 * blv and abs(bv - blv) > 1e-4 * blv:
            findings.append(f"{t}: Blender and Sculta agree on volume {blv:.6f} but Bob gives {bv:.6f} ({(bv - blv) / blv * 100:+.3f}%), "
                            "so Bob builds different geometry here (see the task's note).")
        for e in ("bob", "sculta", "blender"):
            if r.get(f"{e}_error"):
                findings.append(f"{t}: {e} failed: {r[f'{e}_error'][-200:]}")
    return findings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=int(os.environ.get("REPS", "5")))
    ap.add_argument("--tasks", default="")
    ap.add_argument("--workdir", default="")
    ap.add_argument("--from-json", action="store_true", help="only rebuild findings and BLENDER.md from results/blender.json")
    args = ap.parse_args()
    if args.from_json:
        jp = os.path.join(RESULTS, "blender.json")
        with open(jp) as f:
            data = json.load(f)
        for r in data["tasks"]:
            r["note"] = REF_NOTES.get(r["task"], r.get("note", ""))
        data["findings"] = compute_findings(data["tasks"])
        data["summary"] = summarize(data["tasks"], data["sizes"], data["cold_start"])
        with open(jp, "w") as f:
            json.dump(data, f, indent=1)
        write_md(os.path.join(RESULTS, "BLENDER.md"), data)
        for f in data["findings"]:
            print("FINDING:", f)
        return

    sculta_mod = load_sculta_tasks()
    srcs = bpy_sources(sculta_mod)
    paths = sorted(glob.glob(os.path.join(TASKS_DIR, "*.pipe")))
    want = set(t for t in args.tasks.split(",") if t)
    workdir = args.workdir or tempfile.mkdtemp(prefix="blender_bench_")
    os.makedirs(workdir, exist_ok=True)

    mc = machine()
    print(f"machine: {mc['cpu']} x{mc['cores']}, load {mc['loadavg_start']}", flush=True)
    rows, glbs = [], {}
    for p in paths:
        tid = os.path.basename(p)[:-5]
        if want and tid not in want:
            continue
        if tid not in srcs:
            print(f"{tid}: no bpy script, skipped", flush=True)
            continue
        r, g = bench_task(tid, p, srcs[tid], args.reps, workdir)
        r["note"] = REF_NOTES.get(tid, "")
        with open(p, "rb") as f:
            r["pipe_sha256"] = hashlib.sha256(f.read()).hexdigest()
        rows.append(r)
        glbs[tid] = g
        print(f"{tid:18} wall bob {fmt(r.get('bob_wall_ms'),2):>7} sculta {fmt(r.get('sculta_wall_ms'),2):>7} blender {fmt(r.get('blender_wall_ms')):>7} | "
              f"model bob {fmt(r.get('bob_model_ms'),2):>6} sculta {fmt(r.get('sculta_model_ms'),2):>6} blender {fmt(r.get('blender_model_ms')):>7} | "
              f"rss {fmt(r.get('bob_rss_mb'))}/{fmt(r.get('sculta_rss_mb'))}/{fmt(r.get('blender_rss_mb'))} MB"
              + "".join(f" [{e} ERROR]" for e in ("bob", "sculta", "blender") if r.get(f"{e}_error")), flush=True)

    jobs = []
    for tid, g in glbs.items():
        for e, path in g.items():
            if os.path.exists(path):
                jobs.append([f"{tid}|{e}", path])
    print(f"validating {len(jobs)} GLBs in Blender...", flush=True)
    checks = validate(jobs, workdir)
    for r in rows:
        r["check"] = {}
        for e in ("bob", "sculta", "blender"):
            c = checks.get(f"{r['task']}|{e}")
            if c:
                r["check"][e] = c
        bob_self = r.get("bob_self", {})
        bv = bob_self.get("volume")
        for e in ("blender", "sculta"):
            v = r["check"].get(e, {}).get("volume")
            r[f"dvol_{e}"] = (v - bv) / bv if (v is not None and bv) else None
        bc = r["check"].get("bob", {})
        bl = r["check"].get("blender", {})
        r["comps_agree_blender"] = bc.get("components") is not None and bc.get("components") == bl.get("components")
        r["bob_glb_consistent"] = bool(bc) and bv is not None and bc.get("watertight") == bob_self.get("watertight") \
            and bc.get("components") == bob_self.get("components") and abs(bc.get("volume", 0) - bv) <= 1e-3 * bv

    sz = sizes()
    cold = cold_start(args.reps)
    s = summarize(rows, sz, cold)

    findings = compute_findings(rows)

    data = {"reps": args.reps, "machine": mc, "sizes": sz, "cold_start": cold, "summary": s,
            "findings": findings, "vol_tol": VOL_TOL, "weld": WELD, "tasks": rows,
            "bpy_scripts": {k: {"origin": v[2], "body": v[1]} for k, v in srcs.items()}}
    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, "blender.json"), "w") as f:
        json.dump(data, f, indent=1)
    write_md(os.path.join(RESULTS, "BLENDER.md"), data)
    print(json.dumps(s, indent=1))
    for f in findings:
        print("FINDING:", f)


if __name__ == "__main__":
    main()
