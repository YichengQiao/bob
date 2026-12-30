#!/usr/bin/env python3
"""Build a short release reel (1920x1080, 30 fps, H.264, no audio) from a JSON spec.

Every number on screen is measured during the run: render output, timings, byte
counts and the binary size. Needs only Python 3 and ffmpeg with drawtext.

  python3 tools/reel/reel.py tools/reel/v0.1.7.json --new dist/bob-linux-x86_64 \
      --old /path/to/bob-0.1.6 --old /path/to/bob-0.1.5 --out reel.mp4 [--quick]
"""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time

W, H, FPS = 1920, 1080, 30
FADE = 0.4
WHITE, LIGHT, MID, DIM, PANEL, EDGE = "0xffffff", "0xc8c8c8", "0x8c8c8c", "0x5a5a5a", "0x141414", "0x3a3a3a"
# The media panel for stills and turntables, and the two panels of a before/after.
PX, PY, PW, PH = 320, 215, 1280, 720
BW, BH, BY = 860, 484, 300

SETTINGS = {
    "full": {"still": (1280, 720, 96), "turn": (1280, 720, 24), "pair": (960, 540, 64),
             "frames": 75, "repeats": 3},
    "quick": {"still": (640, 360, 8), "turn": (480, 270, 4), "pair": (480, 270, 8),
              "frames": 24, "repeats": 3},
}


def log(*a):
    print("[reel]", *a, file=sys.stderr, flush=True)


def find_font(patterns, paths):
    fcm = shutil.which("fc-match")
    for pat in patterns:
        if fcm:
            r = subprocess.run([fcm, "-f", "%{file}", pat], capture_output=True, text=True)
            f = r.stdout.strip()
            if r.returncode == 0 and f and os.path.exists(f) and f.lower().endswith((".ttf", ".otf")):
                return f
    for p in paths:
        if os.path.exists(p):
            return p
    sys.exit("reel: no usable font found (install fonts-dejavu-core)")


def bin_version(path):
    r = subprocess.run([path, "version"], capture_output=True, text=True, timeout=30)
    parts = r.stdout.split()
    return parts[1] if len(parts) > 1 else "?"


def bin_link(envdir, binary):
    """A PATH folder where `bob` runs `binary`, and its path.

    An old release and the new one are usually both named bob-linux-x86_64, so they share
    one folder; the link is remade every time, or every later command would run the first.
    """
    bdir = os.path.join(envdir, os.path.basename(binary))
    os.makedirs(bdir, exist_ok=True)
    link = os.path.join(bdir, "bob")
    if os.path.lexists(link):
        os.unlink(link)
    os.symlink(os.path.abspath(binary), link)
    return bdir


def clean(s):
    # No em or en dashes on screen.
    return s.replace("\u2014", ", ").replace("\u2013", "-")


def tokens_of(text):
    try:
        import tiktoken  # optional; used only if already installed
        return len(tiktoken.get_encoding("o200k_base").encode(text)), "o200k tokens counted with tiktoken"
    except Exception:
        return round(len(text.encode()) / 4), "tokens estimated as bytes / 4"


class Reel:
    def __init__(self, args):
        self.a = args
        self.spec_path = os.path.abspath(args.spec)
        self.base = os.path.dirname(self.spec_path)
        with open(self.spec_path) as f:
            self.spec = json.load(f)
        self.mode = SETTINGS["quick" if args.quick else "full"]
        self.work = os.path.abspath(args.work) if args.work else tempfile.mkdtemp(prefix="reel_")
        os.makedirs(self.work, exist_ok=True)
        self.new = os.path.abspath(args.new)
        self.new_ver = bin_version(self.new)
        self.olds = {}
        for o in args.old or []:
            if os.path.exists(o):
                self.olds[bin_version(os.path.abspath(o))] = os.path.abspath(o)
            else:
                log("missing --old", o)
        self.default_old = (args.old and next(iter(self.olds.values()), None)) or None
        self.n = 0
        self.texts = 0
        self.segments = []
        self.mids = []
        self.fonts = {}
        for key, pats, paths in [
            ("bold", ["Inter:bold", "DejaVu Sans:bold", "Liberation Sans:bold"],
             ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]),
            ("reg", ["Inter", "DejaVu Sans", "Liberation Sans"],
             ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]),
            ("mono", ["DejaVu Sans Mono", "Liberation Mono", "monospace"],
             ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"]),
        ]:
            src = find_font(pats, paths)
            dst = os.path.join(self.work, key + os.path.splitext(src)[1])
            shutil.copy(src, dst)
            self.fonts[key] = os.path.basename(dst)
            log("font", key, src)

    # ---- helpers -------------------------------------------------------
    def path(self, p):
        return p if os.path.isabs(p) else os.path.join(self.base, p)

    def old_for(self, shot):
        want = shot.get("old")
        if want and want.lstrip("v") in self.olds:
            return self.olds[want.lstrip("v")]
        if want:
            log("old version", want, "not given; using", self.default_old)
        return self.default_old

    def text(self, s, font, size, color, x, y, enable=None):
        """A drawtext filter; text goes through a file so nothing needs escaping."""
        self.texts += 1
        name = "t%05d.txt" % self.texts
        with open(os.path.join(self.work, name), "w") as f:
            f.write(clean(s))
        f = "drawtext=fontfile=%s:textfile=%s:expansion=none:fontsize=%d:fontcolor=%s:x=%s:y=%s" % (
            self.fonts[font], name, size, color, x, y)
        if enable:
            f += ":enable='%s'" % enable
        return f

    def chrome(self, shot, total):
        """Version tag, shot number, title and caption shared by every shot."""
        tag = "v" + self.new_ver
        out = [
            "drawbox=x=80:y=58:w=%d:h=50:color=%s:t=2" % (22 * len(tag) + 36, MID),
            self.text(tag, "mono", 30, WHITE, 98, 68),
            self.text("%d / %d" % (self.n, total), "mono", 26, MID, "w-tw-80", 72),
            self.text(shot.get("title", ""), "bold", 52, WHITE, 80 + 22 * len(tag) + 70, 58),
        ]
        if shot.get("caption"):
            out.append(self.text(shot["caption"], "reg", 36, LIGHT, "(w-tw)/2", 968))
        return out

    def run_bob(self, binary, argv, timeout=900):
        t0 = time.time()
        r = subprocess.run(["nice", "-n", "10", binary] + argv, capture_output=True, text=True,
                           timeout=timeout, cwd=self.base)
        return r, time.time() - t0

    def render(self, binary, script, out, size, frames=0):
        w, h, spp = size
        argv = ["eval", "--json", "--render", out, "--size", "%dx%d" % (w, h), "--spp", str(spp)]
        if frames:
            argv += ["--frames", str(frames), "--fps", str(FPS)]
        r, dt = self.run_bob(binary, argv + [self.path(script)])
        log("render", os.path.basename(script), "with", bin_version(binary), "%.1fs" % dt,
            "ok" if r.returncode == 0 else "FAILED")
        return r.returncode == 0, (r.stdout + r.stderr).strip()

    def encode(self, inputs, filters, dur):
        """inputs: list of ffmpeg input arg lists after the black background."""
        seg = os.path.join(self.work, "seg%02d.mp4" % len(self.segments))
        chain = ",".join(filters + [
            "fade=in:st=0:d=%g" % FADE, "fade=out:st=%g:d=%g" % (dur - FADE, FADE), "format=yuv420p"])
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
               "-i", "color=c=black:s=%dx%d:r=%d:d=%g" % (W, H, FPS, dur)]
        for i in inputs:
            cmd += i
        graph = self.graph_pre + ("[base]" if self.graph_pre else "[0:v]") + chain + "[v]"
        script = os.path.join(self.work, "graph%02d.txt" % len(self.segments))
        with open(script, "w") as f:
            f.write(graph)
        cmd += ["-filter_complex_script", os.path.basename(script), "-map", "[v]",
                "-t", "%g" % dur, "-r", str(FPS), "-c:v", "libx264", "-preset", "medium",
                "-crf", "20", "-pix_fmt", "yuv420p", "-an", seg]
        r = subprocess.run(["nice", "-n", "10"] + cmd, cwd=self.work, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("ffmpeg failed: " + r.stderr[-1500:])
        self.segments.append(seg)
        self.mids.append(max(0, dur - FADE - 0.5))  # a late frame: text and bars are in

    # ---- shot kinds ----------------------------------------------------
    def panel_media(self, img, x, y, w, h, frames=False, dur=4.0, idx=1):
        """Overlay an image (or frame sequence) into a framed panel; returns graph prefix."""
        if frames:
            inp = ["-framerate", str(FPS), "-i", img]
            src = "[%d:v]scale=%d:%d,setsar=1,tpad=stop_mode=clone:stop_duration=%g[m%d];" % (
                idx, w, h, dur, idx)
        else:
            inp = ["-loop", "1", "-framerate", str(FPS), "-t", "%g" % dur, "-i", img]
            src = "[%d:v]scale=%d:%d,setsar=1[m%d];" % (idx, w, h, idx)
        return inp, src

    def media_graph(self, layers):
        """layers: list of (input args, source graph, x, y, w, h); sets the graph prefix."""
        inputs, pre, last = [], "", "[0:v]"
        for k, (inp, src, x, y, w, h) in enumerate(layers):
            inputs.append(inp)
            out = "[base]" if k == len(layers) - 1 else "[l%d]" % k
            pre += src
            pre += "%sdrawbox=x=%d:y=%d:w=%d:h=%d:color=%s:t=2[b%d];" % (last, x - 2, y - 2, w + 4, h + 4, EDGE, k)
            pre += "[b%d][m%d]overlay=%d:%d:shortest=1%s;" % (k, k + 1, x, y, out)
            last = out
        self.graph_pre = pre
        return inputs

    def shot_still(self, shot, total, turntable=False):
        dur = shot.get("seconds", 4.0)
        d = os.path.join(self.work, "s%02d" % self.n)
        os.makedirs(d, exist_ok=True)
        if turntable:
            frames = shot.get("quick_frames" if self.a.quick else "frames", self.mode["frames"])
            ok, msg = self.render(self.new, shot["script"], os.path.join(d, "f.png"), self.mode["turn"], frames)
            img, seq = os.path.join(d, "f_%04d.png"), True
            dur = max(dur, frames / FPS + 1.0)
        else:
            ok, msg = self.render(self.new, shot["script"], os.path.join(d, "f.png"), self.mode["still"])
            img, seq = os.path.join(d, "f.png"), False
        if not ok:
            log("skipping shot", self.n, msg[-300:])
            self.n -= 1
            return
        inp, src = self.panel_media(img, PX, PY, PW, PH, seq, dur)
        inputs = self.media_graph([(inp, src, PX, PY, PW, PH)])
        self.encode(inputs, self.chrome(shot, total), dur)

    def error_card(self, d, msg, w, h, name):
        """A dark panel with an error message, as an image made by ffmpeg."""
        lines = [w for l in msg.splitlines() for w in wrap(l, 40)][:8]
        filters = [self.text(l, "mono", 30, LIGHT, 36, 44 + 44 * i) for i, l in enumerate(lines)]
        out = os.path.join(d, name)
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                            "color=c=%s:s=%dx%d:d=1" % (PANEL, w, h), "-vf", ",".join(filters),
                            "-frames:v", "1", out], cwd=self.work, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(r.stderr[-800:])
        return out

    def shot_pair(self, shot, total):
        dur = shot.get("seconds", 5.0)
        old = self.old_for(shot)
        if not old:
            log("no --old binary; skipping before_after", self.n)
            self.n -= 1
            return
        d = os.path.join(self.work, "s%02d" % self.n)
        os.makedirs(d, exist_ok=True)
        imgs = []
        for name, b in (("old.png", old), ("new.png", self.new)):
            ok, msg = self.render(b, shot["script"], os.path.join(d, name), self.mode["pair"])
            if not ok:
                try:
                    err = ["error: " + json.loads(msg.splitlines()[0])["error"]]
                except (ValueError, KeyError, IndexError):
                    err = [l for l in msg.splitlines() if l.strip()][-1:] or ["failed"]
                imgs.append(self.error_card(d, "$ bob eval " + os.path.basename(shot["script"]) + "\n" + err[0],
                                            BW, BH, "err_" + name))
            else:
                imgs.append(os.path.join(d, name))
        x0 = (W - 2 * BW - 40) // 2
        layers = []
        for k, img in enumerate(imgs):
            inp, src = self.panel_media(img, 0, 0, BW, BH, False, dur, idx=k + 1)
            layers.append((inp, src, x0 + k * (BW + 40), BY, BW, BH))
        inputs = self.media_graph(layers)
        f = self.chrome(shot, total)
        for k, (b, c) in enumerate(((old, MID), (self.new, WHITE))):
            f.append(self.text("v" + bin_version(b), "mono", 34, c, x0 + k * (BW + 40), BY - 52))
        self.encode(inputs, f, dur)

    def measure(self, shot, binary):
        argv = shot.get("args", ["eval", "--json"]) + ([self.path(shot["script"])] if shot.get("script") else [])

        def run(**kw):
            r, dt = self.run_bob(binary, argv, **kw)
            if r.returncode != 0:
                msg = (r.stderr or "").strip()[-300:]
                raise RuntimeError("bob exited %d" % r.returncode + (": " + msg if msg else ""))
            return r, dt

        metric = shot.get("metric", "time")
        if metric == "time":
            best = None
            for _ in range(shot.get("repeats", self.mode["repeats"])):
                _, dt = run(timeout=shot.get("timeout", 300))
                best = dt if best is None else min(best, dt)
            return best, fmt_time(best)
        r, _ = run()
        out = r.stdout
        if metric == "bytes":
            n = len(out.encode())
            return n, "{:,} bytes".format(n)
        n, unit = tokens_of(out)
        self.token_unit = unit
        return n, "{:,} tokens".format(n)

    def shot_bars(self, shot, total):
        old = self.old_for(shot)
        if not old:
            log("no --old binary; skipping timing", self.n)
            self.n -= 1
            return
        dur = shot.get("seconds", 5.0)
        rows = [(bin_version(old), old, MID), (self.new_ver, self.new, WHITE)]
        vals = []
        for ver, b, c in rows:
            v, label = self.measure(shot, b)
            log("measured", shot.get("metric", "time"), ver, label)
            vals.append((ver, v, label, c))
        top = max(v for _, v, _, _ in vals) or 1
        x0, maxw, bh = 520, 900, 100
        pre, f, inputs = "", [], []
        last = "[0:v]"
        for k, (ver, v, label, c) in enumerate(vals):
            y = 400 + k * 190
            w = max(8, int(maxw * v / top))
            inputs.append(["-f", "lavfi", "-i", "color=c=%s:s=%dx%d:r=%d:d=%g" % (c, w, bh, FPS, dur)])
            prog = "min(1,max(0,(t-%g)/0.8))" % (0.4 + 0.3 * k)
            pre += "%s[%d:v]overlay=x='%d-%d+%d*(1-(1-%s)*(1-%s))':y=%d:shortest=1[l%d];" % (
                last, k + 1, x0, w, w, prog, prog, y, k)
            last = "[l%d]" % k
        self.graph_pre = pre[:pre.rindex("[l")] + "[base];"
        f.append("drawbox=x=0:y=380:w=%d:h=420:color=black:t=fill" % x0)
        f += self.chrome(shot, total)
        for k, (ver, v, label, c) in enumerate(vals):
            y = 400 + k * 190
            w = max(8, int(maxw * v / top))
            f.append(self.text("v" + ver, "mono", 44, c, 200, y + 26))
            f.append(self.text(label, "mono", 38, c, x0 + w + 30, y + 30, "gte(t,%g)" % (1.3 + 0.3 * k)))
        (ov, o_val, _, _), (nv, n_val, _, _) = vals
        metric = shot.get("metric", "time")
        if metric == "time":
            note = "Wall time, best of %d runs of the same script on this machine." % shot.get("repeats", self.mode["repeats"])
            if n_val > 0 and o_val / n_val >= 1.2:
                note = "Up to %.0fx faster here. " % (o_val / n_val) + note
        else:
            note = "Measured from each version's output in this run."
            if metric == "tokens":
                note = "Measured in this run, %s." % self.token_unit
            if o_val > 0 and n_val < o_val:
                note = "%d%% smaller. " % round(100 * (1 - n_val / o_val)) + note
        if shot.get("command"):
            f.append(self.text("$ " + shot["command"], "mono", 30, MID, 200, 300))
        f.append(self.text(note, "reg", 34, LIGHT, 200, 820, "gte(t,1.6)"))
        self.encode(inputs, f, dur)

    def shot_terminal(self, shot, total):
        cols, lh, size = 96, 40, 28
        x, y, maxl = 130, 250, 16
        lines = []  # (text, color, appear_time, is_typed_command)
        t = 0.5
        envdir = os.path.join(self.work, "envbin")
        for c in shot["commands"]:
            if isinstance(c, str):
                c = {"cmd": c}
            b = self.old_for(shot) if c.get("bin") == "old" else self.new
            if not b:
                continue
            bdir = bin_link(envdir, b)
            if c.get("bin") == "old" or (shot.get("label_versions") and "bob" in c["cmd"]):
                lines.append(("# bob " + bin_version(b), DIM, t, False))
            env = dict(os.environ, PATH=bdir + os.pathsep + os.environ.get("PATH", ""))
            r = subprocess.run(["bash", "-c", c["cmd"]], capture_output=True, text=True, env=env,
                               cwd=self.base, timeout=120)
            out = (r.stdout + r.stderr).rstrip("\n")
            lines.append(("$ " + c["cmd"], WHITE, t, True))
            t += 0.25 + 0.035 * len(c["cmd"])
            wrapped = []
            for l in out.splitlines():
                wrapped += wrap(l, cols) or [""]
            keep = c.get("max_lines", 10)
            if len(wrapped) > keep:
                wrapped = wrapped[:keep - 1] + ["... (%d more lines)" % (len(wrapped) - keep + 1)]
            for l in wrapped:
                lines.append((l, LIGHT, t, False))
                t += 0.06
            if c.get("note"):
                lines.append((c["note"], MID, t, False))
            t += 0.6
        lines = lines[-maxl:]
        dur = max(shot.get("seconds", 0), t + 2.5)
        self.graph_pre = ""
        f = ["drawbox=x=80:y=%d:w=%d:h=%d:color=%s:t=fill" % (PY, W - 160, PH, PANEL),
             "drawbox=x=80:y=%d:w=%d:h=%d:color=%s:t=2" % (PY, W - 160, PH, EDGE)]
        f += self.chrome(shot, total)
        for i, (s, col, ta, typed) in enumerate(lines):
            yy = y + i * lh
            if typed:
                body = s[2:]
                f.append(self.text("$", "mono", size, DIM, x, yy, "gte(t,%g)" % ta))
                steps = len(body)
                for k in range(1, steps + 1):
                    a = ta + 0.25 + 0.035 * (k - 1)
                    b = ta + 0.25 + 0.035 * k
                    en = "between(t,%g,%g)" % (a, b) if k < steps else "gte(t,%g)" % a
                    f.append(self.text(body[:k], "mono", size, WHITE, x + 34, yy, en))
            else:
                f.append(self.text(s, "mono", size, col, x, yy, "gte(t,%g)" % ta))
        self.encode([], f, dur)

    def card(self, lines, dur):
        """A centred text card: lines of (text, font, size, color, gap)."""
        self.graph_pre = ""
        total_h = sum(s + g for _, _, s, _, g in lines)
        y = (H - total_h) // 2
        f = []
        for s, font, size, col, gap in lines:
            f.append(self.text(s, font, size, col, "(w-tw)/2", y))
            y += size + gap
        self.encode([], f, dur)

    # ---- main ------------------------------------------------------------
    def build(self):
        sp = self.spec
        t0 = time.time()
        shots = sp["shots"]
        if self.a.shots:
            pick = [int(s) for s in self.a.shots.split(",")]
            shots = [s for i, s in enumerate(shots, 1) if i in pick]
        intro = sp.get("intro", {})
        self.card([("Bob", "bold", 140, WHITE, 30),
                   ("v" + self.new_ver + ": " + intro.get("title", "what's new"), "mono", 48, WHITE, 40),
                   (intro.get("caption", "3D modeling and path tracing for AI agents"), "reg", 36, MID, 0)], 3.0)
        total = len(shots)
        for shot in shots:
            self.n += 1
            log("shot %d/%d %s: %s" % (self.n, total, shot["kind"], shot.get("title", "")))
            kind = shot["kind"]
            try:
                if kind == "still":
                    self.shot_still(shot, total)
                elif kind == "turntable":
                    self.shot_still(shot, total, turntable=True)
                elif kind == "before_after":
                    self.shot_pair(shot, total)
                elif kind == "timing":
                    self.shot_bars(shot, total)
                elif kind == "terminal":
                    self.shot_terminal(shot, total)
                else:
                    log("unknown kind", kind)
                    self.n -= 1
            except (RuntimeError, subprocess.TimeoutExpired, OSError) as e:
                log("shot failed, skipped:", str(e)[-400:])
                self.n -= 1
        size = os.path.getsize(self.new)
        self.card([("Bob v" + self.new_ver, "bold", 110, WHITE, 40),
                   ("One Linux binary, {:,} bytes".format(size), "mono", 44, LIGHT, 24),
                   ("github.com/bndrwe/bob", "mono", 44, WHITE, 0)], 4.0)
        lst = os.path.join(self.work, "list.txt")
        with open(lst, "w") as f:
            for s in self.segments:
                f.write("file '%s'\n" % os.path.basename(s))
        out = os.path.abspath(self.a.out)
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "list.txt",
                        "-c", "copy", "-movflags", "+faststart", out], cwd=self.work, check=True)
        if self.a.sheet:
            self.contact_sheet(os.path.abspath(self.a.sheet))
        log("wrote", out, "in %.0fs" % (time.time() - t0))

    def contact_sheet(self, path):
        frames = []
        for i, (seg, mid) in enumerate(zip(self.segments, self.mids)):
            fr = os.path.join(self.work, "sheet%02d.png" % i)
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "%g" % mid, "-i", seg,
                            "-frames:v", "1", "-vf", "scale=480:270", fr], check=True)
            frames.append(fr)
        cols = 4
        rows = math.ceil(len(frames) / cols)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", "1", "-i",
                        os.path.join(self.work, "sheet%02d.png"), "-vf",
                        "tile=%dx%d:padding=8:color=black" % (cols, rows), "-frames:v", "1", "-q:v", "3", path],
                       check=True)
        log("wrote", path)


def wrap(s, n):
    s = s.replace("\t", "    ")
    return textwrap.wrap(s, n, break_on_hyphens=False, drop_whitespace=True) if s.strip() else []


def fmt_time(s):
    return "%.0f ms" % (s * 1000) if s < 1 else "%.2f s" % s


def main():
    ap = argparse.ArgumentParser(description="Build a release reel video from a JSON spec.")
    ap.add_argument("spec")
    ap.add_argument("--new", required=True, help="the new Bob binary")
    ap.add_argument("--old", action="append", help="an older Bob binary (repeat for several versions)")
    ap.add_argument("--out", default="reel.mp4")
    ap.add_argument("--sheet", help="also write a contact sheet jpg")
    ap.add_argument("--quick", action="store_true", help="small renders and low spp, for testing and CI")
    ap.add_argument("--work", help="keep intermediate files here")
    ap.add_argument("--shots", help="only these shots, e.g. 1,3")
    ap.add_argument("--print-versions", action="store_true",
                    help="print the old versions the spec asks for, one per line, and exit")
    a = ap.parse_args()
    if a.print_versions:
        with open(a.spec) as f:
            for v in sorted({s["old"].lstrip("v") for s in json.load(f)["shots"] if s.get("old")}):
                print(v)
        return
    if not shutil.which("ffmpeg"):
        sys.exit("reel: ffmpeg not found")
    r = Reel(a)
    r.graph_pre = ""
    try:
        r.build()
    finally:
        if not a.work:
            shutil.rmtree(r.work, ignore_errors=True)


if __name__ == "__main__":
    main()
