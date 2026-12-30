"""Model eligible Bob operations on CUDA and export the resulting solid."""

import json
import os
import struct
import tempfile
import time
from pathlib import Path

from bob_scene import read_scene


def _model(source, path, device, *, export=False, **time_args):
    if "terrain" in source:
        import terrain

        result = terrain.model(source, path, device, export=export, **time_args)
        if result is not None:
            return result
    if "add" in source and "cut" in source:
        import curve_model

        result = curve_model.model(source, path, device, export=export, **time_args)
        if result is not None:
            return result
    if "array" in source or "radial" in source:
        import pattern

        result = pattern.model(source, path, device, export=export, **time_args)
        if result is not None:
            return result
    import boolean_model

    return boolean_model.model(source, path, device, export=export, **time_args)


def scene_for_render(path, *, source, device, require_model=False, **time_args):
    """Rendering can mix CPU and GPU geometry. Explicit GPU requests are strict."""
    if require_model:
        result = _model(source, path, device, **time_args)
        if result is None:
            raise ValueError("Expected a supported terrain, pattern or Boolean operation")
        data, _, _, info = result
        data["modeling"] = info
        return data
    return read_scene(path, source=source, **time_args)


def _stl(stream, vertices, faces):
    import numpy as np

    stream.write(struct.pack("<80sI", b"Bob CUDA", len(faces)))
    dtype = np.dtype([("normal", "<f4", 3), ("points", "<f4", (3, 3)), ("attr", "<u2")])
    for i in range(0, len(faces), 65536):
        tri = vertices[faces[i : i + 65536]]
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        lengths = np.linalg.norm(n, axis=1, keepdims=True)
        if np.any(lengths == 0):
            raise ValueError("Degenerate triangle in GPU output")
        block = np.zeros(len(tri), dtype)
        block["normal"] = n / lengths
        block["points"] = tri
        stream.write(block)


def _glb(stream, data, name):
    """A single mesh, including split normals and the evaluated Bob PBR material."""

    import numpy as np

    def y_up(array):
        out = np.empty(array.shape, dtype="<f4")
        out[:, 0], out[:, 1], out[:, 2] = array[:, 0], array[:, 2], -array[:, 1]
        return out

    p, n = data["vertices"], data["normals"]
    # Bounds in Y-up coordinates. Negating Y swaps its minimum and maximum.
    x, y, z = p.T
    lo = np.array([x.min(), z.min(), -y.max()], dtype="<f4")
    hi = np.array([x.max(), z.max(), -y.min()], dtype="<f4")
    pb, nb, ib = len(p) * 12, len(n) * 12, len(p) * 4
    m = data["materials"][0].copy()
    m.pop("round", None)
    primitive = {"attributes": {"POSITION": 0, "NORMAL": 1}, "indices": 2, "material": 0}
    length = pb + nb + ib
    doc = {
        "asset": {"version": "2.0", "generator": "Bob CUDA"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": name}],
        "meshes": [{"name": name, "primitives": [primitive]}],
        "materials": [m],
        "buffers": [{"byteLength": length}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": pb, "target": 34962},
            {"buffer": 0, "byteOffset": pb, "byteLength": nb, "target": 34962},
            {
                "buffer": 0,
                "byteOffset": pb + nb,
                "byteLength": ib,
                "target": 34963,
            },
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(p),
                "type": "VEC3",
                "min": lo.tolist(),
                "max": hi.tolist(),
            },
            {"bufferView": 1, "componentType": 5126, "count": len(n), "type": "VEC3"},
            {"bufferView": 2, "componentType": 5125, "count": len(p), "type": "SCALAR"},
        ],
    }
    if m.get("extensions"):
        doc["extensionsUsed"] = sorted(m["extensions"])
    raw = json.dumps(doc, allow_nan=False, separators=(",", ":")).encode()
    raw += b" " * (-len(raw) % 4)
    stream.write(struct.pack("<4sIII4s", b"glTF", 2, 28 + len(raw) + length, len(raw), b"JSON"))
    stream.write(raw)
    stream.write(struct.pack("<I4s", length, b"BIN\0"))
    # Bound the scratch space even for terrain with millions of corners.
    batch = 65536
    for array in (p, n):
        for i in range(0, len(array), batch):
            stream.write(y_up(array[i : i + batch]))
    for i in range(0, len(p), batch):
        stream.write(np.arange(i, min(i + batch, len(p)), dtype="<u4"))


def export_model(path, output, device):
    start = time.perf_counter()
    ext = output.suffix.lower()
    if ext not in {".obj", ".stl", ".glb"}:
        raise ValueError("GPU modeling output must be OBJ, STL or GLB")
    if not output.parent.is_dir() or path.resolve() == output.resolve():
        raise ValueError("Choose a distinct file in an existing folder")
    source = path.read_text(encoding="utf-8-sig")
    result = _model(source, path, device, export=ext != ".glb")
    if result is None:
        raise ValueError(
            "No supported CUDA terrain, pattern or Boolean. Use bob eval without --gpu."
        )
    import numpy as np

    data, vertices, faces, info = result
    if len(data["mesh_names"]) != 1:
        raise ValueError(
            "GPU export requires a single visible part. Use bob eval for a full scene."
        )
    name = data["mesh_names"][0]
    if (
        vertices.ndim != 2
        or vertices.shape[1] != 3
        or not np.isfinite(vertices).all()
        or faces.ndim != 2
        or faces.shape[1] != 3
        or not len(faces)
        or faces.min() < 0
        or faces.max() >= len(vertices)
    ):
        raise ValueError("Invalid CUDA mesh")
    if ext != ".obj" and np.max(np.abs(vertices)) > np.finfo(np.float32).max:
        raise ValueError("Mesh exceeds float32 range")
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".bob-") as folder:
        tmp = Path(folder) / output.name
        with tmp.open("wb") as stream:
            if ext == ".obj":
                stream.write(f"o {name}\n".encode())
                np.savetxt(stream, vertices, fmt="v %.17g %.17g %.17g")
                np.savetxt(stream, faces + 1, fmt="f %u %u %u")
            elif ext == ".stl":
                if info.get("method") == "mesh":
                    import mesh_csg

                    mesh_csg.write_stl(stream, vertices, faces)
                else:
                    _stl(stream, vertices, faces)
            else:
                _glb(stream, data, name)
        os.replace(tmp, output)
    return {
        "ok": True,
        "backend": "NVIDIA CUDA",
        "device": info["device"],
        "ordinal": info["ordinal"],
        "modeling": info,
        "triangles": len(faces),
        "warnings": data["warnings"],
        "output": str(output),
        "written": [str(output)],
        "elapsed_ms": round(1000 * (time.perf_counter() - start), 3),
    }
