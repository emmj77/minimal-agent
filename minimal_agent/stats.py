"""Shared runtime state: counters + live message stream, read by the UI / control panel.

Passive board — no routing. runtime.py writes; the applet/overlay reads snapshot().
system_info() gives RAM + running local servers for the orchestrator's control panel.
"""
import os
import shutil
import socket
import threading
import time

from . import config

_lock = threading.Lock()
STATE = {"orchestrator_calls": 0, "workers_total": 0, "workers_active": 0,
         "workers": {}, "messages": [], "effort": None, "running": False}


def _append(role, kind, text):
    STATE["messages"].append({"ts": time.time(), "role": role, "kind": kind, "text": str(text)})
    maxm = int(config.get("limits", "max_messages", 200))
    del STATE["messages"][:-maxm]


def orch_call():
    with _lock:
        STATE["orchestrator_calls"] += 1


def orch_message(text, kind="answer"):
    with _lock:
        _append("orchestrator", kind, text)


def delegate(worker_name, mission):
    with _lock:
        STATE["workers_total"] += 1
        STATE["workers_active"] += 1
        STATE["workers"][worker_name] = {"status": "working", "mission": str(mission), "calls": 0}
        _append("orchestrator", "mission", "→ %s : %s" % (worker_name, mission))


def worker_step(worker_name, tool, detail=""):
    with _lock:
        w = STATE["workers"].setdefault(worker_name, {"status": "working", "mission": "", "calls": 0})
        w["calls"] += 1
        w["status"] = "working"
        _append("worker:" + worker_name, "step", "%s %s" % (tool, detail))


def worker_done(worker_name, report=""):
    with _lock:
        if worker_name in STATE["workers"]:
            STATE["workers"][worker_name]["status"] = "done"
        STATE["workers_active"] = max(0, STATE["workers_active"] - 1)
        _append("worker:" + worker_name, "report", report)


def _port_up(port):
    try:
        s = socket.socket()
        s.settimeout(float(config.get("limits", "port_check_timeout", 0.05)))
        up = s.connect_ex(("127.0.0.1", int(port))) == 0
        s.close()
        return up
    except Exception:
        return False


def system_info(servers=()):
    """RAM + running local servers, for the orchestrator's control panel."""
    mem_total = mem_avail = None
    try:
        for ln in open("/proc/meminfo"):
            if ln.startswith("MemTotal:"):
                mem_total = int(ln.split()[1]) // 1024
            elif ln.startswith("MemAvailable:"):
                mem_avail = int(ln.split()[1]) // 1024
    except OSError:
        pass
    return {"ram_total_mb": mem_total, "ram_avail_mb": mem_avail,
            "disk_free_gb": round(shutil.disk_usage(os.path.expanduser("~")).free / 1e9, 1),
            "servers": [{"name": n, "port": p} for n, p in servers if _port_up(p)]}


def snapshot():
    with _lock:
        return {**{k: STATE[k] for k in ("orchestrator_calls", "workers_total",
                                         "workers_active", "effort", "running")},
                "workers": {k: dict(v) for k, v in STATE["workers"].items()},
                "messages": list(STATE["messages"])}
