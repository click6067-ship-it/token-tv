import time
import unittest

from token_tv.display import STYLES, render_page
from token_tv.sample import D, H, snapshot
from token_tv.themes import BANDS, RENDERERS, render_meter, rgb


def data(*accounts, status=None):
    snap = snapshot(time.time(), list(accounts))
    for key, value in (status or {}).items():
        snap['accounts'][key]['status'] = value
    return snap


def colors(image):
    return {pixel for pixel in image.getdata()}


class MeterTests(unittest.TestCase):
    def test_listed_as_a_style(self):
        self.assertIn('meter', STYLES)
        self.assertIs(RENDERERS['meter'], render_meter)
        self.assertTrue(render_page(data(('claude_a', 'CLAUDE A', 'claude', [('5H', 41, 2 * H)])), style='meter')
                        .startswith(b'\xff\xd8'))

    def test_every_account_count_and_window_shape_renders_a_clock_frame(self):
        claude = ('claude_a', 'CLAUDE A', 'claude', [('5H', 41, 2 * H), ('WEEK', 86, 3 * D)])
        cases = [
            [claude],
            [('claude_a', 'CLAUDE A', 'claude', [('WEEK', 86, 3 * D)])],
            [('grok_a', 'GROK A', 'grok', [])],
            [claude, ('codex_a', 'CODEX A', 'codex', [('WINDOW', 30, 6 * D)])],
            [claude, ('codex_a', 'CODEX A', 'codex', [('WEEK', 91, D)]), ('grok_a', 'GROK A', 'grok', [('BUDGET', 18, 9 * D)])],
            [claude, ('claude_b', 'CLAUDE B', 'claude', [('WEEK', 12, D)]), ('codex_a', 'CODEX A', 'codex', [('WEEK', 97, H)]),
             ('grok_a', 'GROK A', 'grok', [])],
        ]
        for accounts in cases:
            with self.subTest(count=len(accounts), shape=accounts[-1][3]):
                self.assertEqual(render_meter(data(*accounts)).size, (240, 240))

    def test_stale_three_digit_reading_clears_window_tag(self):
        from unittest.mock import patch
        from token_tv import themes
        original = themes.Canvas.text
        positions = {}

        def capture(cv, xy, text, font, fill, *args, **kwargs):
            if text == '%':
                positions['end'] = xy[0] + cv.draw.textlength(text, font=font)
            if text == 'WK OLD':
                positions['left'] = xy[0] - cv.draw.textlength(text, font=font) - round(font.size * .65)
            return original(cv, xy, text, font, fill, *args, **kwargs)

        with patch.object(themes.Canvas, 'text', capture):
            render_meter(data(('claude_a', 'CLAUDE A', 'claude', [('WEEK', 100, 6 * D)]),
                              status={'claude_a': 'stale'}))
        self.assertGreaterEqual(positions['left'] - positions['end'], 6)

    def test_site_previews_never_load_provider_sprites(self):
        from unittest.mock import patch
        account = ('codex_a', 'CODEX A', 'codex', [('5H', 50, H)])
        with patch('token_tv.themes.meter_bot', side_effect=AssertionError('unexpected sprite')):
            for rows in ([account], [account, ('grok_a', 'GROK A', 'grok', [])]):
                self.assertEqual(render_meter(data(*rows), show_mascots=False).size, (240, 240))

    def test_a_missing_reading_fills_no_gauge_cell(self):
        # Unknown is not zero: with no reading, no level colour (not even the lowest band's) reaches the screen.
        image = render_meter(data(('grok_a', 'GROK A', 'grok', []), status={'grok_a': 'auth_required'}))
        level_inks = {rgb(c) for pair in BANDS['meter'] for c in pair}
        self.assertFalse(colors(image) & level_inks)

    def test_an_old_reading_looks_different_from_a_fresh_one(self):
        accounts = [('claude_a', 'CLAUDE A', 'claude', [('WEEK', 60, 3 * D)])]
        fresh = render_meter(data(*accounts))
        old = render_meter(data(*accounts, status={'claude_a': 'stale'}))
        self.assertNotEqual(fresh.tobytes(), old.tobytes())


if __name__ == '__main__':
    unittest.main()
