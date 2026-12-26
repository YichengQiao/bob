#!/usr/bin/env python3
"""Seeded random-scene fuzzer for Bob's booleans and modeling ops.

Each case is a pair of random CSG trees A and B (primitives, transforms,
union/cut/intersect chains, bevel, shell, mirror, array, radial). One script
per case exports A, B, U=A+B, I=A*B, D=A-B, plus copies of every part built
with all primitives translated by a random offset (suffix _t) and rotated 90
degrees about z (suffix _r). Checks:

  crash    Bob errors, crashes or times out
  wt       a Bob part is not watertight (or has non-manifold edges)
  sculta   genus/components differ from Sculta, or volume differs by >1%
           (only when Sculta is watertight and not boolean_approximate)
  iu       vol(U) + vol(I) != vol(A) + vol(B)
  id       vol(D) != vol(A) - vol(I)
  inv_t    a part changes (volume, genus, components, watertight) under translation
  inv_r    same, under a 90 degree rotation about z

Usage:
  fuzz.py run --seeds 0:2000 [--jobs 2] [--minimize] [--out bench/regress]
  fuzz.py check FILE.pipe...      re-run the '# check:' line of saved repros
  fuzz.py show SEED               print the script for one seed
Exit status is nonzero if any case fails (run) or any repro passes/fails (check, see --expect).
"""
import argparse, copy, json, math, os, random, re, shutil, struct, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
try:
    import resource  # POSIX only: caps a runaway engine's memory
except ImportError:
    resource = None

HERE = os.path.dirname(os.path.abspath(__file__))
BOB = os.environ.get("BOB", os.path.join(HERE, "..", "bazel-bin", "bob"))
SCULTA = os.environ.get("SCULTA", "/home/user/ext/sculta/target/release/sculta")
# Without Sculta the checks against it are skipped; the rest (watertightness,
# boolean identities, translation and rotation invariance, crashes) still run.
HAVE_SCULTA = bool(shutil.which(SCULTA) or os.path.isfile(SCULTA))
TIMEOUT = float(os.environ.get("FUZZ_TIMEOUT", "10"))
MEM_LIMIT = int(os.environ.get("FUZZ_MEM_MB", "800")) << 20


def _limit():
    # Runaway booleans can allocate gigabytes; cap each engine process.
    if sys.platform == "linux":  # macOS has no such limit
        resource.setrlimit(resource.RLIMIT_AS, (MEM_LIMIT, MEM_LIMIT))


# preexec_fn is POSIX-only; Windows rejects anything but None.
LIMIT = {"preexec_fn": _limit} if resource is not None else {}

VOL_TOL_SCULTA = 0.01   # relative, vs reference engine
VOL_TOL_IDENT = 1e-5    # relative to vol(A)+vol(B)
VOL_TOL_INV = 1e-5      # relative to the part's volume

# ---------------------------------------------------------------- trees
# prim: {"t":"prim","k":kind,"p":[positional],"kw":{...},"at":(x,y,z),"rot":(rx,ry,rz)|None,"deco":[...]}
#   deco: leaf-level ops applied before the global transform (mirror/array/radial
#   depend on absolute position, so they must happen in the primitive's frame).
# un:   {"t":"un","op":"bevel"|"shell","args":[...],"c":node}
# bool: {"t":"bool","op":"add"|"cut"|"intersect","l":node,"r":node}


def fmt(x):
    if isinstance(x, str):
        return x
    if isinstance(x, (tuple, list)):
        return "(" + ", ".join(fmt(v) for v in x) + ")"
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, int):
        return str(x)
    s = "%.10g" % x
    if s == "-0":
        s = "0"
    return s


class Gen:
    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.seed = seed
        r = self.rng
        self.scale = r.choice([1.0] * 8 + [1e-3, 1e3])
        self.grid = r.random() < 0.7  # snap to a coarse grid to provoke coincidences

    def num(self, lo, hi, step=0.25):
        r = self.rng
        if self.grid:
            n = int(round((hi - lo) / step))
            return lo + step * r.randint(0, max(n, 0))
        return round(r.uniform(lo, hi), 6)

    def pos(self, spread=0.75):
        return tuple(self.num(-spread, spread) for _ in range(3))

    def rot(self):
        r = self.rng
        x = r.random()
        if x < 0.55:
            return None
        if x < 0.85:
            return tuple(r.choice([0, 0, 90, 45, 30, 180]) for _ in range(3))
        return tuple(round(r.uniform(-180, 180), 3) for _ in range(3))

    def prim(self, kind=None):
        r = self.rng
        kind = kind or r.choice(["box"] * 5 + ["cyl"] * 3 + ["sphere", "cone", "torus"])
        p, kw = [], {}
        if kind == "box":
            p = [self.num(0.25, 1.5), self.num(0.25, 1.5), self.num(0.25, 1.5)]
        elif kind == "cyl":
            p = [self.num(0.25, 0.75), self.num(0.5, 2.0)]
            kw["segs"] = r.choice([3, 4, 5, 6, 8, 7, 12, 16, 24, 32, 48])
            kw["axis"] = r.choice(["x", "y", "z", "z"])
        elif kind == "sphere":
            p = [self.num(0.25, 0.75)]
            s = r.choice([4, 6, 8, 12, 16, 24])
            kw["segs"] = s
            kw["rings"] = r.choice([2, 3, max(2, s // 2)])
        elif kind == "cone":
            r0 = self.num(0.25, 0.75)
            p = [r0, r.choice([0, 0, r0 * 0.5, r0 * 1.5]), self.num(0.5, 1.5)]
            kw["segs"] = r.choice([3, 4, 6, 8, 12, 16, 32])
        elif kind == "torus":
            R = self.num(0.5, 1.0)
            p = [R, r.choice([0.1, 0.2, 0.25, R * 0.4])]
            kw["segs"] = r.choice([6, 8, 12, 16, 24])
            kw["rings"] = r.choice([4, 6, 8, 12])
        deco = []
        if r.random() < 0.08:
            deco.append(("mirror", [r.choice(["x", "y", "z"])]))
        if r.random() < 0.05:
            deco.append(("array", [r.choice([2, 3]), (self.num(0.25, 1.0), 0, 0)]))
        if r.random() < 0.05:
            deco.append(("radial", [r.choice([3, 4, 6]), "r=" + fmt(self.num(0.25, 1.0))]))
        return {"t": "prim", "k": kind, "p": p, "kw": kw, "at": self.pos(), "rot": self.rot(), "deco": deco}

    def unary(self, c):
        r = self.rng
        if r.random() < 0.5:
            sel = r.choice(["all", "vertical", "top_rim", "bottom_rim", "outer_rim"])
            w = r.choice([0.02, 0.05, 0.1])
            args = [sel, w] + ([r.choice([2, 3])] if r.random() < 0.3 else [])
            return {"t": "un", "op": "bevel", "args": args, "c": c}
        t = r.choice([0.02, 0.05, 0.1])
        return {"t": "un", "op": "shell", "args": [t] + (["open_top=false"] if r.random() < 0.5 else []), "c": c}

    def tree(self, depth):
        r = self.rng
        if depth <= 0 or r.random() < 0.2:
            n = self.prim()
        else:
            n = {"t": "bool", "op": r.choice(["add", "cut", "intersect", "add", "cut"]),
                 "l": self.tree(depth - 1), "r": self.prim() if r.random() < 0.6 else self.tree(depth - 2)}
        if r.random() < 0.12:
            n = self.unary(n)
        return n

    # ---- deliberate degeneracies --------------------------------------
    def box_at(self, s, at, rot=None):
        return {"t": "prim", "k": "box", "p": list(s), "kw": {}, "at": tuple(at), "rot": rot, "deco": []}

    def degenerate(self):
        r = self.rng
        mode = r.choice(["touch_face", "touch_edge", "touch_vertex", "identical", "inside", "inside_tangent",
                         "vertex_on_face", "sliver", "coaxial", "coplanar_overlap", "same_cyl_rot"])
        sa = [self.num(0.5, 1.5) for _ in range(3)]
        sb = [self.num(0.25, 1.5) for _ in range(3)]
        c = self.pos(0.5)
        A = self.box_at(sa, c)
        if mode in ("touch_face", "touch_edge", "touch_vertex"):
            k = {"touch_face": 1, "touch_edge": 2, "touch_vertex": 3}[mode]
            axes = r.sample([0, 1, 2], k)
            off = [self.num(-0.25, 0.25) if i not in axes else r.choice([-1, 1]) * (sa[i] + sb[i]) / 2 for i in range(3)]
            B = self.box_at(sb, [c[i] + off[i] for i in range(3)])
        elif mode == "identical":
            A = self.tree(r.randint(0, 2))
            B = copy.deepcopy(A)
        elif mode == "inside":
            sb = [x * r.choice([0.25, 0.5]) for x in sa]
            B = r.choice([self.box_at(sb, c), {"t": "prim", "k": "sphere", "p": [min(sb)], "kw": {"segs": 12, "rings": 6},
                                                  "at": c, "rot": None, "deco": []}])
        elif mode == "inside_tangent":
            # B inside A sharing (part of) one face plane
            i = r.randint(0, 2)
            sb = [x * 0.5 for x in sa]
            off = [0.0] * 3
            off[i] = r.choice([-1, 1]) * (sa[i] - sb[i]) / 2
            B = self.box_at(sb, [c[j] + off[j] for j in range(3)])
        elif mode == "vertex_on_face":
            # cone apex or a 45-degree box edge exactly on A's top face
            top = c[2] + sa[2] / 2
            if r.random() < 0.5:
                h = self.num(0.5, 1.0)
                B = {"t": "prim", "k": "cone", "p": [0.3, 0, h], "kw": {"segs": r.choice([4, 8, 16])},
                     "at": (c[0], c[1], top - h / 2 if r.random() < 0.5 else top), "rot": (180, 0, 0) if r.random() < 0.5 else None, "deco": []}
                if B["rot"] is None:
                    # apex up, base on top face
                    B["at"] = (c[0], c[1], top + h / 2)
            else:
                s = self.num(0.25, 0.75)
                B = self.box_at([s, s, s], (c[0], c[1], top + s * math.sqrt(2) / 2), rot=(45, 0, 0))
        elif mode == "sliver":
            eps = r.choice([1e-3, 1e-4, 1e-5, 1e-6])
            i = r.randint(0, 2)
            off = [self.num(-0.25, 0.25) for _ in range(3)]
            off[i] = r.choice([-1, 1]) * ((sa[i] + sb[i]) / 2 - eps)
            B = self.box_at(sb, [c[j] + off[j] for j in range(3)])
        elif mode == "coaxial":
            rr = self.num(0.25, 0.75)
            ax = r.choice(["x", "y", "z"])
            A = {"t": "prim", "k": "cyl", "p": [rr, 1.0], "kw": {"segs": r.choice([6, 8, 16, 32]), "axis": ax}, "at": c, "rot": None, "deco": []}
            B = copy.deepcopy(A)
            B["p"] = [r.choice([rr, rr * 0.5, rr * 1.5]), r.choice([1.0, 0.5, 2.0])]
            B["kw"]["segs"] = r.choice([A["kw"]["segs"], 7, 12])
            sh = r.choice([0, 0.25, 0.5, 1.0])
            idx = "xyz".index(ax)
            B["at"] = tuple(c[j] + (sh if j == idx else 0) for j in range(3))
        elif mode == "coplanar_overlap":
            # B overlaps A, sharing one face plane (both tops at the same z)
            B = self.box_at(sb, (c[0] + self.num(-0.5, 0.5), c[1] + self.num(-0.5, 0.5), c[2] + (sa[2] - sb[2]) / 2))
        else:  # same_cyl_rot: same cylinder rotated by half a segment
            segs = r.choice([4, 6, 8, 12])
            A = {"t": "prim", "k": "cyl", "p": [0.5, 1.0], "kw": {"segs": segs}, "at": c, "rot": None, "deco": []}
            B = copy.deepcopy(A)
            B["rot"] = (0, 0, 180.0 / segs)
        # optionally embed the degenerate pair in further ops
        if r.random() < 0.3:
            A = {"t": "bool", "op": r.choice(["add", "cut"]), "l": A, "r": self.prim()}
        if r.random() < 0.15:
            B = self.unary(B)
        return mode, A, B

    def case(self):
        r = self.rng
        if r.random() < 0.35:
            mode, A, B = self.degenerate()
        else:
            mode = "random"
            A = self.tree(r.randint(0, 3))
            B = self.tree(r.randint(0, 2))
        off = tuple(round(r.uniform(-3, 3), 4) for _ in range(3))
        c = {"seed": self.seed, "mode": mode, "scale": self.scale, "A": A, "B": B, "off": off}
        return c


# ---------------------------------------------------------------- render
def scaled(v, s):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v * s
    if isinstance(v, (tuple, list)):
        return type(v)(scaled(x, s) for x in v)
    return v


def render_prim(n, s):
    args = [fmt(scaled(x, s)) for x in n["p"]]
    for k, v in n["kw"].items():
        args.append(f"{k}={fmt(v)}")
    if n["rot"]:
        args.append(f"rot={fmt(n['rot'])}")
    args.append(f"at={fmt(scaled(n['at'], s))}")
    txt = f"{n['k']}({', '.join(args)})"
    for op, a in n.get("deco", []):
        parts = []
        for x in a:
            if isinstance(x, str) and x.startswith("r="):
                parts.append("r=" + fmt(float(x[2:]) * s))
            elif isinstance(x, tuple):
                parts.append(fmt(scaled(x, s)))
            else:
                parts.append(fmt(x))
        txt += f" | {op}({', '.join(parts)})"
    return txt


class Emitter:
    def __init__(self, scale, xf, suffix):
        self.s, self.xf, self.suf = scale, xf, suffix
        self.lines, self.n = [], 0

    def tmp(self):
        self.n += 1
        return f"_{self.suf or 'o'}{self.n}"

    def emit(self, n):
        t = n["t"]
        if t == "prim":
            txt = render_prim(n, self.s)
            if self.xf == "t":
                txt += f" | move{fmt(scaled(self.off, self.s))}"
            elif self.xf == "r":
                txt += " | rot(0, 0, 90)"
            name = self.tmp()
            self.lines.append(f"{name} = {txt}")
            return name
        if t == "un":
            c = self.emit(n["c"])
            args = []
            for x in n["args"]:
                if isinstance(x, str):
                    args.append(x)
                elif n["op"] in ("bevel", "shell") and isinstance(x, float):
                    args.append(fmt(x * self.s))
                else:
                    args.append(fmt(x))
            name = self.tmp()
            self.lines.append(f"{name} = {c} | {n['op']}({', '.join(args)})")
            return name
        l = self.emit(n["l"])
        r = self.emit(n["r"])
        name = self.tmp()
        self.lines.append(f"{name} = {l} | {n['op']}({r})")
        return name


def render(case, parts=("A", "B", "U", "I", "D"), xfs=("", "t", "r")):
    """parts: which base parts to export; xfs: '' plus optional 't'/'r' variants."""
    out = [f"# fuzz seed={case['seed']} mode={case['mode']} scale={fmt(case['scale'])}"]
    for xf in xfs:
        e = Emitter(case["scale"], xf, xf)
        e.off = case["off"]
        need_a = any(p in parts for p in ("A", "U", "I", "D"))
        a = e.emit(case["A"]) if need_a else None
        need_b = any(p in parts for p in ("B", "U", "I", "D"))
        b = e.emit(case["B"]) if need_b else None
        sfx = ("_" + xf) if xf else ""
        out += e.lines
        if "A" in parts:
            out.append(f"A{sfx} = {a}")
        if "B" in parts:
            out.append(f"B{sfx} = {b}")
        if "U" in parts:
            out.append(f"U{sfx} = {a} | add({b})")
        if "I" in parts:
            out.append(f"I{sfx} = {a} | intersect({b})")
        if "D" in parts:
            out.append(f"D{sfx} = {a} | cut({b})")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- run + check
def run_engine(binary, path):
    try:
        # Bob's --full keeps every number exact, for the invariance checks.
        p = subprocess.run([binary, "eval", "--full" if binary == BOB else "--json", path], capture_output=True,
                           text=True, timeout=TIMEOUT, **LIMIT)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout", "crash": True}
    except OSError as e:
        sys.exit("%s: %s" % (os.path.basename(binary), e))
    try:
        d = json.loads(p.stdout)
    except Exception:
        return {"ok": False, "error": f"exit {p.returncode}: {p.stderr[-300:]}", "crash": True}
    if not d.get("ok"):
        d.setdefault("crash", False)
    return d


def retry_statements(lines):
    """Only retry simple assignments and defs with complete, leading-pipe lines."""
    by_line, calls = {}, {}
    # Sculta's reserved constants could reappear when dropping a helper's callers.
    names = {"true", "True", "false", "False", "pi", "PI"}
    group = None
    for i, line in enumerate(lines):
        # Mask strings before looking for comments or statement separators.
        code = re.sub(r"""'[^']*'|"[^"]*"|#.*""", lambda m: "" if m[0].startswith("#") else "0", line).strip()
        if not code:
            continue
        if re.search(r"""[;'"]|[|+*/=-]$|^\+""", code):
            return {}, {}
        if any(code.count(a) != code.count(b) for a, b in ("()", "[]", "{}")):
            return {}, {}
        if not code.startswith("|"):
            group = None
            head = re.match(r"def\s+(\w+)\s*\(|(\w+)\s*=(?!=)", code)
            if head:
                name = head[1] or head[2]
                if name in names:  # Removing a reassignment could expose the previous value.
                    return {}, {}
                names.add(name)
                group = ("def " + name if head[1] else name, [])
        for pipe, call in re.findall(r"\|\s*(\w+)|\b(\w+)\s*\(", code):
            calls.setdefault("def " + (pipe or call), []).append(group)
        if group:
            group[1].append(i)
            by_line[i] = group
    return by_line, calls


def run_script(src, sculta=True, bob=True):
    with tempfile.NamedTemporaryFile("w", suffix=".pipe", delete=False) as f:
        f.write(src)
        path = f.name
    try:
        b = run_engine(BOB, path) if bob else None
        s = run_engine(SCULTA, path) if sculta and HAVE_SCULTA else None
        # Sculta can abort on a single part. Never leave its pipes on another part.
        lines = src.split("\n")
        statements = None
        dropped = {}
        for _ in range(8):
            if not s or s.get("ok") or s.get("crash"):
                break
            m = re.match(r"line (\d+):", str(s.get("error", "")))
            if not m:
                break
            ln = int(m.group(1)) - 1
            if statements is None:
                statements, calls = retry_statements(lines)
            err = str(s.get("error", ""))
            if ln not in statements or lines[ln].startswith("#") or "cannot assign to built-in" in err:
                s["incomplete"] = f"unsafe retry at line {ln + 1}"
                break
            name, indices = statements[ln]
            # A call could silently resolve to a Sculta built-in after removing a def.
            users = [g for g in calls.get(name, ()) if g is not statements[ln]]
            if any(not g or g[0].startswith("def ") for g in users):
                s["incomplete"] = f"ambiguous uses of {name}"
                break
            um = re.search(r"unknown identifier '([^']+)'", err)
            if um:
                # Preserve inherited exclusions on assignments, but do not create
                # new ones when attributing an error on a pipe to its owner.
                inherited = ln == indices[0] and dropped.get(um.group(1)) == "invalid"
                dropped[name] = "invalid" if inherited else "dep"
            elif "empty result" in err:
                # Only a named result is a reference for the whole part, not an empty operand.
                final = err.startswith(f"line {ln + 1}: invariant violation on '{name}': empty result")
                dropped[name] = "empty" if final and ln == indices[0] else "unsupported"
            elif "shell thickness exceeds part dimensions" in err:
                # Sculta also says this for shell on an empty intersection.
                # Keep checking Bob's geometry and the parts that depend on it.
                dropped[name] = "unsupported"
            elif "matched 0 edges" in err or "found no flat top" in err:
                dropped[name] = "skip"  # Sculta refuses a no-op; Bob treats it as identity
            elif (ln != indices[0] or name.startswith("def ") or "unsupported" in err or
                  "unknown function" in err or "unknown keyword argument" in err):
                dropped[name] = "unsupported"
            else:
                dropped[name] = "invalid"
                if os.environ.get("FUZZ_DEBUG"):
                    print("sculta rejected:", err[:160], file=sys.stderr)
            for key, rows in [statements[ln], *users]:
                if key != name and key in dropped:
                    continue
                dropped.setdefault(key, "dep")
                for i in rows:
                    lines[i] = "# dropped: " + lines[i]
            with open(path, "w") as f:
                f.write("\n".join(lines))
            s = run_engine(SCULTA, path)
        else:
            if not s.get("ok"):
                s["incomplete"] = "retry limit: " + str(s.get("error", ""))
        if s is not None and dropped:
            s["dropped"] = dropped
    finally:
        os.unlink(path)
    return b, s


def check(b, s, only=None, loose=(), compared=None):
    """Returns a list of (kind, part, detail). `only` restricts to one (kind, part).
    `loose`: base part names whose Sculta volume comparison is skipped (their
    tree contains shell, whose offset construction legitimately differs)."""
    fails = []

    def want(kind, part):
        return only is None or (only[0] == kind and (only[1] is None or only[1] == part))

    if not b.get("ok"):
        # Bob failing where Sculta succeeds (or Bob crashing outright) is a bug.
        # With no Sculta to compare against, any Bob failure counts.
        if b.get("crash") or (s is None and not HAVE_SCULTA) or (s and s.get("ok")):
            if want("crash", "*"):
                fails.append(("crash", "*", str(b.get("error"))[:200]))
        return fails
    # Parts Sculta rejects as ill-formed (e.g. a self-intersecting shell) are
    # garbage-in: only crashes count for them.
    dropped = (s or {}).get("dropped", {})
    invalid = {k.split("_")[0] for k, v in dropped.items() if v == "invalid" and not k.startswith("_")}
    bp = {k: v for k, v in b["parts"].items() if k.split("_")[0] not in invalid}
    sok = s is not None and s.get("ok") and not s.get("boolean_approximate")
    sp = s.get("parts", {}) if sok else {}
    for name, p in bp.items():
        if want("sculta", name) and dropped.get(name) == "empty" and sok:
            if compared is not None:
                compared.add(name)
            ref = max([abs(v["volume"]) for v in bp.values()] + [1e-300])
            if p["volume"] > 1e-3 * ref:
                fails.append(("sculta", name, f"bob v={p['volume']:.6g} c={p['components']} | sculta: empty result"))
        if want("wt", name) and (not p["watertight"] or p.get("non_manifold_edges", 0) or p.get("boundary_edges", 0)):
            fails.append(("wt", name, f"watertight={p['watertight']} nm={p.get('non_manifold_edges')} b={p.get('boundary_edges')}"))
        q = sp.get(name)
        if want("sculta", name) and q and q.get("watertight") and q.get("consistent_winding", True):
            if compared is not None:
                compared.add(name)
            dv = abs(p["volume"] - q["volume"]) / max(abs(q["volume"]), 1e-300)
            if q["volume"] == 0 and p["volume"] == 0:
                dv = 0
            if name.split("_")[0] in loose:
                dv = 0
            # A boolean of A and B is held to Sculta no closer, in volume, than A and B
            # themselves agree with it: where the operands differ (a bevel of a non-convex
            # solid is built differently, e.g. fuzz seed 191), the result differs by about
            # as much, which can be well over 1% of a small result. (On seed 191 Sculta's
            # bevel of a mirror-symmetric part is not even symmetric: its halves differ by
            # 4.4e-4, more than the 2.5e-4 between Bob's and Sculta's intersect.) Genus and
            # components are still compared exactly.
            sfx = name[1:]
            if name[0] in "UID" and sfx in ("", "_t", "_r"):
                slack = sum(abs(bp[k + sfx]["volume"] - sp[k + sfx]["volume"]) for k in "AB" if k + sfx in bp and k + sfx in sp)
                if abs(p["volume"] - q["volume"]) <= slack:
                    dv = 0
            if p["genus"] != q["genus"] or p["components"] != q["components"] or dv > VOL_TOL_SCULTA:
                fails.append(("sculta", name, f"bob g={p['genus']} c={p['components']} v={p['volume']:.6g} | "
                                              f"sculta g={q['genus']} c={q['components']} v={q['volume']:.6g}"))
    for sfx in ("", "_t", "_r"):
        g = lambda k: bp.get(k + sfx, {}).get("volume")
        vA, vB, vU, vI, vD = g("A"), g("B"), g("U"), g("I"), g("D")
        if vA is None or vB is None:
            continue
        scale = abs(vA) + abs(vB) + 1e-300
        if vU is not None and vI is not None and want("iu", "U" + sfx):
            if abs(vU + vI - vA - vB) > VOL_TOL_IDENT * scale:
                fails.append(("iu", "U" + sfx, f"U+I={vU + vI:.8g} A+B={vA + vB:.8g}"))
        if vD is not None and vI is not None and want("id", "D" + sfx):
            if abs(vD - (vA - vI)) > VOL_TOL_IDENT * scale:
                fails.append(("id", "D" + sfx, f"D={vD:.8g} A-I={vA - vI:.8g}"))
    for name, p in bp.items():
        if "_" in name:
            continue
        for sfx, kind in (("_t", "inv_t"), ("_r", "inv_r")):
            q = bp.get(name + sfx)
            if q is None or not want(kind, name):
                continue
            dv = abs(p["volume"] - q["volume"]) / max(abs(p["volume"]), abs(q["volume"]), 1e-300)
            if (p["genus"], p["components"], p["watertight"]) != (q["genus"], q["components"], q["watertight"]) or dv > VOL_TOL_INV:
                fails.append((kind, name, f"g {p['genus']}/{q['genus']} c {p['components']}/{q['components']} "
                                          f"wt {p['watertight']}/{q['watertight']} v {p['volume']:.8g}/{q['volume']:.8g}"))
    return fails


def has_op(n, op):
    return any(m["t"] == "un" and m["op"] == op for _, m in nodes(n))


def loose_parts(case):
    a, b = has_op(case["A"], "shell"), has_op(case["B"], "shell")
    out = set()
    if a:
        out.add("A")
    if b:
        out.add("B")
    if a or b:
        out |= {"U", "I", "D"}
    return out


def evaluate(case, only=None):
    b, s = run_script(render(case), sculta=case["scale"] == 1.0)
    if case["scale"] != 1.0 and HAVE_SCULTA:
        # Bob is checked at the case's scale, Sculta at 1 with its volumes scaled to match:
        # Sculta's bevel has absolute tolerances, so at scale 1e-3 it changes shape (a
        # bevel(top_rim, 1e-4) on a 5-sided cylinder takes 11% of it, against 1.4% at
        # scale 1; fuzz seed 141), while the right answer simply scales.
        _, s = run_script(render(dict(case, scale=1.0)), bob=False)
        for q in (s.get("parts") or {}).values():
            q["volume"] *= case["scale"] ** 3
    return check(b, s, only, loose_parts(case))


# ---------------------------------------------------------------- minimize
def nodes(n, path=()):
    yield path, n
    if n["t"] == "un":
        yield from nodes(n["c"], path + ("c",))
    elif n["t"] == "bool":
        yield from nodes(n["l"], path + ("l",))
        yield from nodes(n["r"], path + ("r",))


def get(case, path):
    n = case
    for k in path:
        n = n[k]
    return n


def put(case, path, v):
    c = copy.deepcopy(case)
    if len(path) == 1:
        c[path[0]] = v
        return c
    get(c, path[:-1])[path[-1]] = v
    return c


def candidates(case):
    """Smaller/simpler variants of a case, roughly biggest reductions first."""
    out = []
    for root in ("A", "B"):
        for path, n in nodes(case[root]):
            full = (root,) + path
            if n["t"] == "bool":
                out.append(put(case, full, n["l"]))
                out.append(put(case, full, n["r"]))
            elif n["t"] == "un":
                out.append(put(case, full, n["c"]))
    # A/B swaps of whole subtrees, B := A-like simplifications
    for root in ("A", "B"):
        for path, n in nodes(case[root]):
            if n["t"] != "prim":
                continue
            full = (root,) + path
            if n["deco"]:
                m = copy.deepcopy(n); m["deco"] = []
                out.append(put(case, full, m))
                for i, (op, a) in enumerate(n["deco"]):
                    if op in ("array", "radial") and isinstance(a[0], int) and a[0] > 2:
                        m = copy.deepcopy(n); m["deco"][i] = (op, [2] + list(a[1:]))
                        out.append(put(case, full, m))
            if n["rot"]:
                m = copy.deepcopy(n); m["rot"] = None
                out.append(put(case, full, m))
            if n["k"] != "box":
                m = copy.deepcopy(n); m["k"] = "box"; m["kw"] = {}
                sz = max(n["p"][:2]) * 2 if n["k"] != "box" else 1
                m["p"] = [sz, sz, n["p"][1] if n["k"] == "cyl" else sz]
                out.append(put(case, full, m))
            for key in ("segs", "rings"):
                v = n["kw"].get(key)
                if isinstance(v, int):
                    for nv in (3, 4, 6, 8, v // 2):
                        if nv < v and nv >= (2 if key == "rings" else 3):
                            m = copy.deepcopy(n); m["kw"][key] = nv
                            out.append(put(case, full, m))
            # round coordinates/params
            for digits in (0, 1, 2):
                m = copy.deepcopy(n)
                m["at"] = tuple(round(x * 4, digits) / 4 for x in n["at"])
                m["p"] = [round(x * 4, digits) / 4 if x else x for x in n["p"]]
                if all(x > 0 for x in m["p"][:1]) and m != n:
                    out.append(put(case, full, m))
                    break
            if any(n["at"]):
                m = copy.deepcopy(n); m["at"] = (0, 0, 0)
                out.append(put(case, full, m))
    for root in ("A", "B"):
        for path, n in nodes(case[root]):
            if n["t"] == "un" and n["op"] == "bevel" and len(n["args"]) > 2:
                m = copy.deepcopy(n); m["args"] = n["args"][:2]
                out.append(put(case, (root,) + path, m))
    if case["scale"] != 1.0:
        c = copy.deepcopy(case); c["scale"] = 1.0
        out.insert(0, c)
    if any(case["off"]):
        c = copy.deepcopy(case); c["off"] = tuple(round(x) for x in case["off"])
        if c["off"] != case["off"]:
            out.append(c)
    return out


def size(case):
    return sum(1 for _ in nodes(case["A"])) + sum(1 for _ in nodes(case["B"]))


def minimize(case, fail, budget=300):
    kind, part = fail[0], fail[1]
    base_part = part.split("_")[0]

    def still(c):
        return any(f[0] == kind and f[1].split("_")[0] == base_part for f in evaluate(c, only=(kind, None)))

    cur = case
    steps = 0
    improved = True
    while improved and steps < budget:
        improved = False
        for c in candidates(cur):
            steps += 1
            if steps >= budget:
                break
            if still(c):
                cur = c
                improved = True
                break
    return cur


# ---------------------------------------------------------------- repro files
PART_DEPS = {"A": ("A",), "B": ("B",), "U": ("A", "B", "U"), "I": ("A", "B", "I"), "D": ("A", "B", "D")}
EXPECT = {
    "crash": "Bob evaluates the script without error (Sculta does)",
    "wt": "part {p} is watertight with no boundary or non-manifold edges",
    "sculta": "part {p} matches Sculta: same genus and components, volume within 1%",
    "iu": "vol(U) + vol(I) == vol(A) + vol(B)",
    "id": "vol(D) == vol(A) - vol(I)",
    "inv_t": "part {p} is unchanged (volume, genus, components, watertight) when every primitive is translated (suffix _t)",
    "inv_r": "part {p} is unchanged when every primitive is rotated 90 degrees about z (suffix _r)",
}


def repro_text(case, fail):
    kind, part = fail[0], fail[1]
    p = part.split("_")[0]
    if kind == "iu":
        parts, xfs = ("A", "B", "U", "I"), ("",) if "_" not in part else ("", part.split("_")[1])
    elif kind == "id":
        parts, xfs = ("A", "B", "I", "D"), ("",) if "_" not in part else ("", part.split("_")[1])
    elif kind in ("inv_t", "inv_r"):
        parts, xfs = PART_DEPS[p], ("", kind[-1])
    elif kind == "crash":
        parts, xfs = ("A", "B", "U", "I", "D"), ("", "t", "r")
        for ps, xs in ((("A",), ("",)), (("B",), ("",)), (("U",), ("",)), (("I",), ("",)), (("D",), ("",)),
                       (("U",), ("", "t")), (("U",), ("", "r")), (("I",), ("", "t", "r")), (("D",), ("", "t", "r"))):
            b, s_ = run_script(render(case, ps, xs))
            if check(b, s_, only=("crash", None)):
                parts, xfs = ps, xs
                break
    else:
        parts = PART_DEPS.get(p, ("A", "B", "U", "I", "D"))
        xfs = ("",) if "_" not in part else ("", part.split("_")[1])
    if kind in ("iu", "id") and "_" in part:
        pass
    src = render(case, parts, xfs)
    head = f"# expect: {EXPECT[kind].format(p=part)}\n# observed: {fail[2]}\n# check: {kind} {part}\n"
    lp = loose_parts(case)
    if lp and kind == "sculta":
        head += "# loose: " + " ".join(sorted(lp)) + "\n"
    return head + src


def check_cli(src, how, ok=False):
    """'# check: error eval|render|inspect': bad input must end in a clean error (exit 1 with a
    message), never a crash, hang or success. For inspect the file body is an OBJ.
    '# check: renders *': the script must evaluate and render (exit 0)."""
    with tempfile.NamedTemporaryFile("w", suffix=".obj" if how == "inspect" else ".pipe", delete=False) as f:
        f.write(src)
        path = f.name
    cmd = [BOB, "inspect", path] if how == "inspect" else [BOB, "eval", "--json", path]
    if how == "render":
        cmd[2:2] = ["--render", path + ".png"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT, **LIMIT)
        out = (p.returncode, (p.stderr + p.stdout).strip()[-200:])
    except subprocess.TimeoutExpired:
        out = ("timeout", "")
    finally:
        for f in (path, path + ".png"):
            if os.path.exists(f):
                os.unlink(f)
    if out[0] == (0 if ok else 1) and (ok or out[1]):
        return []
    return [("renders" if ok else "error", how, f"exit {out[0]}: {out[1]}")]


def check_warns(src, want):
    """'# check: warns N': eval must succeed and report exactly N near-miss warnings."""
    with tempfile.NamedTemporaryFile("w", suffix=".pipe", delete=False) as f:
        f.write(src)
        path = f.name
    try:
        p = subprocess.run([BOB, "eval", "--json", path], capture_output=True, text=True, timeout=TIMEOUT,
                           **LIMIT)
        try:
            warns = json.loads(p.stdout).get("warnings", [])
        except ValueError:
            warns = []
        out = (p.returncode, [w for w in warns if "almost touch" in w])
    except subprocess.TimeoutExpired:
        out = ("timeout", [])
    finally:
        os.unlink(path)
    if out[0] == 0 and len(out[1]) == want:
        return []
    return [("warns", str(want), f"exit {out[0]}: {out[1]}")]


def check_glb_tree(src, want):
    """'# check: glb a/b/part[@x,y,z]': the --scene GLB passes check_glb.py, the node named part
    hangs under nodes a > b, and its mesh's centre, through the node translations, is at x,y,z
    (Bob's Z-up metres)."""
    sys.path.insert(0, HERE)
    import check_glb
    path, _, at = want.partition("@")
    with tempfile.TemporaryDirectory() as d:
        sf, gf = os.path.join(d, "s.pipe"), os.path.join(d, "s.glb")
        open(sf, "w").write(src)
        try:
            p = subprocess.run([BOB, "eval", "--scene", "--out", gf, sf], capture_output=True, text=True,
                               timeout=TIMEOUT, **LIMIT)
        except subprocess.TimeoutExpired:
            return [("glb", want, "timeout")]
        if p.returncode != 0 or not os.path.exists(gf):
            return [("glb", want, f"exit {p.returncode}: {(p.stderr + p.stdout)[-200:]}")]
        errs, _ = check_glb.check(gf)
        if errs:
            return [("glb", want, "; ".join(errs[:3]))]
        data = open(gf, "rb").read()
        g = json.loads(data[20 : 20 + struct.unpack("<I", data[12:16])[0]])
    nodes, up = g["nodes"], {}
    for i, n in enumerate(nodes):
        for k in n.get("children", []):
            up[k] = i
    names = path.split("/")
    for i, n in enumerate(nodes):
        if n.get("name") != names[-1] or "mesh" not in n:
            continue
        # The node's own matrix (inst copies) first, then each translation up the chain.
        chain, j, off, m = [], i, [0.0, 0.0, 0.0], nodes[i].get("matrix")
        while True:
            off = [a + b for a, b in zip(off, nodes[j].get("translation", [0, 0, 0]))]
            if j not in up:
                break
            j = up[j]
            chain.insert(0, nodes[j].get("name"))
        if chain != names[:-1]:
            return [("glb", want, f"{names[-1]} is under {'/'.join(map(str, chain)) or 'the scene'}")]
        if at:
            a = g["accessors"][g["meshes"][nodes[i]["mesh"]]["primitives"][0]["attributes"]["POSITION"]]
            c = [(lo + hi) / 2 for lo, hi in zip(a["min"], a["max"])]
            if m:
                c = [sum(m[4 * k + r] * c[k] for k in range(3)) + m[12 + r] for r in range(3)]
            c = [o + v for o, v in zip(off, c)]
            x, y, z = map(float, at.split(","))
            if max(abs(c[0] - x), abs(c[1] - z), abs(c[2] + y)) > 1e-4:
                return [("glb", want, f"centre at {c[0]:.4g},{-c[2]:.4g},{c[1]:.4g} (Z up)")]
        return []
    return [("glb", want, f"no mesh node named {names[-1]}")]


def check_y4m(src, size):
    """'# check: y4m BYTES': the script renders (frames from the script) to a .y4m of exactly BYTES."""
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "a.pipe")
        open(path, "w").write(src)
        try:
            p = subprocess.run([BOB, "render", "-q", "--out", path + ".y4m", path], capture_output=True, text=True, timeout=TIMEOUT, **LIMIT)
        except subprocess.TimeoutExpired:
            return [("y4m", str(size), "timeout")]
        got = os.path.getsize(path + ".y4m") if os.path.exists(path + ".y4m") else -1
    if p.returncode == 0 and got == size:
        return []
    return [("y4m", str(size), f"exit {p.returncode}, {got} bytes: {(p.stderr + p.stdout).strip()[-200:]}")]


def check_luma(src, spec):
    """'# check: luma LO..HI': every pixel's Y luma in a rendered single-frame .y4m lies in LO..HI."""
    lo, hi = (int(x) for x in spec.split(".."))
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "a.pipe")
        open(path, "w").write(src)
        try:
            p = subprocess.run([BOB, "render", "-q", "--out", path + ".y4m", path], capture_output=True, text=True, timeout=TIMEOUT, **LIMIT)
        except subprocess.TimeoutExpired:
            return [("luma", spec, "timeout")]
        raw = open(path + ".y4m", "rb").read() if os.path.exists(path + ".y4m") else b""
    m = re.match(rb"YUV4MPEG2 W(\d+) H(\d+) [^\n]*\nFRAME\n", raw)
    if p.returncode != 0 or not m:
        return [("luma", spec, f"exit {p.returncode}: {(p.stderr + p.stdout).strip()[-200:]}")]
    n = int(m.group(1)) * int(m.group(2))
    ys = list(raw[m.end():m.end() + n])
    if len(ys) == n and lo <= min(ys) and max(ys) <= hi:
        return []
    return [("luma", spec, f"got Y in {min(ys) if ys else -1}..{max(ys) if ys else -1}, expected {lo}..{hi}")]


def check_normals(src):
    """'# check: normals *': every part is revolved about z; its exported vertex normals must lie in
    the plane through the axis (no twist around it), and corners sharing a vertex must agree unless
    a crease (30 degrees or more) separates them."""
    with tempfile.NamedTemporaryFile("w", suffix=".pipe", delete=False) as f:
        f.write(src)
        path = f.name
    try:
        p = subprocess.run([BOB, "eval", "--out", path + ".glb", path], capture_output=True, timeout=TIMEOUT,
                           **LIMIT)
        if p.returncode != 0:
            return [("normals", "*", f"exit {p.returncode}")]
        d = open(path + ".glb", "rb").read()
    finally:
        for f in (path, path + ".glb"):
            if os.path.exists(f):
                os.unlink(f)
    jl = struct.unpack_from("<I", d, 12)[0]
    j = json.loads(d[20:20 + jl])
    b = d[28 + jl:]

    def vec3(i):
        a = j["accessors"][i]
        v = j["bufferViews"][a["bufferView"]]
        o = v.get("byteOffset", 0) + a.get("byteOffset", 0)
        return [struct.unpack_from("<3f", b, o + 12 * k) for k in range(a["count"])]
    worst = 0.0
    for m in j["meshes"]:
        for pr in m["primitives"]:
            seen = {}
            for (x, y, z), n in zip(vec3(pr["attributes"]["POSITION"]), vec3(pr["attributes"]["NORMAL"])):
                r = math.hypot(x, z)  # glTF is y-up: the revolve axis is y
                if r > 1e-6:
                    worst = max(worst, abs(n[2] * x - n[0] * z) / r)
                for q in seen.setdefault((round(x, 5), round(y, 5), round(z, 5)), []):
                    c = sum(u * w for u, w in zip(n, q))
                    if 1e-6 < 1 - c < 1 - math.cos(math.radians(30)):
                        worst = max(worst, 1 - c)
                seen[(round(x, 5), round(y, 5), round(z, 5))].append(n)
    return [] if worst < 3e-3 else [("normals", "*", f"normal off by {worst:.4f}")]


def check_file(path, coverage=None):
    with open(path) as f:
        src = f.read()
    m = re.search(r"^# check: (\S+) (\S+)", src, re.M)
    if not m:
        return None
    kind, part = m.group(1), m.group(2)
    if kind == "error":
        return check_cli(src, part)
    if kind == "renders":
        return check_cli(src, "render", ok=True)
    if kind == "y4m":
        return check_y4m(src, int(part))
    if kind == "luma":
        return check_luma(src, part)
    if kind == "normals":
        return check_normals(src)
    if kind == "warns":
        return check_warns(src, int(part))
    if kind == "glb":
        return check_glb_tree(src, part)
    lm = re.search(r"^# loose: (.*)$", src, re.M)
    loose = set(lm.group(1).split()) if lm else set()
    b, s = run_script(src)
    only = None if kind == "all" else (kind, part if kind != "crash" else None)
    # A crash repro also relies on Sculta if Bob returned an ordinary error.
    needs_ref = kind in ("all", "sculta") or (kind == "crash" and not b.get("ok") and not b.get("crash"))
    if coverage is None or s is None or not needs_ref:
        return check(b, s, only, loose)

    # Count checks that ran, not merely names in the response. Keep coverage
    # separate from failures: the minimizer only understands actual failures.
    compared = set()
    fails = check(b, s, only, loose, compared)
    requested = set(b.get("parts", {})) if kind == "all" else {part}
    missing = requested - compared
    dropped = s.get("dropped", {})
    if not s.get("ok") or not b.get("ok"):
        tag = "INCOMPLETE"
        why = s.get("incomplete") or s.get("error") or b.get("error") or "evaluation failed"
    elif missing or not requested:
        tag = "PARTIAL" if compared else "SKIP"
        reason = "approximate" if s.get("boolean_approximate") else "no usable reference"
        labels = {"dep": "dependency", "skip": "no-op", "invalid": "rejected"}
        reasons = {n: labels.get(r, r) for n, r in dropped.items()}
        why = ", ".join(f"{n} ({reasons.get(n, reason)})" for n in sorted(missing)) or "no parts"
    else:
        return fails
    print(f"{os.path.basename(path)}: Sculta compared {len(compared)}/{len(requested)}; {why}", file=sys.stderr)
    coverage.update(tag=tag, required=kind == "sculta" or tag == "INCOMPLETE")
    return fails


# ---------------------------------------------------------------- handmade cases
def P(kind, *p, at=(0, 0, 0), rot=None, deco=(), **kw):
    return {"t": "prim", "k": kind, "p": list(p), "kw": kw, "at": tuple(at), "rot": rot, "deco": list(deco)}


def BO(op, l, r):
    return {"t": "bool", "op": op, "l": l, "r": r}


def UN(op, c, *args):
    return {"t": "un", "op": op, "args": list(args), "c": c}


# Deterministic degenerate scenes; every one must pass all checks.
HANDMADE = [
    ("identical_boxes", P("box", 1, 1, 1), P("box", 1, 1, 1), 1.0),
    ("identical_cyl_chain", BO("cut", P("cyl", 0.5, 1, segs=16), P("box", 0.5, 0.5, 2, at=(0.25, 0, 0))),
     BO("cut", P("cyl", 0.5, 1, segs=16), P("box", 0.5, 0.5, 2, at=(0.25, 0, 0))), 1.0),
    ("touch_face", P("box", 1, 1, 1), P("box", 1, 0.5, 0.5, at=(1, 0.25, 0)), 1.0),
    ("touch_edge", P("box", 1, 1, 1), P("box", 1, 1, 1, at=(1, 1, 0)), 1.0),
    ("touch_vertex", P("box", 1, 1, 1), P("box", 1, 1, 1, at=(1, 1, 1)), 1.0),
    ("inside", P("box", 2, 2, 2), P("box", 1, 1, 1, at=(0.25, 0, 0)), 1.0),
    ("inside_tangent", P("box", 2, 2, 2), P("box", 1, 1, 1, at=(0.5, 0, 0)), 1.0),
    ("coplanar_tops", P("box", 2, 1, 1), P("box", 1, 2, 1, at=(0.5, 0.5, 0)), 1.0),
    ("sliver_1e-6", P("box", 1, 1, 1), P("box", 1, 1, 1, at=(1 - 1e-6, 0.25, 0.25)), 1.0),
    ("cone_apex_on_face", P("box", 1, 1, 1), P("cone", 0.3, 0, 1, segs=8, at=(0, 0, 1)), 1.0),
    ("coaxial_cyl_segs", P("cyl", 0.5, 1, segs=16), P("cyl", 0.5, 2, segs=7), 1.0),
    ("cyl_half_seg_rot", P("cyl", 0.5, 1, segs=8), P("cyl", 0.5, 1, segs=8, rot=(0, 0, 22.5)), 1.0),
    ("tiny_scale", P("box", 1, 1, 1), P("cyl", 0.3, 2, segs=12, axis="x"), 1e-3),
    ("large_scale", P("torus", 1, 0.25, segs=16, rings=8), P("box", 1, 1, 1, at=(1, 0, 0)), 1e3),
    ("bevel_cyl12_rot", UN("bevel", P("cyl", 0.5, 1.5, segs=12, rot=(90, 45, 0)), "all", 0.02), P("box", 0.5, 0.5, 0.5), 1.0),
    ("bevel_array_rim", UN("bevel", P("box", 1.5, 0.25, 0.25, deco=[("array", [3, (0.5, 0, 0)])]), "outer_rim", 0.02),
     P("box", 1, 1, 1, at=(0.5, 0, 0)), 1.0),
    ("sphere_rings2", P("sphere", 0.5, segs=16, rings=2), P("box", 0.5, 0.5, 0.5, at=(0.25, 0.25, 0.25)), 1.0),
    ("mirror_diamond_edge", P("cyl", 0.75, 0.5, segs=4, at=(0.75, 0.75, 0.25), deco=[("mirror", ["y"])]), P("box", 0.5, 0.5, 0.5), 1.0),
    ("cone_array_vertex", P("cone", 0.25, 0, 1.25, segs=4, deco=[("array", [2, (0.5, 0, 0)])]), P("box", 0.5, 1.25, 1.25), 1.0),
    ("shell_then_cut", UN("shell", P("box", 1, 1, 1), 0.1), P("cyl", 0.25, 2, segs=16, axis="x"), 1.0),
]


def write_handmade(outdir):
    os.makedirs(outdir, exist_ok=True)
    for i, (name, A, B, scale) in enumerate(HANDMADE):
        case = {"seed": i, "mode": name, "scale": scale, "A": A, "B": B, "off": (0.3712, -1.2093, 2.5017)}
        with open(os.path.join(outdir, f"{i:02d}_{name}.pipe"), "w") as f:
            f.write(f"# handmade case: {name}; all checks must pass\n# check: all *\n")
            if loose_parts(case):
                f.write("# loose: " + " ".join(sorted(loose_parts(case))) + "\n")
            f.write(render(case))


# ---------------------------------------------------------------- main
def signature(case, fail):
    ops, leaves = set(), set()
    for root in ("A", "B"):
        for _, n in nodes(case[root]):
            if n["t"] == "prim":
                leaves.add(n["k"])
                for op, _a in n["deco"]:
                    ops.add(op)
                if n["rot"]:
                    ops.add("rot")
            else:
                ops.add(n["op"])
    pk = fail[1].split("_")[0]
    if pk == "*":  # a crash anywhere: not a name, and * is not a legal file name
        pk = "any"
    return f"{fail[0]}-{pk}-{'+'.join(sorted(ops)) or 'none'}-{'+'.join(sorted(leaves))}"


def one(seed):
    case = Gen(seed).case()
    return seed, case, evaluate(case)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--seeds", default="0:200")
    r.add_argument("--jobs", type=int, default=2)
    r.add_argument("--minimize", action="store_true")
    r.add_argument("--out", default=os.path.join(HERE, "regress"))
    r.add_argument("--per-class", type=int, default=2)
    r.add_argument("-q", "--quiet", action="store_true")
    c = sub.add_parser("check")
    c.add_argument("files", nargs="+")
    c.add_argument("--expect", choices=["fail", "pass"], default="fail")
    hm = sub.add_parser("handmade")
    hm.add_argument("--out", default=os.path.join(HERE, "cases"))
    sh = sub.add_parser("show")
    sh.add_argument("seed", type=int)
    args = ap.parse_args()
    if not HAVE_SCULTA:
        print("sculta not found: skipping the checks against it", file=sys.stderr)

    if args.cmd == "show":
        case = Gen(args.seed).case()
        print(render(case), end="")
        for f in evaluate(case):
            print("#", f)
        return 0

    if args.cmd == "handmade":
        write_handmade(args.out)
        return 0

    if args.cmd == "check":
        bad = 0
        for f in args.files:
            coverage = {}
            res = check_file(f, coverage)
            if coverage and not res:
                print(f"{coverage['tag']:5} {os.path.basename(f)}")
                if coverage["required"] or args.expect == "fail":
                    bad += 1
                continue
            failing = bool(res)
            tag = "FAIL" if failing else "PASS"
            if (args.expect == "fail") != failing:
                bad += 1
                tag = "XPASS" if not failing else "UNEXPECTED-FAIL"
            print(f"{tag:5} {os.path.basename(f)}" + (f"  {res[0][2]}" if res else ""))
        return 1 if bad else 0

    lo, hi = (int(x) for x in args.seeds.split(":"))
    seeds = range(lo, hi)
    nfail = 0
    by_kind = {}
    failing = []
    with ThreadPoolExecutor(args.jobs) as ex:
        for seed, case, fails in ex.map(one, seeds):
            if fails:
                nfail += 1
                failing.append((seed, case, fails))
                kinds = sorted({f[0] for f in fails})
                for k in kinds:
                    by_kind[k] = by_kind.get(k, 0) + 1
                if not args.quiet:
                    print(f"seed {seed} [{case['mode']}] FAIL " + "; ".join(f"{k}:{p} {d}" for k, p, d in fails[:3]), flush=True)
    print(f"{len(seeds) - nfail}/{len(seeds)} cases pass; failures by kind: {by_kind}")
    if args.minimize and failing:
        os.makedirs(args.out, exist_ok=True)
        classes = {}
        order = ["crash", "wt", "iu", "id", "sculta", "inv_t", "inv_r"]

        def mini(item):
            seed, case, fails = item
            # one representative failure per case: prefer the most basic kind
            f = sorted(fails, key=lambda x: (order.index(x[0]), len(x[1])))[0]
            mc = minimize(case, f)
            res = [g for g in evaluate(mc, only=(f[0], None)) if g[1].split("_")[0] == f[1].split("_")[0]]
            return seed, mc, res

        # Minimizing is slow (timeouts in particular); cap it per coarse class.
        pre, todo = {}, []
        for item in failing:
            f = sorted(item[2], key=lambda x: (order.index(x[0]), len(x[1])))[0]
            key = (f[0], f[1].split("_")[0], item[1]["mode"])
            pre[key] = pre.get(key, 0) + 1
            if pre[key] <= args.per_class * 2:
                todo.append(item)
        with ThreadPoolExecutor(args.jobs) as ex:
            for seed, mc, res in ex.map(mini, todo):
                if not res:
                    continue
                f2 = res[0]
                sig = signature(mc, f2)
                classes.setdefault(sig, [])
                if len(classes[sig]) >= args.per_class:
                    continue
                fn = os.path.join(args.out, f"{sig}-s{seed}.pipe")
                classes[sig].append(fn)
                with open(fn, "w") as fh:
                    fh.write(repro_text(mc, f2))
                print(f"minimized seed {seed} -> {fn} (size {size(mc)})", flush=True)
        print(f"{len(classes)} distinct signatures")
    return 1 if nfail else 0


if __name__ == "__main__":
    sys.exit(main())
