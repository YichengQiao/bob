// Port of Bob's material evaluator (src/render.rt). Pattern numbers match src/mesh.rt.
#pragma once
#include "Shared.hip"

enum PatternKind : u32 {
    SH_CHECKER = 1, SH_NOISE, SH_MARBLE, SH_WOOD, SH_GRADIENT, SH_BRICK,
    SH_VORONOI, SH_WAVE, SH_STRIPES, SH_ALPINE, SH_WINDOWS, SH_RIPPLE
};

// Bob hashes signed lattice coordinates with wrapping 64-bit arithmetic.
// Keep all 64 bits until the final step so that CPU and GPU agree on each cell.
BOB_DEV float mat_hash(i64 x, i64 y, i64 z) {
    u64 h = (u64(x) * 73856093ull) ^ (u64(y) * 19349663ull) ^ (u64(z) * 83492791ull);
    h = (h ^ (h >> 33)) * 0xff51afd7ed558ccdull;
    h = (h ^ (h >> 33)) * 0xc4ceb9fe1a85ec53ull;
    return float((h ^ (h >> 33)) & 0xFFFFFFull) * (1.0f / 16777216.0f);
}

// Cubically interpolated value noise. xyz are the gradient and w is the value.
BOB_DEV F4 mat_noise(F3 p) {
    F3 cell = F3(floorf(p.x), floorf(p.y), floorf(p.z));
    i64 cx = i64(clampf(cell.x, -4.6e18f, 4.6e18f));
    i64 cy = i64(clampf(cell.y, -4.6e18f, 4.6e18f));
    i64 cz = i64(clampf(cell.z, -4.6e18f, 4.6e18f));
    F3 t = p - cell;
    F3 f = t * t * (F3(3.0f) - 2.0f * t);
    float v000 = mat_hash(cx, cy, cz);
    float v100 = mat_hash(cx + 1, cy, cz);
    float v010 = mat_hash(cx, cy + 1, cz);
    float v110 = mat_hash(cx + 1, cy + 1, cz);
    float v001 = mat_hash(cx, cy, cz + 1);
    float v101 = mat_hash(cx + 1, cy, cz + 1);
    float v011 = mat_hash(cx, cy + 1, cz + 1);
    float v111 = mat_hash(cx + 1, cy + 1, cz + 1);
    F3 k = F3(v100, v010, v001) - v000;
    float xy = v110 - v010 - k.x;
    float yz = v011 - v001 - k.y;
    float zx = v101 - v001 - k.x;
    float xyz = v111 - v011 - v101 + v001 - xy;
    float value = v000 + dot(k, f) + xy * f.x * f.y + yz * f.y * f.z + zx * f.z * f.x + xyz * f.x * f.y * f.z;
    F3 grad = k + F3(xy * f.y + zx * f.z, xy * f.x + yz * f.z, yz * f.y + zx * f.x)
                + xyz * F3(f.y, f.z, f.x) * F3(f.z, f.x, f.y);
    return F4(6.0f * t * (F3(1.0f) - t) * grad, value);
}

BOB_DEV F4 mat_fbm(F3 q, u32 octaves) {
    F4 result(0.0f);
    float amplitude = 0.5f, frequency = 1.0f;
    for (u32 i = 0; i < octaves; ++i) {
        F4 noise = mat_noise(q);
        result.x += noise.x * (frequency * amplitude);
        result.y += noise.y * (frequency * amplitude);
        result.z += noise.z * (frequency * amplitude);
        result.w += noise.w * amplitude;
        q = q * 2.03f + F3(1.7f, 9.2f, 3.1f);
        amplitude *= 0.5f;
        frequency *= 2.03f;
    }
    float inv = 1.0f / (1.0f - 2.0f * amplitude);
    return F4(result.x * inv, result.y * inv, result.z * inv, result.w * inv);
}

BOB_DEV float mat_voronoi(F3 p) {
    i64 cx = i64(clampf(floorf(p.x), -4.6e18f, 4.6e18f));
    i64 cy = i64(clampf(floorf(p.y), -4.6e18f, 4.6e18f));
    i64 cz = i64(clampf(floorf(p.z), -4.6e18f, 4.6e18f));
    float best2 = 1.0f;
    for (int x = -1; x <= 1; ++x) {
        for (int y = -1; y <= 1; ++y) {
            for (int z = -1; z <= 1; ++z) {
                i64 ax = cx + x, ay = cy + y, az = cz + z;
                F3 d = F3(float(ax) - p.x, float(ay) - p.y, float(az) - p.z)
                     + F3(mat_hash(ax, ay, az), mat_hash(ay, az, ax + 7), mat_hash(az, ax, ay + 13));
                best2 = fminf(best2, dot(d, d));
            }
        }
    }
    return sqrtf(best2);
}

BOB_DEV bool mat_mortar(F3 q) {
    float offset = fractf(floorf(q.z) * 0.5f);
    F2 tile = fract2(F2(q.x, q.y) * 0.5f + F2(offset, offset));
    return tile.x < 0.06f || fractf(q.z) < 0.12f || (tile.y < 0.06f && fabsf(q.y) > 1e-9f);
}

BOB_DEV float mat_pattern(u32 kind, F3 q) {
    switch (kind) {
        case SH_CHECKER: {
            F3 cell = F3(floorf(q.x), floorf(q.y), floorf(q.z));
            return 2.0f * fractf(0.5f * (cell.x + cell.y + cell.z));
        }
        case SH_MARBLE: {
            float phase = q.x * 0.6f + q.z * 0.4f + 6.0f * mat_fbm(q * 0.8f, 6).w;
            float v = 1.0f - fabsf(sinf(phase));
            float v2 = v * v;
            return 0.85f * v2 * v2 * v2 + 0.15f * mat_fbm(q * 3.0f, 3).w;
        }
        case SH_WOOD: {
            float r = length(F3(q.y + 3.7f, q.z * 1.6f + 2.3f, 0.0f))
                + 0.5f * mat_fbm(q * F3(0.15f, 0.8f, 0.8f), 4).w + 0.1f * mat_fbm(q * 0.6f, 2).w;
            float late = saturate(1.0f - fabsf(fractf(3.0f * r) - 0.82f) * 10.0f);
            float streak = mat_fbm(q * F3(0.4f, 12.0f, 12.0f), 3).w;
            return 0.75f * late * late + 0.25f * streak;
        }
        case SH_VORONOI: return mat_voronoi(q);
        case SH_WAVE: return 0.5f + 0.5f * sinf(2.0f * (q.x + mat_fbm(q * 0.5f, 3).w));
        case SH_STRIPES: return 2.0f * fractf(floorf(q.z) * 0.5f);
        default: return 0.0f;
    }
}

// Staggered floorboards. Return per-board tone and the fraction covered by a joint.
BOB_DEV F2 mat_planks(F3& p, float w, float fp) {
    float row = floorf(p.y / w);
    float u = p.x / (w * 7.0f) + mat_hash(i64(row), 3, 11);
    float h = mat_hash(i64(floorf(u)), i64(row), 5);
    float fy = (p.y / w - row) * w, fx = fractf(u) * (w * 7.0f);
    float edge = fminf(fminf(fy, w - fy), fminf(fx, w * 7.0f - fx));
    p += F3(h * 40.0f, fractf(h * 7.0f) * 4.0f, h);
    return F2(0.8f + 0.35f * h, 1.0f - smoothstepf(0.0008f, 0.0009f + fp, edge));
}

// Filter individual panes into office runs, then an averaged facade as the footprint grows.
BOB_DEV void mat_windows(const RawMat& m, F3 p, F3 n, float fp, Mat& out) {
    bool side = fabsf(n.x) > fabsf(n.y);
    float scale = m.secondary.w;
    F2 uv = F2(side ? p.y : p.x, p.z) * scale;
    F2 loc = fract2(uv);
    i64 cellx = i64(floorf(uv.x)), celly = i64(floorf(uv.y));
    i64 face = i64(m.tex.x * 7.3f + m.tex.y * 3.1f + copysignf(5.0f, side ? n.x : n.y));
    float lit = m.emission.w > 0.0f ? m.emission.w : 0.5f;
    i64 group = i64(floorf(uv.x / floorf(2.0f + 7.0f * mat_hash(celly, face, 7))));
    bool on = mat_hash(group, celly, face) < lit || mat_hash(celly, face, 3) < lit * 0.3f;
    float hb = mat_hash(group, celly, face + 1);
    float bright = 0.15f + 0.85f * hb * hb * hb;
    bool glass = loc.x > 0.1f && loc.x < 0.9f && loc.y > 0.3f;
    float a1 = smoothstepf(0.3f, 1.5f, fp * scale), a2 = smoothstepf(1.5f, 6.0f, fp * scale);
    float hw = mat_hash(cellx, celly, face);
    float detail = on && glass && hw > 0.1f ? bright * (0.75f + 0.35f * loc.y) * (0.6f + 0.4f * hw) : 0.0f;
    float run = on ? bright * 0.56f * 0.73f : 0.0f;
    float average = (lit + (1.0f - lit) * lit * 0.3f) * 0.36f * 0.56f * 0.73f;
    float intensity = mixf(mixf(detail, run, a1), average, a2);
    F3 tint = mix(F3(1.0f, 0.72f, 0.45f), F3(0.82f, 0.92f, 1.0f),
                  0.7f * mat_hash(face, 1, 2) + 0.3f * mat_hash(group, celly, 5));
    out.emit = xyz(m.emission) * tint * intensity;
    float pane = mixf(glass ? 1.0f : 0.0f, 0.56f, a1);
    out.base = mix(xyz(m.color), xyz(m.secondary), pane);
    out.metallic = mixf(out.metallic, 0.6f, pane);
    out.rough = mixf(out.rough, 0.05f, pane);
}

// Bob repeats each photo tile but clamps bilinear taps at that tile's border.
// ImageInfo.offset is a pixel offset, so a photo and the HDRI can share a buffer.
BOB_DEV F3 mat_texel(ImageInfo im, F2 uv, const float4* pixels) {
    u32 w = im.width, h = im.height;
    uv.y *= float(w) / float(h);
    F2 xyv = F2(fractf(uv.x), 1.0f - fractf(uv.y)) * F2(float(w), float(h));
    F2 pos = clamp2(xyv - F2(0.5f, 0.5f), F2(0.0f, 0.0f), F2(fmaxf(float(w) - 1.001f, 0.0f), fmaxf(float(h) - 1.001f, 0.0f)));
    u32 ax = min(u32(pos.x), w - 1u), ay = min(u32(pos.y), h - 1u);
    u32 bx = min(ax + 1u, w - 1u), by = min(ay + 1u, h - 1u);
    F2 t = fract2(pos);
    u32 row0 = im.offset + ay * w, row1 = im.offset + by * w;
    return mix(mix(xyz(pixels[row0 + ax]), xyz(pixels[row0 + bx]), t.x),
               mix(xyz(pixels[row1 + ax]), xyz(pixels[row1 + bx]), t.x), t.y);
}

BOB_DEV F3 mat_photo(ImageInfo im, const float4* pixels, F3 p,
                     F3 offset, F3 n, float scale) {
    if (!im.width || !im.height) return F3(0.0f);
    p = p / scale + offset / float(im.width);
    F3 weight = n * n;
    weight = weight * weight;
    F3 c(0.0f);
    if (weight.x > 1e-3f) c += weight.x * mat_texel(im, F2(p.y, p.z), pixels);
    if (weight.y > 1e-3f) c += weight.y * mat_texel(im, F2(p.x, p.z), pixels);
    if (weight.z > 1e-3f) c += weight.z * mat_texel(im, F2(p.x, p.y), pixels);
    return c / fmaxf(weight.x + weight.y + weight.z, 1e-12f);
}

// Pattern space uses the part's bounding-box centre. Texture maps use world space.
BOB_DEV Mat eval_material(const RawMat& m, F3 pw, F3& n,
                          F3 d, float fp, const ImageInfo* info,
                          const float4* pixels) {
    Mat out;
    out.base = xyz(m.color);
    out.emit = xyz(m.emission);
    out.metallic = m.pbr.x;
    out.rough = m.pbr.y;
    u32 kind = u32(m.pattern.x);
    float bump = m.pattern.y;
    F3 local = pw - xyz(m.tex);
    if (kind) {
        F3 p = local;
        float scale = m.secondary.w;
        F2 board(1.0f, 0.0f);
        if (kind == SH_WOOD && m.pattern.z > 0.0f) {
            board = mat_planks(p, m.pattern.z, fp);
        }
        // Keep faces on a cell boundary (e.g. the ground plane) in one cell.
        F3 q = p * scale + 1.234e-4f;
        float s, stone = 0.0f;
        F3 grad(0.0f);
        if (kind == SH_GRADIENT) {
            s = saturate(0.5f + 0.5f * p.z / fmaxf(m.tex.w, 1e-9f));
        } else if (kind == SH_NOISE || kind == SH_ALPINE) {
            F4 noise = mat_fbm(q, 5);
            grad = F3(noise.x, noise.y, noise.z);
            s = noise.w;
        } else if (kind == SH_RIPPLE) {
            s = 0.0f;
            if (bump > 0.0f) {
                F3 f = unit(F3(d.x, d.y + 1e-9f, 0.0f));
                F3 side = F3(-f.y, f.x, 0.0f);
                F4 noise = mat_fbm(F3(dot(q, f), dot(q, side) * 0.25f, q.z), 4);
                grad = (f * noise.x + side * (noise.y * 0.25f)) * fabsf(n.z);
            }
        } else if (kind == SH_BRICK) {
            F4 noise = mat_fbm(q * 3.0f, 3);
            grad = F3(noise.x, noise.y, noise.z) * 0.45f;
            stone = 0.15f * noise.w;
            s = mat_mortar(q) ? 1.0f : stone;
        } else {
            s = mat_pattern(kind, q);
        }
        out.base = mix(xyz(m.color), xyz(m.secondary), s) * (board.x * (1.0f - 0.8f * board.y));
        out.rough = mixf(out.rough, 0.9f, board.y);
        if (kind == SH_ALPINE) {
            float line = m.pattern.z != 0.0f ? m.pattern.z : m.tex.z + m.tex.w * 0.35f;
            float rock = 1.0f - smoothstepf(0.62f, 0.8f, n.z + (s - 0.5f) * 0.3f);
            float snow = smoothstepf(-0.03f, 0.03f,
                (pw.z - line) / fmaxf(m.tex.w, 1e-9f) + (s - 0.5f) * 0.2f)
                * smoothstepf(0.45f, 0.65f, n.z + (s - 0.5f) * 0.2f);
            float grain = mat_fbm(q * 5.0f, 3).w;
            out.base = mix(mix(xyz(m.color) * (0.7f + 0.6f * s),
                               xyz(m.secondary) * (0.6f + 0.8f * grain), rock),
                           F3(0.9f, 0.92f, 0.96f), snow);
            out.rough = 0.9f - 0.45f * snow;
        }
        if (m.emission.w > 0.0f) out.emit = out.emit * s;
        if (kind == SH_WINDOWS && fabsf(n.z) < 0.5f) mat_windows(m, p, n, fp, out);
        if (kind == SH_MARBLE || kind == SH_WOOD) {
            out.rough = clampf(out.rough + (s - 0.5f) * 0.1f, 0.02f, 1.0f);
        }
        if (bump > 0.0f) {
            float safeScale = fmaxf(scale, 1e-3f);
            float e = 0.025f / safeScale;
            F3 g(0.0f);
            if (kind == SH_NOISE || kind == SH_ALPINE || kind == SH_RIPPLE) {
                g = grad * scale;
            } else {
                // Mortar edges use finite differences over the analytic stone gradient.
                float gg[3];
                for (int axis = 0; axis < 3; ++axis) {
                    F3 sampleP = q;
                    set3(sampleP, axis, get3(sampleP, axis) + e * scale);
                    float value = kind == SH_BRICK
                        ? (mat_mortar(sampleP) ? 1.0f : stone + get3(grad, axis) * e * scale)
                        : mat_pattern(kind, sampleP);
                    gg[axis] = (value - s) / e;
                }
                g = F3(gg[0], gg[1], gg[2]);
            }
            n = unit(n - (g - n * dot(g, n)) * (bump * 0.02f / safeScale * scale));
        }
    }

    if (m.fx.y > 0.0f) {
        float wear = m.fx.y;
        float sm = mat_fbm(local * 25.0f + F3(3.1f, 7.7f, 1.3f), 4).w;
        out.base = out.base * (1.0f - 0.12f * wear * sm);
        out.rough += wear * 0.25f * smoothstepf(0.4f, 0.8f, sm);
        F4 nn = mat_noise(local * 700.0f);
        F3 g = F3(nn.x, nn.y, nn.z);
        n = unit(n - (g - n * dot(g, n)) * (wear * 0.08f * saturate(1.0f - fp * 700.0f)));
    }

    float tile = fmaxf(m.pattern.w, 1e-3f);
    if (m.images.x > 0) {
        out.base = mat_photo(info[m.images.x - 1], pixels, pw, F3(0.0f), n, tile) * xyz(m.color);
    }
    if (m.images.y > 0) {
        out.rough = lum(mat_photo(info[m.images.y - 1], pixels, pw, F3(0.0f), n, tile));
    }
    if (m.images.z > 0 && bump != 0.0f) {
        ImageInfo im = info[m.images.z - 1];
        F3 t, b;
        onb(n, t, b);
        float h = lum(mat_photo(im, pixels, pw, F3(0.0f), n, tile));
        float dx = lum(mat_photo(im, pixels, pw, t, n, tile)) - h;
        float dy = lum(mat_photo(im, pixels, pw, b, n, tile)) - h;
        n = unit(n - (t * dx + b * dy) * bump);
    }
    out.metallic = saturate(out.metallic);
    out.rough = clampf(out.rough, 0.02f, 1.0f);
    out.transmission = saturate(m.pbr.z);
    out.ior = fmaxf(m.pbr.w, 1.0001f);
    out.clearcoat = saturate(m.finish.x);
    out.sheen = saturate(m.finish.y);
    out.alpha = saturate(m.color.w);
    out.cc_a = 0.0025f;
    out.edge = xyz(m.edge);
    out.asp = sqrtf(1.0f - 0.9f * saturate(m.finish.z));
    out.lam = false;
    return out;
}
