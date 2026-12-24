"""snow(), rain(), fog() and wind(): how much falls, what hides it, which way it goes, and how bright a lamp's halo is."""
import math
import unittest

from test_fur import apart, evaluate, picture, pictures

SIZE = 72
DARK = "world(color=(0,0,0))\n"
LOOK = "render(size=(%d,%d), spp=%d, ground=false, denoise=false, tonemap=\"none\", exposure=0, bloom=0, clamp=0, threads=2)\n"
CAM = "camera((0,-4,1.5), (0,0,1.5), fov=40, aperture=0)\n"
FAR = "p = box(0.1) | move(0,300,0)\n"
SUN = "sun((0,1,-1), strength=3)\n"


def linear(pixels):
    """The green of each pixel in linear light."""
    return [c / 12.92 if c < 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (p[1] / 255 for p in pixels)]


def mean(pixels):
    x = linear(pixels)
    return sum(x) / len(x)


def look(spp=2):
    return LOOK % (SIZE, SIZE, spp)


def slant(pixels):
    """How much more a picture changes from row to row than along the rows."""
    x = [p[1] for p in pixels]
    at = range(SIZE - 1)
    down = sum(abs(x[(y + 1) * SIZE + i] - x[y * SIZE + i]) for y in at for i in at)
    along = sum(abs(x[y * SIZE + i + 1] - x[y * SIZE + i]) for y in at for i in at)
    return down / along


class Weather(unittest.TestCase):
    def test_more_falls_when_asked(self):
        one, two, none = (mean(picture(FAR + CAM + DARK + SUN + "snow(%s, fog=0, drift=0)\n" % k + look())) for k in (1, 2, 0))
        self.assertEqual(none, 0)
        self.assertGreater(one, 0.0005)
        self.assertAlmostEqual(two / one, 2, delta=0.35)

    def test_things_hide_what_is_behind_them(self):
        wall = "p = box(9,0.1,9) | move(0,-3.7,0) | mat('m', color=(0,0,0), roughness=1)\n"
        still, snow = (picture(wall + CAM + "world(color=(0.2,0.2,0.2))\n" + s + look()) for s in ("", "snow(3, fog=0, drift=0)\n"))
        self.assertLess(apart(still, snow), 0.4)
        open_, snow = (picture(FAR + CAM + "world(color=(0.05,0.05,0.05))\n" + SUN + s + look()) for s in ("", "snow(3, fog=0, drift=0)\n"))
        self.assertGreater(apart(open_, snow), 0.8)

    def test_wind_drives_what_falls(self):
        for what in ("snow", "rain"):
            calm, storm = (slant(picture(FAR + CAM + DARK + SUN + "%s(2, wind=(%s,0,0), gust=0, fog=0, drift=0)\n" % (what, k) + look())) for k in (0, 25))
            self.assertLess(calm, 1, what)
            self.assertGreater(storm, 1.15, what)

    def test_a_film_goes_on_smoothly(self):
        """A moment later the flakes have moved a little, much later they are elsewhere."""
        text = FAR + CAM + DARK + SUN + "snow(1, wind=3, fog=0, drift=0)\n" + look()
        near, later = (apart(*pictures(text, "--frames", "2", "--fps", k)) for k in ("1000", "4"))
        self.assertLess(near, 0.5 * later)

    def test_halo_is_as_bright_as_worked_out(self):
        # A lamp 4 m off in thin fog: the light met `u` metres from the point nearest to it, sent on by the
        # fog, added up along the ray of each pixel.
        fog, power, g = 0.01, 400, 0.8
        got = linear(picture(FAR + "camera((0,-4,0), (0,0,0), fov=40, aperture=0)\n" + DARK + "light('point', at=(0,0,0), power=%d, radius=0.001)\nfog(%s)\n" % (power, fog) + look(64)))
        ratio = []
        for deg in (6, 9, 12, 15):
            h, b = 4 * math.sin(math.radians(deg)), 4 * math.cos(math.radians(deg))
            want, n = 0, 4000
            for i in range(n):
                t = 60 * (i + 0.5) / n
                r2 = h * h + (t - b) ** 2
                c = (b - t) / math.sqrt(r2)
                ahead = (0.5 + 0.5 * (1 - g * g) / (1 + g * g - 2 * g * c) ** 1.5) / (4 * math.pi)
                want += power / (4 * math.pi * r2) * fog * ahead * math.exp(-fog * t) * 60 / n
            # The mean of the ring there, as the fog drifts in banks.
            k = math.tan(math.radians(deg)) / math.tan(math.radians(20)) * SIZE / 2
            ring = [got[y * SIZE + x] for y in range(SIZE) for x in range(SIZE) if abs(math.hypot(x + 0.5 - SIZE / 2, y + 0.5 - SIZE / 2) - k) < 0.8]
            ratio.append(sum(ring) / len(ring) / want)
        self.assertAlmostEqual(sum(ratio) / len(ratio), 1, delta=0.1, msg=str(ratio))

    def test_wind_moves_fur(self):
        ball = "ball = sphere(0.1, segs=24) | mat('c', color=(0.8,0.5,0.2), wear=0) | fur(length=0.05)\ncamera((0,-0.9,0), (0,0,0), fov=22, aperture=0)\nworld(color=(1,1,1), strength=0.5)\n"
        # Hair that hung below the ball is blown to the side.
        calm, blown = (sum(p[2] < 160 for p in picture(ball + s + look(8))[66 * SIZE:]) for s in ("", "wind(12)\n"))
        self.assertGreater(calm, 20)
        self.assertLess(blown, 0.5 * calm)

    def test_rain_wets_the_ground(self):
        floor = "p = box(9,9,0.1) | mat('m', color=(0.6,0.6,0.6), roughness=0.9, wear=0)\ncamera((0,0,5), (0,0.01,0), fov=40, aperture=0)\nworld(color=(0.5,0.5,0.5))\n"
        dry, wet = (mean(picture(floor + s + look(8))) for s in ("", "rain(0.001, fog=0)\n"))
        self.assertLess(wet, 0.85 * dry)

    def test_units_do_not_matter(self):
        text = "%sp = box(400) | move(0,0,1500)\ncamera((0,-4000,1500), (0,0,1500), fov=40, aperture=0)\nsun((0,1,-1), strength=3)\nsnow(3)\n" + look()
        metres = text.replace("400)", "0.4)", 1).replace("4000", "4").replace("1500", "1.5")
        self.assertLess(apart(picture(text % 'units("mm")\n'), picture(metres % "")), 0.1)

    def test_wrong_values_are_told(self):
        for call, told in (("snow(amont=2)", "did you mean 'amount'"), ("wind('west')", "'speed' must be"), ("rain(size='a')", "'size' must be a number")):
            r = evaluate("p = box(1)\n" + call + "\n")
            self.assertNotEqual(r.returncode, 0, call)
            self.assertIn(told, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
