#!/usr/bin/env python3
"""Build Bob as a program of its own for Windows, macOS or Linux, with rustc. Nothing is installed.

    python3 tools/native/build.py              for this system
    python3 tools/native/build.py windows      target/bob-windows-x86_64.exe, from any system
    python3 tools/native/build.py macos        target/bob-macos-arm64, with Metal; only on a Mac, with Xcode's Command Line Tools
    python3 tools/native/build.py macos-intel  target/bob-macos-x86_64, on the processor alone; only on a Mac
    python3 tools/native/build.py linux        target/bob-linux-rust: the same code on Linux, for tests
    python3 tools/native/build.py windows-noavx    target/bob-windows-x86_64-noavx.exe and
    python3 tools/native/build.py linux-noavx      target/bob-linux-x86_64-noavx, for every 64-bit processor from Intel
                                               and AMD, those without AVX2 too: slower, the same results

Needs rustc and cargo 1.97 with `rustup component add rust-src`; for another system than this one also `rustup target
add` of its target, and for Windows llvm-dlltool. Set RUSTC, CARGO or DLLTOOL to name another one, BOB_SYSROOT for a
folder with other targets and rust-src.
"""
import hashlib
import importlib.util
import os
import platform
import re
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
from compat import PLACE, translate  # noqa: E402

TARGETS = {
    "windows": ("x86_64-pc-windows-gnu", "bob-windows-x86_64.exe"),
    "macos": ("aarch64-apple-darwin", "bob-macos-arm64"),
    "macos-intel": ("x86_64-apple-darwin", "bob-macos-x86_64"),
    "linux": ("x86_64-unknown-linux-gnu", "bob-linux-rust"),
    "windows-noavx": ("x86_64-pc-windows-gnu", "bob-windows-x86_64-noavx.exe"),
    "linux-noavx": ("x86_64-unknown-linux-musl", "bob-linux-x86_64-noavx"),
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
         ("crate::kernel::text(&b).map(|s| st(s)).ok_or_else(", "crate::host::text(b).ok().ok_or_else("),
         ("""match std::thread::available_parallelism() {
        Ok(n) => n.get(),
        Err(_) => 4,
    }""", "crate::host::cores()"))
    edit(work / "render.rs", ("spawn_scoped(scope, move || while f(next.fetch_add(1, Ordering::Relaxed)) {})", "spawn_scoped(scope, move || {\n                crate::host::place();\n                while f(next.fetch_add(1, Ordering::Relaxed)) {}\n            })"))


def words(work):
    """The system's own words for its errors: those in text.rs are Linux's, by Linux's numbers."""
    edit(work / "text.rs", ("""Some(code) => put!(*out, errno_text(code), t!(" (os error "), code, ')'),""", "Some(_) => out.push_str(&e.to_string()),"))


def windows(work):
    """Folders of Windows end in a backslash as well, and patterns such as *.pipe are left to the program."""
    edit(work / "cli.rs",
         ("after(path, b'/')", "path.split(['/', '\\\\']).last().unwrap_or(\"\")"),
         ("let mut all = std::env::args();", "let all = crate::host::args();"),
         # Hard links share a volume and file ID; fall back to the canonical path when FileIdInfo is unavailable.
         (PLACE + "    let name = if there { &stat[..if all { stat.len() } else { 16 }] } else { path.as_bytes() };",
          """    let stat = crate::host::file_id(path);
    let full = if stat.is_none() { std::fs::canonicalize(path).ok() } else { None };
    let path = full.as_deref().and_then(|p| p.to_str()).unwrap_or(path);
    let name = match &stat { Some(id) => &id[..], None => path.as_bytes() };
    // Input cache keys include a version. Output aliases depend only on identity.
    let version;
    let name = if let Some(m) = all.then(|| std::fs::metadata(path).ok()).flatten() {
        use std::os::windows::fs::MetadataExt;
        version = [name, &m.len().to_ne_bytes(), &m.last_write_time().to_ne_bytes()].concat();
        version.as_slice()
    } else { name };"""),
         ('memory("/proc/meminfo", "MemAvailable:")', "crate::host::memory().0"),
         ('memory("/proc/self/status", "VmHWM:")', "crate::host::memory().1"))


def noavx(work):
    """For processors without AVX2, and even AVX: sse2.rs has what is a call into the C library then."""
    shutil.copy(HERE / "sse2.rs", work)
    edit(work / "main.rs", ("mod host;", "mod host;\nmod sse2;"))
    edit(work / "real.rs", *((f"self.0.{f}()", f"crate::sse2::{f}(self.0)") for f in ("floor", "ceil", "round", "trunc")))
    edit(work / "render/lanes.rs", ("f64::floor", "crate::sse2::floor"))
    edit(work / "elementary.rs",
         ("a.mul_add(b, -p)", "crate::sse2::lost(a, b, p)"),
         ("(exponent * 0.5).floor()", "crate::sse2::floor(exponent * 0.5)"),
         ("(high * 1.4426950408889634).round_ties_even()", "crate::sse2::round_even(high * 1.4426950408889634)"),
         ("x.trunc()", "crate::sse2::trunc(x)"))
    s = (work / "elementary.rs").read_text(encoding="utf-8").replace(".mul_add(", ".fused(")
    s = re.sub(r"^(mod \w+ \{)$", r"\1\n    use crate::sse2::Fused as _;", s, flags=re.M)
    (work / "elementary.rs").write_text(s, encoding="utf-8", newline="\n")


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


def compile(work, target, out, *more, std=True, cpu="x86-64-v3"):
    """rustc over main.rs in `work`: one program that needs no file beside it.

    With `std`, cargo compiles the standard library along, without the parts that print a backtrace. No panic of
    Bob's shows one (host.rs), and as rustc's makers pack the library, they are in every program: about 150 KB."""
    rustc = os.environ.get("RUSTC", "rustc")
    sysroot = os.environ.get("BOB_SYSROOT") or subprocess.check_output([rustc, "--print", "sysroot"], text=True).strip()
    flags = [f"--sysroot={sysroot}", "-Awarnings"]
    if target.startswith("x86_64"):
        # Unless told otherwise as the Linux file: AVX2 and fused multiply-add. host.rs looks for them first.
        flags += [f"-Ctarget-cpu={cpu}"]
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
        if "linux" not in name:
            words(work)
        if "windows" in name:
            windows(work)
        cpu = "x86-64-v3"
        if "noavx" in name:
            noavx(work)
            cpu = "x86-64"
        compile(work, target, out, *more, cpu=cpu)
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
