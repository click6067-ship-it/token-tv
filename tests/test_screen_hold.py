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

from helpers import temp_dir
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
            self.assertEqual(json.load(response)['held'], {'screen': 2, 'title': 'Alpha'})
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

    def test_network_dashboard_shows_no_title(self):
        self.prefs.hold_screen(2, self.now)
        root = self.serve(local_only=False, names=['clockbox'])
        with urlopen(root + '/display') as response:
            self.assertEqual(json.load(response)['held'], {'screen': 2})


if __name__ == '__main__':
    unittest.main()
