#!/usr/bin/env python3
"""Add box-projected UVs to a Bob GLB so game engines can texture it.

Bob's GLBs carry positions and normals but no TEXCOORD_0. The path tracer
maps photo textures by triplanar (box) projection in world space, so a
mesh needs no UVs inside Bob; engines such as Unity, Godot or Unreal
need a UV set before they can put any texture on it.

This writes one TEXCOORD_0 per primitive by the same projection the
renderer uses (src/render.rt, `tri`): each vertex takes the plane its
normal faces most, with tiles `bob_tscale` units of the script wide (from the
material's extras, else --scale). Bob welds a vertex only where position
and normal match, so every vertex has one normal and one projection.
The places of the nodes (pivot(), group(), inst()) count: copies of one
mesh in several places share all but their UVs in the result.

It is the dominant-axis version of the renderer's blend: on flat faces
the two match exactly; where a smooth surface turns between axes the
renderer fades and this shows a seam. Tiles are square; a non-square
picture tiles as tall as its aspect in Bob.

--double-sided also marks every material doubleSided, for engines that
cull back faces of open or thin parts.

usage: glb_uv.py IN.glb OUT.glb [--scale METRES] [--double-sided]
"""
import argparse
import json
import math
import struct
import sys

GLB_MAGIC = 0x46546C67
JSON_CHUNK = 0x4E4F534A
BIN_CHUNK = 0x004E4942
FLOAT = 5126


def read_glb(path):
    data = open(path, 'rb').read()
    magic, version, length = struct.unpack_from('<III', data, 0)
    if magic != GLB_MAGIC or version != 2:
        raise ValueError(f'{path}: not a glTF 2.0 GLB')
    off, doc, binary = 12, None, b''
    while off < length:
        size, kind = struct.unpack_from('<II', data, off)
        if kind == JSON_CHUNK:
            doc = json.loads(data[off + 8:off + 8 + size])
        elif kind == BIN_CHUNK:
            binary = memoryview(data)[off + 8:off + 8 + size]
        off += 8 + size
    if off > len(data):
        raise ValueError(f'{path}: cut short')
    if doc is None:
        raise ValueError(f'{path}: no JSON chunk')
    return doc, bytearray(binary)


def write_glb(path, doc, binary):
    js = json.dumps(doc, separators=(',', ':')).encode()
    js += b' ' * (-len(js) % 4)
    padding = b'\0' * (-len(binary) % 4)
    if not isinstance(binary, (bytes, bytearray)):
        binary = bytes(binary)
    size = len(binary) + len(padding)
    total = 12 + 8 + len(js) + (8 + size if size else 0)
    out = struct.pack('<III', GLB_MAGIC, 2, total) + struct.pack('<II', len(js), JSON_CHUNK) + js
    if size:
        out += struct.pack('<II', size, BIN_CHUNK)
    with open(path, 'wb') as f:
        f.write(out)
        if size:
            f.write(binary)
            f.write(padding)


def packed_numbers(binary, form, start, stride, count):
    """Decode a complete, tightly packed accessor, or leave it to the per-item reader."""
    if not isinstance(binary, (bytes, bytearray)) or not all(isinstance(x, int) for x in (start, stride, count)):
        return None
    end = start + count * stride
    if stride != struct.calcsize(form) or not 0 <= start <= end <= len(binary):
        return None
    return list(struct.iter_unpack(form, memoryview(binary)[start:end]))


def read_vec3(doc, binary, index):
    acc = doc['accessors'][index]
    if acc['componentType'] != FLOAT or acc['type'] != 'VEC3':
        raise ValueError(f'accessor {index}: expected float VEC3')
    view = doc['bufferViews'][acc['bufferView']]
    start = view.get('byteOffset', 0) + acc.get('byteOffset', 0)
    stride = view.get('byteStride', 12)
    count = acc['count']
    packed = packed_numbers(binary, '<3f', start, stride, count)
    if packed is not None:
        return packed
    return [struct.unpack_from('<3f', binary, start + i * stride) for i in range(count)]


def floats32(raw):
    return memoryview(raw).cast('f') if sys.byteorder == 'little' else struct.unpack(f'<{len(raw) // 4}f', raw)


def box_uvs(pos, nrm, scale):
    """The UV of each vertex, packed: on the plane its normal faces most, as in render.rt `tri`, with v flipped
    for glTF's top-left origin. Bob's x, y, z are x, -z, y here (the inverse of `yup` in src/export.rt)."""
    uvs = []
    add = uvs.append
    for (x, y, z), (nx, ny, nz) in zip(pos, nrm):
        ax, ay, az = abs(nx), abs(nz), abs(ny)
        if ax >= ay and ax >= az:
            u, v = -z, -y
        elif ay >= az:
            u, v = x, -y
        else:
            u, v = x, z
        add(u / scale)
        add(v / scale)
    raw = struct.pack(f'<{len(uvs)}f', *uvs)
    values32 = floats32(raw)
    if not all(map(math.isfinite, values32)):
        raise ValueError('value outside the finite float32 range')
    return raw


def script_unit(doc):
    """Metres in one unit of the script: where that is not 1, Bob puts all under one node that scales by it."""
    # A second root rules out a units node. Don't collect an entire scene for each material.
    roots = (i for s in doc.get('scenes', []) for i in s.get('nodes', []))
    first = next(roots, None)
    if first is None or next(roots, None) is not None:
        return 1
    root = doc['nodes'][first]
    return root['scale'][0] if root.get('name') == 'units' and 'scale' in root else 1


def material_scale(doc, index, fallback):
    if index is None:
        return fallback
    extras = doc.get('materials', [])[index].get('extras') or {}
    s = extras.get('bob_tscale')
    return s * script_unit(doc) if isinstance(s, (int, float)) and s > 0 and math.isfinite(s) else fallback


IDENTITY = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)


def node_matrix(node):
    """The node's own transform as a glTF matrix (column-major)."""
    if 'matrix' in node:
        return tuple(node['matrix'])
    tx, ty, tz = node.get('translation', (0, 0, 0))
    x, y, z, w = node.get('rotation', (0, 0, 0, 1))
    sx, sy, sz = node.get('scale', (1, 1, 1))
    return ((1 - 2 * (y * y + z * z)) * sx, 2 * (x * y + z * w) * sx, 2 * (x * z - y * w) * sx, 0,
            2 * (x * y - z * w) * sy, (1 - 2 * (x * x + z * z)) * sy, 2 * (y * z + x * w) * sy, 0,
            2 * (x * z + y * w) * sz, 2 * (y * z - x * w) * sz, (1 - 2 * (x * x + y * y)) * sz, 0,
            tx, ty, tz, 1)


def times(a, b):
    return tuple(sum(a[4 * k + r] * b[4 * c + k] for k in range(4)) for c in range(4) for r in range(4))


def places(doc):
    """For each mesh, where its nodes put it in the scene: [(world matrix, [nodes])]. A skinned
    mesh ignores its node transform. Its rest vertices are in script units, with the same
    conversion to metres as the skeleton."""
    nodes = doc.get('nodes', [])
    world, todo = {}, [(i, IDENTITY) for i in set(range(len(nodes))) - {c for n in nodes for c in n.get('children', [])}]
    while todo:
        i, up = todo.pop()
        node = nodes[i]
        # glTF nodes with no local transform inherit their parent matrix unchanged.
        if node.keys().isdisjoint(('matrix', 'translation', 'rotation', 'scale')):
            world[i] = up
        else:
            world[i] = times(up, node_matrix(node))
        todo.extend((c, world[i]) for c in node.get('children', []))
    rest = node_matrix({'scale': [script_unit(doc)] * 3})
    out = [{} for _ in doc.get('meshes', [])]
    for i, node in enumerate(nodes):
        if 'mesh' in node:
            m = rest if 'skin' in node else world.get(i, IDENTITY)
            out[node['mesh']].setdefault(m, []).append(node)
    return [list(p.items()) or [(IDENTITY, [])] for p in out]


def placed(m, pos, nrm):
    """Positions and normals in the scene; normals by the cofactors, right for uneven scales too."""
    if m == IDENTITY:
        return pos, nrm
    a0, a1, a2, _, b0, b1, b2, _, c0, c1, c2, _, t0, t1, t2, _ = m
    p0, p1, p2 = b1 * c2 - b2 * c1, b2 * c0 - b0 * c2, b0 * c1 - b1 * c0
    q0, q1, q2 = c1 * a2 - c2 * a1, c2 * a0 - c0 * a2, c0 * a1 - c1 * a0
    r0, r1, r2 = a1 * b2 - a2 * b1, a2 * b0 - a0 * b2, a0 * b1 - a1 * b0
    return ([(a0 * x + b0 * y + c0 * z + t0, a1 * x + b1 * y + c1 * z + t1, a2 * x + b2 * y + c2 * z + t2) for x, y, z in pos],
            [(p0 * x + q0 * y + r0 * z, p1 * x + q1 * y + r1 * z, p2 * x + q2 * y + r2 * z) for x, y, z in nrm])


def add_uvs(doc, binary, scale=1.0, double_sided=False):
    """Give every primitive without TEXCOORD_0 a box-projected one. Returns how many got one.
    A mesh that several nodes put in different places becomes one mesh for each, which share
    all but their UVs."""
    done = 0
    for index, spots in enumerate(places(doc)):
        mesh = doc['meshes'][index]
        at = [i for i, prim in enumerate(mesh.get('primitives', []))
              if 'TEXCOORD_0' not in prim.get('attributes', {}) and {'POSITION', 'NORMAL'} <= prim.get('attributes', {}).keys()]
        if not at:
            continue
        wanting = [mesh['primitives'][i] for i in at]
        data = [(read_vec3(doc, binary, p['attributes']['POSITION']), read_vec3(doc, binary, p['attributes']['NORMAL'])) for p in wanting]
        made = {}
        for m, nodes in spots:
            packed = []
            for prim, (pos, nrm) in zip(wanting, data):
                s = material_scale(doc, prim.get('material'), scale)
                packed.append(box_uvs(*placed(m, pos, nrm), s))
            made.setdefault(tuple(packed), []).extend(nodes)
        for k, (packed, nodes) in enumerate(made.items()):
            own = [dict(prim, attributes=dict(prim['attributes'])) for prim in mesh['primitives']] if k else None
            for i, raw in zip(at, packed):
                binary.extend(b'\0' * (-len(binary) % 4))
                uvs = floats32(raw)
                u, v = uvs[::2], uvs[1::2]
                doc.setdefault('bufferViews', []).append({'buffer': 0, 'byteOffset': len(binary), 'byteLength': len(raw), 'target': 34962})
                binary.extend(raw)
                doc.setdefault('accessors', []).append({
                    'bufferView': len(doc['bufferViews']) - 1, 'componentType': FLOAT, 'count': len(uvs) // 2, 'type': 'VEC2',
                    'min': [min(u), min(v)], 'max': [max(u), max(v)]})
                target = own[i] if own else mesh['primitives'][i]
                target['attributes']['TEXCOORD_0'] = len(doc['accessors']) - 1
                done += 1
            if own:
                doc['meshes'].append(dict(mesh, primitives=own))
                for node in nodes:
                    node['mesh'] = len(doc['meshes']) - 1
    if double_sided:
        for mat in doc.get('materials', []):
            mat['doubleSided'] = True
    if doc.get('buffers'):
        doc['buffers'][0]['byteLength'] = len(binary)
    return done


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('src')
    ap.add_argument('dst')
    ap.add_argument('--scale', type=float, default=1.0, help='tile width in metres when a material has no bob_tscale (default 1)')
    ap.add_argument('--double-sided', action='store_true', help='mark every material doubleSided')
    a = ap.parse_args(argv)
    if not (a.scale > 0 and math.isfinite(a.scale)):
        ap.error('--scale must be a positive number')
    doc, binary = read_glb(a.src)
    n = add_uvs(doc, binary, a.scale, a.double_sided)
    write_glb(a.dst, doc, binary)
    print(f'{a.dst}: TEXCOORD_0 added to {n} primitive(s)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
