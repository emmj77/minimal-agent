"""Seed the System-1 schema DB (rerank.db) with everything injectable.

Each row is (kind, ref, text). The reranker scores an incoming query against these texts.
Kinds used by the harness:
  effort — the four reasoning-level prototypes (calibration)
  tool   — selectable verbs/tools (selection before injecting a toolset)
  skill  — micro-skills / composable bricks (fn_*)
  reflex — whitelisted, safe, deterministic actions runnable WITHOUT the LLM

Run once (or after editing):  python3 -m minimal_agent.seed
"""
from . import rerank

ROWS = [
    # ── effort: four prototypes describing how hard a request is ──
    ("effort", "none",
     "simple greeting, thanks, yes/no, a single trivial lookup, smalltalk, no reasoning needed"),
    ("effort", "low",
     "one straightforward command or fact, a direct file listing, a simple read or status check"),
    ("effort", "medium",
     "several steps, a short script, editing a file with conditions, comparing a few options"),
    ("effort", "high",
     "complex multi-step planning, architecture, debugging a subtle bug, reasoning over many files, design decisions"),

    # ── tool: verbs the system can inject / prefer ──
    ("tool", "shell", "run a shell command, execute a program, capture its output and exit code"),
    ("tool", "recall", "look up past events of this session from the log, search history"),
    ("tool", "delegate", "hand a technical mission to a worker that runs the shell"),
    ("tool", "todo_add", "create a worker task file to plan a multi-step job"),
    ("tool", "worker_todo_update", "mark progress on a worker task, done or doing"),

    # ── skill: composable micro-bricks ──
    ("skill", "fn_list_dir", "list the contents of a directory"),
    ("skill", "fn_find", "find files by name or pattern under a path"),
    ("skill", "fn_grep", "search text inside files for a pattern"),
    ("skill", "fn_read", "read a file and show its content"),
    ("skill", "fn_tail", "show the last lines of a log or file"),
    ("skill", "fn_write", "write or overwrite a file with given content"),
    ("skill", "fn_mkdir", "create a directory and its parents"),

    # ── reflex: safe, deterministic, whitelisted actions (no LLM) ──
    ("reflex", "ls", "show what is in a folder, list directory contents"),
    ("reflex", "exists", "check whether a path exists"),
    ("reflex", "tail", "watch the end of a log file"),
    ("reflex", "grep", "search the contents of local files for a word or pattern"),
    ("reflex", "mkdir", "create a new folder"),
    ("reflex", "open", "open a file or a local application, show something on the screen"),
    ("reflex", "vram", "check available GPU VRAM and RAM before loading a local model"),
]


def run():
    rerank.seed(ROWS)
    counts = {}
    for kind, _, _ in ROWS:
        counts[kind] = counts.get(kind, 0) + 1
    return counts


if __name__ == "__main__":
    print("seeded rerank.db:", run())
