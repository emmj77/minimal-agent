"""Shared runtime state: counters + live message stream, read by the UI and the
orchestrator's control panel. One orchestrator, N workers.

Passive board — no routing logic. runtime.py / session.py write; the applet reads
snapshot(). system_info() gives RAM + running local servers for the control panel.
"""
import os
import shutil
import threading
import time

_lock = threading.Lock()
MAX_MESSAGES = 200
STATE = {"orchestrator_calls": 0, "workers_total": 0, "workers_active": 0,
         "workers": {}, "messages": [], "effort": None, "running": False}


def reset():
    with _lock:
        STATE.update({"orchestrator_calls": 0, "workers_total": 0, "workers_active": 0,
                      "workers": {}, "messages": [], "effort": None, "running": False})


def _append(role, kind, text):
    STATE["messages"].append({"ts": time.time(), "role": role, "kind": kind, "text": str(text)})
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
    with _lock:
        STATE["workers_total"] += 1
        STATE["workers_active"] += 1
        STATE["workers"][worker_name] = {"status": "working", "mission": str(mission), "calls": 0}
        _append("orchestrator", "mission", "→ %s : %s" % (worker_name, mission))


def worker_step(worker_name, tool, detail=""):
    with _lock:
        w = STATE["workers"].setdefault(worker_name, {"status": "working", "mission": "", "calls": 0})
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


def system_info(servers=()):
    """RAM + running local servers, for the orchestrator's control panel."""
    mem_total = mem_avail = None
    try:
        with open("/proc/meminfo") as fh:
            for ln in fh:
                if ln.startswith("MemTotal:"):
                    mem_total = int(ln.split()[1]) // 1024
                elif ln.startswith("MemAvailable:"):
                    mem_avail = int(ln.split()[1]) // 1024
    except OSError:
        pass
    running = []
    for name, port in servers:
        # a server is "up" if something listens on its port
        up = False
        try:
            import socket
            s = socket.socket()
            s.settimeout(0.05)
            up = s.connect_ex(("127.0.0.1", int(port))) == 0
            s.close()
        except Exception:
            pass
        if up:
            running.append({"name": name, "port": port})
    return {"ram_total_mb": mem_total, "ram_avail_mb": mem_avail,
            "disk_free_gb": round(shutil.disk_usage(os.path.expanduser("~")).free / 1e9, 1),
            "servers": running}


def snapshot():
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
