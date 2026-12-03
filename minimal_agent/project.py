"""Active project — the unit that carries the rules the harness applies to workers.

A project lives in agent.db.projects (slug + rules). Only ONE is active at a time; its state
is kept in state/project.json (so the daemon and the panel read the same truth).

Rules shape (stored as JSON in projects.rules_json):
  write_zones:   [ "/abs/or/~/dir", ... ]  # worker may write ONLY here (and subdirs)
  create_folder: bool                       # worker may mkdir inside write_zones
  allowed_skills:[ id, ... ]                # restrict the skills offered (empty = all)
  network:       bool                       # worker may reach the network
  max_runtime_s: int                        # per-command timeout for the worker shell

When a project is loaded:
  - the orchestrator's skill catalog is restricted to allowed_skills (if non-empty)
  - the worker shell is wrapped with the write_zones / create_folder / network / timeout
    limits (landrun once it is wired; the fields are always available to shell.py).
"""
import json
import os
import time

from . import agentdb, config

_STATE = None


def _state_path():
    return config.abspath(config.get("project", "state_path", "state/project.json"),
                          "state/project.json")


def _read_state():
    global _STATE
    p = _state_path()
    if _STATE is not None:
        return _STATE
    try:
        with open(p) as f:
            _STATE = json.load(f)
    except Exception:
        _STATE = {"slug": None, "loaded_at": 0}
    return _STATE


def _write_state(d):
    global _STATE
    _STATE = d
    p = _state_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


def active_slug():
    return _read_state().get("slug")


def active():
    """The active project dict (from agent.db) or None."""
    slug = active_slug()
    return agentdb.project_get(slug) if slug else None


def load(slug):
    """Load a project by slug: set it active. Returns the project dict or None if unknown."""
    proj = agentdb.project_get(slug)
    if not proj:
        return None
    _write_state({"slug": slug, "loaded_at": time.time()})
    return proj


def unload():
    _write_state({"slug": None, "loaded_at": 0})


# ── rule accessors (safe defaults when no project is loaded) ──
def rules():
    p = active()
    return (p or {}).get("rules") or {}


def write_zones():
    """Absolute write dirs for the worker. Empty = no project restriction."""
    z = rules().get("write_zones") or []
    out = []
    for d in z:
        out.append(os.path.expanduser(d) if d.startswith("~") else d)
    return out


def create_folder():
    return bool(rules().get("create_folder", False))


def allowed_skills():
    """Skill ids allowed once a project is loaded. None (or empty) = no restriction."""
    s = rules().get("allowed_skills") or []
    return [int(i) for i in s] if s else None


def network():
    return bool(rules().get("network", False))


def max_runtime_s():
    return int(rules().get("max_runtime_s", 120))
