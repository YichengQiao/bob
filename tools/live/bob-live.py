#!/usr/bin/env python3
"""Live preview for Bob in any browser: python3 bob-live.py scene.pipe

Opens a page with the scene in 3D and rebuilds it on every save of the script or of a file it
names. With --page view.html it writes the same view as one file to send to anyone instead.
Works wherever bob does (Linux, macOS, Windows, WSL). Python 3.8+ standard library only;
it needs bob-live.html beside it and bob-mcp.py beside it or in ../mcp, which finds and runs bob.

By default only this computer can open the page. With --lan, a phone or tablet on the same
network can too, through a link that holds a random key.
"""

import argparse
import base64
import gzip
import hashlib
import hmac
import http.client
import importlib.util
import json
import math
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.realpath(__file__))
PORT = 8420
POLL = 0.05  # seconds between looks at the files


def load_mcp():
    """bob-mcp.py as a module: it knows how to find bob and name files on each system."""
    for p in (os.path.join(HERE, "bob-mcp.py"), os.path.join(HERE, "..", "mcp", "bob-mcp.py")):
        if os.path.isfile(p):
            spec = importlib.util.spec_from_file_location("bob_mcp", p)
            mod = importlib.util.module_from_spec(spec)
            old, sys.dont_write_bytecode = sys.dont_write_bytecode, True
            try:
                spec.loader.exec_module(mod)
            finally:
                sys.dont_write_bytecode = old
            return mod
    sys.exit("bob-live needs bob-mcp.py beside it. Run Bob's installer again.")


mcp = load_mcp()


# ---------------------------------------------------------------------------------------------
# What the script says that a GLB cannot hold: sky, exposure, tone curve, ground and units. Only
# plain values are read; anything computed is left at Bob's default.

STRING = r"\"[^\"\n]*\"|'[^'\n]*'"


def linear(c):
    return [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]


def value(s):
    s = s.strip()
    if s in ("true", "True", "false", "False"):
        return s.lower() == "true"
    m = re.match(r"^['\"]#([0-9a-fA-F]{6})['\"]$", s)
    if m:
        return [int(m.group(1)[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    if s[:1] in "'\"":
        return s[1:-1]
    try:
        v = [float(x) for x in s.strip("()").split(",") if x.strip()]
    except ValueError:
        return None
    if not all(math.isfinite(x) for x in v):
        return None
    return v if s.startswith("(") else (v[0] if len(v) == 1 else None)


def hints(src):
    src = re.sub("(%s)|#[^\n]*" % STRING, lambda m: m.group(1) or "", src)
    out = {}
    for m in re.finditer(r"^[ \t]*(world|sky|render|ground|units)[ \t]*\(", src, re.M):
        depth, i = 1, m.end()
        while i < len(src) and depth:
            depth += (src[i] == "(") - (src[i] == ")")
            i += 1
        body, name = src[m.end() : i - 1], m.group(1)
        args = {}
        for k, v in re.findall(r"(\w+)\s*=\s*(\([^()]*\)|%s|[^,()\s]+)" % STRING, body):
            v = value(v)
            if v is not None:
                args[k] = v
        rgb = lambda k: isinstance(args.get(k), list) and len(args[k]) == 3
        num = lambda k: isinstance(args.get(k), float)
        if name in ("world", "sky"):
            w = out.setdefault("world", {})
            for k in ("top", "horizon", "bottom", "color"):
                if rgb(k):
                    w[k] = linear(args[k])
            for k in ("strength", "physical", "sun_strength"):
                if num(k):
                    w[k] = args[k]
        elif name == "render":
            if num("exposure"):
                out["exposure"] = max(-10.0, min(10.0, args["exposure"]))
            tone = args.get("tonemap")
            if tone in ("aces", "agx", "filmic", "none", "linear", "standard"):
                out["tone"] = {"aces": 0, "agx": 1, "filmic": 2}.get(tone, 3)
            if args.get("ground") is False or args.get("transparent") is True:
                out["floor"] = False
            if args.get("studio") is True:
                out["studio"] = True
        elif name == "ground" and rgb("color"):
            out["ground"] = linear(args["color"])
        elif name == "units" and re.match(r"^\s*['\"]\w{1,4}['\"]\s*$", body):
            out["unit"] = body.strip()[1:-1]
    return out


def named_files(src):
    """Files the script loads: watched too, so saving a mesh or picture updates the view."""
    found = [a or b for a, b in re.findall(r"\"([^\"\n]{1,400})\"|'([^'\n]{1,400})'", src)]
    return sorted({f for f in found if re.search(r"\.(obj|stl|hdr|pipe)$", f, re.I)})


def stamp(path):
    try:
        s = os.stat(path)
        return s.st_mtime_ns, s.st_size
    except (OSError, ValueError):
        return None


def excerpt(src, message):
    """The line Bob complains about, with a mark under the column."""
    m = re.search(r"line (\d+)(?: col (\d+))?", message)
    lines = src.splitlines()
    if not m or not 0 < int(m.group(1)) <= len(lines):
        return ""
    n, col = int(m.group(1)), int(m.group(2) or 0)
    line = lines[n - 1]
    a = max(0, col - 60)  # a long line is cut to the part around the column
    head = "%d  " % n
    shown = head + line[a : a + 120].replace("\t", " ")
    return shown + ("\n" + " " * (len(head) + col - 1 - a) + "^" if 0 < col <= len(line) + 1 else "")


# ---------------------------------------------------------------------------------------------
# Running bob


class Run:
    """One bob process that can be stopped from another thread."""

    def __init__(self):
        self.proc, self.stopped, self.lock = None, False, threading.Lock()

    def bob(self, argv, cwd, stdin):
        cmd, _ = mcp.find_bob()
        if cmd is None:
            raise mcp.ToolError(
                "bob was not found. Install it (https://github.com/bndrwe/bob), put it on PATH, or set BOB to its path."
            )
        with self.lock:
            if self.stopped:
                raise mcp.Cancelled()
            try:
                self.proc = subprocess.Popen(
                    cmd + argv, cwd=cwd, env=mcp.child_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, creationflags=0x08000000 if mcp.WINDOWS else 0,
                )
            except OSError as e:
                raise mcp.ToolError("could not start %s: %s" % (cmd[0], e))
        out, err = self.proc.communicate(stdin)
        if self.stopped:
            raise mcp.Cancelled()
        try:
            rep = json.loads(out.decode("utf-8", "replace"))
        except ValueError:
            rep = {}
        if self.proc.returncode or not rep.get("ok"):
            text = rep.get("error") or err.decode("utf-8", "replace").strip() or out.decode("utf-8", "replace").strip()
            code = self.proc.returncode
            raise mcp.ToolError(re.sub(r"^error: ", "", text) or "bob stopped without a message (exit code %d)" % code)
        return rep

    def stop(self):
        with self.lock:
            self.stopped = True
            if self.proc and self.proc.poll() is None:
                mcp.stop(self.proc)


class Preview:
    def __init__(self, script, cwd):
        self.script, self.cwd = os.path.abspath(script), os.path.abspath(cwd)
        # The same script can load different models from different working directories.
        self.id = mcp.script_id(os.path.realpath(self.script) + "\0" + os.path.realpath(self.cwd))
        self.tmp = tempfile.mkdtemp(prefix="bob-live-", dir=self.temp_base())
        self.cond = threading.Condition()
        self.closing = False
        self.model, self.picture = b"", b""
        self.good = ""  # the script behind the model on screen
        self.job = self.shot = None
        self.fast = False
        self.files, self.count = [], 0
        self.state = {"id": self.id, "name": os.path.basename(self.script), "status": "building", "rev": 0, "v": 0}

    def temp_base(self):
        """Where bob can write. Docker sees only the home and current folders, so where bob is a
        shell script that calls Docker, use a cache folder under home."""
        cmd, mode = mcp.find_bob()
        try:
            with open(cmd[0], "rb") as f:
                shim = mode == "native" and f.read(2) == b"#!"
        except (OSError, TypeError):
            shim = False
        if not shim:
            return None
        d = os.path.join(os.path.expanduser("~"), ".cache", "bob-live")
        try:
            os.makedirs(d, exist_ok=True)
            return d
        except OSError:
            return self.cwd

    def put(self, **kw):
        with self.cond:
            self.state.update(kw)
            self.state["v"] += 1
            self.cond.notify_all()

    def out(self, ext):
        with self.cond:
            self.count += 1
            name = "%d.%s" % (self.count, ext)
        full = os.path.join(self.tmp, name)
        return mcp.bob_path(full, self.cwd, mcp.find_bob()[1])[0], full

    # The watcher: runs in the main thread until closed.
    def watch(self, stop):
        seen, src, gone, blank = None, None, None, None
        while not stop.is_set():
            now = [stamp(self.script)] + [stamp(os.path.join(self.cwd, f)) for f in self.files]
            if now != seen:
                if now[0] is None:  # an editor may replace the file: give it a moment
                    gone = gone or time.monotonic()
                    if time.monotonic() - gone > 0.7:
                        self.put(status="error", error={"message": "The file %s is not there." % self.script, "source": ""})
                        seen = now
                    stop.wait(POLL)
                    continue
                gone = None
                stop.wait(0.015)  # let a slow writer finish
                if stamp(self.script) != now[0]:
                    continue
                try:
                    with open(self.script, "r", encoding="utf-8", errors="replace") as f:
                        text = f.read()
                except OSError:
                    stop.wait(POLL)
                    continue
                if not text.strip() and src:  # a save may empty the file first, long before the text on a busy computer
                    blank = blank or time.monotonic()
                    if time.monotonic() - blank < 1:
                        stop.wait(POLL)
                        continue
                blank = None
                files = named_files(text)
                same = src == text and files == self.files and seen is not None and seen[1:] == now[1:]
                self.files = files
                seen = [now[0]] + [stamp(os.path.join(self.cwd, f)) for f in files]
                if not same or self.state["status"] == "error":
                    src = text
                    self.start(text)
            stop.wait(POLL)

    def start(self, src):
        if self.job:
            threading.Thread(target=self.job.stop, daemon=True).start()
        self.job = job = Run()
        self.put(status="building", src=mcp.script_id(src))
        threading.Thread(target=self.build, args=(job, src), daemon=True).start()

    def build(self, job, src):
        t = time.monotonic()
        arg, full = self.out("glb")
        new = {}
        try:
            rep = job.bob(["eval", "--json", "--scene", "--out", arg, "-"], self.cwd, src.encode("utf-8"))
            with open(full, "rb") as f:
                model = f.read()
            parts = {
                k: {a: p[a] for a in ("faces", "watertight") if a in p}
                for k, p in rep.get("parts", {}).items() if isinstance(p, dict)
            }
            new = {
                "status": "ok", "error": None, "parts": parts, "warnings": [str(w) for w in rep.get("warnings") or []],
                "ms": round((time.monotonic() - t) * 1000), "hints": hints(src),
            }
        except mcp.Cancelled:
            return
        except (mcp.ToolError, OSError) as e:
            new = {"status": "error", "error": {"message": str(e), "source": excerpt(src, str(e))}}
        finally:
            self.remove(full)
        with self.cond:
            if self.job is not job or self.closing:
                return
            if new["status"] == "ok":
                self.model, self.good = model, src
                new["rev"] = self.state["rev"] + 1
            self.put(**new)

    def remove(self, path):
        try:
            os.remove(path)
        except OSError:
            pass

    def render(self, ask):
        """Path traces the last good script. A view adds a camera line after the script, which
        goes to bob on stdin: the user's file is never touched."""
        aspect = min(2.5, max(0.4, finite(ask.get("aspect", 1.5))))
        fine = ask.get("fine") is True
        view, extra = ask.get("view"), ""
        if view is not None:
            at, look = ([finite(x) for x in view[k]] for k in ("at", "look"))
            if len(at) != 3 or len(look) != 3:
                raise ValueError("at and look are three numbers")
            fov = min(170.0, max(1.0, finite(view["fov"])))
            num = lambda x: "%.9f" % x
            extra = "\ncamera((%s), (%s), fov=%s, aperture=0, ortho=false)\n" % (
                ", ".join(map(num, at)), ", ".join(map(num, look)), num(fov))
        long = 1100 if fine else 560
        w, h = (long, round(long / aspect)) if aspect >= 1 else (round(long * aspect), long)
        with self.cond:
            if not self.good:
                raise ValueError("there is no model yet")
            if self.shot or self.closing:
                return
            self.shot, src, rev = Run(), self.good, self.state["rev"]
        what = "%s, %d x %d" % ("this view" if view else "the script's camera", w, h)
        old = self.state.get("render", {})
        self.put(render=dict(old, status="busy"))
        argv = ["eval", "--json", "--preview", "--frames", "1", "--size", "%dx%d" % (w, h)] + (["--spp", "64"] if fine else []) + (["--fast"] if self.fast else [])
        threading.Thread(target=self.trace, args=(argv, (src + extra).encode("utf-8"), rev, what, old), daemon=True).start()

    def trace(self, argv, src, rev, what, old):
        t = time.monotonic()
        arg, full = self.out("png")
        try:
            self.shot.bob(argv + ["--render", arg, "-"], self.cwd, src)
            with open(full, "rb") as f:
                self.picture = f.read()
            new = {"status": "ok", "n": old.get("n", 0) + 1, "rev": rev, "what": what, "ms": round((time.monotonic() - t) * 1000)}
        except mcp.Cancelled:
            return
        except (mcp.ToolError, OSError) as e:
            new = dict(old, status="error", error=str(e))
        finally:
            self.remove(full)
            self.shot = None
        self.put(render=new)

    def close(self):
        with self.cond:
            self.closing = True
            self.cond.notify_all()
        for run in (self.job, self.shot):
            if run:
                run.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)


def finite(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or abs(x) > 1e9:
        raise ValueError("expected a number")
    return float(x)


def inline_hashes(page):
    """The page's own script and style, for a policy that allows no others."""
    return tuple(
        "'sha256-%s'" % base64.b64encode(hashlib.sha256(re.search(b"<%s>(.*?)</%s>" % (t, t), page, re.S).group(1)).digest()).decode()
        for t in (b"script", b"style")
    )


# ---------------------------------------------------------------------------------------------
# --page: the view as one file, with the model in it. It holds the model, never the script.


def camera_aspect(glb):
    """Width over height of the first camera in a GLB, or 1.5."""
    try:
        n = int.from_bytes(glb[12:16], "little")
        return finite(json.loads(glb[20 : 20 + n].decode("utf-8"))["cameras"][0]["perspective"]["aspectRatio"])
    except (ValueError, KeyError, IndexError, TypeError):
        return 1.5


def standalone(page, name, state, model, picture):
    """bob-live.html with a build in it. Its policy lets it load nothing, so it works offline and
    reports to no one."""
    kept = {k: state[k] for k in ("parts", "hints", "render") if k in state}
    if "render" in kept:
        kept["render"] = dict(kept["render"], what=kept["render"]["what"].split(", ")[-1])
    data = {
        "state": dict(kept, name=name, status="ok", error=None),
        "model": base64.b64encode(gzip.compress(model, 9, mtime=0)).decode(),
        "picture": "data:image/png;base64," + base64.b64encode(picture).decode() if picture else None,
    }
    csp = "default-src 'none'; script-src %s; style-src %s; img-src data:; base-uri 'none'; form-action 'none'" % inline_hashes(page)
    head = '<meta charset="utf-8">\n<meta http-equiv="Content-Security-Policy" content="%s">' % csp
    # "<" is written as an escape, so no name in the data can end the element.
    body = '<script type="application/json" id="saved">%s</script>\n<script>' % json.dumps(data).replace("<", "\\u003c")
    for old, new in ((b'<meta charset="utf-8">', head), (b"<script>", body)):
        page = page.replace(old, new.encode("utf-8"), 1)
    return page


def write_page(preview, page, out, picture=True, stop=None):
    """Writes the page, or raises mcp.Cancelled and writes nothing once stop is set."""
    done = threading.Event()
    if stop:
        def until_stopped():
            while not done.is_set():
                if stop.is_set():  # again on the next round, for a bob that started just after
                    preview.close()
                done.wait(POLL)

        threading.Thread(target=until_stopped, daemon=True).start()
    try:
        data = page_data(preview, page, picture)
    finally:
        done.set()
    if stop and stop.is_set():
        raise mcp.Cancelled()
    with open(out, "wb") as f:
        f.write(data)
    return len(data)


def page_data(preview, page, picture):
    with open(preview.script, "r", encoding="utf-8", errors="replace") as f:
        src = f.read()
    preview.job = Run()
    preview.build(preview.job, src)
    if preview.closing:
        raise mcp.Cancelled()
    error = preview.state.get("error")
    if error:
        raise mcp.ToolError("\n".join(x for x in (error["message"], error["source"]) if x))
    if picture:
        preview.render({"aspect": camera_aspect(preview.model), "fine": True})
        with preview.cond:
            preview.cond.wait_for(lambda: preview.closing or preview.state["render"]["status"] != "busy")
        if preview.closing:
            raise mcp.Cancelled()
        if preview.state["render"]["status"] == "error":
            raise mcp.ToolError("the picture failed: " + preview.state["render"]["error"])
    name = os.path.splitext(os.path.basename(preview.script))[0]
    return standalone(page, name, preview.state, preview.model, preview.picture)


# ---------------------------------------------------------------------------------------------
# The web server. It knows five addresses and never turns a request into a file name.


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not mcp.WINDOWS  # on Windows this would let two servers share a port

    def __init__(self, addr, preview, page, key, hosts):
        super().__init__(addr, Handler)
        self.preview, self.page, self.key = preview, page, key
        port = self.server_address[1]
        self.hosts = {"%s:%d" % (h, port) for h in hosts} | {h for h in hosts if port == 80}  # browsers leave out :80
        self.csp = (
            "default-src 'none'; script-src %s; style-src %s; connect-src 'self'; img-src 'self'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'self' vscode-webview:" % inline_hashes(page)
        )

    def server_bind(self):  # HTTPServer looks up the host's name here, which can take seconds
        import socketserver

        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        pass  # a browser that went away


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "bob-live", ""
    timeout = 20

    def log_message(self, *a):
        pass

    def reply(self, code, kind, body, extra=()):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.headers_for_all()
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def headers_for_all(self):
        for k, v in (("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                     ("Cross-Origin-Resource-Policy", "same-origin"), ("Content-Security-Policy", self.server.csp)):
            self.send_header(k, v)

    def allowed(self, path, query):
        """Only this page, on an address we gave out, with the key when there is one."""
        host = (self.headers.get("Host") or "").lower()
        if host not in self.server.hosts:  # DNS rebinding: a foreign name that points here
            self.reply(421, "text/plain; charset=utf-8", "Open the exact link that bob-live printed.\n")
            return False
        origin, site = self.headers.get("Origin"), self.headers.get("Sec-Fetch-Site")
        opening = path == "/" and self.command != "POST"  # following a link from elsewhere is fine
        if (origin is not None and origin.lower() != "http://" + host) or (
            site not in (None, "same-origin", "none") and not opening
        ) or (self.command == "POST" and origin is None):
            self.reply(403, "text/plain; charset=utf-8", "Requests from other sites are refused.\n")
            return False
        given = (query.get("k") or [""])[0]
        if self.server.key and not hmac.compare_digest(given.encode("utf-8", "replace"), self.server.key.encode()):
            self.reply(403, "text/plain; charset=utf-8", "This link needs its key: open the full link that bob-live printed.\n")
            return False
        return True

    def do_GET(self):
        u = urlsplit(self.path)
        if not self.allowed(u.path, parse_qs(u.query)):
            return
        p = self.server.preview
        if u.path == "/":
            self.reply(200, "text/html; charset=utf-8", self.server.page)
        elif u.path == "/state":
            with p.cond:
                body = json.dumps(p.state)
            self.reply(200, "application/json", body)
        elif u.path == "/model.glb" and p.model:
            self.reply(200, "model/gltf-binary", p.model)
        elif u.path == "/render.png" and p.picture:
            self.reply(200, "image/png", p.picture)
        elif u.path == "/events" and self.command == "GET":
            self.events(p)
        else:
            self.reply(404, "text/plain; charset=utf-8", "Not found.\n")

    do_HEAD = do_GET

    def do_POST(self):
        u = urlsplit(self.path)
        if not self.allowed(u.path, parse_qs(u.query)):
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if u.path != "/render" or not 0 < n <= 4096:
                raise ValueError("not a render request")
            ask = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(ask, dict):
                raise ValueError("expected an object")
            self.server.preview.render(ask)
        except (ValueError, TypeError, KeyError) as e:
            self.reply(400, "text/plain; charset=utf-8", "%s\n" % e)
            return
        self.reply(202, "text/plain; charset=utf-8", "Rendering.\n")

    def events(self, p):
        """Server-sent events: the whole state each time it changes."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.headers_for_all()
        self.end_headers()
        self.close_connection = True
        sent = -1
        try:
            self.wfile.write(b"retry: 1000\n\n")
            while True:
                with p.cond:
                    p.cond.wait_for(lambda: p.closing or p.state["v"] != sent, 15)
                    if p.closing:
                        return
                    body = json.dumps(p.state) if p.state["v"] != sent else None
                    sent = p.state["v"]
                self.wfile.write(b": still here\n\n" if body is None else b"data: %s\n\n" % body.encode())
                self.wfile.flush()
        except OSError:
            pass


# ---------------------------------------------------------------------------------------------
# A QR code of the --lan link, for a phone's camera: version 3, error correction L, mask 0.


def qr(text):
    data = text.encode()
    if len(data) > 53:
        return None
    bits = "0100" + format(len(data), "08b") + "".join(format(b, "08b") for b in data) + "0000"
    bits += "0" * (-len(bits) % 8)
    words = [int(bits[i : i + 8], 2) for i in range(0, len(bits), 8)]
    words = (words + [0xEC, 0x11] * 28)[:55]
    exp, x = [], 1
    for _ in range(255):
        exp.append(x)
        x = x << 1 ^ (0x11D if x & 128 else 0)
    times = lambda a, b: exp[(exp.index(a) + exp.index(b)) % 255] if a and b else 0
    gen = [1]
    for i in range(15):
        gen = [a ^ times(b, exp[i]) for a, b in zip(gen + [0], [0] + gen)]
    rem = words + [0] * 15
    for i in range(55):
        lead = rem[i]
        for j, g in enumerate(gen):
            rem[i + j] ^= times(g, lead)
    stream = "".join(format(b, "08b") for b in words + rem[55:]) + "0" * 7
    n = 29
    grid = [[None] * n for _ in range(n)]

    def ring(cy, cx, radii, size):
        for y in range(cy - size, cy + size + 1):
            for x in range(cx - size, cx + size + 1):
                if 0 <= y < n and 0 <= x < n:
                    grid[y][x] = int(max(abs(y - cy), abs(x - cx)) in radii)

    for y, x in ((3, 3), (3, n - 4), (n - 4, 3)):
        ring(y, x, (0, 1, 3), 4)
    ring(22, 22, (0, 2), 2)
    for i in range(8, n - 8):
        grid[6][i] = grid[i][6] = 1 - i % 2
    fmt = "111011111000100"  # level L, mask 0
    a = [(8, i) for i in range(6)] + [(8, 7), (8, 8), (7, 8)] + [(5 - i, 8) for i in range(6)]
    b = [(n - 1 - i, 8) for i in range(7)] + [(8, n - 8 + i) for i in range(8)]
    for spots in (a, b):
        for (y, x), bit in zip(spots, fmt):
            grid[y][x] = int(bit)
    grid[n - 8][8] = 1
    k, up, x = 0, True, n - 1
    while x > 0:
        x -= x == 6
        for y in range(n - 1, -1, -1) if up else range(n):
            for c in (x, x - 1):
                if grid[y][c] is None:
                    grid[y][c] = int(stream[k]) ^ ((y + c) % 2 == 0)
                    k += 1
        up, x = not up, x - 2
    return grid


def qr_text(grid):
    n = len(grid)
    dark = lambda y, x: 0 <= y < n and 0 <= x < n and grid[y][x]
    chars = {(0, 0): "\u2588", (0, 1): "\u2580", (1, 0): "\u2584", (1, 1): " "}  # light on dark
    return "\n".join("  " + "".join(chars[dark(y, x), dark(y + 1, x)] for x in range(-2, n + 2)) for y in range(-2, n + 1, 2))


# ---------------------------------------------------------------------------------------------


def lan_address():
    """This computer's address on the network (nothing is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return None


def already_open(port, preview_id):
    """Whether the server on port is a bob-live showing the same script."""
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
        c.request("GET", "/state")
        r = c.getresponse()
        return r.status == 200 and json.loads(r.read(1 << 24)).get("id") == preview_id
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False


def window_apps():
    """Installed browsers that can show a page as a window of its own, without tabs or an address bar."""
    env, found = os.environ, []
    if mcp.WINDOWS:
        roots = [env.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        tails = ("Microsoft\\Edge\\Application\\msedge.exe", "Google\\Chrome\\Application\\chrome.exe",
                 "BraveSoftware\\Brave-Browser\\Application\\brave.exe")
        found = [os.path.join(r, t) for t in tails for r in roots if r]
    elif sys.platform == "darwin":
        found = [os.path.join(r, "%s.app/Contents/MacOS/%s" % (n, n)) for n in
                 ("Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium")
                 for r in ("/Applications", os.path.expanduser("~/Applications"))]
    else:
        if env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
            found = [shutil.which(n) for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
                                               "microsoft-edge", "microsoft-edge-stable", "brave-browser")]
        if "WSL_DISTRO_NAME" in env:
            found += ["/mnt/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
                      "/mnt/c/Program Files/Google/Chrome/Application/chrome.exe"]
    return [f for f in found if f and os.path.isfile(f)]


def open_window(link):
    """Show the link in a window of its own. False if no installed browser can."""
    for app in window_apps():
        try:
            p = subprocess.Popen([app, "--app=" + link, "--window-size=1280,860"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=not mcp.WINDOWS)
        except OSError:
            continue
        # A running browser takes the link over and this process ends at once with 0.
        try:
            if p.wait(0.8) == 0:
                return True
        except subprocess.TimeoutExpired:
            return True
    return False


def open_browser(link, tab=False):
    if not tab and open_window(link):
        return
    # Without a desktop, webbrowser may start a text browser in this terminal.
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        if not shutil.which("wslview") or "WSL_DISTRO_NAME" not in os.environ:
            return
        subprocess.Popen(["wslview", link], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    try:
        webbrowser.open(link)
    except Exception:
        pass


class Flag:
    """Set by a signal handler, where threading.Event could deadlock."""

    on = False

    def set(self):
        self.on = True

    def is_set(self):
        return self.on

    def wait(self, seconds):
        time.sleep(seconds)


def main():
    ap = argparse.ArgumentParser(prog="bob-live", description="Live 3D preview of a Bob script in a window or browser.")
    ap.add_argument("script", help="the .pipe file to watch")
    ap.add_argument("--lan", action="store_true", help="let phones and tablets on this network open it, with a key in the link")
    ap.add_argument("--fast", action="store_true", help="draw the pictures as a game does, without ray tracing")
    ap.add_argument("--port", type=int, help="port to use (default %d, or a free one)" % PORT)
    ap.add_argument("--cwd", default=".", help="folder that relative paths in the script start from (default: this one)")
    ap.add_argument("--no-open", action="store_true", help="do not open a window")
    ap.add_argument("--tab", action="store_true", help="open a browser tab instead of a window of its own")
    ap.add_argument("--json", action="store_true", help="print one JSON line with the link")
    ap.add_argument("--page", metavar="FILE.html", help="write the view as one HTML file that opens anywhere, then stop")
    ap.add_argument("--no-picture", action="store_true", help="with --page: leave out the path traced picture")
    ap.add_argument("--stdin", action="store_true", help="stop when standard input closes (for programs that start this one)")
    a = ap.parse_args()
    if not os.path.isfile(a.script):
        ap.error("%s: no such file" % a.script)
    if a.page and not a.page.lower().endswith((".html", ".htm")):
        ap.error("--page writes a web page: give it a name ending in .html")
    if not os.path.isdir(a.cwd):
        ap.error("%s: no such folder" % a.cwd)
    try:
        with open(os.path.join(HERE, "bob-live.html"), "rb") as f:
            page = f.read()
    except OSError:
        sys.exit("bob-live needs bob-live.html beside it. Run Bob's installer again.")

    stop = Flag()
    for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: stop.set())
    preview = Preview(a.script, a.cwd)
    preview.fast = a.fast
    try:
        if a.page:
            try:
                size = write_page(preview, page, a.page, not a.no_picture, stop)
            except mcp.Cancelled:
                sys.exit("stopped: no page was written")
            except (mcp.ToolError, OSError) as e:
                sys.exit("no page was written: %s" % e)
            print(json.dumps({"page": os.path.abspath(a.page), "bytes": size}) if a.json else "%s, %.1f MB" % (a.page, size / 1e6))
            return
        ip = lan_address() if a.lan else None
        # 12 letters and digits that are easy to type on a phone: 59 random bits.
        key = "".join(secrets.choice("abcdefghijkmnpqrstuvwxyz23456789") for _ in range(12)) if a.lan else ""
        hosts = ["127.0.0.1", "localhost"] + ([ip] if ip else [])
        server = None
        for port in [a.port] if a.port is not None else [PORT, 0]:
            try:
                server = Server(("0.0.0.0" if a.lan else "127.0.0.1", port), preview, page, key, hosts)
                break
            except (OSError, OverflowError) as e:
                if port and not a.lan and already_open(port, preview.id):
                    link = "http://127.0.0.1:%d/" % port
                    print(json.dumps({"url": link, "already_open": True}) if a.json else "Already open: " + link, flush=True)
                    if not a.no_open:
                        open_browser(link, a.tab)
                    return
                if a.port is not None:
                    sys.exit("cannot use port %d: %s" % (port, e))
        tail = ":%d/%s" % (server.server_address[1], "?k=" + key if key else "")
        link = "http://127.0.0.1" + tail
        lan = "http://" + ip + tail if ip else None
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
        if a.stdin:
            def until_closed():
                try:
                    while os.read(0, 1024):
                        pass
                except OSError:
                    pass
                stop.set()

            threading.Thread(target=until_closed, daemon=True).start()
        if a.json:
            print(json.dumps(dict({"url": link}, **({"lan": lan} if lan else {}))), flush=True)
        else:
            print("Bob live: %s\n  this computer: %s" % (preview.state["name"], link))
            if lan:
                print("  this network:  %s\n  Anyone with that link can watch until you stop. Scan it with a phone:" % lan)
                grid = qr(lan)
                try:
                    print(qr_text(grid) if grid else "")
                except UnicodeEncodeError:  # an old Windows console
                    pass
            elif a.lan:
                print("  No network address was found, so only this computer can open it.")
            print("  Save the script to update the view. Ctrl+C stops.", flush=True)
        if not a.no_open:
            open_browser(link, a.tab)
        preview.watch(stop)
        server.shutdown()
        server.server_close()
    finally:
        preview.close()


if __name__ == "__main__":
    main()
