# A batch of instances from one mesh

Export a prototype once, then attach flat transform arrays with Python 3.8 or newer.
No renderer runs during export. A viewer must support
[EXT_mesh_gpu_instancing](https://github.com/KhronosGroup/glTF/tree/main/extensions/2.0/Vendor/EXT_mesh_gpu_instancing).
All copies share the mesh and its materials. Use Bob's ordinary `inst()` when
you need named parts that Bob can inspect, edit or export individually.

## From a Bob script

Save this example as `emitter.pipe`. Each tagged print supplies one field.
Other log lines are ignored.

```text
particle = box(0.25,0.125,0.5) | mat("gold")
print("instances.TRANSLATION", [0,0,0, 2,0,0, 0,1,0])
print("instances.ROTATION", [0,0,0,1, 0,0,1,0, 0,1,0,0])
print("instances.SCALE", [1,1,1, 2,1,1, 1,1,1])
print("instances._COLOR_0", [1,0,0,1, 0,1,0,1, 0,0,1,1])
print('instances.extras', '{"emitter":{"rate":120,"lifetime":2,"velocity":[0,1,0]}}')
```

Run these commands from the repository root with `bob` on the path.

```sh
bob eval --full --out particle.glb emitter.pipe > report.json
python3 tools/glb_instances.py particle.glb report.json batch.glb
```

The result contains one mesh node with three copies. The tool reads the arrays
from the report, so use the report and prototype from the same invocation.
It also accepts `-` for a JSON document on standard input. Finish writing the
prototype before starting the tool.

## From an external simulation

The second argument can instead be a JSON file containing the fields directly.
The same prototype works for any number of snapshots. For example, save the
following as `snapshots.py` and run `python3 snapshots.py` from the repository
root. Only the external loop holds state. Each output GLB is a static snapshot.

```python
from pathlib import Path
import sys

sys.path.insert(0, 'tools')
from glb_instances import add_instances
from glb_uv import read_glb, write_glb

position = [0.0, 0.0, 0.0, 2.0, 0.0, 0.0]
velocity = [0.0, 1.0, 0.0, 0.5, 0.0, 0.0]
for frame in range(3):
    doc, binary = read_glb('particle.glb')
    add_instances(doc, binary, {'TRANSLATION': position, 'extras': {'frame': frame}})
    write_glb(Path(f'batch-{frame}.glb'), doc, binary)
    position = [x + v / 60 for x, v in zip(position, velocity)]
```

## Data layout

Provide at least one transform. Each supplied array must describe the same
positive number of copies. The tool writes little-endian float32 accessors.

| Field | Values per copy | Default |
| --- | --- | --- |
| `TRANSLATION` | x, y, z | 0, 0, 0 |
| `ROTATION` | unit quaternion x, y, z, w | 0, 0, 0, 1 |
| `SCALE` | x, y, z | 1, 1, 1 |
| `_COLOR_0` | application-defined linear RGBA in [0, 1] | absent |

Values use glTF node-local axes and the units of the exported mesh. For an
untransformed Bob prototype, a Bob offset (x, y, z) maps to (x, z, −y).
The viewer applies the node transform after each instance transform. Supply
one unskinned mesh node with an embedded buffer. Other nodes, such as lights
and cameras, remain separate.

`extras` is a JSON object on the prototype node, shared by the batch. Existing
keys cannot be overwritten. The host chooses how to interpret these fields
and `_COLOR_0`. Bob's live viewer reads the transforms and uses the shared
material. It does not apply per-instance tint or simulate particles.

Run `python3 tools/test_glb_instances.py` for the file and validation tests.
Set `BOB` to the executable path to include the script round trip.
