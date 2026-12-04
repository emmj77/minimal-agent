"""Tunnels — deterministic skill flows: a tiny state machine where each step offers ONLY its own
tools and only opens the next step when the proof is present in the tool result.

Definitions live in agent.db (table `tunnels`, like `skills`); the LIVE step of a running worker
lives in `tunnel_state` (worker -> tunnel -> at). No separate YAML convention.

    tunnels:        name, title, description, tags, steps_json = {n: {text, tools[], close[]}}
    tunnel_state:   worker, tunnel, at

A step advances only when: the tool belongs to the step, the tool result has status ok, and every
`close` word is present in the result text. Otherwise the tunnel refuses and stays put. The LLM
only picks what to run — the tunnel decides what is legal and what counts as done, at 0 token.
"""
import json
import re

from . import agentdb


def _steps_from_json(steps_json):
    try:
        raw = json.loads(steps_json or "{}")
    except Exception:
        return {}
    return {int(k): v for k, v in raw.items() if str(k).isdigit() and isinstance(v, dict)}


def _words(value):
    if isinstance(value, (list, tuple)):
        return [str(w).strip() for w in value if str(w).strip()]
    return [w.strip() for w in str(value or "").replace(",", " ").split() if w.strip()]


def define(name, title, description, tags, steps, escalate=False):
    """Create/overwrite a tunnel. `steps` = {n: {text, tools:[], close:[]}}.
    escalate=True: on an 'unclear' semantic judge, ask the LLM to break the tie (costs one call)."""
    ordered = {str(int(n)): {
        "text": str(v.get("text", "")).strip(),
        "tools": _words(v.get("tools")),
        "close": _words(v.get("close")),
    } for n, v in steps.items()}
    payload: dict = dict(ordered)
    payload["__escalate"] = bool(escalate)
    return agentdb.tunnel_put(name, title, description, tags, json.dumps(payload, ensure_ascii=False))


def escalate_of(name):
    row = agentdb.tunnel_get(name)
    if not row:
        return False
    try:
        return bool(json.loads(row["steps_json"] or "{}").get("__escalate"))
    except Exception:
        return False


def get(name):
    """The tunnel definition dict (with parsed steps), or None."""
    row = agentdb.tunnel_get(name)
    if not row:
        return None
    return {"name": row["name"], "title": row["title"], "description": row["description"],
            "tags": row["tags"], "steps": _steps_from_json(row["steps_json"])}


def all_tunnels():
    out = []
    for row in agentdb.tunnels_all():
        out.append({"name": row["name"], "title": row["title"], "description": row["description"],
                    "tags": row["tags"], "steps": _steps_from_json(row["steps_json"])})
    return out


def start(worker, name):
    """Bind a worker to a tunnel, at its first step. Returns the state dict."""
    tdef = get(name)
    if not tdef or not tdef["steps"]:
        return {"at": None, "done": True}
    first = min(tdef["steps"])
    agentdb.tunnel_state_set(worker, name, first)
    return _state(worker)


def reset(worker):
    st = agentdb.tunnel_state_get(worker)
    if not st:
        return {}
    return start(worker, st["tunnel"])


def _state(worker):
    """{tunnel, at, step_no, text, tools, close, done} for a worker's live tunnel."""
    st = agentdb.tunnel_state_get(worker)
    if not st:
        return {"tunnel": None, "at": None, "done": True, "tools": [], "close": [], "text": ""}
    tdef = get(st["tunnel"])
    steps = (tdef or {}).get("steps") or {}
    at = st["at"]
    if at is None or at not in steps:
        return {"tunnel": st["tunnel"], "at": "done", "done": True, "tools": [], "close": [], "text": ""}
    s = steps[at]
    return {"tunnel": st["tunnel"], "at": at, "step_no": at, "text": s.get("text", ""),
            "tools": _words(s.get("tools")), "close": _words(s.get("close")), "done": False}


def state(worker):
    return _state(worker)


def toolset(worker):
    """The ONLY tools the worker's current step allows — [] when done/none."""
    return _state(worker)["tools"]


# Semantic judge: does a tool result PROVE the step is done? Reranker, 0 token. Language-
# sensitive score -> decide on the top1-margin over two prototypes (never an absolute score).
_JUDGE_SAT = ("the step is satisfied: the tool ran successfully and its result proves the "
              "task of this step is done")
_JUDGE_UNSAT = ("the step is NOT satisfied: the tool failed, or its result does not prove the "
                "step is done, or it is empty, ambiguous or unrelated")


def _judge(step_text, result, tunnel_name=None):
    """'satisfied' | 'unsatisfied' | 'unclear' for `result` against `step_text`.
    On 'unclear', if the tunnel opted into escalation, one short LLM call breaks the tie."""
    from . import rerank
    query = "%s\n%s" % (step_text or "", (result or "")[:800])
    try:
        ranked = rerank.rerank(query, [_JUDGE_SAT, _JUDGE_UNSAT])
    except Exception:
        ranked = []
    verdict = "unclear"
    if len(ranked) >= 2:
        (i1, s1), (_i2, s2) = ranked[0], ranked[1]
        floor = 1.0                 # measured margins for clear cases are ~1.4-3.2
        if (s1 - s2) >= floor:
            verdict = "satisfied" if i1 == 0 else "unsatisfied"
    if verdict == "unclear" and tunnel_name and escalate_of(tunnel_name):
        return _judge_llm(step_text, result)
    return verdict


def _judge_llm(step_text, result):
    """Last-resort tie-break: one tiny 'yes/no' call to the worker model. 'unclear' on any failure."""
    try:
        from . import model
        q = [{"role": "system",
              "content": "Answer with ONE word: YES or NO. Does this tool result prove the step "
                         "is done? No explanation."},
             {"role": "user",
              "content": "STEP: %s\nRESULT:\n%s" % (step_text or "", (result or "")[:800])}]
        out = model.chat(q, role="worker", effort="none")
        txt = str(out.get("content") or out.get("text") or out) if isinstance(out, dict) else str(out)
        t = txt.strip().upper()
        if t.startswith("YES"):
            return "satisfied"
        if t.startswith("NO"):
            return "unsatisfied"
    except Exception:
        pass
    return "unclear"


def close(worker, tool, shape):
    """Try to close the current step on its proof. `shape` = {"status":..., "result":...}.
    Returns {"ok": True, "at": <next step or 'done'>} or {"ok": False, "refused": <reason>}."""
    st = _state(worker)
    if st["done"] or st["at"] in (None, "done"):
        return {"ok": False, "refused": "tunnel_done"}
    tdef = get(st["tunnel"])
    steps = (tdef or {}).get("steps") or {}
    step_no = st["step_no"]
    tool = str(tool)
    if st["tools"] and tool not in st["tools"]:
        return {"ok": False, "refused": "tool_not_of_step:%s@%s" % (tool, step_no)}
    if str((shape or {}).get("status", "ok")) not in ("ok", "success"):
        return {"ok": False, "refused": "proof_not_ok:%s" % step_no}
    result = str((shape or {}).get("result", ""))
    if st["close"]:
        # literal proof: at least ONE close token must appear in the result (OR, not AND).
        # A token prefixed 're:' is treated as a regex (e.g. 're:\d' = a number is present).
        def _hit(tok):
            if tok.startswith("re:"):
                try:
                    return re.search(tok[3:], result, re.I) is not None
                except re.error:
                    return tok[3:] in result
            return re.search(re.escape(tok), result, re.I) is not None
        if not any(_hit(t) for t in st["close"]):
            return {"ok": False, "refused": "proof_missing:%s:%s" % (step_no, st["close"][0])}
    else:
        # no literal proof defined -> semantic judge: does this result PROVE the step is done?
        verdict = _judge(st.get("text", ""), result, st.get("tunnel"))
        if verdict != "satisfied":
            return {"ok": False, "refused": "proof_unjudged:%s:%s" % (step_no, verdict)}
    after = [n for n in steps if n > step_no]
    nxt = min(after) if after else None
    agentdb.tunnel_state_set(worker, st["tunnel"], nxt if nxt is not None else -1)
    return {"ok": True, "at": str(nxt) if nxt is not None else "done", "done": nxt is None}


def block(worker):
    """Compact human-readable status for the prompt (the model's compass), or ''."""
    st = _state(worker)
    if st["done"] or not st.get("step_no"):
        return ""
    lines = ["TUNNEL %s — step %s%s" % (st["tunnel"], st["step_no"],
                                        ": " + st["text"] if st["text"] else "")]
    if st["tools"]:
        lines.append("  allowed tools (ONLY these): " + ", ".join(st["tools"]))
    if st["close"]:
        lines.append("  step closes only when the result contains: " + ", ".join(st["close"]))
    return "\n".join(lines)
