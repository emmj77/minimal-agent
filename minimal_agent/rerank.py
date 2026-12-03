"""System 1 — the one file that owns reranking: effort calibration, cascaded selection,
reflex actions, and the autonomous wake/continue decision.

It talks to two local llama.cpp servers (declared in config, never hardcoded):
  - reranker  POST /v1/rerank      {model, query, documents:[...]} -> scored list
  - embedder  POST /v1/embeddings  {model, input}                  -> vector

rerank.db (built by seed()) holds the effort prototypes only — each row is (kind, ref,
text). Tools live in tool.db and skills in skill.db; this module simply reranks whatever
candidate texts it is handed and returns the best indices.

Nothing here calls a generative model. It only decides, cheaply, on the CPU/GPU reranker.
"""
import json
import os
import sqlite3
import urllib.request

from . import config


# ── low-level HTTP ────────────────────────────────────────────────────────────
def _settings():
    return {
        "rerank_url": str(config.get("system1", "rerank_url", "")).rstrip("/"),
        "rerank_model": config.get("system1", "rerank_model", ""),
        "timeout": config.get("system1", "timeout", 30),
    }


def _post(url, body, timeout):
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def rerank(query, documents):
    """Return [(index, score)] sorted best-first. Empty if unavailable."""
    s = _settings()
    if not s["rerank_url"] or not documents:
        return []
    try:
        out = _post(s["rerank_url"] + "/rerank",
                    {"model": s["rerank_model"], "query": query, "documents": documents},
                    s["timeout"])
        res = [(int(r["index"]), float(r["relevance_score"])) for r in out.get("results", [])]
        return sorted(res, key=lambda x: x[1], reverse=True)
    except Exception:
        return []


# ── the schema DB ─────────────────────────────────────────────────────────────
def _db_path():
    p = config.abspath(config.get("system1", "db_path", "state/rerank.db"), "state/rerank.db")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def _conn():
    c = sqlite3.connect(_db_path())
    c.execute("CREATE TABLE IF NOT EXISTS items ("
              " id INTEGER PRIMARY KEY AUTOINCREMENT,"
              " kind TEXT NOT NULL, ref TEXT NOT NULL, text TEXT NOT NULL)")
    c.commit()
    return c


def seed(rows):
    """Replace all items of the given kinds with `rows` = [(kind, ref, text), ...]."""
    c = _conn()
    kinds = sorted({r[0] for r in rows})
    for k in kinds:
        c.execute("DELETE FROM items WHERE kind=?", (k,))
    c.executemany("INSERT INTO items (kind, ref, text) VALUES (?,?,?)", rows)
    c.commit()
    c.close()


def items(kind):
    c = _conn()
    rows = c.execute("SELECT ref, text FROM items WHERE kind=?", (kind,)).fetchall()
    c.close()
    return [{"ref": r[0], "text": r[1]} for r in rows]


# ── decisions ─────────────────────────────────────────────────────────────────
EFFORT_LEVELS = ["none", "low", "medium", "high"]


def effort_of(query, floor=None):
    """Calibrate the reasoning effort: rerank the query against the four effort
    prototypes, return the best level. Defaults to 'medium' if the reranker is down."""
    pool = items("effort")
    by_ref = {it["ref"]: it["text"] for it in pool}
    if not pool:
        return "medium"
    ranked = rerank(query, [by_ref[lv] for lv in EFFORT_LEVELS if lv in by_ref])
    order = [lv for lv in EFFORT_LEVELS if lv in by_ref]
    if not ranked:
        return "medium"
    best_i, best_score = ranked[0]
    level = order[best_i]
    if floor is not None and best_score < floor:
        return "medium"
    return level


def _top_indices(docs, query, n):
    """Best-first indices of the top-n `docs` vs `query`; first n if the reranker is down."""
    ranked = rerank(query, docs)
    return [i for i, _ in ranked[:n]] if ranked else list(range(min(n, len(docs))))


def pick_models(task, n=None):
    """Pick the top-N curated models most relevant to `task`, by reranking its tags.

    Returns [{id, provider, tags}], best-first. Small tasks (effort none/low) put the
    local model first. Falls back to the first N curated models if the reranker is down."""
    models = config.section("models") or []
    if not models:
        return []
    if n is None:
        n = int(config.get("limits", "models_top_n", 5))
    docs = [m.get("tags", "") or m.get("id", "") for m in models]
    picked = [models[i] for i in _top_indices(docs, task, n)]
    local_first = str(config.top("local_first_below_effort", "") or "").lower()
    if local_first and effort_rank(effort_of(task)) <= effort_rank(local_first):
        picked = sorted(picked, key=lambda m: 0 if m.get("provider") == "local" else 1)
    return picked


def effort_rank(level):
    order = {"none": 0, "low": 1, "medium": 2, "high": 3}
    return order.get(str(level).lower(), 2)


def pick_tools(task, n=None):
    """Propose the top-N tools from tool.db most relevant to `task`.

    Pre-filters the catalog by keyword (SQL LIKE) to a bounded candidate set, then reranks
    that subset by description. Returns [{id,name,category,description}], best-first."""
    if n is None:
        n = int(config.get("tools", "top_n", 8))
    db = config.abspath(config.get("tools", "db_path", "state/tool.db"), "state/tool.db")
    if not os.path.exists(db):
        return []
    nwords = int(config.get("limits", "rerank_words", 6))
    words = [w for w in "".join(c if c.isalnum() else " " for c in (task or "").lower()).split()
             if len(w) > 2][:nwords]
    conn = sqlite3.connect("file:%s?mode=ro" % db, uri=True)
    like = " or ".join("tags like ? or description like ? or name like ?" for _ in words) or "1"
    params = []
    for w in words:
        params += ["%" + w + "%"] * 3
    rows = conn.execute(
        "select id,name,category,tags,description from tools where %s limit 200" % like,
        params).fetchall()
    if not rows:                       # no keyword hit: fall back to a small sample
        rows = conn.execute("select id,name,category,tags,description from tools "
                            "order by category limit 200").fetchall()
    conn.close()
    if not rows:
        return []
    cut = int(config.get("limits", "rerank_doc_slice", 400))
    docs = [("%s %s %s" % (r[1], r[3], r[4]))[:cut] for r in rows]
    picked = [{"id": rows[i][0], "name": rows[i][1], "category": rows[i][2],
               "description": rows[i][4]} for i in _top_indices(docs, task, n)]
    return picked


def pick_skills(task, allowed_ids=None, n=None):
    """Propose the top-N skills most relevant to `task`, from agent.db.

    allowed_ids (list) restricts the candidate set to the active project's skills; None = all.
    Returns [{id,title,description,tags}], best-first. If no task, returns a compact sample."""
    if n is None:
        n = int(config.get("skills", "top_n", 20))
    from . import agentdb
    pool = agentdb.skills_all()
    if allowed_ids:
        allow = {int(i) for i in allowed_ids}
        pool = [s for s in pool if s["id"] in allow]
    if not pool:
        return []
    if not task:
        return pool[:n]
    cut = int(config.get("limits", "rerank_doc_slice", 400))
    docs = [("%s %s %s" % (s["title"], s["tags"] or "", s["description"] or ""))[:cut]
            for s in pool]
    idx = _top_indices(docs, task, n)
    return [{"id": pool[i]["id"], "title": pool[i]["title"],
             "description": pool[i]["description"], "tags": pool[i]["tags"]} for i in idx]


# ── terminal return filter (the reranker triages command output) ──────────────
ERROR_HINTS = ("error", "erreur", "denied", "refusé", "refused", "not found",
               "no such", "cannot", "impossible", "failed", "échec", "traceback",
               "permission", "fatal", "panic", "warning", "avertissement")


def filter_output(command, output):
    """Triage a multi-line command output before it reaches the model.

    If the output has more than `min_lines` lines, rerank each line against the command
    and keep the top-K most relevant, ALWAYS keeping error-looking lines. Returns
    (text, kept, total). If reranking is off/unavailable or the output is short, returns
    it unchanged (kept == total)."""
    if not config.get("system1", "rerank_terminal", False):
        return output, 0, 0
    lines = [ln for ln in output.splitlines() if ln.strip()]
    min_lines = int(config.get("system1", "rerank_min_lines", 15))
    if len(lines) <= min_lines:
        return output, len(lines), len(lines)
    top_k = int(config.get("system1", "rerank_top_k", 10))
    ranked = rerank(command, lines)
    if not ranked:
        return output, len(lines), len(lines)       # reranker down: pass through
    keep_idx = {i for i, _ in ranked[:top_k]}
    err_idx = {i for i, ln in enumerate(lines) if any(h in ln.lower() for h in ERROR_HINTS)}
    keep_idx |= err_idx
    kept_lines = [lines[i] for i in sorted(keep_idx)]
    note = "\n[... %d/%d lignes gardées (rerank top-%d + erreurs)]" % (
        len(kept_lines), len(lines), top_k)
    return "\n".join(kept_lines) + note, len(kept_lines), len(lines)
