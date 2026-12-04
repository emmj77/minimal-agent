"""gmail — thin Gmail REST client (pure stdlib) on top of google_oauth.

The orchestrator asks: "what is new/important in the mailbox?" Tools return plain
dicts so they can be fed to the reranker and shown in chat. No heavy SDK.
"""
import json
import urllib.error
import urllib.parse
import urllib.request

from . import google_oauth as auth

BASE = "https://gmail.googleapis.com/gmail/v1/users/me"


def _call(path, method="GET", body=None):
    tok = auth.access_token()
    if not tok:
        raise RuntimeError("Gmail non autorise: lance engine.google_oauth authorize first")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Authorization": "Bearer " + tok,
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read().decode()
        return json.loads(raw) if raw else {}


def _headers(d):
    return {h["name"].lower(): h["value"]
            for h in d.get("payload", {}).get("headers", [])}


def _clean(s):
    """Gmail returns HTML-escaped text; decode entities for display."""
    import html
    return html.unescape(s or "")


def profile():
    return _call("/profile")


def list_unread(max_results=15, query="is:unread"):
    """Return recent unread messages as compact dicts (id, from, subject, date, snippet)."""
    lst = _call("/messages?" + urllib.parse.urlencode({"maxResults": max_results, "q": query}))
    out = []
    for m in lst.get("messages", []) or []:
        meta = _call("/messages/%s?format=metadata&metadataHeaders=From&metadataHeaders=Subject&metadataHeaders=Date"
                     % m["id"])
        h = _headers(meta)
        out.append({
            "id": m["id"],
            "thread": m.get("threadId"),
            "from": _clean(h.get("from", "")),
            "subject": _clean(h.get("subject", "(sans sujet)")),
            "date": h.get("date", ""),
            "snippet": _clean((meta.get("snippet") or "")[:180]),
            "unread": "UNREAD" in (meta.get("labelIds") or []),
        })
    return out


def mark_read(msg_id):
    return _call("/messages/%s/modify" % msg_id, method="POST",
                 body={"removeLabelIds": ["UNREAD"]})


def get_body(msg_id):
    """Return the best-effort plain-text body of a message (first text/plain part)."""
    import base64
    d = _call("/messages/%s?format=full" % msg_id)

    def walk(part):
        if part.get("mimeType") == "text/plain" and part.get("body", {}).get("data"):
            return base64.urlsafe_b64decode(part["body"]["data"]).decode("utf-8", "replace")
        for p in part.get("parts", []) or []:
            t = walk(p)
            if t:
                return t
        return ""

    return walk(d.get("payload", {}))


def digest(query="is:unread", max_results=15):
    """One structured digest for the orchestrator: who wrote, subject, one-line gist."""
    items = list_unread(max_results=max_results, query=query)
    return {
        "count": len(items),
        "messages": items,
        "plain": "\n".join("- %s | %s" % (m["from"], m["subject"]) for m in items) or "(aucun)",
    }


if __name__ == "__main__":
    print(json.dumps(digest(), ensure_ascii=False, indent=2)[:1200])
