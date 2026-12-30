"""BOB=/path/to/bob python3 tools/test_glb_bake.py (NumPy and Pillow)."""
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from glb_uv import read_glb

try:
    import numpy as np
    from PIL import Image
except ImportError:
    np = None
else:
    import glb_bake

TOOL = Path(__file__).resolve().with_name('glb_bake.py')
BOB = shutil.which(os.environ.get('BOB', 'bob'))
if BOB:
    BOB = str(Path(BOB).resolve())
OXIDE = 'mat("oxide", color="#C74325", color2="#80301E", shader="noise", scale=21, bump=0.28, metallic=0.25, roughness=0.48)'
SAMPLE = f'sample = box(1,1,1) | {OXIDE} | unwrap()\n'


def texture(doc, binary, mesh):
    i = doc['meshes'][mesh]['primitives'][0]['material']
    pbr = doc['materials'][i]['pbrMetallicRoughness']
    tex = doc['textures'][pbr['baseColorTexture']['index']]
    img = doc['images'][tex['source']]
    view = doc['bufferViews'][img['bufferView']]
    start = view.get('byteOffset', 0)
    return Image.open(io.BytesIO(binary[start:start + view['byteLength']]))


@unittest.skipIf(np is None, 'needs numpy and Pillow')
class Raster(unittest.TestCase):
    def test_padding_stops_at_other_islands(self):
        pixels = np.zeros((9, 12, 3), dtype=np.uint8)
        pixels[3, 3], pixels[3, 6] = (255, 0, 0), (0, 255, 0)
        filled = pixels.any(axis=2)
        glb_bake.extend(pixels, filled, 2)
        self.assertEqual(tuple(pixels[1, 1]), (255, 0, 0))
        self.assertEqual(tuple(pixels[3, 4]), (255, 0, 0))
        self.assertEqual(tuple(pixels[3, 5]), (0, 255, 0))
        self.assertEqual(tuple(pixels[3, 6]), (0, 255, 0))
        self.assertFalse(filled[3, 0])

    def test_shared_edge_and_roundoff_at_the_border(self):
        # Very thin parts from unwrap() can have a V a few ulps below 0.
        uv = np.array([[0, -2.22e-16], [1, 0], [1, 1], [0, 1]])
        tri = np.array([[0, 1, 2], [0, 2, 3]])
        props = dict(bob_color=[1, 0, 0], bob_color2=[1, 0, 0], bob_scale=1)
        im = glb_bake.bake_map(np.zeros((4, 3)), uv, tri, props, 8, 0)
        self.assertEqual(im.tobytes(), bytes([255, 0, 0]) * 64)

    def test_strip_thinner_than_a_pixel_is_not_black(self):
        uv = np.array([[0, 0], [.25, 0], [.25, .25], [0, .25], [.9, .2002], [.25, .2001], [.25, .2003]])
        tri = np.array([[0, 1, 5], [0, 5, 6], [0, 6, 2], [0, 2, 3], [5, 4, 6]])
        props = dict(bob_color=[1, 0, 0], bob_color2=[1, 0, 0], bob_scale=1)
        im = glb_bake.bake_map(np.zeros((7, 3)), uv, tri, props, 64, 4)
        self.assertEqual(im.getpixel((50, 12)), (255, 0, 0))

    def test_bad_or_too_small_islands(self):
        pos = np.zeros((6, 3))
        tri = np.array([[0, 1, 2], [3, 4, 5]])
        first = [[0, 0], [.5, 0], [0, .5]]
        for reason, second in [
            ('overlapping', first),
            ('degenerate', [[0, 0]] * 3),
            ('0..1', [[1, 0], [1, 1], [2, 0]]),
            ('increase --size', [[1, 1], [1, .999], [.999, 1]]),
        ]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                glb_bake.bake_map(pos, np.array(first + second), tri, {}, 32, 4)


@unittest.skipUnless(BOB and np is not None, 'needs Bob, numpy and Pillow')
class Bake(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.src = self.folder / 'scene.pipe'
        self.dst = self.folder / 'output.glb'

    def run_tool(self, src, *args, ok=True):
        r = subprocess.run([sys.executable, TOOL, src, self.dst, *args], cwd=self.folder,
                           env=dict(os.environ, BOB=BOB), capture_output=True, text=True)
        self.assertEqual(r.returncode == 0, ok, r.stderr)
        return r.stderr

    def test_issue_229_preserves_geometry_and_pbr(self):
        self.src.write_text(SAMPLE)
        raw = self.folder / 'plain.glb'
        subprocess.run([BOB, 'eval', '--scene', '-q', '--out', raw, self.src], check=True)
        before = raw.read_bytes()
        old, buf = read_glb(raw)
        self.assertNotIn('images', old)
        self.run_tool(raw, '--size', '64')
        self.assertEqual(raw.read_bytes(), before)
        doc, data = read_glb(self.dst)
        self.assertEqual(data[:len(buf)], buf)
        for key in ('meshes', 'nodes', 'accessors'):
            self.assertEqual(doc[key], old[key])
        last = doc['bufferViews'][-1]
        self.assertEqual(doc['buffers'][0]['byteLength'], last['byteOffset'] + last['byteLength'])
        pbr = doc['materials'][0]['pbrMetallicRoughness']
        self.assertEqual(pbr.get('baseColorFactor', [1] * 4), [1] * 4)
        self.assertEqual((pbr['metallicFactor'], pbr['roughnessFactor']), (.25, .48))
        image = texture(doc, data, 0)
        self.assertEqual((image.format, image.size), ('PNG', (64, 64)))
        self.assertGreater(len(image.getcolors(4096)), 30)
        self.assertEqual(doc['samplers'][doc['textures'][0]['sampler']], {'wrapS': 33071, 'wrapT': 33071})
        self.run_tool(self.src, '--size', '64')
        self.assertEqual(read_glb(self.dst), (doc, data))

    def test_imported_uvs_and_shader_coordinates(self):
        (self.folder / 'face.obj').write_text(
            'v -1 -1 0\nv 1 -1 0\nv 1 1 0\nv -1 1 0\nvt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nf 1/1 2/2 3/3 4/4\n')
        self.src.write_text(f'units("mm")\np = load("face.obj") | move(3,4,5) | {OXIDE}\n')
        self.run_tool(self.src, '--size', '4')
        image = texture(*read_glb(self.dst), 0)
        # CPU eval_material + srgb at Bob-space (±.75, ±.75, 0), relative to the centre.
        self.assertEqual([image.getpixel(p) for p in [(0, 0), (3, 0), (0, 3), (3, 3)]],
                         [(158, 55, 33), (175, 60, 34), (174, 60, 34), (153, 54, 32)])

    def test_shared_material_and_skipped_parts(self):
        self.src.write_text(SAMPLE + f'''
other = box(3,1,2,at=(4,0,0)) | {OXIDE} | unwrap()
bare = box(1,at=(6,0,0)) | {OXIDE}
moving = box(1,at=(8,0,t)) | {OXIDE} | unwrap()
pane = box(1,at=(10,0,0)) | mat("glass",shader="noise") | unwrap()
render(frames=3, fps=3)
''')
        errors = self.run_tool(self.src, '--size', '64')
        for name in ('bare', 'moving', 'pane'):
            self.assertIn('kept ' + name, errors)
        doc, data = read_glb(self.dst)
        self.assertEqual(len(doc['images']), 2)
        self.assertNotEqual(texture(doc, data, 0).tobytes(), texture(doc, data, 1).tobytes())
        self.assertTrue(doc['animations'])
        for mesh in doc['meshes'][2:]:
            mat = doc['materials'][mesh['primitives'][0]['material']]
            self.assertNotIn('baseColorTexture', mat['pbrMetallicRoughness'])
            self.assertEqual(mat['extras']['bob_shader'], 'noise')

    def test_scaled_copies_are_kept(self):
        self.src.write_text('units("mm")\n' + SAMPLE + '''
same = inst(sample, at=[(3,0,0),(6,0,0)])
big = inst(sample, at=[(0,3,0),(0,6,0)], scale=[(1,1,1),(2,2,2)])
''')
        errors = self.run_tool(self.src, '--size', '64')
        self.assertIn('a scaled copy', errors)
        self.assertEqual(errors.count('kept'), 1, errors)

    def test_no_output_on_failure(self):
        self.src.write_text(f'part = box(1) | {OXIDE}')
        self.dst.write_bytes(b'previous')
        self.assertIn('unwrap()', self.run_tool(self.src, ok=False))
        self.assertIn('--size', self.run_tool(self.src, '--size', '0', ok=False))
        self.assertEqual(self.dst.read_bytes(), b'previous')


if __name__ == '__main__':
    unittest.main()
