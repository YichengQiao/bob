"""Retry behavior without any modeling binaries."""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fuzz


class Retries(unittest.TestCase):
    def setUp(self):
        self.calls = []
        for name, value in [("HAVE_SCULTA", True), ("run_engine", self.run_engine)]:
            mock = patch.object(fuzz, name, value)
            mock.start()
            self.addCleanup(mock.stop)

    def run_engine(self, binary, path):
        self.calls.append((binary, Path(path).read_text()))
        if binary == fuzz.BOB:
            return self.bob
        return next(self.responses)

    def test_whole_statement(self):
        lines = ['body = box(1) | mat("#123456")', 'neck = box(2)', '', '  # join',
                 '  | add(box(1))', '  | mat("walnut")', 'head = box(3)']
        src = "\n".join(lines) + "\n"
        retry = "".join(("# dropped: " if i in (2, 5, 6) else "") + s + "\n" for i, s in enumerate(lines, 1))
        for i in (2, 5, 6):
            with self.subTest(line=i):
                self.calls.clear()
                bad = dict(watertight=False, components=1, genus=0, volume=1)
                self.bob = {"ok": True, "parts": {"neck": bad, "neck_t": bad}}
                self.responses = iter([{"ok": False, "error": f"line {i}: unsupported"}, {"ok": True}])
                b, s = fuzz.run_script(src)
                self.assertEqual(self.calls, [(fuzz.BOB, src), (fuzz.SCULTA, src), (fuzz.SCULTA, retry)])
                self.assertEqual(list(s["dropped"]), ["neck"])
                self.assertEqual([p for k, p, _ in fuzz.check(b, s) if k == "wt"], ["neck", "neck_t"])

    def test_unsafe_retry(self):
        for src, line in [("A = box(1)\nA = A | shell(0.1)\nB = A", 2),
                          ("smooth(35)\nA = box(1)", 1), ("A = box(1); B = box(2)", 1),
                          ("A = box(1) | # continued\n move(0,0,1)", 1),
                          ("A = box(\n1,1,1)", 1), ('A = box(1) | mat("a\nb")', 1),
                          ("A = box(1)\n + box(2)", 1), ("A = box(1)", 9)]:
            with self.subTest(src=src):
                self.calls.clear()
                self.responses = iter([{"ok": False, "error": f"line {line}: unsupported"}, {"ok": True}])
                fuzz.run_script(src, bob=False)
                self.assertEqual(self.calls, [(fuzz.SCULTA, src)])

    def test_ambiguous_helper_use(self):
        self.responses = iter([{"ok": False, "error": "line 1: cannot redefine built-in 'gear'"}, {"ok": True}])
        fuzz.run_script("def gear(n) = box(n)\ndef nested(x) = gear(x)\nA = nested(4)", bob=False)
        self.assertEqual(len(self.calls), 1)

    def check_cli(self, src, responses, expect="pass"):
        self.responses = iter(responses)
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, "check.pipe")
            path.write_text(src)
            argv = ["fuzz.py", "check", "--expect", expect, str(path)]
            with patch.object(sys, "argv", argv), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = fuzz.main()
            self.assertEqual(path.read_text(), src)
        self.assertEqual(len(out.getvalue().splitlines()), 1)
        return rc, out.getvalue(), err.getvalue()

    def test_partial_and_disagreement(self):
        src = "# check: all *\nbody = box(1)\nneck = foo()\n  | add(box(1))"
        part = dict(watertight=True, genus=0, components=1, volume=1)
        self.bob = {"ok": True, "parts": {"body": part, "neck": part}}
        rejected = {"ok": False, "error": "line 3: unknown function"}
        for volume, status, code in [(1, "PARTIAL", 0), (2, "UNEXPECTED-FAIL", 1)]:
            ref = {"ok": True, "parts": {"body": dict(part, volume=volume)}}
            rc, out, err = self.check_cli(src, [rejected, ref])
            self.assertEqual(rc, code)
            self.assertTrue(out.startswith(status), out)
            self.assertIn("neck", err)
            self.assertIn("1/2", err)

    def test_incomplete_is_not_a_verdict(self):
        self.bob = {"ok": True, "parts": {"A": {"watertight": True}}}
        for expect in ("pass", "fail"):
            rc, out, err = self.check_cli("# check: all *\nA = box(2)\nA = bad()",
                                          [{"ok": False, "error": "line 3: rejected"}], expect)
            self.assertTrue(out.startswith("INCOMPLETE"), out)
            self.assertNotEqual(rc, 0)
            self.assertIn("line 3", err)
            rc, out, err = self.check_cli("# check: sculta A\nA = box(2)", [{"ok": True, "parts": {}}], expect)
            self.assertTrue(out.startswith("SKIP"), out)
            self.assertNotEqual(rc, 0)

    def test_retry_budget(self):
        self.bob = {"ok": True, "parts": {"A": {"watertight": True}}}
        src = "# check: all *\n" + "".join(f"p{i} = bad()\n" for i in range(9)) + "A = box(1)"
        errors = [{"ok": False, "error": f"line {i+2}: unknown function"} for i in range(9)]
        rc, out, err = self.check_cli(src, errors)
        self.assertIn("retry limit", err)
        self.assertEqual(len(self.calls), 10)  # Bob, Sculta, then eight retries.
        self.assertTrue(out.startswith("INCOMPLETE"), out)
        self.assertNotEqual(rc, 0)

    def test_rejected_helper_cannot_fall_back_to_a_builtin(self):
        lines = ["def rrect(x) = box(x)", 'lift = box(1) | mat("rrect(")',
                 "spine = box(2)", "  | add(rrect(1))", "arm = rrect (3)", "foot = box(1)", "tail = box(1) | rrect"]
        for error in ("bad range", "cannot redefine built-in 'rrect'"):
            with self.subTest(error=error):
                self.calls.clear()
                self.responses = iter([{"ok": False, "error": "line 1: " + error}, {"ok": True}])
                _, s = fuzz.run_script("\n".join(lines), bob=False)
                self.assertEqual(len(self.calls), 2)
                kept = [s for s in self.calls[1][1].splitlines() if not s.startswith("#")]
                self.assertEqual(kept, [lines[1], lines[5]])
                self.assertEqual(s["dropped"]["spine"], "dep")

    def test_unsupported_function_is_not_invalid_geometry(self):
        self.bob = {"ok": True, "parts": {"saddle": {"watertight": False}}}
        self.responses = iter([{"ok": False, "error": "line 1: unknown function 'radians'"}, {"ok": True}])
        b, s = fuzz.run_script("saddle = box(radians(90))")
        self.assertEqual([x[:2] for x in fuzz.check(b, s)], [("wt", "saddle")])

    def test_retry_preserves_numbers_and_existing_checks(self):
        src = "a = bad()\n | move(0,1,0)\n# skip\nb = bad()\nc = box(2)"
        self.responses = iter([{"ok": False, "error": "line 2: matched 0 edges"},
                               {"ok": False, "error": "line 4: invariant violation on 'b': empty result"}, {"ok": True}])
        _, s = fuzz.run_script(src, bob=False)
        self.assertEqual(s["dropped"], {"a": "skip", "b": "empty"})
        self.assertEqual(self.calls[-1][1].splitlines()[2:], ["# skip", "# dropped: b = bad()", "c = box(2)"])
        b = {"ok": True, "parts": {"b": dict(watertight=True, volume=1, components=1)}}
        self.assertEqual(fuzz.check(b, s)[0][:2], ("sculta", "b"))

    def test_unusable_reference(self):
        part = dict(watertight=True, components=1, genus=0, volume=1)
        self.bob = {"ok": True, "parts": {"A": part}}
        for ref in [{"ok": True, "parts": {"A": part}, "boolean_approximate": True},
                    {"ok": True, "parts": {"A": dict(part, consistent_winding=False)}},
                    {"ok": True, "parts": {"A": dict(part, watertight=False)}}]:
            rc, out, err = self.check_cli("# check: sculta A\nA = box(1)", [ref])
            self.assertTrue(out.startswith("SKIP"), out)
            self.assertNotEqual(rc, 0)
            self.assertIn("0/1", err)

    def test_no_reference_engine_keeps_release_output(self):
        self.bob = {"ok": True, "parts": {"A": {"watertight": True}}}
        with patch.object(fuzz, "HAVE_SCULTA", False):
            rc, out, err = self.check_cli("# check: all *\nA = box(1)", [])
        self.assertEqual((rc, out), (0, "PASS  check.pipe\n"))
        self.assertIn("sculta not found", err)
        self.assertEqual(len(self.calls), 1)

    def test_inherited_invalid_on_statement_head(self):
        src = "_bad = shell()\nA = _bad\n  | cut(box(1))"
        self.responses = iter([{"ok": False, "error": "line 1: self-intersection"},
                               {"ok": False, "error": "line 2: unknown identifier '_bad'"}, {"ok": True}])
        _, s = fuzz.run_script(src, bob=False)
        self.assertEqual(s["dropped"]["A"], "invalid")

    def test_crash_check_without_a_verdict(self):
        self.bob = {"ok": False, "crash": False, "error": "ordinary error"}
        for expect in ("pass", "fail"):
            rc, out, _ = self.check_cli("# check: crash *\nA = box(1)\nA = bad()",
                                        [{"ok": False, "error": "line 3: rejected"}], expect)
            self.assertTrue(out.startswith("INCOMPLETE"), out)
            self.assertNotEqual(rc, 0)

    def test_empty_cutter_is_not_empty_part(self):
        part = dict(watertight=True, components=1, genus=0, volume=8)
        self.bob = {"ok": True, "parts": {"A": part}}
        src = "# check: sculta A\nA = box(2)\n  | cut(box(1) | intersect(box(1, at=(9,0,0))))"
        rc, out, err = self.check_cli(src, [{"ok": False, "error": "line 3: empty result"}, {"ok": True}])
        self.assertTrue(out.startswith("SKIP"), out)
        self.assertIn("0/1", err)
        self.assertNotEqual(rc, 0)

    def test_shell_size_rejection_keeps_bob_checks(self):
        # Seeds 138 and 298 pass an empty intersection to shell. Sculta
        # rejects its size, but Bob still has to satisfy U + I = A + B.
        volumes = {"A": -13.824, "B": 1, "U": 1, "I": 0}
        self.bob = {"ok": True, "parts": {k: dict(watertight=True, components=1, genus=0, volume=v)
                                         for k, v in volumes.items()}}
        self.responses = iter([{"ok": False, "error": "line 2: | shell(): shell thickness exceeds part dimensions"},
                               {"ok": False, "error": "line 3: unknown identifier '_wall'"},
                               {"ok": False, "error": "line 5: unknown identifier 'A'"},
                               {"ok": False, "error": "line 6: unknown identifier 'A'"},
                               {"ok": True}])
        b, s = fuzz.run_script("_empty = box(1) | intersect(box(1, at=(5,0,0)))\n"
                               "_wall = _empty | shell(0.05, open_top=false)\nA = _wall\nB = box(1)\n"
                               "U = B | add(A)\nI = B | intersect(A)")
        self.assertEqual([f[:2] for f in fuzz.check(b, s)], [("iu", "U")])

    def test_invalid_shell_stays_invalid_with_material(self):
        self.responses = iter([{"ok": False, "error": "line 1: shell(): offset self-intersects"},
                               {"ok": False, "error": "line 3: unknown identifier '_bad'"}, {"ok": True}])
        _, s = fuzz.run_script('_bad = box(1) | shell(0.6)\n  | mat("x")\nA = _bad', bob=False)
        self.assertEqual(s["dropped"], {"_bad": "invalid", "A": "invalid"})

    def test_empty_result_must_name_the_final_part(self):
        part = dict(watertight=True, genus=0, components=1, volume=1)
        big = dict(part, volume=8000)
        self.bob = {"ok": True, "parts": {"A": part, "B": big}}
        src = "# check: all *\nB = box(20)\nA = box(1) | intersect(box(1, at=(9,0,0))) | add(box(1))"
        for error in ("empty result", "invariant violation on 'tool': empty result"):
            rc, out, err = self.check_cli(src, [{"ok": False, "error": "line 3: " + error},
                                                {"ok": True, "parts": {"B": big}}])
            self.assertTrue(out.startswith("PARTIAL"), out)
            self.assertIn("1/2", err)

    def test_constant_must_not_revert_to_builtin(self):
        self.responses = iter([{"ok": False, "error": "line 1: cannot assign to built-in constant 'pi'"},
                               {"ok": True}])
        fuzz.run_script("pi = radians(180) / 2\nA = box(pi)", bob=False)
        self.assertEqual(len(self.calls), 1)

    def test_helper_removal_cannot_restore_a_constant(self):
        src = "# check: all *\ndef gear(v) = v / 2\npi = gear(2)\nA = box(pi)"
        self.bob = {"ok": True, "parts": {"A": {"watertight": True}}}
        rc, out, _ = self.check_cli(src, [{"ok": False, "error": "line 2: cannot redefine built-in 'gear'"},
                                          {"ok": True}])
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(out.startswith("INCOMPLETE"), out)
        self.assertNotEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
