# Exporting FBX with Bob

`bob-fbx` is Bob with one more format: it writes FBX 7.4 binary files directly. It is a download of its own, works offline and needs no converter, Autodesk SDK or Blender installation. Run `bob-fbx spec fbx` for a short reference.

```sh
curl -LO https://github.com/Bndrwe/bob/releases/download/v1.4/bob-fbx-linux-x86_64
curl -LO https://github.com/Bndrwe/bob/releases/download/v1.4/SHA256SUMS-fbx
sha256sum -c --ignore-missing SHA256SUMS-fbx
mkdir -p ~/.local/bin && install -m 755 bob-fbx-linux-x86_64 ~/.local/bin/bob-fbx
```

On Windows, in PowerShell:

```powershell
curl.exe -Lo bob-fbx.exe https://github.com/Bndrwe/bob/releases/download/v1.4/bob-fbx-windows-x86_64.exe
.\bob-fbx.exe spec fbx
```

On a Mac (`bob-fbx-macos-x86_64` for one with an Intel processor):

```sh
curl -fL --create-dirs -o ~/.local/bin/bob-fbx https://github.com/Bndrwe/bob/releases/download/v1.4/bob-fbx-macos-arm64
chmod +x ~/.local/bin/bob-fbx
```

GitHub's machines build these files with rustc and test each one on a system of its own kind; one that fails is not on the release. The file for Linux is not the proved one and needs glibc 2.34 or later (Ubuntu 22.04, Debian 12, Fedora 35, RHEL 9). `bob_proved` below is proved.

## Build the exporter

Run one command from the checkout. The builder needs Python 3.10+ and the toolchain for the selected target. In a temporary copy of the sources it adds the FBX modules, the few lines that call them and the help topic `fbx`. No build step changes `src/`, the standard build or `dist/`. `tools/fbx/test_build.py`, a part of `bench/tests.sh`, tells when a change to the sources has moved one of the places for those lines.

| Platform | Command | Output |
| --- | --- | --- |
| Windows x64 | `python3 tools/fbx/build.py windows` | `target/bob-fbx-windows-x86_64.exe` |
| Linux x64, Rust | `python3 tools/fbx/build.py linux` | `target/bob-fbx-linux-rust` |
| Linux x64, Rattle | `python3 tools/fbx/build.py bob` | `target/bob-fbx` |
| macOS, Apple silicon | `python3 tools/fbx/build.py macos` | `target/bob-fbx-macos-arm64` |
| macOS, Intel | `python3 tools/fbx/build.py macos-intel` | `target/bob-fbx-macos-x86_64` |

See the [native builder](../tools/native/README.md) for Rust prerequisites. For Rattle set up [the standard checkout](../README.md#building) with `third_party/rattle` first. `python3 tools/fbx/build.py bob_proved` proves the optional sources safe as the standard ones are, and writes `target/bob-fbx_proved`. The Rattle builds keep Bazel's files in `target/fbx-bazel`. Normal builds keep their original commands and do not compile FBX.

## Try it

Use `bob-fbx` in place of `bob` in these examples.

```sh
bob eval --shape blink=1 --out pip.fbx examples/game_character.pipe
bob eval --scene --out lamp.fbx examples/table_lamp.pipe
```

In Blender, choose **File → Import → FBX** and leave scale at 1. The first example contains ten meshes on a shared skeleton. In the Action Editor select `idle`, `walk`, `run`, `jump`, `turn` or `attack`. Select `eyes` and move the `blink` shape key from 0 to 1. The second example includes the lamp's scene.

## What arrives in other programs

The files were checked in Blender 5.3.1, with its own importer (**File → Import → FBX**) and with the older add-on in Python: points, faces, skeletons, clips and shapes come out as in the GLB of the same script. The author of the exporter [reports](https://github.com/Bndrwe/bob/pull/191) imports of Pip, the first example, into two more:

- **Maya 2027**: each take, with 58 joints, ten skin clusters and a working `blink`.
- **Unreal Engine 5.9** (Interchange): the skeletal mesh, its skeleton, six sequences and `blink`, without a warning or an error, with the import of materials and textures switched off.

Unity and Godot have not been tried. GLB carries more of Bob's materials, so prefer it where a program reads both. What to expect:

- **Metal and alpha**: Blender's own importer leaves both out for files that Blender did not write. The older add-on has them.
- **Glass and clearcoat** arrive in neither importer.
- **Area lights** become point lights in many readers.
- **Mirrored parts**: a part that a negative scale mirrors in some frames is right. If its shape changes over the frames as well, its faces point inward while it is mirrored, and Bob warns.
- **Other faces over the frames**: a part whose points or faces change in number stays a still, and Bob warns. If they change in the last frame only, that frame repeats the one before, with a warning too.

## Choosing what to export

| Goal | Command |
| --- | --- |
| Last part, or all visible bound parts when a skeleton is present | `bob eval --out model.fbx model.pipe` |
| All exported parts and their hierarchy | `bob eval --scene --out scene.fbx scene.pipe` |
| FBX and GLB from one script | `bob eval --scene --out scene.fbx --out scene.glb scene.pipe` |
| Write to a temporary path | `bob eval --format fbx --out model.tmp model.pipe` |
| Multiple scripts, with an existing output directory | `bob eval --scene --out-dir out --ext fbx a.pipe b.pipe` |
| One file per parameter choice | `bob eval --out-dir out --ext fbx --variant "w=1" --variant "w=2" model.pipe` |
| Transport via stdin, with a machine-readable report | `bob eval --json --out model.fbx -` |

The suffix is case insensitive. Explicit `--format` applies to all `--out` paths. Batch processing uses `--ext`. The [MCP server](../tools/mcp/README.md) accepts `.fbx` in `out`, `fbx` in `ext`, and a `shapes` object such as `{"blink":1}`. Set `BOB` to the full path of the FBX executable and `BOB_FBX=1` in the server environment.

## Morph targets and animation

A shape parameter is a top-level assignment in a regular Bob script. For example, save this as `face.pipe`.

```text
blink = 0
wide = 0
_eye = sphere(0.1, segs=24, rings=12)
  | scale(0.7+0.2*wide,0.5,1.3-1.2*blink)
  | move(0.16,0,0)
eyes = _eye | mirror(x) | mat("gloss",color="#355070")
```

```sh
bob eval --shape blink=1 --shape wide=1 --out face.fbx face.pipe
```

Each setting is applied independently on top of the base `--set` values at the first frame. The parameter name becomes the channel name. A value of 100% in an FBX reader reproduces that target. Unchanged parts do not get empty channels. A missing part, a change to the polygon connectivity, a repeated parameter, or a variant that moves no selected vertices produces an error before writing that FBX.

Use `render(frames=24, fps=24)` or the CLI options `--frames` and `--fps` to sample a single take. `clips()` creates a separate animation stack for each named clip. Each starts at time zero. Bob samples the endpoint too, so 24 intervals at 24 fps cover one second. Rigid transforms use translation, unwrapped XYZ rotations and scale. The camera transform is sampled as well.

When a channel moves in any clip, the other clips include keys for its value even when it stays still. For example, switching from a turn to a walk resets the character's heading. Manual `--shape` controls remain unkeyed.

`bind()` exports the neutral mesh, bind pose, joint hierarchy and skin clusters. Bones ending in `_half` are part of Bob's skinning algorithm. Several meshes with the same skeleton and motion share one rig. Shape deltas operate in bind space. In a deformation with fixed vertex order and faces, changed samples become animated blend shapes. Repeated samples share their target. A change to topology or part presence can leave an unskinned part static with a warning. A skin retains the initial topology and weights. Keep these stable across frames and across explicit targets. An export with frames runs the script twice for each of them.

## Interchange details

- The file uses a right-handed coordinate system with Z up and stores lengths in centimetres. `units("mm")` converts a 10 mm edge to 1 cm. The default script unit is a metre.
- Geometry is triangulated with Bob's shaded corner normals. UVs from `unwrap()`, OBJ and GLB/glTF survive. Corners without UVs get a dominant-axis box projection. Smooth blending between projections is specific to the Bob renderer.
- `group()` and `pivot()` set the hierarchy and local origins of unskinned meshes. Eligible static `inst()` copies in a scene share geometry and material. A separate mesh is needed for varying shapes, some nonuniform stretches or world-projected maps.
- Each part has one material. The writer emits Phong properties and extra surface parameters. Colour, roughness, bump, clearcoat and normal maps are embedded as PNGs, with generated filenames. HDR inputs become 8-bit maps. The reader determines which material channels it uses.
- Cameras and lights are included when the script defines them. The file samples camera and light transforms, perspective lens and focus, light intensity and colour. Keep lights in the same order across frames. Animated focus uses Blender's convention of thousandths of a scene unit. Check focus in other readers. Some readers may ignore light curves or show area lights as points. Materials use the first frame.
- Procedural patterns export a representative colour. Weather, the environment, render-only ground and post-processing remain specific to the renderer. Bob writes FBX and does not read it.
- Fur strands stay out unless `fur()` has `export=`. Use `fur(export=true)` for about 20,000 strands or `export=N` for about N, with 100,000 at most across the scene. The strands are closed three-sided tubes, thicker than in a render. Each of up to eight colours is a separate model such as `coat.fur1`.
- Strands follow transforms, bones and fixed-topology shapes. Roots stay on the original triangles. Each strand turns with its triangle and keeps its length when the surface stretches. A collapsed support triangle stops the export. For manual `--shape` sliders, set the same weight on the part and its fur models if your importer exposes separate sliders. Sampled shapes have their own matching keys. Reduce `export=N` for long clips to stay within the offset budget.
- Output is assembled in memory. FBX 7.4 has 32-bit file offsets, so files must be smaller than 4 GiB. Shape storage is limited to 16 million changed vertex offsets. Reduce mesh detail or frame count for long deformations.

## Verification

Use the path for your build from the table above. The following example checks a Linux Rattle build.

```sh
export BOB="$PWD/target/bob-fbx"
python3 tools/text/pack.py --check
python3 bench/test_fbx.py -v
BOB_FBX=1 python3 tools/mcp/test_mcp.py
blender -b --factory-startup --python-exit-code 1 -P bench/fbx_blender.py
```

The Python tests parse the binary records directly. The optional Blender test imports the generated files, checks geometry, materials, instances and clips, and compares evaluated vertex positions against static OBJ snapshots. It uses the older add-on.
