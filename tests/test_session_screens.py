"""The session screens in a running TokenTV: the preference, the dashboard's endpoint and the clock's loop."""
import http.client
import io
import json
import os
import threading
import time
import unittest
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from PIL import Image

from helpers import screen_times, temp_dir
from test_moments import Rig
from token_tv import live, session_faces
from token_tv.arcade import gif_delays
from token_tv.device import PhotoDisplay, UltraDisplay
from token_tv.live import DisplayPreferences, handler
from token_tv.sources import load_config
from token_tv.state import UsageStore

ACCOUNT = {'key': 'claude_a', 'alias': 'CLAUDE A', 'provider': 'claude', 'email': 'owner@example.com'}


def history(home, at, name='s.jsonl', title='Sample session'):
    """A synthetic working session in `home`: two tasks, one in progress, its turn still open, last seen at `at`."""
    stamp = datetime.fromtimestamp(at, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')
    entries = [{'type': 'custom-title', 'customTitle': title},
               {'type': 'assistant', 'timestamp': stamp, 'message': {'role': 'assistant', 'stop_reason': 'tool_use', 'content': [
                   {'type': 'tool_use', 'id': 'toolu_1', 'name': 'mcp__ccd_turn__update_plan',
                    'input': {'items': [{'content': 'First step', 'status': 'in_progress'},
                                        {'content': 'Second step', 'status': 'pending'}]}}]}}]
    path = home / 'projects' / 'proj' / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(e) + '\n' for e in entries), encoding='utf-8')
    return path


def post(root, body):
    return urlopen(Request(root + '/display/sessions', data=body, headers={'Content-Type': 'application/json'}))


def own_claude_home(test, home):
    """The default Claude home is `home` for this test, and Codex's is inside it: never the computer's own."""
    patcher = mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(home), 'CODEX_HOME': str(home / 'codex')})
    patcher.start()
    test.addCleanup(patcher.stop)


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.dir = temp_dir(self)
        self.home = self.dir / 'home'
        own_claude_home(self, self.home)
        self.path = self.dir / 'config.json'

    def prefs(self, **extra):
        config = dict({'accounts': [dict(ACCOUNT, source_home=str(self.home))], 'display_style': 'digital'}, **extra)
        self.path.write_text(json.dumps(config), encoding='utf-8')
        return DisplayPreferences(self.path, config)

    def test_sessions_off_by_default(self):
        snapshot = self.prefs().snapshot()
        self.assertEqual(snapshot['sessions'], {'enabled': False, 'style': 'list'})
        self.assertEqual(snapshot['session_styles'], ['list', 'mascot'])

    def test_a_bad_saved_value_is_off(self):
        for value in ('yes', {'enabled': 'yes', 'style': 'list'}, {'enabled': True, 'style': 'grid'}):
            self.assertEqual(self.prefs(session_screens=value).snapshot()['sessions'], {'enabled': False, 'style': 'list'})

    def test_set_sessions_is_saved_and_wakes_the_clock(self):
        prefs = self.prefs()
        prefs.set_sessions(True, 'mascot')
        self.assertTrue(prefs.changed.is_set())
        self.assertEqual(load_config(self.path)['session_screens'], {'enabled': True, 'style': 'mascot'})
        self.assertEqual(DisplayPreferences(self.path, load_config(self.path)).snapshot()['sessions'],
                         {'enabled': True, 'style': 'mascot'})
        with self.assertRaises(ValueError):
            prefs.set_sessions(True, 'grid')

    def test_a_broken_reader_shows_no_sessions(self):
        prefs = self.prefs()
        prefs.set_sessions(True, 'list')
        with mock.patch.object(prefs.reader, 'read', side_effect=RuntimeError('boom')):
            self.assertEqual(prefs.screens(time.time()), [])

    def test_off_costs_nothing(self):
        with mock.patch.object(live, 'homes_from_config', side_effect=RuntimeError('no such user')) as homes:
            prefs = self.prefs()  # a home that cannot be found: no matter while the screens are off
            self.assertEqual(prefs.screens(time.time()), [])
            self.assertEqual(homes.call_count, 0)
            prefs.set_sessions(True, 'list')
            self.assertEqual(prefs.screens(time.time()), [])  # on: no sessions, and still the usual face

    def test_a_clock_found_by_searching_gets_no_task_titles_until_they_are_turned_on_again(self):
        history(self.home, time.time() - 30)
        prefs = self.prefs()
        prefs.set_sessions(True, 'mascot')
        prefs.set_device('http://192.0.2.7', found=True)  # the one clock of its kind that answered on the network
        self.assertEqual(load_config(self.path)['device_url'], 'http://192.0.2.7')
        self.assertEqual(prefs.screens(time.time()), [])
        self.assertEqual(load_config(self.path)['session_screens'], {'enabled': False, 'style': 'mascot'})
        self.assertIn('searching the network', prefs.snapshot()['sessions_note'])
        prefs.set_sessions(True, 'mascot')  # picked again on the dashboard
        self.assertEqual([s.title for s in prefs.screens(time.time())], ['Sample session'])
        self.assertIsNone(prefs.snapshot()['sessions_note'])

    def test_a_found_clock_turns_off_what_the_config_says_too(self):
        prefs = self.prefs()  # off as it runs, and on in the file (edited meanwhile): on again at the next start
        saved = dict(json.loads(self.path.read_text(encoding='utf-8')), session_screens={'enabled': True, 'style': 'list'})
        self.path.write_text(json.dumps(saved), encoding='utf-8')
        prefs.set_device('http://192.0.2.7', found=True)
        self.assertEqual(load_config(self.path)['session_screens']['enabled'], False)

    def test_a_new_address_that_cannot_be_saved_changes_nothing(self):
        prefs = self.prefs()
        prefs.set_sessions(True, 'list')
        before = self.path.read_bytes()
        with mock.patch.object(live, 'write_json', side_effect=PermissionError('in use')), self.assertRaises(OSError):
            prefs.set_device('http://192.0.2.7', found=True)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(prefs.snapshot()['sessions'], {'enabled': True, 'style': 'list'})
        self.assertIsNone(prefs.snapshot()['sessions_note'])

    def test_screens_only_when_on(self):
        history(self.home, time.time() - 30)
        prefs = self.prefs()
        self.assertEqual(prefs.screens(time.time()), [])
        prefs.set_sessions(True, 'list')
        self.assertEqual([s.title for s in prefs.screens(time.time())], ['Sample session'])


class EndpointTests(unittest.TestCase):
    def setUp(self):
        self.dir = temp_dir(self)
        self.home = self.dir / 'home'
        own_claude_home(self, self.home)
        self.path = self.dir / 'config.json'
        config = {'accounts': [dict(ACCOUNT, source_home=str(self.home))], 'display_style': 'digital'}
        self.path.write_text(json.dumps(config), encoding='utf-8')
        self.prefs = DisplayPreferences(self.path, config)
        row = dict(ACCOUNT, status='ok', windows=[{'label': 'WEEK', 'used_percent': 40, 'resets_at': None}], fetched_at=100)
        store = UsageStore([ACCOUNT], fetch=mock.Mock(return_value=row))
        store.refresh()
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler(store, self.prefs))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.root = f'http://127.0.0.1:{server.server_port}'

    def test_toggle_is_saved_and_shown(self):
        with post(self.root, b'{"enabled": true, "style": "mascot"}') as response:
            self.assertEqual(json.load(response)['sessions'], {'enabled': True, 'style': 'mascot'})
        with urlopen(self.root + '/display') as response:
            self.assertEqual(json.load(response)['sessions'], {'enabled': True, 'style': 'mascot'})
        self.assertEqual(load_config(self.path)['session_screens'], {'enabled': True, 'style': 'mascot'})

    def test_from_another_computer_is_403(self):
        with mock.patch.object(live, 'from_this_computer', return_value=False):
            with self.assertRaises(HTTPError) as caught:
                post(self.root, b'{"enabled": true, "style": "list"}')
        self.assertEqual(caught.exception.code, 403)
        self.assertNotIn('session_screens', load_config(self.path))
        self.assertTrue(live.from_this_computer(('127.0.0.1', 5000)))
        self.assertTrue(live.from_this_computer(('::1', 5000, 0, 0)))
        self.assertFalse(live.from_this_computer(('192.168.1.50', 5000)))
        self.assertFalse(live.from_this_computer(('not an address', 5000)))

    def test_bad_requests_are_refused(self):
        for body in (b'{"enabled": "yes", "style": "list"}', b'{"enabled": true}', b'{"enabled": true, "style": "grid"}',
                     b'{"enabled": true, "style": "list", "x": 1}', b'[]', b'nope'):
            with self.assertRaises(HTTPError) as caught:
                post(self.root, body)
            self.assertEqual(caught.exception.code, 400, body)
        self.assertNotIn('session_screens', load_config(self.path))

    def test_a_dashboard_open_to_the_network_keeps_sessions_out_of_its_preview(self):
        history(self.home, time.time() - 30)
        self.prefs.set_sessions(True, 'list')
        store = UsageStore([ACCOUNT], fetch=mock.Mock(return_value=dict(ACCOUNT, status='ok', windows=[], fetched_at=100)))
        store.refresh()
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler(store, self.prefs, local_only=False, names=['clockbox']))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with urlopen(f'http://127.0.0.1:{server.server_port}/frame/0.jpg') as response:
            self.assertEqual(response.read()[:3], b'\xff\xd8\xff')

    def test_preview_of_the_clocks_face_has_the_sessions(self):
        history(self.home, time.time() - 30)
        self.prefs.set_sessions(True, 'list')
        with urlopen(self.root + '/frame/0.jpg') as response:
            clock = response.read()
        with urlopen(self.root + '/frame/0.jpg?style=neon') as response:
            other = response.read()
        self.assertEqual(screen_times(clock), [6000, 6000])
        self.assertEqual(other[:3], b'\xff\xd8\xff')  # another face's preview (the Gallery): as it was


class LoopTests(unittest.TestCase):
    """live.main on the fake clocks of test_moments, with a session history in a temporary Claude home."""

    def setUp(self):
        self.home = temp_dir(self)
        for name, value in (('homes_from_config', [self.home]), ('codex_homes', [])):
            patcher = mock.patch.object(live, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def switch_on(self, rig, style='list'):
        conn = http.client.HTTPConnection('127.0.0.1', rig.port, timeout=5)
        conn.request('POST', '/display/sessions', json.dumps({'enabled': True, 'style': style}),
                     {'Content-Type': 'application/json'})
        self.assertEqual(conn.getresponse().status, 200)
        rig.clock.settle()

    def test_off_keeps_todays_picture(self):
        history(self.home, time.time() - 30)
        rig = Rig(self, model='ultra')
        self.assertEqual(rig.showing()[0], rig.picture())

    def test_on_with_a_session_sends_the_loop(self):
        history(self.home, time.time() - 30)
        rig = Rig(self, model='ultra')
        face = rig.showing()[0]
        self.switch_on(rig)
        rig.clock.advance(3 * rig.loop(face))
        rig.clock.settle()
        shown = rig.showing()[0]
        self.assertEqual(screen_times(shown)[-1], 6000)
        self.assertEqual(sum(gif_delays(shown)), sum(gif_delays(face)) + 6000)

    def test_a_session_with_no_task_list_gets_a_screen(self):
        path = history(self.home, time.time() - 30)
        stamp = datetime.fromtimestamp(time.time() - 30, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')
        path.write_text(json.dumps({'type': 'assistant', 'timestamp': stamp, 'cwd': '/home/sample/web-shop',
                                    'message': {'role': 'assistant', 'stop_reason': 'tool_use',
                                                'content': [{'type': 'text', 'text': 'Reading the code'}]}}) + '\n',
                        encoding='utf-8')
        rig = Rig(self, model='ultra')
        face = rig.showing()[0]
        self.switch_on(rig)
        rig.clock.advance(3 * rig.loop(face))
        rig.clock.settle()
        self.assertEqual(sum(gif_delays(rig.showing()[0])), sum(gif_delays(face)) + 6000)

    def test_the_same_screens_are_not_sent_again(self):
        history(self.home, time.time() - 30)
        rig = Rig(self, model='ultra')
        self.switch_on(rig)
        rig.clock.advance(3 * rig.loop(rig.showing()[0]))
        rig.clock.settle()
        sent = len(rig.uploads())
        rig.clock.advance(5 * 60)
        rig.clock.settle()
        self.assertEqual(len(rig.uploads()), sent)

    def test_a_broken_loop_still_sends_the_face(self):
        history(self.home, time.time() - 30)
        said = io.StringIO()
        with mock.patch.object(live, 'session_loop', side_effect=RuntimeError('boom')), mock.patch('sys.stdout', said):
            rig = Rig(self, model='ultra')
            face = rig.showing()[0]
            self.switch_on(rig)
            rig.clock.advance(3 * rig.loop(face))
            rig.clock.settle()
        self.assertNotIn('poll failed', said.getvalue())  # the clock's turn went through, with the face alone
        self.assertEqual(rig.showing()[0], face)

    def test_the_usual_face_with_a_ghost_keeps_the_sessions(self):
        history(self.home, time.time() - 30)
        rig = Rig(self)
        self.switch_on(rig)
        rig.clock.advance(3 * rig.loop(rig.showing()[0]))
        rig.clock.settle()
        since = rig.clock.now()
        rig.say('claude.deleted')  # a ghost round Clawd: the usual face, not a one-off
        rig.clock.advance(3 * rig.loop(rig.showing()[0]))
        rig.clock.settle()
        pictures = [image for when, image in rig.played if when >= since]
        self.assertTrue(pictures)
        self.assertTrue(all(6000 in screen_times(image) for image in pictures))

    def test_a_moment_goes_without_the_sessions(self):
        history(self.home, time.time() - 30)
        rig = Rig(self)
        self.switch_on(rig)
        rig.clock.advance(3 * rig.loop(rig.showing()[0]))
        rig.clock.settle()
        since = rig.clock.now()
        rig.say('claude.ask')  # Claude Code waits for you: the raised hand's loop
        rig.clock.advance(3 * rig.loop(rig.showing()[0]))
        rig.clock.settle()
        pictures = [image for when, image in rig.played if when >= since]
        self.assertTrue(pictures)
        self.assertTrue(any(max(screen_times(image)) < 6000 for image in pictures))  # no 6 s screen in it

    def test_an_ultra_too_slow_to_say_its_model_stays_an_ultra(self):
        history(self.home, time.time() - 30)
        rig = Rig(self, model='ultra')
        unknown = PhotoDisplay(rig.url)
        unknown.guessed = True  # nothing answered in time: no reason to take an Ultra for an SD_PRO
        with mock.patch.object(live, 'open_display', return_value=unknown), \
                mock.patch.object(live, 'relocate', return_value=None), \
                mock.patch.object(UltraDisplay, 'upload', side_effect=TimeoutError('timed out')):
            self.switch_on(rig)
            rig.clock.advance(5 * rig.poll)  # past the third failed poll, when it looks for the clock again
            rig.clock.settle()
        sent = len(rig.uploads())
        rig.clock.advance(2 * rig.poll)
        rig.clock.settle()
        self.assertGreater(len(rig.uploads()), sent)
        self.assertEqual(screen_times(rig.showing()[0])[-1], 6000)

    def test_switching_off_drops_the_picture_waiting_for_its_loop(self):
        history(self.home, time.time() - 30)
        rig = Rig(self)
        face = rig.showing()[0]
        self.switch_on(rig)  # the loop with the session waits for the face's loop to end
        conn = http.client.HTTPConnection('127.0.0.1', rig.port, timeout=5)
        conn.request('POST', '/display/sessions', json.dumps({'enabled': False, 'style': 'list'}),
                     {'Content-Type': 'application/json'})
        self.assertEqual(conn.getresponse().status, 200)
        rig.clock.advance(3 * rig.loop(face))
        rig.clock.settle()
        self.assertFalse([image for _, image in rig.played if 6000 in screen_times(image)])

    def off_while_drawing(self, rig_of, then=lambda rig: None):
        """The pictures with session screens a Rig's clock got when Off is saved as the first of them is drawn."""
        rigs, real = {}, live.with_sessions

        def drawing(image, sessions, *args, **kwargs):
            out = real(image, sessions, *args, **kwargs)
            if sessions and 'off' not in rigs:
                rigs['off'] = True
                conn = http.client.HTTPConnection('127.0.0.1', rigs['rig'].port, timeout=5)
                conn.request('POST', '/display/sessions', json.dumps({'enabled': False, 'style': 'list'}),
                             {'Content-Type': 'application/json'})
                self.assertEqual(conn.getresponse().status, 200)
            return out
        with mock.patch.object(live, 'with_sessions', drawing):
            rig = rig_of(rigs)
            then(rig)
            rig.clock.advance(3 * rig.poll)
            rig.clock.settle()
        self.assertIn('off', rigs)  # it was drawn
        self.assertTrue(rig.played)  # and the usual face still goes
        return [image for _, image in rig.played if 6000 in screen_times(image)[1:]]

    def test_off_while_the_first_picture_is_drawn_sends_no_titles(self):
        history(self.home, time.time() - 30)

        class On(Rig):
            """A Rig whose config has the session screens on from the start."""
            def start(self):
                path = self.dir / 'config.json'
                saved = dict(json.loads(path.read_text(encoding='utf-8')), session_screens={'enabled': True, 'style': 'list'})
                path.write_text(json.dumps(saved), encoding='utf-8')
                rigs['rig'] = self
                super().start()
        rigs = {}

        def rig_of(shared):
            nonlocal rigs
            rigs = shared
            return On(self)
        self.assertEqual(self.off_while_drawing(rig_of), [])

    def test_off_while_drawing_after_a_still_face_sends_no_titles(self):
        history(self.home, time.time() - 30)

        def rig_of(shared):
            shared['rig'] = rig = Rig(self)
            conn = http.client.HTTPConnection('127.0.0.1', rig.port, timeout=5)
            conn.request('POST', '/display/style', json.dumps({'style': 'digital'}), {'Content-Type': 'application/json'})
            self.assertEqual(conn.getresponse().status, 200)
            rig.clock.advance(2 * rig.poll)
            rig.clock.settle()
            return rig
        self.assertEqual(self.off_while_drawing(rig_of, self.switch_on), [])

    def test_off_while_an_sd_pro_lists_its_album_sends_no_titles(self):
        history(self.home, time.time() - 30)
        listed, asked = PhotoDisplay.listed, []
        with mock.patch('token_tv.device.LIST_SECONDS', -1):  # its album is read again before every upload
            rig = Rig(self)

            def listing(device):
                out = listed(device)
                if not asked:  # Off is saved as the clock answers, after the picture was drawn and let go
                    asked.append(True)
                    conn = http.client.HTTPConnection('127.0.0.1', rig.port, timeout=5)
                    conn.request('POST', '/display/sessions', json.dumps({'enabled': False, 'style': 'list'}),
                                 {'Content-Type': 'application/json'})
                    self.assertEqual(conn.getresponse().status, 200)
                return out
            with mock.patch.object(PhotoDisplay, 'listed', listing):
                self.switch_on(rig)
                rig.clock.advance(3 * rig.poll)
                rig.clock.settle()
        self.assertTrue(asked)
        self.assertFalse([name for name, image in rig.album['files'].items() if 6000 in screen_times(image)])
        self.assertEqual(json.loads(urlopen(f'http://127.0.0.1:{rig.port}/display').read())['status'], 'ok')

    def test_off_while_an_sd_pro_takes_the_titles_never_shows_them(self):
        history(self.home, time.time() - 30)
        rig, upload, asked = Rig(self), PhotoDisplay.upload, []

        def sending(device, name, image):
            out = upload(device, name, image)
            if not asked and 6000 in screen_times(image):  # Off is saved while the clock takes the picture
                asked.append(True)
                conn = http.client.HTTPConnection('127.0.0.1', rig.port, timeout=5)
                conn.request('POST', '/display/sessions', json.dumps({'enabled': False, 'style': 'list'}),
                             {'Content-Type': 'application/json'})
                self.assertEqual(conn.getresponse().status, 200)
            return out
        with mock.patch.object(PhotoDisplay, 'upload', sending):
            self.switch_on(rig)
            rig.clock.advance(3 * rig.poll)
            rig.clock.settle()
        self.assertTrue(asked)
        self.assertFalse([image for _, image in rig.played if 6000 in screen_times(image)])  # in a slot, never on

    def test_off_while_the_clock_is_switched_over_shows_no_titles(self):
        # The titles are on the clock already, not shown: a full activation reads its settings before it shows them.
        history(self.home, time.time() - 30)

        class On(Rig):
            """A Rig whose config has the session screens on from the start, on `style`."""
            style = 'arcade'

            def start(self):
                path = self.dir / 'config.json'
                saved = dict(json.loads(path.read_text(encoding='utf-8')), display_style=self.style,
                             session_screens={'enabled': True, 'style': 'list'})
                path.write_text(json.dumps(saved), encoding='utf-8')
                rigs.append(self)
                super().start()

        class OnDigital(On):
            style = 'digital'  # a still face alone, a loop with its sessions
        for model, kind in (('sdpro', PhotoDisplay), ('ultra', UltraDisplay)):
            for rig_kind in (On, OnDigital):
                with self.subTest(model, style=rig_kind.style):
                    rigs, sent, asked, shown = [], [], [], []
                    upload, capture, request = kind.upload, kind.capture, PhotoDisplay.request

                    def sending(device, name, image):
                        if 6000 in screen_times(image):
                            sent.append(name)
                        return upload(device, name, image)

                    def reading(device):
                        out = capture(device)
                        if sent and not asked:  # Off is saved as the clock answers
                            asked.append(True)
                            conn = http.client.HTTPConnection('127.0.0.1', rigs[0].port, timeout=5)
                            conn.request('POST', '/display/sessions', json.dumps({'enabled': False, 'style': 'list'}),
                                         {'Content-Type': 'application/json'})
                            self.assertEqual(conn.getresponse().status, 200)
                        return out

                    def asking(device, path, *args, **kwargs):
                        if path.startswith('/set?img=') or path.startswith('/photo/toggle') and path.endswith('state=1'):
                            name = path.split('=')[1].split('&')[0].split('%2F')[-1]
                            shown.append(rigs[0].album['files'].get(name, b''))
                        return request(device, path, *args, **kwargs)
                    with mock.patch.object(kind, 'upload', sending), mock.patch.object(kind, 'capture', reading), \
                            mock.patch.object(PhotoDisplay, 'request', asking):
                        rig = rig_kind(self, model=model)
                        rig.clock.advance(3 * rig.poll)
                        rig.clock.settle()
                    self.assertTrue(asked)
                    self.assertTrue(shown)  # the usual face went on
                    self.assertFalse([image for image in shown if 6000 in screen_times(image)])

    def test_a_clock_start_finds_while_this_runs_gets_the_face_alone(self):
        from token_tv import cli
        history(self.home, time.time() - 30)

        class NoClock(Rig):
            """A Rig whose config has the session screens on and no clock yet."""
            def start(self):
                path = self.dir / 'config.json'
                saved = dict(json.loads(path.read_text(encoding='utf-8')), session_screens={'enabled': True, 'style': 'list'})
                del saved['device_url']
                path.write_text(json.dumps(saved), encoding='utf-8')
                super().start()
        rig = NoClock(self, model='ultra')
        rig.clock.advance(2 * rig.poll)
        rig.clock.settle()
        self.assertEqual(rig.uploads(), [])
        path = rig.dir / 'config.json'
        with mock.patch('token_tv.device.find_clocks', return_value=[rig.url]), mock.patch('sys.stdout', io.StringIO()):
            self.assertTrue(cli.clock_now(path, load_config(path), True))  # `start`, by hand
        for _ in range(4):
            rig.clock.advance(rig.poll)
            rig.clock.settle()
        self.assertTrue(rig.uploads())
        self.assertNotIn(6000, screen_times(rig.showing()[0]))
        shown = json.loads(urlopen(f'http://127.0.0.1:{rig.port}/display').read())
        self.assertFalse(shown['sessions']['enabled'])
        self.assertIn('searching the network', shown['sessions_note'])
        self.switch_on(rig)  # turned on again: this clock is the owner's
        rig.clock.advance(3 * rig.poll)
        rig.clock.settle()
        self.assertIn(6000, screen_times(rig.showing()[0]))

    def test_only_an_ultra_gets_its_screens_in_short_frames(self):
        history(self.home, time.time() - 30)
        for model in ('ultra', 'sdpro'):
            with self.subTest(model):
                rig = Rig(self, model=model)
                self.switch_on(rig)
                rig.clock.advance(3 * rig.loop(rig.showing()[0]))
                rig.clock.settle()
                shown = rig.showing()[0]
                self.assertEqual(screen_times(shown)[-1], 6000)
                self.assertEqual(max(gif_delays(shown)), 500 if model == 'ultra' else 6000)  # (no pace added on an SD_PRO)

    def test_a_found_clock_waits_for_its_address_to_be_saved(self):
        self.found_as_the_config_breaks('{')

    def test_a_found_clock_waits_for_a_config_that_is_one(self):
        self.found_as_the_config_breaks('null')

    def found_as_the_config_breaks(self, broken):
        import socket
        with socket.socket() as probe:  # an address nothing answers at: the clock's old one
            probe.bind(('127.0.0.1', 0))
            old = f'http://127.0.0.1:{probe.getsockname()[1]}'
        history(self.home, time.time() - 30)
        found = {}

        def search(*args, **kwargs):
            if found.get('broken'):  # the config cannot be read just as the clock is found
                (rig.dir / 'config.json').write_text(broken, encoding='utf-8')
                found['searched'] = True
            return found.get('url')
        with mock.patch.object(live, 'relocate', side_effect=search):
            rig = Rig(self, model='ultra', address=old)
            self.switch_on(rig)
            saved = (rig.dir / 'config.json').read_text(encoding='utf-8')
            found.update(url=rig.url, broken=True)
            for _ in range(13):
                rig.clock.advance(rig.poll)
                rig.clock.settle()
            self.assertTrue(found.get('searched'))
            self.assertEqual(rig.uploads(), [])  # neither the titles nor the face: the old address is still the one
            self.assertTrue(rig.thread.is_alive())
            self.assertNotIn(live.clock_lock(rig.url), live.LOCKS)  # given back: another TokenTV may drive it
            found['broken'] = False
            (rig.dir / 'config.json').write_text(saved, encoding='utf-8')
            for _ in range(40):
                rig.clock.advance(rig.poll)
                rig.clock.settle()
                if rig.uploads():
                    break
        self.assertTrue(rig.uploads())
        self.assertNotIn(6000, screen_times(rig.showing()[0]))
        config = json.loads((rig.dir / 'config.json').read_text(encoding='utf-8'))
        self.assertEqual((config['device_url'], config['session_screens']['enabled']), (rig.url, False))

    def test_a_clock_found_by_searching_gets_the_face_alone(self):
        import socket
        with socket.socket() as probe:  # an address nothing answers at: the clock's old one
            probe.bind(('127.0.0.1', 0))
            old = f'http://127.0.0.1:{probe.getsockname()[1]}'
        history(self.home, time.time() - 30)
        found = {}
        with mock.patch.object(live, 'relocate', side_effect=lambda *a, **k: found.get('url')):
            rig = Rig(self, model='ultra', address=old)
            self.switch_on(rig)
            found['url'] = rig.url
            for _ in range(40):
                rig.clock.advance(rig.poll)
                rig.clock.settle()
                if rig.uploads():
                    break
        self.assertTrue(rig.uploads())  # the picture reached the clock at its new address
        self.assertNotIn(6000, screen_times(rig.showing()[0]))  # with no task titles on it
        self.assertEqual(json.loads((rig.dir / 'config.json').read_text(encoding='utf-8'))['session_screens']['enabled'], False)

    def test_an_old_loop_with_titles_is_removed_at_start(self):
        from token_tv import gif
        state = temp_dir(self)
        frames = gif.indexed([Image.new('RGB', (240, 240), c) for c in ('black', 'white')], 'Old loop')
        (state / 'tokentv.gif').write_bytes(gif.encode(frames, [70, 6000]))  # an earlier build kept its titles here
        (state / 'tokentv.jpg').write_bytes(b'kept')  # a face of its own: left alone
        live.drop_old_loop(state)
        self.assertFalse((state / 'tokentv.gif').exists())
        self.assertTrue((state / 'tokentv.jpg').exists())
        (state / 'tokentv.gif').write_bytes(gif.encode(frames, [70, 70]))  # an Arcade face: kept
        live.drop_old_loop(state)
        self.assertTrue((state / 'tokentv.gif').exists())

    def test_an_old_loop_in_use_elsewhere_costs_nothing_and_goes_later(self):
        from pathlib import Path
        from token_tv import gif
        state = temp_dir(self)
        frames = gif.indexed([Image.new('RGB', (240, 240), c) for c in ('black', 'white')], 'Old loop')
        old = state / 'tokentv.gif'
        old.write_bytes(gif.encode(frames, [70, 6000]))
        locked, unlink, replace = {'on': True}, Path.unlink, os.replace

        def busy_unlink(path, *args, **kwargs):
            if locked['on'] and path.name == 'tokentv.gif':
                raise PermissionError(13, 'in use by another program')
            return unlink(path, *args, **kwargs)

        def busy_replace(source, target, *args, **kwargs):
            if locked['on'] and str(target).endswith('tokentv.gif'):
                raise PermissionError(13, 'in use by another program')
            return replace(source, target, *args, **kwargs)
        said = io.StringIO()
        with mock.patch.object(Path, 'unlink', busy_unlink), mock.patch.object(os, 'replace', busy_replace), \
                mock.patch('sys.stdout', said):
            rig = Rig(self, state_dir=state)
            self.assertTrue(rig.played)  # an Arcade face, whose own copy goes by that name: on the clock all the same
            rig.clock.advance(3 * rig.poll)
            rig.clock.settle()
            self.assertEqual(said.getvalue().count('old picture with task titles'), 1)  # said once
            self.assertTrue(old.exists())
            locked['on'] = False
            rig.clock.advance(3 * rig.poll)
            rig.clock.settle()
        self.assertFalse(old.exists() and max(gif_delays(old.read_bytes())) >= 6000)  # gone, or a plain face's copy

    def test_a_loop_with_session_titles_is_not_kept_on_disk(self):
        history(self.home, time.time() - 30)
        rig = Rig(self)
        self.switch_on(rig)
        rig.clock.advance(3 * rig.loop(rig.showing()[0]))
        rig.clock.settle()
        on_clock = rig.showing()[0]
        self.assertIn(6000, screen_times(on_clock))  # the loop with the session is on the clock
        self.assertEqual(list(rig.state.glob('tokentv.*')), [])  # no picture kept, and an older one taken away

    def test_a_raised_hand_does_not_wait_behind_the_session_screens(self):
        history(self.home, time.time() - 30)
        rig = Rig(self)
        self.switch_on(rig)
        rig.clock.advance(3 * rig.loop(rig.showing()[0]))
        rig.clock.settle()
        rig.clock.to(rig.end_of_loop() + 1)  # early in a loop: its session screens are still to come
        since = rig.clock.now()
        self.assertGreater(rig.end_of_loop() - since, 5)
        rig.say('claude.ask')  # Claude Code waits for you
        went = [when for when, _ in rig.played if when >= since]
        self.assertTrue(went)  # on the clock now, not as the loop with the sessions ends
        self.assertLess(went[0] - since, 1)

    def test_a_raised_hand_waits_when_the_sessions_did_not_fit(self):
        history(self.home, time.time() - 30)
        rig = Rig(self)
        self.switch_on(rig)
        rig.clock.advance(3 * rig.loop(rig.showing()[0]))
        rig.clock.settle()
        self.assertIn(6000, screen_times(rig.showing()[0]))  # the loop with the session on the clock
        with mock.patch.object(session_faces, 'GIF_LIMIT', 1):  # now no session screen fits: the plain face goes
            history(self.home, time.time() - 20, name='s2.jsonl')  # (a second session: a redraw)
            rig.clock.advance(2 * rig.poll)
            rig.clock.settle()
            self.assertNotIn(6000, screen_times(rig.showing()[0]))  # the face alone on the clock
            rig.clock.to(rig.end_of_loop() + 1)
            since = rig.clock.now()
            self.assertGreater(rig.end_of_loop() - since, 1)
            rig.say('claude.ask')
            self.assertEqual([when for when, _ in rig.played if when >= since], [])  # its loop plays out first


if __name__ == '__main__':
    unittest.main()
