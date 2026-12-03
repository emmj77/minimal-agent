"""Seed rerank.db with the effort prototypes (the only kind effort_of() uses).

Each row is (kind, ref, text). Run once (or after editing):  python3 -m minimal_agent.seed
"""
from . import rerank

ROWS = [
    ("effort", "none",
     "simple greeting, thanks, yes/no, a single trivial lookup, smalltalk, no reasoning needed"),
    ("effort", "low",
     "one straightforward command or fact, a direct file listing, a simple read or status check"),
    ("effort", "medium",
     "several steps, a short script, editing a file with conditions, comparing a few options"),
    ("effort", "high",
     "complex multi-step planning, architecture, debugging a subtle bug, reasoning over many files, design decisions"),
]


def run():
    rerank.seed(ROWS)
    return {"effort": len(ROWS)}


if __name__ == "__main__":
    print("seeded rerank.db:", run())
