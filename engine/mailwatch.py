"""mailwatch — detect NEW unread mail between daemon polls.

Remembers the ids already seen (state/mail_seen.json) so the orchestrator is only
woken for genuinely new messages, never the same one twice. Pure stdlib; the actual
judgement of relevance is left to the orchestrator (the LLM), which is woken with the
fresh digest and decides whether to tell the human.
"""
import json
import os

from . import config


def _seen_path():
    return config.abspath("state/mail_seen.json", "state/mail_seen.json")


def _load_seen():
    try:
        with open(_seen_path()) as fh:
            return set(json.load(fh))
    except Exception:
        return set()


def _save_seen(ids):
    p = _seen_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(sorted(ids), fh)
    os.replace(tmp, p)


def new_mail(max_results=15):
    """Return (new_messages, first_run). Marks all current ids as seen.

    first_run=True the very first time (no baseline yet) -> caller should prime
    silently instead of notifying about the whole backlog.
    """
    from . import gmail, google_oauth as gauth
    if not gauth.available() or not gauth.access_token():
        return [], False
    msgs = gmail.list_unread(max_results=max_results)
    seen = _load_seen()
    first = not seen
    current = {m["id"] for m in msgs}
    fresh = [m for m in msgs if m["id"] not in seen]
    _save_seen(seen | current)
    return fresh, first
