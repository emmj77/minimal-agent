"""skill.db — the skills catalog the orchestrator references by id when delegating.

A skill is a short snippet (<= ~10 lines) injected into the worker's secondary context
when a todo names its id. Fields: id (int), name, tags (short comma list), body (the
actual instructions the worker receives).

Lookup: skills.for_ids([2, 5]) -> their bodies joined, ready to inject.
"""
import os
import sqlite3

from . import config


def _path():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = config.get("skills", "db_path", "state/skill.db")
    if not os.path.isabs(p):
        p = os.path.join(root, p)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def _conn():
    c = sqlite3.connect(_path())
    c.execute("CREATE TABLE IF NOT EXISTS skills ("
              " id INTEGER PRIMARY KEY, name TEXT, tags TEXT, body TEXT)")
    c.commit()
    return c


def seed(rows):
    """rows = [(id, name, tags, body), ...]. Replaces the whole catalog."""
    c = _conn()
    c.execute("DELETE FROM skills")
    c.executemany("INSERT INTO skills (id, name, tags, body) VALUES (?,?,?,?)", rows)
    c.commit()
    c.close()


def all_skills():
    c = _conn()
    rows = c.execute("SELECT id, name, tags, body FROM skills ORDER BY id").fetchall()
    c.close()
    return [{"id": r[0], "name": r[1], "tags": r[2], "body": r[3]} for r in rows]


def catalog():
    """Compact one-line-per-skill listing for the orchestrator's context."""
    lines = []
    for s in all_skills():
        lines.append("#%d %s [%s]: %s" % (s["id"], s["name"], s["tags"],
                                          s["body"].splitlines()[0] if s["body"] else ""))
    return "\n".join(lines)


def for_ids(ids):
    """The bodies of the given skill ids, joined, ready to inject in a worker context."""
    if not ids:
        return ""
    ids = [int(i) for i in ids]
    q = "SELECT id, name, body FROM skills WHERE id IN (%s)" % ",".join("?" * len(ids))
    c = _conn()
    rows = c.execute(q, ids).fetchall()
    c.close()
    by_id = {r[0]: (r[1], r[2]) for r in rows}
    parts = []
    for i in ids:
        if i in by_id:
            parts.append("### skill #%d %s\n%s" % (i, by_id[i][0], by_id[i][1]))
    return "\n\n".join(parts)
