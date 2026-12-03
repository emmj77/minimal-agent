"""skills catalog — now stored in agent.db (see agentdb.py). Thin facade kept for callers.

Each skill: id, title, description, tags, body. The body is what the worker is taught when a
todo names the skill id. for_ids([2,5]) -> the bodies joined, ready to inject.
"""
from . import agentdb


def all_skills():
    return agentdb.skills_all()


def catalog(only_ids=None):
    """Compact one-line-per-skill listing for the orchestrator's context. If only_ids is given
    (e.g. the loaded project restricts the set), list only those."""
    allowed = None if only_ids is None else {int(i) for i in only_ids}
    lines = []
    for s in all_skills():
        if allowed is not None and s["id"] not in allowed:
            continue
        lines.append("#%d %s [%s]: %s" % (s["id"], s["title"], s["tags"] or "",
                                          s["description"] or ""))
    return "\n".join(lines)


def for_ids(ids):
    """The bodies of the given skill ids, joined, ready to inject in a worker context."""
    if not ids:
        return ""
    parts = []
    for s in agentdb.skills_for_ids(ids):
        parts.append("### skill #%d %s\n%s" % (s["id"], s["title"], s["body"]))
    return "\n\n".join(parts)


def seed(rows):
    """rows = [(id, title, description, tags, body), ...]. Replaces the whole catalog."""
    agentdb.skills_seed(rows)
