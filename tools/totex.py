#!/usr/bin/env python3
"""Converts a photo (JPEG, PNG, anything PIL reads) into the Radiance .hdr texture Bob reads
for mat(texture=, rough_tex=, bump_tex=, clearcoat_tex=).

    tools/totex.py in.jpg out.hdr [--max 1024] [--linear]

Colour photos are sRGB and get decoded to linear light; pass --linear for data maps
(roughness, bump/height, clearcoat weight) so their values pass through unchanged. --max caps the longer side (minimum 2).
"""
import array
import math
import re
import sys

from PIL import Image, ImageChops, ImageOps


# Radiance packets contain 4..127 repeated bytes or 1..128 literal bytes.
_RUN = re.compile(rb"(.)\1{3,126}", re.DOTALL)


def rle(row):
    """Radiance run-length coding of one channel of one scanline."""
    out = bytearray()

    def literals(start, end):
        for i in range(start, end, 128):
            n = min(128, end - i)
            out.append(n)
            out.extend(row[i:i + n])

    pos = 0
    for run in _RUN.finditer(row):
        start, end = run.span()
        if pos < start:
            literals(pos, start)
        out.append(128 + end - start)
        out.append(row[start])
        pos = end
    if pos < len(row):
        literals(pos, len(row))
    return out


def rgbe_rows(im, lut):
    """Yield the four channel rows in Radiance order."""
    # Both transfer curves are monotone, so the brightest input byte
    # determines the shared exponent. For a given exponent the original
    # frexp scale is constant. Apply that scale with Pillow in bulk.
    exponents = [0]  # Black
    scales = {}
    for m in lut[1:]:
        fraction, e = math.frexp(m)
        exponents.append(e + 128)
        scales[e + 128] = fraction * 256 / m

    # Limit temporary image storage to 256K pixels per strip (at least one row).
    w, h = im.size
    rows = max(1, 262144 // w)
    for top in range(0, h, rows):
        strip = im.crop((0, top, w, min(h, top + rows)))
        r, g, b = strip.split()
        peak = ImageChops.lighter(ImageChops.lighter(r, g), b)
        exp = peak.point(exponents)
        rgb = Image.new("RGB", strip.size)
        for e, count in enumerate(exp.histogram()):
            if e and count:
                table = [min(255, int(v * scales[e])) for v in lut]
                mask = exp.point([255 if x == e else 0 for x in range(256)])
                rgb.paste(strip.point(table * 3), mask=mask)

        channels = [plane.tobytes() for plane in (*rgb.split(), exp)]
        for y in range(strip.height):
            yield [c[y * w:(y + 1) * w] for c in channels]


def rgb8(im):
    """The image as 8-bit RGB. Deeper data (16-bit PNGs and the like) is scaled down, not
    clipped: convert("RGB") turns every value over 255 into white."""
    if im.mode == "F":
        vals = array.array("f", im.tobytes())
        # NoData samples in floating-point maps must not set the scale.
        hi = max((v for v in vals if math.isfinite(v)), default=0.0)
        scale = 255 / hi if hi > 1 else 255
        def to_byte(v):
            if not math.isfinite(v):
                return 255 if v > 0 else 0  # +inf is white; -inf and NaN are black.
            return min(255, max(0, round(v * scale)))

        im = Image.frombytes("L", im.size, bytes(to_byte(v) for v in vals))
    elif im.mode in ("I;16", "I;16L", "I;16B", "I;16N"):
        # The high byte is exactly v >> 8, without expanding each sample to 32 bits.
        big = im.mode == "I;16B" or (im.mode == "I;16N" and sys.byteorder == "big")
        high = 0 if big else 1
        im = Image.frombytes("L", im.size, im.tobytes()[high::2])
    elif im.mode.startswith("I"):
        # Pillow mode I stores signed integers, so negatives must not set the peak.
        vals = array.array("i", im.convert("I").tobytes())
        hi = max(vals, default=0)
        if hi > 65535:
            im = Image.frombytes("L", im.size, bytes(v * 255 // hi if v > 0 else 0 for v in vals))
        else:
            im = Image.frombytes("L", im.size, bytes(v >> 8 if v > 0 else 0 for v in vals))
    return im.convert("RGB")


def main(a):
    if len(a) < 2:
        sys.exit(__doc__)
    cap = int(a[a.index("--max") + 1]) if "--max" in a else 1024
    if cap < 2:
        sys.exit("totex: --max must be at least 2 for Bob textures")
    with Image.open(a[0]) as source:
        # Radiance has no EXIF orientation tag, so bake it into the pixels.
        im = rgb8(ImageOps.exif_transpose(source))
    s = min(1.0, cap / max(im.size))
    # Bob needs at least two pixels along each axis.
    w, h = max(2, round(im.width * s)), max(2, round(im.height * s))
    if w > 32767:
        sys.exit("totex: the image is %d pixels wide; a Radiance scanline holds at most 32767. Lower --max." % w)
    if (w, h) != im.size:
        im = im.resize((w, h), Image.LANCZOS)
    lut = [v / 255 if "--linear" in a else ((v / 255) / 12.92 if v <= 10 else ((v / 255 + 0.055) / 1.055) ** 2.4) for v in range(256)]
    out = bytearray(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y %d +X %d\n" % (h, w))
    for row in rgbe_rows(im, lut):
        if w < 8:  # Radiance uses flat RGBE pixels below the RLE scanline minimum.
            for pixel in zip(*row):
                out.extend(pixel)
            continue
        out += bytes((2, 2, w >> 8, w & 255))
        for channel in row:
            out += rle(channel)
    with open(a[1], "wb") as f:
        f.write(out)


if __name__ == "__main__":
    main(sys.argv[1:])
