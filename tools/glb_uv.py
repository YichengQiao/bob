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
import os
import stat
import struct
import sys
from io import BytesIO

GLB_MAGIC = 0x46546C67
JSON_CHUNK = 0x4E4F534A
BIN_CHUNK = 0x004E4942
FLOAT = 5126


def read_glb(path):
    with open(path, 'rb') as src:
        # A Windows pipe can report seekable while its end is just the bytes
        # available so far. Only use the file size for regular files.
        info = os.fstat(src.fileno())
        if stat.S_ISREG(info.st_mode):
            f, total = src, info.st_size
        else:
            data = src.read()
            f, total = BytesIO(data), len(data)

        def read(size):
            data = bytearray(size)
            if f.readinto(data) != size:
                raise ValueError(f'{path}: truncated GLB')
            return data

        magic, version, length = struct.unpack('<III', read(12))
        if magic != GLB_MAGIC or version != 2:
            raise ValueError(f'{path}: not a glTF 2.0 GLB')
        if length > total:
            raise ValueError(f'{path}: truncated GLB')
        left, doc, binary = length - 12, None, bytearray()
        while left:
            if left < 8:
                raise ValueError(f'{path}: truncated GLB chunk header')
            size, kind = struct.unpack('<II', read(8))
            if size > left - 8:
                raise ValueError(f'{path}: GLB chunk exceeds file length')
            if kind == JSON_CHUNK:
                doc = json.loads(read(size))
            elif kind == BIN_CHUNK:
                binary = read(size)
            else:
                f.seek(size, 1)
            left -= 8 + size
    if doc is None:
        raise ValueError(f'{path}: no JSON chunk')
    # Appending UVs to a short BIN would fill missing data with texture coordinates.
    if doc.get('buffers'):
        first = doc['buffers'][0]
        if 'uri' not in first and first.get('byteLength', 0) > len(binary):
            raise ValueError(f'{path}: truncated GLB buffer')
    return doc, binary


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


def bob_axes(v):
    """glTF y-up back to Bob's z-up (the inverse of `yup` in src/export.rt)."""
    x, y, z = v
    return x, -z, y


def box_uv(p, n, scale):
    """The plane n faces most, as in render.rt `tri`; v flipped for glTF's top-left origin."""
    ax, ay, az = abs(n[0]), abs(n[1]), abs(n[2])
    if ax >= ay and ax >= az:
        u, v = p[1], p[2]
    elif ay >= az:
        u, v = p[0], p[2]
    else:
        u, v = p[0], p[1]
    return u / scale, -v / scale


def script_unit(doc):
    """Metres in one unit of the script: where that is not 1, Bob puts all under one node that scales by it."""
    roots = [doc['nodes'][i] for s in doc.get('scenes', []) for i in s.get('nodes', [])]
    return roots[0]['scale'][0] if len(roots) == 1 and roots[0].get('name') == 'units' and 'scale' in roots[0] else 1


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
    mesh does not move with its node; its vertices are in the scene as they are, at rest."""
    nodes = doc.get('nodes', [])
    world, todo = {}, [(i, IDENTITY) for i in set(range(len(nodes))) - {c for n in nodes for c in n.get('children', [])}]
    while todo:
        i, up = todo.pop()
        world[i] = times(up, node_matrix(nodes[i]))
        todo.extend((c, world[i]) for c in nodes[i].get('children', []))
    out = [{} for _ in doc.get('meshes', [])]
    for i, node in enumerate(nodes):
        if 'mesh' in node:
            m = IDENTITY if 'skin' in node else world.get(i, IDENTITY)
            out[node['mesh']].setdefault(m, []).append(node)
    return [list(p.items()) or [(IDENTITY, [])] for p in out]


def placed(m, pos, nrm):
    """Positions and normals in the scene; normals by the cofactors, right for uneven scales too."""
    if m == IDENTITY:
        return pos, nrm
    a, b, c = m[0:3], m[4:7], m[8:11]
    cross = lambda p, q: (p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0])
    ca, cb, cc = cross(b, c), cross(c, a), cross(a, b)
    return ([tuple(a[k] * x + b[k] * y + c[k] * z + m[12 + k] for k in range(3)) for x, y, z in pos],
            [tuple(ca[k] * x + cb[k] * y + cc[k] * z for k in range(3)) for x, y, z in nrm])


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
                packed.append(b''.join(struct.pack('<2f', *box_uv(bob_axes(p), bob_axes(n), s)) for p, n in zip(*placed(m, pos, nrm))))
            made.setdefault(tuple(packed), []).extend(nodes)
        for k, (packed, nodes) in enumerate(made.items()):
            own = [dict(prim, attributes=dict(prim['attributes'])) for prim in mesh['primitives']] if k else None
            for i, raw in zip(at, packed):
                binary.extend(b'\0' * (-len(binary) % 4))
                uvs = list(struct.iter_unpack('<2f', raw))
                doc.setdefault('bufferViews', []).append({'buffer': 0, 'byteOffset': len(binary), 'byteLength': len(raw), 'target': 34962})
                binary.extend(raw)
                doc.setdefault('accessors', []).append({
                    'bufferView': len(doc['bufferViews']) - 1, 'componentType': FLOAT, 'count': len(uvs), 'type': 'VEC2',
                    'min': [min(u for u, _ in uvs), min(v for _, v in uvs)],
                    'max': [max(u for u, _ in uvs), max(v for _, v in uvs)]})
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
    try:
        doc, binary = read_glb(a.src)
    except ValueError as e:
        ap.error(str(e))
    n = add_uvs(doc, binary, a.scale, a.double_sided)
    write_glb(a.dst, doc, binary)
    print(f'{a.dst}: TEXCOORD_0 added to {n} primitive(s)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
