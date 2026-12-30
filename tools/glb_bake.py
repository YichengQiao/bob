#!/usr/bin/env python3
"""Bake Bob's noise base colour into a GLB for ordinary glTF viewers.

    python3 tools/glb_bake.py scene.pipe baked.glb --size 512
    python3 tools/glb_bake.py scene.glb baked.glb --pad 4

Needs NumPy and Pillow. For a script, uses bob on PATH or $BOB with --scene.
Use unwrap() or supply non-overlapping UVs. Bake before merging parts.
"""
import argparse
from collections import Counter
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile

try:
    import numpy as np
    from PIL import Image
except ImportError:
    sys.exit('glb_bake needs NumPy and Pillow: python3 -m pip install numpy Pillow')

from glb_shapes import append, numbers
from glb_uv import places, read_glb, script_unit, write_glb


# The scalar part of src/render.rt's mix, value_noise and fbm_d. Keep the
# unsigned wrap, including for negative lattice coordinates.
def mix(h):
    h = (h ^ (h >> 33)) * np.uint64(0xff51afd7ed558ccd)
    h = (h ^ (h >> 33)) * np.uint64(0xc4ceb9fe1a85ec53)
    return ((h ^ (h >> 33)) & 0xffffff) / 16777216.


def noise(p):
    cell = np.floor(p)
    t = p - cell
    u, v, w = t * t * (3 - 2 * t)
    spread = np.array([73856093, 19349663, 83492791], dtype=np.uint64)[:, None]
    corners = cell.astype(np.int64).view(np.uint64) * spread
    x, y, z = corners
    x1, y1, z1 = corners + spread

    def row(yz):
        return (1 - u) * mix(x ^ yz) + u * mix(x1 ^ yz)

    def plane(a):
        return (1 - v) * row(y ^ a) + v * row(y1 ^ a)

    return (1 - w) * plane(z) + w * plane(z1)


def colours(points, extras):
    # pattern_at, five octaves at full detail, then mix in linear light.
    q = points.T * extras['bob_scale'] + 1.234e-4
    s = 0
    for i in range(5):
        s = s + noise(q) * (0.5 ** (i + 1))
        q = q * 2.03 + np.array([1.7, 9.2, 3.1])[:, None]
    t = (s * (32 / 31))[:, None]
    rgb = np.clip((1 - t) * extras['bob_color'] + t * extras['bob_color2'], 0, 1)
    srgb = np.where(rgb <= .0031308, 12.92 * rgb, 1.055 * rgb ** (1 / 2.4) - .055)
    return (255 * srgb + .5).astype(np.uint8)


def extend(rgb, filled, pad):
    """Grow each island a pixel per pass. Never overwrite a covered texel."""
    for _ in range(pad):
        for pixels, mask in [(rgb, filled), (rgb.swapaxes(0, 1), filled.T)]:
            for step in (1, -1):
                p, m = pixels[::step], mask[::step]
                take = m[:-1] & ~m[1:]
                p[1:][take] = p[:-1][take]
                m[1:] |= take


def check_islands(owner, triangles):
    # Small triangles can borrow coverage from their neighbours, but a whole
    # island between pixel centres would be black or take another island's colour.
    hit = np.zeros(len(triangles) + 1, dtype=bool)
    hit[owner] = True  # -1 uses the last, spare slot
    missed = triangles[~hit[:-1]]
    if not len(missed):
        return
    neighbours = {}
    for face in missed:
        for vertex in face:
            neighbours.setdefault(vertex, set()).update(face)
    todo = neighbours.keys() & set(triangles[hit[:-1]].ravel())
    while todo:
        adjacent = neighbours.pop(todo.pop())
        todo.update(adjacent & neighbours.keys())
    if neighbours:
        raise ValueError('UV island has no covered pixels, increase --size')


def coverage(uv, triangles, size):
    # Pixel centres are integers here. Invert each UV triangle once, for
    # coverage and for interpolating its 3D positions below.
    tri = uv.clip(0, 1)[triangles] * size - .5
    origin = tri[:, 0]
    try:
        inverse = np.linalg.inv(tri[:, 1:] - origin[:, None])
    except np.linalg.LinAlgError:
        raise ValueError('degenerate UV triangle') from None
    owner = np.full((size, size), -1, dtype=np.int32)
    lo = np.ceil(tri.min(axis=1)).astype(int)
    hi = np.floor(tri.max(axis=1)).astype(int) + 1
    for i, ((x0, y0), (x1, y1)) in enumerate(zip(lo, hi)):
        x = np.arange(x0, x1) - origin[i, 0]
        for start in range(y0, y1, 64):
            end = min(start + 64, y1)
            y = np.arange(start, end)[:, None] - origin[i, 1]
            (a, b), (c, d) = inverse[i]
            u, v = a * x + c * y, b * x + d * y
            edge = np.minimum(np.minimum(u, v), 1 - u - v)
            region = owner[start:end, x0:x1]
            if np.any((edge > 1e-9) & (region >= 0)):
                raise ValueError('overlapping UV islands')
            region[edge >= -1e-9] = i
    return owner, origin, inverse


def bake_map(pos, uv, triangles, extras, size, pad):
    if not np.isfinite(pos).all() or not -1e-6 <= uv.min() <= uv.max() <= 1 + 1e-6:
        raise ValueError('expected finite positions and UVs in 0..1')
    # Bob stores Y-up positions relative to the pivot, in script units.
    # Centre in mesh space, then restore Z up. GLB UVs already run down.
    pos = (pos - (pos.min(axis=0) + pos.max(axis=0)) * .5)[:, [0, 2, 1]]
    pos[:, 1] *= -1
    owner, origin, inverse = coverage(uv, triangles, size)
    check_islands(owner, triangles)

    # Bound the temporary storage for the eight lattice corners per pixel.
    rgb = np.zeros((size, size, 3), dtype=np.uint8)
    for start in range(0, owner.size, 65536):
        block = owner.ravel()[start:start + 65536]
        at = np.flatnonzero(block >= 0)
        if not len(at):
            continue
        index = block[at]
        y, x = np.divmod(start + at, size)
        xy = np.column_stack((x, y)) - origin[index]
        weights = np.einsum('ij,ijk->ik', xy, inverse[index])
        a, b, c = pos[triangles[index]].transpose(1, 0, 2)
        points = a + weights[:, :1] * (b - a) + weights[:, 1:] * (c - a)
        rgb[y, x] = colours(points, extras)
    # What no pixel centre or padding reaches, as the end of a thin strip, gets the mean colour, not black.
    filled = owner >= 0
    mean = rgb[filled].mean(axis=0)
    extend(rgb, filled, pad)
    rgb[~filled] = mean.round()
    return Image.fromarray(rgb)


def picture(doc, binary, prim, mat, size, pad):
    attrs = prim['attributes']
    if prim.get('mode', 4) != 4 or 'indices' not in prim or 'targets' in prim or 'COLOR_0' in attrs:
        raise ValueError('needs static indexed triangles without vertex colours')
    if mat.get('alphaMode', 'OPAQUE') != 'OPAQUE' or 'KHR_materials_transmission' in mat.get('extensions', {}):
        raise ValueError('not opaque')
    if not {'bob_color', 'bob_color2', 'bob_scale'} <= mat['extras'].keys():
        raise ValueError('missing noise parameters')
    if 'baseColorTexture' in mat.get('pbrMetallicRoughness', {}):
        raise ValueError('already has a base colour map')
    if 'TEXCOORD_0' not in attrs:
        raise ValueError('no UVs, use unwrap()')
    acc = doc['accessors'][attrs['TEXCOORD_0']]
    if acc['type'] != 'VEC2' or acc['componentType'] != 5126:
        raise ValueError('needs float UVs')
    pos, uv = (np.asarray(numbers(doc, binary, attrs[k])) for k in ('POSITION', 'TEXCOORD_0'))
    triangles = np.asarray(numbers(doc, binary, prim['indices'])).reshape(-1, 3)
    if len(uv) != len(pos) or not len(triangles) or triangles.min() < 0 or triangles.max() >= len(pos):
        raise ValueError('invalid triangle indices or UV count')
    return bake_map(pos, uv, triangles, mat['extras'], size, pad)


def mapped(doc, binary, mat, image, sampler):
    png = BytesIO()
    image.save(png, 'PNG')
    view = append(doc, binary, png.getvalue())
    del doc['bufferViews'][view]['target']
    images, textures = doc.setdefault('images', []), doc.setdefault('textures', [])
    images.append({'mimeType': 'image/png', 'bufferView': view})
    textures.append({'source': len(images) - 1, 'sampler': sampler})
    pbr = dict(mat.get('pbrMetallicRoughness', {}), baseColorTexture={'index': len(textures) - 1})
    pbr.pop('baseColorFactor', None)  # The map already includes both colours.
    result = dict(mat, pbrMetallicRoughness=pbr)
    extra = {k: v for k, v in result.pop('extras').items()
             if k not in ('bob_shader', 'bob_color', 'bob_color2', 'bob_scale')}
    if extra:
        result['extras'] = extra
    return result


def bake(doc, binary, size, pad):
    nodes = doc.get('nodes', [])
    todo = [c['target']['node'] for a in doc.get('animations', [])
            for c in a['channels'] if 'node' in c['target']]
    moving = set()
    while todo:
        i = todo.pop()
        if i not in moving:
            moving.add(i)
            todo.extend(nodes[i].get('children', []))
    skip = {n['mesh'] for i, n in enumerate(nodes) if 'mesh' in n and (i in moving or 'skin' in n)}
    meshes = doc.get('meshes', [])
    # Bob keeps the size of the pattern on a scaled copy. One map for all copies would stretch it.
    unit = script_unit(doc)
    scaled = {i for i, spots in enumerate(places(doc)) for m, _ in spots
              if any(abs(np.hypot.reduce(m[k:k + 3]) / unit - 1) > 1e-4 for k in (0, 4, 8))}
    uses = Counter(p.get('material') for m in meshes for p in m['primitives'])
    count = 0
    for i, mesh in enumerate(meshes):
        for prim in mesh['primitives']:
            if 'material' not in prim:
                continue
            k = prim['material']
            mat = doc['materials'][k]
            shader = mat.get('extras', {}).get('bob_shader')
            if not shader:
                continue
            try:
                if shader != 'noise':
                    raise ValueError(f'unsupported shader {shader}')
                if i in skip:
                    raise ValueError('animated or skinned')
                if i in scaled:
                    raise ValueError('a scaled copy, use scale() on the part instead')
                image = picture(doc, binary, prim, mat, size, pad)
            except ValueError as e:
                print(f"kept {mesh.get('name', i)}: {e}", file=sys.stderr)
                continue
            if not count:
                # unwrap() can place an island on the image boundary. Clamp
                # there so linear filtering never picks up the opposite edge.
                sampler = len(doc.setdefault('samplers', []))
                doc['samplers'].append({'wrapS': 33071, 'wrapT': 33071})
            result = mapped(doc, binary, mat, image, sampler)
            # Parts can share a material but have different UVs and positions.
            if uses[k] == 1:
                doc['materials'][k] = result
            else:
                uses[k] -= 1
                prim['material'] = len(doc['materials'])
                doc['materials'].append(result)
            count += 1
    if count:
        doc['buffers'][0]['byteLength'] = len(binary)
    return count


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('src', type=Path)
    ap.add_argument('dst', type=Path)
    ap.add_argument('--size', type=int, default=512, help='pixels per side of each map (default 512)')
    ap.add_argument('--pad', type=int, default=4, help='pixels to extend around UV islands (default 4)')
    a = ap.parse_args(argv)
    if not 1 <= a.size <= 4096 or not 0 <= a.pad <= 32:
        ap.error('expected --size 1..4096 and --pad 0..32')
    if a.dst.suffix.lower() != '.glb' or a.src.resolve() == a.dst.resolve():
        ap.error('choose a separate .glb output')
    try:
        with tempfile.TemporaryDirectory(dir=a.dst.parent) as tmp:
            path = a.src
            if path.suffix.lower() != '.glb':
                path = Path(tmp, 'scene.glb')
                bob = os.environ.get('BOB', 'bob')
                subprocess.run([bob, 'eval', '-q', '--scene', '--out', path, a.src.resolve()], check=True)
            doc, binary = read_glb(path)
            n = bake(doc, binary, a.size, a.pad)
            if not n:
                ap.error('no eligible noise materials, no file written')
            out = Path(tmp, 'baked.glb')
            write_glb(out, doc, binary)
            out.replace(a.dst)
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        ap.exit(1, f'glb_bake: {e}\n')
    print(f'{a.dst}: baked {n} base colour map(s) at {a.size}x{a.size}')


if __name__ == '__main__':
    main()
