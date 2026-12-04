"""Worker tasks: one file per task, under state/workers/<worker>/.

Template (strict, bounded):
    skill: 3                 # skill id (0 = none)
    title: "short title"     # <= TITLE_MAX chars (truncated on create)
    model: gemma4:31b        # optional: model the worker uses (else role default)
    effort: medium           # optional: reasoning level none|low|medium|high
    status: todo             # always 'todo' at creation
The orchestrator writes these files via the terminal — that IS the delegation. The worker
reads its folder, does each task, and validates by gio-trashing the file (harness sees it
gone). No conversation: tasks in, report out.
"""
import os
import re

import yaml

from . import config

TITLE_MAX = 60
_NAME = re.compile(r"todo_worker_(\d+)\.yaml$")


def _title_max():
    return int(config.get("limits", "title_max", TITLE_MAX))


def _root():
    return config.abspath(config.get("todo", "dir", "state/workers"), "state/workers")


def _wdir(worker):
    return os.path.join(_root(), worker)


def _path(worker, number):
    return os.path.join(_wdir(worker), "todo_worker_%02d.yaml" % int(number))


def create(worker, title, skill=0, number=None, model=None, effort=None, tunnel=None):
    """Author a bounded task file for `worker`. Returns its number.

    Template: skill / title(<=60) / model / effort / status. `model`, `effort` and `tunnel`
    are optional (omitted -> the worker keeps its role defaults, no tunnel)."""
    if number is None:
        number = 1
        while os.path.exists(_path(worker, number)):
            number += 1
    os.makedirs(_wdir(worker), exist_ok=True)
    data = {"skill": int(skill or 0), "title": str(title)[:_title_max()]}
    if model:
        data["model"] = model
    if effort:
        data["effort"] = effort
    if tunnel:
        data["tunnel"] = str(tunnel)
    data["status"] = "todo"
    with open(_path(worker, number), "w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh, allow_unicode=True, sort_keys=False)
    return number


def _scan(worker):
    """(number, data) for each task file of `worker`, ordered by number."""
    d = _wdir(worker)
    out = []
    if os.path.isdir(d):
        for n in os.listdir(d):
            m = _NAME.match(n)
            if m:
                with open(os.path.join(d, n), encoding="utf-8") as fh:
                    out.append((int(m.group(1)), yaml.safe_load(fh) or {}))
    return sorted(out)


def tasks(worker):
    return [d for _, d in _scan(worker)]


def tunnel_of(worker):
    """The tunnel name declared on the worker's open task (first not-done), or None."""
    for d in tasks(worker):
        if str(d.get("status", "todo")) != "done" and d.get("tunnel"):
            return str(d["tunnel"])
    return None


def workers_with_tasks():
    """Worker names that still have at least one task file."""
    root = _root()
    if not os.path.isdir(root):
        return []
    return [w for w in os.listdir(root)
            if os.path.isdir(os.path.join(root, w))
            and any(_NAME.match(f) for f in os.listdir(os.path.join(root, w)))]


def active():
    """[{worker, title, status}] for each worker's current (first) task — for the panel."""
    out = []
    for w in workers_with_tasks():
        ts = tasks(w)
        if ts:
            d = ts[0]
            out.append({"worker": w, "title": str(d.get("title", "")),
                        "status": str(d.get("status", "todo"))})
    return out


def sweep_done():
    """Move finished task files (done_worker_NN.yaml) to the trash. The worker cannot run
    gio trash itself under the landrun sandbox (bind-mounts look like separate filesystems),
    so it renames todo_->done_ to signal completion; the harness reaps them here at start."""
    import subprocess
    root = str(_root())
    if not os.path.isdir(root):
        return []
    reaped = []
    for w in os.listdir(root):
        d = os.path.join(root, w)
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if f.startswith("done_worker_") and f.endswith(".yaml"):
                p = os.path.join(d, f)
                try:
                    subprocess.run(["gio", "trash", p], capture_output=True, timeout=10)
                    if not os.path.exists(p):
                        reaped.append(p)
                except Exception:
                    pass
    return reaped


def line(worker, number, data):
    """One-line display: total + skill together."""
    n = len(_scan(worker))
    return "[%s] #%02d skill=%d (%d restante·s) %s" % (
        worker, number, int(data.get("skill", 0)), n, data.get("title", ""))


# ── per-worker goal (Rolling Intent Anchor — the deterministic compass) ──────────
def _goal_path(worker):
    return os.path.join(_wdir(worker), "goals_%s.yaml" % worker)


def set_goal(worker, objective=None, done_when=None, constraints=None, tried=None):
    """Write/merge the worker's intent anchor (goals_<worker>.yaml). Kept OUT of the noisy
    history: a 5-8 line compass re-injected at build time so the agent never drifts from the
    original success criterion. `tried` is an append list of dead ends already explored."""
    import yaml
    p = _goal_path(worker)
    cur = {}
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as fh:
                cur = yaml.safe_load(fh) or {}
        except Exception:
            cur = {}
    if objective is not None:
        cur["objective"] = str(objective).strip()
    if done_when is not None:
        cur["done_when"] = str(done_when).strip()
    if constraints is not None:
        cur["constraints"] = constraints if isinstance(constraints, list) else [str(constraints)]
    if tried:
        cur.setdefault("tried", [])
        for t in (tried if isinstance(tried, list) else [tried]):
            t = str(t).strip()
            if t and t not in cur["tried"]:
                cur["tried"].append(t)
        cur["tried"] = cur["tried"][-12:]           # cap the dead-ends list
    os.makedirs(_wdir(worker), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        yaml.safe_dump(cur, fh, allow_unicode=True, sort_keys=False)
    return cur


def goal(worker):
    """The worker's intent anchor dict ({} if none)."""
    import yaml
    p = _goal_path(worker)
    if not os.path.exists(p):
        return {}
    try:
        with open(p, encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    except Exception:
        return {}


def goal_block(worker):
    """Compact human-readable intent anchor for the prompt (<=8 lines), or ''."""
    g = goal(worker)
    if not g:
        return ""
    lines = []
    if g.get("objective"):
        lines.append("GOAL: " + str(g["objective"]))
    if g.get("done_when"):
        lines.append("DONE WHEN: " + str(g["done_when"]))
    if g.get("constraints"):
        lines.append("CONSTRAINTS: " + "; ".join(str(c) for c in g["constraints"]))
    if g.get("tried"):
        lines.append("ALREADY TRIED (do NOT retry): " + "; ".join(str(t) for t in g["tried"]))
    return "\n".join(lines)
