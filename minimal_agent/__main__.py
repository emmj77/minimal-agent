"""CLI entry point:  python -m minimal_agent "your request" [--autonomous]

Runs one orchestrator turn. System 1 calibrates effort first (reranker only). With
--autonomous, a bounded continuation loop relaunches the model as long as worker todos
remain open (the watcher decides), up to the configured cap — the agent keeps working
instead of falling asleep after a premature answer.

Prints worker step events (UI lines) then the final answer.
"""
import sys

from . import config, rerank
from .roles import Orchestrator


def _continue_loop(orch, last_answer):
    cap = int(config.get("autonomy", "max_relaunches", 5))
    launches = 0
    from . import autonomy
    while launches < cap:
        cont, reason = autonomy.should_continue(last_answer)
        if not cont:
            break
        launches += 1
        orch.ui.append("[WATCHER] relaunch %d/%d — %s" % (launches, cap, reason))
        res = orch.turn_from(autonomy.CONTINUE_PROMPT)
        last_answer = res.get("text", "")
    return last_answer


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    autonomous = "--autonomous" in argv
    argv = [a for a in argv if a != "--autonomous"]
    text = " ".join(argv).strip()
    if not text:
        print('usage: python -m minimal_agent "<request>" [--autonomous]')
        return 2

    # System 1: calibrate effort before the generative call (cheap, reranker only)
    level = rerank.effort_of(text)

    orch = Orchestrator()
    orch.ui.append("[EFFORT] %s" % level)
    orch.say_user(text)
    result = orch.turn()
    last = result.get("text", "")

    if autonomous:
        last = _continue_loop(orch, last)

    for line in orch.ui:
        print("  " + line)
    print(last or "(pas de réponse)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
