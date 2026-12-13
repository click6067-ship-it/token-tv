"""Holding one screen on the clock (the face or a session) from a key, and letting go with 0 (synthetic data only)."""
import json
import time
import unittest
from datetime import datetime, timezone

from helpers import temp_dir
from test_session_screens import ACCOUNT, own_claude_home
from token_tv.live import DisplayPreferences, NoScreen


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


if __name__ == '__main__':
    unittest.main()
