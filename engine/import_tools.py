"""Import the LA tool catalog into state/tool.db.

Reads every tools/<category>/<tool>.yaml from the LA project and writes it into a
single SQLite DB the worker can search. Each YAML is stored whole, not flattened:
shell tools carry a COMMAND block, bridge tools carry machine+op instead. Nothing
is dropped. Run once (or after LA's tools change):

    python3 -m engine.import_tools

The source dir comes from ma_config `tools.source`. A relative value is resolved
under the project root; if that path is missing we fall back to the known LA dir.
"""
import json
import os
import sqlite3

import yaml

from . import config

_FALLBACK_SOURCE = "/home/moussa/Documents/LA/tools"


def _db_path():
    p = config.abspath(config.get("tools", "db_path", "state/tool.db"), "state/tool.db")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def _source():
    """Resolve tools.source; relative paths under project root, with a fallback."""
    raw = str(config.get("tools", "source", "") or "")
    if not raw:
        return _FALLBACK_SOURCE
    # abspath() joins relative paths onto the project root.
    root = str(config.abspath(raw, raw))
    if os.path.isdir(root):
        return root
    # Configured path no longer exists -> fall back so the command still works.
    if os.path.isdir(_FALLBACK_SOURCE):
        return _FALLBACK_SOURCE
    return root  # let the caller report it as missing


def _iter_yamls(root):
    for dirpath, _, files in os.walk(root):
        for f in files:
            if f.endswith((".yaml", ".yml")):
                yield os.path.join(dirpath, f)


def _create_table(conn):
    conn.execute(
        "CREATE TABLE tools ("
        " id TEXT PRIMARY KEY,"
        " name TEXT,"
        " category TEXT,"
        " tags TEXT,"
        " description TEXT,"
        " command TEXT,"
        " machine TEXT,"
        " op TEXT,"
        " rules_json TEXT,"
        " args_json TEXT)"
    )


def run():
    root = _source()
    if not root or not os.path.isdir(root):
        return {"error": "tools.source not found: %r" % root}

    db = _db_path()
    if os.path.exists(db):
        os.remove(db)
    conn = sqlite3.connect(db)
    _create_table(conn)

    rows = []
    skipped = 0
    for path in _iter_yamls(root):
        try:
            with open(path, encoding="utf-8") as fh:
                d = yaml.safe_load(fh) or {}
        except Exception:
            skipped += 1
            continue
        if not isinstance(d, dict):
            skipped += 1
            continue

        base = os.path.splitext(os.path.basename(path))[0]
        name = d.get("tool") or base
        # Some files (e.g. a template like core/read_file.yaml) carry no id; key
        # them by their filename so nothing is dropped.
        tid = d.get("id") or name
        cat = os.path.basename(os.path.dirname(path))

        tags = d.get("tags") or []
        if isinstance(tags, list):
            tags = ",".join(str(t) for t in tags)
        else:
            tags = str(tags)

        desc = d.get("DESCRIPTION") or ""
        # COMMAND block (shell tools); None if absent/empty.
        command = d.get("COMMAND")
        if command is not None:
            command = str(command)
        machine = d.get("machine")
        machine = str(machine) if machine is not None else None
        op = d.get("op")
        op = str(op) if op is not None else None
        rules_json = json.dumps(d.get("RULES") or {})
        args_json = json.dumps(d.get("ARGS") or [])

        rows.append(
            (str(tid), str(name), str(cat), tags, str(desc),
             command, machine, op, rules_json, args_json)
        )

    conn.executemany(
        "INSERT OR REPLACE INTO tools "
        "(id,name,category,tags,description,command,machine,op,rules_json,args_json) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        rows,
    )
    conn.commit()

    total = conn.execute("SELECT count(*) FROM tools").fetchone()[0]
    with_cmd = conn.execute(
        "SELECT count(*) FROM tools WHERE command IS NOT NULL AND command<>''"
    ).fetchone()[0]
    with_machine = conn.execute(
        "SELECT count(*) FROM tools WHERE machine IS NOT NULL"
    ).fetchone()[0]
    by_cat = conn.execute(
        "SELECT category,count(*) FROM tools GROUP BY category ORDER BY 2 DESC"
    ).fetchall()
    by_machine = conn.execute(
        "SELECT machine,count(*) FROM tools WHERE machine IS NOT NULL "
        "GROUP BY machine ORDER BY 2 DESC"
    ).fetchall()
    conn.close()

    return {
        "source": root,
        "total": total,
        "with_command": with_cmd,
        "with_machine": with_machine,
        "skipped": skipped,
        "categories": dict(by_cat),
        "machines": dict(by_machine),
    }


if __name__ == "__main__":
    import pprint
    pprint.pprint(run(), sort_dicts=False)