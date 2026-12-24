#!/usr/bin/env python3
"""Build the original Bob sources with an external Apple Silicon Rattle toolchain."""
import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "target/bob-macos"


class BuildError(Exception):
    pass


def check(binary):
    subprocess.run(["codesign", "--verify", binary], check=True)
    subprocess.run([binary, "version"], check=True, timeout=10)
    # Both operations have failed under Rosetta (#34). Check topology and
    # bound the cut test so a regression cannot hang the build.
    script = binary.with_suffix(".pipe")
    for operation, genus in [("bevel(vertical, 0.3, segs=6)", 0),
                             ("cut(cyl(0.5, 0.6, segs=64))", 1)]:
        script.write_text(f"p = box(4,2,0.4) | {operation}\n")
        try:
            data = subprocess.check_output([binary, "eval", "--full", script], timeout=15)
        except subprocess.TimeoutExpired:
            raise BuildError(f"Smoke test hung: {operation}")
        except subprocess.CalledProcessError as error:
            raise BuildError(f"Smoke test failed: {operation} (exit {error.returncode})")
        try:
            part = json.loads(data)["parts"]["p"]
            watertight = part["watertight"]
            components = part["components"]
            holes = part["genus"]
            if type(watertight) is not bool or type(components) is not int or type(holes) is not int:
                raise TypeError("Invalid topology field type")
        except (ValueError, KeyError, TypeError):
            raise BuildError(f"Unreadable eval --full output for {operation}: {data[:200]!r}")
        if not watertight or components != 1 or holes != genus:
            raise BuildError(f"Unexpected geometry for {operation}: {part}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path, help="Apple Silicon Rattle checkout")
    args = parser.parse_args()
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        parser.error("Run with a native arm64 Python on an Apple Silicon Mac.")
    checkout = args.checkout.resolve()
    compiler = checkout / "build/rattle"
    library = checkout / "rattle/library"
    if not compiler.is_file() or not (library / "std/src/lib.rt").is_file():
        parser.error("Expected build/rattle and rattle/library. See tools/macos/README.md.")

    OUTPUT.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent) as tmp:
        binary = Path(tmp) / "bob"
        subprocess.run([
            compiler, "build", "--unproved", "--target", "arm64-macos",
            "-O3", "--whole-program", "--no-fallback",
            "--threads", str(os.cpu_count() or 2),
            "--crate-name", "bob", "--output", binary,
            "--library-crates", "core,os,access,heap,global,alloc,std",
            f"core={library}/core/src/lib.rt",
            f"os={library}/os/src/lib.rt,core",
            f"global={library}/global/src/lib.rt,core",
            f"access={library}/access/src/lib.rt,core,os",
            f"alloc={library}/alloc/src/lib.rt,core,global",
            f"heap={library}/heap/src/lib.rt,core,os,access,alloc",
            f"std={library}/std/src/lib.rt,core,os,access,heap,global,alloc",
            f"kernel={ROOT}/kernel/src/lib.rt,core,std",
            f"bob={ROOT}/src/main.rt,core,std,kernel",
        ], check=True)
        check(binary)
        binary.replace(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    try:
        main()
    except (OSError, BuildError, subprocess.SubprocessError) as error:
        sys.exit(f"macOS build failed: {error}")
