"""The session screens and the loop GIF they go in (sample data only)."""
import argparse
import dataclasses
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


ACTIONS = (('command', 'npm test'), ('file', 'importer.py +2'), ('tool', 'github.search'),
           ('message', 'All checks passed, opening the PR'))


def codex(state, waiting=False, error=None, actions=ACTIONS, title='Fix the importer'):
    return Session(key='rollout-x.jsonl', title=title, tasks=(), state=state, last_activity=NOW - 60, kind='codex',
                   project='importer', actions=actions, turn_commands=7, turn_files=3, waiting=waiting, error=error)


class CodexScreenTests(unittest.TestCase):
    CASES = {'working': codex('working'), 'asked': codex('working', waiting=True),
             'waiting': codex('stopped', waiting=True), 'error': codex('stopped', error='usage limit reached'),
             'done': codex('done')}

    def test_both_styles_for_every_state(self):
        for style in SESSION_STYLES:
            for name, s in self.CASES.items():
                image = render_session(s, style, 2, 3, NOW)
                self.assertEqual((image.size, image.mode), ((240, 240), 'RGB'), (style, name))

    def test_only_stopped_has_the_red_band(self):
        for style in SESSION_STYLES:
            for name, s in self.CASES.items():
                band = red_band(render_session(s, style, 2, 3, NOW))
                if s.state == 'stopped':
                    self.assertGreater(band, 500, (style, name))
                else:
                    self.assertLess(band, 50, (style, name))

    def test_states_look_different(self):
        for style in SESSION_STYLES:
            drawn = {name: render_session(s, style, 2, 3, NOW).tobytes() for name, s in self.CASES.items()}
            self.assertEqual(len(set(drawn.values())), len(drawn), style)  # asked, waiting, error and done all show

    def test_not_a_claude_screen(self):
        claude = Session(key='k', title='Fix the importer', tasks=(), state='working', last_activity=NOW - 60)
        self.assertNotEqual(render_session(codex('working'), 'list', 2, 3, NOW).tobytes(),
                            render_session(claude, 'list', 2, 3, NOW).tobytes())

    def test_long_command_with_line_breaks(self):
        long = codex('working', actions=(('command', 'Get-ChildItem -Recurse\n| Where-Object Length -gt 1MB ' * 8),))
        for style in SESSION_STYLES:
            self.assertEqual(render_session(long, style, 2, 3, NOW).size, (240, 240))

    def test_no_actions(self):
        for style in SESSION_STYLES:
            self.assertEqual(render_session(codex('working', actions=()), style, 2, 3, NOW).size, (240, 240))


class CodexChecklistTests(unittest.TestCase):
    def test_a_codex_checklist_gets_the_checklist_screen_in_codex_colours(self):
        tasks = tuple(Task(t, st) for t, st in TASKS)
        listed = Session(key='rollout-x.jsonl', title='Fix the importer', tasks=tasks, state='working',
                         last_activity=NOW - 60, kind='codex', project='importer', actions=ACTIONS)
        claude = Session(key='k', title='Fix the importer', tasks=tasks, state='working', last_activity=NOW - 60)
        for style in SESSION_STYLES:
            with_list = render_session(listed, style, 2, 3, NOW)
            without = render_session(dataclasses.replace(listed, tasks=()), style, 2, 3, NOW)
            self.assertNotEqual(with_list.tobytes(), without.tobytes(), style)
            self.assertNotEqual(with_list.tobytes(), render_session(claude, style, 2, 3, NOW).tobytes(), style)
            lavender = sum(1 for p in with_list.getdata() if p[2] > 200 and p[0] < 190 and p[1] < 190)
            self.assertGreater(lavender, 50, style)  # Codex's colour, not Claude's orange

    def test_a_checklist_screen_still_says_why_codex_stopped(self):  # I3
        tasks = tuple(Task(t, st) for t, st in TASKS)
        base = Session(key='rollout-x.jsonl', title='Fix the importer', tasks=tasks, state='stopped', last_activity=NOW - 60,
                       kind='codex', project='importer', actions=(('message', 'Upgrade anyway?'),))
        for style in SESSION_STYLES:
            drawn = {name: render_session(s, style, 2, 3, NOW).tobytes() for name, s in (
                ('quiet', base), ('waiting', dataclasses.replace(base, waiting=True)),
                ('error', dataclasses.replace(base, error='usage limit reached')))}
            self.assertEqual(len(set(drawn.values())), 3, style)
            working = dataclasses.replace(base, state='working')
            self.assertNotEqual(render_session(working, style, 2, 3, NOW).tobytes(),
                                render_session(dataclasses.replace(working, waiting=True), style, 2, 3, NOW).tobytes(), style)

    def test_commands_never_show(self):
        a = codex('working', actions=(('command', 'npm test'), ('message', 'Tests pass, moving on to the docs')))
        b = codex('working', actions=(('command', 'rm -rf build'), ('file', 'wrote x.py'),
                                      ('message', 'Tests pass, moving on to the docs')))
        for style in SESSION_STYLES:
            self.assertEqual(render_session(a, style, 2, 3, NOW).tobytes(), render_session(b, style, 2, 3, NOW).tobytes(), style)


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
                     'demo-sessions-list-message.png', 'demo-sessions-mascot-message.png',
                     'demo-sessions-codex-list.png', 'demo-sessions-codex-list-stopped.png',
                     'demo-sessions-codex-mascot.png', 'demo-sessions-codex-mascot-stopped.png'):
            with Image.open(out / name) as image:
                self.assertEqual(image.size, (240, 240), name)


if __name__ == '__main__':
    unittest.main()
