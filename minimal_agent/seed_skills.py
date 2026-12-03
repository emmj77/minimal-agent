"""Seed skill.db with short skills (<= ~10 lines each).

id, name, tags, body. The body is what a worker receives when a todo names this id.
Keep every body tight: no novels, just the moves that work.
"""
from . import skills

ROWS = [
    (1, "shell-basic", "shell,ls,cat,grep,find",
     "Navigate and inspect with plain shell.\n"
     "- ls -la DIR ; cat FILE ; grep -rn PATTERN DIR ; find DIR -name '*.ext'\n"
     "- Prefer one short command per step; read the real output before the next."),
    (2, "edit-file", "edit,write,patch",
     "Edit a text file safely.\n"
     "- Read it first: cat FILE.\n"
     "- Small change: use python3 or sed -i. Big rewrite: write full new content.\n"
     "- Never truncate a file you did not read; back up with cp FILE FILE.bak if unsure."),
    (3, "web-search", "web,search,fetch,research",
     "Find information on the web.\n"
     "- Search, then open the 2-3 best results and read them.\n"
     "- Quote sources with URLs. Do not invent facts: if unsure, say so."),
    (4, "download-file", "download,curl,wget",
     "Download a file from a URL.\n"
     "- curl -L -o OUT URL  (or wget -O OUT URL).\n"
     "- Verify size/type after: ls -l OUT ; file OUT."),
    (5, "disk-report", "disk,du,space",
     "Report disk usage.\n"
     "- df -h for filesystems ; du -sh DIR/* | sort -h for big folders.\n"
     "- Report the 5 biggest items, not every line."),
    (6, "process", "ps,kill,top",
     "Inspect and manage processes.\n"
     "- ps aux | grep NAME ; top -bn1 | head.\n"
     "- Kill only what you started: kill PID. Never kill blindly."),
    (7, "todo-drive", "todo,validate,trash",
     "Drive your task files.\n"
     "- Your todos are in state/workers/<you>/. Do them in number order.\n"
     "- Validate each: gio trash <path>/todo_worker_NN.yaml (never rm).\n"
     "- Done when no file remains; then report to the orchestrator."),
    (8, "report", "report,summary",
     "Write a final report.\n"
     "- State plainly: what you did, where the output is (absolute path), what remains.\n"
     "- Never claim success you did not verify with a real command."),
]


def run():
    skills.seed(ROWS)
    return len(ROWS)


if __name__ == "__main__":
    print("seeded skill.db:", run(), "skills")
