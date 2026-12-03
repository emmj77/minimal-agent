"""Persistence: log.db (full raw history the agent can consult after truncation)
and session.db (session state + sticky notes).

Both paths come from config (`db` section). SQLite, stdlib only. The harness owns
the writes; the model only reads through the `recall` tool.
"""
import os
import sqlite3
import time

from . import config


def _path(key, default):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = config.get("db", key, default)
    if not os.path.isabs(p):
        p = os.path.join(root, p)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


_CONN = {}


def _conn(kind):
    if kind in _CONN:
        return _CONN[kind]
    path = _path("log_path", "state/log.db") if kind == "log" else _path("session_path", "state/session.db")
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    if kind == "log":
        conn.execute(
            "CREATE TABLE IF NOT EXISTS events ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " ts REAL, session TEXT, role TEXT, kind TEXT, content TEXT)"
        )
    else:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS state ("
            " key TEXT PRIMARY KEY, value TEXT, ts REAL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS notes ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, text TEXT)"
        )
    conn.commit()
    _CONN[kind] = conn
    return conn


# --- log.db : full raw history ---
def log_event(session, role, kind, content):
    """Append one raw event (message, command, output). Never truncated here."""
    c = _conn("log")
    c.execute("INSERT INTO events (ts, session, role, kind, content) VALUES (?,?,?,?,?)",
              (time.time(), session, role, kind, str(content)))
    c.commit()


def recall(session, query=None, limit=20):
    """Read back past events, optionally filtered by substring in content."""
    c = _conn("log")
    if query:
        rows = c.execute(
            "SELECT ts, role, kind, content FROM events "
            "WHERE session=? AND content LIKE ? ORDER BY id DESC LIMIT ?",
            (session, "%" + query + "%", int(limit))).fetchall()
    else:
        rows = c.execute(
            "SELECT ts, role, kind, content FROM events "
            "WHERE session=? ORDER BY id DESC LIMIT ?",
            (session, int(limit))).fetchall()
    return [{"ts": r["ts"], "role": r["role"], "kind": r["kind"], "content": r["content"]}
            for r in reversed(rows)]


# --- session.db : state + sticky notes ---
def state_set(key, value):
    c = _conn("session")
    c.execute("INSERT INTO state (key, value, ts) VALUES (?,?,?) "
              "ON CONFLICT(key) DO UPDATE SET value=excluded.value, ts=excluded.ts",
              (key, str(value), time.time()))
    c.commit()


def state_get(key, default=None):
    c = _conn("session")
    row = c.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def note_add(text):
    c = _conn("session")
    c.execute("INSERT INTO notes (ts, text) VALUES (?,?)", (time.time(), str(text)))
    c.commit()


def notes_all(limit=50):
    c = _conn("session")
    rows = c.execute("SELECT ts, text FROM notes ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    return [{"ts": r["ts"], "text": r["text"]} for r in reversed(rows)]
