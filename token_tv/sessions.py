"""Claude Code sessions that are working, for the session screens: read from each session's own history file.

Claude Code writes every session to <home>/projects/<project>/<session>.jsonl, one JSON object a line. TokenTV only
reads those files, to draw a picture for the clock; it never writes them and reads nothing else in the home folder.
The task list comes from the two tools that keep one: the desktop app's `update_plan` and the terminal's
`TaskCreate` / `TaskUpdate`. On newer models the terminal keeps no list by default: a session without one goes by its
turn (open, stopped or over) and what Claude last said.
"""
import dataclasses
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

STATUSES = ('pending', 'in_progress', 'completed')


@dataclass(frozen=True)
class Task:
    title: str
    status: str  # one of STATUSES


@dataclass(frozen=True)
class SessionLog:
    path: str
    project: str
    title: str | None
    tasks: tuple[Task, ...]
    last_activity: float | None  # epoch seconds of the last assistant or user entry
    turn_ended: bool
    tool_running: bool = False  # a tool call (a build, a subagent) has not answered yet
    unfinished: bool = False  # its turn ended with work left: the user stopped it, or it waits for the user
    turned: bool = False  # a turn has begun: a request, or Claude at work
    said: str | None = None  # the start of what Claude last said in this turn, in one line
    headless: bool = False  # run by a program (`claude -p`, the Agent SDK), not by someone at a prompt


def _when(text):
    try:
        return datetime.fromisoformat(str(text).replace('Z', '+00:00')).timestamp()
    except (TypeError, ValueError):
        return None


class _Plan:
    """The desktop app's list: replaced whole, or moved on by `advance` and by 1-based `done` / `start`."""

    def __init__(self):
        self.tasks = []

    def apply(self, data):
        if isinstance(data.get('items'), list):
            self.tasks = [[str(i.get('content', '')), i.get('status') if i.get('status') in STATUSES else 'pending']
                          for i in data['items'] if isinstance(i, dict)]
            return True
        changed = False
        if data.get('advance') is True:
            at = next((n for n, t in enumerate(self.tasks) if t[1] == 'in_progress'), None)
            if at is not None:
                self.tasks[at][1] = 'completed'
                order = self.tasks[at + 1:] + self.tasks[:at]  # the next one after it, else the first one left
                upcoming = next((t for t in order if t[1] == 'pending'), None)
                if upcoming is not None:
                    upcoming[1] = 'in_progress'
                changed = True
        for n in data.get('done') or [] if isinstance(data.get('done'), list) else []:
            if isinstance(n, int) and 1 <= n <= len(self.tasks):
                self.tasks[n - 1][1] = 'completed'
                changed = True
        start = data.get('start')
        if isinstance(start, int) and 1 <= start <= len(self.tasks):
            self.tasks[start - 1][1] = 'in_progress'
            changed = True
        return changed


class _TaskTools:
    """The terminal's list: TaskCreate adds (its id arrives with the tool's result), TaskUpdate moves, renames or
    deletes once its own result says it worked (a refused update changes nothing)."""

    def __init__(self):
        self.tasks = {}  # id -> [title, status], in creation order
        self.creating = set()  # tool_use ids of TaskCreate calls whose result has not come yet
        self.updating = {}  # tool_use id -> the TaskUpdate's input, until its result comes

    def created(self, use_id, task):
        if use_id not in self.creating or not isinstance(task, dict) or 'id' not in task:
            return False
        self.creating.discard(use_id)
        self.tasks[str(task['id'])] = [str(task.get('subject', '')), 'pending']
        return True

    def answered(self, use_id, failed):
        """The result of the TaskUpdate `use_id` came: applied unless it `failed`. True when the list changed."""
        data = self.updating.pop(use_id, None)
        return data is not None and not failed and self.update(data)

    def update(self, data):
        task = self.tasks.get(str(data.get('taskId')))
        if task is None:
            return False
        if data.get('status') == 'deleted':
            del self.tasks[str(data['taskId'])]
            return True
        changed = False
        if data.get('status') in STATUSES and data['status'] != task[1]:
            task[1], changed = data['status'], True
        if isinstance(data.get('subject'), str) and data['subject'] and data['subject'] != task[0]:
            task[0], changed = data['subject'], True
        return changed


WAITS_FOR_USER = ('AskUserQuestion', 'ExitPlanMode')  # tool calls that wait for an answer, not for work


APP_WORDS = ('<task-notification>', '<system-reminder>', '<local-command-', '<command-name>', '<command-message>',
             '[Request interrupted')  # user entries the app writes itself: a task's news, a stop, a local command


APP_NOTE = re.compile(r'<system-reminder>.*?</system-reminder>', re.S)  # a note the app puts before the user's words


def _texts(content):
    """The texts of a user entry's content, a string or blocks."""
    if isinstance(content, str):
        return [content]
    return [str(b.get('text', '')) for b in content if isinstance(b, dict) and b.get('type') == 'text']


def _prompt(entry, content):
    """Whether a user entry is a new request typed by the user (not a tool's answer, not one the app adds itself): an
    image, or words once the app's own notes are set aside."""
    if any(entry.get(flag) for flag in ('isMeta', 'isSidechain', 'isCompactSummary', 'isVisibleInTranscriptOnly')):
        return False
    blocks = [] if isinstance(content, str) else [b for b in content if isinstance(b, dict)]
    if any(b.get('type') == 'tool_result' for b in blocks):
        return False
    if any(b.get('type') in ('image', 'document') for b in blocks):
        return True
    words = [APP_NOTE.sub('', t).strip() for t in _texts(content)]
    return any(w and not w.startswith(APP_WORDS) for w in words)


def _interrupt(content):
    """Whether a user entry is the app saying the user stopped the turn (a tool that never answers included)."""
    return any(t.strip().startswith('[Request interrupted') for t in _texts(content))


SAID_KEPT = 200  # characters of a message kept: the screen has room for fewer
_LINK = re.compile(r'!?\[([^\]\n]*)\]\([^)\s]*\)')
_MARKS = re.compile(r'\*\*|`|^[ \t]*(?:#{1,6}|>)[ \t]+', re.M)  # Markdown the clock cannot draw


def _plain(text):
    """The start of a message in one line, without its Markdown marks (a link leaves its words)."""
    text = str(text)[:10 * SAID_KEPT]
    return ' '.join(_MARKS.sub('', _LINK.sub(r'\1', text)).split())[:SAID_KEPT]


def _folder(path):
    """The last folder of `path`, written the Windows way or not."""
    return re.split(r'[\\/]', str(path).rstrip('\\/'))[-1]


class _Transcript:
    """What one history file says so far. Read on from where the last read stopped (`read_on`): Claude Code only adds
    lines, so a long history costs its new lines, not the whole file again."""

    def __init__(self, path):
        self.path = Path(path)
        self.offset = 0  # bytes read so far, up to the end of a whole line
        self.plan, self.tools, self.last = _Plan(), _TaskTools(), None  # last: which list changed last
        self.hidden = False  # a finished list a new request put away (its tasks kept, should one open again)
        self.title, self.activity, self.turn_ended = None, None, False
        self.app_title = None  # the name the app gave the session, until the user gives it one
        self.folder = None  # the folder it started in
        self.turned, self.said, self.headless = False, None, False  # (SessionLog's)
        self.running = set()  # tool_use ids still working (no result yet)
        self.asked = False  # the app's wrap_up said the turn waits for the user
        self.stopped = False  # the user stopped the turn: it ended there, its step not done

    def chosen(self):
        return self.plan.tasks if self.last == 'plan' else list(self.tools.tasks.values()) if self.last == 'tools' else []

    def finished(self):
        """Whether the app's list is over though its last step was never checked off: Claude ends its turn on that step
        and the app checks it off itself, so no `update_plan` says so. Not while the turn waits for the user."""
        return (self.turn_ended and self.last == 'plan' and not self.asked and not self.stopped
                and bool(self.plan.tasks) and all(t[1] != 'pending' for t in self.plan.tasks))

    def take(self, entry):
        kind = entry.get('type')
        if kind == 'custom-title' and entry.get('customTitle'):
            self.title = str(entry['customTitle'])
            return
        if kind == 'ai-title' and entry.get('aiTitle'):
            self.app_title = str(entry['aiTitle'])
            return
        if kind not in ('assistant', 'user'):
            return
        message = entry.get('message') if isinstance(entry.get('message'), dict) else {}
        raw = message.get('content')
        content = raw if isinstance(raw, list) else []
        said = raw if isinstance(raw, str) else content
        if self.folder is None and entry.get('cwd'):
            self.folder = _folder(entry['cwd']) or None
        if str(entry.get('entrypoint') or '').startswith('sdk-'):
            self.headless = True
        # What the app writes in Claude's name: an API error, which ends the turn, or the end of one with no reply (it
        # needed none, or was cut off when the session was closed). Not Claude at work, and only an error is news.
        by_app = kind == 'assistant' and message.get('model') == '<synthetic>'
        error = by_app and bool(entry.get('isApiErrorMessage'))
        # Only Claude going on or a new request opens a turn that ended: a late tool result or a note of the app's
        # after it changes nothing, and is no news of the session either (its minutes on the clock run on).
        idle = self.turn_ended and kind == 'user' and not _interrupt(said) and not _prompt(entry, said)
        when = _when(entry.get('timestamp'))
        if when is not None and not idle and (error or not by_app):
            self.activity = when if self.activity is None else max(self.activity, when)
        if by_app:
            if error or not self.turn_ended and message.get('stop_reason') != 'end_turn':
                self.stopped = True
            self.turn_ended = True
            self.running.clear()
        elif kind == 'assistant' and not entry.get('isSidechain'):  # (a subagent's turn is not the session's)
            ended = message.get('stop_reason') == 'end_turn'
            if self.turn_ended and not ended:  # a new turn without a request (a task's news, say)
                self.asked = False
            self.turn_ended, self.stopped = ended, False
        elif kind == 'user' and _interrupt(said):
            self.turn_ended = self.stopped = True
            self.running.clear()  # a tool stopped with it never answers
        elif _prompt(entry, said):
            over = self.finished()  # before this request opens the turn again
            self.turn_ended = self.stopped = self.asked = False
            self.turned, self.said = True, None  # (what it said was about the request before)
            self.running.clear()
            listed = self.chosen()
            if over or listed and all(t[1] == 'completed' for t in listed):  # a new request: that list is over, out of sight
                self.hidden = True
        if kind == 'assistant' and not entry.get('isSidechain') and (error or not by_app):
            self.turned = True
            self.said = next(filter(None, map(_plain, reversed(_texts(content)))), self.said)
        for block in content:
            if not isinstance(block, dict):
                continue
            if kind == 'assistant' and block.get('type') == 'tool_use':
                name, data, use_id = str(block.get('name', '')), block.get('input'), block.get('id')
                data = data if isinstance(data, dict) else {}
                if not isinstance(use_id, str):  # not a call this reader can follow
                    continue
                if name not in WAITS_FOR_USER:
                    self.running.add(use_id)
                if name.endswith('update_plan') and self.plan.apply(data):
                    self.last, self.hidden = 'plan', False
                elif name.endswith('wrap_up'):
                    self.asked = data.get('blocked') is True
                elif name == 'TaskCreate':
                    self.tools.creating.add(use_id)
                elif name == 'TaskUpdate':
                    self.tools.updating[use_id] = data
            elif kind == 'user' and block.get('type') == 'tool_result':
                use_id = block.get('tool_use_id')
                if not isinstance(use_id, str):
                    continue
                self.running.discard(use_id)
                result = entry.get('toolUseResult')
                if isinstance(result, dict) and self.tools.created(use_id, result.get('task')):
                    self.last, self.hidden = 'tools', False
                failed = bool(block.get('is_error')) or isinstance(result, dict) and result.get('success') is False
                if self.tools.answered(use_id, failed):  # (a task of a put-away list reopened: it shows again)
                    self.last, self.hidden = 'tools', False

    def log(self):
        over = self.finished()
        tasks = () if self.hidden else tuple(Task(t, 'completed' if over else s) for t, s in self.chosen())
        return SessionLog(path=str(self.path), project=self.folder or self.path.parent.name,
                          title=self.title or self.app_title,
                          tasks=tasks, last_activity=self.activity,
                          turn_ended=self.turn_ended, tool_running=bool(self.running) and not self.turn_ended,
                          unfinished=self.turn_ended and (self.stopped or self.asked),
                          turned=self.turned, said=self.said, headless=self.headless)


def read_on(transcript, path):
    """`transcript` with the whole lines added to `path` since the last read (a line being written is read next
    time); a file that shrank was rewritten, and is read again from the start. None when it cannot be read."""
    path = Path(path)
    if transcript is None or transcript.path != path:
        transcript = _Transcript(path)
    try:
        with path.open('rb') as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() < transcript.offset:
                transcript = _Transcript(path)
            handle.seek(transcript.offset)
            data = handle.read()
    except OSError:
        return None
    end = data.rfind(b'\n')
    if end < 0:
        return transcript
    for raw in data[:end].split(b'\n'):
        try:
            entry = json.loads(raw.decode('utf-8', errors='replace'))
        except ValueError:
            continue
        if isinstance(entry, dict):
            transcript.take(entry)
    transcript.offset += end + 1
    return transcript


def parse_transcript(path):
    """The session in the history file `path`, or None when it cannot be read. A line that is not JSON (one being
    written now, say) is skipped; a file that breaks the reader in any other way is left out, never the clock."""
    try:
        transcript = read_on(None, path)
        return transcript and transcript.log()
    except Exception:  # noqa: BLE001 — one odd history must not stop the usual face
        return None


IDLE_STOP = 600  # seconds without news before a session whose turn has not ended counts as stopped (the user's pick)
STOPPED_KEEP = 900  # a stopped session stays on the clock this long after it last did something (15 min)
DONE_KEEP = 600  # a finished session stays this long after it last did something
TOOL_KEEP = 660  # a command still running keeps a quiet session working this long: Bash's longest run is 10 minutes,
# so one that has not answered after that is waiting at a permission prompt, or was closed mid-tool (a subagent's own
# history, <session>/subagents/, shows when it works)
LOOK_BACK = 3600  # a history quiet this long is read once anyway, in case a subagent of it is at work
MAX_SESSIONS = 3


@dataclass(frozen=True)
class Session:
    key: str  # the history file's path
    title: str
    tasks: tuple[Task, ...]
    state: str  # 'working', 'stopped' or 'done'
    last_activity: float
    project: str = ''  # the folder it works in
    said: str | None = None  # Claude, with no task list: what it last said, if anything yet
    kind: str = 'claude'  # 'claude' or 'codex'
    actions: tuple[tuple[str, str], ...] = ()  # Codex: the last few, oldest first: ('command'|'file'|'tool'|'message', text)
    turn_commands: int = 0
    turn_files: int = 0
    waiting: bool = False  # Codex asked something that has no answer yet
    error: str | None = None  # Codex: the turn ended in this error


def classify(log, now):
    """The session worth a screen that `log` is at `now`, or None: quiet too long, or no task list and no turn yet (or
    a program's own run, `claude -p`: one with a list only). With no list, a turn that ended is a session done."""
    if log.last_activity is None or not log.tasks and (log.headless or not log.turned):
        return None
    quiet = now - log.last_activity
    over = all(t.status == 'completed' for t in log.tasks) if log.tasks else log.turn_ended
    if over and not log.unfinished:
        state = 'done' if quiet <= DONE_KEEP else None
    elif not log.turn_ended and (quiet <= IDLE_STOP or log.tool_running and quiet <= TOOL_KEEP):
        state = 'working'
    else:
        state = 'stopped' if quiet <= STOPPED_KEEP else None
    if state is None:
        return None
    return Session(key=log.path, title=log.title or log.project, tasks=log.tasks, state=state,
                   last_activity=log.last_activity, project=log.project, said=None if log.tasks else log.said)


def select(sessions, limit=MAX_SESSIONS):
    """The sessions in loop order: stopped (the longest stopped first), working (the latest first), then done."""
    stopped = sorted((s for s in sessions if s.state == 'stopped'), key=lambda s: s.last_activity)
    working = sorted((s for s in sessions if s.state == 'working'), key=lambda s: -s.last_activity)
    done = sorted((s for s in sessions if s.state == 'done'), key=lambda s: -s.last_activity)
    chosen = (stopped + working + done)[:limit]
    # The latest working ones get the places, shown in a fixed order: two sessions at work take turns being the
    # latest with every message, and a swap alone would send the clock a new picture.
    kept = sorted((s for s in chosen if s.state == 'working'), key=lambda s: s.key)
    return [s for s in chosen if s.state == 'stopped'] + kept + [s for s in chosen if s.state == 'done']


def elapsed_label(seconds):
    """How long ago, in steps that change at most every ten minutes: time passing alone redraws nothing sooner."""
    if seconds < 600:
        return '<10m'
    if seconds < 3600:
        return f'{int(seconds // 600) * 10}m'
    return '1h' if seconds < 7200 else '2h'


def homes_from_config(config):
    """The default Claude home ($CLAUDE_CONFIG_DIR, else ~/.claude), where everyday sessions are, and the home of every
    Claude account in the config (a login TokenTV keeps for itself reads usage only, but it may be the one in use).
    A home that cannot be found (~someone with no such home) is left out."""
    wanted = [os.environ.get('CLAUDE_CONFIG_DIR') or '~/.claude']
    wanted += [str(a['source_home']) for a in config.get('accounts') or []
               if isinstance(a, dict) and a.get('provider') == 'claude' and a.get('source_home')]
    homes = []
    for text in wanted:
        try:
            home = Path(text).expanduser()
        except RuntimeError:  # ~someone with no such home: nothing to read there
            continue
        if home not in homes:
            homes.append(home)
    return homes


def _stat(path):
    return os.stat(path)


def _histories(home):
    """(path, its folder listing's stat) of each history file in `home`: <home>/projects/<project>/<session>.jsonl.
    On Windows the listing's stat comes free with it, but may lag while a program holds the file open: it only picks
    the files worth an exact look."""
    try:
        projects = [e for e in os.scandir(Path(home) / 'projects') if e.is_dir()]
    except OSError:
        return
    for project in projects:
        try:
            files = [e for e in os.scandir(project.path) if e.name.endswith('.jsonl')]
        except OSError:
            continue
        for entry in files:
            try:
                yield Path(entry.path), entry.stat()
            except OSError:  # gone meanwhile, or a path Windows cannot open (over 260 characters)
                continue


def _subagents_moved(path):
    """When the newest history of the session's subagents (<project>/<session>/subagents/*.jsonl) last changed, or
    None: while a subagent works, the session's own history says nothing."""
    newest = None
    try:
        for entry in os.scandir(path.parent / path.stem / 'subagents'):
            if entry.name.endswith('.jsonl'):
                moved = _stat(entry.path).st_mtime
                newest = moved if newest is None else max(newest, moved)
    except OSError:
        return newest
    return newest


def _busy_subagent(path, now):
    """Whether a subagent of the session in `path` wrote in the last TOOL_KEEP seconds: its history may be quiet for
    an hour while it works. Looked at on a reader's first read only, so one started anew agrees with one that ran on."""
    moved = _subagents_moved(path)
    return moved is not None and moved > now - TOOL_KEEP


class SessionReader:
    """The sessions of `homes` worth a screen. A history file is read on only once its size or time changes, and
    then only its new lines."""

    def __init__(self, homes, codex_homes=()):
        self.homes = [Path(h) for h in homes]
        self.codex_homes = [Path(h) for h in codex_homes]
        self.seen = {}  # path -> ((size, mtime_ns), _Transcript)
        self.codex = {}  # path -> CodexLog, read a little at a time
        self.titles = {}  # codex home -> ((size, mtime_ns), {thread id: title})
        self.looked = False  # read once already: a history quiet for long is then read only if one of its tools runs

    def read(self, now):
        found, kept, first = [], {}, not self.looked
        for home in self.homes:
            for path, listed in _histories(home):
                cached = self.seen.get(str(path))
                running = bool(cached and cached[1].running)
                if listed.st_mtime < now - LOOK_BACK and not running and not (first and _busy_subagent(path, now)):
                    continue
                if listed.st_mtime < now - STOPPED_KEEP and cached and not running:
                    kept[str(path)] = cached  # read already: quiet, and nothing of it running
                    continue
                try:
                    stat = _stat(path)
                except OSError:
                    continue
                mark = (stat.st_size, stat.st_mtime_ns)
                if cached and cached[0] == mark:
                    transcript = cached[1]
                else:
                    try:
                        transcript = read_on(cached and cached[1], path)
                    except Exception:  # noqa: BLE001 — one odd history must not stop the others
                        transcript = None
                if transcript is None:
                    continue
                kept[str(path)] = (mark, transcript)
                log = transcript.log()
                if log.tool_running and log.last_activity is not None:  # a subagent's work is the session's
                    moved = _subagents_moved(path)
                    if moved is not None and moved > log.last_activity:
                        log = dataclasses.replace(log, last_activity=moved)
                session = classify(log, now)
                if session is not None:
                    found.append(session)
        self.seen, self.looked = kept, True
        found += self.codex_sessions(now)
        return select(found)

    def codex_title(self, home, session_id):
        """A Codex thread's title from <home>/session_index.jsonl, read again only when that file changes."""
        from token_tv.codex_sessions import codex_titles
        index = home / 'session_index.jsonl'
        try:
            stat = index.stat()
            mark = (stat.st_size, stat.st_mtime_ns)
        except OSError:
            mark = None
        cached = self.titles.get(str(home))
        if not cached or cached[0] != mark:
            cached = (mark, codex_titles(home) if mark else {})
            self.titles[str(home)] = cached
        return cached[1].get(session_id)

    def codex_session(self, path, now):
        from token_tv.codex_sessions import CodexLog, classify_codex, read_codex
        home = next((h for h in self.codex_homes if str(path).startswith(str(h))), path.parents[4])
        log = read_codex(self.codex.get(str(path)) or CodexLog(), path)
        self.codex[str(path)] = log
        return classify_codex(log, self.codex_title(home, log.session_id), now)

    def codex_sessions(self, now):
        """The Codex sessions worth a screen: histories changed in the last STOPPED_KEEP, each read from where the last
        read stopped."""
        found, kept = [], {}
        for home in self.codex_homes:
            for path in home.glob('sessions/*/*/*/rollout-*.jsonl'):
                try:
                    if path.stat().st_mtime < now - STOPPED_KEEP:
                        continue
                except OSError:
                    continue
                session = self.codex_session(path, now)
                kept[str(path)] = self.codex[str(path)]
                if session is not None:
                    found.append(session)
        self.codex = kept
        return found
