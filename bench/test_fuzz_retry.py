"""What bench/fuzz.py leaves out when Sculta rejects a line. Needs neither program."""
import unittest
from io import StringIO
from unittest.mock import mock_open, patch

import fuzz


class Retries(unittest.TestCase):
    def runs(self, src, *errors):
        """The scripts that Sculta gets when it answers with these errors, and what was dropped."""
        seen, answers = [], [{"ok": False, "error": e} for e in errors] + [{"ok": True}]

        def engine(_, path):
            with open(path) as f:
                seen.append([l for l in f.read().splitlines() if l and not l.startswith("#")])
            return dict(answers[len(seen) - 1])
        with patch.object(fuzz, "HAVE_SCULTA", True), patch.object(fuzz, "run_engine", engine):
            s = fuzz.run_script(src, bob=False)[1]
        return seen, s.get("dropped")

    def test_report_counts_checks_not_returned_names(self):
        part = dict(watertight=True, volume=1, genus=0, components=1)
        bob = dict(ok=True, parts=dict(a=part, b=part, c=part))
        ref = dict(ok=True, parts=dict(a=part, b=dict(part, watertight=False)), dropped={'c': 'invalid'})
        # b is present but unusable as a reference. c is excluded from Bob's own checks too.
        for s, expected in [(ref, (2, 1, 3)), (dict(ref, ok=False), (2, 0, 3)),
                            (dict(ref, boolean_approximate=True), (2, 0, 3))]:
            counts = []
            self.assertEqual(fuzz.check(bob, s, coverage=counts), [])
            self.assertEqual(tuple(counts), expected)
        counts = []
        self.assertEqual(fuzz.check(bob, None, coverage=counts), [])
        self.assertEqual(counts, [])

    def test_saved_check_reports_unevaluated_cases(self):
        def report(b, s, expect="pass", check="all *"):
            src = f"# check: {check}\na = (\n"
            with patch("sys.argv", ["fuzz.py", "check", "--expect", expect, "case.pipe"]), \
                    patch.object(fuzz, "open", mock_open(read_data=src)), patch.object(fuzz, "HAVE_SCULTA", s is not None), \
                    patch.object(fuzz, "run_script", return_value=(b, s)), \
                    patch("sys.stdout", new_callable=StringIO) as out, patch("sys.stderr", StringIO()):
                return fuzz.main(), out.getvalue().strip()

        rejected = dict(ok=False, error="syntax error")
        empty = dict(ok=True, parts={})
        part = dict(watertight=True, volume=1, genus=0, components=1)
        bob = dict(ok=True, parts=dict(a=part, b=part))
        reason = "  not evaluated: Bob and Sculta both failed"
        self.assertEqual(report(rejected, rejected), (0, "SKIP  case.pipe" + reason))
        self.assertEqual(report(rejected, rejected, "fail"), (1, "XPASS case.pipe" + reason))
        self.assertEqual(report(rejected, empty), (1, "UNEXPECTED-FAIL case.pipe  syntax error"))
        self.assertEqual(report(dict(rejected, crash=True), rejected, "fail"), (0, "FAIL  case.pipe  syntax error"))
        self.assertEqual(report(rejected, None), (1, "UNEXPECTED-FAIL case.pipe  syntax error"))
        self.assertEqual(report(bob, None), (0, "PASS  case.pipe"))
        self.assertEqual(report(rejected, rejected, check="wt a"), (0, "PASS  case.pipe"))
        self.assertEqual(report(empty, empty), (0, "SKIP  case.pipe  Bob watertightness 0/0, Sculta 0/0"))
        self.assertEqual(report(bob, dict(ok=True, parts=dict(a=part))),
                         (0, "PARTIAL case.pipe  Bob watertightness 2/2, Sculta 1/2"))

    def test_the_pipes_of_a_part_go_with_it(self):
        src = "body = box(1)\nneck = box(2)\n\n  # join\n  | add(box(1))\n  | mat('walnut')\nhead = box(3)"
        for line in (2, 5, 6):
            with self.subTest(line=line):
                seen, dropped = self.runs(src, f"line {line}: unsupported")
                self.assertEqual(seen[1], ["body = box(1)", "head = box(3)"])
                self.assertEqual(dropped, {"neck": "invalid"})

    def test_a_helper_named_like_a_function_of_sculta(self):
        src = "def rrect(x) = box(x)\na = rrect(1) | mat('rrect')\nb = box(2)"
        seen, dropped = self.runs(src, "line 1: cannot redefine built-in 'rrect'")
        self.assertEqual(seen[1], ["def our_rrect(x) = box(x)", "a = our_rrect(1) | mat('rrect')", "b = box(2)"])
        self.assertIsNone(dropped)

    def test_why_a_part_was_dropped(self):
        seen, dropped = self.runs("a = bad()\nb = a\n | cut(box(1))\nc = b\nd = box(1)", "line 1: self-intersection",
                                  "line 2: unknown identifier 'a'", "line 4: empty result")
        self.assertEqual((seen[-1], dropped), (["d = box(1)"], {"a": "invalid", "b": "invalid", "c": "empty"}))


if __name__ == "__main__":
    unittest.main()
