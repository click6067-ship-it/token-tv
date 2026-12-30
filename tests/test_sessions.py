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


def failed(use_id, at=0):
    entry = result(use_id, at)
    entry['message']['content'][0]['is_error'] = True
    return entry


def prompt(text='next thing', at=0):
    return {'type': 'user', 'timestamp': stamp(at), 'message': {'role': 'user', 'content': text}}


def says(text, at=0, stop='tool_use', **extra):
    return dict({'type': 'assistant', 'timestamp': stamp(at),
                 'message': {'role': 'assistant', 'stop_reason': stop, 'content': [{'type': 'text', 'text': text}]}}, **extra)


def app_says(text, at=0, stop='stop_sequence', **extra):
    """What the app writes in Claude's name: an API error, or a turn that ended with no reply."""
    entry = says(text, at, stop, **extra)
    entry['message']['model'] = '<synthetic>'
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

    def ended(self, *pairs, then=()):
        """The history of a turn that ended with the app's list at `pairs`, and what came `then`."""
        return parse_transcript(write_log(self.d, 's.jsonl', [
            plan(items=items(*pairs)), assistant(at=6, stop='end_turn')[0], *then]))

    def test_a_turn_that_ends_on_its_last_step_finished_it(self):
        log = self.ended(('A', 'completed'), ('B', 'in_progress'))
        self.assertEqual(statuses(log), [('A', 'completed'), ('B', 'completed')])
        self.assertEqual(classify(log, T0 + 60).state, 'done')

    def test_a_turn_that_ends_with_steps_never_started_is_stopped(self):
        log = self.ended(('A', 'in_progress'), ('B', 'pending'))
        self.assertEqual(statuses(log), [('A', 'in_progress'), ('B', 'pending')])
        self.assertEqual(classify(log, T0 + 60).state, 'stopped')

    def test_a_turn_that_waits_for_the_user_is_stopped_on_its_last_step(self):
        log = parse_transcript(write_log(self.d, 's.jsonl', [
            plan(items=items(('A', 'completed'), ('B', 'in_progress'))),
            assistant('mcp__ccd_turn__wrap_up', at=5, recap='ok', blocked=True)[0], assistant(at=6, stop='end_turn')[0]]))
        self.assertEqual(classify(log, T0 + 60).state, 'stopped')

    def test_a_question_after_the_last_step_does_not_bring_the_list_back(self):
        log = self.ended(('A', 'completed'), ('B', 'in_progress'),
                         then=[prompt(at=300), assistant(at=310, stop='end_turn')[0]])
        self.assertEqual(log.tasks, ())

    def test_the_last_step_is_in_progress_again_when_the_turn_goes_on(self):
        log = self.ended(('A', 'completed'), ('B', 'in_progress'),
                         then=[prompt('<task-notification>', at=300), assistant('Bash', at=310, command='ls')[0]])
        self.assertEqual(statuses(log), [('A', 'completed'), ('B', 'in_progress')])
        self.assertEqual(classify(log, T0 + 320).state, 'working')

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

    def test_task_update_counts_only_once_it_succeeded(self):
        entries = create('Build', '1')
        entry, use_id = assistant('TaskUpdate', taskId='1', status='completed')
        entries += [entry, failed(use_id)]  # refused: the task is still to do
        self.assertEqual(statuses(parse_transcript(write_log(self.d, 'a.jsonl', entries))), [('Build', 'pending')])
        entry, use_id = assistant('TaskUpdate', taskId='1', status='in_progress')
        waiting = create('Build', '1') + [entry]  # no result yet: not applied yet
        self.assertEqual(statuses(parse_transcript(write_log(self.d, 'b.jsonl', waiting))), [('Build', 'pending')])
        self.assertEqual(statuses(parse_transcript(write_log(self.d, 'c.jsonl', waiting + [result(use_id)]))),
                         [('Build', 'in_progress')])

    def test_task_update_that_says_it_failed_changes_nothing(self):
        entry, use_id = assistant('TaskUpdate', taskId='1', status='completed')
        answer = result(use_id)
        answer['toolUseResult'] = {'success': False, 'taskId': '1'}
        entries = create('Build', '1') + [entry, answer]
        self.assertEqual(statuses(parse_transcript(write_log(self.d, 'a.jsonl', entries))), [('Build', 'pending')])

    def test_an_odd_tool_id_is_skipped(self):
        entry, _ = assistant('Bash', command='ls')
        entry['message']['content'][0]['id'] = ['not', 'an', 'id']
        log = parse_transcript(write_log(self.d, 'a.jsonl', [plan(items=items(('A', 'pending'))), entry]))
        self.assertEqual(len(log.tasks), 1)

    def test_task_update_renames_the_task(self):
        entry, use_id = assistant('TaskUpdate', taskId='1', subject='Build the site')
        entries = create('Build', '1') + [entry, result(use_id)]
        self.assertEqual(statuses(parse_transcript(write_log(self.d, 'a.jsonl', entries))), [('Build the site', 'pending')])

    def test_a_new_request_after_a_finished_list_drops_the_list(self):
        finished = [plan(items=items(('A', 'completed'), ('B', 'completed')), stop='end_turn')]
        log = parse_transcript(write_log(self.d, 'a.jsonl', finished + [prompt(at=5)]))
        self.assertEqual(log.tasks, ())  # a new request: that list is over, not the session's state now
        unfinished = [plan(items=items(('A', 'completed'), ('B', 'pending')), stop='end_turn'), prompt(at=5)]
        self.assertEqual(len(parse_transcript(write_log(self.d, 'b.jsonl', unfinished)).tasks), 2)
        entry, use_id = assistant('Bash', at=1, command='ls')
        answered = finished + [entry, result(use_id, at=2)]  # a tool's answer is not a new request
        self.assertEqual(len(parse_transcript(write_log(self.d, 'c.jsonl', answered)).tasks), 2)
        meta = dict(prompt(at=5), isMeta=True)  # what the app adds on its own is not a request either
        self.assertEqual(len(parse_transcript(write_log(self.d, 'd.jsonl', finished + [meta])).tasks), 2)
        for n, added in enumerate((prompt('<task-notification> a task ended'), prompt('<system-reminder> x'),
                                   prompt('[Request interrupted by user]'), prompt('<local-command-stdout>ok'),
                                   prompt('<command-name>/model</command-name>'), dict(prompt('Summary'), isCompactSummary=True))):
            log = parse_transcript(write_log(self.d, f'e{n}.jsonl', finished + [added]))
            self.assertEqual(len(log.tasks), 2, added)

    def test_a_request_with_an_image_or_an_app_note_is_a_new_request(self):
        finished = [plan(items=items(('A', 'completed'), ('B', 'completed')), stop='end_turn')]
        image = {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': ''}}
        note = '<system-reminder>\nToday is a sample day.\n</system-reminder>'
        for n, content in enumerate(([image], note + '\nWhat changed?',
                                     [{'type': 'text', 'text': note}, {'type': 'text', 'text': 'What changed?'}])):
            with self.subTest(n):
                asked = dict(prompt(at=5), message={'role': 'user', 'content': content})
                self.assertEqual(parse_transcript(write_log(self.d, f'a{n}.jsonl', finished + [asked])).tasks, ())
        alone = dict(prompt(at=5), message={'role': 'user', 'content': [{'type': 'text', 'text': note}]})
        self.assertEqual(len(parse_transcript(write_log(self.d, 'b.jsonl', finished + [alone])).tasks), 2)

    def test_an_update_that_changes_nothing_keeps_a_finished_list_hidden(self):
        entries = create('Build', '1') + update('1', 'completed') + [prompt(at=5)] + update('1', 'completed', at=6)
        self.assertEqual(parse_transcript(write_log(self.d, 'a.jsonl', entries)).tasks, ())

    def test_an_interrupt_stops_the_session_at_once(self):
        entry, _ = assistant('Bash', at=0, command='make')  # a command the user stopped: it never answers
        stopped = dict(prompt('[Request interrupted by user for tool use]', at=5))
        for pairs in ((('A', 'in_progress'), ('B', 'pending')), (('A', 'completed'), ('B', 'in_progress'))):
            with self.subTest(pairs):
                log = parse_transcript(write_log(self.d, 'a.jsonl', [plan(items=items(*pairs)), entry, stopped]))
                self.assertFalse(log.tool_running)
                self.assertEqual(classify(log, T0 + 60).state, 'stopped')  # not working, nor done

    def test_a_stopped_turn_stays_stopped_until_claude_or_the_user_goes_on(self):
        entry, use_id = assistant('Bash', at=0, command='make')
        stopped = [plan(items=items(('A', 'in_progress'), ('B', 'pending'))), entry,
                   prompt('[Request interrupted by user for tool use]', at=5)]
        note = '<system-reminder>\nToday is a sample day.\n</system-reminder>'
        for n, late in enumerate((result(use_id, at=8), prompt(note, at=8), dict(prompt('added', at=8), isMeta=True))):
            with self.subTest(n):
                log = parse_transcript(write_log(self.d, f'a{n}.jsonl', stopped + [late]))
                self.assertEqual(classify(log, T0 + 60).state, 'stopped')
        for n, more in enumerate((prompt(at=8), assistant('Bash', at=8, command='ls')[0])):  # the turn after it
            with self.subTest(n):
                log = parse_transcript(write_log(self.d, f'b{n}.jsonl', stopped + [more]))
                self.assertEqual(classify(log, T0 + 60).state, 'working')

    def test_an_app_note_after_the_last_step_opens_nothing(self):
        note = prompt('<system-reminder>\nToday is a sample day.\n</system-reminder>', at=20)
        log = self.ended(('A', 'completed'), ('B', 'in_progress'), then=[note])
        self.assertEqual(classify(log, T0 + 60).state, 'done')
        log = self.ended(('A', 'completed'), ('B', 'in_progress'), then=[note, prompt(at=30)])
        self.assertEqual(log.tasks, ())  # the next real request puts the finished list away

    def test_a_stop_or_a_question_wins_over_a_fully_checked_list(self):
        checked = plan(items=items(('A', 'completed'), ('B', 'completed')))
        asked = [assistant('mcp__ccd_turn__wrap_up', at=5, recap='ok', blocked=True)[0], assistant(at=6, stop='end_turn')[0]]
        for n, end in enumerate(([prompt('[Request interrupted by user]', at=5)], asked)):
            with self.subTest(n):
                log = parse_transcript(write_log(self.d, f'a{n}.jsonl', [checked] + end))
                self.assertEqual(classify(log, T0 + 60).state, 'stopped')
                log = parse_transcript(write_log(self.d, f'b{n}.jsonl', [checked] + end + [prompt(at=9)]))
                self.assertEqual(log.tasks, ())  # answered: that list is over

    def test_a_note_after_a_turn_that_ended_restarts_no_time(self):
        note = prompt('<system-reminder>\nToday is a sample day.\n</system-reminder>', at=1200)
        entry, use_id = assistant('Bash', at=0, command='make')
        stopped = [plan(items=items(('A', 'in_progress'), ('B', 'pending'))), entry, prompt('[Request interrupted by user]', at=5)]
        for n, late in enumerate((note, dict(prompt('added', at=1200), isMeta=True), result(use_id, at=1200))):
            with self.subTest(n):
                log = parse_transcript(write_log(self.d, f'a{n}.jsonl', stopped + [late]))
                self.assertEqual(log.last_activity, T0 + 5)
                self.assertIsNone(classify(log, T0 + 1210))  # off the clock since minute 15: it does not come back
        log = self.ended(('A', 'completed'), ('B', 'in_progress'), then=[note])
        self.assertIsNone(classify(log, T0 + 1210))  # nor does a finished one

    def test_a_question_stays_open_through_words_alone(self):
        log = parse_transcript(write_log(self.d, 'a.jsonl', [
            plan(items=items(('A', 'completed'), ('B', 'in_progress'))),
            assistant('mcp__ccd_turn__wrap_up', at=5, recap='ok', blocked=True)[0], assistant(at=6, stop='end_turn')[0],
            prompt('<task-notification> a task ended', at=8), assistant(at=9, stop='end_turn')[0]]))
        self.assertEqual(classify(log, T0 + 60).state, 'stopped')  # the user has not answered yet

    def test_a_question_is_over_once_claude_goes_on(self):
        log = parse_transcript(write_log(self.d, 'a.jsonl', [
            plan(items=items(('A', 'completed'), ('B', 'in_progress'))),
            assistant('mcp__ccd_turn__wrap_up', at=5, recap='ok', blocked=True)[0],
            assistant(at=6, stop='end_turn')[0], assistant(at=6, stop='end_turn')[0]]))  # (one answer, two entries)
        self.assertEqual(classify(log, T0 + 60).state, 'stopped')
        log = parse_transcript(write_log(self.d, 'b.jsonl', [
            plan(items=items(('A', 'completed'), ('B', 'in_progress'))),
            assistant('mcp__ccd_turn__wrap_up', at=5, recap='ok', blocked=True)[0], assistant(at=6, stop='end_turn')[0],
            prompt('<task-notification> a task ended', at=8), assistant('Bash', at=9, command='ls')[0],
            assistant(at=12, stop='end_turn')[0]]))
        self.assertEqual(classify(log, T0 + 60).state, 'done')

    def test_a_task_reopened_after_a_new_request_brings_the_list_back(self):
        entries = create('Build', '1') + create('Ship', '2') + update('1', 'completed') + update('2', 'completed')
        entries += [prompt(at=5)]
        self.assertEqual(parse_transcript(write_log(self.d, 'a.jsonl', entries)).tasks, ())  # finished: hidden
        entries += update('1', 'in_progress', at=6)  # the new request reopens one of its tasks
        self.assertEqual(statuses(parse_transcript(write_log(self.d, 'b.jsonl', entries))),
                         [('Build', 'in_progress'), ('Ship', 'completed')])

    def test_a_tool_still_running_is_known(self):
        entry, use_id = assistant('Bash', at=0, command='make')
        self.assertTrue(parse_transcript(write_log(self.d, 'a.jsonl', [entry])).tool_running)
        self.assertFalse(parse_transcript(write_log(self.d, 'b.jsonl', [entry, result(use_id, at=5)])).tool_running)
        asking = assistant('AskUserQuestion', at=0, questions=[])[0]  # waits for the user, not for work
        self.assertFalse(parse_transcript(write_log(self.d, 'c.jsonl', [asking])).tool_running)

    def test_no_tasks_and_no_title(self):
        log = parse_transcript(write_log(self.d, 's.jsonl', [assistant(stop='end_turn')[0]]))
        self.assertEqual((log.tasks, log.title), ((), None))

    def state(self, *entries, at=60):
        found = classify(parse_transcript(write_log(self.d, 'n.jsonl', entries)), T0 + at)
        return found and (found.state, found.said, found.tasks)

    def test_without_a_list_the_last_message_and_the_turn_say_it(self):
        command, use_id = assistant('Bash', at=2, command='make')
        going = [prompt(at=0), says('Looking at the build', at=1), command]
        self.assertEqual(self.state(*going), ('working', 'Looking at the build', ()))
        going.append(result(use_id, at=3))
        self.assertEqual(self.state(*going, says('Two tests fail', at=4)), ('working', 'Two tests fail', ()))
        self.assertEqual(self.state(*going, says('The build is fixed', at=4, stop='end_turn')),
                         ('done', 'The build is fixed', ()))
        self.assertEqual(self.state(*going, prompt('[Request interrupted by user]', at=4)),
                         ('stopped', 'Looking at the build', ()))
        self.assertEqual(self.state(*going, at=3 + 601), ('stopped', 'Looking at the build', ()))  # quiet for long
        self.assertIsNone(self.state(*going, at=3 + 901))
        self.assertIsNone(self.state(*going, says('Fixed', at=4, stop='end_turn'), at=4 + 601))

    def test_a_new_request_leaves_the_last_answer_behind(self):
        answered = [prompt(at=0), says('The build is fixed', at=4, stop='end_turn')]
        self.assertEqual(self.state(*answered, prompt(at=9)), ('working', None, ()))
        note = prompt('<system-reminder>\nToday is a sample day.\n</system-reminder>', at=9)
        self.assertEqual(self.state(*answered, note), ('done', 'The build is fixed', ()))

    def test_a_list_put_away_or_deleted_leaves_the_last_message(self):
        finished = plan(items=items(('A', 'completed'), ('B', 'completed')), stop='end_turn')
        self.assertEqual(self.state(finished, prompt(at=5), says('On it', at=6)), ('working', 'On it', ()))
        deleted = create('Build', '1') + update('1', 'deleted', at=1)
        self.assertEqual(self.state(prompt(), *deleted, says('No list then', at=2)), ('working', 'No list then', ()))

    def test_a_session_with_no_turn_yet_has_no_screen(self):
        self.assertIsNone(self.state(prompt('<command-name>/model</command-name>'), prompt('<local-command-stdout>ok')))
        self.assertIsNone(self.state(app_says('No response requested.')))

    def test_a_subagents_own_history_is_no_session(self):
        own = [dict(prompt('Look around'), isSidechain=True), says('Looking', at=1, isSidechain=True)]
        self.assertIsNone(self.state(*own))
        self.assertEqual(self.state(prompt(), says('Asking a helper', at=1), says('Looking', at=2, isSidechain=True)),
                         ('working', 'Asking a helper', ()))
        self.assertEqual(self.state(prompt(), says('Asking a helper', at=1),
                                    says('Found it', at=2, stop='end_turn', isSidechain=True)),
                         ('working', 'Asking a helper', ()))  # the helper's turn ended, not the session's

    def test_a_subagents_lines_say_only_that_an_open_turn_goes_on(self):
        answered = [prompt(), says('All done', at=1, stop='end_turn')]
        self.assertIsNone(self.state(*answered, says('Found it', at=700, isSidechain=True), at=701))  # not back again
        asked = [prompt(), says('Asking a helper', at=1)]
        limit = app_says("You've hit your limit", at=2, isSidechain=True, isApiErrorMessage=True)
        self.assertEqual(self.state(*asked, limit, at=5), ('working', 'Asking a helper', ()))
        self.assertEqual(self.state(*asked, says('Looking', at=800, isSidechain=True), at=805),
                         ('working', 'Asking a helper', ()))
        listed = plan(at=1, items=items(('Ours', 'in_progress'), ('Next', 'pending')))
        own = dict(plan(at=2, items=items(('Its own', 'completed'))), isSidechain=True)
        self.assertEqual([t.title for t in self.state(prompt(), listed, own, at=5)[2]], ['Ours', 'Next'])

    def test_a_question_or_a_plan_to_approve_stops_the_session_until_the_user_answers(self):
        for tool in ('AskUserQuestion', 'ExitPlanMode'):
            with self.subTest(tool):
                call, use_id = assistant(tool, at=2)
                asked = [prompt(), says('Two ways to do this', at=1), call]
                self.assertEqual(self.state(*asked, at=5), ('stopped', 'Two ways to do this', ()))  # at once
                self.assertIsNone(self.state(*asked, at=2 + 901))
                self.assertEqual(self.state(*asked, result(use_id, at=300), at=305), ('working', 'Two ways to do this', ()))
                self.assertEqual(self.state(*asked, prompt('Neither', at=300), at=305), ('working', None, ()))
                self.assertEqual(self.state(*asked, says('Never mind', at=9, stop='end_turn')), ('done', 'Never mind', ()))
                listed = plan(at=1, items=items(('A', 'completed'), ('B', 'completed')))
                self.assertEqual(self.state(prompt(), listed, call, at=5)[0], 'stopped')  # all done, but it asks

    def test_a_question_whose_answer_never_came_holds_nothing_back(self):
        def part(entry, response):  # a line of the response `response`: its text and its calls are lines of their own
            entry['message']['id'] = response
            return entry
        call = assistant('ExitPlanMode', at=2)[0]
        dropped = [prompt(), call, says('Never mind', at=9, stop='end_turn')]
        self.assertEqual(self.state(*dropped, says('Checking the report', at=605), at=610),
                         ('working', 'Checking the report', ()))
        asked = [prompt(), part(says('Two ways', at=1), 'msg_1'), part(assistant('AskUserQuestion', at=2)[0], 'msg_1'),
                 part(assistant('Bash', at=2, command='make')[0], 'msg_1')]
        self.assertEqual(self.state(*asked, at=5), ('stopped', 'Two ways', ()))  # a command beside it changes nothing
        self.assertEqual(self.state(*asked, part(says('Going on', at=4), 'msg_2'), at=5), ('working', 'Going on', ()))

    def test_a_program_that_runs_claude_gets_a_screen_only_with_a_list(self):
        for entrypoint in ('sdk-cli', 'sdk-ts', 'sdk-py'):  # `claude -p` and the Agent SDK
            with self.subTest(entrypoint):
                asked = dict(prompt(), entrypoint=entrypoint)
                self.assertIsNone(self.state(asked, says('Working', at=1, entrypoint=entrypoint)))
                listed = plan(at=1, items=items(('A', 'in_progress'), ('B', 'pending')))
                self.assertEqual(self.state(asked, listed)[0], 'working')
        for entrypoint in ('cli', 'claude-desktop', 'claude-vscode'):
            with self.subTest(entrypoint):
                self.assertEqual(self.state(dict(prompt(), entrypoint=entrypoint))[0], 'working')

    def test_an_api_error_ends_the_turn_and_says_why(self):
        limit = app_says("You've hit your limit", at=5, isApiErrorMessage=True, error='rate_limit')
        self.assertEqual(self.state(prompt(), says('Looking', at=1), limit), ('stopped', "You've hit your limit", ()))
        listed = plan(items=items(('A', 'in_progress'), ('B', 'pending')))
        self.assertEqual(self.state(prompt(), listed, limit)[0], 'stopped')  # at once, not ten minutes later
        self.assertEqual(self.state(prompt(), limit, says('Back to it', at=9)), ('working', 'Back to it', ()))

    def test_a_turn_the_app_closes_is_no_news(self):
        entry, use_id = assistant('Bash', at=1, command='make')
        closed = app_says('No response requested.', at=1200)  # the session opened again after it was closed mid-turn
        self.assertIsNone(self.state(prompt(), says('Looking'), entry, result(use_id, at=2), closed, at=1210))
        self.assertEqual(self.state(prompt(), says('Looking'), app_says('No response requested.', at=5)),
                         ('stopped', 'Looking', ()))
        answered = [prompt(), says('Fixed', at=1, stop='end_turn')]  # a note of the app's that needed no answer
        self.assertEqual(self.state(*answered, app_says('No response requested.', at=5, stop='end_turn')),
                         ('done', 'Fixed', ()))

    def test_a_message_is_kept_short_and_plain(self):
        text = '## Done\n\n**The build** is `green` again: see [the run](https://example.com/run/1).\n\n> - 12 tests\n'
        self.assertEqual(self.state(prompt(), says(text, at=1))[1],
                         'Done The build is green again: see the run. - 12 tests')
        self.assertEqual(self.state(prompt(), says('snake_case and __init__ and 2 * 3', at=1))[1],
                         'snake_case and __init__ and 2 * 3')
        self.assertEqual(len(self.state(prompt(), says('word ' * 500, at=1))[1]), sessions.SAID_KEPT)
        self.assertEqual(self.state(prompt(), says('Looking', at=1), says(' \n', at=2))[1], 'Looking')

    def test_the_name_is_the_users_then_the_apps_then_the_folders(self):
        def name(*entries):
            found = classify(parse_transcript(write_log(self.d, 't.jsonl', entries)), T0 + 60)
            return found.title, found.project
        at_home = dict(prompt(), cwd='/home/sample/web-shop')
        self.assertEqual(name(at_home, dict(says('Hi', at=1), cwd='/home/sample/web-shop/api')), ('web-shop', 'web-shop'))
        self.assertEqual(name(dict(prompt(), cwd='C:\\work\\web-shop\\')), ('web-shop', 'web-shop'))
        self.assertEqual(name(prompt()), ('proj', 'proj'))
        named = {'type': 'ai-title', 'aiTitle': 'Fix the login'}
        self.assertEqual(name(at_home, named), ('Fix the login', 'web-shop'))
        self.assertEqual(name(at_home, {'type': 'custom-title', 'customTitle': 'Mine'}, named), ('Mine', 'web-shop'))

    def test_a_file_that_breaks_the_reader_gives_none(self):
        path = write_log(self.d, 's.jsonl', [plan(items=items(('A', 'pending')))])
        with mock.patch.object(sessions._Plan, 'apply', side_effect=RecursionError('nested too deep')):
            self.assertIsNone(parse_transcript(path))

    def test_unreadable_file_gives_none(self):
        self.assertIsNone(parse_transcript(self.d / 'missing.jsonl'))


def log(tasks, ended, at, title='T', path='p/s.jsonl', running=False):
    return SessionLog(path=path, project='proj', title=title, tasks=tuple(Task(t, s) for t, s in tasks),
                      last_activity=at, turn_ended=ended, tool_running=running)


PENDING = [('a', 'completed'), ('b', 'pending')]
ALL_DONE = [('a', 'completed'), ('b', 'completed')]


def session(key, state, at):
    return Session(key=key, title=key, tasks=(Task('x', 'pending'),), state=state, last_activity=at)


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

    def test_a_long_tool_is_still_working(self):
        now = 10_000
        self.assertEqual(classify(log(PENDING, False, now - 650, running=True), now).state, 'working')  # a 10-min build
        self.assertEqual(classify(log(PENDING, False, now - 661, running=True), now).state, 'stopped')  # longer than
        # any command may run: waiting at a permission prompt, or the program was closed mid-tool
        self.assertEqual(classify(log(PENDING, False, now - 601), now).state, 'stopped')  # nothing running: stopped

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
        real = Path.expanduser

        def expand(path):  # ~nosuchuser on Linux and macOS: no such home
            if str(path).startswith('~nosuchuser'):
                raise RuntimeError('Could not determine home directory.')
            return real(path)
        with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': '~nosuchuser'}), mock.patch.object(Path, 'expanduser', expand):
            self.assertEqual(homes_from_config({'accounts': [{'provider': 'claude', 'source_home': '~/a'}]}),
                             [Path('~/a').expanduser()])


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
        with mock.patch('token_tv.sessions.read_on', wraps=sessions.read_on) as parse:
            self.assertEqual([s.key for s in reader.read(time.time())], [str(recent)])
            self.assertEqual(parse.call_count, 1)
            reader.read(time.time())
            self.assertEqual(parse.call_count, 1)  # unchanged file: not read again
            with recent.open('a', encoding='utf-8') as f:
                f.write('\n')
            reader.read(time.time())
            self.assertEqual(parse.call_count, 2)

    def test_reader_reads_only_what_was_added(self):
        path = self.working(self.projects, 's.jsonl')
        reader = SessionReader([self.home])
        self.assertEqual([t.status for t in reader.read(time.time())[0].tasks], ['in_progress', 'pending'])
        with mock.patch.object(sessions._Transcript, 'take', autospec=True, side_effect=sessions._Transcript.take) as take:
            with path.open('a', encoding='utf-8') as f:
                f.write(json.dumps(dict(plan(advance=True), timestamp=self.stamp_now())) + '\n' + '{"type": "assi')
            self.assertEqual([t.status for t in reader.read(time.time())[0].tasks], ['completed', 'in_progress'])
            self.assertEqual(take.call_count, 1)  # the new line only, not the whole file again
            with path.open('a', encoding='utf-8') as f:
                f.write('stant"}\n')  # the line being written ends: read now
            reader.read(time.time())
            self.assertEqual(take.call_count, 2)

    def test_reader_reads_a_rewritten_file_from_the_start(self):
        path = self.working(self.projects, 's.jsonl')
        reader = SessionReader([self.home])
        reader.read(time.time())
        entries = [dict(plan(items=items(('Z', 'in_progress'))), timestamp=self.stamp_now())]
        path.write_text(''.join(json.dumps(e) + '\n' for e in entries), encoding='utf-8')
        self.assertEqual([t.title for t in reader.read(time.time())[0].tasks], ['Z'])

    def quiet_session(self, tool, minutes):
        then = time.time() - minutes * 60
        entry, _ = assistant(tool, description='look around')
        entries = [plan(items=items(('Build', 'in_progress'))), entry]
        for e in entries:
            e['timestamp'] = datetime.fromtimestamp(then, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')
        path = write_log(self.projects, 's.jsonl', entries)
        os.utime(path, (then, then))
        return path

    def test_reader_keeps_a_session_whose_subagent_works(self):
        path = self.quiet_session('Task', 30)  # the main history says nothing while a subagent works
        agent = path.parent / path.stem / 'subagents' / 'agent-1.jsonl'
        agent.parent.mkdir(parents=True)
        agent.write_text('{}\n', encoding='utf-8')  # its own history moves
        self.assertEqual([s.state for s in SessionReader([self.home]).read(time.time())], ['working'])

    def test_a_fresh_reader_sees_a_subagent_at_work_in_an_old_session(self):
        path = self.quiet_session('Task', 90)  # the main history quiet for longer than the reader looks back
        agent = path.parent / path.stem / 'subagents' / 'agent-1.jsonl'
        agent.parent.mkdir(parents=True)
        agent.write_text('{}\n', encoding='utf-8')
        self.assertEqual([s.state for s in SessionReader([self.home]).read(time.time())], ['working'])

    def test_reader_lets_a_dead_tool_go(self):
        self.quiet_session('Bash', 30)  # no command runs half an hour: closed mid-tool
        self.assertEqual(SessionReader([self.home]).read(time.time()), [])

    def stamp_now(self):
        return datetime.fromtimestamp(time.time(), timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')

    def test_reader_with_missing_home_is_empty(self):
        self.assertEqual(SessionReader([self.home / 'nope']).read(time.time()), [])

    def test_reader_skips_a_file_it_cannot_stat(self):
        self.working(self.projects, 's.jsonl')
        with mock.patch.object(sessions, '_stat', side_effect=OSError('path too long')):
            self.assertEqual(SessionReader([self.home]).read(time.time()), [])


if __name__ == '__main__':
    unittest.main()
