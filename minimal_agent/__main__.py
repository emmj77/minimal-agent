"""CLI entry point:  python -m minimal_agent "your request"

Runs the event-driven session: the human's message wakes the orchestrator, which may type
in the terminal and/or delegate to workers; worker reports wake the orchestrator back;
until every inbox is quiet. System 1 calibrates effort first (reranker only).

Prints what was said to the human.
"""
import sys

from . import rerank
from .session import Session


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    text = " ".join(argv).strip()
    if not text:
        print('usage: python -m minimal_agent "<request>"')
        return 2

    level = rerank.effort_of(text)
    print("  [EFFORT] %s" % level)

    s = Session(effort=level, task=text)
    s.user_says(text)
    lines = s.run_until_idle()
    for ln in lines:
        print("  [%s] %s" % (ln["from"], ln["text"]))
    if not lines:
        print("  (pas de réponse)")
    s.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
