#!/usr/bin/env python3
"""Tests the live preview (tools/live) as a browser and a stranger on the network would use it.

  python3 bench/test_live.py        # uses $BOB, else bob on PATH, bazel-bin or dist

The page itself is tested too when node can load Playwright and its Chromium; without them that
part is skipped. Python standard library only."""

import http.client
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / "tools" / "live" / "bob-live.py"


def find_bob():
    for b in (os.environ.get("BOB"), shutil.which("bob"), ROOT / "bazel-bin" / "bob", ROOT / "dist" / "bob-linux-x86_64"):
        if b and os.path.isfile(b):
            return os.path.abspath(b)
    sys.exit("no bob found: set BOB")


BOB = find_bob()
WINDOWS = os.name == "nt"
ONE = 'box1 = box(1) | mat("steel")\n'
TWO = ONE + "ball = sphere(0.5, at=(2, 0, 0))\n"


def module():
    spec = importlib.util.spec_from_file_location("bob_live", LIVE)
    mod = importlib.util.module_from_spec(spec)
    old, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    spec.loader.exec_module(mod)
    sys.dont_write_bytecode = old
    return mod


def glb(doc, chunks):
    """A GLB from a document whose accessors name their data in chunks."""
    data, views = b"", []
    for c in chunks:
        views.append({"buffer": 0, "byteOffset": len(data), "byteLength": len(c)})
        data += c + b"\0" * (-len(c) % 4)
    doc = dict(doc, asset={"version": "2.0"}, bufferViews=views, buffers=[{"byteLength": len(data)}])
    text = json.dumps(doc).encode()
    text += b" " * (-len(text) % 4)
    size = 12 + 8 + len(text) + 8 + len(data)
    return struct.pack("<4sIIII", b"glTF", 2, size, len(text), 0x4E4F534A) + text + struct.pack("<II", len(data), 0x004E4942) + data


def skinned_glb():
    """A 2 m post with two joints that bends 90 degrees at half height in 1 s, a box that slides
    2 m in x in 2 s (cubic, then a step), and a row of three instanced boxes and two with only rotations."""
    f = lambda *v: struct.pack("<%df" % len(v), *v)
    ring = [(0.2 * math.cos(a * math.pi / 4), 0.2 * math.sin(a * math.pi / 4)) for a in range(8)]
    pos, nor, joints, weights, idx = [], [], [], [], []
    for k in range(9):
        y = k * 0.25
        w = min(1.0, max(0.0, (y - 0.75) / 0.5))
        for x, z in ring:
            pos += [x, y, z]
            nor += [x * 5, 0, z * 5]
            joints += [0, 1, 0, 0]
            weights += [1 - w, w, 0, 0]
    for k in range(8):
        for a in range(8):
            p, q = k * 8 + a, k * 8 + (a + 1) % 8
            idx += [p, p + 8, q, q, p + 8, q + 8]
    cp = [c for i in range(8) for c in ((i & 1) * 0.4 - 0.2, (i >> 1 & 1) * 0.4, (i >> 2) * 0.4 - 0.2)]
    ci = [0, 2, 1, 1, 2, 3, 4, 5, 6, 5, 7, 6, 0, 1, 4, 1, 5, 4, 2, 6, 3, 3, 6, 7, 0, 4, 2, 2, 4, 6, 1, 3, 5, 3, 7, 5]
    ident = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    chunks, acc = [], []

    def add(data, comp, kind, n, **kw):
        chunks.append(data)
        acc.append(dict({"bufferView": len(chunks) - 1, "componentType": comp, "type": kind, "count": n}, **kw))
        return len(acc) - 1

    P = add(f(*pos), 5126, "VEC3", 72, min=[-0.2, 0, -0.2], max=[0.2, 2, 0.2])
    N = add(f(*nor), 5126, "VEC3", 72)
    J = add(bytes(joints), 5121, "VEC4", 72)
    W = add(f(*weights), 5126, "VEC4", 72)
    I = add(struct.pack("<%dH" % len(idx), *idx), 5123, "SCALAR", len(idx))
    IB = add(f(*ident, *(ident[:13] + [-1.0, 0, 1])), 5126, "MAT4", 2)
    CP = add(f(*cp), 5126, "VEC3", 8, min=[-0.2, 0, -0.2], max=[0.2, 0.4, 0.2])
    CI = add(struct.pack("<36H", *ci), 5123, "SCALAR", 36)
    T = add(f(0, 1), 5126, "SCALAR", 2, min=[0], max=[1])
    h = math.sqrt(0.5)
    R = add(f(0, 0, 0, 1, 0, 0, -h, h), 5126, "VEC4", 2)
    T2 = add(f(0, 2), 5126, "SCALAR", 2, min=[0], max=[2])
    C = add(f(0, 0, 0, -1, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0), 5126, "VEC3", 6)
    TI = add(f(-1, 0, 2, 0, 0, 2, 1, 0, 2), 5126, "VEC3", 3)
    return glb({
        "extensionsUsed": ["EXT_mesh_gpu_instancing"],
        "scene": 0, "scenes": [{"nodes": [0, 1, 3, 4, 5]}],
        "nodes": [{"name": "post", "mesh": 0, "skin": 0}, {"name": "root", "children": [2]}, {"name": "bend", "translation": [0, 1, 0]},
                  {"name": "slider", "mesh": 1, "translation": [-1, 0, 0]},
                  {"name": "row", "mesh": 1, "extensions": {"EXT_mesh_gpu_instancing": {"attributes": {"TRANSLATION": TI}}}},
                  {"name": "pair", "mesh": 1, "translation": [1, 1, 0],
                   "extensions": {"EXT_mesh_gpu_instancing": {"attributes": {"ROTATION": R}}}}],
        "skins": [{"joints": [1, 2], "inverseBindMatrices": IB}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": P, "NORMAL": N, "JOINTS_0": J, "WEIGHTS_0": W}, "indices": I, "material": 0}]},
                   {"primitives": [{"attributes": {"POSITION": CP}, "indices": CI, "material": 1}]}],
        "materials": [{"name": "red", "pbrMetallicRoughness": {"baseColorFactor": [0.6, 0.1, 0.08, 1], "metallicFactor": 0, "roughnessFactor": 0.5}},
                      {"name": "clear", "alphaMode": "BLEND", "pbrMetallicRoughness": {"baseColorFactor": [0.1, 0.3, 0.7, 0.6], "metallicFactor": 0}}],
        "animations": [{"name": "wave", "samplers": [{"input": T, "output": R}, {"input": T2, "output": C, "interpolation": "CUBICSPLINE"}],
                        "channels": [{"sampler": 0, "target": {"node": 2, "path": "rotation"}},
                                     {"sampler": 1, "target": {"node": 3, "path": "translation"}}]}],
        "accessors": acc,
    }, chunks)


class Live:
    """A running bob-live on a script in its own folder."""

    def __init__(self, text=ONE, *flags, bob=BOB, stdin=False):
        self.dir = tempfile.mkdtemp(prefix="live-test-")
        self.temp = os.path.join(self.dir, "tmp")
        os.mkdir(self.temp)
        self.script = os.path.join(self.dir, "part.pipe")
        self.save(text)
        env = dict(os.environ, BOB=bob, TMPDIR=self.temp, TEMP=self.temp, TMP=self.temp, HOME=self.temp)
        self.p = subprocess.Popen(
            [sys.executable, str(LIVE), self.script, "--json", "--no-open", *(["--port", "0"] if "--port" not in flags else []), *flags]
            + (["--stdin"] if stdin or WINDOWS else []),
            cwd=self.dir, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            line = self.p.stdout.readline()
            self.info = json.loads(line) if line else {}
            self.url = self.info.get("url", "")
            self.port = int(self.url.split(":")[2].split("/")[0]) if self.url else 0
            self.key = self.url.partition("?k=")[2]
        except BaseException:
            try:
                self.p.kill()
            except Exception:
                pass
            try:
                self.stop()
            except Exception:
                pass
            raise

    def save(self, text):
        with open(self.script, "w") as f:
            f.write(text)

    def ask(self, path, method="GET", body=None, host=None, key=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        key = self.key if key is None else key
        path += ("&" if "?" in path else "?") + "k=" + key if key else ""
        c.putrequest(method, path, skip_host=True)
        c.putheader("Host", host or "127.0.0.1:%d" % self.port)
        for k, v in headers.items():
            c.putheader(k.replace("_", "-"), v)
        if body is not None:
            body = json.dumps(body).encode()
            c.putheader("Content-Length", str(len(body)))
        c.endheaders(body)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, r.headers, data

    def state(self):
        return json.loads(self.ask("/state")[2])

    def until(self, test, seconds=20):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            s = self.state()
            if test(s):
                return s
            time.sleep(0.02)
        raise AssertionError("timed out in state %s" % s)

    def stop(self, sig=signal.SIGINT):
        if self.p.poll() is None:
            # Windows has only Ctrl+C for a whole console, and an end without cleaning up.
            self.p.stdin.close() if WINDOWS else self.p.send_signal(sig)
        try:
            code = self.p.wait(10)
        finally:
            if self.p.poll() is None:
                self.p.kill()
        for f in (self.p.stdin, self.p.stdout, self.p.stderr):
            f.close()
        left = [p.name for p in Path(self.temp).rglob("bob-live-*")]
        # Windows keeps the folder of a program until it is quite gone, a moment after its end.
        end = time.monotonic() + 5
        while True:
            try:
                shutil.rmtree(self.dir)
                return code, left
            except PermissionError:
                if not WINDOWS or time.monotonic() > end:
                    raise
            time.sleep(0.05)


class Case(unittest.TestCase):
    def live(self, *a, **k):
        v = Live(*a, **k)
        self.addCleanup(lambda: os.path.exists(v.dir) and v.stop())
        return v


class Updates(Case):
    def test_page_model_and_updates(self):
        v = self.live(TWO)
        s = v.until(lambda s: s["status"] == "ok")
        self.assertEqual(list(s["parts"]), ["box1", "ball"])
        code, head, page = v.ask("/")
        self.assertEqual((code, head["Content-Type"]), (200, "text/html; charset=utf-8"))
        self.assertIn(b"<title>Bob", page)
        self.assertNotRegex(page, rb"(src|href)=.https?:")
        code, head, data = v.ask("/model.glb")
        self.assertEqual((code, data[:4], struct.unpack("<I", data[8:12])[0]), (200, b"glTF", len(data)))
        t = time.monotonic()
        v.save(TWO + "third = cyl(0.2, 1, at=(0, 2, 0))\n")
        s = v.until(lambda s: s["rev"] == 2)
        print("  save to new model: %d ms" % ((time.monotonic() - t) * 1000))
        self.assertIn("third", s["parts"])
        self.assertIn(b'"third"', v.ask("/model.glb")[2])

    def test_error_keeps_last_model(self):
        v = self.live(ONE)
        v.until(lambda s: s["rev"] == 1)
        good = v.ask("/model.glb")[2]
        v.save(ONE + "bad = boxx(1)\n")
        s = v.until(lambda s: s["status"] == "error")
        self.assertIn("did you mean 'box'", s["error"]["message"])
        self.assertEqual(s["error"]["source"], "2  bad = boxx(1)\n         ^")
        self.assertEqual((s["rev"], v.ask("/model.glb")[2]), (1, good))
        v.save(ONE)  # going back to the good text clears the error
        v.until(lambda s: s["status"] == "ok" and not s["error"])

    def test_first_script_broken_then_fixed(self):
        v = self.live("a = box(\n")
        s = v.until(lambda s: s["status"] == "error")
        self.assertEqual((s["rev"], v.ask("/model.glb")[0]), (0, 404))
        v.save(ONE)
        v.until(lambda s: s["rev"] == 1)

    def test_replaced_file_and_loaded_file(self):
        tri = "v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 %d\nf 1 3 2\nf 1 2 4\nf 2 3 4\nf 3 1 4\n"
        v = self.live('m = load("m.obj")\n')
        v.until(lambda s: s["status"] == "error")
        mesh = os.path.join(v.dir, "m.obj")
        with open(mesh, "w") as f:
            f.write(tri % 1)
        v.until(lambda s: s["rev"] == 1)
        with open(mesh, "w") as f:
            f.write(tri % 22)
        v.until(lambda s: s["rev"] == 2)
        new = v.script + "~"  # as many editors save: write another file, then rename it
        with open(new, "w") as f:
            f.write(TWO)
        os.replace(new, v.script)
        self.assertIn("ball", v.until(lambda s: s["rev"] == 3)["parts"])
        os.utime(v.script)
        time.sleep(0.4)
        self.assertEqual(v.state()["rev"], 3, "the same text again is not a change")
        os.remove(v.script)
        self.assertIn("not there", v.until(lambda s: s["status"] == "error")["error"]["message"])

    def test_loaded_glb_rebuilds_on_save(self):
        v = self.live('m = load("m.glb")\n')
        v.until(lambda s: s["status"] == "error")
        mesh = os.path.join(v.dir, "m.glb")
        subprocess.run([BOB, "eval", "-", "--out", mesh], input="p = box(1)\n", text=True, check=True, capture_output=True)
        v.until(lambda s: s["rev"] == 1)
        subprocess.run([BOB, "eval", "-", "--out", mesh], input="p = sphere(1)\n", text=True, check=True, capture_output=True)
        self.assertGreater(v.until(lambda s: s["rev"] == 2)["parts"]["m"]["faces"], 12)

    @unittest.skipIf(os.name == "nt", "needs a shell script as bob")
    def test_slow_save_is_one_update(self):
        v = self.live(TWO)
        first = v.until(lambda s: s["status"] == "ok")
        v.save("")
        time.sleep(0.6)
        v.save(TWO + "c = cyl(1, 1)\n")
        s = v.until(lambda s: s["status"] == "ok" and s["rev"] > first["rev"])
        self.assertEqual((s["rev"], "c" in s["parts"]), (first["rev"] + 1, True))
        v.save("")  # one that stays empty shows as such
        self.assertEqual(v.until(lambda s: s["status"] == "ok" and s["rev"] > first["rev"] + 1)["parts"], {})

    def test_new_save_stops_a_running_build(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        slow = os.path.join(d, "slow.py" if WINDOWS else "bob")
        with open(slow, "w") as f:
            f.write('#!%s\nimport os, sys, time\nsrc = sys.stdin.read()\n'
                    'if "slow" in src:\n    open(%r, "w").write(str(os.getpid())); time.sleep(60)\n'
                    'import subprocess\nsys.exit(subprocess.run([%r] + sys.argv[1:], input=src, text=True).returncode)\n'
                    % (sys.executable, d + "/pid", BOB))
        os.chmod(slow, 0o755)
        if WINDOWS:
            Path(d, "bob.cmd").write_text('@"%s" "%s" %%*\n' % (sys.executable, slow))
            slow = os.path.join(d, "bob.cmd")
        v = self.live(ONE, bob=slow)
        v.until(lambda s: s["rev"] == 1)
        v.save("# slow\n" + ONE)
        v.until(lambda s: s["status"] == "building")
        while not os.path.exists(d + "/pid") or not Path(d, "pid").read_text():
            time.sleep(0.02)
        pid = int(Path(d, "pid").read_text())
        v.save(TWO)
        self.assertIn("ball", v.until(lambda s: s["rev"] == 2, 10)["parts"])
        self.gone(pid)
        os.remove(d + "/pid")
        v.save("# slow again\n" + ONE)
        while not os.path.exists(d + "/pid") or not Path(d, "pid").read_text():
            time.sleep(0.02)
        pid = int(Path(d, "pid").read_text())
        self.assertEqual(v.stop(signal.SIGTERM), (0, []), "stopping in the middle of a build")
        self.gone(pid)

    def gone(self, pid):
        for _ in range(100):
            if WINDOWS:
                if str(pid) not in subprocess.run(["tasklist"], stdin=subprocess.PIPE, capture_output=True, text=True).stdout.split():
                    return
                continue
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.03)
        self.fail("bob process %d is still running" % pid)

    def test_render(self):
        v = self.live(TWO)
        v.until(lambda s: s["rev"] == 1)
        ok = {"Origin": "http://127.0.0.1:%d" % v.port}
        view = {"at": [4, -4, 3], "look": [1, 0, 0], "fov": 40}
        self.assertEqual(v.ask("/render", "POST", {"view": view, "aspect": 1.5}, **ok)[0], 202)
        s = v.until(lambda s: s.get("render", {}).get("n") == 1, 50)
        self.assertIn("this view, 560 x 373", s["render"]["what"])
        png = v.ask("/render.png")[2]
        self.assertEqual((png[:4], struct.unpack(">II", png[16:24])), (b"\x89PNG", (560, 373)))
        with open(v.script) as f:
            self.assertEqual(f.read(), TWO, "the user's script is not touched")
        for bad in ({"view": {"at": ["1)", 0, 0], "look": [0, 0, 0], "fov": 40}}, {"view": {"at": [1, 2]}}, {"view": 3}, {"aspect": "x"}, []):
            self.assertEqual(v.ask("/render", "POST", bad, **ok)[0], 400, bad)

    def test_shutdown(self):
        for how in ("stdin",) if WINDOWS else ("SIGINT", "SIGTERM", "stdin"):
            v = self.live(TWO, stdin=how == "stdin")
            v.until(lambda s: s["rev"] == 1)
            c = http.client.HTTPConnection("127.0.0.1", v.port, timeout=10)
            c.request("GET", "/events")
            self.assertIn(b"retry", c.getresponse().read(10))
            if how == "stdin":
                v.p.stdin.close()
                self.assertEqual(v.p.wait(10), 0)
            self.assertEqual(v.stop(getattr(signal, how, signal.SIGINT)), (0, []), how)
            c.close()

    def test_starter_gone(self):
        """A program that started a preview with --stdin and died leaves neither the preview nor an open pipe."""
        v = self.live(ONE)
        v.until(lambda s: s["rev"] == 1)
        start = ("import os, subprocess, sys\np = subprocess.Popen(sys.argv[1:], stdin=-1, stdout=-1, stderr=-1)\n"
                 "sys.stdout.write(p.stdout.readline().decode())\nsys.stdout.flush()\nos._exit(0)\n")
        r = subprocess.run([sys.executable, "-c", start, sys.executable, str(LIVE), v.script, "--json", "--no-open", "--port", "0", "--stdin"],
                           env=dict(os.environ, BOB=BOB), stdin=subprocess.PIPE, capture_output=True, text=True, timeout=20)
        v.port = int(json.loads(r.stdout)["url"].split(":")[2].strip("/"))
        end = time.monotonic() + 10
        while time.monotonic() < end:
            try:
                v.state()
            except (OSError, http.client.HTTPException):
                return
            time.sleep(0.05)
        self.fail("the preview is still there")

    def test_second_start_finds_the_first(self):
        v = self.live(ONE)
        v.until(lambda s: s["rev"] == 1)
        out = subprocess.run([sys.executable, str(LIVE), v.script, "--json", "--no-open", "--port", str(v.port)],
                             cwd=v.dir, env=dict(os.environ, BOB=BOB), stdin=subprocess.PIPE, capture_output=True, text=True, timeout=20)
        self.assertEqual((out.returncode, json.loads(out.stdout)), (0, {"url": v.url, "already_open": True}))


class Access(Case):
    def test_only_five_addresses(self):
        v = self.live(ONE)
        v.until(lambda s: s["rev"] == 1)
        for p in ("/part.pipe", "/../part.pipe", "/..%2fpart.pipe", "/%2e%2e/%2e%2e/etc/passwd", "//etc/passwd", "/etc/passwd",
                  "/model.glb/../../part.pipe", "/bob-live.py", "/model.glb%00", "/state/", "/."):
            code, _, data = v.ask(p)
            self.assertEqual((code, data), (404, b"Not found.\n"), p)
        self.assertNotIn(v.dir, json.dumps(v.state()), "the page is not told where files are")

    def test_other_sites_are_refused(self):
        v = self.live(ONE)
        v.until(lambda s: s["rev"] == 1)
        for host in ("evil.example", "evil.example:%d" % v.port, "127.0.0.1", "127.0.0.1:1", "192.168.1.5:%d" % v.port):
            self.assertEqual(v.ask("/", host=host)[0], 421, host)
        self.assertEqual(v.ask("/state", host="localhost:%d" % v.port)[0], 200)
        self.assertEqual(v.ask("/state", Origin="http://evil.example")[0], 403)
        self.assertEqual(v.ask("/state", Origin="null")[0], 403)
        for p in ("/state", "/model.glb", "/events", "/render.png"):
            self.assertEqual(v.ask(p, Sec_Fetch_Site="cross-site")[0], 403, p)
        self.assertEqual(v.ask("/", Sec_Fetch_Site="cross-site")[0], 200, "a link in a chat may open the page")
        for h in ({}, {"Origin": "http://evil.example"}, {"Origin": "https://127.0.0.1:%d" % v.port}):
            self.assertEqual(v.ask("/render", "POST", {}, **h)[0], 403, h)
        head = v.ask("/")[1]
        self.assertNotIn("Access-Control-Allow-Origin", head)
        self.assertIn("default-src 'none'", head["Content-Security-Policy"])
        self.assertEqual(head["Cross-Origin-Resource-Policy"], "same-origin")

    def test_lan_needs_the_key(self):
        v = self.live(ONE, "--lan")
        self.assertRegex(v.key, r"^[a-z2-9]{12}$")
        v.until(lambda s: s["rev"] == 1)
        for p in ("/", "/state", "/model.glb", "/events", "/render.png", "/x"):
            for key in ("wrong", v.key[:-1], v.key + "a", "%ff"):
                self.assertEqual(v.ask(p, key=key)[0], 403, p)
        keyless = http.client.HTTPConnection("127.0.0.1", v.port, timeout=10)
        keyless.request("GET", "/")
        self.assertEqual(keyless.getresponse().status, 403)
        keyless.close()
        lan = v.info.get("lan")
        if lan:
            self.assertTrue(lan.endswith("?k=" + v.key))
            self.assertEqual(v.ask("/", host=lan.split("/")[2])[0], 200)
        other = self.live(ONE, "--lan")
        self.assertNotEqual(v.key, other.key)

    def test_port_80_is_left_out_of_the_host(self):
        m = module()

        class Fake(m.Server):  # port 80 without the right to use it
            port = 80

            def server_bind(self):
                self.server_address = ("127.0.0.1", self.port)

            server_activate = lambda self: None

        page = b"<script></script><style></style>"
        for port, bare in ((80, True), (8420, False)):
            Fake.port = port
            s = Fake(("127.0.0.1", port), None, page, "", ["127.0.0.1", "localhost"])
            s.server_close()
            self.assertIn("localhost:%d" % port, s.hosts)
            self.assertEqual("localhost" in s.hosts and "127.0.0.1" in s.hosts, bare)

    def test_not_reachable_from_the_network_by_default(self):
        v = self.live(ONE)
        ip = module().lan_address()
        if not ip or ip.startswith("127."):
            self.skipTest("this machine has no network address")
        c = http.client.HTTPConnection(ip, v.port, timeout=3)
        self.addCleanup(c.close)
        with self.assertRaises(OSError):
            c.connect()


@unittest.skipIf(os.name == "nt", "shell scripts")
class Installed(unittest.TestCase):
    def test_commands_work_through_links(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            for sub in ("bin", "a b", "tools"):
                os.mkdir(os.path.join(d, sub))
            # Stand-ins for docker and python3 that say what they were given.
            for name in ("docker", "python3"):
                p = Path(d, "tools", name)
                p.write_text('#!/bin/sh\necho "$@"\n')
                p.chmod(0o755)
            env = dict(os.environ, PATH=os.path.join(d, "tools") + ":" + os.environ["PATH"], HOME=d)
            env.pop("BOB", None)
            text = (ROOT / "tools" / "install.sh").read_text()
            for name, want in (("bob", "-v %s/bin/bob-linux-x86_64:" % d), ("bob-live", d + "/bin/bob-live.py x.pipe")):
                shim = Path(d, "bin", name)
                shim.write_text(text.split('cat >"$BIN/%s" <<\'SHIM\'\n' % name)[1].split("\nSHIM\n")[0] + "\n")
                shim.chmod(0o755)
                os.symlink(shim, os.path.join(d, "a b", name))  # a full path, then one from the link's folder
                os.symlink(os.path.join("a b", name), os.path.join(d, name + "2"))
                for path in (shim, os.path.join(d, "a b", name), os.path.join(d, name + "2")):
                    r = subprocess.run([path, "x.pipe"], env=env, cwd="/", capture_output=True, text=True, timeout=20)
                    self.assertIn(want, r.stdout, (path, r.stderr))

    def test_piped_install_runs_to_the_end(self):
        with tempfile.TemporaryDirectory() as d:
            bin, tools = Path(d, "bin"), Path(d, "tools")
            bin.mkdir(), tools.mkdir()
            dummy = Path(d, "bob")
            dummy.write_text("dummy\n")
            for name, script in (("uname", '#!/bin/sh\ncase "$1" in -s) echo Darwin ;; -m) echo arm64 ;; esac\n'),
                                 ("docker", '#!/bin/sh\ncat >/dev/null\necho "bob 0"\n')):
                p = tools / name
                p.write_text(script)
                p.chmod(0o755)
            env = dict(os.environ, PATH=str(tools) + ":" + os.environ["PATH"], HOME=d,
                       BOB_DIR=str(bin), BOB_SKILL_DIR=str(Path(d, "skill")), BOB_NATIVE="0",
                       BOB_URL=dummy.as_uri(), BOB_DIST_URL=dummy.as_uri(),
                       BOB_SKILL_URL=(ROOT / "skills" / "bob" / "SKILL.md").as_uri(),
                       BOB_MCP_URL=(ROOT / "tools" / "mcp" / "bob-mcp.py").as_uri(),
                       BOB_LIVE_URL=(ROOT / "tools" / "live").as_uri())
            text = (ROOT / "tools" / "install.sh").read_text()
            # bash, not sh: dash on Linux reads 8 KB ahead, which would hide the bug
            r = subprocess.run(["bash"], input=text, env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("installed in", r.stdout)
            for name in ("bob", "bob-mcp.py", "bob-live"):
                self.assertTrue((bin / name).exists(), name)


class Reading(unittest.TestCase):
    def test_hints(self):
        h = module().hints(
            'units("mm")  # world(strength=9)\nworld(top="#ffffff", horizon=(0,0,0), strength=0.5, sun=(x, 1, 2))\n'
            'render(size=(640, 480), exposure=-1, tonemap="agx", ground=false)\nb = box(1) # render(exposure=4)\n')
        self.assertEqual(h, {"unit": "mm", "world": {"top": [1, 1, 1], "horizon": [0, 0, 0], "strength": 0.5}, "exposure": -1, "tone": 1, "floor": False})
        self.assertEqual(module().hints("render(exposure=t)\nworld(top=c)\n"), {"world": {}})

    def test_excerpt(self):
        ex = module().excerpt
        self.assertEqual(ex("a\nbcd\n", "line 2 col 3: no"), "2  bcd\n     ^")
        self.assertEqual(ex("a\n", "line 9 col 3: no"), "")
        self.assertLess(len(ex("x" * 5000, "line 1 col 4000: no")), 220)

    def test_qr(self):
        g = module().qr("http://192.168.1.20:8420/?k=abcdefghjkmn")
        self.assertEqual({len(r) for r in g} | {len(g)}, {29})
        self.assertIsNone(module().qr("x" * 54))


class Browser(Case):
    """The page in a real browser, with bench/live_view.js."""

    def test_page(self):
        node = shutil.which("node")
        if not node or subprocess.run([node, "-e", "require('playwright')"], capture_output=True).returncode:
            self.skipTest("needs node with Playwright")
        v = self.live(TWO + 'light("area", at=(-3,-4,5), look=(0,0,0), power=900, size=3)\ncamera((5,-6,4), (1,0,0), fov=35)\n')
        with open(os.path.join(v.dir, "skin.glb"), "wb") as f:
            f.write(skinned_glb())
        r = subprocess.run([node, str(ROOT / "bench" / "live_view.js"), v.url, v.script, os.path.join(v.dir, "skin.glb"),
                            os.environ.get("LIVE_SHOTS", "")], capture_output=True, text=True, timeout=120)
        print("  " + r.stdout.strip().replace("\n", "\n  "))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


@unittest.skipIf(WINDOWS, "uses shell scripts")
class Window(unittest.TestCase):
    def test_app_window_and_fallback(self):
        spec = importlib.util.spec_from_file_location("bob_live_w", LIVE)
        live = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(live)
        with tempfile.TemporaryDirectory() as d:
            log, app, bad = Path(d, "log"), Path(d, "app"), Path(d, "bad")
            app.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > ' + str(log) + "\n")
            bad.write_text("#!/bin/sh\nexit 3\n")
            app.chmod(0o755), bad.chmod(0o755)
            live.window_apps = lambda: [str(bad), str(app)]  # one that fails is passed over
            self.assertTrue(live.open_window("http://127.0.0.1:1/"))
            self.assertIn("--app=http://127.0.0.1:1/", log.read_text().split("\n"))
            live.window_apps = lambda: [str(bad)]
            self.assertFalse(live.open_window("http://127.0.0.1:1/"))

if __name__ == "__main__":
    unittest.main(verbosity=1)
