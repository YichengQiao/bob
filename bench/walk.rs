// The walk through the tree against every triangle: bench/test_walk.py puts this at the end of render.rs.
#[cfg(test)]
mod walk {
    use super::*;

    /// Numbers that look random, the same ones each time.
    struct Dice(u64);
    impl Dice {
        fn next(&mut self) -> f64 {
            self.0 = self.0.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
            let x = (self.0 ^ self.0 >> 29).wrapping_mul(0xBF58476D1CE4E5B9);
            (x >> 11) as f64 / (1u64 << 53) as f64
        }
        fn sign(&mut self) -> f64 {
            self.next() * 2.0 - 1.0
        }
        fn point(&mut self, size: f64) -> [f64; 3] {
            [self.sign() * size, self.sign() * size, self.sign() * size]
        }
        fn below(&mut self, n: usize) -> usize {
            (self.next() * n as f64) as usize
        }
    }

    fn v(p: [f64; 3]) -> V3 {
        v3(rl(p[0]), rl(p[1]), rl(p[2]))
    }

    fn add(a: [f64; 3], b: [f64; 3]) -> [f64; 3] {
        [a[0] + b[0], a[1] + b[1], a[2] + b[2]]
    }

    type Corners = [[f64; 3]; 3];

    fn tree(ts: &[Corners]) -> Bvh {
        let (mut tris, mut attrs) = (Vec::new(), Vec::new());
        for (i, t) in ts.iter().enumerate() {
            let p = v(t[0]);
            tris.push(Tri { p0: p, e1: v(t[1]).sub(p), e2: v(t[2]).sub(p) });
            attrs.push(TriAttr { n0: V3::zero(), n1: V3::zero(), n2: V3::zero(), mat: (i % 3) as u32, edge: i as u32 });
        }
        let mut b = Bvh::new(tris, attrs);
        b.build(0, false, 4);
        b
    }

    /// What is nearest by trying every triangle, with the rule for those equally far off, and how many the ray meets.
    fn all(b: &Bvh, o: V3, d: V3, tmax: Real) -> (Option<(f64, u32)>, i32) {
        let (mut best, mut near, mut met) = (None, (u64::MAX, u32::MAX, u32::MAX), 0);
        for q in b.quads.iter() {
            let mut at = [f64x4::splat(0.0); 4];
            let bits = meet(q, &o, &d, tmax, &mut at);
            for j in 0..4 {
                if bits >> j & 1 == 0 {
                    continue;
                }
                let k = q.base as usize + j;
                let tt = at[2].to_array()[j];
                let t = b.tris[k];
                let far = (rl(tt) * if t.e1.cross(t.e2).dot(d) < rl(0.0) { 1.0 - 1e-9 } else { 1.0 + 1e-9 }).get().to_bits() >> 19;
                let n = b.attrs[k].edge;
                met += 1;
                // Of those equally far off, the last part, and of its triangles the first.
                if (far, u32::MAX - b.attrs[k].mat, n) < near {
                    near = (far, u32::MAX - b.attrs[k].mat, n);
                    best = Some((tt, n));
                }
            }
        }
        (best, met)
    }

    /// Rays of every kind against `ts`: how many met something.
    fn check(name: &str, ts: &[Corners], rays: usize) -> usize {
        let b = tree(ts);
        assert_eq!(b.tris.len(), ts.len());
        let mut dice = Dice(ts.len() as u64 + 7);
        let (mut lo, mut hi) = ([f64::MAX; 3], [f64::MIN; 3]);
        for p in ts.iter().flatten() {
            for a in 0..3 {
                (lo[a], hi[a]) = (lo[a].min(p[a]), hi[a].max(p[a]));
            }
        }
        if ts.is_empty() {
            (lo, hi) = ([-1.0; 3], [1.0; 3]);
        }
        let size = (0..3).map(|a| hi[a] - lo[a]).fold(1e-30, f64::max);
        let mut st: Stack = [(0, 0.0); STACK];
        let mut half = Material::default_mat();
        half.alpha = rl(0.5);
        let mats = vec![half.clone(), half.clone(), half];
        let sc = Scene::new();
        let env = Env::new(&sc.world, None);
        let (lights, places, edges) = (Vec::new(), Vec::new(), Vec::new());
        let (all_solid, none_solid) = (vec![true; 3], vec![false; 3]);
        let seen = |opaque| Ctx { bvh: &b, mats: &mats, lights: &lights, world: &sc.world, ground: None, bounces: 1, clamp: rl(0.0), opaque, tex: &places,
            emit_tri: Vec::new(), emit_cdf: Vec::new(), emit_near: Vec::new(), exp: rl(1.0), emit_total: rl(0.0), pix: rl(0.0), env: &env, edges: &edges,
            imgs: &sc.images, clear: false, part: false, hair: Bvh::none(), film: false, air: Air { ..sc.air }, fall: Vec::new(), spots: Vec::new(), known: 0 };
        let (solid, glassy) = (seen(&all_solid), seen(&none_solid));
        let mut met = 0;
        for i in 0..rays {
            // Where it goes to: a corner, an edge, inside a triangle, or anywhere.
            let aim = if ts.is_empty() || i % 5 == 4 {
                add([lo[0], lo[1], lo[2]], [dice.next() * size, dice.next() * size, dice.next() * size])
            } else {
                let t = ts[dice.below(ts.len())];
                let (mut a, mut b) = (dice.next(), dice.next());
                match i % 5 {
                    0 => (a, b) = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)][dice.below(3)],
                    1 => b = 0.0,
                    2 => b = 1.0 - a,
                    _ => if a + b > 1.0 { (a, b) = (1.0 - a, 1.0 - b) },
                }
                [0, 1, 2].map(|k| t[0][k] + (t[1][k] - t[0][k]) * a + (t[2][k] - t[0][k]) * b)
            };
            // Where from: along an axis with zeros of both signs, near by, far off, or from the point itself.
            let axis = dice.below(3);
            let (from, d) = match i / 5 % 5 {
                0 => {
                    let s = if dice.next() < 0.5 { 1.0 } else { -1.0 };
                    let mut d = [if dice.next() < 0.5 { 0.0 } else { -0.0 }, if dice.next() < 0.5 { 0.0 } else { -0.0 }, 0.0];
                    d[axis] = s;
                    let mut o = aim;
                    o[axis] -= s * size * dice.next() * 2.0;
                    (o, d)
                }
                1 => {
                    let mut d = dice.point(1.0);
                    d[axis] = 0.0;
                    (add(aim, d.map(|x| -x * size)), d)
                }
                2 => {
                    let d = dice.point(1.0);
                    (add(aim, d.map(|x| -x * size * 1000.0)), d)
                }
                3 => (aim, dice.point(1.0)),
                _ => {
                    let d = dice.point(1.0);
                    (add(aim, d.map(|x| -x * size)), d)
                }
            };
            let (o, d) = (v(from), v(d).norm_in());
            let tmax = if i % 7 == 6 { rl(size * dice.next() * 2.0) } else { rl(1e30) };
            let (want, count) = all(&b, o, d, tmax);
            let got = b.traverse(&o, &d, tmax, None, &mut V3::zero(), &mut st).map(|h| (h.t.get(), b.attrs[h.tri].edge));
            assert_eq!(got, want, "{name}: ray {i} from {from:?} along {:?} to {tmax:?}", [d.x.get(), d.y.get(), d.z.get()]);
            // Shadows: any opaque triangle stops the light, and each that lets half through halves it.
            let mut tr = V3::splat(rl(1.0));
            let dark = b.traverse(&o, &d, tmax, Some(&solid), &mut tr, &mut st).is_some();
            assert_eq!(dark, count > 0, "{name}: shadow ray {i} from {from:?}");
            let dark = b.traverse(&o, &d, tmax, Some(&glassy), &mut tr, &mut st).is_some();
            assert_eq!((dark, if dark { 0.0 } else { tr.x.get() }), (count > 9, if count > 9 { 0.0 } else { 0.5f64.powi(count) }), "{name}: half shadow of ray {i} from {from:?}");
            met += want.is_some() as usize;
        }
        met
    }

    fn cloud(n: usize, size: f64, each: f64, at: f64) -> Vec<Corners> {
        let mut dice = Dice(n as u64);
        (0..n).map(|_| { let p = add(dice.point(size), [at, at, at]); [p, add(p, dice.point(each)), add(p, dice.point(each))] }).collect()
    }

    /// Points of a level grid of n by n squares, two triangles each.
    fn sheet(n: usize, z: f64) -> Vec<Corners> {
        let mut out = Vec::new();
        for i in 0..n * n {
            let (x, y) = ((i % n) as f64, (i / n) as f64);
            out.push([[x, y, z], [x + 1.0, y, z], [x + 1.0, y + 1.0, z]]);
            out.push([[x, y, z], [x + 1.0, y + 1.0, z], [x, y + 1.0, z]]);
        }
        out
    }

    #[test]
    fn every_triangle() {
        let mut met = Vec::new();
        let mut try_out = |name: &str, ts: &[Corners], rays: usize| met.push((name.to_string(), ts.len(), rays, check(name, ts, rays)));
        for n in 0..34 {
            try_out("few", &cloud(n, 1.0, 1.0, 0.0), 2000);
        }
        try_out("cloud", &cloud(3000, 1.0, 0.1, 0.0), 40000);
        try_out("many", &cloud(30000, 1.0, 0.03, 0.0), 1000);
        try_out("tiny", &cloud(2000, 1e-3, 1e-4, 0.0), 40000);
        try_out("tiny far from 0", &cloud(1000, 1.0, 0.05, 1e4), 40000);
        try_out("huge", &cloud(1000, 1e6, 2e5, 0.0), 40000);
        try_out("beyond single precision", &cloud(300, 1e39, 1e39, 0.0), 5000);
        // Thin ones, along the axes and across.
        let mut dice = Dice(5);
        let thin: Vec<Corners> = (0..1500).map(|i| {
            let p = dice.point(1.0);
            let mut e = [0.0; 3];
            e[i % 3] = 1.0;
            let mut w = dice.point(1e-5);
            if i % 2 == 0 { e = dice.point(1.0); } else { w[i % 3] = 0.0; }
            [p, add(p, e), add(p, w)]
        }).collect();
        try_out("thin", &thin, 40000);
        // Tiny among huge, each in the plane of others.
        let mut mixed = sheet(24, 0.0);
        mixed.extend(sheet(24, 1.0));
        mixed.push([[-1e6, -1e6, 0.0], [1e6, -1e6, 0.0], [0.0, 1e6, 0.0]]);
        mixed.extend(cloud(500, 20.0, 1e-3, 5.0));
        try_out("mixed", &mixed, 40000);
        // The same triangles many times over, so that only the rule decides.
        let mut same = Vec::new();
        for _ in 0..40 {
            same.extend(cloud(30, 1.0, 1.0, 0.0));
        }
        try_out("the same 40 times", &same, 20000);
        let one = [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]];
        try_out("one 1000 times", &vec![one; 1000], 5000);
        // Halving in size again and again makes the deepest tree.
        let mut deep = Vec::new();
        for k in 0..260 {
            let s = 0.5f64.powi(k);
            for j in 0..6 {
                let q = s * (1.0 + 0.1 * j as f64);
                deep.push([[q, 0.0, 0.0], [q, q, 0.0], [q, 0.0, q]]);
            }
        }
        try_out("deep", &deep, 40000);
        // A ray that is none ends too.
        let b = tree(&cloud(300, 1.0, 0.1, 0.0));
        let mut st: Stack = [(0, 0.0); STACK];
        for bad in [f64::NAN, f64::INFINITY, 1e300] {
            for a in 0..6 {
                let mut x = [0.0, 0.0, 0.0, 0.0, 0.0, 1.0];
                x[a] = bad;
                let _ = b.traverse(&v([x[0], x[1], x[2]]), &v([x[3], x[4], x[5]]), rl(1e30), None, &mut V3::zero(), &mut st);
            }
        }
        for (name, n, rays, some) in met {
            println!("{name}: {n} triangles, {rays} rays, {some} met one");
        }
    }

    /// However deep the tree, the deferred nodes fit: a ray that meets every box needs the most.
    #[test]
    fn never_full() {
        let mut deep = Vec::new();
        for k in 0..1000 {
            // Boxes one inside the other around the way of the ray, so that none can be left out.
            let s = 0.5f64.powi(k);
            deep.push([[-s, -s, -s], [s, s, -s], [s, s, s]]);
            deep.push([[-s, -s, s], [s, -s, -s], [-s, s, s]]);
        }
        let b = tree(&deep);
        // The most that can wait: what each node leaves behind, all the way down.
        let mut most = 0;
        let mut todo = vec![(0usize, 1usize)];
        while let Some((i, waits)) = todo.pop() {
            let w = &b.wides[i];
            let n = w.kid.iter().filter(|k| **k != 1).count();
            let waits = waits - 1 + n;
            most = most.max(waits);
            for j in 0..n {
                if w.kid[j] & 31 == 0 {
                    todo.push(((w.kid[j] >> 5) as usize, waits));
                }
            }
        }
        println!("at most {most} of {STACK} wait");
        assert!(most <= STACK - 3 && 7 * (DEEP + 30) + 1 <= STACK - 3);
    }
}
