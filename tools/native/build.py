#!/usr/bin/env python3
"""Build Bob as a program of its own for Windows, macOS or Linux, with rustc. Nothing is installed.

    python3 tools/native/build.py              for this system
    python3 tools/native/build.py windows      target/bob-windows-x86_64.exe, from any system
    python3 tools/native/build.py macos        target/bob-macos-arm64, with Metal; only on a Mac, with Xcode's Command Line Tools
    python3 tools/native/build.py macos-intel  target/bob-macos-x86_64, on the processor alone; only on a Mac
    python3 tools/native/build.py linux        target/bob-linux-rust: the same code on Linux, for tests

Needs rustc and cargo 1.97 with `rustup component add rust-src`; for another system than this one also `rustup target
add` of its target, and for Windows llvm-dlltool. Set RUSTC, CARGO or DLLTOOL to name another one, BOB_SYSROOT for a
folder with other targets and rust-src.
"""
import hashlib
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = ROOT / "target"
sys.path.insert(0, str(HERE.parent / "metal"))
from compat import translate  # noqa: E402

TARGETS = {
    "windows": ("x86_64-pc-windows-gnu", "bob-windows-x86_64.exe"),
    "macos": ("aarch64-apple-darwin", "bob-macos-arm64"),
    "macos-intel": ("x86_64-apple-darwin", "bob-macos-x86_64"),
    "linux": ("x86_64-unknown-linux-gnu", "bob-linux-rust"),
}
# Windows' own libraries as rustc's makers pack them for its GNU target: only names to link against.
MINGW = ("https://static.rust-lang.org/dist/2026-07-09/rust-mingw-1.97.0-x86_64-pc-windows-gnu.tar.xz",
         "5d0bb89c6652df6dd759247c3c5c92d8d681f0fe1d7650bc5db9f31f179844ee")

CARGO = """[package]
name = "bob"
edition = "2021"
[[bin]]
name = "bob"
path = "main.rs"
[profile.release]
opt-level = 3
codegen-units = 1
lto = "fat"
panic = "abort"
strip = "symbols"
[workspace]
"""


def edit(path, *changes):
    s = path.read_text(encoding="utf-8")
    for old, new in changes:
        if s.count(old) != 1:
            raise ValueError(f"{path.name}: expected once, found {s.count(old)} times: {old!r}")
        s = s.replace(old, new)
    path.write_text(s, encoding="utf-8", newline="\n")


def host(work):
    """Ties host.rs into the translated modules, for this build and those in ../gpu and ../metal."""
    shutil.copy(HERE / "host.rs", work)
    edit(work / "main.rs", ("mod kernel;", "mod kernel;\nmod host;"), ("    cli::run();", "    host::start(cli::run);"))
    edit(work / "cli.rs",
         ("        std::io::stdin().read_to_string(&mut s).map_err(|e| cat!(\"reading stdin: \", e))?;\n        Ok(s)",
          "        let mut b = Vec::new();\n        std::io::stdin().read_to_end(&mut b).and_then(|_| crate::host::text(b)).map_err(|e| cat!(\"reading stdin: \", e))"),
         ("        let mut s = String::new();\n        let mut b", "        let mut b"),
         ("std::fs::read_to_string(path).map_err(", "std::fs::read(path).and_then(crate::host::text).map_err("),
         ("""match std::thread::available_parallelism() {
            Ok(n) => n.get(),
            Err(_) => 4,
        };""", "crate::host::cores();"))
    edit(work / "render.rs", ("scope.spawn(move || {\n", "scope.spawn(move || {\n                crate::host::place(t);\n"))


def words(work):
    """The system's own words for its errors: those in text.rs are Linux's, by Linux's numbers."""
    edit(work / "text.rs", ("""Some(code) => put!(*out, errno_text(code), " (os error ", code, ')'),""", "Some(_) => out.push_str(&e.to_string()),"))


def windows(work):
    """Folders of Windows end in a backslash as well, and patterns such as *.pipe are left to the program."""
    edit(work / "cli.rs",
         ("b'/' => (lo, hi)", "b'/' | b'\\\\' => (lo, hi)"),
         (".contains('/')", ".contains(['/', '\\\\'])"),
         ("std::env::args().collect()", "crate::host::args()"))


def mingw(sysroot, target):
    """The folder with Windows' import libraries: rustup has it only where rustc itself is of the GNU kind."""
    libs = Path(sysroot) / "lib/rustlib" / target / "lib/self-contained"
    if (libs / "libkernel32.a").exists():
        return libs
    libs = OUT / "mingw"
    if not (libs / "libkernel32.a").exists():
        libs.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile() as f:
            with urllib.request.urlopen(MINGW[0]) as r:
                shutil.copyfileobj(r, f)
            f.seek(0)
            got = hashlib.sha256(f.read()).hexdigest()
            if got != MINGW[1]:
                raise ValueError(f"{MINGW[0]}: wrong checksum {got}")
            f.seek(0)
            with tarfile.open(fileobj=f) as t:
                for m in t:
                    if m.isfile() and "/self-contained/" in m.name and m.name.endswith((".a", ".o")):
                        (libs / Path(m.name).name).write_bytes(t.extractfile(m).read())
    return libs


def library(sysroot):
    """Stops unless Rust's standard library is there as source, which rustup has by the version of its rustc."""
    if not (Path(sysroot) / "lib/rustlib/src/rust/library/std/Cargo.toml").exists():
        raise ValueError("Rust's standard library is missing as source. Get it with `rustup component add rust-src`, "
                         "for the toolchain that this build uses.")


def dlltool():
    """The program that makes import libraries, which the standard library for Windows needs when it is compiled."""
    for name in (os.environ.get("DLLTOOL"), "llvm-dlltool", "llvm-dlltool-18", "x86_64-w64-mingw32-dlltool"):
        if name and shutil.which(name):
            return shutil.which(name)
    raise ValueError("Missing llvm-dlltool, which is in LLVM's package (Debian and Ubuntu: llvm). DLLTOOL names another one.")


def compile(work, target, out, *more, std=True):
    """rustc over main.rs in `work`: one program that needs no file beside it.

    With `std`, cargo compiles the standard library along, without the parts that print a backtrace. No panic of
    Bob's shows one (host.rs), and as rustc's makers pack the library, they are in every program: about 150 KB."""
    rustc = os.environ.get("RUSTC", "rustc")
    sysroot = os.environ.get("BOB_SYSROOT") or subprocess.check_output([rustc, "--print", "sysroot"], text=True).strip()
    flags = [f"--sysroot={sysroot}", "-Awarnings"]
    if target.startswith("x86_64"):
        # As the Linux file: AVX2 and fused multiply-add. host.rs looks for them first.
        flags += ["-Ctarget-cpu=x86-64-v3"]
    if "windows" in target:
        # The stack of the first thread, 1 MB otherwise: a script may call itself, as on Linux.
        flags += ["-Clinker=rust-lld", "-Clink-self-contained=yes", f"-L{mingw(sysroot, target)}",
                  "-Clink-arg=--stack=16777216", "-Clink-arg=--gc-sections"]
    env = dict(os.environ)
    if "apple" in target:
        # The oldest macOS that has all of Metal's ray tracing.
        env["MACOSX_DEPLOYMENT_TARGET"] = "13.0"
    made = work / "bob.out"
    if std:
        library(sysroot)
        if "windows" in target:
            flags += [f"-Cdlltool={dlltool()}"]
        (work / "Cargo.toml").write_text(CARGO, encoding="utf-8")
        if os.environ.get("BOB_SYSROOT"):
            # cargo looks for the source beside rustc; this name is its own, for its tests.
            env["__CARGO_TESTS_ONLY_SRC_ROOT"] = str(Path(sysroot) / "lib/rustlib/src/rust/library")
        # A stable cargo builds the library only when told that this is meant.
        env.update(RUSTC=rustc, RUSTC_BOOTSTRAP="1", CARGO_ENCODED_RUSTFLAGS="\x1f".join(flags), CARGO_TARGET_DIR=str(work / "made"))
        subprocess.run([os.environ.get("CARGO", "cargo"), "rustc", "--quiet", "--release", f"--target={target}", "-Zbuild-std=std,panic_abort",
                        "-Zbuild-std-features=", "--", *more], cwd=work, check=True, env=env)
        made = work / "made" / target / "release" / ("bob.exe" if "windows" in target else "bob")
    else:
        subprocess.run([rustc, "--edition=2021", f"--target={target}", *flags, "-Copt-level=3", "-Ccodegen-units=1", "-Clto=fat",
                        "-Cpanic=abort", "-Cstrip=symbols", *more, "main.rs", "-o", made], cwd=work, check=True, env=env)
    if "apple" in target and platform.system() == "Darwin":
        # A signature without a name. Apple Silicon starts nothing without one, and the linker leaves it out for Intel.
        subprocess.run(["codesign", "--force", "--sign", "-", made], cwd=work, check=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(made, out)
    out.chmod(0o755)


def build(name, out=None):
    target, file = TARGETS[name]
    out = out or OUT / file
    with tempfile.TemporaryDirectory(prefix="native-") as tmp:
        work, more = Path(tmp), []
        if name == "macos":
            spec = importlib.util.spec_from_file_location("metal", HERE.parent / "metal/build.py")
            metal = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(metal)
            metal.prepare(work)
            more = metal.objects(work)
        else:
            translate(work)
            (work / "render").mkdir()
            shutil.copy(HERE.parent / "metal/lanes.rs", work / "render")
        host(work)
        if name != "linux":
            words(work)
        if name == "windows":
            windows(work)
        compile(work, target, out, *more)
    print(f"Built {out}, {out.stat().st_size} bytes")


def here():
    """The name of this system among TARGETS."""
    return {"Windows": "windows", "Linux": "linux"}.get(platform.system(), "macos" if platform.machine() == "arm64" else "macos-intel")


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else here()
    if name not in TARGETS:
        sys.exit(__doc__)
    if name.startswith("macos") and platform.system() != "Darwin":
        sys.exit("The programs for macOS are linked against Apple's SDK, so they are built on a Mac.")
    build(name)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Build failed: {error}")
