"""System 1 — the one file that owns reranking: effort calibration, cascaded selection,
reflex actions, and the autonomous wake/continue decision.

It talks to two local llama.cpp servers (declared in config, never hardcoded):
  - reranker  POST /v1/rerank      {model, query, documents:[...]} -> scored list
  - embedder  POST /v1/embeddings  {model, input}                  -> vector

The schemas of everything injectable live in a SQLite DB (rerank.db, built by seed()):
each row is (kind, ref, text) — kind in effort|tool|skill|reflex. Selection = score the
incoming query against the candidate texts of one kind, keep the relevant ones.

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
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = config.get("system1", "db_path", "state/rerank.db")
    if not os.path.isabs(p):
        p = os.path.join(root, p)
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
def select(query, kind, top_k=5, floor=None):
    """Cascade step: score the query against every item of `kind`, return the Top-K
    refs whose score clears `floor` (absolute relevance), best-first. Falls back to the
    first `top_k` refs (unranked) if the reranker is unavailable."""
    pool = items(kind)
    if not pool:
        return []
    docs = [it["text"] for it in pool]
    ranked = rerank(query, docs)
    if not ranked:
        return [it["ref"] for it in pool[:top_k]]
    if floor is None:
        floor = float(config.get("system1", "floor_" + kind, -1e9))
    picked = [(pool[i]["ref"], score) for i, score in ranked if score >= floor]
    return picked[:top_k]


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


def is_relevant(query, doc, floor=None):
    """Single-pair relevance test (used by the wake/continue watcher)."""
    if floor is None:
        floor = float(config.get("system1", "floor_wake", 0.0))
    ranked = rerank(query, [doc])
    if not ranked:
        return None                     # unknown (reranker down) — caller decides
    return ranked[0][1] >= floor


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
