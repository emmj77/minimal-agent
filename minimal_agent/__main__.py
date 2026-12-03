"""CLI entry point:  python -m minimal_agent "your request"

Runs one orchestrator turn that may delegate to a worker. Prints the worker's step
progress (UI lines, shown live) then the final answer. Settings come from ma_config.yaml.
"""
import sys

from .roles import Orchestrator


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    text = " ".join(argv).strip()
    if not text:
        print('usage: python -m minimal_agent "<request>"')
        return 2
    orch = Orchestrator()
    orch.say_user(text)
    result = orch.turn()
    for line in result.get("ui", []):
        print("  " + line)
    print(result["text"] or "(pas de réponse)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
