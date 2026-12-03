"""Persistence: log.db — the full raw history (never truncated) for audit and replay.

One table, append-only. The harness writes; anyone can read it later (sqlite3 or tail()).
Nothing here blocks a turn; it is a journal, not state the model depends on.
"""
import os
import sqlite3
import time

from . import config

_CONN = None


def _conn():
    global _CONN
    if _CONN is not None:
        return _CONN
    path = config.abspath(config.get("db", "log_path", "state/log.db"), "state/log.db")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _CONN = sqlite3.connect(path)
    _CONN.execute("CREATE TABLE IF NOT EXISTS events ("
                  " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                  " ts REAL, session TEXT, role TEXT, kind TEXT, content TEXT)")
    _CONN.commit()
    return _CONN


def log_event(session, role, kind, content):
    """Append one raw event (message, command, output). Never truncated here."""
    c = _conn()
    c.execute("INSERT INTO events (ts, session, role, kind, content) VALUES (?,?,?,?,?)",
              (time.time(), session, role, kind, str(content)))
    c.commit()


def tail(limit=50):
    """The most recent events, oldest-first (for audit / the overlay)."""
    c = _conn()
    rows = c.execute("SELECT ts, session, role, kind, content FROM events "
                     "ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    return [{"ts": r[0], "session": r[1], "role": r[2], "kind": r[3], "content": r[4]}
            for r in reversed(rows)]
