"""System 1 — the one file that owns reranking: effort calibration, cascaded selection,
reflex actions, and the autonomous wake/continue decision.

It talks to two local llama.cpp servers (declared in config, never hardcoded):
  - reranker  POST /v1/rerank      {model, query, documents:[...]} -> scored list
  - embedder  POST /v1/embeddings  {model, input}                  -> vector

rerank.db (built by seed()) holds the effort prototypes only — each row is (kind, ref,
text). Tools live in tool.db and skills in agent.db; this module simply reranks whatever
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


def passages(query, text, max_chunks=None, chunk_lines=14, overlap=4, top=3, max_chars=1200):
    """Locate the most relevant PASSAGES of a big text for `query`, instead of injecting the
    whole file. Splits into overlapping line-windows (kept under `max_chars` — the reranker
    rejects oversized documents), reranks them, and returns the top windows re-joined with their
    real line numbers: 'L120-133\\n<lines>'. 0 token (reranker local). Falls back to the text
    unchanged if the reranker is down or the text is already small."""
    lines = (text or "").splitlines()
    if len(lines) <= chunk_lines:
        return text or ""
    step = max(1, chunk_lines - overlap)
    chunks, starts = [], []
    for s in range(0, len(lines), step):
        win = lines[s:s + chunk_lines]
        if not win:
            break
        block = "\n".join(win)
        # the reranker drops documents over ~1.2k chars -> skip/trim oversized windows
        if len(block) > max_chars:
            block = block[:max_chars]
        chunks.append(block)
        starts.append(s)
        if max_chunks and len(chunks) >= max_chunks:
            break
    if len(chunks) <= 1:
        return text
    ranked = rerank(query, chunks)
    if not ranked:
        return text[:max_chars * top]          # reranker down: head fallback, still bounded
    picked = sorted(i for i, _ in ranked[:top])
    out = []
    for i in picked:
        s = starts[i]
        e = min(s + chunk_lines, len(lines))
        out.append("L%d-%d\n%s" % (s + 1, e, chunks[i]))
    return "\n...\n".join(out)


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


def _jq_compact(output):
    """Deterministic pre-pass BEFORE the reranker (0 token, unlike any model call).

    If the whole output parses as JSON, re-emit it compact (jq -c when available, else
    json.dumps). This strips indentation/pretty whitespace — a small but free win — and
    hands the reranker a dense one-line form. NEVER filters data itself: targeted field
    selection needs per-command knowledge, so we only shrink the representation, never drop
    real content. Returns the compacted text (or the input unchanged when it is not JSON or
    jq is missing)."""
    text = (output or "").strip()
    if not text or text[0] not in "[{":
        return output
    try:
        data = json.loads(text)
    except Exception:
        return output                       # not clean JSON -> leave it alone
    try:
        import shutil
        import subprocess
        jq = shutil.which("jq")
        if jq:
            p = subprocess.run([jq, "-c", "."], input=text, capture_output=True,
                               text=True, timeout=4)
            if p.returncode == 0 and p.stdout.strip():
                return p.stdout.strip()
    except Exception:
        pass
    try:                                    # jq absent/failed: pure-Python fallback
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    except Exception:
        return output


def filter_output(command, output):
    """Triage a multi-line command output before it reaches the model.

    Pipeline (user spec): jq-compact (deterministic, free) -> reranker (semantic) -> agent.
    jq only shrinks the REPRESENTATION of JSON (compaction); the reranker then keeps the
    top-K most relevant lines. Triggers when the output is EITHER longer than `min_lines`
    lines OR larger than `min_chars` characters. Returns (text, kept, total). If reranking
    is off/unavailable or the output is genuinely small, returns it unchanged."""
    if not config.get("system1", "rerank_terminal", False):
        return output, 0, 0
    # 1) free deterministic compaction of JSON before any model touches it
    if config.get("system1", "jq_compact", True):
        compact = _jq_compact(output)
        if compact is not output and len(compact) < len(output):
            output = compact
    lines = [ln for ln in output.splitlines() if ln.strip()]
    min_lines = int(config.get("system1", "rerank_min_lines", 15))
    min_chars = int(config.get("system1", "rerank_min_chars", 1200))
    if len(lines) <= min_lines and len(output) <= min_chars:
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


# ── reflex bypass: answer a few known status questions locally, without the LLM ─
# Measured on bge-reranker-v2-m3 (raw logits): score is language-sensitive, so we
# gate on the top1-margin over the second prototype, never on an absolute score.
# The margin only means something when the reranker looks at THIS small prototype
# set, so the flow is: guard -> rerank the prototypes -> margin check -> build answer.
# Everything that is not a clean status question falls through to the LLM (fail-open).

# Prototypes: (action, text seen by the reranker). Order defines index mapping.
REFLEX = [
    ("heure", "l'heure qu'il est maintenant, le temps present, quelle heure"),
    ("date", "la date d'aujourd'hui, quel jour on est, la date du calendrier, aujourd'hui nous sommes"),
    ("ram", "la memoire vive RAM utilisee et libre, combien de RAM"),
    ("disque", "l'espace disque dur, la place libre et utilisee sur le disque"),
    ("serveurs", "l'etat des serveurs locaux, les services qui tournent, up ou down"),
    ("projet", "le nom du projet actif en cours, sur quel projet je travaille"),
]
# A real status question contains one of these words ...
_QWORDS = ("combien", "quelle", "quel", "quels", "quelles", "est-ce", "est ce", "il reste",
           "y a", "tourne", "tournent", "etat", "état", "statut", "c est quoi", "c'est quoi",
           "libre", "libres", "dispo", "disponible")
# ... and NO action/imperative verb (a command must never be answered as a question).
_AVERBS = ("mets", "met ", "maj", "mise a jour", "mettre", "change", "calcule", "supprime",
           "relance", "lance", "demarre", "arrete", "stop", "start", "ouvre", "écris", "ecris",
           "envoie", "fais", "ajoute", "modifie", "active", "desactive", "redemarre", "kill",
           "avance", "continue", "affiche", "donne ", "montre", "liste", "cherche", "génère",
           "genere", "crée", "cree", "construis", "installe", "configure", "paramètre",
           "parametre", "efface", "nettoie", "vide", "exporte", "importe", "copie", "deplace",
           "renomme", "note", "resume", "résume", "explique", "raconte", "traduis")


def _looks_status_question(query):
    q = " " + (query or "").lower() + " "
    if not any(w in q for w in _QWORDS):
        return False
    if any((" " + v) in q for v in _AVERBS):
        return False
    return True


def _reflex_answer(action):
    """Build the current answer for a reflex action, fresh, locally. '' on failure."""
    import time as _t
    try:
        if action == "heure":
            return "Il est %s." % _t.strftime("%H:%M")
        if action == "date":
            jours = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
            mois = ["janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout",
                    "septembre", "octobre", "novembre", "decembre"]
            n = _t.localtime()
            return "Nous sommes le %s %d %s." % (jours[n.tm_wday], n.tm_mday, mois[n.tm_mon - 1])
        if action == "ram":
            from . import stats
            info = stats.system_info()
            tot, avail = info.get("ram_total_mb"), info.get("ram_avail_mb")
            if tot and avail is not None:
                return "RAM : %.1f Go libres sur %.1f Go." % (avail / 1024.0, tot / 1024.0)
            return ""
        if action == "disque":
            from . import stats
            info = stats.system_info()
            free = info.get("disk_free_gb")
            if free is not None:
                return "Il reste %.1f Go libres sur le disque." % free
            return ""
        if action == "serveurs":
            from . import stats, config as _cfg
            lst = _cfg.get("servers", "liste", []) or []
            up, down = [], []
            for s in lst:
                nm = s.get("name", "?")
                ok = False
                if s.get("port"):
                    ok = stats.port_up(s.get("port"))
                elif s.get("proc"):
                    ok = stats.proc_up(s.get("proc"))
                elif s.get("unit"):
                    ok = stats.unit_up(s.get("unit"))
                elif s.get("bin"):
                    ok = stats.bin_up(s.get("bin"))
                (up if ok else down).append(nm)
            if not lst:
                return "Aucun serveur configure."
            parts = []
            if up:
                parts.append("en marche : " + ", ".join(up))
            if down:
                parts.append("a l'arret : " + ", ".join(down))
            return "Serveurs — " + " ; ".join(parts) + "."
        if action == "projet":
            from . import project as _proj
            p = _proj.active()
            if p and p.get("name"):
                return "Projet actif : %s." % p["name"]
            return "Aucun projet actif."
    except Exception:
        return ""
    return ""


def reflex(query, floor=None):
    """Try to answer `query` locally as a known status question, without the LLM.

    Returns the answer string if the query is a clean status question that the
    reranker maps to one prototype with a clear margin; otherwise '' (caller then
    goes to the LLM). Guards: question-form only (never an action command), and the
    measured margin threshold. This is the only true "no-LLM" path in this harness,
    because tool.db entries are descriptive (the LLM, not the reranker, executes)."""
    if not _looks_status_question(query):
        return ""
    if floor is None:
        floor = float(config.get("system1", "reflex_floor", 3.0))
    labels = [a for a, _ in REFLEX]
    ranked = rerank(query, [t for _, t in REFLEX])
    if len(ranked) < 2:
        return ""
    (i1, s1), (i2, s2) = ranked[0], ranked[1]
    if (s1 - s2) < floor:
        return ""                         # ambiguous -> let the LLM decide
    return _reflex_answer(labels[i1])
