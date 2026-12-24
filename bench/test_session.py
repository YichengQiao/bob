"""Black-box contract for the opt-in JSONL session. Set BOB to the built binary."""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BOB = str(Path(os.environ.get("BOB", "bazel-bin/bob")).resolve())
TOOL = str(Path(__file__).resolve().parent.parent / "tools" / "bob_session.py")
os.environ["BOB"] = BOB


def session(requests, *options):
    lines = [line if isinstance(line, bytes) else json.dumps(line).encode() for line in requests]
    proc = subprocess.run([sys.executable, TOOL, *map(str, options)],
                          input=b"\n".join(lines) + b"\n",
                          capture_output=True, timeout=20, check=True)
    return [json.loads(line) for line in proc.stdout.splitlines()]


class SessionTest(unittest.TestCase):
    def test_transactions_queries_and_history(self):
        r = session([
            {"op": "eval", "script": 'units("mm")\nw = 3\na = box(w, 2, 1)', "revision": 0},
            {"op": "query", "script": "a = box(w * 2, 2, 1)"},
            {"op": "checkpoint", "name": "start"},
            {"op": "eval", "script": "w = 5\nbroken = bad_name"},
            {"op": "eval", "script": "b = box(w, 2, 1)", "revision": 1},
            {"op": "undo", "revision": 2},
            {"op": "redo", "revision": 3},
            {"op": "rollback", "name": "start", "revision": 4},
            {"op": "reset", "revision": 5},
        ])
        self.assertEqual([x["revision"] for x in r], [1, 1, 1, 1, 2, 3, 4, 5, 6])
        self.assertEqual([x["ok"] for x in r], [True, True, True, False, True, True, True, True, True])
        self.assertEqual(r[0]["unit"], "mm")
        self.assertEqual(r[0]["parts"]["a"]["volume"], 6)
        self.assertEqual(r[1]["parts"]["a"]["volume"], 12)
        self.assertEqual(r[4]["parts"]["b"]["volume"], 6)
        self.assertEqual(set(r[5]["parts"]), {"a"})
        self.assertEqual(set(r[6]["parts"]), {"a", "b"})
        self.assertEqual(set(r[7]["parts"]), {"a"})
        self.assertEqual(r[8]["parts"], {})

    def test_malformed_and_history_bounds(self):
        requests = [
            b'{"op":"inspect","op":"reset"}', b'{"op":"inspect","revision":+0}',
            b'{"op":"inspect","revision":01}', b'{"op":"inspect","revision":0.}',
            b'{"op":"inspect","revision":.0}', b'{"op":"inspect","note":"\xff"}',
            b'[]',
            b' ' * (4 * 1024 * 1024 + 1),
            {"op": "eval", "script": "w = 1"},
            *({"op": "checkpoint", "name": f"save{i}"} for i in range(17)),
            {"op": "checkpoint", "name": "save0"},
            *({"op": "eval", "script": f"w = {i}"} for i in range(17)),
            *({"op": "undo"} for _ in range(17)),
            {"op": "inspect"},
        ]
        r = session(requests)
        self.assertEqual(len(r), len(requests))
        self.assertTrue(all(not x["ok"] and x["revision"] == 0 for x in r[:8]))
        self.assertTrue(r[8]["ok"])
        self.assertFalse(r[25]["ok"])
        self.assertTrue(r[26]["ok"])
        self.assertFalse(r[-2]["ok"])
        self.assertTrue(r[-1]["ok"])

    def test_export_atomicity_and_freshness(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp, "shape.glb")
            denied = Path(tmp, "denied.glb")
            blocked = Path(tmp, "blocked.glb")
            blocked.mkdir()
            out.write_bytes(b"existing output")
            r = session([
                {"op": "eval", "script": "a = box(3, 2, 1)", "out": str(blocked)},
                {"op": "eval", "script": "a = box(4, 2, 1)", "out": str(denied)},
                {"op": "export", "out": str(out), "revision": 1},
                {"op": "inspect"},
            ], "--out", out, "--out", blocked)
            self.assertEqual([x["revision"] for x in r], [0, 0, 0, 0])
            self.assertEqual(r[-1]["parts"], {})
            self.assertEqual(out.read_bytes(), b"existing output")
            self.assertFalse(denied.exists())
            self.assertEqual(list(blocked.iterdir()), [])
            r = session([
                {"op": "eval", "script": "a = box(3, 2, 1)", "out": str(out)},
                {"op": "eval", "script": "a = box(4, 2, 1)"},
                {"op": "export", "out": str(out), "part": "does-not-exist"},
                {"op": "inspect"},
            ], "--out", out)
            self.assertTrue(r[0]["export_current"])
            self.assertFalse(r[-1]["export_current"])
            self.assertFalse(r[2]["ok"])
            ref = Path(tmp, "reference.glb")
            subprocess.run([BOB, "eval", "--scene", "--out", str(ref), "-"],
                           input=b"a = box(3, 2, 1)\n", capture_output=True, timeout=10, check=True)
            self.assertEqual(out.read_bytes(), ref.read_bytes())
            alias = str(out.parent) + "/./" + out.name
            bad = subprocess.run([sys.executable, TOOL, "--out", str(out), "--out", alias],
                                 input=b"", capture_output=True, timeout=10)
            self.assertNotEqual(bad.returncode, 0)

    def test_part_export_with_literal_instance_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp, "plate.obj")
            for name in ['"螺母"', r'"kit\nut"', """'a"b' + "c'd" + 'e'"""]:
                with self.subTest(name=name):
                    script = f"plate = box(2)\n_b = box(1)\ninst(_b, at=[(5,0,0), (8,0,0)], name={name})"
                    r = session([
                        {"op": "eval", "script": script},
                        {"op": "export", "part": "plate", "out": str(out)},
                        {"op": "inspect"},
                    ], "--out", out)
                    self.assertTrue(all(row["ok"] for row in r), r)
                    self.assertEqual(len(r[0]["parts"]), 3)
                    self.assertEqual(r[2]["parts"], r[0]["parts"])
                    objects = [s for s in out.read_text(encoding="utf-8").splitlines() if s.startswith("o ")]
                    self.assertEqual(objects, ["o plate"])

    def test_session_does_not_load_mesh_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            asset = Path(tmp, "mesh.stl")
            dest = Path(tmp, "result.glb")
            subprocess.run([BOB, "eval", "--out", str(asset), "-"],
                           input=b"a = box(3, 2, 1)\n", capture_output=True, timeout=10, check=True)
            dest.write_bytes(b"keep previous output")
            r = session([
                {"op": "eval", "script": "a = box(2)"},
                {"op": "eval", "script": "b = load(" + json.dumps(str(asset)) + ")",
                 "out": str(dest), "revision": 1},
                {"op": "query", "script": "b = import(" + json.dumps(str(asset)) + ")",
                 "revision": 1},
                {"op": "inspect", "revision": 1},
            ], "--out", dest)
            self.assertEqual([x["ok"] for x in r], [True, False, False, True])
            self.assertEqual([x["revision"] for x in r], [1, 1, 1, 1])
            self.assertTrue(all("cannot load mesh assets" in x["error"] for x in r[1:3]))
            self.assertEqual(set(r[-1]["parts"]), {"a"})
            self.assertEqual(dest.read_bytes(), b"keep previous output")

    def test_independent_processes_and_stale_revision(self):
        with concurrent.futures.ThreadPoolExecutor(2) as executor:
            def run(n):
                return session([
                    {"op": "eval", "script": f"a = box({n}, 2, 1)"},
                    {"op": "eval", "script": "a = box(1, 1, 1)", "revision": 0},
                    {"op": "inspect"},
                ])
            outcomes = list(executor.map(run, (3, 5)))
        self.assertEqual([r[-1]["parts"]["a"]["volume"] for r in outcomes], [6, 10])
        self.assertTrue(all(not r[1]["ok"] and r[1]["revision"] == 1 for r in outcomes))


if __name__ == "__main__":
    unittest.main()
