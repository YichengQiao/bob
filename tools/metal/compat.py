"""Translate Bob's Rattle modules to Rust 2021 in a disposable build directory.

This is specific to Bob. The Rust build keeps the runtime checks and does
not run Rattle's prover. The original .rt files remain the source of truth.
The builds for Metal, for graphics cards (../gpu) and for Windows and macOS (../native) start here.
"""
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def translate(work: Path) -> None:
    """Every module of Bob as Rust in `work`, with the functions of Rattle's library that Rust's differ from."""
    modules = {p.stem: p for p in (ROOT / "src").glob("*.rt")}
    modules["kernel"] = ROOT / "kernel/src/lib.rt"
    for name, path in modules.items():
        (work / f"{name}.rs").write_text(convert(name, path.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    shutil.copy(ROOT / "tools/native/elementary.rs", work)


def convert(name: str, source: str) -> str:
    """Adapt one module by stem, using 'kernel' for kernel/src/lib.rt."""
    def edit(old: str, new: str, expected: int = 1) -> None:
        nonlocal source
        count = source.count(old)
        if count != expected:
            raise ValueError(f"{name}: expected {expected} occurrence(s) of {old!r}, found {count}")
        source = source.replace(old, new)

    # These attributes and the Drop derive are specific to Rattle. Restrict
    # substitutions to whole attribute lines, leaving strings/comments alone.
    source = re.sub(r"^#\[(?:total|unconfined|derive\(Drop\))\]$", "", source, flags=re.M)
    source = re.sub(r"^#\[derive\(Drop, (\w+(?:, \w+)*)\)\]$", r"#[derive(\1)]", source, flags=re.M)
    if name in ("main", "kernel"):
        edit('#![targets("x86_64-linux")]', "")
    if name == "kernel":
        edit("ghost { from std.List use Mem, Nodup };", "")
        # Bob's contracts are single-line annotations immediately before a body.
        source = re.sub(r"^    ensures \{ [^{}\n]+ \}$(?=\n\{)", "", source, flags=re.M)
    elif name == "main":
        edit("mod at;", "mod kernel;\nmod elementary;\nmod at;")
    elif name in ("mesh", "export"):
        edit("kernel::", "crate::kernel::")
        if name == "export":
            edit("(dyn Fn(usize) -> [Real; 4] + Unconditional)", "dyn Fn(usize) -> [Real; 4]")
    elif name == "cli":
        # Rattle's write-failure handler takes a message and a source location.
        edit("core::panicking::abort_at(", "write_failed(", 2)
        source += '\nfn write_failed(msg: &str, _: &[u8]) -> ! { panic!("{msg}") }\n'
    elif name == "csg":
        edit("(impl Fn(usize) -> bool + Unconditional)", "impl Fn(usize) -> bool")
    elif name == "lang":
        edit("asked.span(", "asked.as_str().span(")
    elif name == "render":
        # Bob 1.0 uses portable SIMD, still unstable in rustc. Keep stable Rust installs working.
        edit("use std::simd::cmp::SimdPartialOrd;", "mod lanes;")
        edit("use std::simd::{f32x8, f64x2, f64x4, Select};", "use lanes::{f32x8, f64x2, f64x4};")
        edit("use std::simd::num::SimdFloat;", "")
        edit("use std::simd::StdFloat;", "")
        edit("(dyn Fn() -> Real + Unconditional)", "dyn Fn() -> Real")
        edit("Rows + Sync + Unconditional", "Rows + Sync")
        edit("hd.join()", 'hd.join().expect("render worker panicked")')
    elif name == "text":
        edit("use std::simd::cmp::SimdPartialEq;", '#[path = "render/lanes.rs"]\nmod wide;')
        edit("use std::simd::u8x32;", "use wide::u8x32;")
    elif name == "math":
        edit("use std::simd::u32x8;", '#[path = "render/lanes.rs"]\nmod lanes;\nuse lanes::u32x8;')
        # Rattle's Drop bound means "owns a destructor"; Rust's Drop trait does not.
        edit("pub fn discard<T: Drop>(x: T)", "pub fn discard<T>(x: T)")
        # What `put` promises to the prover.
        edit("    ghost with_last: { Self → T → Self };\n\n", "")
        edit("    ghost with_last = { λ old x. old ++ [ x ] };\n\n", "")
        edit("x: T)\n        ensures { self.new ≡ with_last self.old x };", "x: T);")
    elif name == "real":
        # Rust f64 already admits NaNs and float-to-integer casts saturate.
        edit("use std::num::MaybeNan;", "")
        edit("fn wide(x: f64) -> MaybeNan<f64>", "fn wide(x: f64) -> f64")
        edit("MaybeNan::new(x)", "x")
        edit("fn narrow(x: MaybeNan<f64>)", "fn narrow(x: f64)")
        edit("std::num::casts::FloatCast::cast(x)", "x as i64")
        edit("pub fn to_usize_in(self) -> usize {\n        std::num::casts::FloatCast::cast(self.0)",
             "pub fn to_usize_in(self) -> usize {\n        self.0 as usize")
        edit("pub fn to_f32(self) -> f32 {\n        std::num::casts::FloatCast::cast(self.0)",
             "pub fn to_f32(self) -> f32 {\n        self.0 as f32")
        # As Rattle works them out: the system's own differ in the last bit.
        for f in ("sin", "cos", "tan", "asin", "acos", "atan", "exp", "ln"):
            edit(f"self.0.{f}()", f"crate::elementary::{f}(self.0)")
        for f, e in (("atan2", "x.0"), ("powf", "e.0"), ("powi", "e")):
            edit(f"self.0.{f}({e})", f"crate::elementary::{f}(self.0, {e})")

    # Keep rustc style allowances local to translated modules.
    if name != "main":
        source = "#![allow(unused_parens, unused_imports, unused_assignments, unused_comparisons, dead_code)]\n" + source
    return source
