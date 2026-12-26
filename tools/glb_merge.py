#!/usr/bin/env python3
"""Merge the parts of a Bob GLB that share a material, so that a game engine draws them in one call.

Every part of a scene is a mesh, and an engine makes a draw call of each. This joins the parts of
one material under one parent into one mesh, in a new node with the name of the material. The nodes
of the parts stay where they were, with their names and without a mesh.

Left as they are: parts that a clip moves, parts on a skeleton, blendshapes, and copies made with
inst(), which share one mesh as it is. An engine culls a merged mesh as a whole, so merge what is
seen together. Alpha-blended parts stay separate so an engine can sort them back to front.

Bob stores the normals and triangles of equal parts once for all of them. A merged mesh needs its own
for each part, so a file with many copies can grow.

usage: glb_merge.py IN.glb OUT.glb
"""
import argparse
from collections import Counter
import math
import struct
import sys

from glb_shapes import append, items, numbers, vectors
from glb_uv import node_matrix, placed, read_glb, write_glb


def alone(doc):
    """The nodes whose mesh can go into another one: {node: its primitive}."""
    nodes = doc.get('nodes', [])
    # Stripping a shared root of its mesh would also remove it from the other scenes.
    roots = Counter(i for scene in doc.get('scenes', []) for i in scene.get('nodes', []))
    moved = {c['target'].get('node') for a in doc.get('animations', []) for c in a['channels']}
    bones = {j for s in doc.get('skins', []) for j in s['joints']}
    uses = [n.get('mesh') for n in nodes]
    out = {}
    for i, node in enumerate(nodes):
        if 'mesh' not in node or roots[i] > 1 or i in moved | bones or node.keys() & {'skin', 'children', 'weights'} or uses.count(node['mesh']) > 1:
            continue
        mesh, m = doc['meshes'][node['mesh']], node_matrix(node)
        prim = mesh['primitives'][0]
        if 'material' in prim and doc['materials'][prim['material']].get('alphaMode') == 'BLEND':
            continue
        volume = sum(m[k] * (m[4 + (k + 1) % 3] * m[8 + (k + 2) % 3] - m[4 + (k + 2) % 3] * m[8 + (k + 1) % 3]) for k in range(3))
        if len(mesh['primitives']) == 1 and mesh.keys() <= {'name', 'primitives'} and prim.keys() <= {'attributes', 'indices', 'material', 'mode'} \
                and 'indices' in prim and prim.get('mode', 4) == 4 and {'POSITION', 'NORMAL'} <= prim['attributes'].keys() and volume > 0:
            out[i] = prim
    return out


def join(doc, binary, nodes, prims):
    """One primitive of those of several nodes, in the space of their parent."""
    pos, nrm, order, others = [], [], [], {}
    for i, prim in zip(nodes, prims):
        order += [len(pos) + k for k, in numbers(doc, binary, prim['indices'])]
        p, n = placed(node_matrix(doc['nodes'][i]), *(numbers(doc, binary, prim['attributes'][a]) for a in ('POSITION', 'NORMAL')))
        pos += p
        nrm += [tuple(x / (math.hypot(*v) or 1) for x in v) for v in n]
        for name, index in prim['attributes'].items():
            if name not in ('POSITION', 'NORMAL'):
                others.setdefault(name, []).extend(items(doc, binary, index))
    out = {'POSITION': vectors(doc, binary, pos, bounds=True), 'NORMAL': vectors(doc, binary, nrm)}
    accessors = doc['accessors']
    for name, raw in others.items():
        like = accessors[prims[0]['attributes'][name]]
        accessors.append({'bufferView': append(doc, binary, b''.join(raw)), 'count': len(raw)} | {k: like[k] for k in ('componentType', 'type', 'normalized') if k in like})
        out[name] = len(accessors) - 1
    letter, kind = ('H', 5123) if len(pos) <= 65535 else ('I', 5125)
    accessors.append({'bufferView': append(doc, binary, struct.pack(f'<{len(order)}{letter}', *order), 34963),
                      'componentType': kind, 'count': len(order), 'type': 'SCALAR'})
    return dict(prims[0], attributes=out, indices=len(accessors) - 1)


def keep(rows, uses):
    """The rows that are used, once each and in order; uses are [(holder, key)] and get the new numbers."""
    used = sorted({holder[key] for holder, key in uses})
    at = {old: new for new, old in enumerate(used)}
    for holder, key in uses:
        holder[key] = at[holder[key]]
    return [rows[i] for i in used]


def tidy(doc, binary):
    """The file without the meshes and numbers that nothing uses any more. Returns the new binary part."""
    doc['meshes'] = keep(doc['meshes'], [(n, 'mesh') for n in doc['nodes'] if 'mesh' in n])
    prims = [p for m in doc['meshes'] for p in m['primitives']]
    uses = [(p, 'indices') for p in prims if 'indices' in p] + [(a, k) for p in prims for a in (p['attributes'], *p.get('targets', [])) for k in a]
    uses += [(s, k) for a in doc.get('animations', []) for s in a['samplers'] for k in ('input', 'output')]
    uses += [(s, 'inverseBindMatrices') for s in doc.get('skins', []) if 'inverseBindMatrices' in s]
    doc['accessors'] = keep(doc['accessors'], uses)
    doc['bufferViews'] = keep(doc['bufferViews'], [(o, 'bufferView') for o in doc['accessors'] + doc.get('images', []) if 'bufferView' in o])
    out = bytearray()
    for view in doc['bufferViews']:
        out.extend(b'\0' * (-len(out) % 4))
        start = view.get('byteOffset', 0)
        view['byteOffset'] = len(out)
        out.extend(memoryview(binary)[start:start + view['byteLength']])
    doc['buffers'][0]['byteLength'] = len(out)
    return out


def merge(doc, binary):
    """Join what can be joined. Returns the new binary part."""
    nodes, can = doc.get('nodes', []), alone(doc)
    done = False
    for parent in [(s, 'nodes') for s in doc.get('scenes', [])] + [(n, 'children') for n in nodes if 'children' in n]:
        groups = {}
        for i in parent[0].get(parent[1], []):
            if i in can:
                prim = can[i]
                kinds = tuple(sorted((a, doc['accessors'][k]['componentType'], doc['accessors'][k]['type']) for a, k in prim['attributes'].items()))
                groups.setdefault((prim.get('material'), kinds), []).append(i)
        for (material, _), group in groups.items():
            if len(group) < 2:
                continue
            name = 'merged' if material is None else doc['materials'][material].get('name', f'material {material}')
            doc['meshes'].append({'name': name, 'primitives': [join(doc, binary, group, [can[i] for i in group])]})
            for i in group:
                del nodes[i]['mesh']
            nodes.append({'name': name, 'mesh': len(doc['meshes']) - 1})
            parent[0][parent[1]].append(len(nodes) - 1)
            done = True
    return tidy(doc, binary) if done else binary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('src')
    ap.add_argument('dst')
    a = ap.parse_args(argv)
    doc, binary = read_glb(a.src)
    before = sum('mesh' in n for n in doc.get('nodes', []))
    binary = merge(doc, binary)
    write_glb(a.dst, doc, binary)
    print(f"{a.dst}: {before} draw calls, now {sum('mesh' in n for n in doc.get('nodes', []))}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
