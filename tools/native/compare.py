#!/usr/bin/env python3
"""Whether a program of Bob for another system gives what the Linux file gives, byte for byte.

    BOB=dist/bob-linux-x86_64 python3 tools/native/compare.py make same.json      on Linux
    BOB=target/bob-windows-x86_64.exe python3 tools/native/compare.py check same.json

For every case, task and example that is the report and the exported GLB and OBJ, without the times; then two small
pictures, traced on the processor."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
BOB = os.path.abspath(os.environ.get("BOB", "bazel-bin/bob"))
PICTURES = ("examples/table_lamp.pipe", "examples/teapot.pipe")


def scripts():
    found = [p for top, of in (("bench/cases", "*.pipe"), ("bench/tasks", "**/*.pipe"), ("examples", "*.pipe")) for p in (ROOT / top).glob(of)]
    return sorted(p.relative_to(ROOT).as_posix() for p in found)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def run(args, out):
    r = subprocess.run([BOB, "eval", *args], cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
    text = (r.stdout + r.stderr).decode("utf-8", "replace").replace("\r\n", "\n")
    text = text.replace(json.dumps(str(out))[1:-1], "OUT").replace(str(out), "OUT")
    text = re.sub(r'"(elapsed|eval)_ms":[\d.]+,?', "", text)
    # The system's words for its errors differ, not the numbers of the common ones.
    text = re.sub(r"[^:]*(\(os error \d+\))", r" \1", text)
    return [r.returncode, text, digest(out)]


def export(script):
    with tempfile.TemporaryDirectory() as d:
        return [run(["--full", "--scene", "--out", str(out), script], out) for out in (Path(d, "o.glb"), Path(d, "o.obj"))]


def picture(script):
    with tempfile.TemporaryDirectory() as d:
        out = Path(d, "o.png")
        # Builds with Metal or CUDA trace on the graphics card unless told not to.
        cpu = ["--cpu"] if b"--cpu" in subprocess.run([BOB, "--help"], capture_output=True).stdout else []
        r = subprocess.run([BOB, "eval", "-q", "--render", str(out), "--size", "160x120", "--spp", "8", *cpu, script],
                           cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
        if r.returncode:
            sys.exit(script + ": " + r.stderr.decode("utf-8", "replace"))
        return [digest(out)]


def results():
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        names = scripts()
        out = dict(zip(names, pool.map(export, names)))
    for name in PICTURES:
        out["picture of " + name] = picture(name)
    return out


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("make", "check"):
        sys.exit(__doc__)
    got = results()
    if sys.argv[1] == "make":
        Path(sys.argv[2]).write_text(json.dumps(got), encoding="utf-8")
        print("%d results" % len(got))
        return
    want = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    bad = [name for name in want if got.get(name) != want[name]]
    for name in bad:
        print("DIFFERENT", name)
        for a, b in zip(want[name], got.get(name) or []):
            if a != b:
                print("   ", str(a)[:300], "\n   ", str(b)[:300])
    print("same: %d of %d" % (len(want) - len(bad), len(want)))
    sys.exit(bool(bad) or set(got) != set(want))


if __name__ == "__main__":
    main()
