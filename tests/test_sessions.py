"""Reading Claude Code session histories into task lists (synthetic histories only)."""
import itertools
import json
import os
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from helpers import temp_dir
from token_tv import sessions
from token_tv.sessions import (Session, SessionLog, SessionReader, Task, classify, elapsed_label, homes_from_config,
                               parse_transcript, select)

T0 = datetime(2026, 12, 13, 10, tzinfo=timezone.utc).timestamp()
_ids = itertools.count(1)


def stamp(seconds):
    return datetime.fromtimestamp(T0 + seconds, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')


def assistant(name=None, at=0, stop='tool_use', **tool_input):
    content = [{'type': 'text', 'text': 'ok'}]
    use_id = None
    if name:
        use_id = f'toolu_{next(_ids)}'
        content = [{'type': 'tool_use', 'id': use_id, 'name': name, 'input': tool_input}]
    entry = {'type': 'assistant', 'timestamp': stamp(at), 'message': {'role': 'assistant', 'stop_reason': stop, 'content': content}}
    return entry, use_id


def plan(at=0, stop='tool_use', **tool_input):
    return assistant('mcp__ccd_turn__update_plan', at, stop, **tool_input)[0]


def result(use_id, at=0, task=None):
    entry = {'type': 'user', 'timestamp': stamp(at),
             'message': {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': use_id, 'content': 'done'}]}}
    if task:
        entry['toolUseResult'] = {'task': task}
    return entry


def create(subject, task_id, at=0):
    entry, use_id = assistant('TaskCreate', at, subject=subject, description='', activeForm=subject)
    return [entry, result(use_id, at, {'id': task_id, 'subject': subject})]


def update(task_id, status, at=0):
    entry, use_id = assistant('TaskUpdate', at, taskId=task_id, status=status)
    return [entry, result(use_id, at)]


def items(*pairs):
    return [{'content': title, 'status': status} for title, status in pairs]


def write_log(folder, name, entries, tail=''):
    path = folder / 'proj' / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(e) + '\n' for e in entries) + tail, encoding='utf-8')
    return path


def statuses(log):
    return [(t.title, t.status) for t in log.tasks]


class ParseTranscriptTests(unittest.TestCase):
    def setUp(self):
        self.d = temp_dir(self)

    def test_update_plan_items_then_advance_and_done(self):
        log = parse_transcript(write_log(self.d, 's.jsonl', [
            plan(items=items(('Ler', 'in_progress'), ('Testar', 'pending'), ('PR', 'pending'))),
            plan(advance=True),
            plan(done=[2], start=3)]))
        self.assertEqual(statuses(log), [('Ler', 'completed'), ('Testar', 'completed'), ('PR', 'in_progress')])

    def test_advance_starts_the_next_pending_after_the_current_one(self):
        log = parse_transcript(write_log(self.d, 's.jsonl', [
            plan(items=items(('A', 'completed'), ('B', 'pending'), ('C', 'in_progress'), ('D', 'pending'))),
            plan(advance=True)]))
        self.assertEqual(statuses(log), [('A', 'completed'), ('B', 'pending'), ('C', 'completed'), ('D', 'in_progress')])
        log = parse_transcript(write_log(self.d, 't.jsonl', [
            plan(items=items(('A', 'pending'), ('B', 'in_progress'))), plan(advance=True)]))
        self.assertEqual(statuses(log), [('A', 'in_progress'), ('B', 'completed')])

    def test_task_create_and_update_with_deleted(self):
        entries = create('A', '1') + create('B', '2') + create('C', '3')
        entries += update('1', 'completed') + update('2', 'deleted') + update('9', 'completed')
        log = parse_transcript(write_log(self.d, 's.jsonl', entries))
        self.assertEqual(statuses(log), [('A', 'completed'), ('C', 'pending')])

    def test_title_project_activity_and_turn_end(self):
        entries = [{'type': 'custom-title', 'customTitle': 'Old'}, plan(at=-60, items=items(('X', 'pending'))),
                   {'type': 'custom-title', 'customTitle': 'Novo'}, assistant(at=0, stop='end_turn')[0]]
        log = parse_transcript(write_log(self.d, 's.jsonl', entries))
        self.assertEqual((log.title, log.project, log.turn_ended), ('Novo', 'proj', True))
        self.assertEqual(log.last_activity, T0)

    def test_turn_open_when_last_entry_is_tool_use_or_user(self):
        entry, use_id = assistant('Bash', at=0, command='ls')
        open_tool = parse_transcript(write_log(self.d, 'a.jsonl', [entry]))
        open_user = parse_transcript(write_log(self.d, 'b.jsonl', [entry, result(use_id, at=5)]))
        self.assertFalse(open_tool.turn_ended)
        self.assertFalse(open_user.turn_ended)
        self.assertEqual(open_user.last_activity, T0 + 5)

    def test_last_family_touched_wins(self):
        entries = create('A', '1') + [plan(items=items(('P', 'pending'), ('Q', 'pending')))]
        self.assertEqual(statuses(parse_transcript(write_log(self.d, 'a.jsonl', entries))), [('P', 'pending'), ('Q', 'pending')])
        entries = [plan(items=items(('P', 'pending')))] + create('A', '1')
        self.assertEqual(statuses(parse_transcript(write_log(self.d, 'b.jsonl', entries))), [('A', 'pending')])

    def test_partial_last_line_is_ignored(self):
        log = parse_transcript(write_log(self.d, 's.jsonl', [plan(items=items(('A', 'pending'), ('B', 'pending')))],
                                         tail='{"type": "assistant", "mess'))
        self.assertEqual(len(log.tasks), 2)

    def test_bad_commands_are_ignored(self):
        entries = [plan(items=items(('A', 'pending'), ('B', 'pending'))), plan(advance=True), plan(done=[7], start=0)]
        entries += update('42', 'completed')
        log = parse_transcript(write_log(self.d, 's.jsonl', entries))
        self.assertEqual([t.status for t in log.tasks], ['pending', 'pending'])

    def test_no_tasks_and_no_title(self):
        log = parse_transcript(write_log(self.d, 's.jsonl', [assistant(stop='end_turn')[0]]))
        self.assertEqual((log.tasks, log.title), ((), None))

    def test_a_file_that_breaks_the_reader_gives_none(self):
        path = write_log(self.d, 's.jsonl', [plan(items=items(('A', 'pending')))])
        with mock.patch.object(sessions._Plan, 'apply', side_effect=RecursionError('nested too deep')):
            self.assertIsNone(parse_transcript(path))

    def test_unreadable_file_gives_none(self):
        self.assertIsNone(parse_transcript(self.d / 'missing.jsonl'))


def log(tasks, ended, at, title='T', path='p/s.jsonl'):
    return SessionLog(path=path, project='proj', title=title, tasks=tuple(Task(t, s) for t, s in tasks),
                      last_activity=at, turn_ended=ended)


PENDING = [('a', 'completed'), ('b', 'pending')]
ALL_DONE = [('a', 'completed'), ('b', 'completed')]


def session(key, state, at):
    return Session(key=key, title=key, tasks=(Task('x', 'pending'),), state=state, last_activity=at)


class SessionFieldsTests(unittest.TestCase):
    def test_a_claude_session_keeps_its_shape(self):
        s = Session(key='k', title='t', tasks=(), state='working', last_activity=1.0)
        self.assertEqual((s.kind, s.project, s.actions, s.turn_commands, s.turn_files, s.waiting, s.error),
                         ('claude', '', (), 0, 0, False, None))


class ClassifyTests(unittest.TestCase):
    def test_states(self):
        now = 10_000
        self.assertEqual(classify(log(PENDING, False, now - 60), now).state, 'working')
        self.assertEqual(classify(log(PENDING, True, now - 60), now).state, 'stopped')
        self.assertEqual(classify(log(PENDING, False, now - 601), now).state, 'stopped')
        self.assertEqual(classify(log(PENDING, True, now - 899), now).state, 'stopped')
        self.assertIsNone(classify(log(PENDING, True, now - 901), now))  # quiet 15 minutes: off the clock
        self.assertEqual(classify(log(ALL_DONE, True, now - 599), now).state, 'done')
        self.assertIsNone(classify(log(ALL_DONE, True, now - 601), now))
        self.assertIsNone(classify(log((), True, now - 60), now))
        self.assertIsNone(classify(log(PENDING, False, None), now))

    def test_title_falls_back_to_project(self):
        self.assertEqual(classify(log(PENDING, False, 9_990, title=None), 10_000).title, 'proj')
        self.assertEqual(classify(log(PENDING, False, 9_990, title='Mine'), 10_000).title, 'Mine')

    def test_select_orders_and_limits(self):
        chosen = select([session('s100', 'stopped', 100), session('w800', 'working', 800), session('d950', 'done', 950),
                         session('s50', 'stopped', 50), session('w900', 'working', 900)])
        self.assertEqual([s.key for s in chosen], ['s50', 's100', 'w900'])
        chosen = select([session('d1', 'done', 1), session('w2', 'working', 2), session('d3', 'done', 3)], limit=5)
        self.assertEqual([s.key for s in chosen], ['w2', 'd3', 'd1'])

    def test_working_sessions_keep_their_place_when_the_latest_one_changes(self):
        a, b = session('alpha', 'working', 900), session('beta', 'working', 800)
        later_b = session('beta', 'working', 950)
        self.assertEqual([s.key for s in select([a, b])], [s.key for s in select([a, later_b])])
        crowd = [session(k, 'working', at) for k, at in (('a', 1), ('b', 2), ('c', 3), ('d', 4))]
        self.assertEqual([s.key for s in select(crowd)], ['b', 'c', 'd'])  # the 3 latest, shown in a fixed order

    def test_elapsed_label_steps(self):
        self.assertEqual([elapsed_label(s) for s in (0, 599, 600, 1199, 3000, 3599, 3600, 7199, 7200, 99999)],
                         ['<10m', '<10m', '10m', '10m', '50m', '50m', '1h', '1h', '2h', '2h'])

    def test_homes_from_config(self):
        default = Path('~/.claude').expanduser()
        config = {'accounts': [{'provider': 'claude', 'source_home': '~/a'}, {'provider': 'claude', 'source_home': '~/a'},
                               {'provider': 'codex', 'source_home': '~/.codex'}]}
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('CLAUDE_CONFIG_DIR', None)
            # an isolated TokenTV login reads usage only: everyday sessions stay in the default home, read too
            self.assertEqual(homes_from_config(config), [default, Path('~/a').expanduser()])
            self.assertEqual(homes_from_config({'accounts': [{'provider': 'codex'}]}), [default])
            self.assertEqual(homes_from_config({}), [default])
        with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': '~/elsewhere'}):
            self.assertEqual(homes_from_config({}), [Path('~/elsewhere').expanduser()])


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.home = temp_dir(self)
        self.projects = self.home / 'projects'

    def working(self, folder, name):
        now = time.time()
        entries = [plan(items=items(('A', 'in_progress'), ('B', 'pending')))]
        entries[0]['timestamp'] = datetime.fromtimestamp(now - 30, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')
        return write_log(folder, name, entries)

    def test_reader_skips_subagents_and_old_files_and_caches(self):
        recent = self.working(self.projects, 's.jsonl')
        self.working(self.projects / 'proj' / 's', 'subagents.jsonl')  # <project>/<session>/... is not a session
        old = self.working(self.projects, 'old.jsonl')
        os.utime(old, (time.time() - 3 * 3600, time.time() - 3 * 3600))
        reader = SessionReader([self.home])
        with mock.patch('token_tv.sessions.parse_transcript', wraps=sessions.parse_transcript) as parse:
            self.assertEqual([s.key for s in reader.read(time.time())], [str(recent)])
            self.assertEqual(parse.call_count, 1)
            reader.read(time.time())
            self.assertEqual(parse.call_count, 1)  # unchanged file: not read again
            with recent.open('a', encoding='utf-8') as f:
                f.write('\n')
            reader.read(time.time())
            self.assertEqual(parse.call_count, 2)

    def test_reader_with_missing_home_is_empty(self):
        self.assertEqual(SessionReader([self.home / 'nope']).read(time.time()), [])

    def test_reader_skips_a_file_it_cannot_stat(self):
        self.working(self.projects, 's.jsonl')
        real = Path.stat

        def stat(path, *args, **kwargs):  # only the history files: glob may stat folders on its own (Python 3.12)
            if path.suffix == '.jsonl':
                raise OSError('path too long')
            return real(path, *args, **kwargs)
        with mock.patch.object(Path, 'stat', stat):
            self.assertEqual(SessionReader([self.home]).read(time.time()), [])


if __name__ == '__main__':
    unittest.main()
