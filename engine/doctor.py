"""Doctor — Ma's self-diagnosis. No side effects: it only measures and reports faults.

Each check returns {id, title, ok, detail, warn}. `warn` faults are informational (a server
that is down is not a harness fault). `run()` returns the full list plus the hard-fault count,
mirroring LA's 'doctor : N faute'. Callable from the CLI (python -m engine.doctor) and
from the panel's Info tab.
"""
import os
import shutil
import sqlite3
import subprocess

from . import config


def _home(p):
    return os.path.expanduser(p) if isinstance(p, str) and p.startswith("~") else p


def _check(id, title, ok, detail="", warn=False):
    return {"id": id, "title": title, "ok": bool(ok), "detail": detail, "warn": bool(warn)}


def _config_ok():
    try:
        # force a full load; raises on YAML error
        config.get("shell", "interpreter", None)
        return _check("config", "config", True, "ma_config.yaml loaded")
    except Exception as e:
        return _check("config", "config", False, "config load failed: %s" % e)


def _agentdb():
    try:
        from . import agentdb
        c = agentdb.conn()
        skills = c.execute("SELECT count(*) FROM skills").fetchone()[0]
        projects = c.execute("SELECT count(*) FROM projects").fetchone()[0]
        templates = c.execute("SELECT count(*) FROM templates").fetchone()[0]
        ok = skills > 0 and templates >= 3
        return _check("agent.db", "agent.db",
                      ok, "%d skills · %d projets · %d templates" % (skills, projects, templates))
    except Exception as e:
        return _check("agent.db", "agent.db", False, "agent.db error: %s" % e)


def _tooldb():
    p = config.abspath(config.get("tools", "db_path", "state/tool.db"), "state/tool.db")
    if not os.path.exists(p):
        return _check("tool.db", "tool.db", False, "state/tool.db absent")
    try:
        c = sqlite3.connect(p)
        n = c.execute("SELECT count(*) FROM tools").fetchone()[0]
        c.close()
        return _check("tool.db", "tool.db", n > 0, "%d tools" % n)
    except Exception as e:
        return _check("tool.db", "tool.db", False, "tool.db error: %s" % e)


def _landrun():
    tool = config.get("sandbox", "tool", "landrun")
    path = shutil.which(tool)
    if not path:
        return _check("landrun", "landrun", False, "%s introuvable dans le PATH" % tool)
    return _check("landrun", "landrun", os.access(path, os.X_OK), path)


def _guard():
    on = config.get("guard", "enabled", False)
    rmt = config.get("guard", "rm_to_trash", False)
    return _check("guard", "guard", on and rmt,
                  "enabled=%s rm→trash=%s" % (on, rmt))


def _secrets():
    """No real key material in ma_config.yaml: every credentials entry is a `secret:` name."""
    bad = []
    secrets = config.section("secrets") or {}
    for name, val in (secrets.items() if isinstance(secrets, dict) else []):
        s = str(val)
        if s.startswith(("sk-", "ghp_", "AIza", "xai-", "gsk_")) and len(s) > 20:
            bad.append(name)
    return _check("secrets", "secrets", not bad,
                  "ok (names only)" if not bad else "clés en clair: %s" % ", ".join(bad))


def _disk():
    du = shutil.disk_usage(os.path.expanduser("~"))
    free_gb = round(du.free / 1e9, 1)
    return _check("disk", "disque", free_gb > 2.0, "%s Go libres" % free_gb,
                  warn=free_gb <= 2.0)


def _servers():
    """Warn-only: are the core local model servers reachable?"""
    from . import stats
    lst = config.get("servers", "liste", []) or []
    down = []
    for s in lst:
        if not s.get("port"):
            continue
        if not stats.port_up(s["port"]):
            down.append(s.get("name", str(s["port"])))
    ok = not down
    return _check("servers", "serveurs", ok,
                  "tous up" if ok else "down: %s" % ", ".join(down), warn=True)


def _git():
    root = config.root()
    try:
        r = subprocess.run(["git", "-C", root, "status", "--porcelain"],
                           capture_output=True, text=True, timeout=5)
        dirty = len([l for l in r.stdout.splitlines() if l.strip()])
        head = subprocess.run(["git", "-C", root, "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, timeout=5).stdout.strip()
        return _check("git", "git", True, "%s %s" % (head or "?", "dirty %d" % dirty if dirty else "clean"))
    except Exception as e:
        return _check("git", "git", False, "git error: %s" % e, warn=True)


def run():
    checks = [_config_ok(), _agentdb(), _tooldb(), _landrun(), _guard(),
              _secrets(), _disk(), _servers(), _git()]
    faults = [c for c in checks if not c["ok"] and not c["warn"]]
    warns = [c for c in checks if not c["ok"] and c["warn"]]
    return {"checks": checks, "faults": len(faults), "warns": len(warns),
            "ok": len(faults) == 0}


if __name__ == "__main__":
    r = run()
    for c in r["checks"]:
        mark = "OK " if c["ok"] else ("!! " if not c["warn"] else "~  ")
        print("%s %-12s %s" % (mark, c["title"], c["detail"]))
    print("\n%d faute%s, %d avertissement%s"
          % (r["faults"], "" if r["faults"] == 1 else "s",
             r["warns"], "" if r["warns"] == 1 else "s"))
