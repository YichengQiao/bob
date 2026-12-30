# Optional static GLB optimization

```sh
bob eval --scene --optimize-static --out scene.glb scene.pipe
```

This opt-in pass runs only on GLB scene export. It is not a change to model construction,
validation, rendering, `--merge`, or other formats. Without `--scene` it has no effect.
It is intended for opaque, static environment geometry that is viewed from outside solid objects,
not for editable CAD, section views, collision meshes, or models whose inside surfaces are useful.

* A triangle is discarded only if its entire area and a small outward displacement fit inside
  one independently verified closed, outward-wound, axis-aligned eight-corner/six-quad box.
  Corner and plane certification is exact, and a bounding box alone is never treated as a solid.
  This also removes coincident internal faces between adjoining boxes, but not same-facing exterior
  faces, partly covered polygons, arbitrary boolean interiors, or rotated box approximations.
* Within one eligible part/material, weld positions by a 1 micrometre grid and existing normal
  matching; retain the first actual position, not grid coordinates. Fall back to the original weld
  if any triangle is degenerated or reversed. Coordinates may shift by grid-scale error; this is
  not an exact geometric round trip.
* Join exact coplanar, flat-normal, axis-aligned rectangular triangle pairs sharing a complete edge.
  This never fills holes via convex hull or combines materials; the search is bounded to parts with
  at most 4096 triangles. It can leave T-junctions on neighboring independent parts.
* Reorder triangles for simulated LRU16 post-transform cache locality only when the simulated miss
  count does not increase, then compact vertices in first-use order. Actual GPU cache behavior varies.

The original GLB path is retained for UV, textured, procedural, cutout, alpha/transmissive,
subsurface or thin materials. Explicit instancing, animations, skeletal bindings, fur/strand
primitives or merged export disable the pass for the whole scene. Materials of retained geometry and node names are
preserved; fully hidden parts become valid named nodes without geometry. Such intentionally culled
surfaces cannot subsequently be used for collision, disassembly, or interior views. Independent
part normal/index sharing may be reduced; GLB byte size is not guaranteed to shrink even when
triangle counts decrease. This is not a general polygon simplifier or watertight union.

Regression exercise (Python standard library):

```sh
BOB=/path/to/bob python3 bench/test_glb_optimize_static.py
```
