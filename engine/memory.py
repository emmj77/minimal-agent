"""Rolling memory: a flat markdown file of one-line recaps, injected into the orchestrator.

The orchestrator cannot keep its whole history (context would explode). Instead, on each
key message (human or worker report) a small model writes a ONE-line recap; the harness
appends it at the bottom and drops the oldest line at the top beyond `max_lines`. The
file is read back and injected as the orchestrator's running context ({memory}).
"""
import os

from . import config, model

_SUMMARY_SYS = ("Resume en UNE seule ligne courte (max 20 mots), en francais, ce qui vient "
                "de se passer. Pas de bavardage, pas de repetition, pas de prefixes.")


def _path():
    p = config.abspath(config.get("memory", "path", "state/memory.md"), "state/memory.md")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def _max_lines():
    return int(config.get("memory", "max_lines", 50))


def read():
    """The current memory file content (for injection). Empty string if none."""
    p = _path()
    if not os.path.exists(p):
        return ""
    with open(p, encoding="utf-8") as fh:
        return fh.read().strip()


def _summary_of(text):
    """One-line recap via the summarizer role (LFM3 -> flash -> gemma)."""
    try:
        msg = model.chat([{"role": "system", "content": _SUMMARY_SYS},
                          {"role": "user", "content": text}], role="summarizer")
        line = (msg.get("content") or "").strip()
        line = line.split("<")[0].split("\n")[0].strip()   # first line, strip LFM3 artifacts
        return line
    except Exception:
        return ""


def add_note(text, who="agent"):
    """Append a sticky note the model wrote ITSELF (no summarizer call). The model decides
    what is worth keeping because it knows its own history won't survive. One line, deduped
    against the last note; keeps the last N. This is the deliberate counterpart of add()."""
    if not text or not text.strip():
        return False
    line = " ".join(text.strip().split())          # collapse newlines -> single line
    if len(line) > 240:
        line = line[:237] + "..."
    entry = "- [%s] %s" % (who, line)
    p = _path()
    lines = []
    if os.path.exists(p):
        with open(p, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln.strip()]
    if lines and lines[-1].endswith(line):
        return False                                # same note repeated -> skip
    lines.append(entry)
    lines = lines[-_max_lines():]
    with open(p, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return True


def add(text, who="orchestrator"):
    """Summarise `text` to one line and append it to the rolling window (drop top beyond max)."""
    if not text or not text.strip():
        return
    line = _summary_of(text)
    if not line:
        return
    entry = "- [%s] %s" % (who, line)
    p = _path()
    lines = []
    if os.path.exists(p):
        with open(p, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln.strip()]
    lines.append(entry)
    lines = lines[-_max_lines():]          # keep the last N
    with open(p, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
