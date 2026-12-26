"""Animation tests with stock Bob and a substitute for GPU tracing."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import numpy as np
from PIL import Image

from animation import render_animation
from bob_scene import read_scene

SCRIPT = """
render(frames=1+2, fps=2*2)
def position(t)=t+frame
moving = box(1,1,1, at=(frame, t, position(2)))
camera((frames, fps, 5), (0,0,0))
light("point", at=(2,1,3), power=20+t)
"""


def solid(color, width=3, height=1):
    pixels = np.empty((height, width, 4), dtype=np.float32)
    pixels[:] = (*color, 0)
    return pixels, {"render_ms": 1.5, "warnings": ["sample"]}


class AnimationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "my scene.pipe"
        self.path.write_text(SCRIPT, encoding="utf-8")
        self.out = self.path.with_suffix(".png")

    def test_evaluated_frames_and_numbered_png(self):
        calls = []

        def trace(scene):
            k = len(calls)
            calls.append(k)
            np.testing.assert_allclose(scene["vertices"].mean(axis=0), [k, k / 4, k + 2])
            self.assertEqual(scene["camera"]["at"], [3, 4, 5])
            self.assertEqual(scene["lights"][0]["power"], 20 + k / 4)
            return solid((k * 100, 40, 20))

        original = self.path.read_bytes()
        self.out.write_bytes(b"keep")
        report = render_animation(self.path, self.out, trace)
        self.assertEqual(calls, [0, 1, 2])
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.out.read_bytes(), b"keep")
        self.assertEqual((report["frames"], report["fps"]), (3, 4))
        self.assertEqual(report["render_ms"], 4.5)
        self.assertEqual(report["warnings"], ["sample"])
        self.assertEqual(len(report["written"]), 3)
        for k, written in enumerate(report["written"]):
            self.assertEqual(Path(written), self.out.with_name(f"my scene_{k:04d}.png"))
            with Image.open(written) as image:
                self.assertEqual(image.mode, "RGB")
                self.assertEqual(image.getpixel((1, 0)), (100 * k, 40, 20))

    def test_one_frame_does_not_evaluate_the_rest_of_the_clip(self):
        # Frame 1 is invalid. Neither discovery nor reading frame 0 needs it.
        script = "render(frames=3, fps=4)\na=box(1-frame,1,1,at=(frames,fps,t))"
        first = read_scene(None, source=script)
        self.assertEqual(first["render"]["frames"], 3)
        np.testing.assert_allclose(first["vertices"].mean(0), [1, 30, 0])
        scene = read_scene(None, source=script, frame=0, frames=3, fps=4)
        np.testing.assert_allclose(scene["vertices"].mean(0), [3, 4, 0])
        with self.assertRaisesRegex(ValueError, "sizes must be positive"):
            read_scene(None, source=script, frame=1, frames=3, fps=4)

    def test_named_clip_keeps_its_own_length(self):
        scene = read_scene(None, source='clips(turntable=2)\na=box(1, at=(frames,fps,t))', frames=12, fps=4)
        np.testing.assert_allclose(scene["vertices"].mean(0), [8, 4, 0])

    def test_cli_overrides_and_shadowed_variables(self):
        self.path.write_text(
            SCRIPT + "t=7;frame=8;world(top=(t, frame, frames))\n", encoding="utf-8"
        )
        seen = []

        def trace(scene):
            seen.append(scene["camera"]["at"])
            # Script colours are sRGB; the scene holds them in linear light.
            self.assertEqual(scene["world"]["top"], [((v + 0.055) / 1.055) ** 2.4 for v in (7, 8, 2)])
            return solid((0, 0, 0))

        render_animation(self.path, self.out, trace, frames=2, fps=12)
        self.assertEqual(seen, [[2, 12, 5], [2, 12, 5]])

    def test_one_frame_preserves_discovery_time(self):
        # With a single frame Bob uses the initial evaluation, before script fps is known.
        trace = Mock(return_value=solid((5, 6, 7)))
        report = render_animation(self.path, self.out, trace, frames=1)
        trace.assert_called_once()
        self.assertEqual(trace.call_args.args[0]["camera"]["at"], [1, 30, 5])
        self.assertEqual(report["fps"], 4)
        self.assertEqual(report["written"], [str(self.out)])
        self.assertTrue(self.out.is_file())

    def test_custom_scene_reader_and_optional_frame_stats(self):
        def reader(path, *, source, **time):
            return read_scene(path, source=source.replace("position(2)", "position(9)"), **time)

        def trace(scene):
            xyz = scene["vertices"].mean(axis=0)
            x = round(float(xyz[0]))
            self.assertAlmostEqual(xyz[2], 9 + x)
            image, stats = solid((0, 0, 0))
            if x == 0:
                stats["setup_ms"] = 5
            return image, stats

        report = render_animation(self.path, self.out, trace, frames=2, fps=3, scene_reader=reader)
        self.assertEqual(report["setup_ms"], 5)
        self.assertEqual([r["frame"] for r in report["frame_reports"]], [0, 1])
        self.assertEqual(self.path.read_text(encoding="utf-8"), SCRIPT)

    def test_bob_example(self):
        path = Path(__file__).resolve().parents[2] / "examples" / "animation.pipe"
        scene = read_scene(path, frame=1, frames=4, fps=2)
        np.testing.assert_allclose(scene["camera"]["at"][:2], [5, 0], atol=1e-6)
        self.assertAlmostEqual(scene["parts"]["pendulum"]["bbox_max"][1], 0.22)
        self.assertEqual(set(scene["mesh_names"]), {"base", "stand", "pendulum"})

    def test_looping_gif_preserves_duplicate_frames(self):
        path = self.path.with_suffix(".gif")
        colors = [(255, 0, 0), (0, 255, 0), (0, 255, 0)]
        render_animation(self.path, path, Mock(side_effect=map(solid, colors)), fps=24)
        with Image.open(path) as image:
            self.assertEqual(image.n_frames, 3)
            self.assertEqual(image.info["loop"], 0)
            for k, color in enumerate(colors):
                image.seek(k)
                self.assertEqual(image.info["duration"], 40)
                self.assertEqual(image.convert("RGB").getpixel((0, 0)), color)

    def test_gif_delays_keep_time_like_bob(self):
        path = self.path.with_suffix(".gif")
        for fps, pattern in ((24, [40] * 5 + [50]), (30, [30, 30, 40]), (60, [20])):
            with self.subTest(fps=fps):
                render_animation(
                    self.path, path, Mock(return_value=solid((0, 0, 0))),
                    frames=fps, fps=fps, scene_reader=Mock(return_value={"render": {}}),
                )
                with Image.open(path) as image:
                    self.assertEqual(image.n_frames, fps)
                    for k in range(fps):
                        image.seek(k)
                        self.assertEqual(image.info["duration"], pattern[k % len(pattern)])

    def test_y4m_odd_edges_and_chroma_averaging(self):
        path = self.path.with_suffix(".y4m")
        pixels, report = solid((0, 0, 0))
        pixels[0, 0, 0] = 255
        pixels[0, 2, 2] = 255
        render_animation(self.path, path, lambda scene: (pixels, report), frames=2, fps=60)
        self.assertEqual(
            path.read_bytes(),
            b"YUV4MPEG2 W3 H1 F60:1 Ip A1:1 C420jpeg XCOLORRANGE=FULL\n"
            + (b"FRAME\n" + bytes([77, 0, 29, 107, 255, 192, 107])) * 2,
        )

    def test_animation_failure_preserves_all_files(self):
        for ext in (".png", ".gif", ".y4m"):
            path = self.path.with_suffix(ext)
            old = self.path.with_name("my scene_0000.png") if ext == ".png" else path
            old.write_bytes(b"old")
            trace = Mock(side_effect=[solid((0, 0, 0)), RuntimeError("trace failed")])
            with self.assertRaisesRegex(RuntimeError, "frame 1.*trace failed"):
                render_animation(self.path, path, trace, frames=2, fps=10)
            self.assertEqual(old.read_bytes(), b"old")
            self.assertEqual(set(path.parent.iterdir()), {self.path, old})
            old.unlink()

    def test_video_rejects_resizing(self):
        path = self.path.with_suffix(".gif")
        trace = Mock(side_effect=[solid((0, 0, 0)), solid((0, 0, 0), width=4)])
        with self.assertRaisesRegex(ValueError, "dimensions"):
            render_animation(self.path, path, trace, frames=2, fps=10)
        self.assertFalse(path.exists())

    def test_bad_arguments_and_destination(self):
        trace = Mock()
        for key, value in (("frames", 0), ("fps", 1001), ("frames", 10001), ("fps", -1)):
            with self.assertRaisesRegex(ValueError, key):
                render_animation(self.path, self.out, trace, **{key: value})
        with self.assertRaisesRegex(ValueError, "PNG"):
            render_animation(self.path, self.path.with_suffix(".mp4"), trace)
        script = self.path.with_name("my scene_0001.png")
        script.write_bytes(self.path.read_bytes())
        with self.assertRaisesRegex(ValueError, "distinct"):
            render_animation(script, self.out, trace, frames=2)
        self.assertEqual(script.read_bytes(), self.path.read_bytes())
        trace.assert_not_called()
