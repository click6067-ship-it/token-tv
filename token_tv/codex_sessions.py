"""Codex sessions at work, for the session screens: read from each session's own history, a little at a time.

Codex writes every session to <codex home>/sessions/YYYY/MM/DD/rollout-*.jsonl, one JSON object a line, and grows it
as it works (some reach tens of megabytes). TokenTV only reads those files and the titles in session_index.jsonl, to
draw a picture for the clock; it reads nothing else in the Codex home (never auth.json or config.toml). When Codex keeps
a checklist in its messages (Markdown "- [x]" lines), that is the session's task list; otherwise its screen shows what
Codex last said and how many files it changed, never its commands.
"""
import json
import os
import re
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from token_tv.sessions import DONE_KEEP, IDLE_STOP, STOPPED_KEEP, Session, Task

ACTIONS_KEPT = 4
TEXT_KEPT = 200  # characters of a command or a message kept: the screen shows one cut line of it


def codex_homes(config):
    """The Codex home ($CODEX_HOME, else ~/.codex) and the home of every Codex account in the config."""
    homes = [Path(os.environ.get('CODEX_HOME') or '~/.codex').expanduser()]
    for account in config.get('accounts') or []:
        if isinstance(account, dict) and account.get('provider') == 'codex' and account.get('source_home'):
            home = Path(str(account['source_home'])).expanduser()
            if home not in homes:
                homes.append(home)
    return homes


def codex_titles(home):
    """Each Codex thread's name by its id, from <home>/session_index.jsonl (the last line of an id wins); {} if none."""
    titles = {}
    try:
        lines = (Path(home) / 'session_index.jsonl').read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return titles
    for text in lines:
        try:
            entry = json.loads(text)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get('id') and entry.get('thread_name'):
            titles[str(entry['id'])] = str(entry['thread_name'])
    return titles


@dataclass
class CodexLog:
    """What one Codex history says so far, and how much of the file has been read (`offset`, in bytes)."""
    path: str = ''
    offset: int = 0
    session_id: str = ''
    project: str = ''
    meta_seen: bool = False
    skip: bool = False  # a subagent of Codex's own, or a Codex session Claude Code started
    turned: bool = False
    turn_open: bool = False
    turn_error: str | None = None
    asking: set = field(default_factory=set)  # call ids of questions to the user with no answer yet
    interrupted: bool = False  # the last turn was stopped by the user (Esc), not finished
    lines: int = 0
    last_activity: float | None = None
    actions: deque = field(default_factory=lambda: deque(maxlen=ACTIONS_KEPT))
    turn_commands: int = 0
    turn_files: int = 0
    tasks: tuple = ()  # the checklist of Codex's latest message in this turn that had one
    turn_paths: set = field(default_factory=set)  # the files changed in this turn, each counted once


_CHECK = re.compile(r'^\s*[-*]\s+\[([ xX~!-])\]\s+(.+?)\s*$')
_CHECK_STATUS = {'x': 'completed', 'X': 'completed', '~': 'in_progress'}


def checklist(text):
    """The tasks of a Markdown checklist in a Codex message ('- [x] done', '- [~] in progress', '- [ ] left',
    '- [!] blocked'), with the first one left in progress when none is marked; () when the message has none."""
    tasks = [[m.group(2), _CHECK_STATUS.get(m.group(1), 'pending')]
             for m in (_CHECK.match(line) for line in str(text).splitlines()) if m]
    if tasks and not any(status == 'in_progress' for _, status in tasks):
        upcoming = next((t for t in tasks if t[1] == 'pending'), None)
        if upcoming:
            upcoming[1] = 'in_progress'
    return tuple(Task(title, status) for title, status in tasks)


def _when(text):
    try:
        return datetime.fromisoformat(str(text).replace('Z', '+00:00')).timestamp()
    except (TypeError, ValueError):
        return None


def _flat(text):
    return ' '.join(str(text).split())[:TEXT_KEPT]


def _raw_message(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(str(part.get('text', '')) for part in content if isinstance(part, dict))
    return ''


def _message(content):
    """A message's prose in one line, its checklist lines left out (they go to the screen's task list)."""
    return _flat(' '.join(line for line in _raw_message(content).splitlines() if not _CHECK.match(line)))


def _file_name(path):
    return re.split(r'[\\/]', str(path).rstrip('\\/'))[-1]


# What a command does, read from the command itself: Codex on Windows writes and reads files through PowerShell, and
# the raw line ("[IO.File]::WriteAllText((Join-Path ...") says nothing at a glance on a 3 cm screen.
_PATH = r"""['"]?([^\s'";|)]+)"""
_WRITE_ALL = r"WriteAllText\(\s*\(?\s*(?:Join-Path\s*\(\s*Get-Location\s*\)\s*)?['\"]([^'\"]+)['\"]"
_WRITE_CMDLET = r"(?:Set-Content|Add-Content|Out-File)\s+([^;|\n]*)"
_PATH_OPTIONS = {'-path', '-literalpath', '-filepath'}
_WRITE_VALUED = {'-encoding', '-value', '-width', '-stream', '-delimiter', '-inputobject'}
_READS = r"(?:Get-Content|\bcat|\btype|\bhead|\btail)\s+([^;|\n]*)"
_VALUED = {'-encoding', '-totalcount', '-tail', '-head', '-first', '-last', '-delimiter', '-readcount', '-n'}
_SEARCH = r"""(?:\brg|\bgrep|Select-String|findstr)\s+(?:-\S+\s+)*('[^']*'|"[^"]*"|\S+)"""
_LIST = r"(?:Get-ChildItem|\bls|\bdir)\b\s*([^\s;|]*)"


def _names(paths):
    names = [_file_name(p) for p in dict.fromkeys(paths)]
    return names[0] + (f' +{len(names) - 1}' if len(names) > 1 else '')


def _operand(rest):
    """The file a reading command names in `rest`: the first word that is no option, no option's value, no number."""
    words, skip = rest.split(), False
    for word in words:
        if skip:
            skip = False
            continue
        if word.startswith('-'):
            skip = word.lower() in _VALUED
            continue
        word = word.strip('\'"')
        if word and not word.isdigit():
            return word
    return None


def _write_target(rest):
    """The file a Set-Content / Add-Content / Out-File writes: its -Path, else the first word that is no option, no
    option's value and no variable."""
    words = rest.split()
    for n, word in enumerate(words):
        if word.lower() in _PATH_OPTIONS and n + 1 < len(words):
            return words[n + 1].strip('\'"')
    skip = False
    for word in words:
        if skip:
            skip = False
            continue
        if word.startswith('-'):
            skip = word.lower() in _WRITE_VALUED
            continue
        if not word.startswith('$'):
            return word.strip('\'"') or None
    return None


def written_paths(text):
    """The files a command line writes."""
    text = str(text or '')
    found = re.findall(_WRITE_ALL, text) + [_write_target(rest) for rest in re.findall(_WRITE_CMDLET, text)]
    return [path for path in found if path]


def describe_command(text):
    """(kind, short text, files it writes) for a command line: 'wrote a.php', 'read a.php +1', "search 'x'",
    'list app', else its first statement."""
    text = str(text or '')
    written = written_paths(text)
    if written:
        return 'file', 'wrote ' + _names(written), len(dict.fromkeys(written))
    read = [path for rest in re.findall(_READS, text) for path in [_operand(rest)] if path]
    if read:
        return 'command', 'read ' + _names(read), 0
    found = re.search(_SEARCH, text)
    if found:
        return 'command', 'search ' + found.group(1), 0
    listed = re.search(_LIST, text)
    if listed:
        return 'command', 'list ' + (listed.group(1) or '.'), 0
    first = next((part for part in re.split(r';|&&|\n', text) if part.strip()), text)
    return 'command', _flat(first)[:80], 0


def _changed(log, paths):
    """Note `paths` as changed in this turn, each file once however often it is written."""
    log.turn_paths.update(str(path).replace('\\', '/').lower() for path in paths)
    log.turn_files = len(log.turn_paths)


def _receipt(output):
    """Whether a question's output only says it was sent (request_user_input_async: {"accepted": true}), not the
    answer, which comes later as the user's own message."""
    try:
        data = json.loads(output) if isinstance(output, str) else output
    except ValueError:
        return False
    return isinstance(data, dict) and set(data) == {'accepted'}


def _take(log, entry):
    """Fold one history line into `log`."""
    log.lines += 1
    kind, payload = entry.get('type'), entry.get('payload')
    payload = payload if isinstance(payload, dict) else {}
    if kind == 'session_meta':
        if not log.meta_seen:  # a subagent's file holds its parent's session_meta second: the first is its own
            log.meta_seen = True
            log.session_id = str(payload.get('id', ''))
            log.project = _file_name(payload.get('cwd') or '') or 'Codex'
            log.skip = 'subagent' in json.dumps(payload.get('source')) or payload.get('originator') == 'Claude Code'
        return
    if kind not in ('event_msg', 'response_item'):
        return
    when = _when(entry.get('timestamp'))
    if when is not None:
        log.last_activity = when if log.last_activity is None else max(log.last_activity, when)
    if kind == 'response_item':
        item_type, call = payload.get('type'), payload.get('call_id')
        call = call if isinstance(call, str) and call else None
        if item_type == 'function_call' and str(payload.get('name', '')).startswith('request_user_input'):
            log.asking.add(call or f'line {log.lines}')
        elif item_type in ('function_call_output', 'custom_tool_call_output'):
            if call and not _receipt(payload.get('output')):  # the answer itself (the async tool's is a receipt)
                log.asking.discard(call)
        elif item_type == 'message' and payload.get('role') == 'user':
            log.asking.clear()  # the user wrote: whatever was asked has its answer
        return
    event = payload.get('type')
    if event == 'task_started':  # a new turn: its own counts and its own checklist
        log.turned, log.turn_open, log.turn_error, log.interrupted = True, True, None, False
        log.asking.clear()  # a new turn: the user has spoken
        log.turn_commands = log.turn_files = 0
        log.turn_paths, log.tasks = set(), ()
    elif event in ('task_complete', 'turn_aborted'):
        log.turn_open = False
        error = payload.get('error')
        if event == 'task_complete' and error:
            log.turn_error = _flat(error.get('message') if isinstance(error, dict) else error) or 'error'
        log.interrupted = event == 'turn_aborted' and payload.get('reason') == 'interrupted'
    elif event == 'item_completed':
        item = payload.get('item') if isinstance(payload.get('item'), dict) else {}
        what = item.get('type')
        # Commands, file changes and tools are counted, not kept: the screen shows what Codex says, never commands.
        if what == 'CommandExecution':
            command = item.get('command')
            log.turn_commands += 1
            _changed(log, written_paths(command[-1] if isinstance(command, list) and command else command))
        elif what == 'FileChange':
            changes = item.get('changes')
            _changed(log, list(changes) if isinstance(changes, dict) else [])
        elif what == 'AgentMessage':
            tasks = checklist(_raw_message(item.get('content')))
            if tasks:
                log.tasks = tasks
            text = _message(item.get('content'))
            if text:
                log.actions.append(('message', text))
        elif what == 'UserMessage':
            log.asking.clear()  # the user wrote: whatever was asked has its answer


def read_codex(log, path):
    """`log` with the lines Codex added to `path` since the last read. Only whole lines count: one being written now
    is read next time. A file that shrank (rewritten) is read again from the start."""
    path = Path(path)
    if log.path != str(path):
        log = CodexLog(path=str(path))
    try:
        with path.open('rb') as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() < log.offset:
                log = CodexLog(path=str(path))
            handle.seek(log.offset)
            data = handle.read()
    except OSError:
        return log
    end = data.rfind(b'\n')
    if end < 0:
        return log
    for raw in data[:end].split(b'\n'):
        try:
            entry = json.loads(raw.decode('utf-8', errors='replace'))
        except ValueError:
            continue
        if isinstance(entry, dict):
            _take(log, entry)
    log.offset += end + 1
    return log


def classify_codex(log, title, now):
    """The Codex session worth a screen that `log` is at `now`, or None (a subagent, no turn yet, or quiet too long).
    Stopped: a turn that closed with a question unanswered, on an error or stopped by the user, or an open turn quiet
    too long. Working: an
    open turn with news, a question pending or not (Codex goes on while it asks). Done: a turn that closed cleanly."""
    if log.skip or not log.meta_seen or not log.turned or log.last_activity is None:
        return None
    quiet = now - log.last_activity
    waiting = bool(log.asking)
    if log.turn_open:
        state = 'working' if quiet <= IDLE_STOP else 'stopped' if quiet <= STOPPED_KEEP else None
    elif waiting or log.turn_error or log.interrupted:
        state = 'stopped' if quiet <= STOPPED_KEEP else None
    else:
        state = 'done' if quiet <= DONE_KEEP else None
    if state is None:
        return None
    return Session(key=log.path, title=title or log.project, tasks=tuple(log.tasks), state=state, last_activity=log.last_activity,
                   kind='codex', project=log.project, actions=tuple(log.actions), turn_commands=log.turn_commands,
                   turn_files=log.turn_files, waiting=waiting, error=None if log.turn_open else log.turn_error)
