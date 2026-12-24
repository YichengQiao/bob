#!/usr/bin/env python3
"""Attach flat instance buffers to one Bob mesh. See docs/GLB_INSTANCES.md."""

import argparse
from array import array
import json
import math
from pathlib import Path
import sys

from glb_shapes import append
from glb_uv import FLOAT, read_glb, write_glb

EXT = 'EXT_mesh_gpu_instancing'
WIDTH = {'TRANSLATION': 3, 'ROTATION': 4, 'SCALE': 3, '_COLOR_0': 4}


def fields(data):
    """Read a sidecar, or the tagged print lines of a Bob eval --full report."""
    if not isinstance(data, dict):
        raise ValueError('expected a JSON object')
    if 'log' not in data:
        return data
    if data.get('ok') is not True or not isinstance(data['log'], list):
        raise ValueError('expected a successful Bob report')
    result = {}
    for line in data['log']:
        if isinstance(line, str) and line.startswith('instances.'):
            key, _, value = line[len('instances.'):].partition(' ')
            if key in result:
                raise ValueError(f'duplicate instances.{key}')
            result[key] = json.loads(value)
    return result


def floats(key, values):
    width = WIDTH[key]
    if not isinstance(values, list) or not values or len(values) % width:
        raise ValueError(f'{key}: expected a nonempty flat array of {width}-tuples')
    if any(type(x) not in (int, float) for x in values):
        raise ValueError(f'{key}: expected numbers')
    packed = array('f', values)
    if not all(map(math.isfinite, packed)):
        raise ValueError(f'{key}: expected finite float32 values')
    if key == 'ROTATION':
        for i in range(0, len(packed), 4):
            if abs(math.hypot(*packed[i:i + 4]) - 1) > 1e-5:
                raise ValueError(f'ROTATION: quaternion {i // 4} must have unit length')
    if key == '_COLOR_0' and (min(packed) < 0 or max(packed) > 1):
        raise ValueError('_COLOR_0: expected RGBA values in [0, 1]')
    if sys.byteorder != 'little':
        packed.byteswap()
    return packed


def add_instances(doc, binary, data):
    """Add one static instancing batch in glTF node-local coordinates. Return its size."""
    nodes = [n for n in doc.get('nodes', []) if 'mesh' in n]
    if len(nodes) != 1:
        raise ValueError('export exactly one mesh node as the prototype')
    node = nodes[0]
    if 'skin' in node or EXT in node.get('extensions', {}):
        raise ValueError('the prototype must be unskinned and not already instanced')
    if len(doc.get('buffers', [])) != 1 or 'uri' in doc['buffers'][0] or not binary:
        raise ValueError('expected a Bob GLB with one embedded buffer')
    props = fields(data)
    unknown = props.keys() - WIDTH.keys() - {'extras'}
    if unknown:
        raise ValueError('unknown field: ' + ', '.join(sorted(unknown)))
    if not props.keys() & {'TRANSLATION', 'ROTATION', 'SCALE'}:
        raise ValueError('supply at least one of TRANSLATION, ROTATION or SCALE')
    extras = props.get('extras', {})
    if not isinstance(extras, dict) or (extras and not isinstance(node.get('extras', {}), dict)):
        raise ValueError('expected a JSON object for node extras')
    if extras and extras.keys() & node.get('extras', {}).keys():
        raise ValueError('refusing to replace existing node extras')
    json.dumps(extras, allow_nan=False)
    buffers = {k: floats(k, props[k]) for k in WIDTH if k in props}
    counts = {len(v) // WIDTH[k] for k, v in buffers.items()}
    if len(counts) != 1:
        raise ValueError('all attributes must have the same instance count')
    count = counts.pop()
    attrs = {}
    for key, values in buffers.items():
        view = append(doc, binary, values.tobytes())
        attrs[key] = len(doc['accessors'])
        doc['accessors'].append({'bufferView': view, 'componentType': FLOAT,
                                 'count': count, 'type': f'VEC{WIDTH[key]}'})
    doc['buffers'][0]['byteLength'] = len(binary)
    node.setdefault('extensions', {})[EXT] = {'attributes': attrs}
    if extras:
        node.setdefault('extras', {}).update(extras)
    for key in ('extensionsUsed', 'extensionsRequired'):
        if EXT not in doc.setdefault(key, []):
            doc[key].append(EXT)
    return count


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('prototype', type=Path)
    ap.add_argument('data', help='JSON arrays or Bob --full report, - for stdin')
    ap.add_argument('output', type=Path)
    args = ap.parse_args(argv)
    try:
        data = sys.stdin.buffer.read() if args.data == '-' else Path(args.data).read_bytes()
        doc, binary = read_glb(args.prototype)
        count = add_instances(doc, binary, json.loads(data))
        write_glb(args.output, doc, binary)
    except (ValueError, OverflowError, OSError) as e:
        ap.error(str(e))
    print(f'{args.output}: {count} instances')


if __name__ == '__main__':
    main()
