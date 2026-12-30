"""Run with python tools/test_srgb_convert.py. Only the stdlib is needed."""
import os
import tempfile
import unittest

from srgb_convert import MARK, convert, main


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

    def test_marker_inside_a_string_does_not_skip_the_file(self):
        text = f"label = 'one\n{MARK}\ntwo'\na = box(1) | color(0.5, 0, 1)\n"
        out = self.convert(text)
        self.assertEqual(out, text.replace("0.5", "0.735") + MARK + " (tools/srgb_convert.py)\n")
        self.assertEqual(self.convert(out), out)

    def test_comments_around_numbers_are_kept(self):
        for call in (
            "a | color(0.5, # green, ) 0.5\r\n 0.25, 0.75, 0.5)",
            "mat(a, color= # paint\n (0.5 # red ) 0.5,\n, 0.25, 0.75))",
        ):
            with self.subTest(call):
                want = call.replace("0.5", "0.735", 1).replace("0.25", "0.537").replace("0.75", "0.881")
                self.assertEqual(convert(call, "a.pipe"), (want, []))

    def test_quoted_text_is_not_code(self):
        for quote in ("'", '"'):
            with self.subTest(quote=quote):
                label = quote + "color(0.5, 0.25, 0)" + quote
                self.assertEqual(self.convert("label = " + label), "label = " + label)
                mat = f"mat(a, {quote}red#steel{quote}, color=0.5)"
                self.assertEqual(convert(mat, "a.pipe"), (mat.replace("0.5", "0.735"), []))
                call = f"color(text3d({quote}),0.5,({quote}), 0.5, 0, 1)"
                self.assertEqual(convert(call, "a.pipe"), (call.replace(", 0.5,", ", 0.735,"), []))

    def test_a_multiline_string_counts_towards_the_warning_line(self):
        src = 'label = "line one\nline two"\nmat(a, color=c)'
        self.assertEqual(convert(src, "a.pipe"), (src, ["a.pipe: line 3: color= is not plain numbers, left linear"]))

    def test_piped_colour_with_an_expression_keeps_its_alpha(self):
        for pipe in ("| ", "| # use the red channel, not a part\n  "):
            src = f"a {pipe}color(r, 0.5, 0, 0.25)"
            out, warnings = convert(src, "a.pipe")
            self.assertEqual(out, f"a {pipe}color(r, 0.735, 0, 0.25)")
            self.assertEqual(len(warnings), 1)
            self.assertIn("colour part 'r'", warnings[0])
        self.assertEqual(convert("color(a, 0.5, 0, 0.25)", "a.pipe"), ("color(a, 0.735, 0, 0.537)", []))

    def test_named_arguments_do_not_shift_the_positional_channels(self):
        for call in (
            "box(1) | color(alpha=0.125, 0.5, 0.25, 0.75)",
            "color(box(1), 0.5, opacity=0.125, 0.25, 0.75)",
            "box(1) | color(0.5, 0.25, a=0.125, b=0.75)",
            "color(g=0.25, box(1), b=0.75, r=0.5, alpha=0.125)",
            "color(part=box(1), b=0.75, alpha=0.125, g=0.25, r=0.5)",
            "box(1) | color(r=0.5 g=0.25 b=0.75 alpha=0.125)",
            "box(1) | color(# (ignored,)\r\n b = 0.75, g= # green\r\n 0.25, r=0.5)",
        ):
            with self.subTest(call):
                want = call.replace("0.5", "0.735").replace("0.25", "0.537").replace("0.75", "0.881")
                self.assertEqual(convert(call, "a.pipe"), (want, []))

    def test_named_channel_expressions_and_alpha_stay_intact(self):
        call = "box(1) | color(alpha=0.25, r=pick('g=0.5, b=0.5'), g=0.5, b=0.5 * k)"
        out, warnings = convert(call, "a.pipe")
        self.assertEqual(out, call.replace(", g=0.5,", ", g=0.735,"))
        self.assertEqual(len(warnings), 2)

    def test_a_colour_from_an_expression_is_left_with_a_warning(self):
        kw, op = "is not plain numbers", "is not called with three plain numbers"
        for call, what in (
            ("mat(a, color=c)", "color="),
            ("mat(a, emissive = pick(1))", "emissive="),
            ("mat(a, color=-k)", "color="),
            ("mat(a, color=[0.5, 0.2, 0.1])", "color="),
            ("mat(a, color=(0.5, 0.2, 0.1) * k)", "color="),
            ("mat(a, color=(0.5, 0.2, 0.1) if k else (0.1, 0.2, 0.3))", "color="),
            ("mat(a, color=0.5 * k)", "color="),
            ('mat(a, color="#cc2222" if k else (0.5, 0.2, 0.1))', "color="),
            ("world(top=c)", "top="),
            ("a | color(c)", "color()"),
            ("color(a, c)", "color()"),
            ('a | color("#cc2222" if k else c)', "color()"),
            ("a | color((0.5, 0.2, 0.1))", "color()"),
        ):
            with self.subTest(call):
                why = op if what == "color()" else kw
                self.assertEqual(convert(call, "a.pipe"),
                                 (call, [f"a.pipe: line 1: {what} {why}, left linear"]))

    def test_no_warning_without_an_expression(self):
        for call, want in (
            ("mat(a, color=(1, 0.5, 0), metallic=1)", "mat(a, color=(1, 0.735, 0), metallic=1)"),
            ("mat(a, color=(1, 0.5, 0) metallic=1)", "mat(a, color=(1, 0.735, 0) metallic=1)"),
            ("mat(a, color=(1, 0.5, 0) # * k\n)", "mat(a, color=(1, 0.735, 0) # * k\n)"),
            ("mat(a, color=0.5)", "mat(a, color=0.735)"),
            ("a | color(1, 0.5, 0)", "a | color(1, 0.735, 0)"),
            ("a | color(alpha=0.5, 1, 0.5, 0.5)", "a | color(alpha=0.5, 1, 0.735, 0.735)"),
            ("color(a, 1, alpha = 0.5, 0.5, b=0.5)", "color(a, 1, alpha = 0.5, 0.735, b=0.735)"),
            ("color(0.5, 1, 0.5, part=a)", "color(0.735, 1, 0.735, part=a)"),
            ("a | color(r=0.5, g = 1, b=0.5, alpha=0.5)", "a | color(r=0.735, g = 1, b=0.735, alpha=0.5)"),
            ('mat(a, color="#cc2222")', 'mat(a, color="#cc2222")'),
            ('a | color("#cc2222")', 'a | color("#cc2222")'),
            ("a | color()", "a | color()"),
            ("box(1, top=c)", "box(1, top=c)"),
            ("color = c", "color = c"),
        ):
            with self.subTest(call):
                self.assertEqual(convert(call, "a.pipe"), (want, []))

    def test_long_scene_with_a_colour_at_each_end(self):
        middle = "p = box(1) | move(2, 3, 4)\n" * 1024
        src = "mat(a, color=.25)\n" + middle + "mat(b, color=.5)\nmat(c, color=k)\n"
        out, warns = convert(src, "long.pipe")
        self.assertEqual(out, src.replace("=.25", "=0.537").replace("=.5", "=0.735"))
        self.assertEqual(warns, ["long.pipe: line 1027: color= is not plain numbers, left linear"])

    def test_the_warning_names_the_right_line(self):
        # A line that ends with a name or with the = of a colour counts too.
        for before in ("b = a\nc = b\n", "mat(a, color=\n0.5)\n"):
            with self.subTest(before):
                _, warns = convert(before + "mat(a, color=c)\n", "a.pipe")
                self.assertEqual(len(warns), 1)
                self.assertIn("line 3:", warns[0])

    def test_nested_colours_inside_color_are_converted(self):
        for call, want in (
            (
                'color(box(1) | mat("m", emissive=(0.5, 0.5, 0.5)), 0.25, 0.25, 0.25)',
                'color(box(1) | mat("m", emissive=(0.735, 0.735, 0.735)), 0.537, 0.537, 0.537)',
            ),
            (
                'color(part=box(1) | mat("m", color=(0.5, 0.5, 0.5)), r=0.25, g=0.25, b=0.25)',
                'color(part=box(1) | mat("m", color=(0.735, 0.735, 0.735)), r=0.537, g=0.537, b=0.537)',
            ),
            (
                'color(r=0.25, g=0.25, b=0.25, part=box(1) | mat("m", emissive=(0.5, 0.5, 0.5)))',
                'color(r=0.537, g=0.537, b=0.537, part=box(1) | mat("m", emissive=(0.735, 0.735, 0.735)))',
            ),
            (
                'color(r=0.25, part=box(1) | mat("m", color2=(0.5, 0.5, 0.5)), g=0.25, b=0.25)',
                'color(r=0.537, part=box(1) | mat("m", color2=(0.735, 0.735, 0.735)), g=0.537, b=0.537)',
            ),
            (
                "color(box(1) | color(0.5, 0.5, 0.5, 0.25), 0.25, 0.25, 0.25)",
                "color(box(1) | color(0.735, 0.735, 0.735, 0.25), 0.537, 0.537, 0.537)",
            ),
            (
                "color(color(box(1), 0.5, 0.5, 0.5), 0.25, 0.25, 0.25)",
                "color(color(box(1), 0.735, 0.735, 0.735), 0.537, 0.537, 0.537)",
            ),
            (
                'color(color(box(1) | mat("m", color=(0.5, 0.5, 0.5)), 0.25, 0.25, 0.25), 0.75, 0.75, 0.75)',
                'color(color(box(1) | mat("m", color=(0.735, 0.735, 0.735)), 0.537, 0.537, 0.537), 0.881, 0.881, 0.881)',
            ),
        ):
            with self.subTest(call):
                self.assertEqual(convert(call, "a.pipe"), (want, []))

    def test_nested_colour_warning_inside_color_keeps_line_number(self):
        src = 'color(\n    box(1) | mat("m", color=c),\n    r, 0.25, 0.25\n)\n'
        out, warns = convert(src, "a.pipe")
        self.assertEqual(out, src.replace("0.25", "0.537"))
        self.assertEqual(
            warns,
            [
                "a.pipe: line 2: color= is not plain numbers, left linear",
                "a.pipe: line 1: colour part 'r' is an expression, left linear",
            ],
        )

        trailing = (
            'color(\n    r=x,\n    g=0.25,\n    b=0.25,\n'
            '    part=box(1) | mat("m", color=(0.5, 0.5, 0.5), emissive=e)\n)\n'
        )
        out2, warns2 = convert(trailing, "a.pipe")
        self.assertEqual(out2, trailing.replace("0.5", "0.735").replace("0.25", "0.537"))
        self.assertEqual(
            warns2,
            [
                "a.pipe: line 1: colour part 'x' is an expression, left linear",
                "a.pipe: line 5: emissive= is not plain numbers, left linear",
            ],
        )


if __name__ == "__main__":
    unittest.main()
