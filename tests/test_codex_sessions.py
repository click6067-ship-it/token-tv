"""Codex sessions on the clock: reading a Codex history a little at a time (synthetic histories only)."""
import json
import os
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from helpers import temp_dir
from token_tv import codex_sessions
from token_tv.sessions import SessionReader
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
        self.assertEqual(s.actions, ())  # commands and files are counted, never shown
        self.assertEqual(s.last_activity, T0 + 4)

    def test_the_latest_message_outlives_many_commands(self):
        self.write(meta(), event('task_started', 1), self.message('Profiling the import first.', 2),
                   *[command(f'step {n}', 3 + n) for n in range(6)],
                   item('McpToolCall', 10, server='github', tool='search'))
        self.assertEqual(self.session().actions[-1], ('message', 'Profiling the import first.'))

    def test_powershell_commands_read_as_what_they_do(self):
        self.write(meta(), event('task_started', 1),
                   command("[IO.File]::WriteAllText((Join-Path (Get-Location) 'app/Services/BrokerActivityService.php'), @'\n<?php\nnamespace App;\n'@)", 2),
                   command('Get-Content app/Models/RewardRedemption.php -TotalCount 46; Get-Content app/Http/Controllers/Admin/DashboardController.php', 3),
                   command("rg -n 'BrokerActivity' app", 4),
                   command('php artisan test --filter=Dashboard; Write-Output done', 5),
                   command("Set-Content -Path 'routes/web.php' -Value $x; Get-ChildItem app", 6))
        s = self.session()
        self.assertEqual((s.turn_commands, s.turn_files), (5, 2))  # the two writes count as files
        self.assertEqual(codex_sessions.describe_command("Set-Content -Encoding UTF8 -Path a.txt -Value $x"),
                         ('file', 'wrote a.txt', 1))
        self.assertEqual(codex_sessions.describe_command("Get-Content -Raw -Encoding UTF8 'resources/views/market.blade.php'"),
                         ('command', 'read market.blade.php', 0))
        self.assertEqual(codex_sessions.describe_command('Get-Content -TotalCount 40 app/a.php'), ('command', 'read a.php', 0))

    def message(self, text, at):
        return item('AgentMessage', at, content=[{'type': 'Text', 'text': text}])

    def test_checklist_in_a_message_becomes_the_task_list(self):
        self.write(meta(), event('task_started', 1),
                   self.message('- [x] Read the code\n- [ ] Fix the importer\n- [ ] Run the tests\n\nStarting now.', 2),
                   command('npm test', 3), self.message('No checklist in this one, just news.', 4))
        s = self.session()
        self.assertEqual([(t.title, t.status) for t in s.tasks],
                         [('Read the code', 'completed'), ('Fix the importer', 'in_progress'), ('Run the tests', 'pending')])

    def test_marked_progress_and_blocked_items(self):
        self.write(meta(), event('task_started', 1),
                   self.message('- [x] A\n- [ ] B\n- [~] C\n- [!] D', 2))
        self.assertEqual([t.status for t in self.session().tasks], ['completed', 'pending', 'in_progress', 'pending'])

    def test_the_latest_checklist_wins(self):
        self.write(meta(), event('task_started', 1), self.message('- [ ] A\n- [ ] B', 2),
                   self.message('* [x] A\n* [X] B', 3))
        self.assertEqual([t.status for t in self.session().tasks], ['completed', 'completed'])

    def test_counts_are_for_this_turn(self):
        self.write(meta(), event('task_started', 1), command('a', 2), event('task_complete', 3),
                   event('task_started', 4), command('b', 5))
        self.assertEqual(self.session().turn_commands, 1)

    def test_tool_and_message_actions(self):
        self.write(meta(), event('task_started', 1), item('McpToolCall', 2, server='github', tool='search', status='ok'),
                   item('AgentMessage', 3, content=[{'type': 'text', 'text': 'All checks passed, opening the PR now'}]))
        self.assertEqual(self.session().actions, (('message', 'All checks passed, opening the PR now'),))

    def test_files_changed_counts_each_file_once(self):
        self.write(meta(), event('task_started', 1),
                   item('FileChange', 2, changes={'C:/work/proj/a.py': {}}), item('FileChange', 3, changes={'C:\\work\\proj\\a.py': {}}),
                   command("Set-Content -Path 'C:/work/proj/a.py' -Value $x", 4), item('FileChange', 5, changes={'C:/work/proj/b.py': {}}))
        self.assertEqual(self.session().turn_files, 2)

    def test_a_new_turn_drops_the_old_checklist(self):  # I2
        self.write(meta(), event('task_started', 1), self.message('- [x] A\n- [x] B', 2), event('task_complete', 3),
                   event('task_started', 4), self.message('Something else now.', 5))
        s = self.session()
        self.assertEqual((s.tasks, s.actions[-1]), ((), ('message', 'Something else now.')))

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
        self.assertEqual(self.session(T0 + 3 + 899).state, 'stopped')
        self.assertIsNone(self.session(T0 + 3 + 901))  # quiet 15 minutes: off the clock

    def test_answered_question_is_not_waiting(self):
        self.write(meta(), event('task_started', 1), ask(2), item('UserMessage', 3, content=[{'type': 'text', 'text': 'yes'}]),
                   event('task_complete', 4))
        s = self.session()
        self.assertEqual((s.state, s.waiting), ('done', False))

    def test_a_question_answered_in_its_own_reply_is_not_waiting(self):
        answer = line('response_item', {'type': 'function_call_output', 'call_id': 'c1', 'output': 'picked B'}, 3)
        self.write(meta(), event('task_started', 1), ask(2), answer, event('task_complete', 4))
        s = self.session()
        self.assertEqual((s.state, s.waiting), ('done', False))  # the reviewer's case: answered, then the turn ends
        other = line('response_item', {'type': 'function_call_output', 'call_id': 'c9', 'output': 'x'}, 3)
        self.write(meta(), event('task_started', 1), ask(2), other, event('task_complete', 4))
        self.assertEqual(self.session().waiting, True)  # another call's answer is not this question's

    def test_the_async_questions_receipt_is_not_an_answer(self):
        receipt = line('response_item', {'type': 'function_call_output', 'call_id': 'c1', 'output': '{"accepted":true}'}, 2)
        self.write(meta(), event('task_started', 1), ask(2), receipt, event('task_complete', 3))
        self.assertEqual((self.session().state, self.session().waiting), ('stopped', True))  # sent, not answered
        said = line('response_item', {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': 'B'}]}, 4)
        self.write(said, mode='a')
        self.assertEqual(self.session().waiting, False)  # the user's own message answers it

    def test_odd_question_lines(self):
        named = line('response_item', {'type': 'function_call_output', 'call_id': 'c1', 'output': 'B',
                                       'name': 'request_user_input_async'}, 3)
        self.write(meta(), event('task_started', 1), ask(2), named, event('task_complete', 4))
        self.assertEqual(self.session().waiting, False)  # an answer that carries the name is still an answer
        no_id = line('response_item', {'type': 'function_call', 'name': 'request_user_input', 'arguments': '{}'}, 2)
        no_id_out = line('response_item', {'type': 'function_call_output', 'output': 'x'}, 3)
        self.write(meta(), event('task_started', 1), no_id, no_id_out, event('task_complete', 4))
        self.assertEqual(self.session().waiting, True)  # an answer with no call id answers nothing in particular

    def test_an_interrupted_turn_is_stopped_not_done(self):
        self.write(meta(), event('task_started', 1), self.message('- [x] A\n- [ ] B', 2),
                   event('turn_aborted', 3, reason='interrupted'))
        self.assertEqual(self.session().state, 'stopped')
        self.assertIsNone(self.session(T0 + 3 + 901))  # off the clock after 15 quiet minutes, as any stop
        self.write(meta(), event('task_started', 1), event('turn_aborted', 2, reason='replaced'))
        self.assertEqual(self.session().state, 'done')  # replaced by a new turn: not the user stopping it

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


def rollout(home, name, lines):
    path = Path(home) / 'sessions' / '2026' / '12' / '13' / f'rollout-{name}.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(lines), encoding='utf-8', newline='')
    return path


def live_stamp(seconds_ago):
    return datetime.fromtimestamp(time.time() - seconds_ago, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')


def live_line(kind, payload, ago):
    return json.dumps({'timestamp': live_stamp(ago), 'type': kind, 'payload': payload}) + '\n'


def codex_working(home, name, ago=20):
    return rollout(home, name, [live_line('session_meta', {'id': name, 'cwd': f'C:\\work\\{name}', 'source': 'vscode',
                                                           'originator': 'Codex Desktop'}, ago + 5),
                                live_line('event_msg', {'type': 'task_started'}, ago + 4),
                                live_line('event_msg', {'type': 'item_completed', 'item': {
                                    'type': 'CommandExecution', 'command': ['pwsh.exe', '-Command', 'npm test']}}, ago)])


def write_session(home, name, title, at, ended=False):
    """A synthetic Claude Code session in `home`: two tasks, one in progress; its turn ended (stopped) or not."""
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


def codex_done(home, name, ago=20):
    path = codex_working(home, name, ago + 1)
    with path.open('a', encoding='utf-8', newline='') as f:
        f.write(live_line('event_msg', {'type': 'task_complete'}, ago))
    return path


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.claude = temp_dir(self)
        self.codex = temp_dir(self)
        patcher = mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.claude), 'CODEX_HOME': str(self.codex)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_one_queue_for_both(self):
        write_session(self.claude, 'c', 'Claude stopped', time.time() - 60, ended=True)
        codex_working(self.codex, 'w1', 10)
        codex_working(self.codex, 'w2', 30)
        codex_done(self.codex, 'd1', 5)
        chosen = SessionReader([self.claude], [self.codex]).read(time.time())
        self.assertEqual([(s.kind, s.state) for s in chosen], [('claude', 'stopped'), ('codex', 'working'), ('codex', 'working')])
        self.assertEqual({s.project for s in chosen if s.kind == 'codex'}, {'w1', 'w2'})

    def test_missing_codex_home_shows_claude_only(self):
        write_session(self.claude, 'c', 'Claude working', time.time() - 30)
        chosen = SessionReader([self.claude], [self.codex / 'nope']).read(time.time())
        self.assertEqual([s.kind for s in chosen], ['claude'])


if __name__ == '__main__':
    unittest.main()
