// Port of Bob's path integrator. Each thread accumulates a bounded batch of
// samples for one pixel. All BSDFs and area densities use solid-angle PDFs.
#pragma once
#include "Shared.hip"
#include "Random.hip"
#include "BSDF.hip"
#include "Materials.hip"
#include "Lights.hip"
#include "Intersect.hip"

BOB_DEV F3 limit_energy(F3 v, float cap) {
    float peak = max3(v);
    return cap > 0.0f && peak > cap ? v * (cap / peak) : v;
}

BOB_DEV bool isfin(float x) { return x == x && fabsf(x) <= 3.4028234e38f; }

BOB_DEV LightSample emissive_sample(const Scene& sc, F3 p, Rng& rng) {
    float total = sc.cfg->params.w;
    float x = rng.f() * total;
    u32 lo = 0, hi = sc.cfg->counts.z - 1;
    while (lo < hi) {
        u32 mid = lo + ((hi - lo) >> 1);
        if (sc.emitters[mid].cdf < x) lo = mid + 1;
        else hi = mid;
    }
    Emitter e = sc.emitters[lo];
    const float4* v = sc.vertices + e.tri * 3u;
    float u = sqrtf(rng.f());
    float r = rng.f();
    F3 q = mix(xyz(v[0]), mix(xyz(v[1]), xyz(v[2]), r), u);
    F3 dv = q - p;
    float dsq = dot(dv, dv);
    if (dsq < 1e-12f) { LightSample bad = {}; bad.dist = 0.0f; bad.pdf = 0.0f; return bad; }
    float dist = sqrtf(dsq);
    F3 wi = dv / dist;
    F3 ng = geometric_normal(sc, e.tri);
    float co = -dot(ng, wi);
    if (co <= 1e-6f) { LightSample bad = {}; bad.dist = 0.0f; bad.pdf = 0.0f; return bad; }
    float pdf = e.lum * dsq / (total * co);
    const RawMat& raw = sc.materials[__float_as_uint(sc.attrs[e.tri].n0.w)];
    F3 le = xyz(raw.emission);
    if (raw.pattern.x != 0.0f) {
        F3 n = ng;
        le = eval_material(raw, q, n, ng, 0.0f, sc.info, sc.pixels).emit;
    }
    LightSample ls;
    ls.wi = wi;
    ls.dist = dist * (1.0f - 1e-5f);
    ls.radiance = le / pdf;
    ls.pdf = pdf;
    return ls;
}

BOB_DEV F3 direct_sample(const Scene& sc, const Mat& m, F3 p, F3 po,
                         F3 n, F3 ng, F3 wo, F3 probs,
                         Rng& rng, u32 index) {
    LightSample ls;
    if (index < sc.cfg->counts.y) {
        ls = sample_light(sc.lights[index], p, rng);
    } else if (index == sc.cfg->counts.y && sc.cfg->world.image.x != 0u) {
        F3 wi = sample_env(sc.cfg->world, rng, sc.pixels);
        float pdf = env_pdf(sc.cfg->world, wi, sc.pixels);
        if (pdf <= 0.0f) return F3(0.0f);
        ls.wi = wi;
        ls.dist = 1e30f;
        ls.radiance = environment(sc.cfg->world, wi, sc.pixels) / pdf;
        ls.pdf = pdf;
    } else {
        ls = emissive_sample(sc, p, rng);
    }
    if (ls.dist <= 0.0f || dot(ls.wi, ng) <= 0.0f) return F3(0.0f);
    F3 f = eval_opaque(m, n, wo, ls.wi);
    if (max3(f) <= 0.0f) return F3(0.0f);
    F3 tr = visibility(sc, po, ls.wi, ls.dist);
    if (max3(tr) <= 0.0f) return F3(0.0f);
    float weight = ls.pdf > 0.0f ? power_heuristic(ls.pdf, pdf_opaque(m, n, wo, ls.wi, probs)) : 1.0f;
    return f * ls.radiance * tr * weight;
}

BOB_DEV F3 sample_diffuse(F3 n, Rng& rng) {
    F2 r = rng.pair();
    return cosine_sample(n, r.x, r.y);
}

// Random-walk subsurface scattering, with a different mean free path per channel.
BOB_DEV bool scatter(const Scene& sc, const RawMat& raw, Mat& m,
                     Hit& s, F3& n, F3& wo,
                     F3& beta, Rng& rng) {
    float weight = saturate(raw.fx.w) * (1.0f - m.metallic);
    if (rng.f() >= 0.5f * weight) {
        m.base *= 1.0f - weight;
        beta /= 1.0f - 0.5f * weight;
        return true;
    }
    F3 a = clamp3(max3(xyz(raw.sssColor)) > 0.0f ? xyz(raw.sssColor) : m.base, 0.0f, 0.999f);
    F3 scale = 1.9f - a + 3.5f * (a - 0.8f) * (a - 0.8f);
    F3 extinction = 1.0f / vmax(xyz(raw.sssRadius) * scale, 1e-7f);
    F3 sigma = extinction * (F3(1.0f) - vexp(a * (-5.09406f + a * (2.61188f - a * 4.31805f))));
    F3 w = F3(1.0f) - fresnel_dielectric(dot(n, wo), m.ior);
    F3 d = sample_diffuse(-s.ng, rng);
    F3 o = s.p - s.ng * epsilon_at(s.p);
    for (u32 i = 0; i < 256; ++i) {
        u32 k = min(u32(rng.f() * 3.0f), 2u);
        float dist = -logf(1.0f - rng.f()) / get3(extinction, int(k));
        Hit exit;
        bool hit = surface(sc, o, d, dist, exit);
        F3 tr = vexp(-extinction * (hit ? exit.t : dist));
        if (hit) {
            beta *= w * tr * (6.0f / fmaxf(tr.x + tr.y + tr.z, 1e-30f));
            s = exit;
            s.ng = -s.ng;
            s.n = n = wo = -s.n;
            m.lam = true;
            m.base = F3(1.0f);
            m.metallic = m.clearcoat = 0.0f;
            m.rough = m.asp = 1.0f;
            return true;
        }
        F3 pd = extinction * tr;
        w *= sigma * tr * (3.0f / fmaxf(pd.x + pd.y + pd.z, 1e-30f));
        o += d * dist;
        float z = 1.0f - 2.0f * rng.f();
        float r = sqrtf(fmaxf(1.0f - z * z, 0.0f));
        float angle = 2.0f * BOB_PI * rng.f();
        d = F3(r * cosf(angle), r * sinf(angle), z);
    }
    return false;
}

struct Branch {
    F3 origin, direction, weight, extinction;
    u32 bounce;
};

// Keep the path loop out of the sample loop, as on Metal: keeping the two
// separate made repeated runs of the same scene more repeatable.
__device__ __attribute__((noinline)) F3 trace_path(const Scene& sc, F3 o, F3 d,
                         Rng& rng, F3& albedo, F3& normal) {
    const Config& cfg = *sc.cfg;
    F3 L(0.0f), beta(1.0f), tint(1.0f), extinction(0.0f);
    float pdf = 0.0f, blur = 0.0f, travel = 0.0f;
    bool guide = true, opaque = false;
    u32 bounce = 0, queued = 0, splits = 0;
    Branch pending[3];
    u32 nSamples = cfg.counts.y + u32(cfg.world.image.x > 0) + u32(cfg.counts.z > 0);
    for (;;) {
        float seg = 0.0f;
        u32 passes = 0;
        for (;;) {
            Hit s;
            bool found = surface(sc, o, d, 1e30f, s);
            float dist = found ? s.t : 1e30f;
            if (extinction.x != 0.0f || extinction.y != 0.0f || extinction.z != 0.0f)
                beta *= vexp(-extinction * dist);
            if (cfg.world.bottom.w > 0.0f) {
                fog(cfg.world, o, d, dist, L, beta);
                if (max3(beta) <= 0.0f) break;
            }
            float cap = bounce >= 2 ? cfg.params.y : 0.0f;
            bool counted = opaque && pdf == 0.0f;
            if (!counted) {
                for (u32 i = 0; i < cfg.counts.y; ++i) {
                    const Light& lt = sc.lights[i];
                    if (bounce == 0 && lt.le.w == 0.0f) continue;
                    float lpdf = hit_light(lt, o, d, dist, seg);
                    if (lpdf > 0.0f) {
                        float w = pdf > 0.0f ? power_heuristic(pdf, lpdf) : 1.0f;
                        L += limit_energy(beta * xyz(lt.le) * w, cap);
                    }
                }
            }
            if (!found) {
                F3 skyColor = environment(cfg.world, d, sc.pixels);
                if (cfg.world.image.x == 0u || !counted) {
                    float w = cfg.world.image.x > 0u && pdf > 0.0f
                        ? power_heuristic(pdf, env_pdf(cfg.world, d, sc.pixels)) : 1.0f;
                    L += limit_energy(beta * skyColor * w, cap);
                }
                if (guide) {
                    albedo = tint * skyColor;
                    normal = -d;
                }
                break;
            }

            travel += dist;
            const RawMat& raw = sc.materials[s.mat];
            F3 n = s.n;
            float fp = travel * cfg.params.z * (1.0f + 30.0f * blur);
            Mat m = eval_material(raw, s.p, n, d, fp, sc.info, sc.pixels);
            if (blur > 0.0f && m.transmission <= 0.0f) {
                m.rough = fmaxf(m.rough, blur);
                m.cc_a = fmaxf(m.cc_a, blur * blur);
            }
            if (dot(n, s.ng) < 0.0f) n = s.n;
            float eps = epsilon_at(s.p);
            if (m.alpha < 1.0f && (m.alpha <= 0.0f || rng.f() >= m.alpha)) {
                if (++passes > 64) break;
                seg += dist + eps;
                o = s.p + d * eps;
                continue;
            }
            if (raw.fx.z > 0.0f && bounce < 2) {
                float r = clampf(raw.tex.w * 0.5f, 0.005f, 0.2f);
                Hit occlusion;
                if (surface(sc, s.p + s.ng * eps, sample_diffuse(n, rng), r, occlusion)) {
                    float k = saturate(raw.fx.z * 2.0f * (1.0f - occlusion.t / r));
                    m.base = m.base * mix(F3(1.0f), F3(0.3f, 0.26f, 0.2f), k);
                    m.rough = mixf(m.rough, 1.0f, k);
                }
            }
            bool mirror = m.rough < 0.15f && (m.transmission > 0.5f || m.metallic > 0.5f || max3(m.base) < 0.03f);
            if (guide && (!mirror || bounce >= 3)) {
                albedo = tint * m.base;
                normal = n;
                guide = false;
            }
            if (max3(m.emit) > 0.0f && s.front && !counted) {
                float w = 1.0f;
                if (pdf > 0.0f && cfg.params.w > 0.0f) {
                    float dt = seg + dist;
                    float lpdf = lum(xyz(raw.emission)) * dt * dt / (cfg.params.w * fmaxf(-dot(s.ng, d), 1e-9f));
                    w = power_heuristic(pdf, lpdf);
                }
                L += limit_energy(beta * m.emit * w, cap);
            }
            if (bounce >= cfg.frame.w) break;
            passes = 0;
            seg = 0.0f;
            F3 wo = -d;
            if (m.transmission > 0.0f && rng.f() < m.transmission * (1.0f - m.metallic)) {
                F3 h = n;
                if (m.rough > 0.03f) {
                    F2 u = rng.pair();
                    h = ggx_sample_h(n, m.rough * m.rough, u.x, u.y);
                }
                float eta = s.front ? m.ior : 1.0f / m.ior;
                float ci = dot(wo, h);
                float fr = fresnel_dielectric(fmaxf(ci, 0.0f), eta);
                float k = 1.0f / eta;
                float c2 = 1.0f - k * k * (1.0f - ci * ci);
                F3 reflected = unit(h * (2.0f * ci) - wo);
                F3 transmitted = unit(d * k + h * (k * ci - sqrtf(fmaxf(0.0f, c2))));
                // Split the first three sharp dielectric interactions. Tracing
                // both directions keeps the sky's reflection on glass stable.
                bool split = !opaque && m.rough <= 0.03f && splits < 3u && fr > 0.0f && fr < 1.0f
                    && c2 >= 0.0f && dot(reflected, s.ng) > 0.0f && dot(transmitted, s.ng) < 0.0f;
                if (split) {
                    Branch br;
                    br.origin = s.p + reflected * eps;
                    br.direction = reflected;
                    br.weight = beta * fr;
                    br.extinction = extinction;
                    br.bounce = bounce + 1;
                    pending[queued++] = br;
                    ++splits;
                    beta *= (1.0f - fr);
                }
                if (!split && (rng.f() < fr || c2 < 0.0f)) {
                    if (dot(reflected, s.ng) <= 0.0f) break;
                    d = reflected;
                } else {
                    if (dot(transmitted, s.ng) >= 0.0f) break;
                    beta *= 1.0f / (eta * eta);
                    extinction = F3(0.0f);
                    if (s.front) {
                        if (raw.finish.w > 0.0f) extinction = -vlog(vmax(xyz(raw.color), 1e-4f)) / raw.finish.w;
                        else beta *= m.base;
                        tint *= m.base;
                    }
                    d = transmitted;
                }
                o = s.p + d * eps;
                pdf = 0.0f;
                ++bounce;
                continue;
            }

            if (guide) tint *= mix(F3(0.04f), m.base, m.metallic);
            if (raw.fx.w > 0.0f && s.front && !scatter(sc, raw, m, s, n, wo, beta, rng)) break;
            F3 probs = lobe_probs(m, dot(n, wo));
            F3 po = s.p + s.ng * epsilon_at(s.p);
            for (u32 j = 0; j < nSamples; ++j) {
                F3 dl = direct_sample(sc, m, s.p, po, n, s.ng, wo, probs, rng, j);
                L += limit_energy(beta * dl, bounce >= 1 ? cfg.params.y : 0.0f);
            }

            float r = rng.f();
            F2 u = rng.pair();
            F3 wi;
            if (r < probs.x) {
                blur = 0.6f;
                wi = cosine_sample(n, u.x, u.y);
            } else {
                wi = sample_specular(m, n, wo, r >= probs.x + probs.y, u.x, u.y);
            }
            if (dot(wi, s.ng) <= 0.0f) break;
            pdf = pdf_opaque(m, n, wo, wi, probs);
            if (pdf <= 1e-12f) break;
            beta *= eval_opaque(m, n, wo, wi) / pdf;
            opaque = true;
            o = po;
            d = wi;
            if (++bounce > 3) {
                float q = clampf(max3(beta), 0.05f, 0.95f);
                if (rng.f() > q) break;
                beta /= q;
            }
            beta = limit_energy(beta, 20.0f);
        }
        if (!queued) break;
        Branch branch = pending[--queued];
        o = branch.origin;
        d = branch.direction;
        beta = branch.weight;
        extinction = branch.extinction;
        bounce = branch.bounce;
        pdf = blur = 0.0f;
        opaque = guide = false;
    }
    return L;
}

extern "C" __global__ void trace_pixels(
    const Config* cfg,
    const float4* vertices,
    const Attr* attrs,
    const float4* edges,
    const RawMat* materials,
    const Light* lights,
    const Emitter* emitters,
    const ImageInfo* info,
    const float4* pixels,
    const BvhNode* nodes,
    const u32* order,
    Output* outputs,
    uint4 job,
    uint4 tile)
{
    u32 lx = blockIdx.x * blockDim.x + threadIdx.x;
    u32 ly = blockIdx.y * blockDim.y + threadIdx.y;
    if (lx >= tile.x || ly >= tile.y) return;
    u32 px = lx + job.z, py = ly + job.w;
    if (px >= cfg->frame.x || py >= cfg->frame.y) return;
    u32 id = py * cfg->frame.x + px;
    Scene sc = {cfg, vertices, attrs, edges, materials, lights, emitters, info, pixels, nodes, order};
    Output sum;
    if (job.x != 0u) {
        sum = outputs[id];
    } else {
        sum.color = make_float4(0.0f, 0.0f, 0.0f, 0.0f);
        sum.albedo = make_float4(0.0f, 0.0f, 0.0f, 0.0f);
        sum.normal = make_float4(0.0f, 0.0f, 0.0f, 0.0f);
    }
    Rng rng;
    rng.init(cfg->options.x, cfg->options.y, id, job.x,
             __float_as_uint(sum.albedo.w), __float_as_uint(sum.normal.w));
    float aspect = float(cfg->frame.x) / float(cfg->frame.y);
    F2 pcoord = F2(float(px), float(py));
    for (u32 s = job.x; s < job.x + job.y; ++s) {
        rng.start(s);
        F2 uv = (pcoord + rng.pair()) / F2(float(cfg->frame.x), float(cfg->frame.y)) * 2.0f - F2(1.0f, 1.0f);
        F3 delta = xyz(cfg->right) * (uv.x * aspect) - xyz(cfg->up) * uv.y;
        F3 o = xyz(cfg->pos);
        F3 d = xyz(cfg->forward);
        if (cfg->forward.w > 0.0f) {
            o += delta * cfg->forward.w;
        } else {
            d = unit(d + delta * cfg->pos.w);
            if (cfg->right.w > 0.0f) {
                F3 focus = o + d * (cfg->up.w / dot(d, xyz(cfg->forward)));
                float radius = cfg->right.w * 0.5f * sqrtf(rng.f());
                float angle = 2.0f * BOB_PI * rng.f();
                o += radius * (xyz(cfg->right) * cosf(angle) + xyz(cfg->up) * sinf(angle));
                d = unit(focus - o);
            }
        }
        F3 albedo(0.0f), normal(0.0f);
        F3 c = trace_path(sc, o, d, rng, albedo, normal);
        if (!(isfin(c.x) && isfin(c.y) && isfin(c.z))) c = F3(0.0f);
        float y = lum(c);
        F3 cc = xyz(sum.color) + F3(c.x, c.y, c.z);
        sum.color = make_float4(cc.x, cc.y, cc.z, sum.color.w + y * y);
        sum.albedo.x += albedo.x;
        sum.albedo.y += albedo.y;
        sum.albedo.z += albedo.z;
        sum.normal.x += normal.x;
        sum.normal.y += normal.y;
        sum.normal.z += normal.z;
    }
    sum.albedo.w = __uint_as_float(u32(rng.state));
    sum.normal.w = __uint_as_float(u32(rng.state >> 32));
    outputs[id] = sum;
}
