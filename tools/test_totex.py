"""Run with python tools/test_totex.py. Only Pillow and the stdlib are needed."""
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

from totex import main, rgbe_rows, rgb8, rle


class TextureTests(unittest.TestCase):
    def test_packet_boundaries(self):
        for size in (1, 3, 4, 126, 127, 128, 129, 130, 131, 254, 255):
            # Include LF so dot-based matchers cannot silently skip a channel value.
            full, tail = divmod(size, 127)
            encoded = b"\xff\n" * full
            if tail >= 4:
                encoded += bytes([128 + tail, 10])
            elif tail:
                encoded += bytes([tail]) + b"\n" * tail
            self.assertEqual(rle(b"\n" * size), encoded)
        literal = bytes(range(128))
        self.assertEqual(rle(literal + b"ab" + b"x" * 4), b"\x80" + literal + b"\x02ab\x84x")
        self.assertEqual(rle(b""), b"")

    def test_rgbe_matches_scalar_conversion(self):
        # Exercise every (maximum byte, channel byte) pair, including black.
        image = Image.new("RGB", (256, 256))
        image.putdata([(r, g, min(r, g)) for r in range(256) for g in range(256)])
        for linear in (False, True):
            lut = [v / 255 if linear else ((v / 255) / 12.92 if v <= 10
                   else ((v / 255 + 0.055) / 1.055) ** 2.4) for v in range(256)]
            rows = list(rgbe_rows(image, lut))
            self.assertEqual(len(rows), 256)
            for y, row in enumerate(rows):
                expected = bytearray()
                for x in range(256):
                    values = (lut[y], lut[x], lut[min(x, y)])
                    peak = max(values)
                    if not peak:
                        expected.extend(b"\0" * 4)
                        continue
                    f, e = math.frexp(peak)
                    scale = f * 256 / peak
                    expected.extend(min(255, int(v * scale)) for v in values)
                    expected.append(e + 128)
                self.assertEqual(b"".join(map(bytes, zip(*row))), expected)

    def test_final_partial_strip(self):
        image = Image.new("RGB", (1024, 257), (255, 0, 0))
        image.putpixel((1023, 256), (0, 0, 255))
        rows = list(rgbe_rows(image, [v / 255 for v in range(256)]))
        self.assertEqual(len(rows), 257)
        self.assertEqual([ch[-1] for ch in rows[255]], [128, 0, 0, 129])
        self.assertEqual([ch[-1] for ch in rows[256]], [0, 0, 128, 129])

    def test_deep_images_scale_down_instead_of_clipping(self):
        # A 16-bit grayscale map: 65535 -> white, 1000 -> 1000 >> 8 (Pillow's convert("RGB")
        # would clip both to white).
        im = Image.new("I;16", (3, 1))
        im.putdata([0, 1000, 65535])
        self.assertEqual(list(rgb8(im).getdata()), [(0, 0, 0), (3, 3, 3), (255, 255, 255)])
        # 32-bit values over 65535 are scaled by the image's peak.
        im = Image.new("I", (2, 1))
        im.putdata([0, 100000])
        self.assertEqual(list(rgb8(im).getdata()), [(0, 0, 0), (255, 255, 255)])
        # Floats: 0..1 maps to 0..255.
        im = Image.new("F", (2, 1))
        im.putdata([0.0, 1.0])
        self.assertEqual(list(rgb8(im).getdata()), [(0, 0, 0), (255, 255, 255)])

    def test_signed_tiff_keeps_positive_heights_and_clamps_negative_ones(self):
        for heights, expected in (
            ([-1, 0, 32768, 65535], [0, 0, 128, 255]),
            ([-1, 0, 50000, 100000], [0, 0, 127, 255]),
            ([-5, -4, -3, -2], [0, 0, 0, 0]),
        ):
            with self.subTest(heights=heights), tempfile.TemporaryDirectory() as d:
                # Compare the emitted Radiance texture with an equivalent 8-bit map.
                outputs = []
                for mode, samples in (("I", heights), ("L", expected)):
                    src = os.path.join(d, mode + ".tiff")
                    out = os.path.join(d, mode + ".hdr")
                    im = Image.new(mode, (8, 2))
                    im.putdata(samples * 4)
                    im.save(src)
                    main([src, out, "--linear"])
                    with open(out, "rb") as f:
                        outputs.append(f.read())
                self.assertEqual(*outputs)

    def test_float_tiff_nonfinite_samples_do_not_change_finite_heights(self):
        # Compare actual CLI output to the same map with the expected bytes.
        for heights, expected in (
            ([math.nan, -1.0, 2.0, 4.0], [0, 0, 128, 255]),
            ([2.0, 4.0, math.inf, -math.inf], [128, 255, 255, 0]),
            ([0.0, 0.5, 1.0, math.nan], [0, 128, 255, 0]),
            ([math.nan, -math.inf, math.nan, -math.inf], [0, 0, 0, 0]),
        ):
            with self.subTest(heights=heights), tempfile.TemporaryDirectory() as d:
                outputs = []
                for mode, samples in (("F", heights), ("L", expected)):
                    source = os.path.join(d, mode + ".tiff")
                    target = os.path.join(d, mode + ".hdr")
                    image = Image.new(mode, (8, 2))
                    image.putdata(samples * 4)
                    image.save(source)
                    result = subprocess.run(
                        [sys.executable, os.path.join(os.path.dirname(__file__), "totex.py"),
                         source, target, "--linear"], capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    with open(target, "rb") as f:
                        outputs.append(f.read())
                self.assertEqual(*outputs)

    def convert(self, im, *args):
        with tempfile.TemporaryDirectory() as d:
            src, out = os.path.join(d, "in.png"), os.path.join(d, "out.hdr")
            im.save(src)
            main([src, out, *args])
            with open(out, "rb") as f:
                data = f.read()
        head = re.match(rb"#\?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y (\d+) \+X (\d+)\n", data)
        self.assertIsNotNone(head)
        h, w = int(head.group(1)), int(head.group(2))
        return w, h, data[head.end():]

    def test_main_applies_photo_orientation(self):
        # Compare with the same decoded JPEG physically turned before conversion.
        im = Image.new("RGB", (32, 16), "blue")
        im.paste("red", (0, 0, 16, 8))
        with tempfile.TemporaryDirectory() as d:
            src, out = os.path.join(d, "in.jpg"), os.path.join(d, "out.hdr")
            for orientation, op in [(6, Image.Transpose.ROTATE_270), (2, Image.Transpose.FLIP_LEFT_RIGHT)]:
                with self.subTest(orientation=orientation):
                    exif = im.getexif()
                    exif[274] = orientation
                    im.save(src, exif=exif)
                    with Image.open(src) as photo:
                        expected = photo.transpose(op)
                    expected.info.clear()
                    main([src, out, "--max", "16"])
                    with open(out, "rb") as f:
                        data = f.read()
                    w, h, body = self.convert(expected, "--max", "16")
                    self.assertTrue(data.endswith(b"-Y %d +X %d\n" % (h, w) + body))

    def test_main_writes_readable_scanlines(self):
        w, h, body = self.convert(Image.new("RGB", (100, 50), (200, 100, 50)))
        self.assertEqual((w, h), (100, 50))
        # Each scanline: the 2 2 w RLE marker, then three channels of RLE packets.
        pos = 0
        for _ in range(h):
            self.assertEqual(body[pos:pos + 4], bytes((2, 2, w >> 8, w & 255)))
            pos += 4
            for _ in range(4):  # R, G, B and the shared exponent
                got = 0
                while got < w:
                    n = body[pos]
                    pos += 1
                    if n > 128:
                        pos += 1
                        got += n - 128
                    else:
                        pos += n
                        got += n
        self.assertEqual(pos, len(body))

    def test_max_keeps_strips_in_proportion(self):
        for size, want in [((128, 8), (32, 2)), ((128, 16), (32, 4)),
                           ((128, 2), (32, 2)), ((8, 128), (2, 32)),
                           ((28, 128), (7, 32)), ((32, 128), (8, 32))]:
            with self.subTest(size=size):
                im = Image.new("RGB", size, "red")
                im.paste("blue", (0, im.height // 2, im.width, im.height))
                result = self.convert(im, "--max", "32")
                self.assertEqual(result[:2], want)
                self.assertEqual(result, self.convert(im.resize(want, Image.LANCZOS)))

    def test_narrow_scanlines_are_flat_rgbe(self):
        for width in range(2, 8):
            with self.subTest(width=width):
                im = Image.new("RGB", (width, 2), "black")
                im.putpixel((0, 0), (4, 4, 255))
                im.putpixel((width - 1, 1), (255, 0, 0))
                w, h, body = self.convert(im, "--linear")
                self.assertEqual((w, h), im.size)
                self.assertEqual(body, bytes((2, 2, 128, 129)) + bytes(4 * (2 * w - 2))
                                 + bytes((128, 0, 0, 129)))

    def test_bob_minimum_dimensions(self):
        im = Image.new("RGB", (4, 1), "white")
        self.assertEqual(self.convert(im), (4, 2, bytes((128, 128, 128, 129)) * 8))
        self.assertEqual(self.convert(im, "--max", "2")[:2], (2, 2))
        with self.assertRaisesRegex(SystemExit, "at least 2"):
            self.convert(im, "--max", "1")

    def test_main_refuses_a_width_radiance_cannot_encode(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "in.png")
            Image.new("L", (40000, 2)).save(src)
            with self.assertRaises(SystemExit) as e:
                main([src, os.path.join(d, "out.hdr"), "--max", "100000"])
            self.assertIn("32767", str(e.exception))


if __name__ == "__main__":
    unittest.main()
