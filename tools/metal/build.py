#!/usr/bin/env python3
"""Build a standalone Apple Silicon Bob that renders with Metal. Nothing is installed."""
import importlib.util
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

from compat import translate

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = ROOT / "target" / "bob-metal"


def prepare(work):
    # All edits apply to temporary Rust files. Bob's Rattle inputs and its
    # Bazel build, proofs and release binary are never modified.
    translate(work)
    # Keep the integration points visible together. Fail on context drift.
    for patch in ("dispatch.patch", "frames.patch", "view.patch"):
        subprocess.run(["patch", "-p0", "-f", "-F0", "-s", "-i", HERE / patch],
                       cwd=work, check=True)
    (work / "cli").symlink_to(HERE, target_is_directory=True)
    (work / "render").symlink_to(HERE, target_is_directory=True)
    # Without --gpu, what Metal can't do is rendered on the CPU (auto.rs).
    cli = (work / "cli.rs").read_text(encoding="utf-8")
    cli, n = re.subn(r'(?:    if o\.metal && [^\n]+\{\n        return Err\(st\("Metal does not support[^\n]+\n    \}\n)+',
                     "    if o.metal {\n        auto::check(sc)?;\n    }\n", cli)
    edits = [("mod frames;\n", "mod auto;\nmod frames;\n"),
             ("render::device()?));", 'render::device().map_or_else(|e| e, |d| d + " (ray tracing)")));'),
             ('metal  {} (ray tracing)', 'metal  {}'),
             ('"--gpu" => o.metal = true,', '"--gpu" => o.metal = auto::ask(),'),
             ('"metal" | "gpu" => true,', '"metal" | "gpu" => auto::ask(),'),
             ("    render::render(sc, &all, o.metal, &|| rl(start.elapsed().as_secs_f64()) * 1000.0, sum, moment, last, held)\n",
              "    let mut on = |metal| render::render(sc, &all, metal, &|| rl(start.elapsed().as_secs_f64()) * 1000.0, sum, moment, last, held);\n"
              "    let metal = o.metal && auto::metal(sc);\n"
              "    match on(metal) {\n        Err(e) if metal && auto::instead(&e) => on(false),\n        image => image,\n    }\n")]
    for old, new in edits:
        if n != 1 or cli.count(old) != 1:
            raise ValueError(f"cli.rs: expected once: {old!r}")
        cli = cli.replace(old, new)
    (work / "cli.rs").write_text(cli, encoding="utf-8")


def objects(work):
    """The two files in Objective-C, and what rustc needs to know to link them."""
    # Metal source stays embedded for runtime compilation, so a separate
    # download of Xcode's offline shader compiler isn't required.
    for name in ("Bridge", "View"):
        subprocess.run(["xcrun", "clang", "-O3", "-Wall", "-fobjc-arc", "-arch", "arm64",
                        "-mmacosx-version-min=13.0", "-c", HERE / f"{name}.m", "-o", f"{name}.o"],
                       cwd=work, check=True)
    # Clang's runtime supplies the @available check in Bridge.m. Some
    # rustc versions pass -nodefaultlibs and omit it at link time.
    runtime = subprocess.check_output(
        ["xcrun", "clang", "-print-file-name=libclang_rt.osx.a"], text=True).strip()
    return ["-C", "link-arg=Bridge.o", "-C", "link-arg=View.o", "-C", f"link-arg={runtime}",
            "-l", "framework=Foundation", "-l", "framework=Metal", "-l", "framework=Cocoa",
            "-l", "framework=QuartzCore", "-l", "objc"]


def main():
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        sys.exit("Run this build on an Apple Silicon Mac with a native arm64 Python.")
    for tool in ("rustc", "xcrun", "patch"):
        if not shutil.which(tool):
            sys.exit(f"Missing {tool}. See tools/metal/README.md for prerequisites.")
    # The rest is shared with the builds for other systems.
    spec = importlib.util.spec_from_file_location("native", HERE.parent / "native/build.py")
    native = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(native)
    native.build("macos", OUT)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Metal build failed: {error}")
