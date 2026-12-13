"""Codex sessions on the clock: reading a Codex history a little at a time (synthetic histories only)."""
import json
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from helpers import temp_dir
from token_tv import codex_sessions
from token_tv.codex_sessions import CodexLog, classify_codex, codex_homes, codex_titles, read_codex

T0 = datetime(2026, 12, 13, 10, tzinfo=timezone.utc).timestamp()
NOW = T0 + 60


def stamp(seconds):
    return datetime.fromtimestamp(T0 + seconds, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')


def line(kind, payload, at=0):
    return json.dumps({'timestamp': stamp(at), 'type': kind, 'payload': payload}) + '\n'


def meta(cwd='C:\\work\\proj', source='vscode', originator='Codex Desktop', sid='thread-1'):
    return line('session_meta', {'id': sid, 'cwd': cwd, 'source': source, 'originator': originator})


def event(kind, at=0, **fields):
    return line('event_msg', dict(fields, type=kind), at)


def item(kind, at=0, **fields):
    return event('item_completed', at, item=dict(fields, type=kind))


def command(text, at=0):
    return item('CommandExecution', at, command=['pwsh.exe', '-Command', text], exit_code=0, status='completed')


def ask(at=0):
    return line('response_item', {'type': 'function_call', 'name': 'request_user_input_async', 'call_id': 'c1',
                                  'arguments': '{}'}, at)


class ReadCodexTests(unittest.TestCase):
    def setUp(self):
        self.dir = temp_dir(self)
        self.path = self.dir / 'sessions' / '2026' / '12' / '13' / 'rollout-2026-12-13T10-00-00-thread-1.jsonl'
        self.path.parent.mkdir(parents=True)

    def write(self, *lines, mode='w'):
        with self.path.open(mode, encoding='utf-8', newline='') as f:
            f.write(''.join(lines))

    def session(self, now=NOW, title=None):
        return classify_codex(read_codex(CodexLog(), self.path), title, now)

    def test_working_with_actions_and_counts(self):
        self.write(meta(), event('task_started', 1, turn_id='t1'), command('npm test', 2), command('git status', 3),
                   item('FileChange', 4, changes={'C:/work/proj/a.py': {}, 'C:/work/proj/b.py': {}}, status='completed'))
        s = self.session()
        self.assertEqual((s.kind, s.state, s.project, s.turn_commands, s.turn_files), ('codex', 'working', 'proj', 2, 2))
        self.assertEqual(s.actions, (('command', 'npm test'), ('command', 'git status'), ('file', 'a.py +1')))
        self.assertEqual(s.last_activity, T0 + 4)

    def test_counts_are_for_this_turn(self):
        self.write(meta(), event('task_started', 1), command('a', 2), event('task_complete', 3),
                   event('task_started', 4), command('b', 5))
        self.assertEqual(self.session().turn_commands, 1)

    def test_tool_and_message_actions(self):
        self.write(meta(), event('task_started', 1), item('McpToolCall', 2, server='github', tool='search', status='ok'),
                   item('AgentMessage', 3, content=[{'type': 'text', 'text': 'All checks passed, opening the PR now'}]))
        self.assertEqual(self.session().actions, (('tool', 'github.search'),
                                                  ('message', 'All checks passed, opening the PR now')))

    def test_done_after_turn_closes(self):
        self.write(meta(), event('task_started', 1), command('x', 2), event('task_complete', 3))
        self.assertEqual(self.session(T0 + 3 + 599).state, 'done')
        self.assertIsNone(self.session(T0 + 3 + 601))

    def test_question_while_working_is_still_working(self):
        self.write(meta(), event('task_started', 1), ask(2), command('still going', 3))
        s = self.session()
        self.assertEqual((s.state, s.waiting), ('working', True))

    def test_question_left_when_the_turn_closes_is_stopped(self):
        self.write(meta(), event('task_started', 1), ask(2), event('task_complete', 3))
        s = self.session()
        self.assertEqual((s.state, s.waiting), ('stopped', True))
        self.assertEqual(self.session(T0 + 3 + 7199).state, 'stopped')
        self.assertIsNone(self.session(T0 + 3 + 7201))

    def test_answered_question_is_not_waiting(self):
        self.write(meta(), event('task_started', 1), ask(2), item('UserMessage', 3, content=[{'type': 'text', 'text': 'yes'}]),
                   event('task_complete', 4))
        s = self.session()
        self.assertEqual((s.state, s.waiting), ('done', False))

    def test_turn_error_is_stopped(self):
        self.write(meta(), event('task_started', 1), event('task_complete', 2, error={'message': 'usage limit reached',
                                                                                   'codex_error_info': {}}))
        s = self.session()
        self.assertEqual((s.state, s.error), ('stopped', 'usage limit reached'))

    def test_quiet_open_turn_is_stopped(self):
        self.write(meta(), event('task_started', 1), command('long build', 2))
        self.assertEqual(self.session(T0 + 2 + 601).state, 'stopped')

    def test_subagent_and_claude_code_sessions_are_skipped(self):
        self.write(meta(source={'subagent': {'other': 'guardian'}}), meta(source='vscode'), event('task_started', 1))
        self.assertIsNone(self.session())  # the first session_meta is the session's own
        self.write(meta(originator='Claude Code'), event('task_started', 1))
        self.assertIsNone(self.session())
        self.write(meta())  # no turn yet
        self.assertIsNone(self.session())

    def test_reads_only_what_was_added(self):
        self.write(meta(), event('task_started', 1), command('one', 2))
        log = read_codex(CodexLog(), self.path)
        before = self.path.stat().st_size
        added = command('two', 3) + command('three', 4)
        self.write(added, mode='a')
        read = []
        real_open = Path.open

        def counting_open(path, *args, **kwargs):
            handle = real_open(path, *args, **kwargs)
            real_read = handle.read
            handle.read = lambda *a: read.append(len(chunk := real_read(*a))) or chunk
            return handle
        with mock.patch.object(Path, 'open', counting_open):
            log = read_codex(log, self.path)
        self.assertEqual(sum(read), self.path.stat().st_size - before)
        self.assertEqual(classify_codex(log, None, NOW).turn_commands, 3)

    def test_partial_line_waits_for_the_next_read(self):
        whole = command('half written', 2)
        self.write(meta(), event('task_started', 1), whole[:40])
        log = read_codex(CodexLog(), self.path)
        self.assertEqual(classify_codex(log, None, NOW).turn_commands, 0)
        self.write(whole[40:], mode='a')
        log = read_codex(log, self.path)
        self.assertEqual(classify_codex(log, None, NOW).turn_commands, 1)
        log = read_codex(log, self.path)  # nothing new: nothing counted twice
        self.assertEqual(classify_codex(log, None, NOW).turn_commands, 1)

    def test_titles_and_fallback(self):
        self.write(meta(), event('task_started', 1))
        self.assertEqual(codex_titles(self.dir), {})
        (self.dir / 'session_index.jsonl').write_text(
            json.dumps({'id': 'thread-1', 'thread_name': 'Old name', 'updated_at': 'x'}) + '\n' +
            json.dumps({'id': 'thread-1', 'thread_name': 'Fix the importer', 'updated_at': 'y'}) + '\n', encoding='utf-8')
        titles = codex_titles(self.dir)
        log = read_codex(CodexLog(), self.path)
        self.assertEqual(classify_codex(log, titles.get(log.session_id), NOW).title, 'Fix the importer')
        self.assertEqual(classify_codex(log, None, NOW).title, 'proj')


class CodexHomesTests(unittest.TestCase):
    def test_homes(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('CODEX_HOME', None)
            default = Path('~/.codex').expanduser()
            config = {'accounts': [{'provider': 'codex', 'source_home': '~/b'}, {'provider': 'claude', 'source_home': '~/c'}]}
            self.assertEqual(codex_homes(config), [default, Path('~/b').expanduser()])
        with mock.patch.dict(os.environ, {'CODEX_HOME': '~/elsewhere'}):
            self.assertEqual(codex_homes({}), [Path('~/elsewhere').expanduser()])


if __name__ == '__main__':
    unittest.main()
