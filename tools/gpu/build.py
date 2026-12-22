#!/usr/bin/env python3
"""Build Bob for NVIDIA and AMD cards, one program for both makers. Nothing is installed.

    python3 tools/gpu/build.py             target/bob-gpu, for 64-bit Linux, WSL included
    python3 tools/gpu/build.py windows     target/bob-gpu.exe; `linux windows` makes both
    python3 tools/gpu/build.py --standin   and libstandin.so or standin.dll, for the checks without a card

Needs Linux with rustc, clang and lld (18 or later); no card, no CUDA, no ROCm. For Windows also
`rustup target add x86_64-pc-windows-gnu`. Set CLANG to name another clang, BOB_AMD_ARCH to build for fewer
kinds of AMD card: names that are first in a line of AMD below.
"""
import importlib.util
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
METAL = HERE.parent / "metal"
OUT = ROOT / "target"

spec = importlib.util.spec_from_file_location("native", HERE.parent / "native/build.py")
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)

# Every kind of AMD card clang 18 has a name for, from Vega on: RDNA 2 is gfx103x, RDNA 3 gfx110x, RDNA 4
# gfx120x. The first of a line is compiled. The others have the same instructions, registers and faults (LLVM's
# AMDGPU.td), so their file differs in name and number alone, which bridge.rs puts in; test_gpu.py compares.
# gfx1152 and gfx1153 are of the same kind as gfx1150 there, but clang 18 does not know them. The number is
# EF_AMDGPU_MACH in LLVM's ELF.h.
AMD = [dict(gfx900=0x2c, gfx902=0x2d, gfx904=0x2e, gfx909=0x31, gfx90c=0x32), dict(gfx906=0x2f), dict(gfx908=0x30), dict(gfx90a=0x3f),
       dict(gfx942=0x4c), dict(gfx1010=0x33, gfx1011=0x34, gfx1012=0x35, gfx1013=0x42),
       dict(gfx1030=0x36, gfx1031=0x37, gfx1032=0x38, gfx1033=0x39, gfx1034=0x3e, gfx1035=0x3d, gfx1036=0x45),
       dict(gfx1100=0x41), dict(gfx1101=0x46), dict(gfx1102=0x47), dict(gfx1103=0x44), dict(gfx1150=0x43, gfx1152=0x55, gfx1153=0x58),
       dict(gfx1151=0x4a), dict(gfx1200=0x48, gfx1201=0x4e)]

FLAGS = ["-std=c++17", f"-I{HERE / 'include'}", "-O3", "-Wall", "-Wno-unknown-attributes", "-Wno-unused-function",
         "-fno-strict-aliasing", "-fno-math-errno"]
# Unrolled and copied into every caller, the patterns alone make megabytes, which the driver has to
# compile on the first run. So those two are called, and loops stay loops. The step of a path is
# called too: inlined, its lanes lost the point where they meet, and water took twice as long. Simple
# scenes gain 10 to 20 % by it, so NVIDIA cards have a set with it for those.
CARD = ["--cuda-device-only", "-nogpulib", "-nogpuinc", "-fno-unroll-loops", "-ffp-contract=fast",
        "-DCALLED=__attribute__((__noinline__)) inline", "-mllvm", "-inline-threshold=20000"]
# The sets of kernels: `CODE` in bridge.rs.
SETS = {"kernels": [], "fur": ["-DBOB_FUR"], "air": ["-DBOB_FUR", "-DBOB_AIR"]}
# Division and square root to the last bit cost several times more on a card, and no picture needs them.
NVIDIA = ["-fcuda-flush-denormals-to-zero", "-mllvm", "-nvptx-prec-divf32=0"]


def clang():
    name = os.environ.get("CLANG") or next((c for c in ("clang++-18", "clang++") if shutil.which(c)), "clang++")
    return [name]


def ptx(out, *flags, arch="sm_52"):
    """PTX for sm_52 (2014) runs on every later card: the driver compiles it for the one it finds."""
    subprocess.run([*clang(), "-x", "cuda", *FLAGS, *CARD, *flags, *NVIDIA, f"--cuda-gpu-arch={arch}", "-S",
                    HERE / "kernels.cpp", "-o", out], check=True)


def amd(arch, out, *flags):
    # Code object version 4 is read by ROCm 4.5 and everything after it.
    subprocess.run([*clang(), "-x", "hip", *FLAGS, *CARD, *flags, f"--offload-arch={arch}", "-mcode-object-version=4",
                    "-fno-hip-fp32-correctly-rounded-divide-sqrt", "--no-gpu-bundle-output",
                    HERE / "kernels.cpp", "-o", out], check=True)


def packed(data):
    """The size, then zlib data: `unpacked` in bridge.rs."""
    return struct.pack("<I", len(data)) + zlib.compress(data, 9)


def bundle(codes, out):
    """The code for every kind of card, for `object` in bridge.rs: first a list of name, number, place and end."""
    head, body = [], b""
    start = 4 + 20 * sum(len(kinds) for kinds, _ in codes)
    for kinds, code in codes:
        at, body = start + len(body), body + packed(code)
        head += [struct.pack("<8sIII", name.encode(), number, at, start + len(body)) for name, number in kinds.items()]
    out.write_bytes(struct.pack("<I", len(head)) + b"".join(head) + body)


def kernels(work, jobs):
    some = os.environ.get("BOB_AMD_ARCH", "").split()
    kinds = [k for k in AMD if not some or next(iter(k)) in some]
    with ThreadPoolExecutor(jobs) as pool:
        waits = [pool.submit(ptx, work / "inline.ptx", "-DBOB_INLINE")]
        for name, flags in SETS.items():
            waits += [pool.submit(ptx, work / f"{name}.ptx", *flags)]
            waits += [pool.submit(amd, a, work / f"{name}.{a}.o", *flags) for a in map(next, map(iter, kinds))]
        for w in waits:
            w.result()
    for name in SETS:
        bundle([(k, (work / f"{name}.{next(iter(k))}.o").read_bytes()) for k in kinds], work / f"{name}.amd")
    for path in work.glob("*.ptx"):
        path.write_bytes(packed(path.read_bytes()))


def edit(path, *changes):
    s = path.read_text(encoding="utf-8")
    for old, new in changes:
        if s.count(old) != 1:
            raise ValueError(f"{path.name}: expected once, found {s.count(old)} times: {old!r}")
        s = s.replace(old, new)
    path.write_text(s, encoding="utf-8")


def prepare(work, windows):
    """The Rust sources: Bob's modules, translated as for Metal, then a few words for GPUs."""
    sys.path.insert(0, str(METAL))
    from compat import translate
    translate(work, backend="gpu")
    for d in ("render", "cli"):
        (work / d).mkdir()
    shutil.copy(METAL / "lanes.rs", work / "render")
    shutil.copy(METAL / "frames.rs", work / "cli")
    shutil.copy(HERE / "bridge.rs", work / "render")
    shutil.copy(HERE / "select.rs", work / "render")
    for f in ("check.rs", "process.rs"):
        shutil.copy(HERE / f, work)
    shutil.copytree(HERE / "scenes", work / "scenes")
    (work / "scenes/waves.hdr").write_bytes(waves())

    # The packing of the scene is Metal's, with another name in its messages and no shader source.
    s = (METAL / "gpu.rs").read_text(encoding="utf-8")
    s, n = re.subn(r"const SOURCE: &str = concat!\(.*?\n\);", 'const SOURCE: &str = "\\\\0";', s, flags=re.S)
    if n != 1:
        raise ValueError("gpu.rs: no SOURCE")
    s = re.sub(r'"(?:[^"\\\n]|\\.)*"', lambda m: m[0].replace("Metal bridge", "GPU bridge").replace("Metal", "The GPU")
               .replace("bob-metal", "bob-gpu").replace("backend=metal", "backend=gpu"), s)
    (work / "render/gpu.rs").write_text(s, encoding="utf-8")

    edit(work / "render.rs",
         ("mod gpu;\npub use gpu::{device, program};", "mod bridge;\nmod gpu;\nmod select;\npub use gpu::program;\npub use select::{choose, devices, halves, render, wanted};"),
         ("pub fn render(sc: &Scene,", "fn render_on(sc: &Scene,"),
         ("    let metal = metal && last && moment == 0;",
          "    let metal = metal && select::can(parts, moment, last);"),
         ("        return gpu::render(",
          "        if sc.air.much > rl(0.0) {\n"
          "            let open = if rs.shutter > rl(0.0) { rs.shutter } else { rl(if sc.air.rain { 0.5 } else { 0.25 }) } / sc.air.fps;\n"
          "            let n = (sc.air.much * if sc.air.rain { 200.0 } else { 600.0 }).to_usize().min(100000);\n"
          "            let (ctx_ref, cam_ref) = (&ctx, &cam);\n"
          "            let fall = par_rows(n, 1, threads, &|k: usize| vec![drift(ctx_ref, cam_ref, k.times(1024), 0, 0, open, w, h)]);\n"
          "            ctx.fall = fall;\n        }\n        return gpu::render("),
         # Without samples, where they are: `Flake` in fall.h. The card finds their light.
         ("const KEPT: usize = 12;", "const KEPT: usize = 16;"),
         ("    // Hidden, unless something of it may look out past what hides it.\n",
          "    if spp < 1 {\n"
          "        let at = thin(at);\n"
          "        (f[8], f[9], f[10]) = (at.x, at.y, at.z);\n"
          "        (f[12], f[13]) = (gleam, rl(i.f64_in()));\n"
          "        return Some(f);\n    }\n"
          "    // Hidden, unless something of it may look out past what hides it.\n"),
         # As the tree of the triangles, Bob's own of the strands is only for measuring the light.
         ("    c.hair = Bvh::build(tris, attrs, true, &mut Vec::new());",
          "    c.hair = if c.bvh.quads.is_empty() {\n        Bvh { pairs: Vec::new(), quads: Vec::new(), root: (0, 0), tris, attrs, hair: true }\n"
          "    } else {\n        Bvh::build(tris, attrs, true, &mut Vec::new())\n    };"))
    edit(work / "cli.rs",
         ("    let nset = o.sets.len();\n    let mut r = Ok(());\n",
          "    if o.metal && exts.iter().any(|e| e == \"png\") {\n        if let Some(r) = render::halves(&scripts) {\n            return r;\n        }\n    }\n"
          "    let nset = o.sets.len();\n    let mut r = Ok(());\n"),
         ("Opts { metal: true,", "Opts { metal: render::wanted(),"),
         ('                    "metal" | "gpu" => true,\n                    "cpu" => false,\n                    _ => return Err(st("--device expects metal or cpu")),',
          '                    "gpu" => { render::choose("")?; true }\n                    "cpu" => false,\n                    n => { render::choose(n)?; true }'),
         ('            "--gpu" => o.metal = true,', '            "--gpu" => { o.metal = true; render::choose("")?; }'),
         ("render and eval accept --gpu (default) or --cpu",
          "render and eval accept --gpu (the default when there is a card), --device N or --cpu"),
         ('            say(&format!("metal  {} (ray tracing)\\n", render::device()?));', "            say(&render::devices());"),
         ('        _ if is(&args[1], "devices") => {', '        _ if is(&args[1], "check") => crate::check::run(&args[2..], VERSION, PROJECT_URL),\n        _ if is(&args[1], "devices") => {'))
    edit(work / "main.rs", ("mod anim;", "mod anim;\nmod check;\nmod process;"))
    edit(work / "export.rs", ("fn crc_table()", "pub fn crc_table()"), ("fn crc(", "pub fn crc("))
    native.host(work)
    if windows:
        native.words(work)
        native.windows(work)


def main():
    systems = [a for a in sys.argv[1:] if a != "--standin"] or ["linux"]
    if not set(systems) <= {"linux", "windows"}:
        sys.exit(__doc__)
    if not sys.platform.startswith("linux"):
        sys.exit("Run this build on Linux (on Windows, inside WSL).")
    for tool in ("rustc", *clang()):
        if not shutil.which(tool):
            sys.exit(f"Missing {tool}. See tools/gpu/README.md.")
    jobs = int(os.environ.get("JOBS", 0)) or os.cpu_count() or 1
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="gpu-", dir=OUT) as tmp:
        work = Path(tmp)
        for system in systems:
            (work / system).mkdir()
            prepare(work / system, system == "windows")
        kernels(work, jobs)
        for system in systems:
            for f in [*work.glob("*.ptx"), *work.glob("*.amd")]:
                shutil.copy(f, work / system / "render")
            target, program, driver = native.TARGETS[system][0], OUT / "bob-gpu", OUT / "libstandin.so"
            if system == "windows":
                program, driver = OUT / "bob-gpu.exe", OUT / "standin.dll"
            if "--standin" in sys.argv:
                standin(work, target, driver)
            native.compile(work / system, target, program)
            print(f"Built {program}, {program.stat().st_size} bytes")


def waves():
    """The normal map of scenes/flag.pipe, as a Radiance .hdr."""
    line = [math.cos(math.pi * i / 4) * 0.35 for i in range(16)]
    long = [[math.sqrt(1 + x * x + y * y) for x in line] for y in line]
    return b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 16 +X 16\n" + bytes(
        v for j, y in enumerate(line) for i, x in enumerate(line) for v in (*(int((c / long[j][i] + 1) * 128) for c in (-x, -y, 0.99)), 128))


def standin(work, target, out):
    """The library in place of a driver, see standin.rs."""
    objects = []
    for name, flags in SETS.items():
        objects += [work / f"standin.{name}.o"]
        subprocess.run([*clang(), f"--target={target.replace('pc-windows-gnu', 'w64-mingw32')}", *FLAGS, "-DCALLED=inline", "-fPIC", f"-DSTANDIN=standin_{name}", *flags,
                        *os.environ.get("BOB_STANDIN_FLAGS", "").split(), "-c", HERE / "standin.cpp", "-o", objects[-1]], check=True)
    shutil.copy(HERE / "standin.rs", work / "main.rs")
    native.compile(work, target, out, "--crate-type=cdylib", *(f"-Clink-arg={o}" for o in objects), "-lm")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"GPU build failed: {error}")
