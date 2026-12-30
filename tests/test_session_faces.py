"""The session screens and the loop GIF they go in (sample data only)."""
import argparse
import unittest
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from unittest import mock

from PIL import Image

from helpers import screen_times, temp_dir
from token_tv import cli, session_faces
from token_tv.arcade import gif_delays
from token_tv.display import render_page
from token_tv.sample import snapshot
from token_tv.session_faces import GIF_LIMIT, LONGEST_FRAME_MS, SESSION_STYLES, render_session, session_loop
from token_tv.sessions import Session, Task

NOW = 1_800_000_000.0
TASKS = [('Read the code', 'completed'), ('Write the tests', 'completed'), ('Swap the HTTP client', 'completed'),
         ('Fix the webhooks', 'in_progress'), ('Run the full suite', 'pending'), ('Open the PR', 'pending')]


def session(state, at=NOW - 60, title='Migrate payments API', tasks=TASKS, key='k'):
    if state == 'done':
        tasks = [(t, 'completed') for t, _ in tasks]
    return Session(key=key, title=title, tasks=tuple(Task(t, s) for t, s in tasks), state=state, last_activity=at)


def telling(state, said='The import is twice as fast now', at=NOW - 60, title='Speed up the import', key='k'):
    """A session with no task list: what Claude last said."""
    return Session(key=key, title=title, tasks=(), state=state, last_activity=at, project='web-shop', said=said)


def drawn_text(session, style):
    """Every text of the screen, in the order drawn."""
    with mock.patch.object(session_faces.Canvas, 'text', autospec=True, side_effect=session_faces.Canvas.text) as said:
        render_session(session, style, 1, 2, NOW)
    return [call.args[2] for call in said.call_args_list]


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

    def test_other_scripts_draw_in_a_font_that_has_them(self):
        from token_tv import session_faces
        from token_tv.session_faces import _say, _text
        vt = _text(30)
        self.assertEqual(_say('Ação  ok', vt), ('Ação ok', vt))  # the bundled font has it: as it is
        self.assertEqual(_say('Fix login → deploy — done…', vt), ('Fix login -> deploy - done...', vt))  # a symbol
        text, font = _say('Миграция Ω', vt)  # Cyrillic and Greek: the bundled Manrope has them
        self.assertEqual(text, 'Миграция Ω')
        self.assertIsNot(font, vt)
        korean = session('working', title='결제 마이그레이션', tasks=[('테스트 작성', 'in_progress')])
        blank = session('working', title=' ', tasks=[(' ', 'in_progress')])
        with mock.patch.object(session_faces, 'SYSTEM_FONTS', ()):  # no font has both: the one with the most letters
            text, font = _say('Миграция 🎉', vt)
            self.assertEqual(text, 'Миграция ?')  # kept, only the emoji marked
            self.assertIsNot(font, vt)
        with mock.patch.object(session_faces, 'SYSTEM_FONTS', ()):  # a computer with no font for it
            self.assertEqual(_say('결제 마이그레이션', vt)[0], '')  # nothing readable: left out, not '????'
            self.assertEqual(_say('Build 결제', vt)[0], 'Build ??')  # part readable: the rest marked
            for style in SESSION_STYLES:  # the count and the bar still say how it goes
                self.assertEqual(render_session(korean, style, 1, 1, NOW).tobytes(),
                                 render_session(blank, style, 1, 1, NOW).tobytes(), style)
        cyrillic = session('working', title='Миграция', tasks=[('Проверка', 'in_progress')])
        for style in SESSION_STYLES:
            self.assertNotEqual(render_session(cyrillic, style, 1, 1, NOW).tobytes(),
                                render_session(blank, style, 1, 1, NOW).tobytes(), style)

    def test_a_system_font_is_used_when_it_has_the_script(self):
        from token_tv import session_faces
        from token_tv.session_faces import _say, _text
        bundled = str(session_faces.WEB / 'press-start-2p.ttf')  # stands in for a system font: one that is there
        with mock.patch.object(session_faces, 'SYSTEM_FONTS', ('/no/such/font.ttf', bundled)), \
                mock.patch.object(session_faces, 'BUNDLED_FALLBACK', 'no-such.ttf'):
            session_faces._fallbacks.cache_clear()
            self.addCleanup(session_faces._fallbacks.cache_clear)
            text, font = _say('Ωmega', _text(30))
        self.assertEqual(getattr(font, 'path', None), bundled)

    def test_a_stopped_session_with_every_task_checked_does_not_say_done(self):
        checked = [('First step', 'completed'), ('Second step', 'completed')]
        for style in SESSION_STYLES:
            with self.subTest(style), mock.patch.object(session_faces.Canvas, 'text', autospec=True,
                                                        side_effect=session_faces.Canvas.text) as said:
                image = render_session(session('stopped', tasks=checked), style, 1, 1, NOW)
                self.assertGreater(red_band(image), 0)
                self.assertNotIn('DONE', [call.args[2] for call in said.call_args_list])

    def test_a_session_with_no_list_shows_what_claude_last_said(self):
        for style in SESSION_STYLES:
            for state, label in (('working', 'NOW'), ('stopped', 'LAST SAID'), ('done', 'DONE')):
                with self.subTest(style=style, state=state):
                    image = render_session(telling(state), style, 1, 2, NOW)
                    self.assertEqual((image.size, image.mode), ((240, 240), 'RGB'))
                    self.assertEqual(red_band(image) > 500, state == 'stopped')
                    texts = drawn_text(telling(state), style)
                    self.assertIn(label, texts)
                    self.assertIn('The import is twice as fast now', ' '.join(texts))
                    self.assertIn('web-shop', texts)
                    self.assertFalse([t for t in texts if '0/0' in t or 'tasks' in t.lower()], texts)

    def test_a_session_with_no_list_that_said_nothing_yet(self):
        for style in SESSION_STYLES:
            with self.subTest(style):
                self.assertIn('Working on it', drawn_text(telling('working', said=None), style))
                self.assertNotIn('Working on it', drawn_text(telling('stopped', said=None), style))

    def test_the_folder_is_not_said_twice(self):
        for style in SESSION_STYLES:
            self.assertEqual(drawn_text(telling('working', title='web-shop'), style).count('web-shop'), 1, style)

    def test_a_long_message_keeps_to_its_place(self):
        for style in SESSION_STYLES:
            for said in ('word ' * 40, 'w' * 200, '로그인 테스트를 고쳤습니다 ' * 8, '🎉' * 50):
                for state in ('working', 'stopped'):
                    with self.subTest(style=style, said=said[:5], state=state):
                        with mock.patch.object(session_faces.Canvas, 'text', autospec=True,
                                               side_effect=session_faces.Canvas.text) as text:
                            render_session(telling(state, said), style, 1, 1, NOW)
                        foot = session_faces.FOOT
                        lines = [call.args[1][1] for call in text.call_args_list if call.args[1][1] != foot]
                        self.assertLessEqual(max(lines) + 24, foot)  # never into the footer's line

    def test_unknown_style(self):
        with self.assertRaises(ValueError):
            render_session(session('working'), 'grid', 1, 1, NOW)


class KeyNumberTests(unittest.TestCase):
    def test_loop_screens_are_numbered_like_the_keys(self):
        sessions = [session('stopped', key='a'), session('working', key='b')]
        out = session_loop(render_page(snapshot(NOW), style='digital'), sessions, 'list', NOW)
        with Image.open(BytesIO(out)) as loop:
            frames = []
            for n in range(loop.n_frames):
                loop.seek(n)
                frame = loop.convert('RGB')
                if not frames or frame.tobytes() != frames[-1].tobytes():  # (a screen plays as several equal frames)
                    frames.append(frame)
        corner = lambda image: image.crop((150, 210, 240, 240)).tobytes()
        far = lambda a, b: sum(abs(x - y) for x, y in zip(corner(a), corner(b)))
        for frame, s, key in ((frames[1], sessions[0], 2), (frames[2], sessions[1], 3)):
            keyed = render_session(s, 'list', key, 3, NOW)  # the footer's corner says key/3
            counted = render_session(s, 'list', key - 1, 2, NOW)  # not the sessions-only count
            self.assertLess(far(frame, keyed), far(frame, counted), key)

    def test_held_screen_says_hold(self):
        for style in SESSION_STYLES:
            for one in (session('working'), telling('working')):  # with a task list and without one
                with self.subTest(style=style, tasks=len(one.tasks)):
                    held = render_session(one, style, 2, 3, NOW, held=True)
                    plain = render_session(one, style, 2, 3, NOW)
                    self.assertNotEqual(held.tobytes(), plain.tobytes())
                    self.assertEqual(held.crop((0, 0, 240, 200)).tobytes(), plain.crop((0, 0, 240, 200)).tobytes())


class SessionLoopTests(unittest.TestCase):
    def test_no_sessions_returns_face_unchanged(self):
        face = render_page(snapshot(NOW), style='digital')
        self.assertIs(session_loop(face, [], 'list', NOW), face)

    def test_still_face_plus_sessions_durations(self):
        out = session_loop(render_page(snapshot(NOW), style='digital'),
                           [session('stopped', key='a'), session('working', key='b')], 'list', NOW)
        self.assertEqual(out[:4], b'GIF8')
        self.assertEqual(screen_times(out), [6000, 10000, 6000])
        with Image.open(BytesIO(out)) as image:
            self.assertEqual(image.size, (240, 240))

    def test_no_frame_holds_the_clock_for_long(self):
        # The SmallTV-Ultra answers the network only between two frames: one of 10 s made every request wait for it,
        # and uploads time out (seen on the real clock, 2026-12-20).
        sessions = [session('stopped', key='a'), session('working', key='b'), session('done', key='c')]
        for style in ('digital', 'arcade'):
            face = render_page(snapshot(NOW), style=style)
            with self.subTest(style):
                out = session_loop(face, sessions, 'list', NOW, longest=LONGEST_FRAME_MS)
                self.assertLessEqual(max(gif_delays(out)), 500)
                self.assertEqual(screen_times(out)[-3:], [10000, 6000, 6000])
                self.assertEqual(gif_delays(session_loop(face, sessions, 'list', NOW))[-3:], [10000, 6000, 6000])

    def test_arcade_face_plus_three_sessions_fits(self):
        face = render_page(snapshot(NOW), style='arcade')
        out = session_loop(face, [session('stopped', key='a'), session('working', key='b'), session('done', key='c')],
                           'mascot', NOW)
        self.assertLessEqual(len(out), GIF_LIMIT)
        self.assertEqual(sum(gif_delays(out)), sum(gif_delays(face)) + 10000 + 6000 + 6000)

    def test_too_big_drops_working_before_stopped(self):
        face = render_page(snapshot(NOW), style='digital')
        one = session_loop(face, [session('stopped', key='a')], 'list', NOW)
        with mock.patch('token_tv.session_faces.GIF_LIMIT', len(one) + 200):
            out = session_loop(face, [session('stopped', key='a'), session('working', key='b')], 'list', NOW)
        self.assertEqual(screen_times(out), [6000, 10000])

    def test_nothing_fits_returns_face(self):
        face = render_page(snapshot(NOW), style='digital')
        with mock.patch('token_tv.session_faces.GIF_LIMIT', 1):
            self.assertIs(session_loop(face, [session('stopped')], 'list', NOW), face)


class DemoTests(unittest.TestCase):
    def test_demo_writes_session_previews(self):
        out = temp_dir(self)
        with redirect_stdout(StringIO()):
            self.assertEqual(cli.demo(argparse.Namespace(out=str(out), scale=1)), 0)
        for name in ('demo-sessions-list.png', 'demo-sessions-list-stopped.png',
                     'demo-sessions-mascot.png', 'demo-sessions-mascot-stopped.png',
                     'demo-sessions-list-message.png', 'demo-sessions-mascot-message.png'):
            with Image.open(out / name) as image:
                self.assertEqual(image.size, (240, 240), name)


if __name__ == '__main__':
    unittest.main()
