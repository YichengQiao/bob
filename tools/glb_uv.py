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
from array import array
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
    a0, a1, a2 = m[0], m[1], m[2]
    b0, b1, b2 = m[4], m[5], m[6]
    c0, c1, c2 = m[8], m[9], m[10]
    t0, t1, t2 = m[12], m[13], m[14]
    ca0, ca1, ca2 = b1 * c2 - b2 * c1, b2 * c0 - b0 * c2, b0 * c1 - b1 * c0
    cb0, cb1, cb2 = c1 * a2 - c2 * a1, c2 * a0 - c0 * a2, c0 * a1 - c1 * a0
    cc0, cc1, cc2 = a1 * b2 - a2 * b1, a2 * b0 - a0 * b2, a0 * b1 - a1 * b0
    return (
        [(a0 * x + b0 * y + c0 * z + t0, a1 * x + b1 * y + c1 * z + t1, a2 * x + b2 * y + c2 * z + t2) for x, y, z in pos],
        [(ca0 * x + cb0 * y + cc0 * z, ca1 * x + cb1 * y + cc1 * z, ca2 * x + cb2 * y + cc2 * z) for x, y, z in nrm],
    )


def pack_floats(values, width, bounds=True):
    """Little-endian glTF floats and optional bounds on the values actually stored."""
    data = array('f', values)
    # A finite Python float can round to infinity in an array of singles.
    if not all(map(math.isfinite, data)):
        raise ValueError('value outside the finite float32 range')
    lo, hi = [], []
    if bounds:
        for i in range(width):
            column = data[i::width]
            lo.append(min(column))
            hi.append(max(column))
    if sys.byteorder != 'little':
        data.byteswap()
    return data.tobytes(), lo, hi


def _pack_box_uvs(pos, nrm, scale):
    """Pack box-projected UVs (glTF y-up -> Bob z-up, dominant face, v flipped) and return (raw, count, mins, maxs)."""
    flat = []
    append = flat.append
    for (px, py, pz), (nx, ny, nz) in zip(pos, nrm):
        ax = -nx if nx < 0 else nx
        ay = -nz if nz < 0 else nz
        az = -ny if ny < 0 else ny
        if ax >= ay and ax >= az:
            u, v = -pz, py
        elif ay >= az:
            u, v = px, py
        else:
            u, v = px, -pz
        append(u / scale)
        append(-v / scale)
    raw, lo, hi = pack_floats(flat, 2)
    return raw, len(flat) // 2, lo, hi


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
                p_out, n_out = placed(m, pos, nrm)
                packed.append(_pack_box_uvs(p_out, n_out, s))
            key = tuple(item[0] for item in packed)
            if key in made:
                made[key][1].extend(nodes)
            else:
                made[key] = (packed, list(nodes))
        for k, (packed, nodes) in enumerate(made.values()):
            own = [dict(prim, attributes=dict(prim['attributes'])) for prim in mesh['primitives']] if k else None
            for i, (raw, count, lo, hi) in zip(at, packed):
                binary.extend(b'\0' * (-len(binary) % 4))
                doc.setdefault('bufferViews', []).append({'buffer': 0, 'byteOffset': len(binary), 'byteLength': len(raw), 'target': 34962})
                binary.extend(raw)
                doc.setdefault('accessors', []).append({
                    'bufferView': len(doc['bufferViews']) - 1, 'componentType': FLOAT, 'count': count, 'type': 'VEC2',
                    'min': lo, 'max': hi})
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
