#!/usr/bin/env python3
"""Structural glTF 2.0 check for GLB files written by Bob.

Parses the GLB container and the JSON chunk, then verifies buffers,
bufferViews, accessors (ranges, min/max, index bounds, unit normals),
materials, meshes, nodes, KHR_lights_punctual lights and the camera
(including that the camera has no roll). Exit status 1 on any error.

usage: check_glb.py FILE.glb [...]
"""
import json, math, struct, sys

COMP = {5120: (1, 'b'), 5121: (1, 'B'), 5122: (2, 'h'), 5123: (2, 'H'), 5125: (4, 'I'), 5126: (4, 'f')}
INDEX_COMP = {5121, 5123, 5125}
NCOMP = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}
KNOWN_EXT = {'KHR_lights_punctual', 'KHR_materials_emissive_strength', 'KHR_materials_transmission',
             'KHR_materials_ior', 'KHR_materials_clearcoat', 'KHR_materials_sheen'}


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v):
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return False
    try:
        return math.isfinite(v)
    except OverflowError:  # an int too large for a float
        return False


def check(path):
    errs, notes = [], []
    with open(path, 'rb') as f:
        data = f.read()
    if len(data) < 12:
        return ['truncated GLB header (%d bytes)' % len(data)], notes
    magic, ver, total = struct.unpack_from('<III', data, 0)
    if magic != 0x46546C67 or ver != 2:
        return ['bad GLB header'], notes
    if total != len(data):
        errs.append('header length %d != file size %d' % (total, len(data)))
    if len(data) < 20:
        return errs + ['missing JSON chunk'], notes
    jlen, jtype = struct.unpack_from('<II', data, 12)
    if jtype != 0x4E4F534A or jlen % 4:
        errs.append('JSON chunk type/alignment')
    if 20 + jlen > len(data):
        return errs + ['JSON chunk runs past end of file'], notes
    try:
        g = json.loads(data[20:20 + jlen].decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        return errs + ['JSON chunk is not valid JSON: %s' % e], notes
    if not isinstance(g, dict):
        return errs + ['JSON chunk is not an object'], notes
    off = 20 + jlen
    blen, btype = 0, 0
    bin_ = b''
    has_bin = off + 8 <= len(data)
    if has_bin:
        blen, btype = struct.unpack_from('<II', data, off)
        if btype != 0x004E4942 or blen % 4:
            errs.append('BIN chunk type/alignment')
        if off + 8 + blen > len(data):
            errs.append('BIN chunk runs past end of file')
        bin_ = data[off + 8: off + 8 + blen]

    def array(key):
        if key not in g:
            return []
        v = g[key]
        if not isinstance(v, list):
            errs.append('%s must be an array' % key)
            return []
        return v

    asset = g.get('asset') or {}
    if not isinstance(asset, dict) or asset.get('version') != '2.0':
        errs.append('asset.version must be "2.0"')
    bufs = array('buffers')
    if has_bin and not bufs:
        errs.append('BIN chunk present but no buffer 0 declared')
    if len(bufs) > 1:
        errs.append('expected at most 1 buffer, found %d' % len(bufs))
    elif bufs:
        b0_len = bufs[0].get('byteLength') if isinstance(bufs[0], dict) else None
        if not _is_int(b0_len) or b0_len < 1:
            errs.append('buffer 0 byteLength must be a positive integer')
        elif b0_len > blen:
            errs.append('buffer 0 byteLength %s > BIN chunk %d' % (b0_len, blen))
    b0_len = bufs[0].get('byteLength') if bufs and isinstance(bufs[0], dict) else 0
    buf_len = b0_len if _is_int(b0_len) and b0_len >= 0 else 0
    used = {e for e in array('extensionsUsed') if isinstance(e, str)}
    for e in used - KNOWN_EXT:
        notes.append('unknown extension ' + e)

    views = array('bufferViews')
    for i, v in enumerate(views):
        if not isinstance(v, dict):
            errs.append('bufferView %d is not an object' % i)
            continue
        bo, bl = v.get('byteOffset', 0), v.get('byteLength')
        if not _is_int(v.get('buffer')) or v.get('buffer') != 0 or not _is_int(bo) or not _is_int(bl) or bo < 0 or bl < 1 or bo + bl > buf_len:
            errs.append('bufferView %d out of range' % i)
        elif bo % 4:
            errs.append('bufferView %d misaligned' % i)

    acc = array('accessors')
    values = []
    for i, a in enumerate(acc):
        if not isinstance(a, dict):
            errs.append('accessor %d is not an object' % i)
            values.append(None)
            continue
        ct, typ = a.get('componentType'), a.get('type')
        if not _is_int(ct) or ct not in COMP or not isinstance(typ, str) or typ not in NCOMP:
            errs.append('accessor %d has unknown componentType/type' % i)
            values.append(None)
            continue
        size, fmt = COMP[ct]
        n = NCOMP[typ]
        count = a.get('count', 0)
        if not _is_int(count) or count < 1:
            errs.append('accessor %d count < 1' % i)
            values.append(None)
            continue
        if 'sparse' in a:
            errs.append('accessor %d: sparse accessors are not supported' % i)
            values.append(None)
            continue
        bv = a.get('bufferView')
        if bv is None:
            errs.append('accessor %d: zero-initialized accessors are not supported' % i)
            values.append(None)
            continue
        if not _is_int(bv) or not 0 <= bv < len(views):
            errs.append('accessor %d bufferView index out of range' % i)
            values.append(None)
            continue
        v = views[bv]
        if not isinstance(v, dict):
            values.append(None)
            continue
        vbo, vbl = v.get('byteOffset', 0), v.get('byteLength')
        abo = a.get('byteOffset', 0)
        if not _is_int(vbo) or not _is_int(vbl) or vbo < 0 or vbl < 0:
            values.append(None)
            continue
        if not _is_int(abo) or abo < 0:
            errs.append('accessor %d has invalid byteOffset' % i)
            values.append(None)
            continue
        if abo % size:
            errs.append('accessor %d byteOffset misaligned' % i)
            values.append(None)
            continue
        start = vbo + abo
        element_size = n * size
        stride = v.get('byteStride', element_size)
        if 'byteStride' in v and (not _is_int(stride)
                                  or not element_size <= stride <= 252 or stride % 4):
            errs.append('accessor %d has invalid byte stride' % i)
            values.append(None)
            continue
        need = (count - 1) * stride + element_size
        if abo + need > vbl:
            errs.append('accessor %d overruns its bufferView' % i)
            values.append(None)
            continue
        if start + need > len(bin_):
            errs.append('accessor %d data runs past the end of the BIN chunk' % i)
            values.append(None)
            continue
        try:
            if stride == element_size:
                vals = struct.unpack_from('<%d%s' % (count * n, fmt), bin_, start)
            else:
                unpack = struct.Struct('<%d%s' % (n, fmt)).unpack_from
                vals = tuple(x for j in range(count) for x in unpack(bin_, start + j * stride))
        except struct.error:
            errs.append('accessor %d data runs past the end of the BIN chunk' % i)
            values.append(None)
            continue
        if fmt == 'f' and any(not math.isfinite(x) for x in vals):
            errs.append('accessor %d has NaN/inf' % i)
        if 'min' in a or 'max' in a:
            if 'min' not in a or 'max' not in a:
                errs.append('accessor %d has only one of min/max' % i)
            elif (not isinstance(a['min'], list) or not isinstance(a['max'], list)
                  or len(a['min']) != n or len(a['max']) != n
                  or not all(_is_num(x) for x in a['min']) or not all(_is_num(x) for x in a['max'])):
                errs.append('accessor %d min/max invalid' % i)
            else:
                for c in range(n):
                    col = vals[c::n]
                    if abs(min(col) - a['min'][c]) > 1e-4 or abs(max(col) - a['max'][c]) > 1e-4:
                        errs.append('accessor %d min/max mismatch' % i)
                        break
        values.append((n, vals))

    mats = array('materials')
    for i, m in enumerate(mats):
        if not isinstance(m, dict):
            errs.append('material %d is not an object' % i)
            continue
        p = m.get('pbrMetallicRoughness') if isinstance(m.get('pbrMetallicRoughness'), dict) else {}
        for k in ('metallicFactor', 'roughnessFactor'):
            val = p.get(k, 1)
            if not _is_num(val) or not 0 <= val <= 1:
                errs.append('material %d %s out of [0,1]' % (i, k))
        bcf = p.get('baseColorFactor', [1, 1, 1, 1])
        if not isinstance(bcf, list) or len(bcf) != 4 or any(not _is_num(c) or not 0 <= c <= 1 for c in bcf):
            errs.append('material %d baseColorFactor out of [0,1]' % i)
        ef = m.get('emissiveFactor', [0, 0, 0])
        if not isinstance(ef, list) or len(ef) != 3 or any(not _is_num(c) or not 0 <= c <= 1 for c in ef):
            errs.append('material %d emissiveFactor out of [0,1]' % i)
        mext = m.get('extensions') if isinstance(m.get('extensions'), dict) else {}
        for e in mext:
            if e not in used:
                errs.append('material %d uses %s not in extensionsUsed' % (i, e))

    meshes = array('meshes')
    triangles = [0] * len(meshes)
    triangle_lists = True
    for i, me in enumerate(meshes):
        if not isinstance(me, dict):
            errs.append('mesh %d is not an object' % i)
            continue
        for pr in (me.get('primitives') if isinstance(me.get('primitives'), list) else []):
            if not isinstance(pr, dict):
                errs.append('mesh %d primitive is not an object' % i)
                continue
            attrs = pr.get('attributes') if isinstance(pr.get('attributes'), dict) else {}
            pos = attrs.get('POSITION')
            if not _is_int(pos) or not 0 <= pos < len(acc) or not isinstance(acc[pos], dict):
                errs.append('mesh %d primitive without a valid POSITION accessor' % i)
                continue
            if 'min' not in acc[pos] or 'max' not in acc[pos]:
                errs.append('mesh %d POSITION without min/max' % i)
            nv = acc[pos].get('count', 0)
            corners = nv
            if 'NORMAL' in attrs:
                ni = attrs['NORMAL']
                if not _is_int(ni) or not 0 <= ni < len(acc) or not isinstance(acc[ni], dict):
                    errs.append('mesh %d NORMAL accessor out of range' % i)
                elif acc[ni].get('type') != 'VEC3':
                    errs.append('mesh %d NORMAL accessor must be VEC3' % i)
                elif acc[ni].get('count') != nv:
                    errs.append('mesh %d NORMAL count mismatch' % i)
                elif values[ni]:
                    nr = values[ni]
                    bad = sum(1 for k in range(0, len(nr[1]), 3)
                              if abs(math.sqrt(nr[1][k] ** 2 + nr[1][k + 1] ** 2 + nr[1][k + 2] ** 2) - 1) > 1e-3)
                    if bad:
                        errs.append('mesh %d has %d non-unit normals' % (i, bad))
            if 'indices' in pr:
                ii = pr['indices']
                if not _is_int(ii) or not 0 <= ii < len(acc) or not isinstance(acc[ii], dict):
                    errs.append('mesh %d indices accessor out of range' % i)
                elif acc[ii].get('type') != 'SCALAR' or not _is_int(acc[ii].get('componentType')) \
                        or acc[ii].get('componentType') not in INDEX_COMP:
                    errs.append('mesh %d indices accessor must be unsigned integer SCALAR' % i)
                else:
                    iv = values[ii]
                    if iv and _is_int(nv) and nv > 0 and (min(iv[1]) < 0 or max(iv[1]) >= nv):
                        errs.append('mesh %d index out of range' % i)
                    if not _is_int(acc[ii].get('count', 0)) or acc[ii].get('count', 0) % 3:
                        errs.append('mesh %d index count not a multiple of 3' % i)
                    corners = acc[ii].get('count', 0)
            # Bob writes TRIANGLES. Don't report a partial total on other primitive modes.
            if pr.get('mode', 4) != 4 or not _is_int(corners) or corners % 3:
                triangle_lists = False
            else:
                triangles[i] += corners // 3
            if 'material' in pr and (not _is_int(pr['material']) or not 0 <= pr['material'] < len(mats)):
                errs.append('mesh %d material index out of range' % i)

    ext = g.get('extensions') if isinstance(g.get('extensions'), dict) else {}
    lp = ext.get('KHR_lights_punctual') if isinstance(ext.get('KHR_lights_punctual'), dict) else {}
    lights = lp.get('lights') if isinstance(lp.get('lights'), list) else []
    if lights and 'KHR_lights_punctual' not in used:
        errs.append('lights present but KHR_lights_punctual not in extensionsUsed')
    for i, l in enumerate(lights):
        if not isinstance(l, dict):
            errs.append('light %d is not an object' % i)
            continue
        lt = l.get('type')
        if lt not in ('directional', 'point', 'spot'):
            errs.append('light %d bad type' % i)
        inten = l.get('intensity', 1)
        if not _is_num(inten):
            errs.append('light %d invalid intensity' % i)
        elif inten < 0:
            errs.append('light %d negative intensity' % i)
        if lt == 'spot':
            s = l.get('spot') if isinstance(l.get('spot'), dict) else {}
            inner, outer = s.get('innerConeAngle', 0), s.get('outerConeAngle', math.pi / 4)
            if not _is_num(inner) or not _is_num(outer) or not (0 <= inner < outer <= math.pi / 2):
                errs.append('light %d spot angles %s %s invalid' % (i, inner, outer))
        notes.append('light %d: %s intensity %s' % (i, lt, '%.3g' % inten if _is_num(inten) else inten))

    nodes = array('nodes')
    cams = array('cameras')
    for i, nd in enumerate(nodes):
        if not isinstance(nd, dict):
            errs.append('node %d is not an object' % i)
            continue
        if 'mesh' in nd and (not _is_int(nd['mesh']) or not 0 <= nd['mesh'] < len(meshes)):
            errs.append('node %d mesh out of range' % i)
        rot = nd.get('rotation', [0, 0, 0, 1])
        if 'rotation' in nd:
            if (not isinstance(rot, list) or len(rot) != 4
                    or not all(_is_num(c) for c in rot)
                    or abs(math.hypot(*rot) - 1) > 1e-5):
                errs.append('node %d rotation not unit' % i)
                rot = [0, 0, 0, 1]
        nde = nd.get('extensions') if isinstance(nd.get('extensions'), dict) else {}
        lnode = nde.get('KHR_lights_punctual') if isinstance(nde.get('KHR_lights_punctual'), dict) else {}
        li = lnode.get('light')
        if li is not None and (not _is_int(li) or not 0 <= li < len(lights)):
            errs.append('node %d light out of range' % i)
        if 'camera' in nd:
            ci = nd['camera']
            if not _is_int(ci) or not 0 <= ci < len(cams):
                errs.append('node %d camera out of range' % i)
                continue
            c = cams[ci]
            if not isinstance(c, dict):
                errs.append('node %d camera is not an object' % i)
                continue
            pp = c.get('perspective') if isinstance(c.get('perspective'), dict) else {}
            yfov, znear = pp.get('yfov', 0), pp.get('znear', 0)
            if not _is_num(yfov) or not _is_num(znear) or not yfov > 0 or not znear > 0:
                errs.append('camera yfov/znear must be > 0')
            x, y, z, w = rot
            # Local +X axis in world space; no roll means it stays horizontal.
            rx = (1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y))
            if abs(rx[1]) > 1e-4:
                errs.append('camera has roll (right axis y = %.4f)' % rx[1])
            fwd = (-(2 * (x * z + w * y)), -(2 * (y * z - w * x)), -(1 - 2 * (x * x + y * y)))
            tr = nd.get('translation', [0, 0, 0])
            tr_note = [round(t, 3) for t in tr] if isinstance(tr, list) and all(_is_num(t) for t in tr) else tr
            notes.append('camera at %s looking %s' % (tr_note, [round(t, 3) for t in fwd]))
    # group() nodes: children in range, one parent each, no cycles, translations finite.
    parent = {}
    for i, nd in enumerate(nodes):
        if not isinstance(nd, dict):
            continue
        tr = nd.get('translation', [0, 0, 0])
        if not isinstance(tr, list) or len(tr) != 3 or not all(_is_num(t) for t in tr):
            errs.append('node %d translation invalid' % i)
        kids = nd.get('children', [])
        if not isinstance(kids, list) or ('children' in nd and not kids):
            errs.append('node %d children must be a non-empty list' % i)
            continue
        for k in kids:
            if not _is_int(k) or not 0 <= k < len(nodes) or k == i:
                errs.append('node %d child %s out of range' % (i, k))
            elif k in parent:
                errs.append('node %d has two parents (%d and %d)' % (k, parent[k], i))
            else:
                parent[k] = i
    for i in parent:
        seen, j = {i}, parent[i]
        while j in parent and j not in seen:
            seen.add(j)
            j = parent[j]
        if j in seen:
            errs.append('node %d is in a cycle of children' % i)
            break
    scenes = array('scenes')
    if scenes:
        si = g.get('scene', 0)
        if not _is_int(si) or not 0 <= si < len(scenes):
            errs.append('scene index %s out of range' % si)
        elif isinstance(scenes[si], dict):
            for r in (scenes[si].get('nodes') if isinstance(scenes[si].get('nodes'), list) else []):
                if not _is_int(r) or not 0 <= r < len(nodes):
                    errs.append('scene root %s out of range' % r)
                elif r in parent:
                    errs.append('scene root %d is also a child of node %d' % (r, parent[r]))
    notes.append('%d nodes, %d meshes, %d materials, %d accessors, %d lights, %d cameras' %
                 (len(nodes), len(meshes), len(mats), len(acc), len(lights), len(cams)))
    if not errs and meshes and triangle_lists:
        placed = sum(triangles[n['mesh']] for n in nodes if 'mesh' in n)
        notes.append('triangles: %d in meshes, %d across mesh nodes' % (sum(triangles), placed))
    return errs, notes


if __name__ == '__main__':
    bad = 0
    for p in sys.argv[1:]:
        errs, notes = check(p)
        for n in notes:
            print('  ' + n)
        for e in errs:
            print('  ERROR ' + e)
        print('%s: %s' % (p, 'FAIL' if errs else 'ok'))
        bad += bool(errs)
    sys.exit(1 if bad else 0)
