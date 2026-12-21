import io
import time
import unittest

from PIL import Image

from token_tv import arcade, display, live
from token_tv.lockbox import Box
from token_tv.sample import D, snapshot


class SceneFaces(unittest.TestCase):
    def test_collection_on_custom_faces(self):
        data = snapshot(time.time(), [('codex_a', 'A', 'codex', [('WEEK', 50, D)])])
        strip = tuple(Image.new('RGB', (120, 71), c) for c in ('white',) * 80)
        box = Box('Fixture', 'unique', 'codex_a', strip, 6, intro=False)
        for face in ('system2', 'system2-classic'):
            with self.subTest(face=face):
                self.assertIn(face, display.SCENE_STYLES)
                raw = display.render_page(data, 0, face, egg=box)
                self.assertLessEqual(len(raw), arcade.BUDGET)
                gif = Image.open(io.BytesIO(raw))
                self.assertEqual((gif.format, gif.size), ('GIF', (240, 240)))
                # Even a still fixture has its own moving instruments, bars or playhead.
                self.assertGreater(gif.n_frames, 1)
                first = gif.convert('RGB')
                gif.seek(gif.n_frames // 4)
                later = gif.convert('RGB')
                self.assertNotEqual(first.crop(live.STAGE).tobytes(), later.crop(live.STAGE).tobytes())
                self.assertEqual(first.crop((0, 0, 240, 28)).tobytes(), later.crop((0, 0, 240, 28)).tobytes())
                self.assertEqual(arcade.gif_seconds(raw), arcade.gif_seconds(live.keepsake(raw)))
