"""Run with python tools/test_srgb_convert.py. Only the stdlib is needed."""
import os
import tempfile
import unittest

from srgb_convert import MARK, main


class SrgbConvertTests(unittest.TestCase):
    def convert(self, text):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.pipe")
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            self.assertEqual(main([path]), 0)
            with open(path, encoding="utf-8", newline="") as f:
                return f.read()

    def test_crlf_line_endings_are_kept(self):
        src = "# a comment\na = box(1, 1, 1)\nmat(a, color=(0.5, 0.5, 0.5))\n"
        lf = self.convert(src)
        crlf = self.convert(src.replace("\n", "\r\n"))
        # Same conversion either way; only the line endings may differ.
        self.assertEqual(crlf.replace("\r\n", "\n"), lf.replace("\r\n", "\n"))
        self.assertNotIn("\n", crlf.replace("\r\n", ""))
        self.assertTrue(crlf.endswith(MARK + " (tools/srgb_convert.py)\r\n"))

    def test_lf_line_endings_are_kept(self):
        out = self.convert("mat(1, color=(0.5, 0.5, 0.5))\n")
        self.assertNotIn("\r", out)
        self.assertTrue(out.endswith(MARK + " (tools/srgb_convert.py)\n"))

    def test_marker_skips_an_already_converted_file(self):
        text = "mat(1, color=(0.5, 0.5, 0.5))\n" + MARK + " (tools/srgb_convert.py)\n"
        self.assertEqual(self.convert(text), text)


if __name__ == "__main__":
    unittest.main()
