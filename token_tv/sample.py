"""Synthetic accounts for the demo, the sample renders and tests. No real account data."""
import dataclasses

H, D = 3600, 86400
# key, alias, provider, [(window, used %, seconds until reset)]
SAMPLE = [
    ('claude_a', 'CLAUDE A', 'claude', [('WEEK', 86, 3 * D), ('5H', 41, 2 * H)]),
    ('claude_b', 'CLAUDE B', 'claude', [('5H', 52, 3 * H + 41 * 60), ('WEEK', 30, 5 * D)]),
    ('claude_c', 'CLAUDE C', 'claude', [('5H', 97, 38 * 60), ('WEEK', 64, 4 * D)]),
    ('codex_a', 'CODEX A', 'codex', [('5H', 34, 2 * H + 12 * 60)]),
    ('codex_b', 'CODEX B', 'codex', [('WEEK', 91, D + 4 * H)]),
    ('grok_a', 'GROK A', 'grok', [('BUDGET', 61, 6 * D + 2 * H)]),
    ('grok_b', 'GROK B', 'grok', [('BUDGET', 18, 12 * D + 3 * H)]),
]
# The sample accounts' use today, as a share of an even day (the Survival face's bar; a live one counts it, state.py).
TODAY = {'claude_a': 1.3, 'claude_b': .45, 'claude_c': .8, 'codex_a': .6, 'codex_b': .2, 'grok_a': .35, 'grok_b': .1}


def snapshot(now=None, sample=SAMPLE):
    accounts = {}
    for key, alias, provider, windows in sample:
        row = {'key': key, 'alias': alias, 'provider': provider, 'status': 'ok', 'identity_verified': True,
               'windows': [{'label': label, 'used_percent': used, 'resets_in': reset} for label, used, reset in windows]}
        if now is not None:
            row['fetched_at'] = row['last_success_at'] = now
            for window in row['windows']:
                window['resets_at'] = None if window['resets_in'] is None else now + window['resets_in']
        if sample is SAMPLE and key in TODAY:
            row['today'] = TODAY[key]
        accounts[key] = row
    return {'schema': 1, 'updated_at': now or 0, 'accounts': accounts}


# Synthetic Claude Code sessions for the session screens' demo and previews: one at work, one stopped 12 minutes ago,
# and one that keeps no task list (MESSAGE_SAMPLE): what Claude last said.
SESSION_SAMPLE = [
    ('sample-working', 'Migrate payments API', 'working', 60,
     [('Read the current code', 'completed'), ('Write tests for the flow', 'completed'),
      ('Swap the HTTP client', 'completed'), ('Fix the webhooks', 'in_progress'), ('Run the full suite', 'pending'),
      ('Open the PR', 'pending')]),
    ('sample-stopped', 'Nightly data import', 'stopped', 12 * 60,
     [('Download the export', 'completed'), ('Check the row counts', 'in_progress'), ('Load into staging', 'pending'),
      ('Email the summary', 'pending')]),
]


MESSAGE_SAMPLE = ('sample-message', 'Fix the login test', 'web-shop', 'working', 60,
                  'The test fails only when the clock passes midnight. Freezing the time in it now.')


def sample_sessions(now):
    from token_tv.sessions import Session, Task
    key, title, project, state, ago, said = MESSAGE_SAMPLE
    return [Session(key=key, title=title, tasks=tuple(Task(t, s) for t, s in tasks), state=state,
                    last_activity=now - ago)
            for key, title, state, ago, tasks in SESSION_SAMPLE] + [
        Session(key=key, title=title, tasks=(), state=state, last_activity=now - ago, project=project, said=said)]


# Synthetic Codex sessions: one at work, one stopped on a question it asked (no real session data).
CODEX_SAMPLE = [
    ('rollout-sample-working.jsonl', 'Speed up the CSV importer', 'importer', 'working', 60, False,
     (('command', 'pytest tests/test_import.py'), ('file', 'importer.py +2'), ('tool', 'github.search_code'),
      ('command', 'python -m importer --profile')), 7, 3),
    ('rollout-sample-asking.jsonl', 'Upgrade the payment SDK', 'payments', 'stopped', 15 * 60, True,
     (('command', 'npm outdated'), ('file', 'package.json'),
      ('message', 'Version 5 drops the legacy webhook API. Upgrade anyway?')), 4, 1),
]


CODEX_CHECKLIST = (('Profile the import', 'completed'), ('Batch the inserts', 'completed'),
                   ('Stream the CSV rows', 'in_progress'), ('Compare the timings', 'pending'), ('Update the docs', 'pending'))


def sample_codex_sessions(now):
    from token_tv.sessions import Session, Task
    sessions = [Session(key=key, title=title, tasks=(), state=state, last_activity=now - ago, kind='codex',
                        project=project, actions=actions, turn_commands=commands, turn_files=files, waiting=waiting)
                for key, title, project, state, ago, waiting, actions, commands, files in CODEX_SAMPLE]
    # the one at work keeps a checklist in its messages, as Codex does when asked to
    sessions[0] = dataclasses.replace(sessions[0], tasks=tuple(Task(t, st) for t, st in CODEX_CHECKLIST))
    return sessions
