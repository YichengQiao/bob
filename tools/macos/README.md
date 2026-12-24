# Native Bob on Apple Silicon (experimental)

Build the CPU version of Bob from `src/` and `kernel/` without Docker, Rosetta
or QEMU. For GPU rendering see [Bob on Metal](../metal/README.md).

## Build Rattle from source

Use an Apple Silicon Mac, Xcode Command Line Tools, Git, rustup and a native
arm64 Python 3.10 or newer. The [community ARM64 port](https://github.com/xymoxy/rattle/tree/0f74a55966aeb0c240383eca8dea049dc22af361)
is experimental. Review its sources before running the bootstrap. Use a new
checkout in a path without spaces. Run these commands from the Bob root.

```sh
rustup toolchain install nightly-2026-08-15 --profile minimal
git clone --depth 1 --branch v0.1.3-arm64-macos https://github.com/xymoxy/rattle.git ../rattle-mac
python3 tools/macos/bootstrap.py ../rattle-mac
```

The script checks the pinned Git revision and requires a clean checkout,
including ignored files. Cargo builds AnTT from source with the fork's locked
dependencies. AnTT compiles the first native compiler. Rattle then builds
itself three times. The fork compares stages 3 and 4 byte for byte before
installing `build/rattle` and `build/libantt_facade.dylib` inside the checkout.
The script runs the compiler self-tests and ARM64 regression tests. It uses
two build jobs by default. Pass `-j N` to change the build parallelism.

The fork's generated Rust workspace for `libantt_facade.dylib` adds two local
packages to AnTT's dependencies. A temporary copy of the build driver runs
`cargo metadata --offline` there and checks the resulting lockfile against a
pinned SHA-256 before Cargo builds with `--locked`. The compiler and standard
library sources stay unchanged.

If this Rust nightly warns that `rust-objcopy` cannot load `libLLVM.dylib`,
the affected Rust tools retain debug information. To let the helper find
the library, set `DYLD_LIBRARY_PATH` for the bootstrap command only to
`$(rustup run nightly-2026-08-15 rustc --print sysroot)/lib`.

## Build and test Bob

Reuse that checkout for subsequent Bob builds.

```sh
python3 tools/macos/build.py ../rattle-mac
target/bob-macos eval --json bench/tasks/flange_plate.pipe
BOB="$PWD/target/bob-macos" python3 tools/mcp/test_mcp.py
```

The build verifies the ad hoc signature and exercises the bevel and cut
examples from [#34](https://github.com/Bndrwe/bob/issues/34) before replacing
`target/bob-macos`. It requests `eval --full` so both examples must report
a component count and genus, even when the compact report omits them.
No installer, PATH or Bazel changes are needed.

This is an **unproved** build. Matching compiler stages demonstrate
reproducibility. Rattle's direct `build` command requires `--unproved`, and
the community ARM64 backend and optimizations have no formal machine-code
proof. The separate `//:bob_proved` target and Linux release are unchanged.

Based on the native build work in [#25](https://github.com/Bndrwe/bob/pull/25)
and [#36](https://github.com/Bndrwe/bob/pull/36).
