Bob 1.4

- **Physics:** `drop("brick")` makes parts fall, hit, bounce, stack and roll. A picture shows them at rest; a film or an animated GLB shows the fall. Try [falling_apples](https://github.com/bndrwe/bob/blob/main/examples/falling_apples.pipe), [wrecking_ball](https://github.com/bndrwe/bob/blob/main/examples/wrecking_ball.pipe) and [dominoes](https://github.com/bndrwe/bob/blob/main/examples/dominoes.pipe).
- **Models keep their pictures:** PNG and JPEG textures in GLB and glTF files now load, with roughness, normal maps and glow.
- **JPEG everywhere:** `texture=` takes JPEG files as well.
- **Holes in textures:** the alpha of a PNG cuts leaves, fences and lace, also for light and shadows.
- **Flat shapes:** `plane()` and `sheet()` can have no thickness, `flip()` turns a face around, and `mesh()` takes UVs.
- **Films:** what stands still is made once and kept for all frames.
- **Live preview:** flying starts from the view you are in, and renders keep the shape of the window.
- **Shader patterns in game engines:** `tools/glb_bake.py` bakes them into a GLB as textures.
- **Fewer tokens:** after an edit, the MCP server reports only the parts that changed.
- Many fixes in batch runs, the texture atlas, quick renders and the tools.

Thanks to Adam Hamilton, sivasaiboggu, YichengQiao, tingfeng, sangcodex, jpb1311, amShivRai, Spumiglio, SalmanDEmad, jzeng151, airworlds44, Simon Driescher, SiveAlice and RoamLoop Maintainers.

The proved program for 64-bit Linux is `bob-linux-x86_64` (1,232,658 bytes). Install: see the [README](https://github.com/bndrwe/bob#readme).
