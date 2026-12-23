"""Check that shell actually hollows the cut in #156, even after a quarter turn."""
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

BOB = os.environ.get("BOB", str(Path(__file__).resolve().parents[1] / "bazel-bin/bob"))
SCULTA = os.environ.get("SCULTA")


def model(segs, transform, t):
    return (f"_a = sphere(.75, segs={segs}, rings=2, rot=(0,0,90), at=(0,.75,-.75))"
            f" | array(3,(.25,0,0)){transform}\n"
            f"_b = cyl(.5, 2, segs=3, at=(.5,.25,.5)){transform}\n"
            f"p = _a | cut(_b) | shell({t})\n")


class ShellRidge(unittest.TestCase):
    def test_cut(self):
        for segs in (8, 16):
            for t in (.013, .02):
                ref = None
                for tr in ("", " | move(-1.8074,.0212,1.1954)", " | rot(0,0,90)", " | rot(0,0,180)", " | rot(0,0,270)"):
                    with self.subTest(segs=segs, t=t, tr=tr), tempfile.TemporaryDirectory() as d:
                        cmd = [BOB, "eval", "--full"]
                        files = [Path(d) / ("p." + ext) for ext in ("obj", "stl")] if SCULTA else []
                        for path in files:
                            cmd.extend(["--out", str(path)])
                        data = json.loads(subprocess.check_output(cmd + ["-"], input=model(segs, tr, t), text=True))
                        self.assertFalse(data.get("warnings"))
                        p = data["parts"]["p"]
                        self.assertTrue(p["watertight"])
                        self.assertEqual((p["components"], p["genus"]), (1, 2))
                        self.assertTrue(.05 < p["volume"] < .2)
                        if ref is None:
                            ref = p
                        for key in ("volume", "surface_area"):
                            self.assertTrue(math.isclose(p[key], ref[key], rel_tol=1e-9), key)
                        # A mesh can be watertight and still cross itself.
                        for path in files:
                            r = subprocess.run([SCULTA, "eval", "--strict", "--json", "-"],
                                               input=f"p=load({json.dumps(path.as_posix())})\n",
                                               capture_output=True, text=True)
                            self.assertTrue(json.loads(r.stdout)["ok"], r.stdout)

    def test_two_folds(self):
        for tr in ("", " | rot(0,0,90)"):
            data = json.loads(subprocess.check_output([BOB, "eval", "--full", "-"],
                                                      input=model(8, tr, .023), text=True))
            self.assertTrue(any("part left solid" in w for w in data["warnings"]))
            self.assertAlmostEqual(data["parts"]["p"]["volume"], 1.83138496558)


if __name__ == "__main__":
    unittest.main()
