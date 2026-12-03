"""Shared runtime state: counters and the live message stream the UI reads.

One orchestrator, N workers. Every meaningful event bumps a counter or appends a framed
message so the applet/overlay can display, live:
  - orchestrator total calls        (orchestrator_calls)
  - workers: active / total         (workers_active, workers_total)
  - each worker's name (appellation) and status
  - the orchestrator's messages, and the missions it sends to workers

This file holds NO logic about routing — it is a passive board. agent.py / roles.py /
daemon.py write to it; the socket layer serializes it to the UI.
"""
import threading
import time

_lock = threading.Lock()

STATE = {
    "orchestrator_calls": 0,
    "workers_total": 0,
    "workers_active": 0,
    "workers": {},          # name -> {"status": "idle|working|done", "mission": str}
    "messages": [],         # [{"ts", "role", "kind", "text"}]  (bounded, newest last)
    "effort": None,
    "running": False,
}

MAX_MESSAGES = 200


def reset():
    with _lock:
        STATE.update({
            "orchestrator_calls": 0,
            "workers_total": 0,
            "workers_active": 0,
            "workers": {},
            "messages": [],
            "effort": None,
            "running": False,
        })


def _append(role, kind, text):
    STATE["messages"].append({"ts": time.time(), "role": role, "kind": kind,
                              "text": str(text)})
    if len(STATE["messages"]) > MAX_MESSAGES:
        del STATE["messages"][:-MAX_MESSAGES]


def set_effort(level):
    with _lock:
        STATE["effort"] = level


def set_running(flag):
    with _lock:
        STATE["running"] = bool(flag)


def orch_call():
    with _lock:
        STATE["orchestrator_calls"] += 1


def orch_message(text, kind="answer"):
    with _lock:
        _append("orchestrator", kind, text)


def delegate(worker_name, mission):
    """A mission the orchestrator hands to a worker."""
    with _lock:
        STATE["workers_total"] += 1
        STATE["workers_active"] += 1
        STATE["workers"][worker_name] = {"status": "working", "mission": str(mission),
                                         "calls": 0}
        _append("orchestrator", "mission", "→ %s : %s" % (worker_name, mission))


def worker_step(worker_name, tool, detail=""):
    with _lock:
        w = STATE["workers"].setdefault(worker_name, {"status": "working", "mission": "",
                                                      "calls": 0})
        w["calls"] = w.get("calls", 0) + 1
        w["status"] = "working"
        _append("worker:" + worker_name, "step", "%s %s" % (tool, detail))


def worker_done(worker_name, report=""):
    with _lock:
        w = STATE["workers"].get(worker_name)
        if w:
            w["status"] = "done"
        STATE["workers_active"] = max(0, STATE["workers_active"] - 1)
        _append("worker:" + worker_name, "report", report)


def snapshot():
    """A JSON-safe copy for the UI."""
    with _lock:
        return {
            "orchestrator_calls": STATE["orchestrator_calls"],
            "workers_total": STATE["workers_total"],
            "workers_active": STATE["workers_active"],
            "workers": {k: dict(v) for k, v in STATE["workers"].items()},
            "messages": list(STATE["messages"]),
            "effort": STATE["effort"],
            "running": STATE["running"],
        }
