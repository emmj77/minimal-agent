"""CLI entry point:  python -m minimal_agent "your request"

Runs one orchestrator turn that may delegate to a worker. Prints the final answer.
Provider settings come from the environment (MA_BASE_URL, MA_API_KEY, MA_MODEL).
"""
import sys

from .roles import Orchestrator


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    text = " ".join(argv).strip()
    if not text:
        print("usage: python -m minimal_agent \"<request>\"")
        return 2
    orch = Orchestrator()
    orch.say_user(text)
    result = orch.turn()
    print(result["text"] or "(pas de réponse)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
