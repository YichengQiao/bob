"""Load an evaluated Bob scene for OptiX, in metres with +Z up.

Bob owns the language and tessellation. We read only its own --scene GLB and
use Bob print probes for settings that cannot be represented there. As with
--scene, prefix temporary solids with '_' to keep them out of the export.

On Linux and macOS use bob on PATH or set BOB to a single executable path.
On Windows the default WSL distribution runs ~/.local/bin/bob, as installed
by tools/install.ps1. Set BOB to an absolute Linux path to override it.
"""

import json
import math
import os
import re
import secrets
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from bob_command import bob_command as _bob_command

_WINDOWS = os.name == "nt"
_TIMEOUT = 120
# Bob strings are single- or double-quoted with no escape processing.
_TOKEN = re.compile(r"""#[^\n]*|"[^"]*"|'[^']*'|[A-Za-z_]\w*|==|!=|<=|>=|\n|\S""")
_POSITIONAL = {
    "light": ("kind",),
    "sun": ("dir",),
    "camera": ("at", "look"),
    "ground": ("name",),
    "world": (),
    "render": (),
    "mat": ("name",),
}
_ALIASES = {"lamp": "light", "sky": "world", "settings": "render", "material": "mat"}
_LOSSY = {
    "shader",
    "texture",
    "rough_tex",
    "clearcoat_tex",
    "bump_tex",
    "normal_tex",
    "wear",
    "dirt",
    "subsurface",
    "aniso",
    "edge",
    "bump",
    "depth",
}
_MAT_PROBES = _LOSSY | {"name", "round"}


def _instrument(source):
    """Wrap setting expressions without re-evaluating them or parsing Bob math.

    The probe returns its argument unchanged. Mark each call's last observed
    value without adding keywords to the original Bob operation.
    Use offset insertions to preserve original comments and error line numbers.
    """
    probe = "_gpu" + secrets.token_hex(8)
    tokens = [m for m in _TOKEN.finditer(source) if not m[0].startswith("#")]
    calls, insertions, stack = [], {}, []
    declared = set()
    target = None
    prev = prev2 = ""

    def insert(offset, text, *, outer=False):
        pieces = insertions.setdefault(offset, [])
        pieces.insert(0 if outer else len(pieces), text)

    for i, match in enumerate(tokens):
        value = match[0]
        if value in ("\n", ";"):
            continue
        if not stack and value == "=":
            target = prev
        if prev == "def":
            declared.add(value)
            target = None
        if value in ("(", "[", "{"):
            name = _ALIASES.get(prev, prev) if value == "(" and prev not in declared else ""
            stack.append((name, prev2 == "|", [i]))
        elif value == "," and stack:
            stack[-1][2].append(i)
        elif value in (")", "]", "}") and stack:
            name, piped, separators = stack.pop()
            if name in _POSITIONAL:
                call_id = len(calls)
                calls.append((name, target))
                pos = 0 if name != "mat" or piped else -1
                last_pos = last_kw = None
                for left, right in zip(separators, separators[1:] + [i]):
                    params = [t for t in tokens[left + 1 : right] if t[0] != "\n"]
                    if not params:
                        continue
                    keyword = len(params) >= 3 and params[1][0] == "="
                    if keyword:
                        key = params[0][0]
                        params = params[2:]
                    else:
                        slots = _POSITIONAL[name]
                        key = slots[pos] if 0 <= pos < len(slots) else None
                        pos += 1
                    if not key or not re.fullmatch(r"[a-zA-Z_]\w*", key):
                        continue
                    if name == "mat" and key not in _MAT_PROBES:
                        continue
                    start, end = params[0].start(), params[-1].end()
                    insert(start, f"{probe}(", outer=True)
                    insert(end, f',"{probe}:{call_id}:{key}")')
                    if keyword:
                        last_kw = (start, end)
                    else:
                        last_pos = (start, end)
                # Bob evaluates positional arguments before keywords. Finish
                # inside the last probe to avoid copying the output mesh.
                if last_kw or last_pos:
                    start, end = last_kw or last_pos
                    insert(start, "[", outer=True)
                    insert(end, f',print("{probe}:{call_id}:")][0]')
                elif name != "mat":
                    # Zero-argument calls such as sun() still apply defaults.
                    insert(match.end(), f'|{probe}("{probe}:{call_id}:")')
        prev2, prev = prev, value

    if not insertions:
        return source, probe, calls
    if "print" in declared:
        raise ValueError(
            "Bob scene probes require the built-in print function. Rename def print()."
        )
    out = [f"def {probe}(v,tag)=[print(tag,v),v][1];"]
    last = 0
    for offset in sorted(insertions):
        out.append(source[last:offset])
        out.extend(insertions[offset])
        last = offset
    out.append(source[last:])
    return "".join(out), probe, calls


def _value(raw):
    raw = raw.strip()
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def probe_values(log, prefix):
    """Collect unique print("prefix:name", value) lines from a scene log."""
    result = {}
    for line in log:
        if line.startswith(prefix + ":"):
            name, _, raw = line[len(prefix) + 1 :].partition(" ")
            if name in result:
                raise ValueError(f"Duplicate Bob probe value for {name}")
            result[name] = _value(raw)
    return result


_COLOURS = ("color", "color2", "emissive", "edge", "sss_color", "top", "horizon", "bottom", "fog_color", "glow", "sun_color")


def _linear(opts):
    """Script colours are sRGB (numbers 0..1 or "#rrggbb"), as Bob reads them; the GPU wants linear."""
    for k in _COLOURS:
        v = opts.get(k)
        if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v):
            v = [int(v[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            v = [v] * 3
        if isinstance(v, list) and len(v) >= 3 and all(isinstance(x, (int, float)) for x in v[:3]):
            opts[k] = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in v[:3]] + v[3:]


def _settings(log, probe, calls, warnings):
    scene = {"camera": {}, "ground": {}, "world": {}, "render": {}, "lights": []}
    pending = [{} for _ in calls]
    rounds = {}
    for line in log:
        if not line.startswith(probe + ":"):
            continue
        tag, _, raw = line.partition(" ")
        _, index, key = tag.split(":")
        i = int(index)
        if key:
            pending[i][key] = _value(raw)
            continue
        name, target = calls[i]
        opts, pending[i] = pending[i], {}
        _linear(opts)
        if name in ("mat", "ground"):
            effects = {k for k in _LOSSY if opts.get(k)}
            if name == "ground":
                effects.update(set(opts) - {"color", "roughness", "metallic"})
            else:
                # GLB extras below identify procedural presets as well as explicit shaders.
                effects.discard("shader")
                preset = str(opts.get("name", "")).lower()
                if "brushed" in preset and "aniso" not in opts:
                    effects.add("aniso")
                if (
                    any(m in preset for m in ("marble", "ceramic", "porcelain"))
                    and "subsurface" not in opts
                ):
                    effects.add("subsurface")
                if "water" in preset and "depth" not in opts:
                    effects.add("depth")
            if effects:
                label = "ground" if name == "ground" else "material"
                warnings.append(f"GPU {label} approximation for " + ", ".join(sorted(effects)))
        if name in ("light", "sun"):
            if name == "sun":
                opts.update(kind="sun", radius=opts.get("angle", 0.5))
                opts.setdefault("color", [1, 0.96, 0.9])
                opts.setdefault("dir", [-0.4, 0.5, -0.75])
                opts.setdefault("power", opts.pop("strength", 3))
            else:
                opts.setdefault("kind", "point")
                if "strength" in opts:
                    opts["power"] = opts.pop("strength")
            scene["lights"].append(opts)
        elif name == "mat":
            if target and "round" in opts:
                rounds[target] = float(opts["round"])
        else:
            if name == "world" and "color" in opts:
                color = opts.pop("color")
                for k in ("top", "horizon", "bottom"):
                    opts.setdefault(k, color)
            if name == "ground":
                scene["render"]["ground"] = True
            if name == "camera" and not scene["camera"]:
                # Bob defaults an omitted look point to the origin. glTF only stores
                # a direction, which cannot recover the focal distance otherwise.
                opts.setdefault("look", [0, 0, 0])
            if name == "render" and isinstance(opts.get("size"), (int, float)):
                opts["size"] = [int(opts["size"])] * 2
            scene[name].update(opts)
    return scene, rounds


def _check_time(frame, frames, fps):
    for key, value, limit in (("frames", frames, 10000), ("fps", fps, 1000)):
        if value is not None and (type(value) is not int or not 1 <= value <= limit):
            raise ValueError(f"{key} must be an integer from 1 to {limit}")
    if type(frame) is not int or not 0 <= frame < (frames or 1):
        raise ValueError("frame must be a zero-based index below frames")


def _evaluate(source, *, frame=0, frames=None, fps=None):
    _check_time(frame, frames, fps)
    # Each OptiX frame needs one scene. Otherwise Bob builds the whole GLB
    # animation on every call, even evaluating frames we did not ask for.
    # Named clips set their own local frame counts in the interpreter.
    if not any(m[0] == "clips" for m in _TOKEN.finditer(source)):
        if frames and frames > 1:
            source = f"frames={frames};" + source
        frames = 1
    # Bob resolves variables before time names. User bindings still win.
    if frame:
        source = f"frame={frame};t={frame}/fps;" + source
    # Bob only opens textures for its own renderer. Keep the GLB separate
    # from the source, even for a script in a read-only directory.
    with tempfile.TemporaryDirectory(prefix="bob-optix-") as work:
        out = Path(work) / "scene.glb"
        # WSL may retain its cwd briefly after exit. Use the parent on Windows.
        cwd = out.parent.parent if _WINDOWS else out.parent
        cmd = [
            *_bob_command(),
            "eval",
            "--full",
            "--scene",
            "--out",
            out.relative_to(cwd).as_posix(),
        ]
        if frames is not None:
            cmd.extend(["--frames", str(frames)])
        if fps is not None:
            cmd.extend(["--fps", str(fps)])
        cmd.append("-")
        try:
            proc = subprocess.run(
                cmd,
                input=source.encode("utf-8"),
                cwd=cwd,
                capture_output=True,
                timeout=_TIMEOUT,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"Bob scene evaluation timed out after {_TIMEOUT} seconds.") from exc
        except OSError as exc:
            raise RuntimeError(f"Cannot start {cmd[0]} for scene evaluation: {exc}") from exc
        errors = proc.stderr.decode("utf-8", errors="replace").strip()
        try:
            result = json.loads(proc.stdout)
        except ValueError as exc:
            hint = " Check Bob in the default WSL distribution." if _WINDOWS else ""
            raise RuntimeError(errors or f"Bob did not return a valid JSON scene.{hint}") from exc
        if not isinstance(result, dict):
            raise TypeError("Unexpected Bob JSON response. Check the BOB executable.")
        if proc.returncode or not result.get("ok"):
            raise ValueError(result.get("error") or errors or "Bob evaluation failed")
        if not out.is_file():
            raise RuntimeError("Bob returned success without writing the scene GLB.")
        raw = out.read_bytes()
    return result, raw, ["warning: " + w for w in result["warnings"]] + errors.splitlines()


def _zup(v):
    return [v[0], -v[2], v[1]]


def _direction(node):
    # Rotate glTF's local -Z with its XYZW unit quaternion.
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    return _zup([-2 * (x * z + w * y), 2 * (w * x - y * z), 2 * (x * x + y * y) - 1])


def _units_node(doc):
    """The node that scales a scene with units() to metres. This renderer keeps the script's units."""
    roots = doc["scenes"][doc["scene"]].get("nodes", [])
    node = doc["nodes"][roots[0]] if len(roots) == 1 else {}
    return node if node.get("name") == "units" and "scale" in node else None


def _fallback(doc, result, scene, warnings):
    lights = []
    units = _units_node(doc)
    metres = units["scale"][0] if units else 1
    punctual = doc.get("extensions", {}).get("KHR_lights_punctual", {}).get("lights", [])
    for node in doc.get("nodes", []):
        if "camera" in node:
            camera = scene["camera"]
            pos = _zup(node["translation"])
            camera.setdefault("at", pos)
            camera.setdefault("look", [a + b for a, b in zip(pos, _direction(node))])
            cam = doc["cameras"][node["camera"]]["perspective"]
            camera.setdefault("fov", math.degrees(cam["yfov"]))
        light = node.get("extensions", {}).get("KHR_lights_punctual")
        if light:
            entry = punctual[light["light"]]
            kind = entry["name"].rsplit("_", 1)[0]
            factor = {"area": 2 * math.pi / metres**2, "sun": 1}.get(kind, 4 * math.pi / metres**2)
            opts = {
                "kind": kind,
                "at": _zup(node["translation"]),
                "dir": _direction(node),
                "color": entry["color"],
                "power": entry["intensity"] * factor,
            }
            if kind == "spot":
                spot = entry["spot"]
                outer = spot["outerConeAngle"]
                opts.update(
                    angle=2 * math.degrees(outer),
                    blend=1 - spot["innerConeAngle"] / outer if outer else 0,
                )
            lights.append(opts)
    # Bob appends the world sun to its glTF lights, outside the explicit lights.
    if len(scene["lights"]) != result["lights"]:
        scene["lights"] = lights[: result["lights"]]
        warnings.append("Using GLB light approximations. Area sizes and radii may differ.")
    if len(lights) > result["lights"] and not scene["world"]:
        scene["lights"].extend(lights[result["lights"] :])


def _group_offsets(doc):
    """Accumulate Bob's parent-relative group pivots in GLB coordinates."""
    nodes = doc.get("nodes", [])
    units = _units_node(doc)
    offsets = {}
    pending = [(i, None) for i in doc["scenes"][doc["scene"]].get("nodes", [])]
    while pending:
        i, parent = pending.pop()
        if type(i) is not int or not 0 <= i < len(nodes) or i in offsets:
            raise ValueError("Invalid Bob group hierarchy")
        offsets[i] = parent
        node = nodes[i]
        if not node.get("children"):
            continue  # Includes camera and light nodes with their own transforms.
        if node is units:
            pending.extend((child, None) for child in node["children"])
            continue
        if {"matrix", "rotation", "scale", "mesh"}.intersection(node):
            raise ValueError("Expected a translation-only Bob group")
        shift = node.get("translation", (0, 0, 0))
        if len(shift) != 3 or not all(math.isfinite(v) for v in shift):
            raise ValueError("Invalid Bob group translation")
        if parent is not None:
            shift = tuple(a + b for a, b in zip(parent, shift))
        pending.extend((child, shift) for child in node["children"])
    return offsets


def _geometry(raw, scene, rounds, warnings):
    import numpy as np

    if len(raw) < 28:
        raise ValueError("Truncated Bob GLB header")
    magic, version, total, length, chunk = struct.unpack_from("<4s3I4s", raw)
    # A scene without meshes has only the JSON chunk (Bob 1.0.1).
    bare = total == 20 + length
    if (magic, version, total, chunk) != (b"glTF", 2, len(raw), b"JSON") or (length > total - 28 and not bare):
        raise ValueError("Invalid Bob GLB header")
    if not bare and struct.unpack_from("<I4s", raw, 20 + length) != (total - 28 - length, b"BIN\0"):
        raise ValueError("Invalid Bob GLB binary chunk")
    doc = json.loads(raw[20 : 20 + length])
    payload = memoryview(raw)[28 + length :]

    def array(index, indices=False):
        acc = doc["accessors"][index]
        view = doc["bufferViews"][acc["bufferView"]]
        # Indices are 32-bit, or 16-bit when a mesh has at most 65,535 vertices (Bob 1.0.1).
        short = indices and acc["componentType"] == 5123
        layout = ((5123, "SCALAR", 2) if short else (5125, "SCALAR", 4)) if indices else (5126, "VEC3", 12)
        offset, count = view.get("byteOffset", 0), acc["count"]
        if (
            (acc["componentType"], acc["type"], view.get("byteStride", layout[2])) != layout
            or view["buffer"] != 0
            or acc.get("byteOffset", 0)
            or "sparse" in acc
            or count < 0
            or offset < 0
            or count * layout[2] != view["byteLength"]
            or offset + view["byteLength"] > len(payload)
        ):
            raise ValueError("Unexpected Bob GLB accessor layout")
        if indices:
            return np.frombuffer(payload, "<u2" if short else "<u4", count, offset)
        return np.frombuffer(payload, "<f4", count * 3, offset).reshape(-1, 3)

    verts, normals, ids = [], [], []
    # Keep a material slot per part even when several nodes use the same mesh.
    # The modeling tools look up the slot by node name, as do the round probes.
    mats, mesh_names = [], []
    offsets = _group_offsets(doc)
    for i, node in enumerate(doc.get("nodes", [])):
        if "mesh" not in node:
            continue
        if {"rotation", "translation", "scale"}.intersection(node):
            raise ValueError("Expected a Bob mesh matrix or baked vertices")
        mesh = doc["meshes"][node["mesh"]]
        name = node.get("name", mesh["name"])
        offset = offsets[i]
        matrix = None
        if "matrix" in node:
            values = np.asarray(node["matrix"], dtype=float)
            if values.shape != (16,) or not np.isfinite(values).all():
                raise ValueError("Invalid Bob mesh matrix")
            matrix = values.reshape(4, 4).T  # glTF stores columns
            if not np.array_equal(matrix[3], [0, 0, 0, 1]):
                raise ValueError("Expected an affine Bob mesh matrix")
            # Compose before rounding instance positions to float32.
            if offset is not None:
                matrix[:3, 3] += offset
            try:
                normal = np.linalg.inv(matrix[:3, :3]).T
            except np.linalg.LinAlgError as exc:
                raise ValueError("Singular Bob mesh matrix") from exc
        for prim in mesh["primitives"]:
            idx = array(prim["indices"], indices=True)
            if idx.size % 3 or prim.get("mode", 4) != 4:
                raise ValueError("Expected Bob GLB triangles")
            for attr, arrays in [("POSITION", verts), ("NORMAL", normals)]:
                source = array(prim["attributes"][attr])
                # Keep the indexing error for a reference into an empty accessor.
                xyz = source.take(idx, axis=0) if source.size else source[idx]
                if matrix is not None:
                    if attr == "POSITION":
                        xyz[:] = xyz @ matrix[:3, :3].T + matrix[:3, 3]
                    else:
                        transformed = xyz @ normal.T
                        xyz[:] = transformed / np.linalg.norm(transformed, axis=1, keepdims=True)
                elif attr == "POSITION" and offset is not None:
                    xyz += offset
                xyz[:, 1], xyz[:, 2] = -xyz[:, 2], xyz[:, 1].copy()
                arrays.append(xyz)
            ids.append(np.full(idx.size // 3, len(mats), dtype=np.uint32))
            mesh_names.append(name)
            mat = doc["materials"][prim["material"]].copy()
            mat["round"] = rounds.get(name, 0.0)
            mats.append(mat)
            if mat.get("extras", {}).get("bob_shader"):
                warnings.append(f"Using the mean color for procedural material {mat['name']}.")
    if not ids or not any(x.size for x in ids):
        raise ValueError(
            "No triangles to render. Assign a solid to a name without a leading underscore."
        )
    scene.update(
        vertices=verts[0] if len(verts) == 1 else np.concatenate(verts),
        normals=normals[0] if len(normals) == 1 else np.concatenate(normals),
        ids=ids[0] if len(ids) == 1 else np.concatenate(ids),
        materials=mats,
        mesh_names=mesh_names,
    )
    if not (np.isfinite(scene["vertices"]).all() and np.isfinite(scene["normals"]).all()):
        raise ValueError("Bob returned non-finite triangle data")
    return doc


def read_scene(path: Path, *, frame=0, frames=None, fps=None, source=None, log=None) -> dict:
    """Evaluate one Bob frame, returning triangle buffers and scene metadata.

    Supply source to reuse the same script snapshot across all frames. If log
    is a list, append the script's print output without private scene probes.
    """
    if source is None:
        source = Path(path).read_text(encoding="utf-8-sig")
    instrumented, probe, calls = _instrument(source)
    try:
        if _WINDOWS and "numpy" not in sys.modules:
            # Let the evaluator run while the command imports the mesh library.
            from concurrent.futures import ThreadPoolExecutor
            from importlib import import_module

            with ThreadPoolExecutor(max_workers=1) as pool:
                job = pool.submit(_evaluate, instrumented, frame=frame, frames=frames, fps=fps)
                import_module("numpy")
                result, raw, warnings = job.result()
        else:
            result, raw, warnings = _evaluate(instrumented, frame=frame, frames=frames, fps=fps)
    except ValueError:
        if source == instrumented:
            raise
        result, raw, warnings = _evaluate(source, frame=frame, frames=frames, fps=fps)
        if any(name == "render" for name, _ in calls):
            # Do not silently replace an animation, size or sample count with defaults.
            raise ValueError("Cannot recover render settings. Use the standard Bob renderer.")
        warnings.append(
            "Bob could not expose scene settings. Using GLB defaults for missing fields."
        )
    scene, rounds = _settings(result["log"], probe, calls, warnings)
    try:
        doc = _geometry(raw, scene, rounds, warnings)
        _fallback(doc, result, scene, warnings)
    except (IndexError, KeyError, TypeError) as exc:
        raise ValueError(f"Unexpected Bob GLB scene layout: {exc}") from exc
    scene.update(parts=result["parts"], warnings=list(dict.fromkeys(warnings)))
    if log is not None:
        log.extend(line for line in result["log"] if not line.startswith(probe + ":"))
    return scene
