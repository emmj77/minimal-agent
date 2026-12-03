"""Autonomous continuation decision (pure, no side effects, no thread).

The daemon/session calls should_continue() on its own cadence: if worker todos remain
open, the job is unfinished and the model should be re-woken. The reranker only RANKS
which open task to resume first — it never vetoes work the todo files still mark open
(absolute short-pair scores proved too noisy to act as an on/off switch).
"""
from . import config, rerank, todo

CONTINUE_PROMPT = ("Continuation automatique. Il reste des tâches non terminées "
                   "dans le lot. Reprends et termine-les, puis rends un rapport final.")


def should_continue(last_answer=""):
    """Returns (bool, reason). Continues while any todo is not done."""
    opens = [t for t in todo.all_tasks() if t.get("status") != "done"]
    if not opens:
        return False, "no open todo: job is finished"
    titles = [str(t.get("title", "")) for t in opens]
    ranked = rerank.rerank((last_answer or "prochaine etape")[:200], titles)
    nxt = opens[ranked[0][0]]["title"] if ranked else titles[0]
    return True, "%d open todo(s): continue (next: %s)" % (len(opens), nxt)


def max_relaunches():
    return int(config.get("autonomy", "max_relaunches", 5))
