"""Worker todos: one file per task inside todo_worker/, driven by the harness.

The orchestrator authors the task files (todo_worker_01, _02, ...). The worker marks a
step done through the intercepted `worker_todo_update` tool. The harness — not the
model — actually moves the file and pushes a one-line UI notification. Each step is a
deterministic state event, so it must NOT wake the orchestrator: only end-of-batch, a
blocked worker, or a new human message does that (see roles.py).

A task file is small YAML: number, title, status (todo/doing/done), note.
"""
import os
import re

import yaml

from . import config


def _dir():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    d = config.get("todo", "dir", "state/todo_worker")
    if not os.path.isabs(d):
        d = os.path.join(root, d)
    os.makedirs(d, exist_ok=True)
    return d


def _path(number):
    return os.path.join(_dir(), "todo_worker_%02d.yaml" % int(number))


def next_number():
    """Smallest free task number (1-based)."""
    n = 1
    while os.path.exists(_path(n)):
        n += 1
    return n


def create(title, number=None, note=""):
    """Orchestrator side: write a new task file. Returns its number."""
    n = number or next_number()
    data = {"number": n, "title": str(title), "status": "todo", "note": str(note)}
    with open(_path(n), "w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh, allow_unicode=True, sort_keys=False)
    return n


def _load(number):
    p = _path(number)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _save(number, data):
    with open(_path(number), "w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh, allow_unicode=True, sort_keys=False)


def update(number, status=None, note=None):
    """Worker side (via harness): change a task's status/note. Returns (ok, task)."""
    data = _load(number)
    if data is None:
        return False, None
    if status in ("todo", "doing", "done"):
        data["status"] = status
    if note is not None:
        data["note"] = str(note)
    _save(number, data)
    return True, data


def all_tasks():
    """List every task as dicts, ordered by number."""
    out = []
    for name in os.listdir(_dir()):
        m = re.match(r"todo_worker_(\d+)\.yaml$", name)
        if not m:
            continue
        data = _load(int(m.group(1)))
        if data:
            out.append(data)
    return sorted(out, key=lambda t: int(t.get("number", 0)))


def summary():
    """(done, total) over all tasks."""
    tasks = all_tasks()
    done = sum(1 for t in tasks if t.get("status") == "done")
    return done, len(tasks)


def batch_finished():
    """True when at least one task exists and every one of them is done."""
    tasks = all_tasks()
    return bool(tasks) and all(t.get("status") == "done" for t in tasks)


def notify_line(task):
    """The one-line UI event the harness pushes on each step (no orchestrator wake)."""
    if not config.get("todo", "notify_done", True):
        return None
    done, total = summary()
    return "[TODO WORKER] #%02d %s -> %s (%d/%d)" % (
        int(task.get("number", 0)), task.get("title", ""),
        task.get("status", ""), done, total)
