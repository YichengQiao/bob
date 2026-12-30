<h1>
<picture>
<source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
<img src="docs/logo.svg" alt="Bob" width="230">
</picture>
</h1>

**A 3D modeling, lighting and rendering engine for AI agents.** One small file, no dependencies.

> **Bob is built for AI agents.** You tell your agent what you want; it writes a short Bob script,
> reads the checks Bob sends back, fixes its own mistakes and hands you the model, picture or video.
> To edit by hand, open Bob's files in Blender or any 3D tool.

**[Download the latest release](https://github.com/bndrwe/bob/releases/latest)** or [install in one
line](#how-to-use-it). If you want to support future work on Bob,
[buy me a coffee](https://buymeacoffee.com/bndrw88). Setup and capability questions: [FAQ](docs/FAQ.md).

- **Small:** one static binary of 1,232,658 bytes, no dependencies.
- **Fast:** on Bob's 31-part benchmark set, up to 629x faster than Blender (252x on average) and
  up to 2.8x faster than Sculta 0.6.0 (1.9x on average) ([numbers and limits](#benchmarks)). Long scripts
  stay fast: a plate with 160 cuts, one after another, builds in about 0.05 s.
- **Photoreal:** a CPU path tracer with HDRI and physical skies, real metals, glass, subsurface
  scattering, photo textures, depth of field and lens effects. One line, `photo()`, puts the subject
  in a room with window light and a camera lens.
- **Or fast:** ask your agent to "render fast" and Bob draws the picture instead of ray tracing it (`--fast`), for
  drafts, quick looks and long videos.
- **Fur, weather and buildings:** `fur()` grows hair, grass or plush on any part, `snow()`, `rain()`,
  `fog()` and `wind()` fill the air, and
  `mat("windows")` puts lit rooms behind the glass of a whole street of houses.
- **Things that fall:** `drop("brick")` and a wall of bricks comes down. Bob works out every hit, bounce and roll,
  so nobody animates it by hand.
- **Moving characters:** skeletons, walk cycles, hair and straps that swing, and GLB files with
  named clips for game engines.
- **Made for agents:** the core language fits on one screen (`bob spec`, about 1,200 tokens), the
  rest comes a name at a time (`bob spec gear`), and every part comes back with compact checks an agent can read (closed solid, holes, volume, size,
  parts that almost touch), so it can see and fix its own mistakes. Errors give the line, the
  column and the fix, and `--preview` checks a scene without a full render. Through MCP a
  script is sent once and after that only its changes. Batch runs build many models or variants in one call: 20 variants
  of one part cost less than half the tokens per model of 20 calls with the whole script ([bench/tokens.py](bench/tokens.py)). Works from the shell or as an
  [MCP server](tools/mcp/README.md).

![Bob against Sculta and Blender](bench/results/figures/summary.png)

## How to use it

You don't need to learn Bob. Your agent does.

**1. Install it.** Paste this to your coding agent (Claude Code, Codex, Cursor, or any agent with a
shell):

```
Install Bob from github.com/bndrwe/bob by running its installer: tools/install.sh on Linux or
macOS, tools/install.ps1 in PowerShell on Windows. Then run `bob spec` to learn the language.
```

It runs on Linux and in cloud agents, on Windows and on macOS, as one small program each. Using Claude Desktop, Cursor
or another MCP app? The installer also sets up Bob's [MCP server](tools/mcp/README.md) and prints
the line to add.

**2. Ask for what you want, in plain words.**

> A white ceramic coffee mug on a walnut table, soft morning light from a window. Render it at
> 1080p and give me a GLB I can open in Blender.

> A wall bracket for a 25 mm pipe with two screw holes, as an STL I can 3D print.

> A 5 second camera orbit around a brass desk lamp, as a looping GIF.

**3. Your agent builds it with Bob.** It writes a few lines of Bob script and runs it. Bob builds
each part, usually in milliseconds, and reports back on each one: is it a closed solid, how many pieces,
how many holes, its volume and size, and whether two parts almost touch without being joined.
That last one catches mistakes a person would only notice in the picture:

```
warning: parts "mug" and "handle" almost touch (gap 0.0055); join them with add() or move one
- mug: F=98 WT=ok vol=0.167 bbox=[-0.4,-0.4,0]..[0.4,0.4,1]
- handle: F=290 WT=ok vol=0.005 bbox=[0.41,-0.05,0.2]..[0.64,0.05,0.8]
```

The agent reads that, attaches the handle, and runs it again:

```
- mug: F=400 WT=ok g=1 vol=0.172 bbox=[-0.4,-0.4,0]..[0.62,0.4,1]
```

One solid part with one hole through it (`g=1`, the handle loop). Then Bob renders the scene.

**4. Get your files.** Pictures as PNG, animations as GIF or video, and models as GLB, STL, OBJ,
3MF, STEP or USDZ for Blender, a 3D printer, CAD, a game engine, an iPhone or a web page.

**See it live.** `bob-live scene.pipe` opens the scene in a live window on Windows, Linux and macOS
and updates it on every save;
`--lan` shows it on your phone too ([live preview](tools/live/README.md)).
`bob-live scene.pipe --page scene.html` writes the view as one file you can send to anyone; it opens
in any browser, with nothing to install.

**5. Change it by asking.** "Make the mug blue and the handle thicker." The agent edits the script
and Bob rebuilds it, usually in well under a second. To edit by hand, open the GLB in Blender; Bob's add-on
brings in its materials, camera and lights ([details](#using-bobs-files-in-other-tools)).

<details>
<summary><b>Install it yourself</b></summary>

On Linux or macOS:

```sh
curl -fsSL https://raw.githubusercontent.com/bndrwe/bob/main/tools/install.sh | sh
```

On Windows, in PowerShell:

```powershell
irm https://raw.githubusercontent.com/bndrwe/bob/main/tools/install.ps1 | iex
```

Each system gets one small program of its own that needs nothing beside it, checked against the release's
SHA256SUMS: 64-bit Linux, Windows (`bob.exe`) and macOS, with [Metal](tools/metal/README.md) on Apple
Silicon. The Linux file is the one that is proved. The others are [the same sources](tools/native/README.md)
compiled with rustc, and experimental until people have used them. GitHub's machines build and test them for each
release, and only a program that gives the same models as the Linux file, byte for byte, is put on it. Processors
without AVX2 get such a program too, on Linux and Windows: the installers look at the processor. Where
there is none that runs, the installers go back to the Linux file, in WSL on Windows and in Docker on a Mac. They
also save `skills/bob/SKILL.md` as a Claude Code skill; for other agents, put it wherever the agent reads its
instructions.

To render on a graphics card, add `bob-gpu`. It is a program of its own next to `bob`
and needs only the card's driver, or on Linux with an AMD card ROCm's HIP library. For Linux
([Windows](tools/gpu/README.md)):

```sh
curl -fL --create-dirs -o ~/.local/bin/bob-gpu https://github.com/bndrwe/bob/releases/download/v1.4/bob-gpu-linux-x86_64
chmod +x ~/.local/bin/bob-gpu
bob-gpu devices                             # the cards that it can use
bob-gpu render --out house.png house.pipe
```

Its check has passed on NVIDIA RTX 2050, 4070 and 4090 laptop cards, on Windows 11 and in WSL. Users also
report that it passed on a Radeon 880M on Linux and a Radeon RX 6900 XT on Windows 11. AMD stays experimental
until more cards have run. `bob-gpu check` [tries yours](tools/gpu/README.md#try-your-card) and writes one file to send.

For FBX files with rigs, clips and blend shapes there is `bob-fbx`, a program of its own too. For Linux
([Windows and macOS](docs/FBX.md)):

```sh
curl -fL --create-dirs -o ~/.local/bin/bob-fbx https://github.com/bndrwe/bob/releases/download/v1.4/bob-fbx-linux-x86_64
chmod +x ~/.local/bin/bob-fbx
bob-fbx eval --scene --out scene.fbx scene.pipe
```

To download the binary by hand, take it from the
[latest release](https://github.com/bndrwe/bob/releases/latest). Each new binary on `main` is
kept in [`dist/`](dist) and published as a release automatically.

```sh
curl -LO https://github.com/bndrwe/bob/releases/latest/download/bob-linux-x86_64
curl -LO https://github.com/bndrwe/bob/releases/latest/download/SHA256SUMS
sha256sum -c --ignore-missing SHA256SUMS && chmod +x bob-linux-x86_64
```

If it stops with "Illegal instruction", the processor has no AVX2: take `bob-linux-x86_64-noavx` instead.

</details>

<details>
<summary><b>Write a script yourself</b></summary>

`plate.pipe`:

```
plate = box(4.0, 2.0, 0.4)
  | bevel(vertical, 0.3, segs=6)
  | cut(cyl(0.5, 0.6, segs=64))
  | cut(cyl(0.25, 0.6, segs=48), at=[(1.4,0.5,0),(-1.4,0.5,0),(1.4,-0.5,0),(-1.4,-0.5,0)])
  | mat("steel", metallic=1, roughness=0.3)
light("area", at=(-3,-4,5), look=(0,0,0), power=900, size=3)
camera((4.2,-5.0,3.4), (0,0,0), fov=34)
render(size=(1280,720), spp=64)
```

```sh
bob eval --json --out plate.glb --render plate.png plate.pipe
bob spec        # the language; bob spec gear for one name, bob spec all for every topic
```

`panel = box(1) | inset(top, 0.1, depth=-0.2)` recesses the top face with a 0.1-wide border.
Each selected face gets its own border. Positive depth raises the inner face, and
omitting depth leaves it flush. Select by normal with `top`, `bottom`, `left`, `right`,
`front`, `back` or `sides`, or use `all`.

More scenes are in [examples/](examples).

</details>

## What it does

- **Modeling:** boxes, cylinders, cones, spheres, tori, revolve, extrude, tubes, terrain,
  involute spur gears and screw threads, with sweeps along 3D paths, lofts through cross-sections,
  thickened sheets and spline and Bezier curves (with `resample` for even spacing) for organic parts, bend, twist, taper, curve and
  lattice deforms, instanced copies and 3D text. `join()` merges meshes without a boolean (fast for
  trees and foliage), and `group("arm/hand", [...], pivot=(x,y,z))` names a hierarchy with joint
  origins, so a character's arm turns at the shoulder in Blender or three.js. Files from other tools load with `load()`
  ([formats](#compatibility)). Union,
  cut and intersect with exact local booleans and a BSP
  fallback; a cut that touches a few faces of a large part redoes only those faces, and
  `cut([parts])` or `cut(part, at=[points])` subtracts overlapping tools correctly. Bevel, shell, solidify, subdivision surface, mirror, array and radial copies.
- **Checks:** every part reports watertightness, non-manifold and boundary edges, shell count,
  genus, volume and bounding box, and where a leak or a stray piece is, so an agent can see
  its own mistakes and fix them. `--full` adds vertex and triangle counts and surface area.
- **Materials:** colours are sRGB, as in CSS: `(0.8, 0.1, 0.1)` or `"#cc2222"`. A Principled-style BSDF (metal, roughness, glass, clearcoat, sheen, emission) with
  energy-conserving rough metals, measured metal edge tints, brushed metal (straight, spun or
  sunburst), uneven gloss for smudges and prints (`rough_var=`) and subsurface scattering for
  porcelain, marble and wax. Water and rough glass conserve energy, let sunlight reach the floor
  beneath them and show ripples. Procedural shaders
  (wood and floor planks, marble, brick, noise, voronoi, water ripples, wear and dirt, and more)
  and photo textures, HDR, PNG or JPEG: colour, roughness, normal and bump maps on a loaded OBJ by its own
  UVs, through cuts, joins and poses and into the GLB, or boxed onto any mesh with none
  (`tools/totex.py` converts photos).
- **Sketches and blends:** flat shapes with rounded corners, holes and offsets (`rect2d`, `circle2d`, `fillet2d`,
  `cut2d` and more) to extrude or sweep, and `smooth_add`, `smooth_cut` and `smooth_intersect` for shapes that flow
  into each other ([sketch_hinge.pipe](examples/sketch_hinge.pipe)).
- **Checks in the script:** `assert clearance(lid, box) >= 0.2` stops with a message when parts do not fit; also
  `connected`, `grounded`, `swing_clear`, `slide_clear` and sizes, volumes and sections.
- **UVs:** `unwrap()` lays a part flat for picture textures; the GLB carries the UVs.
- **Fur and grass:** `part | fur(length=, density=, curl=)` grows strands when the picture is made: coats, grass,
  carpet or plush. They follow poses and bend in the `wind()`. Files have the bare part, unless `fur(export=true)`
  puts about 20,000 of the strands in (`export=N` for another number), thicker, as closed tubes in up to eight colours:
  6 to 7 MB in a GLB. In a GLB they are part of the mesh and move with its bones. For a print they are mostly too thin.
- **Weather:** `snow()`, `rain()` (it wets what faces up, with puddles) and `fog()` in real sizes and speeds,
  lit by the lamps and the sun of the scene, with halos and beams. Fur and weather render on the CPU.
- **Buildings:** `mat("windows")` puts rooms and lamps behind the glass, and `grime=` ages brick and concrete.
  [buildings.pipe](examples/buildings.pipe) has a `building()` function to copy, which makes a whole house as separate parts.
- **Photo look:** `photo()` sets a room with a window, a lens focused on the subject and film tone.
  Wood grain follows each piece, copies differ a little, and edges are slightly rounded
  ([breakfast_photo.pipe](examples/breakfast_photo.pipe)); `round=0`, `wear=0` and `vary=0` turn these off.
- **Light and rendering:** point, spot, round or rectangular area and sun lights, rows of lights
  from one call (`light(at=[...])`), HDRI and physical skies. A path tracer
  with a BVH and denoiser on every core, depth of field, bloom, lens effects and AgX or ACES tone
  mapping. `--size 1920x1080` or `render(size=(3840,2160))`
  sets the image size, up to 8192x4096 pixels in all.
  `--fast` or `render(fast=true)` draws instead of tracing, on the CPU: shadows, reflections of the sky and
  lamps, glass and fur, without motion blur, lens blur, snow and rain (a warning says when a scene has them).
  `render(transparent=true)` writes an RGBA PNG for compositing: no ground or sky
  backdrop, while the sky still lights the model. There are GPU builds: [bob-gpu](tools/gpu/README.md), a
  separate download for NVIDIA and AMD cards on Linux and Windows (AMD is experimental). Also experimental: [Metal](tools/metal/README.md) for Apple Silicon and
  [CUDA/OptiX](tools/optix/README.md) for NVIDIA cards on Windows.
- **Physics:** `drop()` lets parts fall, hit each other, bounce, stack and roll. Name them, give a speed if they are
  thrown, and Bob works out the motion: a picture shows them at rest, a film or an animated GLB shows the fall. Up to
  1,000 parts, each solid and rigid; parts that stand still hold the others, a bowl for example
  ([falling_apples.pipe](examples/falling_apples.pipe), [wrecking_ball.pipe](examples/wrecking_ball.pipe),
  [dominoes.pipe](examples/dominoes.pipe)).
- **Animation:** anything can move, with keyframes, paths and motion blur; Bob writes PNG frames, a
  looping GIF, a Y4M video or an animated GLB
  ([below](#animation)).
- **Characters:** skeletons for a person, a bird, a four-legged animal or your own, poses, feet that
  stay planted, automatic skinning, ready-made motions (walk, run, idle, jump, wave, flap) and
  hair, ears and straps that swing. The GLB has the skin and one or more named clips (`bob spec rig`,
  [walk_cycle.pipe](examples/walk_cycle.pipe), [game_character.pipe](examples/game_character.pipe)).
- **Export:** compact GLB with PBR materials, lights and camera (corners that share a position and
  normal share one vertex, 16-bit indices when the mesh fits, and photo-texture paths in the
  material extras), binary FBX with rigs, clips and blend shapes ([`bob-fbx`](docs/FBX.md), a separate download),
  plus STL and OBJ. A scene with only a camera and lights still exports a valid GLB.

The language follows Sculta-Pipe (Sculta was formerly Forma), and Sculta scripts that use only
operations and options Bob has run unchanged, colours included.
`--strict` is the default; as in Sculta, `--no-strict` builds a self-crossing extrude2d or
revolve outline, with a warning, instead of rejecting it.

## Animation

Anything can move: `render(frames=48, fps=24)` reruns the script for every frame with `t`
(seconds) and `frame` set, so `| rot(0, 0, 90 * t)` spins a part. `--render clip.gif` writes a
looping GIF, `clip.y4m` a video (`ffmpeg -i clip.y4m clip.mp4`) and `f.png` numbered frames
(`bob spec anim`).

## Using Bob's files in other tools

- **Blender, three.js, Unity, Unreal, Godot:** use GLB. It carries meshes, PBR materials, lights
  and the camera. In Blender: File > Import > glTF. The GLB has UVs for parts
  with `unwrap()`. Bob boxes other textures on in world space; for an engine that needs UVs there too,
  `python3 tools/glb_uv.py in.glb out.glb` adds them with the same box projection.
  `python3 tools/glb_shapes.py` makes blendshapes (morph targets), such as a blink or a smile, from
  versions of one model ([how](docs/FAQ.md)).
  `python3 tools/glb_merge.py in.glb out.glb` joins the parts of one material into one mesh, for
  fewer draw calls in a game engine; the parts keep their named nodes.
  `bob eval --merge --out f.glb f.pipe` joins parts of any colours into one mesh with one material, and
  `python3 tools/glb_atlas.py in.glb out.glb` does so with textured parts too, in a texture atlas.
- **3D printing and slicers:** use 3MF or STL. `bob eval --scene --out model.3mf part.pipe` keeps each
  part's name and colour and writes millimetres, so set `units("mm")` (the default is metres). Every
  part must be watertight. It holds no printer settings or bed layout. `bob inspect --json part.stl`
  reports a file's bounds, volume and watertightness.
- **CAD:** STEP. Each part is a solid with its name, colour and size; coplanar triangles are one face,
  curved sides stay facets.
- **iPhone and iPad, USD tools:** USDZ or USDA, with names and plain materials, in metres.
- **Everything else:** OBJ, PLY, OFF, AMF, DAE, X3D or WRL.
- **From one to another:** `bob convert part.glb part.step --from mm`.

For a small, reproducible STL-to-slicer check, see the [3D printing handoff](docs/3d-printing.md).

`--out` saves only the last part of a script, since earlier parts are usually build steps. Parts bound
to a skeleton are all saved together. Add `--scene` to save every part:

```sh
bob eval --scene --out scene.glb scene.pipe
```

Many models in one call: list several scripts and an existing output folder, and add `--variant` (or
`--set`) to change a script's top-level values without editing it. Each run prints one JSON line,
and one failure does not stop the rest. Through MCP, one `eval` call takes the same list.

```sh
bob eval --out-dir out --variant w=0.8 --variant 'w=1.6;top="steel"' table.pipe chair.pipe
```

In a scene GLB, copies from one `inst` call share a mesh and material. Each copy keeps its own
node name and transform. Bob bakes a stretched copy separately when the stretch could change
crease angles or how a non-planar quad splits into triangles. Other parts that are equal up to
their place and material store their normals and triangles once.

To keep a two-colour `shader="noise"` pattern in a game engine, use
[glb_bake.py](tools/glb_bake.py) with NumPy and Pillow. Give the part non-overlapping UVs
in 0..1 with `unwrap()` or import a mesh with UVs. Run it where you would run `bob eval`.

```sh
python3 tools/glb_bake.py scene.pipe baked.glb --size 512
```

The tool runs `bob eval --scene` (Bob on PATH or in `$BOB`). It also accepts a Bob GLB as
input. Bake before merging parts. Each eligible static opaque primitive gets an embedded
sRGB base colour PNG. `--pad 4` extends colours four pixels around the islands. Parts it
skips are reported. Increase the size if an island falls between pixels.

Use an explicit `scale=` for a match. The tool samples the exported mesh in local space.
Bob's automatic scale and the orientation before a rotation are unavailable in the GLB.
Metallic and roughness factors stay as exported. The bake omits bump, wear and lighting.

Procedural shaders (wood, marble, windows and so on) are computed inside Bob, so other tools get
their base colour, with the shader's settings stored in the material's `extras`. Photo maps
(`texture=`, `rough_tex=`, `bump_tex=`) are stored there too, by the path the script gave. For Blender,
the add-on `tools/blender/bob_import.py` rebuilds those shaders and photo maps as editable node
materials, including materials set through helpers like `def oak(m) = mat(m, ...)`, can bake them
to image maps, and sets up Bob's camera, lights, sky and ground. Install it with Edit > Preferences > Add-ons >
Install, then use File > Import > Bob scene on a `--scene` GLB or a `.pipe`.
You can also [save a packed `.blend` file in the background](tools/blender/README.md#save-an-editable-file)
and set each part's origin to its centre or base.

## Benchmarks

32 test parts in `bench/tasks`, 5 runs each on a shared 4-core machine. Each figure is a geometric
mean over 31 parts; the chess pawn is left out because Blender's script for it uses no boolean, so
it is not the same job. Every engine starts, builds the part and saves a GLB.

| | Bob | Sculta 0.6.0 | Blender 4.0.2 |
|---|---|---|---|
| Whole run (start, build, save GLB) | 2.08 ms | 4.01 ms (1.9x slower) | 523 ms (252x slower) |
| Modeling step only | 0.81 ms | 1.42 ms (1.7x slower) | 24.4 ms (30x slower) |
| Peak memory | 1.21 MB | 8.12 MB (6.7x more) | 224 MB (186x more) |
| Cold start | 0.76 ms | 1.90 ms | 332 ms |
| Program size | 1.23 MB | 7.57 MB | 149 MB, plus 466 MB of libraries |
| Script size (words and symbols) | 70 | 70 (same script) | 719 with the bpy helpers it needs |
| Closed solids | 32 of 32 | 32 of 32 | 32 of 32 |

Bob is faster than Sculta on all 31 parts (1.3x to 2.8x) and faster than Blender on every part's
whole run (74x to 629x). The machine is shared, so single-part ratios carry some noise. These are
Bob's own test parts, small and quick to build, so Blender's startup time dominates its numbers.

The same scripts, unchanged, on Bob and on Sculta 0.6.0, from start to saved GLB (geometric mean):

| | Bob is faster by | Faster on |
|---|---|---|
| Sculta's own cut tests | 2.1x | 8 of 8 |
| Sculta's 100 larger models, up to 30 parts each | 2.0x | 98 of 100 |
| Scripts that grow: cuts, joins, spheres, loops | 2.2x | 18 of 18 |

A 400-point outline bevels in about 0.01 s, a plate with four 64-sided holes and `bevel(all)` builds
in about 0.03 s with exact rims, and a 384x192 sphere with 268 crater cuts in about 1.1 s.
Full method and per-part tables: [bench/results/BLENDER.md](bench/results/BLENDER.md).
Charts: [bench/results/figures/benchmarks.pdf](bench/results/figures/benchmarks.pdf).

To run them: `python3 bench/compare.py` checks and times every part against Sculta,
`python3 bench/blender_bench.py` adds Blender, and `bench/tests.sh` runs the regression suite.
Prerequisites are in [bench/README.md](bench/README.md).

## Compatibility

- **Runs on:** 64-bit Linux, Windows 10 or later and macOS 13 or later, on every 64-bit Intel and AMD processor and
  on Apple Silicon. Those without AVX2 (most before 2013, and cheap ones long after) have a slower program of their
  own on Linux and Windows, which is not the proved one. The programs for Windows and macOS are built and tested on GitHub's machines and
  experimental until people have used them ([details](tools/native/README.md)).
- **Renders on:** the CPU, on every core. Or a graphics card, with [`bob-gpu`](tools/gpu/README.md), a separate download: NVIDIA on Linux and
  Windows, AMD experimental. Experimental builds:
  [Metal on Apple Silicon](tools/metal/README.md) and [CUDA/OptiX on Windows with an NVIDIA card](tools/optix/README.md).
- **Imports:** GLB, glTF, STL, OBJ, 3MF, PLY and OFF, with `load("file.glb")` (`yup=true` turns Y-up files
  that do not say so). Shapes and materials, with the PNG and JPEG pictures of a GLB or glTF; no animation.
- **Exports:** GLB, STL, OBJ, 3MF, STEP, USDZ, USDA, PLY, OFF, AMF, DAE, X3D and WRL. `--draw f.svg` draws the
  front, right and top view with hidden lines and the overall size.
- **Sculta scripts:** scripts that use only operations and options Bob has run unchanged. An
  unknown option is an error that names it, never a silent change.
- **Materials:** one per part. `a | add(b)` keeps `a`'s and warns; keep differently coloured
  pieces as separate parts.

## Building

Bob is written in [Rattle](https://github.com/anthropics/rattle), Anthropic's verified systems
language. Every source file is `.rt`.

- `src/*.rt`: the modeller, booleans, exporters and path tracer. Only `cli.rt` does IO; every other
  module is confined. `bazel build //:bob_proved` proves every operator, index, cast and float
  operation safe. Where a bound depends on the input, `src/at.rt` and `src/conv.rt` check it at
  run time and panic, as Rust would.
- `kernel/`: Rattle with proved contracts for the closed-solid check and the GLB container. See
  [kernel/README.md](kernel/README.md).
- `heap/`: the memory allocator, a smaller version of the one in Rattle's library, with its proofs. See
  [heap/README.md](heap/README.md).

```sh
ln -s /path/to/rattle third_party/rattle   # a checkout of anthropics/rattle, with build/rattle bootstrapped
bazel build //:bob                         # optimized, proofs skipped
bazel build //:bob_with_symbols            # with function names, for profilers
bazel build //:bob_proved                  # proves the kernel's contracts and the whole program safe
```

## License

MIT. See [LICENSE](LICENSE).
