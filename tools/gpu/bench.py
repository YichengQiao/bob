#!/usr/bin/env python3
"""How fast is Bob on the graphics card of this machine, next to Bob on the CPU and Blender's Cycles on the same card?

    python3 tools/gpu/bench.py [SCENE..]    SCENE is cup, interior or still

BLENDER names Blender's program, CYCLES_DEVICE=OPTIX another way to use the card, BOB another bob-gpu than the one in
target/. Two of the scenes need pictures that bench/photoreal/fetch_hdr.sh gets. Needs Linux and Python 3.8.
Whether the pictures are right is what `bob-gpu check` tests.
"""
import json
import math
import os
import platform
import re
import statistics
import subprocess
import sys
import time
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BOB = Path(os.environ.get("BOB", ROOT / "target/bob-gpu")).resolve()
EQUAL = ROOT / "docs/render_compare/equal_time"
failures = []


def say(text):
    print(text, flush=True)


def run(command, limit=240, **more):
    start = time.time()
    try:
        p = subprocess.run([str(c) for c in command], capture_output=True, text=True, timeout=limit, **more)
        out, code = p.stdout + p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        out, code = (e.stdout or b"").decode() + f"\nstopped after {limit} s", 1
    except OSError as e:
        out, code = str(e), 1
    if code:
        raise RuntimeError(" / ".join(out.strip().splitlines()[-4:])[:600] or f"ended with {code}")
    return out, time.time() - start


def pixels(path):
    """The colours of a PNG with 8 bits, three bytes a pixel."""
    data, at, body = path.read_bytes(), 8, b""
    while at < len(data):
        n, kind = int.from_bytes(data[at:at + 4], "big"), data[at + 4:at + 8]
        if kind == b"IHDR":
            w, h, deep = int.from_bytes(data[at + 8:at + 12], "big"), int.from_bytes(data[at + 12:at + 16], "big"), {2: 3, 6: 4}[data[at + 17]]
        body += data[at + 8:at + 8 + n] if kind == b"IDAT" else b""
        at += n + 12
    raw, old, out = zlib.decompress(body), bytearray(w * deep), bytearray()
    for y in range(h):
        first = y * (w * deep + 1)
        how, row = raw[first], bytearray(raw[first + 1:first + 1 + w * deep])
        for i in range(len(row)) if how else ():
            a, b = row[i - deep] if i >= deep else 0, old[i]
            if how == 4:
                c = old[i - deep] if i >= deep else 0
                p = a + b - c
                b = min((abs(p - a), 0, a), (abs(p - b), 1, b), (abs(p - c), 2, c))[2]
            row[i] = (row[i] + (a if how == 1 else (a + b) // 2 if how == 3 else b)) & 255
        out += row if deep == 3 else bytes(x for i, x in enumerate(row) if i % 4 < 3)
        old = row
    return w, h, bytes(out)


def rmse(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)) / len(a))


def bob(script, out, how, *options):
    """Renders a picture. What Bob says of it, the time of the render and that of the whole program, in seconds."""
    text, took = run([BOB, "render", *how, *options, "--out", out, script], cwd=script.parent)
    line = next(l for l in text.splitlines() if l.startswith("render "))
    return line, sum(float(x) for x in re.findall(r"=([\d.]+)ms", line)) / 1000, took


def cards():
    out = run([BOB, "devices"], 60)[0]
    say(out.strip())
    return re.findall(r"^(\d+) +(.*?)(  used by --gpu)?$", out, re.M)


def bench(card, name, names, tmp):
    """Medians of three runs after one to warm up. Noise is the difference from the program's own picture with 8 times the samples."""
    size, spp = (1280, 720), 128
    blender = os.environ.get("BLENDER", "blender")
    cycles = os.environ.get("CYCLES_DEVICE") or ("HIP" if name.startswith("AMD") else "CUDA")
    try:
        say(run([blender, "--version"], 60)[0].splitlines()[0] + f", Cycles with {cycles}")
    except (RuntimeError, IndexError) as e:
        blender = ""
        say(f"no Blender (set BLENDER to its program): {e}")
    say(f"-- {size[0]}x{size[1]}, {spp} samples, 8 bounces, no denoiser, no adaptive sampling, the same triangles, lights and camera")
    say(f"{'':10}{'':12}{'render':>9}{'whole':>9}   noise (of 255)")
    for scene in names:
        script = tmp / f"{scene}.pipe"
        text = (EQUAL / f"{scene}.pipe").read_text()
        config = json.loads((EQUAL / f"{scene}.json").read_text())
        hdr = config["world"].get("hdri")
        if hdr:
            found = EQUAL / hdr
            if not found.is_file():
                say(f"{scene}: left out, {Path(hdr).name} is not here (bench/photoreal/fetch_hdr.sh)")
                continue
            text, config["world"]["hdri"] = text.replace(hdr, str(found.resolve())), str(found.resolve())
        config.update(size=size, glb=str(tmp / f"{scene}.glb"))
        (tmp / f"{scene}.json").write_text(json.dumps(config))

        def ours(how, n, seed=1):
            script.write_text(re.sub(r"spp=\d+(.*)threads=4\)", rf"spp={n}\1denoise=false, seed={seed})", text))
            _, took, whole = bob(script, tmp / "b.png", how, "--size", "%dx%d" % size)
            return took, whole, pixels(tmp / "b.png")[2] if n != spp or seed > 1 else None

        def theirs(how, n, seed=1):
            out, whole = run([blender, "-b", "--factory-startup", "--python-exit-code", "1", "--python", EQUAL / "cycles_scene.py", "--",
                              tmp / f"{scene}.json", tmp / "c.png", "spp", n, "0", seed], env={**os.environ, "CYCLES_DEVICE": how})
            return float(re.search(r"RENDER_SECONDS=([\d.]+)", out)[1]), whole, pixels(tmp / "c.png")[2] if n != spp or seed > 1 else None

        for who, make, how in (("Bob, card", ours, ["--device", card]), ("Cycles", theirs, cycles), ("Bob, CPU", ours, ["--cpu"])):
            try:
                if who == "Bob, CPU":
                    took, whole, _ = make(how, spp // 8)
                    say(f"{scene:10}{who:12}{took * 8:8.2f}s{'':10}   {len(os.sched_getaffinity(0))} cores; from {spp // 8} samples")
                    continue
                if make is theirs and not blender:
                    continue
                if make is theirs:
                    run([BOB, "eval", "--scene", "--out", tmp / f"{scene}.glb", script], cwd=tmp)
                make(how, spp)
                times = [make(how, spp, seed) for seed in (2, 3, 4)]
                far = make(how, spp * 8, 9)[2]
                say(f"{scene:10}{who:12}{statistics.median(t[0] for t in times):8.2f}s{statistics.median(t[1] for t in times):8.2f}s"
                    f"   {statistics.median(rmse(t[2], far) for t in times):.2f}")
            except (RuntimeError, StopIteration, OSError, TypeError) as e:
                failures.append(f"{scene}: {who}: {e!r}")


def main():
    words = sys.argv[1:]
    if not set(words) <= {"cup", "interior", "still"}:
        sys.exit(__doc__)
    say(f"{platform.platform()}, {len(os.sched_getaffinity(0))} cores")
    try:
        found = [(card, name) for card, name, best in cards() if best]
        if not found:
            failures.append("no usable card, see the lines above")
        with TemporaryDirectory() as tmp:
            for card, name in found:
                bench(card, name, words or ["still", "cup", "interior"], Path(tmp))
    except (RuntimeError, OSError) as e:
        failures.append(repr(e))
    for f in failures:
        say(f"FAILURE {f}")
    sys.exit(bool(failures))


if __name__ == "__main__":
    main()
