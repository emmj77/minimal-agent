"""Shared runtime counters + system info for the orchestrator's control panel.

Passive board — no routing, no message feed (the message feed lives in ui.py, single
source). runtime.py updates counters; system_info() gives RAM + running local servers.
"""
import os
import shutil
import socket
import threading

from . import config

_lock = threading.Lock()
STATE = {"orchestrator_calls": 0, "workers_total": 0, "workers_active": 0,
         "workers": {}, "effort": None, "running": False}


def orch_call():
    with _lock:
        STATE["orchestrator_calls"] += 1


def delegate(worker_name, mission):
    with _lock:
        STATE["workers_total"] += 1
        STATE["workers_active"] += 1
        STATE["workers"][worker_name] = {"status": "working", "mission": str(mission), "calls": 0}


def worker_step(worker_name, tool, detail=""):
    with _lock:
        w = STATE["workers"].setdefault(worker_name, {"status": "working", "mission": "", "calls": 0})
        w["calls"] += 1
        w["status"] = "working"


def worker_done(worker_name, report=""):
    with _lock:
        if worker_name in STATE["workers"]:
            STATE["workers"][worker_name]["status"] = "done"
        STATE["workers_active"] = max(0, STATE["workers_active"] - 1)


def _port_up(port):
    try:
        s = socket.socket()
        s.settimeout(float(config.get("limits", "port_check_timeout", 0.05)))
        up = s.connect_ex(("127.0.0.1", int(port))) == 0
        s.close()
        return up
    except Exception:
        return False


def port_up(port):
    """Public: is a local TCP port accepting connections?"""
    return _port_up(port)


def proc_up(name):
    """Is a process whose command name matches `name` running? (for GUI apps like Krita,
    Blender, Unity that expose no TCP port). Matches against /proc/*/comm and cmdline."""
    import os
    needle = str(name).lower()
    if not needle:
        return False
    try:
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open("/proc/%s/comm" % pid) as fh:
                    comm = fh.read().strip().lower()
                if needle in comm:
                    return True
            except Exception:
                pass
    except Exception:
        return False
    return False


def unit_up(unit):
    """Is a systemd --user unit active? (for services with no fixed TCP port to probe)."""
    import subprocess
    try:
        r = subprocess.run(["systemctl", "--user", "is-active", unit],
                           capture_output=True, text=True, timeout=4)
        return r.stdout.strip() == "active"
    except Exception:
        return False


def bin_up(path):
    """Is a binary/tool present and executable? (for CLI instruments like indra-ocr)."""
    import os
    p = os.path.expanduser(path) if isinstance(path, str) and path.startswith("~") else path
    return bool(p) and os.path.isfile(p) and os.access(p, os.X_OK)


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
                "workers": {k: dict(v) for k, v in STATE["workers"].items()}}
