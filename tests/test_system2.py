import time
import unittest

from token_tv.display import STYLES, render_page
from token_tv.sample import D, H, snapshot
from token_tv.themes import RENDERERS, SYS_BLACK, SYS_WHITE, render_system2


def data(*accounts, status=None):
    snap = snapshot(time.time(), list(accounts))
    for key, value in (status or {}).items():
        snap['accounts'][key]['status'] = value
    return snap


CLAUDE = ('claude_a', 'CLAUDE A', 'claude', [('5H', 41, 2 * H), ('WEEK', 86, 3 * D)])
CASES = [
    [CLAUDE],
    [('claude_a', 'CLAUDE A', 'claude', [('WEEK', 86, 13 * D)])],
    [('grok_a', 'GROK A', 'grok', [])],
    [CLAUDE, ('codex_a', 'CODEX A', 'codex', [('WINDOW', 30, 6 * D)])],
    [CLAUDE, ('codex_a', 'CODEX A', 'codex', [('WEEK', 91, D)]), ('grok_a', 'GROK A', 'grok', [('BUDGET', 18, 12 * D)])],
    [CLAUDE, ('claude_b', 'CLAUDE B', 'claude', [('WEEK', 12, 12 * D)]), ('codex_a', 'CODEX A', 'codex', [('WEEK', 97, H)]),
     ('grok_a', 'GROK A', 'grok', [])],
]


class System2Tests(unittest.TestCase):
    def test_listed_as_a_style(self):
        self.assertIn('system2', STYLES)
        self.assertIs(RENDERERS['system2'], render_system2)
        self.assertTrue(render_page(data(CLAUDE), style='system2').startswith(b'\xff\xd8'))

    def test_every_account_count_renders_a_one_bit_clock_frame(self):
        for accounts in CASES:
            with self.subTest(count=len(accounts), shape=accounts[-1][3]):
                image = render_system2(data(*accounts, status={'claude_b': 'stale'} if len(accounts) == 4 else None))
                self.assertEqual(image.size, (240, 240))
                self.assertLessEqual(set(image.getdata()), {SYS_BLACK, SYS_WHITE})

    def test_an_old_reading_looks_different_from_a_fresh_one(self):
        accounts = [('claude_a', 'CLAUDE A', 'claude', [('WEEK', 60, 3 * D)])]
        self.assertNotEqual(render_system2(data(*accounts)).tobytes(),
                            render_system2(data(*accounts, status={'claude_a': 'stale'})).tobytes())

    def test_more_use_draws_a_darker_gauge(self):
        def ink(used):
            image = render_system2(data(('codex_a', 'CODEX A', 'codex', [('WEEK', used, D)]),
                                        ('grok_a', 'GROK A', 'grok', [('BUDGET', 0, D)]),
                                        ('claude_a', 'CLAUDE A', 'claude', [('WEEK', 0, D)])))
            return sum(1 for p in image.getdata() if p == SYS_BLACK)
        self.assertLess(ink(30), ink(65))
        self.assertLess(ink(65), ink(95))


class System2MomentTests(unittest.TestCase):
    ONE = [('claude_a', 'CLAUDE A', 'claude', [('5H', 41, 2 * H), ('WEEK', 67, 3 * D)])]

    def drawn(self, what, mark, accounts=None):
        from token_tv import moments
        return render_system2(moments.overlay(data(*(accounts or self.ONE)), what, mark))

    def test_takes_the_agents_moments(self):
        from token_tv.display import MOMENT_STYLES
        self.assertIn('system2', MOMENT_STYLES)

    def test_each_moment_changes_the_picture_and_stays_one_bit(self):
        plain = self.drawn(None, None)
        cases = {
            'needs': (('needs', 1), {'kind': 'needs', 'since': 0, 'level': 1}),
            'hey': (('needs', 3), {'kind': 'needs', 'since': 0, 'level': 3}),
            'failed': (('face', 'failed'), {'kind': 'failed'}),
            'deleted': (('state', 'drift', False, None), {'moment': {'kind': 'deleted', 'style': 'drift'}, 'word': None}),
            'word': (('state', None, False, 'PONDERING'), {'moment': None, 'word': 'PONDERING'}),
            'rude': (('state', None, True, None), {'moment': {'kind': 'rude'}, 'word': None}),
            'calm': (('calm',), {'kind': 'calm'}),
            'done': (('done', 'claude'), {'kind': 'done', 'at': 0}),
        }
        pictures = {}
        for name, (what, mark) in cases.items():
            with self.subTest(name):
                image = self.drawn(what, mark)
                self.assertNotEqual(image.tobytes(), plain.tobytes())
                self.assertLessEqual(set(image.getdata()), {SYS_BLACK, SYS_WHITE})
                pictures[name] = image.tobytes()
        self.assertEqual(len(set(pictures.values())), len(pictures))  # every scene its own

    def test_a_window_just_begun_shows_the_happy_computer_once(self):
        fresh = render_system2(data(('claude_a', 'CLAUDE A', 'claude', [('5H', 0, 5 * H - 30)])))
        later = render_system2(data(('claude_a', 'CLAUDE A', 'claude', [('5H', 0, 5 * H - 600)])))
        self.assertNotEqual(fresh.tobytes(), later.tobytes())
        settled = render_system2(data(('claude_a', 'CLAUDE A', 'claude', [('5H', 0, 5 * H - 601)])))
        self.assertEqual(later.tobytes(), settled.tobytes())  # past the first minutes it is the plain desk


    def test_the_hello_screen_names_the_service_that_came_back(self):
        claude = render_system2(data(('claude_a', 'CLAUDE A', 'claude', [('5H', 0, 5 * H - 30)])))
        codex = render_system2(data(('codex_a', 'CODEX A', 'codex', [('5H', 0, 5 * H - 30)])))
        canvas = (40, 60, 232, 200)  # the paint window's canvas: hello, then who is back
        self.assertNotEqual(claude.crop(canvas).tobytes(), codex.crop(canvas).tobytes())


class System2BootTests(unittest.TestCase):
    def test_starting_up_plays_once_and_rests_on_the_desk(self):
        import io
        from PIL import Image, ImageSequence
        snap = data(CLAUDE)
        gif = render_page(dict(snap, boot=True), style='system2')
        self.assertTrue(gif.startswith(b'GIF89a'))
        self.assertNotIn(b'NETSCAPE2.0', gif)  # no loop: it plays once
        frames = [f.convert('RGB') for f in ImageSequence.Iterator(Image.open(io.BytesIO(gif)))]
        self.assertGreater(len(frames), 3)
        self.assertEqual(frames[-1].tobytes(), render_system2(snap).tobytes())  # it ends on the usual desk
        self.assertLess(len(gif), 60_000)  # small enough to send in well under a second

    def test_without_the_boot_flag_it_is_the_usual_still(self):
        self.assertTrue(render_page(data(CLAUDE), style='system2').startswith(b'\xff\xd8'))


class System2MotionTests(unittest.TestCase):
    """Each moment goes to the clock as a short 1-bit loop; between moments, the still desk."""

    def frames(self, gif):
        import io
        from PIL import Image, ImageSequence
        image = Image.open(io.BytesIO(gif))
        return [(f.convert('RGB'), f.info.get('duration', 0)) for f in ImageSequence.Iterator(image)]

    def test_moments_move_in_short_one_bit_loops(self):
        from token_tv import moments
        one, two = [CLAUDE], [CLAUDE, ('codex_a', 'CODEX A', 'codex', [('5H', 84, 50 * 60), ('WEEK', 21, 5 * D)])]
        cases = {
            'needs': (one, ('needs', 2), {'kind': 'needs', 'since': 0, 'level': 2}),
            'failed': (one, ('face', 'failed'), {'kind': 'failed'}),
            'word': (two, ('state', None, False, 'NOODLING'), {'moment': None, 'word': 'NOODLING'}),
            'deleted': (one, ('state', 'drift', False, None), {'moment': {'kind': 'deleted', 'style': 'drift'}, 'word': None}),
            'done': (two, ('done', 'codex'), {'kind': 'done', 'at': 0}),
            'rude': (one, ('state', None, True, None), {'moment': {'kind': 'rude'}, 'word': None}),
            'calm': (one, ('calm',), {'kind': 'calm'}),
        }
        for name, (accounts, what, mark) in cases.items():
            with self.subTest(name):
                gif = render_page(moments.overlay(data(*accounts), what, mark), style='system2')
                self.assertTrue(gif.startswith(b'GIF89a'))
                shown = self.frames(gif)
                self.assertGreater(len(shown), 1)
                self.assertLessEqual(sum(ms for _, ms in shown), 5000)  # about Arcade's loop: the next picture waits on it
                self.assertTrue(all(ms >= 150 for _, ms in shown))  # never under the clock's tick
                for frame, _ in shown:
                    self.assertLessEqual({c for _, c in frame.getcolors()}, {(0, 0, 0), (255, 255, 255)})

    def test_a_limit_back_writes_hello(self):
        gif = render_page(data(('claude_a', 'CLAUDE A', 'claude', [('5H', 0, 5 * H - 30)])), style='system2')
        shown = self.frames(gif)
        self.assertGreater(len(shown), 5)
        self.assertNotEqual(shown[0][0].tobytes(), shown[-1][0].tobytes())  # an empty canvas first, hello last

    def test_the_quiet_desk_stays_a_still(self):
        self.assertTrue(render_page(data(CLAUDE), style='system2').startswith(b'\xff\xd8'))


class System2ArtworkTests(unittest.TestCase):
    def test_supplied_icons_have_native_masks(self):
        from token_tv.themes import SYS_ASSET_DIR, sys_art_size, sys_load_art
        if not SYS_ASSET_DIR.exists():
            self.skipTest('Optional local bitmap pack is absent')
        for name in ('document', 'folder', 'hard-drive', 'trash-empty', 'trash-full'):
            with self.subTest(name=name):
                art = sys_load_art(SYS_ASSET_DIR, name)
                self.assertEqual(sys_art_size(art), (32, 32))
                self.assertIsNotNone(art[1])

    def test_local_override_is_masked_without_resampling(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from PIL import Image, ImageDraw
        from token_tv.themes import sys_asset, sys_put
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, TOKENTV_SYSTEM2_ASSETS=folder):
            for kind, pixels in [('bitmaps', [0, 255, 255]), ('masks', [0, 255, 0])]:
                path = Path(folder) / kind
                path.mkdir()
                icon = Image.new('1', (3, 1))
                icon.putdata(pixels)
                icon.save(path / 'folder.png')
            image = Image.new('RGB', (3, 1), 'red')
            sys_put(ImageDraw.Draw(image), 0, 0, sys_asset('folder'))
            self.assertEqual(list(image.get_flattened_data()), [SYS_BLACK, SYS_WHITE, (255, 0, 0)])
            (Path(folder) / 'bitmaps' / 'document.png').write_bytes(b'broken')
            # A broken override must fall back to a valid base asset, even in a clean checkout.
            base = Path(folder) / 'fallback'
            for sub in ('bitmaps', 'masks'):
                (base / sub).mkdir(parents=True)
                (base / sub / 'document.png').write_bytes((Path(folder) / sub / 'folder.png').read_bytes())
            with patch('token_tv.themes.SYS_ASSET_DIR', base):
                self.assertIsNotNone(sys_asset('document')[1])

    def test_custom_animation_and_startup_caption(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from PIL import Image
        from token_tv.themes import sys_boot_box, sys_ticking
        desk = Image.new('RGB', (240, 240), SYS_WHITE)
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, TOKENTV_SYSTEM2_ASSETS=folder):
            base = Path(folder) / 'bitmaps'
            base.mkdir()
            Image.new('1', (4, 2), 0).save(base / 'startup-caption.png')
            self.assertEqual(sys_boot_box(.5).getpixel((118, 182)), SYS_BLACK)
            icon = Image.new('1', (8, 3), 255)
            icon.save(base / 'hourglass.png')
            for i in range(8):
                frame = icon.copy()
                frame.putpixel((i, 0), 0)
                frame.save(base / f'hourglass-{i}.png')
            frames, delays = sys_ticking(desk, 'WAIT', False)
            self.assertEqual(delays, [500] * 8)
            for i, frame in enumerate(frames):
                self.assertEqual(frame.getpixel((202 + i, 1)), SYS_BLACK)

    def test_drag_without_optional_artwork(self):
        from unittest.mock import patch
        with patch('token_tv.themes.sys_asset', return_value=None):
            self.check_drag()

    def test_drag_preserves_both_readings_and_finishes_on_full_trash(self):
        self.check_drag()

    def check_drag(self):
        from token_tv.themes import sys_dragging, sys_full_trash
        from PIL import ImageDraw
        desk = render_system2(data(CLAUDE))
        final = desk.copy()
        sys_full_trash(ImageDraw.Draw(final))
        frames, durations = sys_dragging(desk, final)
        self.assertNotEqual(frames[0], desk)
        self.assertNotEqual(frames[0], frames[2])
        for image in frames:
            for box in [(10, 75, 169, 116), (10, 158, 169, 199)]:
                self.assertEqual(image.crop(box), desk.crop(box))
        self.assertEqual(frames[-1], final)
        self.assertLessEqual(sum(durations), 5000)


class System2VariantTests(unittest.TestCase):
    def test_classic_is_local_and_render_choices_are_isolated(self):
        from concurrent.futures import ThreadPoolExecutor
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        import os
        from PIL import Image
        from token_tv.display import live_styles
        from token_tv.live import DisplayPreferences
        from token_tv.sources import load_config

        sample = data(CLAUDE)
        standard = render_page(sample, style='system2')
        with TemporaryDirectory() as folder, patch.dict(os.environ, TOKENTV_SYSTEM2_ASSETS=folder):
            root = Path(folder)
            icons = root / 'bitmaps'
            icons.mkdir()
            self.assertNotIn('system2-classic', live_styles())
            self.assertNotIn('system2-classic', STYLES)
            for name in ('menu-emblem', 'hard-drive', 'trash-empty', 'trash-full'):
                Image.new('1', (10, 10), 0).save(icons / (name + '.png'))
            path = root / 'sample.json'
            path.write_text('{"accounts":[{"key":"a","alias":"A","provider":"claude","email":"a@example.org"}]}')
            prefs = DisplayPreferences(path, load_config(path))
            self.assertIn('system2-classic', prefs.snapshot()['styles'])
            prefs.set_style('system2-classic')
            self.assertEqual(load_config(path)['display_style'], 'system2-classic')
            classic = render_page(sample, style='system2-classic')
            self.assertNotEqual(standard, classic)
            with ThreadPoolExecutor(2) as pool:
                result = list(pool.map(lambda s: render_page(sample, style=s), ['system2', 'system2-classic'] * 3))
            self.assertEqual(result, [standard, classic] * 3)
            (icons / 'menu-emblem.png').unlink()
            self.assertEqual(load_config(path)['display_style'], 'system2')


if __name__ == '__main__':
    unittest.main()
