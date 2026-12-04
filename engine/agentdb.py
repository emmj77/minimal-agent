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
