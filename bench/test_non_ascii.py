"""Characters outside ASCII in a script: fine in strings and comments, and elsewhere an error that names
the character and its place. A byte order mark at the start, which some editors on Windows write, is skipped."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


BOB = os.environ.get("BOB", Path(__file__).resolve().parents[1] / "bazel-bin" / "bob")
BOM = b"\xef\xbb\xbf"


class NonAscii(unittest.TestCase):
    def run_bob(self, source):
        if isinstance(source, str):
            source = source.encode()
        return subprocess.run([BOB, "eval", "-"], input=source, capture_output=True, timeout=10)

    def good(self, source):
        r = self.run_bob(source)
        self.assertEqual(r.returncode, 0, (source, r.stderr))
        return r.stdout

    def error(self, source, *parts):
        r = self.run_bob(source)
        self.assertEqual(r.returncode, 1, (source, r.stderr))
        for part in parts:
            self.assertIn(part, r.stderr.decode(), source)

    def test_byte_order_mark(self):
        self.good(BOM + b"b = box(1)\n")
        self.good(BOM + b"# comment\r\nb = box(1)\r\n")
        self.error(BOM + b"b = )", "line 1 col 5: ")
        self.error(b"b = box(1)\n" + BOM, "line 2 col 1: unexpected character")

    def test_names(self):
        self.error("caf\u00e9 = box(1)\n", "line 1 col 4: unexpected character '\u00e9'")
        self.error("\u65e5 = box(1)\n", "line 1 col 1: unexpected character '\u65e5'")
        self.error("b = box(1)\n\U0001f600", "line 2 col 1: unexpected character '\U0001f600'")

    def test_curly_quotes(self):
        self.error("b = box(1) | mat(\u201coak\u201d)\n", "line 1 col 18: unexpected character '\u201c'")

    def test_next_to_operators(self):
        for op in "+ - * / % ( [ { , = | : < > .".split():
            self.error("b = 1 " + op + "\u00e9", "error: ")
            self.error("b = 1 \u00e9" + op, "error: ")

    def test_strings_and_comments(self):
        self.good("# caf\u00e9 \u201cx\u201d \u65e5\nb = box(1)  # \u00e9")
        self.good('s = "caf\u00e9 \u65e5 \U0001f600"\nb = box(1)\n')

    def test_names_in_strings(self):
        for name in ("\u65e5", "caf\u00e9 oak", "oak\u00e9", "\u00e9 red \u65e5\u65e5"):
            self.good('b = box(1) | mat("%s")\n' % name)

    def test_bones(self):
        for name in ("\u65e5", "\u00e9_l", "a\u65e5"):
            with TemporaryDirectory() as d:
                out = Path(d, "x.glb")
                script = 'r = skeleton([("%s",(0,0,0),(0,0,1))])\nb = cyl(0.2, 1) | bind(r)\n' % name
                r = subprocess.run([BOB, "eval", "--out", out, "-"], input=script.encode(), capture_output=True, timeout=10)
                self.assertEqual(r.returncode, 0, (name, r.stderr))
                self.assertIn(('"name":"%s"' % name).encode(), out.read_bytes())

    def test_unknown_command(self):
        r = subprocess.run([BOB, "caf\u00e9"], capture_output=True, timeout=10)
        self.assertEqual(r.returncode, 1)
        self.assertIn("unknown command 'caf\u00e9'", r.stderr.decode())

    def test_cut_character(self):
        for source in (b"b = box(1)  # \xc3", b"b\xe6\x97 = box(1)\n", b'x = "\xe2\x80'):
            self.error(source, "valid UTF-8")


if __name__ == "__main__":
    unittest.main()
