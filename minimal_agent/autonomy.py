"""Autonomous watcher: the reranker wakes every N seconds, inspects whether the job is
really finished, and — if it is demonstrably unfinished and continuing is relevant —
relaunches the model so it keeps working. Goal: a fully autonomous agent that does not
fall asleep after a premature "final answer".

The decision is cheap and deterministic where it can be (open todos = unfinished), and
uses the reranker only for the judgement call ("is continuing still relevant?"). It
NEVER relaunches blindly: there must be a concrete, unfinished goal in the todo set, and
a hard cap (max_relaunches) stops runaway loops.
"""
import threading
import time

from . import config, db, rerank, todo

# What the watcher tells the model when it relaunches, to resume without re-explaining.
CONTINUE_PROMPT = ("Continuation automatique. Il reste des tâches non terminées "
                   "dans le lot. Reprends et termine-les, puis rends un rapport final.")


def _open_tasks():
    return [t for t in todo.all_tasks() if t.get("status") != "done"]


def should_continue(last_answer=""):
    """Pure decision (no side effects). Returns (bool, reason).

    The primary signal is DETERMINISTIC: any open (non-'done') todo means the job is
    unfinished, so the watcher continues. Absolute reranker scores on short pairs proved
    too noisy to act as an on/off veto (a covering answer can score negative), so the
    reranker is used only to RANK which open task to resume first — not to cancel work
    that the todo files still mark as open. That keeps the autonomous loop honest: it
    keeps going until the harness has actually seen every task marked done."""
    opens = _open_tasks()
    if not opens:
        return False, "no open todo: job is finished"
    # rank open tasks so the relaunch can focus on the most relevant one first
    titles = [str(t.get("title", "")) for t in opens]
    ranked = rerank.rerank((last_answer or "prochaine etape")[:200], titles)
    order = [opens[i]["title"] for i, _ in ranked] if ranked else titles
    return True, "%d open todo(s): continue (next: %s)" % (len(opens), order[0])


class Watcher:
    """Background thread. Each tick: decide, and if the callback is given and the decision
    is 'continue', call relaunch(CONTINUE_PROMPT). Counts launches against the cap."""

    def __init__(self, relaunch=None, on_event=None, session=None):
        self.relaunch = relaunch
        self.on_event = on_event or (lambda line: None)
        self.session = session
        self.running = False
        self.launches = 0
        self._stop = threading.Event()
        self._thread = None

    def _enabled(self):
        return bool(config.get("autonomy", "enabled", False))

    def _interval(self):
        return float(config.get("autonomy", "every_seconds", 300))

    def _cap(self):
        return int(config.get("autonomy", "max_relaunches", 5))

    def tick(self, last_answer=""):
        """One inspection. Returns (continued, reason)."""
        if self.launches >= self._cap():
            return False, "cap reached (%d)" % self._cap()
        cont, reason = should_continue(last_answer)
        if self.session:
            db.log_event(self.session, "watcher", "tick", reason)
        if cont and self.relaunch:
            self.launches += 1
            self.on_event("[WATCHER] relaunch %d/%d — %s" % (self.launches, self._cap(), reason))
            db.log_event(self.session, "watcher", "relaunch", reason)
            self.relaunch(CONTINUE_PROMPT)
            return True, reason
        return False, reason

    def start(self, last_answer_provider=None):
        if not self._enabled() or self._thread:
            return self
        self.running = True
        self._thread = threading.Thread(target=self._loop, args=(last_answer_provider,), daemon=True)
        self._thread.start()
        return self

    def _loop(self, last_answer_provider):
        while not self._stop.wait(self._interval()):
            if self.launches >= self._cap():
                self.on_event("[WATCHER] cap reached, stopping")
                break
            last = last_answer_provider() if last_answer_provider else ""
            self.tick(last or "")

    def stop(self):
        self._stop.set()
        self.running = False
