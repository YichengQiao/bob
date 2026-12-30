"""Run with python tools/reel/test_reel.py. reel runs on POSIX; on Windows the symlink
test needs a privilege, so it is skipped there."""
import os
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import reel


class BinLinkTest(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "creating a symlink needs a privilege on Windows")
    def test_a_later_binary_replaces_the_earlier_link(self):
        with tempfile.TemporaryDirectory() as d:
            old = os.path.join(d, "old", "bob-linux-x86_64")
            new = os.path.join(d, "new", "bob-linux-x86_64")
            for p in (old, new):
                os.makedirs(os.path.dirname(p))
                open(p, "w").close()
            a = reel.bin_link(os.path.join(d, "envbin"), old)
            b = reel.bin_link(os.path.join(d, "envbin"), new)
            # Same file name, so the same PATH folder, but `bob` must now be the new one.
            self.assertEqual(a, b)
            self.assertEqual(os.readlink(os.path.join(b, "bob")), os.path.abspath(new))


class WorkDirectoryTest(unittest.TestCase):
    def test_encoder_output_is_in_requested_relative_work_dir(self):
        with tempfile.TemporaryDirectory(dir=".") as root:
            spec = os.path.join(root, "reel.json")
            with open(spec, "w") as f:
                f.write('{"shots": []}')
            work = os.path.relpath(os.path.join(root, "render work"))
            args = SimpleNamespace(spec=spec, quick=True, work=work, new="bob", old=[])
            with patch("reel.bin_version", return_value="1"), patch("reel.find_font", return_value=__file__):
                r = reel.Reel(args)
            r.graph_pre = ""
            with patch("reel.subprocess.run", return_value=subprocess.CompletedProcess([], 0)) as run:
                r.encode([], [], 1)
            cmd, = run.call_args.args
            encoded = os.path.abspath(os.path.join(run.call_args.kwargs["cwd"], cmd[-1]))
            self.assertEqual(encoded, os.path.abspath(os.path.join(work, "seg00.mp4")))


class MeasureTest(unittest.TestCase):
    @patch("reel.subprocess.run")
    def test_a_failed_run_is_not_a_measurement(self, run):
        r = reel.Reel.__new__(reel.Reel)
        r.base, r.mode = ".", reel.SETTINGS["quick"]
        run.return_value = subprocess.CompletedProcess([], 1, "", "bad script")
        for metric in ("time", "bytes", "tokens"):
            with self.subTest(metric=metric), self.assertRaisesRegex(RuntimeError, "1.*bad script"):
                r.measure({"metric": metric}, "bob")


if __name__ == "__main__":
    unittest.main()
