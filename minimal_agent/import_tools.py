"""Import the LA tool catalog into tool.db.

Reads every tools/<category>/<tool>.yaml from the LA project (each has id, tool, tags,
DESCRIPTION) and writes them into a single SQLite DB the worker can search by keyword
via sqlite3. Run once (or after LA's tools change):  python3 -m minimal_agent.import_tools

The LA tools dir is read from ma_config `tools.source` (no hardcoded path).
"""
import os
import sqlite3

import yaml

from . import config


def _db_path():
    p = config.abspath(config.get("tools", "db_path", "state/tool.db"), "state/tool.db")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def _source():
    return config.get("tools", "source", "")


def _iter_yamls(root):
    for dirpath, _, files in os.walk(root):
        for f in files:
            if f.endswith((".yaml", ".yml")):
                yield os.path.join(dirpath, f)


def run():
    root = _source()
    if not root or not os.path.isdir(root):
        return {"error": "tools.source not found: %r" % root}
    db = _db_path()
    if os.path.exists(db):
        os.remove(db)
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE tools ("
                 " id TEXT PRIMARY KEY, name TEXT, category TEXT, tags TEXT, description TEXT)")
    rows = []
    for path in _iter_yamls(root):
        try:
            with open(path, encoding="utf-8") as fh:
                d = yaml.safe_load(fh) or {}
        except Exception:
            continue
        tid = d.get("id")
        if not tid:
            continue
        name = d.get("tool") or os.path.splitext(os.path.basename(path))[0]
        tags = d.get("tags") or []
        if isinstance(tags, list):
            tags = ",".join(str(t) for t in tags)
        desc = d.get("DESCRIPTION") or ""
        cat = os.path.basename(os.path.dirname(path))
        rows.append((str(tid), str(name), cat, str(tags), str(desc)))
    conn.executemany("INSERT OR REPLACE INTO tools (id,name,category,tags,description) "
                     "VALUES (?,?,?,?,?)", rows)
    conn.commit()
    n = conn.execute("SELECT count(*) FROM tools").fetchone()[0]
    cats = conn.execute("SELECT category,count(*) FROM tools GROUP BY category "
                        "ORDER BY 2 DESC").fetchall()
    conn.close()
    return {"tools": n, "categories": dict(cats)}


if __name__ == "__main__":
    print("imported tool.db:", run())
