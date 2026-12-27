"""Holding one screen on the clock (the face or a session) from a key, and letting go with 0 (synthetic data only)."""
import json
import threading
import time
import unittest
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from helpers import screen_times, temp_dir
from test_moments import Rig
from test_session_screens import ACCOUNT, own_claude_home
from token_tv import live
from token_tv.live import DisplayPreferences, NoScreen, from_this_computer, handler
from token_tv.state import UsageStore


def write_session(home, name, title, at, ended=False):
    """A synthetic session in `home`: two tasks, one in progress; its turn ended (stopped) or not (working)."""
    stamp = datetime.fromtimestamp(at, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')
    entries = [{'type': 'custom-title', 'customTitle': title},
               {'type': 'assistant', 'timestamp': stamp, 'message': {
                   'role': 'assistant', 'stop_reason': 'end_turn' if ended else 'tool_use', 'content': [
                       {'type': 'tool_use', 'id': 'toolu_' + name, 'name': 'mcp__ccd_turn__update_plan',
                        'input': {'items': [{'content': 'First step', 'status': 'in_progress'},
                                            {'content': 'Second step', 'status': 'pending'}]}}]}}]
    path = home / 'projects' / 'proj' / f'{name}.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(e) + '\n' for e in entries), encoding='utf-8')
    return path


class HoldStateTests(unittest.TestCase):
    def setUp(self):
        self.dir = temp_dir(self)
        self.home = self.dir / 'home'
        own_claude_home(self, self.home)
        self.path = self.dir / 'config.json'
        config = {'accounts': [dict(ACCOUNT, source_home=str(self.home))], 'display_style': 'digital',
                  'session_screens': {'enabled': True, 'style': 'list'}}
        self.path.write_text(json.dumps(config), encoding='utf-8')
        self.prefs = DisplayPreferences(self.path, config)
        self.now = time.time()
        self.a = write_session(self.home, 'a', 'Alpha', self.now - 30)
        self.b = write_session(self.home, 'b', 'Beta', self.now - 20)

    def test_hold_by_position_then_follow_the_session(self):
        self.prefs.hold_screen(3, self.now)  # screen 3: the second session in the loop now
        kind, held, screen = self.prefs.held_view(self.now)
        self.assertEqual((kind, held.key, screen), ('session', str(self.b), 3))
        write_session(self.home, 'a', 'Alpha', self.now - 30, ended=True)  # Alpha stops: it goes first in the loop
        kind, held, screen = self.prefs.held_view(self.now + 1)
        self.assertEqual((held.key, held.title), (str(self.b), 'Beta'))  # still Beta, whatever its place now

    def test_hold_face_and_release(self):
        self.prefs.hold_screen(1, self.now)
        self.assertEqual(self.prefs.held_view(self.now), ('face',))
        self.prefs.hold_screen(0, self.now)
        self.assertIsNone(self.prefs.held_view(self.now))
        self.assertIsNone(self.prefs.held_payload(True))

    def test_no_such_screen(self):
        with self.assertRaises(NoScreen):
            self.prefs.hold_screen(5, self.now)  # the face and 2 sessions: screens 1 to 3
        self.assertIsNone(self.prefs.held_view(self.now))
        with self.assertRaises(ValueError):
            self.prefs.hold_screen(10, self.now)
        self.prefs.set_sessions(False, 'list')
        with self.assertRaises(NoScreen):
            self.prefs.hold_screen(2, self.now)

    def test_released_when_the_session_stops_counting(self):
        self.prefs.hold_screen(2, self.now)
        self.a.unlink()
        self.assertIsNone(self.prefs.held_view(self.now + 1))
        self.assertIsNone(self.prefs.held_payload(True))

    def test_released_when_session_screens_go_off(self):
        self.prefs.hold_screen(2, self.now)
        self.prefs.set_sessions(False, 'list')
        self.assertIsNone(self.prefs.held_view(self.now))

    def test_payload_hides_the_title_off_this_computer(self):
        self.prefs.hold_screen(2, self.now)
        self.assertEqual(self.prefs.held_payload(True), {'screen': 2, 'title': 'Alpha'})
        self.assertEqual(self.prefs.held_payload(False), {'screen': 2})
        self.prefs.hold_screen(1, self.now)
        self.assertEqual(self.prefs.held_payload(True), {'screen': 1, 'title': None})

    def test_off_while_a_key_reads_the_sessions_wins(self):
        real = self.prefs.screens

        def screens(now):  # Working sessions goes Off while the key is still reading which session is screen 2
            found = real(now)
            self.prefs.set_sessions(False, 'list')
            return found
        self.prefs.screens = screens
        with self.assertRaises(NoScreen):
            self.prefs.hold_screen(2, self.now)
        self.assertIsNone(self.prefs.held_payload(True))  # nothing held after the Off

    def test_a_later_key_wins_over_one_still_reading(self):
        real = self.prefs.screens

        def screens(now):  # 1 is pressed while 2 is still reading
            found = real(now)
            self.prefs.hold_screen(1, now)
            return found
        self.prefs.screens = screens
        self.prefs.hold_screen(2, self.now)
        self.assertEqual(self.prefs.held_view(self.now), ('face',))  # the last key pressed

    def test_a_key_is_kept_when_a_hold_lets_go_meanwhile(self):
        real = self.prefs.screens

        def screens(now):  # an old hold lets go (its session left) while the key reads
            found = real(now)
            with self.prefs.lock:
                self.prefs.hold_count += 1
            return found
        self.prefs.screens = screens
        self.prefs.hold_screen(2, self.now)
        self.assertEqual(self.prefs.held_payload(True), {'screen': 2, 'title': 'Alpha'})

    def test_a_style_change_while_a_key_reads_is_no_off(self):
        real = self.prefs.screens

        def screens(now):
            found = real(now)
            self.prefs.set_sessions(True, 'mascot')
            return found
        self.prefs.screens = screens
        self.prefs.hold_screen(2, self.now)
        self.assertEqual(self.prefs.held_payload(True), {'screen': 2, 'title': 'Alpha'})

    def test_the_number_is_the_place_on_the_clock(self):
        a, b = self.prefs.screens(self.now)
        self.prefs.on_clock([b, a])  # the loop on the clock (drawn before the order changed)
        self.prefs.hold_screen(2, self.now)
        self.assertEqual(self.prefs.held_payload(True), {'screen': 2, 'title': 'Beta'})  # what screen 2 showed
        self.prefs.on_clock([a])
        with self.assertRaises(NoScreen):
            self.prefs.hold_screen(3, self.now)  # the clock's loop has one session
        self.prefs.on_clock([a, b])
        self.b.unlink()  # gone since that loop was drawn
        with self.assertRaises(NoScreen):
            self.prefs.hold_screen(3, self.now)

    def test_hold_wakes_the_clock(self):
        calls = []
        self.prefs.on_hold = lambda: calls.append(1)
        self.prefs.hold_screen(2, self.now)
        self.prefs.hold_screen(0, self.now)
        self.assertEqual(len(calls), 2)


class ShowEndpointTests(unittest.TestCase):
    def setUp(self):
        HoldStateTests.setUp(self)
        row = dict(ACCOUNT, status='ok', windows=[{'label': 'WEEK', 'used_percent': 40, 'resets_at': None}], fetched_at=100)
        self.store = UsageStore([ACCOUNT], fetch=mock.Mock(return_value=row))
        self.store.refresh()
        self.root = self.serve()

    def serve(self, **options):
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler(self.store, self.prefs, **options))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f'http://127.0.0.1:{server.server_port}'

    def show(self, body, root=None):
        return urlopen(Request((root or self.root) + '/display/show', data=body, headers={'Content-Type': 'application/json'}))

    def test_show_and_release(self):
        with self.show(b'{"screen": 2}') as response:
            answer = json.load(response)
        self.assertEqual(answer['held'], {'screen': 2, 'title': 'Alpha'})
        self.assertEqual(answer['status'], 'preview_only')  # this config has no clock: the command can say so
        with urlopen(self.root + '/display') as response:
            self.assertEqual(json.load(response)['held'], {'screen': 2, 'title': 'Alpha'})
        with self.show(b'{"screen": 0}') as response:
            self.assertIsNone(json.load(response)['held'])

    def test_no_such_screen_is_409_and_changes_nothing(self):
        with self.assertRaises(HTTPError) as caught:
            self.show(b'{"screen": 5}')
        self.assertEqual(caught.exception.code, 409)
        self.assertIn(b'No screen 5', caught.exception.read())
        self.assertIsNone(self.prefs.held_payload(True))

    def test_bad_bodies_are_400(self):
        for body in (b'{"screen": "2"}', b'{"screen": 2.5}', b'{"screen": true}', b'{"screen": 2, "x": 1}',
                     b'{"screen": 10}', b'[]', b'nope'):
            with self.assertRaises(HTTPError) as caught:
                self.show(body)
            self.assertEqual(caught.exception.code, 400, body)

    def test_from_another_computer_is_403(self):
        self.assertTrue(from_this_computer(('127.0.0.1', 5000)))
        self.assertTrue(from_this_computer(('::1', 5000, 0, 0)))
        self.assertFalse(from_this_computer(('192.168.1.50', 5000)))
        self.assertFalse(from_this_computer(('not an address', 5000)))
        with mock.patch.object(live, 'from_this_computer', return_value=False):
            with self.assertRaises(HTTPError) as caught:
                self.show(b'{"screen": 2}')
        self.assertEqual(caught.exception.code, 403)
        self.assertIsNone(self.prefs.held_payload(True))

    def test_the_preview_shows_what_is_held(self):
        with urlopen(self.root + '/frame/0.jpg') as response:
            self.assertEqual(response.read()[:4], b'GIF8')  # the loop: face and both sessions
        self.prefs.hold_screen(2, self.now)
        with urlopen(self.root + '/frame/0.jpg') as response:
            held = response.read()
        self.assertEqual(held[:3], b'\xff\xd8\xff')  # the held session alone
        self.prefs.hold_screen(1, self.now)
        with urlopen(self.root + '/frame/0.jpg') as response:
            face = response.read()
        self.assertEqual(face[:3], b'\xff\xd8\xff')  # the Digital face alone
        self.assertNotEqual(face, held)

    def test_network_dashboard_shows_no_title(self):
        self.prefs.hold_screen(2, self.now)
        root = self.serve(local_only=False, names=['clockbox'])
        with urlopen(root + '/display') as response:
            self.assertEqual(json.load(response)['held'], {'screen': 2})
        for path, body in (('/display/style', b'{"style": "digital"}'),
                           ('/display/sessions', b'{"enabled": true, "style": "list"}')):
            with urlopen(Request(root + path, data=body, headers={'Content-Type': 'application/json'})) as response:
                self.assertEqual(json.load(response)['held'], {'screen': 2}, path)


class ClockHoldTests(unittest.TestCase):
    """live.main on the fake clocks of test_moments: two working sessions in a temporary Claude home."""

    def setUp(self):
        self.home = temp_dir(self)
        patcher = mock.patch.object(live, 'homes_from_config', return_value=[self.home])
        patcher.start()
        self.addCleanup(patcher.stop)
        now = time.time()
        write_session(self.home, 'a', 'Alpha', now - 30)
        write_session(self.home, 'b', 'Beta', now - 20)

    def post(self, rig, path, body):
        import http.client
        conn = http.client.HTTPConnection('127.0.0.1', rig.port, timeout=5)
        conn.request('POST', path, json.dumps(body), {'Content-Type': 'application/json'})
        response = conn.getresponse()
        return response.status, json.loads(response.read() or b'null')

    def on_clock(self, rig):
        """The bytes of the picture the fake Ultra shows now: the file its last /set?img= chose."""
        from urllib.parse import parse_qs, unquote, urlparse
        chosen = [path for _, method, path in rig.log if method == 'GET' and path.startswith('/set?img=')]
        name = unquote(parse_qs(urlparse(chosen[-1]).query)['img'][0]).rsplit('/', 1)[-1]
        return rig.album['files'][name]

    def rig(self):
        rig = Rig(self, model='ultra')
        self.assertEqual(self.post(rig, '/display/sessions', {'enabled': True, 'style': 'list'})[0], 200)
        rig.clock.settle()
        rig.clock.advance(3 * rig.loop(rig.showing()[0]))
        rig.clock.settle()
        self.assertIn(6000, screen_times(rig.showing()[0]))  # the loop with the sessions is on the clock
        return rig

    def test_a_held_title_is_not_kept_on_disk(self):
        rig = self.rig()
        self.assertEqual(self.post(rig, '/display/show', {'screen': 3})[0], 200)
        rig.clock.advance(2 * rig.poll)
        rig.clock.settle()
        kept = {path.name: path.read_bytes() for path in rig.state.iterdir() if path.is_file() and path.suffix == '.json'}
        self.assertEqual(json.loads(kept['snapshot.json'])['display']['held'], {'screen': 3})
        self.assertEqual([name for name, data in kept.items() if b'Alpha' in data or b'Beta' in data], [])

    def test_holding_a_session_goes_at_once(self):
        rig = self.rig()
        loop_ends = rig.end_of_loop()
        rig.clock.advance(1)  # somewhere in the loop
        asked = rig.clock.now()
        self.assertEqual(self.post(rig, '/display/show', {'screen': 3})[0], 200)
        rig.clock.settle()
        image = self.on_clock(rig)
        self.assertEqual(image[:3], b'\xff\xd8\xff')  # one still screen
        self.assertLess(rig.uploads()[-1], loop_ends)  # not held back till the loop's end
        self.assertGreaterEqual(rig.uploads()[-1], asked)
        from PIL import Image
        import io
        with Image.open(io.BytesIO(image)) as held:
            corner = held.convert('RGB').crop((180, 216, 240, 240))
            self.assertTrue(any(p[0] > 180 and 90 < p[1] < 150 for p in corner.getdata()))  # HOLD, in the accent colour

    def test_a_key_holds_the_session_the_clock_shows_there(self):
        rig = self.rig()
        write_session(self.home, '0', 'Zero', time.time() - 10)  # a new session, first by order, not yet drawn
        status, body = self.post(rig, '/display/show', {'screen': 2})
        self.assertEqual(status, 200)
        self.assertEqual(body['held'], {'screen': 2, 'title': 'Alpha'})  # screen 2 on the clock: Alpha

    def test_after_holding_the_face_a_session_key_still_works(self):
        rig = self.rig()
        self.assertEqual(self.post(rig, '/display/show', {'screen': 1})[0], 200)
        rig.clock.settle()
        status, body = self.post(rig, '/display/show', {'screen': 2})
        self.assertEqual((status, body['held']), (200, {'screen': 2, 'title': 'Alpha'}))

    def test_a_key_while_a_redraw_waits_still_goes_at_once(self):
        rig = self.rig()
        loop_ends = rig.end_of_loop()
        rig.clock.advance(1)
        self.assertEqual(self.post(rig, '/display/style', {'style': 'digital'})[0], 200)  # waits for the loop's end
        rig.clock.settle()
        asked = rig.clock.now()
        self.post(rig, '/display/show', {'screen': 3})
        rig.clock.settle()
        self.assertEqual(self.on_clock(rig)[:3], b'\xff\xd8\xff')
        self.assertLess(rig.uploads()[-1], loop_ends)
        self.assertGreaterEqual(rig.uploads()[-1], asked)

    def test_zero_brings_back_the_loop(self):
        rig = self.rig()
        self.post(rig, '/display/show', {'screen': 2})
        rig.clock.settle()
        self.post(rig, '/display/show', {'screen': 0})
        rig.clock.settle()
        self.assertIn(6000, screen_times(rig.showing()[0]))

    def test_moments_wait_while_a_session_is_held(self):
        rig = self.rig()
        self.post(rig, '/display/show', {'screen': 2})
        rig.clock.settle()
        sent = len(rig.uploads())
        rig.say('claude.ask')
        rig.clock.advance(60)
        rig.clock.settle()
        self.assertEqual(len(rig.uploads()), sent)  # the held screen stays
        self.post(rig, '/display/show', {'screen': 0})
        rig.clock.settle()
        rig.clock.advance(3 * rig.loop(rig.showing()[0]))
        rig.clock.settle()
        self.assertLess(max(screen_times(rig.showing()[0])), 6000)  # the wait shows now, with no session screens

    def test_keys_in_a_row_end_on_the_last(self):
        rig = self.rig()
        for screen in (2, 3, 2):
            self.post(rig, '/display/show', {'screen': screen})
        rig.clock.settle()
        self.assertEqual(self.on_clock(rig)[:3], b'\xff\xd8\xff')
        status, body = self.post(rig, '/display/show', {'screen': 2})  # the same again: still screen 2
        self.assertEqual(body['held']['title'], 'Alpha')

    def test_holding_the_face_keeps_it_alone(self):
        rig = self.rig()
        self.post(rig, '/display/show', {'screen': 1})
        rig.clock.settle()
        self.assertNotIn(6000, screen_times(rig.showing()[0]))


class ShowCommandTests(unittest.TestCase):
    serve = ShowEndpointTests.serve
    def setUp(self):
        ShowEndpointTests.setUp(self)
        self.config = self.dir / 'tt' / 'config.json'
        (self.dir / 'tt' / 'state').mkdir(parents=True)
        self.config.write_text('{}', encoding='utf-8')

    def run_show(self, screen):
        from contextlib import redirect_stdout
        from io import StringIO
        from token_tv import cli
        said = StringIO()
        with redirect_stdout(said):
            code = cli.main(['show', str(screen), '--config', str(self.config)])
        return code, said.getvalue().strip()

    def test_show_without_tokentv_says_so(self):
        code, out = self.run_show(2)
        self.assertEqual((code, out), (1, 'TokenTV is not running on this computer'))
        import socket
        with socket.socket() as probe:  # a port nothing listens on: a live.url left from a TokenTV that stopped
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        (self.dir / 'tt' / 'state' / 'live.url').write_text(f'http://127.0.0.1:{port}', encoding='utf-8')
        began = time.monotonic()
        code, out = self.run_show(2)
        self.assertEqual((code, out), (1, 'TokenTV is not running on this computer'))
        self.assertLess(time.monotonic() - began, 4)

    def test_show_talks_to_the_running_tokentv(self):
        (self.dir / 'tt' / 'state' / 'live.url').write_text(self.root, encoding='utf-8')
        self.assertEqual(self.run_show(2), (0, 'Holding screen 2: Alpha (no clock connected: nothing reaches a clock)'))
        self.prefs.config['device_url'] = 'http://192.0.2.9'
        self.prefs.status = 'error'
        self.prefs.problem('no_answer', 'http://192.0.2.9')
        code, out = self.run_show(1)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith('Holding the face (the clock gets no pictures now: '), out)
        self.assertEqual(self.run_show(5), (1, 'No screen 5: the loop has the face and 2 sessions'))
        self.prefs.status, self.prefs.trouble = 'ok', None
        self.assertEqual(self.run_show(0), (0, 'Back to the loop'))


if __name__ == '__main__':
    unittest.main()


class MovedClockTests(unittest.TestCase):
    """A clock that got a new address from the router is found there, with no session held and screens off."""

    def test_the_clock_is_found_at_its_new_address(self):
        import socket
        with socket.socket() as probe:  # an address nothing answers at: the clock's old one
            probe.bind(('127.0.0.1', 0))
            old = f'http://127.0.0.1:{probe.getsockname()[1]}'
        found = {}
        patcher = mock.patch.object(live, 'relocate', side_effect=lambda *a, **k: found.get('url'))
        patcher.start()
        self.addCleanup(patcher.stop)
        rig = Rig(self, model='ultra', address=old)
        found['url'] = rig.url
        for _ in range(40):
            rig.clock.advance(rig.poll)
            rig.clock.settle()
            if rig.uploads():
                break
        self.assertTrue(rig.uploads())  # the picture reached the clock at its new address
        self.assertTrue(rig.thread.is_alive())
