"""Claude Code sessions that are working, for the session screens: read from each session's own history file.

Claude Code writes every session to <home>/projects/<project>/<session>.jsonl, one JSON object a line. TokenTV only
reads those files, to draw a picture for the clock; it never writes them and reads nothing else in the home folder.
The task list comes from the two tools that keep one: the desktop app's `update_plan` and the terminal's
`TaskCreate` / `TaskUpdate`.
"""
import json
import os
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
    """The terminal's list: TaskCreate adds (its id arrives with the tool's result), TaskUpdate moves or deletes."""

    def __init__(self):
        self.tasks = {}  # id -> [title, status], in creation order
        self.creating = set()  # tool_use ids of TaskCreate calls whose result has not come yet

    def created(self, use_id, task):
        if use_id not in self.creating or not isinstance(task, dict) or 'id' not in task:
            return False
        self.creating.discard(use_id)
        self.tasks[str(task['id'])] = [str(task.get('subject', '')), 'pending']
        return True

    def update(self, data):
        task = self.tasks.get(str(data.get('taskId')))
        if task is None:
            return False
        if data.get('status') == 'deleted':
            del self.tasks[str(data['taskId'])]
        elif data.get('status') in STATUSES:
            task[1] = data['status']
        else:
            return False
        return True


def parse_transcript(path):
    """The session in the history file `path`, or None when it cannot be read. A line that is not JSON (one being
    written now, say) is skipped; a file that breaks the reader in any other way is left out, never the clock."""
    try:
        return _parse(Path(path))
    except Exception:  # noqa: BLE001 — one odd history must not stop the usual face
        return None


def _parse(path):
    plan, tools, last = _Plan(), _TaskTools(), None  # last: which list changed last ('plan' or 'tools')
    title, activity, turn_ended = None, None, False
    try:
        lines = path.open(encoding='utf-8', errors='replace')
    except OSError:
        return None
    with lines:
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            kind = entry.get('type')
            if kind == 'custom-title' and entry.get('customTitle'):
                title = str(entry['customTitle'])
                continue
            if kind not in ('assistant', 'user'):
                continue
            when = _when(entry.get('timestamp'))
            if when is not None:
                activity = when if activity is None else max(activity, when)
            message = entry.get('message') if isinstance(entry.get('message'), dict) else {}
            turn_ended = kind == 'assistant' and message.get('stop_reason') == 'end_turn'
            content = message.get('content') if isinstance(message.get('content'), list) else []
            for block in content:
                if not isinstance(block, dict):
                    continue
                if kind == 'assistant' and block.get('type') == 'tool_use':
                    name, data = str(block.get('name', '')), block.get('input')
                    data = data if isinstance(data, dict) else {}
                    if name.endswith('update_plan') and plan.apply(data):
                        last = 'plan'
                    elif name == 'TaskCreate':
                        tools.creating.add(block.get('id'))
                    elif name == 'TaskUpdate' and tools.update(data):
                        last = 'tools'
                elif kind == 'user' and block.get('type') == 'tool_result':
                    result = entry.get('toolUseResult')
                    if isinstance(result, dict) and tools.created(block.get('tool_use_id'), result.get('task')):
                        last = 'tools'
    chosen = plan.tasks if last == 'plan' else list(tools.tasks.values()) if last == 'tools' else []
    return SessionLog(path=str(path), project=path.parent.name, title=title,
                      tasks=tuple(Task(t, s) for t, s in chosen), last_activity=activity, turn_ended=turn_ended)


IDLE_STOP = 600  # seconds without news before a session whose turn has not ended counts as stopped (the user's pick)
STOPPED_KEEP = 900  # a stopped session stays on the clock this long after it last did something (15 min)
DONE_KEEP = 600  # a finished session stays this long after it last did something
MAX_SESSIONS = 3


@dataclass(frozen=True)
class Session:
    key: str  # the history file's path
    title: str
    tasks: tuple[Task, ...]
    state: str  # 'working', 'stopped' or 'done'
    last_activity: float
    kind: str = 'claude'  # 'claude' or 'codex'
    project: str = ''
    actions: tuple[tuple[str, str], ...] = ()  # Codex: the last few, oldest first: ('command'|'file'|'tool'|'message', text)
    turn_commands: int = 0
    turn_files: int = 0
    waiting: bool = False  # Codex asked something that has no answer yet
    error: str | None = None  # Codex: the turn ended in this error


def classify(log, now):
    """The session worth a screen that `log` is at `now`, or None: no task list, or quiet too long."""
    if not log.tasks or log.last_activity is None:
        return None
    quiet = now - log.last_activity
    if all(t.status == 'completed' for t in log.tasks):
        state = 'done' if quiet <= DONE_KEEP else None
    elif not log.turn_ended and quiet <= IDLE_STOP:
        state = 'working'
    else:
        state = 'stopped' if quiet <= STOPPED_KEEP else None
    if state is None:
        return None
    return Session(key=log.path, title=log.title or log.project, tasks=log.tasks, state=state,
                   last_activity=log.last_activity)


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
    Claude account in the config (a login TokenTV keeps for itself reads usage only, but it may be the one in use)."""
    homes = [Path(os.environ.get('CLAUDE_CONFIG_DIR') or '~/.claude').expanduser()]
    for account in config.get('accounts') or []:
        if isinstance(account, dict) and account.get('provider') == 'claude' and account.get('source_home'):
            home = Path(str(account['source_home'])).expanduser()
            if home not in homes:
                homes.append(home)
    return homes


class SessionReader:
    """The sessions of `homes` worth a screen. A history file is read again only once its size or time changes."""

    def __init__(self, homes, codex_homes=()):
        self.homes = [Path(h) for h in homes]
        self.codex_homes = [Path(h) for h in codex_homes]
        self.seen = {}  # path -> ((size, mtime_ns), SessionLog)
        self.codex = {}  # path -> CodexLog, read a little at a time
        self.titles = {}  # codex home -> ((size, mtime_ns), {thread id: title})

    def session(self, key, now):
        """The session whose history is `key` as it stands at `now`, read from the cache when unchanged; None when the
        file is gone or unreadable, or the session is worth no screen any more (classify)."""
        path = Path(key)
        if path.name.startswith('rollout-'):  # a Codex history
            return self.codex_session(path, now)
        try:
            stat = path.stat()
        except OSError:
            return None
        mark = (stat.st_size, stat.st_mtime_ns)
        cached = self.seen.get(str(path))
        parsed = cached[1] if cached and cached[0] == mark else parse_transcript(path)
        if parsed is None:
            return None
        self.seen[str(path)] = (mark, parsed)
        return classify(parsed, now)

    def read(self, now):
        found, kept = [], {}
        for home in self.homes:
            for path in home.glob('projects/*/*.jsonl'):
                try:
                    stat = path.stat()
                except OSError:  # gone meanwhile, or a path Windows cannot open (over 260 characters)
                    continue
                if stat.st_mtime < now - STOPPED_KEEP:
                    continue
                mark = (stat.st_size, stat.st_mtime_ns)
                cached = self.seen.get(str(path))
                parsed = cached[1] if cached and cached[0] == mark else parse_transcript(path)
                if parsed is None:
                    continue
                kept[str(path)] = (mark, parsed)
                session = classify(parsed, now)
                if session is not None:
                    found.append(session)
        self.seen = kept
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
