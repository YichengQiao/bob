#!/usr/bin/env python3
"""Build a separate Bob with FBX support. The stock sources and builds stay unchanged.

A copy of the sources gets the FBX modules, fbx_cli.rt at the end of cli.rt, where it may use what is private, and
the lines in `prepare`. Each has to find its place once, or the build stops; test_build.py looks on every check."""
import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


MODULES = ("fbx", "fbx_bin", "fbx_anim", "fbx_shape")
# Functions of export.rt that the FBX modules call too.
SHARED = ("level", "mean_color", "group_of", "parent", "origin", "part_pivot", "number", "pose")


def edit(path, old, new):
    text, found = re.subn(old, lambda m: m.expand(new), path.read_text(encoding="utf-8"), flags=re.M)
    if found != 1:
        raise ValueError(f"{path.name}: expected once, found {found} times: {old}")
    path.write_text(text, encoding="utf-8", newline="\n")


def prepare(work):
    """Copy the sources, tie the FBX modules in, then pack the help again."""
    for name in ("src", "kernel", "tools/metal", "tools/native", "tools/text"):
        shutil.copytree(ROOT / name, work / name, ignore=shutil.ignore_patterns("__pycache__"))
    src = work / "src"
    for name in MODULES:
        shutil.copy(HERE / (name + ".rt"), src)
    edit(src / "main.rt", r"^mod export;$", "mod export;\n" + "\n".join(f"mod {name};" for name in MODULES))
    for name in SHARED:
        edit(src / "export.rt", rf"^( *)(?:pub )?fn {name}\b", rf"\1pub fn {name}")
    cli = src / "cli.rt"
    # Keep the renderer's triangle and barycentric coordinates for each run of tube vertices.
    render = src / "render.rt"
    for name in ("frame", "on"):
        edit(render, rf"^fn {name}\(", rf"pub fn {name}(")
    edit(render, r"^    pub near: u32,$", r"\g<0>\n    pub uv: (Real, Real),")
    edit(render, r"Section \{ p:", "Section { uv: (u, v), p:")
    coat = src / "coat.rt"
    edit(coat, r"pub fn tubes\(", "pub fn tubes(roots: &mut Vec<crate::fbx_shape::Root>, ")
    edit(coat, r"^        if on && a == u32::MAX \{$",
         r"\g<0>\n            roots.put(crate::fbx_shape::Root { first: m.verts.len(), triangle: s.near as usize / 3, uv: s.uv });")
    edit(cli, r"fn coats\(", "fn coats(roots: &mut Vec<Vec<crate::fbx_shape::Root>>, ")
    edit(cli, r"let mut t = coat::tubes\((.*)\);$", r"""let mut run = Vec::new();
            let mut t = coat::tubes(&mut run, \1);
            roots.put(run);""")
    edit(cli, r"let mut all = coats\(", "let mut roots = Vec::new();\n    let mut all = coats(&mut roots, ")
    # The loop over the arguments is in fbx_cli.rt, once for both uses, as ../native changes it for Windows.
    edit(cli, r"let mut args = Vec::new\(\);\n    let mut all = std::env::args\(\);\n    while let Some\(a\) = all\.next_bytes\(\) \{\n        .*\n    \}\n    match real_main\(&args\) \{$",
         "let args = fbx_given();\n    match fbx_main(&args) {")
    edit(cli, r"^    for path in &o\.outs \{$", r"""\g<0>
        if fbx_wanted(o, path) {
            let data = fbx_file(&mut it, &all, &roots, src, o, n, fps)?;
            write_file(path, &data)?;
            written.put(st(path));
            continue;
        }""")
    with cli.open("a", encoding="utf-8", newline="\n") as f:
        f.write((HERE / "fbx_cli.rt").read_text(encoding="utf-8"))
    help_text = (HERE / "spec.txt").read_text(encoding="utf-8")
    edit(src / "spec.txt", r"^@cli$", help_text.replace("\\", r"\\") + "@cli")
    edit(src / "spec.txt", r"\|sculta\|cli\|all$", "|sculta|fbx|cli|all")
    subprocess.run([sys.executable, "tools/text/pack.py"], cwd=work, check=True)


def rattle(work, target):
    checkout = (ROOT / "third_party/rattle").resolve(strict=True)
    for name in ("BUILD.bazel", "MODULE.bazel", ".bazelrc", ".bazelversion", "user.bazelrc"):
        if name != "user.bazelrc" or (ROOT / name).exists():  # your own options, if any
            shutil.copy(ROOT / name, work)
    for name in ("tools/strip", "proofs", "heap"):
        shutil.copytree(ROOT / name, work / name)
    (work / "third_party").mkdir()
    (work / "third_party/rattle").symlink_to(checkout, target_is_directory=True)
    # Bazel keeps gigabytes for each folder that it builds in, so all of these builds share one place.
    subprocess.run(["bazel", "--batch", f"--output_base={ROOT / 'target/fbx-bazel'}", "build", "//:" + target], cwd=work, check=True)
    return work / "bazel-bin" / target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=["windows", "macos", "macos-intel", "linux", "bob", "bob_proved"],
                        help="native build platform, or bob / bob_proved for Linux with Rattle")
    target = parser.parse_args().target
    with tempfile.TemporaryDirectory(prefix="bob-fbx-") as tmp:
        work = Path(tmp)
        prepare(work)
        if target in ("bob", "bob_proved"):
            binary = rattle(work, target)
        else:
            subprocess.run([sys.executable, "tools/native/build.py", target], cwd=work, check=True)
            binary, = (work / "target").glob("bob-*")
        out = ROOT / "target" / binary.name.replace("bob", "bob-fbx", 1)
        out.parent.mkdir(exist_ok=True)
        shutil.copy2(binary, out)
        print(f"FBX build: {out} ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"FBX build failed: {error}")
