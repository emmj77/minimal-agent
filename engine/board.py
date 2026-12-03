"""Board — the live system picture for the Info tab: GPU, RAM, network, system.

Ma measures its own machine (it does not read LA's board). Every section is a list of rows
{title, verdict, ok, kind, ratio, tone}, the same shape LA's applet renders, so the panel can
draw both strips and the info page from one vocabulary.

  gpu_section()      per-GPU used/total MiB + utilisation (nvidia-smi)
  ram_section()      host RAM used/total + disk free
  network_section()  tailscale state + IP, default route / interfaces
  system_section()   git head/dirty, agent.db counts, doctor faults, uptime
"""
import os
import shutil
import subprocess

from . import config


def _run(cmd, timeout=4):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def _row(title, verdict, ok, kind="state", ratio=None, tone=None):
    return {"title": title, "verdict": str(verdict), "ok": bool(ok),
            "kind": kind, "ratio": ratio, "tone": tone}


def gpu_section():
    rows = []
    out = _run(["nvidia-smi", "--query-gpu=index,name,memory.used,memory.total,utilization.gpu",
                "--format=csv,noheader,nounits"])
    for ln in out.splitlines():
        parts = [p.strip() for p in ln.split(",")]
        if len(parts) < 5:
            continue
        idx, name, used, total, util = parts[:5]
        try:
            used_i, total_i, util_i = int(used), int(total), int(util)
        except ValueError:
            continue
        ratio = (used_i / total_i) if total_i else None
        rows.append(_row("%s %s" % (idx, name),
                         "%d/%d MiB · %d%%" % (used_i, total_i, util_i),
                         True, "ratio", ratio, "share"))
    if not rows:
        rows.append(_row("gpu", "nvidia-smi indisponible", False))
    return {"name": "GPU", "icon": "🧠", "rows": rows}


def ram_section():
    mem_total = mem_avail = None
    try:
        for ln in open("/proc/meminfo"):
            if ln.startswith("MemTotal:"):
                mem_total = int(ln.split()[1]) // 1024
            elif ln.startswith("MemAvailable:"):
                mem_avail = int(ln.split()[1]) // 1024
    except OSError:
        pass
    rows = []
    if mem_total:
        used = mem_total - (mem_avail or 0)
        rows.append(_row("ram", "%d / %d Mo" % (used, mem_total), True,
                         "ratio", used / mem_total if mem_total else None, "share"))
    else:
        rows.append(_row("ram", "inconnu", False))
    try:
        du = shutil.disk_usage(os.path.expanduser("~"))
        used_gb = (du.total - du.free) / 1e9
        total_gb = du.total / 1e9
        rows.append(_row("disque", "%.0f / %.0f Go" % (used_gb, total_gb), True,
                         "ratio", (used_gb / total_gb) if total_gb else None, "share"))
    except OSError:
        pass
    return {"name": "RAM", "icon": "💾", "rows": rows}


def _tailscale():
    out = _run(["tailscale", "status", "--json"], timeout=6)
    if not out:
        return None
    import json
    try:
        d = json.loads(out)
    except Exception:
        return None
    state = d.get("BackendState", "down")
    ips = (d.get("Self") or {}).get("TailscaleIPs") or []
    ip = ips[0] if ips else "-"
    return state, ip


def network_section():
    rows = []
    ts = _tailscale()
    if ts:
        state, ip = ts
        rows.append(_row("tailscale", "%s · %s" % (state, ip), state == "Running"))
    else:
        rows.append(_row("tailscale", "absent", False))
    # primary interface + ipv4
    out = _run(["sh", "-c", "ip -4 route get 1.1.1.1 2>/dev/null"])
    if out:
        dev = ""
        toks = out.split()
        if "dev" in toks:
            dev = toks[toks.index("dev") + 1]
        src = ""
        if "src" in toks:
            src = toks[toks.index("src") + 1]
        if dev:
            rows.append(_row("route", "%s · %s" % (dev, src or "-"), True))
    return {"name": "RÉSEAU", "icon": "🌐", "rows": rows}


def system_section():
    rows = []
    root = config.root()
    head = _run(["git", "-C", root, "rev-parse", "--short", "HEAD"])
    dirty = _run(["git", "-C", root, "status", "--porcelain"])
    ndirty = len([l for l in dirty.splitlines() if l.strip()]) if dirty else 0
    if head:
        rows.append(_row("git", "%s · %s" % (head, ("%d dirty" % ndirty) if ndirty else "clean"),
                         ndirty == 0))
    try:
        from . import agentdb
        c = agentdb.conn()
        skills = c.execute("SELECT count(*) FROM skills").fetchone()[0]
        projects = c.execute("SELECT count(*) FROM projects").fetchone()[0]
        rows.append(_row("agent.db", "%d skills · %d projets" % (skills, projects), True))
    except Exception:
        rows.append(_row("agent.db", "erreur", False))
    try:
        from . import doctor
        dr = doctor.run()
        ok = dr["faults"] == 0
        rows.append(_row("doctor", "%d faute%s · %d avertis." %
                         (dr["faults"], "" if dr["faults"] == 1 else "s", dr["warns"]), ok))
    except Exception as e:
        rows.append(_row("doctor", "erreur: %s" % e, False))
    try:
        up = float(open("/proc/uptime").read().split()[0])
        h = int(up // 3600)
        rows.append(_row("uptime", "%dh %02dm" % (h, int((up % 3600) // 60)), True))
    except Exception:
        pass
    return {"name": "SYSTÈME", "icon": "📋", "rows": rows}


def sections():
    return [gpu_section(), ram_section(), network_section(), system_section()]
