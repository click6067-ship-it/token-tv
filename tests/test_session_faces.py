"""The session screens and the loop GIF they go in (sample data only)."""
import argparse
import unittest
from contextlib import redirect_stdout
from io import StringIO

from PIL import Image

from helpers import temp_dir
from token_tv import cli
from token_tv.session_faces import SESSION_STYLES, render_session
from token_tv.sessions import Session, Task

NOW = 1_800_000_000.0
TASKS = [('Read the code', 'completed'), ('Write the tests', 'completed'), ('Swap the HTTP client', 'completed'),
         ('Fix the webhooks', 'in_progress'), ('Run the full suite', 'pending'), ('Open the PR', 'pending')]


def session(state, at=NOW - 60, title='Migrate payments API', tasks=TASKS, key='k'):
    if state == 'done':
        tasks = [(t, 'completed') for t, _ in tasks]
    return Session(key=key, title=title, tasks=tuple(Task(t, s) for t, s in tasks), state=state, last_activity=at)


def red_band(image):
    return sum(1 for x in range(240) for y in range(14)
               if image.getpixel((x, y))[0] > 180 and image.getpixel((x, y))[1] < 80 and image.getpixel((x, y))[2] < 80)


class RenderSessionTests(unittest.TestCase):
    def test_both_styles_render_240_rgb_for_every_state(self):
        for style in SESSION_STYLES:
            for state in ('working', 'stopped', 'done'):
                image = render_session(session(state), style, 1, 2, NOW)
                self.assertEqual((image.size, image.mode), ((240, 240), 'RGB'), (style, state))

    def test_stopped_has_red_band_others_do_not(self):
        for style in SESSION_STYLES:
            self.assertGreater(red_band(render_session(session('stopped'), style, 1, 1, NOW)), 500, style)
            self.assertLess(red_band(render_session(session('working'), style, 1, 1, NOW)), 50, style)

    def test_same_ten_minute_step_same_pixels(self):
        for style in SESSION_STYLES:
            a = render_session(session('stopped', at=NOW - 700), style, 1, 1, NOW)
            b = render_session(session('stopped', at=NOW - 700), style, 1, 1, NOW + 400)  # still '10m'
            c = render_session(session('stopped', at=NOW - 700), style, 1, 1, NOW + 600)  # now '20m'
            self.assertEqual(a.tobytes(), b.tobytes(), style)
            self.assertNotEqual(a.tobytes(), c.tobytes(), style)

    def test_progress_changes_the_picture(self):
        moved = [(t, 'completed' if n < 4 else s) for n, (t, s) in enumerate(TASKS)]
        for style in SESSION_STYLES:
            self.assertNotEqual(render_session(session('working'), style, 1, 1, NOW).tobytes(),
                                render_session(session('working', tasks=moved), style, 1, 1, NOW).tobytes(), style)

    def test_hard_text_does_not_break(self):
        tasks = [('Ação com acentuação 🎉 ' * 4, 'in_progress')] + [(f'step {n}', 'pending') for n in range(12)]
        hard = session('working', title='🚀 ' + 'Título enorme ' * 10, tasks=tasks)
        for style in SESSION_STYLES:
            self.assertEqual(render_session(hard, style, 3, 3, NOW).size, (240, 240))

    def test_unknown_style(self):
        with self.assertRaises(ValueError):
            render_session(session('working'), 'grid', 1, 1, NOW)


class DemoTests(unittest.TestCase):
    def test_demo_writes_session_previews(self):
        out = temp_dir(self)
        with redirect_stdout(StringIO()):
            self.assertEqual(cli.demo(argparse.Namespace(out=str(out), scale=1)), 0)
        for name in ('demo-sessions-list.png', 'demo-sessions-list-stopped.png',
                     'demo-sessions-mascot.png', 'demo-sessions-mascot-stopped.png'):
            with Image.open(out / name) as image:
                self.assertEqual(image.size, (240, 240), name)


if __name__ == '__main__':
    unittest.main()
