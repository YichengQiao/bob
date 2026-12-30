#!/usr/bin/env python3
"""Join the parts of a Bob GLB, of any colours and with pictures, into one mesh with one material.

A game engine then draws them in one call. Their pictures go side by side into one, an atlas, and
their UVs move along; a part of one colour gets a small square of it there. Around each picture its
own pixels go on for --pad more, so that no other one bleeds in when it is drawn small. Metal,
roughness, clearcoat, light and normal maps go into atlases of the same layout. No picture is
resized: the atlas gets as large as it has to, up to --most.

Left as they are, and named with the reason: parts that a clip moves or on a skeleton, blendshapes,
glass and others one can see through, sheen, vertex colours, pictures that repeat (UVs past 0..1) or
that are boxed on (unwrap() gives a part UVs for its picture), and pictures the atlas has no room for.
Only parts exclusive to the default scene (or the first if unspecified) are joined.
Patterns such as wood or marble are one colour, as in any GLB. The nodes of the joined parts stay,
with their names and without a mesh. For plain colours alone `bob eval --merge` needs no script.

usage: glb_atlas.py IN.glb OUT.glb [--pad 8] [--most 8192]     (needs Pillow)
"""
import argparse
import io
import math
import struct
import sys

from PIL import Image

from glb_merge import keep, tidy
from glb_shapes import append, numbers, vectors
from glb_uv import placed, places, read_glb, write_glb

STRENGTH, COAT = 'KHR_materials_emissive_strength', 'KHR_materials_clearcoat'
PLAIN = {STRENGTH, 'KHR_materials_ior'}
# The pictures of a material: how `look` calls them, and what stands where a part has none.
KINDS = {'base': (255, 255, 255), 'finish': (255, 255, 255), 'light': (255, 255, 255), 'normal': (128, 128, 255)}


def linear(x):
    return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4


def srgb(x):
    return x * 12.92 if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055


def look(m):
    """What a material looks like, in a form to compare: pictures by number, and what they are multiplied by."""
    pbr, ext = m.get('pbrMetallicRoughness', {}), m.get('extensions', {})
    at = lambda holder, key: holder.get(key, {}).get('index')
    emit = [x * ext.get(STRENGTH, {}).get('emissiveStrength', 1) for x in m.get('emissiveFactor', (0, 0, 0))]
    normal = m.get('normalTexture', {})
    return (('base', at(pbr, 'baseColorTexture'), tuple(pbr.get('baseColorFactor', (1, 1, 1))[:3])),
            ('finish', at(pbr, 'metallicRoughnessTexture'),
             (ext.get(COAT, {}).get('clearcoatFactor', 0), pbr.get('roughnessFactor', 1), pbr.get('metallicFactor', 1))),
            ('light', at(m, 'emissiveTexture'), tuple(emit)),
            ('normal', normal.get('index'), (normal.get('scale', 1) if normal else 0,) * 2 + (1,)))


def why_not(doc, binary, node, moving):
    """Why the mesh of a node can't go into another one, or ''."""
    mesh = doc['meshes'][node['mesh']]
    if 'skin' in node:
        return 'skeleton'
    if moving:
        return 'moves'
    for prim in mesh['primitives']:
        m = doc['materials'][prim['material']] if 'material' in prim else {}
        ext, extras = m.get('extensions', {}), m.get('extras', {})
        drawn = [t for t in (*m.values(), *m.get('pbrMetallicRoughness', {}).values(), *(v for e in ext.values() for v in e.values()))
                 if isinstance(t, dict) and 'index' in t]
        if 'targets' in prim or 'weights' in mesh or 'weights' in node:
            return 'blendshapes'
        if m.get('alphaMode', 'OPAQUE') != 'OPAQUE' or 'KHR_materials_transmission' in ext:
            return 'see-through'
        if 'COLOR_0' in prim['attributes']:
            return 'vertex colours'
        # --merge has its clearcoat in the red of the picture of the metal, as here.
        coat = {k: v for k, v in ext.get(COAT, {}).items() if k == 'clearcoatTexture'}
        if coat and coat['clearcoatTexture']['index'] != m['pbrMetallicRoughness'].get('metallicRoughnessTexture', {}).get('index'):
            return 'clearcoat picture'
        other = ext.keys() - PLAIN - {COAT}
        if other:
            return min(other).removeprefix('KHR_materials_')
        if any(k.startswith('bob_') and k.endswith(('texture', '_tex')) for k in extras):
            return 'boxed picture, unwrap() it'
        if 'indices' not in prim or prim.get('mode', 4) != 4 or 'NORMAL' not in prim['attributes']:
            return 'no triangles with normals'
        if drawn:
            if 'TEXCOORD_0' not in prim['attributes']:
                return 'picture without UVs'
            if 'occlusionTexture' in m or any('extensions' in t or t.get('texCoord', 0) for t in drawn):
                return 'picture of another kind'
            if any(not -1e-4 <= x <= 1 + 1e-4 for uv in numbers(doc, binary, prim['attributes']['TEXCOORD_0']) for x in uv):
                return 'picture repeats'
    return ''


def place(sizes, width):
    """Where tiles of these sizes go, the highest first, in rows of `width`, and how high all are."""
    spots, x, y, row = {}, 0, 0, 0
    for i in sorted(range(len(sizes)), key=lambda i: (-sizes[i][1], -sizes[i][0], i)):
        w, h = sizes[i]
        if x + w > width:
            x, y, row = 0, y + row, 0
        spots[i], x, row = (x, y), x + w, max(row, h)
    return spots, y + row


def pack(sizes):
    """The smallest square or half square, its sides powers of two, that the tiles go into: (places, width, height)."""
    width = 16
    while True:
        spots, high = place(sizes, width)
        if high <= width and all(w <= width for w, _ in sizes):
            return spots, width, width // 2 if 2 * high <= width else width
        width *= 2


def tile(im, size, pad, sampler=None):
    """A picture of that size, with `pad` more pixels of it around, as its sampler draws them."""
    if im.size == (1, 1):
        w, h = size
        return Image.new('RGB', (w + 2 * pad, h + 2 * pad), im.getpixel((0, 0)))

    def around(im, x0, y0):
        w, h = im.size
        out = Image.new('RGB', (w + 2 * x0, h + 2 * y0))
        if all((sampler or {}).get(k, 10497) == 10497 for k in ('wrapS', 'wrapT')):
            for x in range(x0 % w - w, out.width, w):
                for y in range(y0 % h - h, out.height, h):
                    out.paste(im, (x, y))
            return out
        out.paste(im, (x0, y0))
        # Fill the sides first. The top and bottom then include the corners.
        for axis, (key, margin, span) in enumerate((('wrapS', x0, w), ('wrapT', y0, h))):
            mode = (sampler or {}).get(key, 10497)
            clamp = mode == 33071
            flip = Image.FLIP_TOP_BOTTOM if axis else Image.FLIP_LEFT_RIGHT
            full = out.width if axis else out.height
            box = lambda x, n: (0, x, full, x + n) if axis else (x, 0, x + n, full)
            for offset in range(0, margin, span):
                length = min(span, margin - offset)
                mirror = mode == 33648 and (offset // span) % 2 == 0
                for right in (False, True):
                    dest = margin + span + offset if right else margin - offset - length
                    # Clamp stretches the nearest pixel. Mirrored repeats alternate direction.
                    width = 1 if clamp else length
                    far = right if clamp or mirror else not right
                    strip = out.crop(box(margin + (span - width if far else 0), width))
                    if clamp:
                        strip = strip.resize((full, length) if axis else (length, full), Image.NEAREST)
                    elif mirror:
                        strip = strip.transpose(flip)
                    out.paste(strip, box(dest, length))
        return out

    if im.size != size:
        # The filter sees the same neighbours across each edge as the source sampler.
        w, h = size
        im = around(im, *im.size).resize((3 * w, 3 * h), Image.BILINEAR).crop((w, h, 2 * w, 2 * h))
    return around(im, pad, pad)


def join(doc, binary, pad=8, most=8192):
    """Join what can be joined. Returns the new binary part, how many parts and pixels it is, and [(name, why not)]."""
    nodes = doc.get('nodes', [])

    def below(roots):
        seen, todo = set(), list(roots)
        while todo:
            i = todo.pop()
            if i is not None and i not in seen:
                seen.add(i)
                todo += nodes[i].get('children', [])
        return seen

    moving = below(c['target'].get('node') for a in doc.get('animations', []) for c in a['channels'])
    scenes, active = doc.get('scenes', []), doc.get('scene', 0)
    # The atlas is added to one scene only. A shared root shares its entire subtree.
    own = below(scenes[active].get('nodes', [])) if scenes else set()
    own -= below(n for i, s in enumerate(scenes) if i != active for n in s.get('nodes', []))
    where = {id(n): m for spots in places(doc) for m, ns in spots for n in ns}
    apart, parts = [], []
    for i, node in enumerate(nodes):
        if 'mesh' in node:
            why = why_not(doc, binary, node, i in moving) if i in own else 'not exclusive to this scene'
            if why:
                apart.append((node.get('name', f'node {i}'), why))
            else:
                parts.append(node)
    seen = {}

    def picture(index):
        if index not in seen:
            view = doc['bufferViews'][doc['images'][doc['textures'][index]['source']]['bufferView']]
            start = view.get('byteOffset', 0)
            seen[index] = Image.open(io.BytesIO(binary[start:start + view['byteLength']])).convert('RGB')
        return seen[index]

    def looks(node):
        return [look(doc['materials'][p['material']] if 'material' in p else {}) for p in doc['meshes'][node['mesh']]['primitives']]

    def size(one):
        shapes = [picture(index).size for _, index, _ in one if index is not None]
        return (max(w for w, _ in shapes), max(h for _, h in shapes)) if shapes else (1, 1)

    while True:
        tiles = list(dict.fromkeys(one for node in parts for one in looks(node)))
        sizes = [size(one) for one in tiles]
        spots, wide, high = pack([(w + 2 * pad, h + 2 * pad) for w, h in sizes])
        if wide <= most or not parts:
            break
        big = tiles[max(range(len(tiles)), key=lambda i: sizes[i][0] * sizes[i][1])]
        apart += [(n.get('name', 'part'), 'no room') for n in parts if big in looks(n)]
        parts = [n for n in parts if big not in looks(n)]
    if not parts:
        return binary, 0, None, apart

    # The strongest of each. The pictures have shares of it.
    top = {kind: max(max(one[i][2]) for one in tiles) for i, kind in enumerate(KINDS)}
    top.update(base=1, finish=1, normal=max(one[3][2][0] for one in tiles))
    sheets = {}
    for i, (kind, none) in enumerate(KINDS.items()):
        if not top[kind]:
            continue
        sheet = Image.new('RGB', (wide, high), none if kind == 'normal' else 0)
        for t, one in enumerate(tiles):
            _, index, by = one[i]
            im = Image.new('RGB', (1, 1), none) if index is None else picture(index)
            if kind == 'finish' and index is not None and not coated(doc, index):
                im = Image.merge('RGB', (Image.new('L', im.size, 255), *im.split()[1:]))
            table = []
            for c in range(3):
                f = by[c] / (top[kind] if kind != 'normal' or c < 2 else 1)
                if kind == 'finish':
                    values = [v / 255 * f for v in range(256)]
                elif kind == 'normal':
                    values = [(v / 255 - 0.5) * f + 0.5 for v in range(256)] if index is not None else [v / 255 for v in range(256)]
                else:
                    values = [srgb(linear(v / 255) * f) for v in range(256)]
                table += [min(255, max(0, int(v * 255 + 0.5))) for v in values]
            sampler = doc['textures'][index].get('sampler') if index is not None else None
            wrap = doc['samplers'][sampler] if sampler is not None else None
            sheet.paste(tile(im.point(table), sizes[t], pad, wrap), spots[t])
        sheets[kind] = sheet

    pos, nrm, uvs, order = [], [], [], []
    for node in parts:
        m = where[id(node)]
        turned = sum(m[k] * (m[4 + (k + 1) % 3] * m[8 + (k + 2) % 3] - m[4 + (k + 2) % 3] * m[8 + (k + 1) % 3]) for k in range(3)) < 0
        # The cofactors in placed() carry the sign of the determinant. Undo it when reversing the winding.
        sign = -1 if turned else 1
        for prim, one in zip(doc['meshes'][node['mesh']]['primitives'], looks(node)):
            t, at = tiles.index(one), prim['attributes']
            p, n = placed(m, *(numbers(doc, binary, at[a]) for a in ('POSITION', 'NORMAL')))
            idx = [len(pos) + k for k, in numbers(doc, binary, prim['indices'])]
            order += [k for j in range(0, len(idx), 3) for k in (idx[j:j + 3][::-1] if turned else idx[j:j + 3])]
            pos += p
            nrm += [(x / d, y / d, z / d) for x, y, z in n for d in (sign * math.hypot(x, y, z) or 1,)]
            (x, y), (w, h) = spots[t], sizes[t]
            pictured = any(index is not None for _, index, _ in one)
            for u, v in numbers(doc, binary, at['TEXCOORD_0']) if pictured else [(0.5, 0.5)] * len(p):
                uvs.append(((x + pad + u * w) / wide, (y + pad + v * h) / high))

    def texture(im):
        data = io.BytesIO()
        im.save(data, 'PNG', optimize=True)
        view = append(doc, binary, data.getvalue())
        del doc['bufferViews'][view]['target']
        doc.setdefault('images', []).append({'mimeType': 'image/png', 'bufferView': view})
        doc.setdefault('textures', []).append({'source': len(doc['images']) - 1})
        return {'index': len(doc['textures']) - 1}

    index = {kind: texture(im) for kind, im in sheets.items()}
    material = {'name': 'atlas', 'pbrMetallicRoughness': {'baseColorTexture': index['base'], 'metallicRoughnessTexture': index['finish']}}
    ext = {}
    if 'light' in index:
        material.update(emissiveTexture=index['light'], emissiveFactor=[min(top['light'], 1)] * 3)
        if top['light'] > 1:
            ext[STRENGTH] = {'emissiveStrength': top['light']}
    if 'normal' in index:
        material['normalTexture'] = dict(index['normal'], scale=top['normal'])
    if any(one[1][2][0] for one in tiles):
        ext[COAT] = {'clearcoatFactor': 1, 'clearcoatTexture': index['finish'], 'clearcoatRoughnessFactor': 0.05}
    if any(doc['materials'][p['material']].get('doubleSided') for n in parts for p in doc['meshes'][n['mesh']]['primitives'] if 'material' in p):
        material['doubleSided'] = True
    if ext:
        material['extensions'] = ext
        doc['extensionsUsed'] = sorted({*doc.get('extensionsUsed', []), *ext})
    doc.setdefault('materials', []).append(material)

    attributes = {'POSITION': vectors(doc, binary, pos, bounds=True), 'NORMAL': vectors(doc, binary, nrm)}
    acc = doc['accessors']
    acc.append({'bufferView': append(doc, binary, struct.pack(f'<{2 * len(uvs)}f', *(x for uv in uvs for x in uv))),
                'componentType': 5126, 'count': len(uvs), 'type': 'VEC2'})
    attributes['TEXCOORD_0'] = len(acc) - 1
    letter, kind = ('H', 5123) if len(pos) <= 65535 else ('I', 5125)
    acc.append({'bufferView': append(doc, binary, struct.pack(f'<{len(order)}{letter}', *order), 34963),
                'componentType': kind, 'count': len(order), 'type': 'SCALAR'})
    for node in parts:
        del node['mesh']
    doc['meshes'].append({'name': 'atlas', 'primitives': [
        {'attributes': attributes, 'indices': len(acc) - 1, 'material': len(doc['materials']) - 1}]})
    nodes.append({'name': 'atlas', 'mesh': len(doc['meshes']) - 1})
    scenes[active].setdefault('nodes', []).append(len(nodes) - 1)
    return clean(doc, binary), len(parts), (wide, high), apart


def coated(doc, index):
    """Whether a material has its clearcoat in the red of this picture."""
    return any(m.get('extensions', {}).get(COAT, {}).get('clearcoatTexture', {}).get('index') == index for m in doc['materials'])


def clean(doc, binary):
    """Without the materials and pictures that nothing uses any more. Returns the new binary part."""
    used = {n['mesh'] for n in doc['nodes'] if 'mesh' in n}
    prims = [p for i, m in enumerate(doc['meshes']) if i in used for p in m['primitives']]
    doc['materials'] = keep(doc['materials'], [(p, 'material') for p in prims if 'material' in p])

    def named(x):
        for key, value in x.items():
            if isinstance(value, dict):
                if key.endswith('Texture'):
                    yield value, 'index'
                else:
                    yield from named(value)

    texts = list({id(holder): (holder, key) for m in doc['materials'] for holder, key in named(m)}.values())
    for rows, uses in (('textures', texts), ('images', None)):
        if rows in doc:
            doc[rows] = keep(doc[rows], uses if uses is not None else [(t, 'source') for t in doc['textures'] if 'source' in t])
            if not doc[rows]:
                del doc[rows]
    return tidy(doc, binary)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('src')
    ap.add_argument('dst')
    ap.add_argument('--pad', type=int, default=8, help='pixels around each picture (8)')
    ap.add_argument('--most', type=int, default=8192, help='the widest atlas (8192)')
    a = ap.parse_args(argv)
    doc, binary = read_glb(a.src)
    binary, n, size, apart = join(doc, binary, max(a.pad, 1), a.most)
    write_glb(a.dst, doc, binary)
    print(f"{a.dst}: {n} parts in one mesh" + (f", atlas {size[0]}x{size[1]}" if size else ''))
    if apart:
        print('left on their own: ' + ', '.join(f'{name} ({why})' for name, why in apart))
    return 0


if __name__ == '__main__':
    sys.exit(main())
