"""Reading Claude Code session histories into task lists (synthetic histories only)."""
import itertools
import json
import unittest
from datetime import datetime, timezone

from helpers import temp_dir
from token_tv.sessions import parse_transcript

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

    def test_unreadable_file_gives_none(self):
        self.assertIsNone(parse_transcript(self.d / 'missing.jsonl'))


if __name__ == '__main__':
    unittest.main()
