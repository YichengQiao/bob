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
    modules["draw"] = ROOT / "src/render/draw.rt"
    for name, path in modules.items():
        (work / f"{name}.rs").write_text(convert(name, path.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    shutil.copy(ROOT / "tools/native/elementary.rs", work)


# rustc has no fstat: its own way to ask for the disk and the number of a file.
PLACE = """    use std::os::unix::fs::MetadataExt;
    let stat = std::fs::metadata(path).map_or(vec![], |m| {
        [m.dev(), m.ino(), m.len(), m.mtime() as u64, m.mtime_nsec() as u64, m.ctime() as u64, m.ctime_nsec() as u64].map(u64::to_ne_bytes).concat()
    });
    let there = !stat.is_empty();
"""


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
    # Rattle only: a function that asks nothing of its arguments.
    if name != "render":
        source = source.replace(" + Unconditional)", ")")
    # Unstable in rustc. The room is there, so it is the same as push.
    source = re.sub(r"let _ = ([\w.]+)\.push_within_capacity\(", r"\1.push(", source)
    source = re.sub(r"^( *)(while .+) && (\w+)\.push_within_capacity\((\w+)\)\.is_ok\(\) \{$", r"\1\2 {\n\1    \3.push(\4);", source, flags=re.M)
    if name in ("main", "kernel"):
        edit('#![targets("x86_64-linux")]', "")
    if name == "kernel":
        edit("ghost { from std.List use Mem, Nodup, Perm };", "")
        # Rattle's own steps through a text; Rust has the whole check in its library.
        start = source.index("    let mut i = 0;\n    while i < bytes.len() {")
        end = "    Some(unsafe { std::str::from_utf8_unchecked(bytes) })\n"
        edit(source[start:source.index(end, start) + len(end)], "    std::str::from_utf8(bytes).ok()\n")
        # Bob's contracts are single-line annotations immediately before a body.
        source = re.sub(r"^    ensures \{ [^{}\n]+ \}$(?=\n\{)", "", source, flags=re.M)
    elif name == "main":
        # The heap is Rattle's too: the other programs have that of their system.
        edit("#[global_allocator]\nstatic HEAP: pool::Heap = pool::Heap;\n", "")
        edit("mod at;", "mod kernel;\nmod elementary;\nmod at;")
    elif name == "cli":
        # Rust gives the arguments as texts, and ends the program itself where one is none.
        start = source.index("    while let Some(a) = all.next_bytes() {")
        end = "\n    }\n"
        edit(source[start:source.index(end, start) + len(end)], "    for a in all {\n        args.put(a);\n    }\n")
        edit(" + Copy + Unconditional {", " + Copy {")
        # Rattle's write-failure handler takes a message and a source location.
        edit("core::panicking::abort_at(", "write_failed(", 3)
        start = source.index("    use std::os::{fd::AsRawFd, linux::fstat")
        edit(source[start:source.index("    let name = if there {", start)], PLACE)
        edit("film.into_inner().2", 'film.into_inner().expect("a frame panicked").2')
        edit("all.into_inner().2", 'all.into_inner().expect("a reader panicked").2')
        source = source.replace(".lock()", ".lock().unwrap()")
        source += '\nfn write_failed(msg: &str, _: &[u8]) -> ! { panic!("{msg}") }\n'
    elif name == "lang":
        edit("asked.span(", "asked.as_str().span(")
    elif name == "render":
        # Bob 1.0 uses portable SIMD, still unstable in rustc. Keep stable Rust installs working.
        edit("mod draw;", '#[path = "draw.rs"]\nmod draw;')
        edit("use std::simd::cmp::SimdPartialOrd;", "pub(crate) mod lanes;")
        edit("use std::simd::{f32x4, f32x8, f64x2, f64x4, simd_swizzle, Select};", "use lanes::{f32x4, f32x8, f64x2, f64x4};")
        source = re.sub(r"simd_swizzle!\((\w+), ", r"lanes::swizzle(\1, ", source)
        edit("use std::simd::num::SimdFloat;", "")
        edit("use std::simd::StdFloat;", "")
        edit(" + Copy + Unconditional,", " + Copy,")
        edit("(dyn Fn(usize) -> bool + Sync + Unconditional)", "(dyn Fn(usize) -> bool + Sync)")
        # Its locks can not be left broken by a panic, as the program ends with it.
        edit("use std::sync::{Arc, Mutex};", "use std::sync::Arc;\nuse lanes::Mutex;")
        # rustc's frames are larger than Rattle's, and Windows gives its first thread 16 MB as well.
        edit("scope.spawn_with_stack(1 << 23, move || while f(next.fetch_add(1, Ordering::Relaxed)) {});",
             'std::thread::Builder::new().stack_size(1 << 24).spawn_scoped(scope, move || while f(next.fetch_add(1, Ordering::Relaxed)) {}).expect("cannot start a thread");')
    elif name == "draw":
        edit("use std::simd::f32x4;", "use lanes::f32x4;")
    elif name == "text":
        edit("use std::simd::cmp::SimdPartialEq;", '#[path = "render/lanes.rs"]\nmod wide;')
        edit("use std::simd::u8x32;", "use wide::u8x32;")
    elif name == "math":
        edit("use std::simd::u32x8;", '#[path = "render/lanes.rs"]\nmod lanes;\nuse lanes::u32x8;')
        # Rattle's Drop bound means "owns a destructor"; Rust's Drop trait does not.
        source = re.sub(r"<T: (Default)?(?: \+ )?Drop>", lambda m: f"<T: {m[1]}>" if m[1] else "<T>", source)
        # What `put` promises to the prover.
        edit("    ghost with_last: { Self → T → Self };\n\n", "")
        edit("    ghost with_last = { λ old x. old ++ [ x ] };\n\n", "")
        edit("x: T)\n        ensures { self.new ≡ with_last self.old x };", "x: T);")
    elif name == "fall":
        edit("use std::num::MaybeNan;", "")
        edit("MaybeNan<f32>", "f32")
        edit("use std::simd::cmp::{SimdPartialEq, SimdPartialOrd};", "")
        edit("use std::simd::{f32x8, simd_swizzle};", "use crate::render::lanes::{f32x8, swizzle, swizzle_two};")
        source = re.sub(r"simd_swizzle!\((\w+), \[", r"swizzle(\1, [", source)
        source = re.sub(r"simd_swizzle!\((\w+), (\w+), ", r"swizzle_two(\1, \2, ", source)
        source = source.replace("MaybeNan::<f32>::new(", "f32::from(")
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
        edit("x.$f($($y)?)", "crate::elementary::$f(x $(, $y)?)")
        edit("self.0.powi(e)", "crate::elementary::powi(self.0, e)")

    if name not in ("main", "kernel"):
        source = re.sub(r"(?<![\w:])kernel::", "crate::kernel::", source)

    # Keep rustc style allowances local to translated modules.
    if name != "main":
        source = "#![allow(unused_parens, unused_imports, unused_assignments, unused_comparisons, dead_code)]\n" + source
    return source
