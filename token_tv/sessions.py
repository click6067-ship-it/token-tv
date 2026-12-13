"""Claude Code sessions that are working, for the session screens: read from each session's own history file.

Claude Code writes every session to <home>/projects/<project>/<session>.jsonl, one JSON object a line. TokenTV only
reads those files, to draw a picture for the clock; it never writes them and reads nothing else in the home folder.
The task list comes from the two tools that keep one: the desktop app's `update_plan` and the terminal's
`TaskCreate` / `TaskUpdate`.
"""
import json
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
    written now, say) is skipped."""
    path = Path(path)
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
