#!/usr/bin/env python3
"""Batch runs and --set: `bob eval a.pipe b.pipe --out-dir DIR`, `--variant`, `--set name=value`.

A batch must give each script the same GLB and the same report as a run of its own, one JSON
line each, and go on past a failing script.

  BOB=bazel-bin/bob python3 bench/test_batch.py
"""
import glob
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOB = os.path.abspath(os.environ.get("BOB", os.path.join(ROOT, "bazel-bin", "bob")))
FAILS = []

TABLE = """w = 1.2
h = 0.72
top = "walnut"
_leg = cyl(0.03, h, z0=0)
table = box(w, 0.8, 0.04, z0=h) | add(_leg, at=[(x, y, 0) for x in (-w/2+0.1, w/2-0.1) for y in (-0.3, 0.3)])
  | mat(top)
"""


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def bob(*args, stdin=None):
    r = subprocess.run([BOB, *args], input=stdin, capture_output=True, text=True, cwd=ROOT, timeout=300)
    return r.returncode, r.stdout, r.stderr


def report(line):
    """A JSON report without what differs between runs (time, file names, batch labels)."""
    j = json.loads(line)
    for k in ("elapsed_ms", "written", "script", "set"):
        j.pop(k, None)
    return j


def test_frame_collision(d):
    # The still has the name of the second frame. Reject the later job
    # before writing even its GLB, and leave the next job runnable.
    paths = []
    for name, width, frames in [("cup", 32, 2), ("cup_0001", 16, 1), ("cup_0002", 24, 1)]:
        path = os.path.join(d, name + ".pipe")
        with open(path, "w") as f:
            f.write(f"render(size=({width},16),spp=1,frames={frames})\nb=box(1)\n")
        paths.append(path)
    for first, second in [(0, 1), (1, 0)]:
        out = tempfile.mkdtemp(dir=d)
        code, lines, _ = bob("eval", "--ext", "glb", "--ext", "png", "--out-dir", out,
                             paths[first], paths[second], paths[2])
        rows = list(map(json.loads, lines.splitlines()))
        check(code == 1 and [r["ok"] for r in rows] == [True, False, True]
              and "cup_0001.png" in rows[1].get("error", ""), "batch: a frame and a still cannot share a file")
        with open(os.path.join(out, "cup_0001.png"), "rb") as f:
            width = struct.unpack(">I", f.read(20)[16:20])[0]
        check(width == (32 if first == 0 else 16)
              and sorted(os.listdir(out)) == sorted(["cup_0001.png", "cup_0002.png", "cup_0002.glb"]
                                                    + (["cup.glb", "cup_0000.png"] if first == 0 else ["cup_0001.glb"])),
              "batch: first result survives, failed job writes nothing and next still succeeds")


def main():
    d = tempfile.mkdtemp(prefix="bob_batch_test_")
    try:
        test_frame_collision(d)
        # Every case (passing and failing) and example, in one batch and one by one.
        files = sorted(glob.glob(os.path.join("bench", "cases", "*.pipe"))) + sorted(glob.glob(os.path.join("examples", "*.pipe")))
        for sub in ("b", "v", "x"):  # --out-dir writes into a folder that exists
            os.mkdir(os.path.join(d, sub))
        code, out, _ = bob("eval", "--scene", "--out-dir", os.path.join(d, "b"), *files)
        lines = out.splitlines()
        check(code == 1 and len(lines) == len(files), "batch: one line per script, exit 1 when any fails (%d lines)" % len(lines))
        check([json.loads(x)["script"] for x in lines] == files, "batch: lines name their scripts, in order")
        same, diffs = 0, []
        for f, line in zip(files, lines):
            stem = os.path.splitext(os.path.basename(f))[0]
            one = os.path.join(d, stem + ".glb")
            c1, o1, e1 = bob("eval", "--json", "--scene", "--out", one, f)
            rep1 = report(o1) if o1.strip() else {"ok": False, "error": e1.strip()[len("error: "):]}
            glb = os.path.join(d, "b", stem + ".glb")
            ok = rep1 == report(line) and (c1 == 0) == json.loads(line)["ok"]
            if os.path.exists(one) or os.path.exists(glb):
                ok = ok and open(one, "rb").read() == open(glb, "rb").read()
            same += ok
            if not ok:
                diffs.append(f)
        check(not diffs, "batch: %d/%d reports and GLBs identical to single runs %s" % (same, len(files), diffs[:3]))

        # --set replaces a top-level assignment; the result equals the edited script.
        p = os.path.join(d, "table.pipe")
        open(p, "w").write(TABLE)
        edited = os.path.join(d, "edited.pipe")
        open(edited, "w").write(TABLE.replace("w = 1.2", "w = 2").replace('"walnut"', '"steel"'))
        a, b = os.path.join(d, "a.glb"), os.path.join(d, "e.glb")
        c1, o1, _ = bob("eval", "--json", "--set", "w=2", "--set", 'top="steel"', "--out", a, p)
        c2, o2, _ = bob("eval", "--json", "--out", b, edited)
        check(c1 == 0 and report(o1) == report(o2) and open(a, "rb").read() == open(b, "rb").read(),
              "--set: same report and GLB as editing the script")
        c1, o1, _ = bob("eval", "--json", "--set", 'w=1;w=2;top="steel"', p)
        check(c1 == 0 and report(o1) == report(o2), "--set: several in one, the later wins")
        c1, o1, _ = bob("eval", "--json", "--set", "depth=1", p)
        check(c1 == 1 and "no top-level" in o1, "--set: an unknown name is an error: " + o1.strip())
        c1, o1, _ = bob("eval", "--json", "--set", "w", p)
        check(c1 == 1 and "name=value" in o1, "--set: a bare name is an error")
        c1, _, e1 = bob("eval", "--set", "w=(", p)
        check(c1 == 1 and "--set w=(" in e1, "--set: a bad value names the option")

        # --variant: one run each, named <stem>_<k>, from a script on standard input too.
        code, out, _ = bob("eval", "--out-dir", os.path.join(d, "v"), "--variant", "w=0.8", "--variant", 'w=2;top="steel"',
                           "--variant", "w=0", p)
        reps = [json.loads(x) for x in out.splitlines()]
        check(code == 1 and [r["ok"] for r in reps] == [True, True, False] and reps[1]["set"] == 'w=2;top="steel"',
              "--variant: one line each, a failing one does not stop the rest")
        check(sorted(os.listdir(os.path.join(d, "v"))) == ["table_0.glb", "table_1.glb"]
              and open(os.path.join(d, "v", "table_1.glb"), "rb").read() == open(b, "rb").read(),
              "--variant: <stem>_<k>.glb, byte-identical to the edited script")
        code, out, _ = bob("eval", "--variant", "w=0.8", "--variant", "w=2", "-", stdin=TABLE)
        reps = [json.loads(x) for x in out.splitlines()]
        check(code == 0 and len(reps) == 2 and report(out.splitlines()[1])["parts"]["table"]["bbox_max"][0] == 1,
              "--variant: a script from standard input serves every variant")
        code, out, _ = bob("eval", "--out-dir", os.path.join(d, "x"), "--ext", "stl", "--ext", "obj", p, edited)
        check(code == 0 and sorted(os.listdir(os.path.join(d, "x"))) == ["edited.obj", "edited.stl", "table.obj", "table.stl"],
              "batch: --ext picks the formats")
        code, _, err = bob("eval", "--out", a, p, edited)
        check(code == 1 and "--out-dir" in err, "batch: --out is refused")
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print("%s: %d failed" % ("FAIL" if FAILS else "PASS", len(FAILS)))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
