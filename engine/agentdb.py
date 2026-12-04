"""agent.db — the single SQLite store for the agent's durable catalogs.

One file (state/agent.db), three tables, one reference everywhere:
  skills(id, title, description, tags, body)      -- what the worker can be taught
  projects(id, slug, name, description, rules_json, created_at, updated_at)
                                                  -- a loaded project: its rules (write zones,
                                                     create_folder, allowed skills) that the
                                                     harness applies to the worker
  templates(id, kind, body, created_at)           -- reusable skeletons (kind: project|skill|todo)

Everything the harness and the orchestrator reference lives here. No scattered files.
"""
import json
import os
import sqlite3
import time

from . import config

_CONN = None

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS skills ("
    " id INTEGER PRIMARY KEY,"
    " title TEXT, description TEXT, tags TEXT, body TEXT)",
    "CREATE TABLE IF NOT EXISTS projects ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " slug TEXT UNIQUE, name TEXT, description TEXT, rules_json TEXT,"
    " created_at REAL, updated_at REAL)",
    "CREATE TABLE IF NOT EXISTS templates ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " kind TEXT, body TEXT, created_at REAL)",
    "CREATE TABLE IF NOT EXISTS usage_log ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " ts REAL, role TEXT, provider TEXT, model TEXT,"
    " prompt_tokens INTEGER, completion_tokens INTEGER, total_tokens INTEGER,"
    " cached_tokens INTEGER DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS tunnels ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " name TEXT UNIQUE, title TEXT, description TEXT, tags TEXT, steps_json TEXT,"
    " created_at REAL, updated_at REAL)",
    "CREATE TABLE IF NOT EXISTS tunnel_state ("
    " worker TEXT PRIMARY KEY, tunnel TEXT, at INTEGER, updated_at REAL)",
)


def path():
    return config.abspath(config.get("db", "agent_path", "state/agent.db"), "state/agent.db")


def conn():
    """Shared connection, schema ensured on first use."""
    global _CONN
    if _CONN is not None:
        return _CONN
    p = path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    _CONN = sqlite3.connect(p, check_same_thread=False)
    for ddl in _SCHEMA:
        _CONN.execute(ddl)
    _CONN.commit()
    return _CONN


# ── skills ──
def skills_seed(rows):
    """rows = [(id, title, description, tags, body), ...]. Replaces the whole catalog."""
    c = conn()
    c.execute("DELETE FROM skills")
    c.executemany(
        "INSERT INTO skills (id, title, description, tags, body) VALUES (?,?,?,?,?)", rows)
    c.commit()


def skills_all():
    rows = conn().execute(
        "SELECT id, title, description, tags, body FROM skills ORDER BY id").fetchall()
    return [{"id": r[0], "title": r[1], "description": r[2], "tags": r[3], "body": r[4]}
            for r in rows]


def skills_for_ids(ids):
    if not ids:
        return []
    ids = [int(i) for i in ids]
    q = "SELECT id, title, body FROM skills WHERE id IN (%s) ORDER BY id" % ",".join("?" * len(ids))
    rows = conn().execute(q, ids).fetchall()
    return [{"id": r[0], "title": r[1], "body": r[2]} for r in rows]


# ── tunnels (deterministic skill flows; definition here, live step in tunnel_state) ──
def tunnel_put(name, title, description, tags, steps_json):
    """Insert or update a tunnel definition by name. steps_json = json.dumps({n: {text,tools,close}})."""
    now = time.time()
    c = conn()
    c.execute("INSERT INTO tunnels (name, title, description, tags, steps_json, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?,?)"
              " ON CONFLICT(name) DO UPDATE SET title=excluded.title, description=excluded.description,"
              " tags=excluded.tags, steps_json=excluded.steps_json, updated_at=excluded.updated_at",
              (str(name), str(title), str(description), str(tags), str(steps_json), now, now))
    c.commit()
    return name


def tunnels_all():
    rows = conn().execute(
        "SELECT id, name, title, description, tags, steps_json FROM tunnels ORDER BY id").fetchall()
    return [{"id": r[0], "name": r[1], "title": r[2], "description": r[3],
             "tags": r[4], "steps_json": r[5]} for r in rows]


def tunnel_get(name):
    r = conn().execute(
        "SELECT id, name, title, description, tags, steps_json FROM tunnels WHERE name=?",
        (str(name),)).fetchone()
    if not r:
        return None
    return {"id": r[0], "name": r[1], "title": r[2], "description": r[3],
            "tags": r[4], "steps_json": r[5]}


def tunnel_delete(name):
    c = conn()
    c.execute("DELETE FROM tunnels WHERE name=?", (str(name),))
    c.commit()


def tunnel_state_set(worker, tunnel, at):
    now = time.time()
    c = conn()
    c.execute("INSERT INTO tunnel_state (worker, tunnel, at, updated_at) VALUES (?,?,?,?)"
              " ON CONFLICT(worker) DO UPDATE SET tunnel=excluded.tunnel, at=excluded.at,"
              " updated_at=excluded.updated_at",
              (str(worker), str(tunnel), int(at), now))
    c.commit()


def tunnel_state_get(worker):
    r = conn().execute(
        "SELECT tunnel, at FROM tunnel_state WHERE worker=?", (str(worker),)).fetchone()
    return {"tunnel": r[0], "at": r[1]} if r else None


def tunnel_state_clear(worker):
    c = conn()
    c.execute("DELETE FROM tunnel_state WHERE worker=?", (str(worker),))
    c.commit()


# ── projects ──
def project_put(slug, name, description, rules):
    """Insert or update a project by slug. rules is a dict (write_zones, create_folder, skills)."""
    now = time.time()
    c = conn()
    rules_json = json.dumps(rules or {}, ensure_ascii=False)
    row = c.execute("SELECT id FROM projects WHERE slug=?", (slug,)).fetchone()
    if row:
        c.execute("UPDATE projects SET name=?, description=?, rules_json=?, updated_at=?"
                  " WHERE slug=?", (name, description, rules_json, now, slug))
    else:
        c.execute("INSERT INTO projects (slug, name, description, rules_json, created_at, updated_at)"
                  " VALUES (?,?,?,?,?,?)", (slug, name, description, rules_json, now, now))
    c.commit()


def project_get(slug):
    r = conn().execute(
        "SELECT id, slug, name, description, rules_json FROM projects WHERE slug=?",
        (slug,)).fetchone()
    if not r:
        return None
    return {"id": r[0], "slug": r[1], "name": r[2], "description": r[3],
            "rules": json.loads(r[4] or "{}"), "path": json.loads(r[4] or "{}").get("path")}


def projects_all():
    rows = conn().execute(
        "SELECT slug, name, description FROM projects ORDER BY slug").fetchall()
    return [{"slug": r[0], "name": r[1], "description": r[2]} for r in rows]


# ── templates ──
def template_put(kind, body):
    now = time.time()
    c = conn()
    c.execute("DELETE FROM templates WHERE kind=?", (kind,))
    c.execute("INSERT INTO templates (kind, body, created_at) VALUES (?,?,?)", (kind, body, now))
    c.commit()


def template_get(kind):
    r = conn().execute("SELECT body FROM templates WHERE kind=? ORDER BY id DESC LIMIT 1",
                       (kind,)).fetchone()
    return r[0] if r else None


def templates_all():
    rows = conn().execute("SELECT kind, body FROM templates ORDER BY kind").fetchall()
    return [{"kind": r[0], "body": r[1]} for r in rows]


# ── usage (tokens réels renvoyés par l'API, n°3) ──
def usage_add(role, provider, model, prompt_tokens, completion_tokens, total_tokens, cached=0):
    """Enregistre une ligne de consommation réelle (response.usage). Best-effort."""
    c = conn()
    c.execute(
        "INSERT INTO usage_log (ts, role, provider, model, prompt_tokens,"
        " completion_tokens, total_tokens, cached_tokens) VALUES (?,?,?,?,?,?,?,?)",
        (time.time(), str(role or ""), str(provider or ""), str(model or ""),
         int(prompt_tokens or 0), int(completion_tokens or 0), int(total_tokens or 0),
         int(cached or 0)))
    c.commit()


def usage_recent(limit=50):
    rows = conn().execute(
        "SELECT ts, role, provider, model, prompt_tokens, completion_tokens, total_tokens"
        " FROM usage_log ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    return [{"ts": r[0], "role": r[1], "provider": r[2], "model": r[3],
             "prompt_tokens": r[4], "completion_tokens": r[5], "total_tokens": r[6]}
            for r in rows]


def usage_totals():
    """Cumul prompt/completion/total + nombre d'appels, sur toute la table."""
    r = conn().execute(
        "SELECT COUNT(*), COALESCE(SUM(prompt_tokens),0),"
        " COALESCE(SUM(completion_tokens),0), COALESCE(SUM(total_tokens),0)"
        " FROM usage_log").fetchone()
    return {"calls": r[0], "prompt_tokens": r[1],
            "completion_tokens": r[2], "total_tokens": r[3]}
