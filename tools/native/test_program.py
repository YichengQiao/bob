#!/usr/bin/env python3
"""What differs between systems: names of files, line ends, encodings, patterns, pipes, Ctrl+C.

    BOB=target/bob-windows-x86_64.exe python3 tools/native/test_program.py"""
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time
import unittest

BOB = os.path.abspath(os.environ.get("BOB", "bazel-bin/bob"))
WINDOWS = os.name == "nt"
TWO = "a = box(1)\r\nb = sphere(0.4, at=(0, 0, 1))\r\n"


class Program(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(prefix="bob test \u00fc ")
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def bob(self, *args, data=b"", ok=True):
        r = subprocess.run([BOB, *map(str, args)], input=data, cwd=self.dir, capture_output=True, timeout=120)
        out, err = r.stdout.decode(), r.stderr.decode()
        self.assertEqual(r.returncode, 0 if ok else 1, (args, out, err))
        return out + err

    def script(self, name, text=TWO, encoding="utf-8"):
        p = self.dir / name
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(text.encode(encoding))
        return p

    def test_names(self):
        p = self.script("My Parts/St\u00fcck \u65e5\u672c.pipe")
        out = self.dir / "My Parts" / "\u00e9 1.glb"
        for path, to in ((p, out), (p.relative_to(self.dir), out.relative_to(self.dir))):
            self.bob("eval", path, "--out", to)
            self.assertEqual(out.read_bytes()[:4], b"glTF")
            out.unlink()
        (self.dir / "o").mkdir()
        self.bob("eval", "--out-dir", "o", p.relative_to(self.dir))
        self.assertEqual(os.listdir(self.dir / "o"), ["St\u00fcck \u65e5\u672c.glb"])

    @unittest.skipIf(WINDOWS, "the Unix build compares file identities")
    def test_batch_linked_outputs(self):
        # Different spellings can refer to the same file even after canonicalization.
        self.script("a.pipe", "a = box(1)")
        self.script("b.pipe", "b = box(2)")
        self.bob("eval", "a.pipe", "--out", "a.glb")
        first = self.dir / "a.glb"
        expected = first.read_bytes()
        try:
            os.link(first, self.dir / "b.glb")
        except OSError as e:
            self.skipTest(f"cannot create a hard link here: {e}")
        report = self.bob("eval", "--out-dir", ".", "a.pipe", "b.pipe", ok=False)
        self.assertIn("batch already wrote", report)
        self.assertEqual(first.read_bytes(), expected)

    def test_picture(self):
        self.script("a.pipe")
        self.bob("eval", "a.pipe", "--render", "a b.png", "--size", "64x48", "--spp", "4")
        self.assertEqual((self.dir / "a b.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_encodings(self):
        want = self.bob("eval", self.script("a.pipe"), "--full")
        clean = lambda s: re.sub(r'"(elapsed|eval)_ms":[\d.]+', "", s)
        kinds = [("utf-8", "# \u00fc\n" + TWO), ("utf-8-sig", TWO)] + ([("utf-16", TWO)] if WINDOWS else [])
        for encoding, text in kinds:
            self.assertEqual(clean(self.bob("eval", self.script("b.pipe", text, encoding), "--full")), clean(want), encoding)
            self.assertEqual(clean(self.bob("eval", "-", "--full", data=text.encode(encoding))), clean(want), encoding)

    def test_errors(self):
        self.assertIn("reading no.pipe: ", self.bob("eval", "no.pipe", ok=False))
        self.script("a.pipe")
        self.assertIn("writing ", self.bob("eval", "a.pipe", "--out", Path("no", "a.glb"), ok=False))
        self.assertIn("os error 5" if WINDOWS else "os error 21", self.bob("eval", ".", ok=False))
        self.assertIn("recursion too deep", self.bob("eval", "-", data=b"def f(n) = f(n + 1)\na = box(f(0))\n", ok=False))

    @unittest.skipUnless(WINDOWS, "shells do this elsewhere")
    def test_patterns(self):
        for name in ("x1.pipe", "x2.pipe", "y.pipe", "sub/x3.pipe", "x4.txt"):
            self.script(name)
        for pattern, want in (("x*.pipe", ["x1.pipe", "x2.pipe"]), ("X?.pipe", ["x1.pipe", "x2.pipe"]),
                              ("*.pipe", ["x1.pipe", "x2.pipe", "y.pipe"])):
            names = [json.loads(line)["script"] for line in self.bob("eval", "-q", pattern).splitlines()]
            self.assertEqual(names, want, pattern)
        self.assertIn("reading z*.pipe", self.bob("eval", "z*.pipe", ok=False))

    def test_threads(self):
        self.script("a.pipe")
        cpu = ["--cpu"] if "--cpu" in self.bob("--help") else []
        out = self.bob("eval", "a.pipe", "--render", "a.png", "--size", "64x48", "--spp", "4", *cpu)
        self.assertIn("threads=%d " % len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else "threads=", out)

    def test_ctrl_c(self):
        self.script("slow.pipe", TWO + 'render(size=(1600, 1200), spp=20000)\n')
        flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {}
        p = subprocess.Popen([BOB, "eval", "slow.pipe", "--render", "slow.png"], cwd=self.dir, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, **flags)
        self.addCleanup(p.kill)  # a render that ignored the signal must not go on
        time.sleep(1.5)
        self.assertIsNone(p.poll(), "still at work")
        start = time.monotonic()
        # Windows lets a program send only Ctrl+Break to one group; it ends programs as Ctrl+C does.
        try:
            p.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGINT)
        except (OSError, SystemError) as e:
            p.kill()
            p.communicate()
            self.skipTest("no console to send it from: %s" % e)
        p.communicate(timeout=20)
        self.assertLess(time.monotonic() - start, 5)
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse((self.dir / "slow.png").exists())


if __name__ == "__main__":
    unittest.main()
