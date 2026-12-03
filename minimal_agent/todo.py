"""Worker tasks: one file per task in todo_worker/, authored by the orchestrator.

A task file (small YAML) = {worker, title, skills: [...], status}. This IS the delegation
channel: the orchestrator never 'talks' to a worker — it writes todo_worker_NN files. A
worker reads all files assigned to it (its batch), does the work, and when it validates a
task the harness DELETES that file. When it finishes, it returns a report; it may edit
remaining task files if needed. No back-and-forth conversation.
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


def _load(number):
    p = _path(number)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _save(number, data):
    with open(_path(number), "w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh, allow_unicode=True, sort_keys=False)


def create(worker, title, skills=None, number=None):
    """Orchestrator side: author a task file. Returns its number."""
    if number is None:
        number = 1
        while os.path.exists(_path(number)):
            number += 1
    data = {"worker": str(worker), "title": str(title),
            "skills": [str(s) for s in (skills or [])], "status": "todo"}
    _save(number, data)
    return number


def for_worker(worker):
    """All task dicts assigned to `worker`, ordered by number."""
    out = []
    for name in os.listdir(_dir()):
        m = re.match(r"todo_worker_(\d+)\.yaml$", name)
        if not m:
            continue
        data = _load(int(m.group(1)))
        if data and data.get("worker") == worker:
            out.append((int(m.group(1)), data))
    return [d for _, d in sorted(out)]


def all_tasks():
    out = []
    for name in os.listdir(_dir()):
        m = re.match(r"todo_worker_(\d+)\.yaml$", name)
        if m:
            data = _load(int(m.group(1)))
            if data:
                out.append((int(m.group(1)), data))
    return sorted(out)


def complete(number):
    """Worker validated a task -> harness DELETES the file. Returns the removed task."""
    data = _load(number)
    if data is None:
        return None
    os.remove(_path(number))
    return data


def batch_finished():
    """True when no task file remains."""
    return not any(re.match(r"todo_worker_\d+\.yaml$", n) for n in os.listdir(_dir()))


def remaining(worker=None):
    tasks = [d for _, d in all_tasks()]
    if worker:
        tasks = [t for t in tasks if t.get("worker") == worker]
    return tasks
