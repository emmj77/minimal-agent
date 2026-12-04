"""Offline event-loop test for the todo-file delegation model. No network, no real LLM.

Proves the CURRENT flow (post-fix):
  human -> orchestrator writes a task file (ABSOLUTE {todo_root} path) via terminal
        -> session spawns the worker from disk (tasks+skills injected)
        -> worker writes its deliverable, then RENAMES todo_->done_ (marks done)
        -> worker reports to orchestrator -> orchestrator answers human
  and: sweep_done() reaps the done_* file, and NO todo_ task is left (no grinding loop).

This is the regression guard for the bug where a worker could never complete a task
(gio trash is impossible under the landrun sandbox), causing an infinite re-wake.
"""
import json
import os
import sys

sys.path.insert(0, ".")
from engine import model, session, todo

ROOT = os.path.dirname(os.path.abspath(__file__))
TODO_ROOT = str(todo._root())
WDIR = os.path.join(TODO_ROOT, "worker_01")
DELIVERABLE = os.path.join(WDIR, "ok.txt")


def send(ch, text):
    return {"role": "assistant", "content": "",
            "tool_calls": [{"id": "c", "type": "function",
                            "function": {"name": "send_message",
                                         "arguments": json.dumps({"channel": ch, "text": text})}}]}


def fake_chat(messages, tools=None, tool_choice=None, role="orchestrator", model=None, effort=None):
    last = messages[-1]
    if role == "orchestrator":
        if "worker_01" in (last.get("content") or "") and "fini" in (last.get("content") or "").lower():
            return {"role": "assistant", "content": "Le worker a fini: rapport recu."}
        toolm = [m for m in messages if m.get("role") == "tool"]
        if not toolm:
            # write the task file at the ABSOLUTE todo_root (the fix: not cwd-relative)
            cmd = ("mkdir -p %s && "
                   "printf 'skill: 0\\ntitle: \"ecrire OK\"\\nstatus: todo\\n' "
                   "> %s/todo_worker_01.yaml" % (WDIR, WDIR))
            return send("terminal", cmd)
        return {"role": "assistant", "content": "Mission confiee au worker_01, j'attends."}
    else:  # worker_01
        toolm = [m for m in messages if m.get("role") == "tool"]
        if not toolm:
            return send("terminal", "echo OK > %s && cat %s" % (DELIVERABLE, DELIVERABLE))
        if todo.tasks("worker_01"):
            # mark done by RENAMING (gio trash is impossible under landrun; the harness reaps)
            return send("terminal",
                        "mv %s/todo_worker_01.yaml %s/done_worker_01.yaml" % (WDIR, WDIR))
        return send("orchestrator", "Fait: ok.txt contient OK, tache validee.")


model.chat = fake_chat


def fake_chat_stream(messages, tools=None, tool_choice=None, role="orchestrator", model=None, effort=None):
    """The orchestrator STREAMS via chat_stream (not chat). Mock it too, or the test hits
    the real LLM. We skip incremental text and emit the full message as a single 'done'."""
    msg = fake_chat(messages, tools=tools, tool_choice=tool_choice,
                    role=role, model=model, effort=effort)
    txt = msg.get("content") or ""
    if txt:
        yield ("text", txt)
    yield ("done", msg)


model.chat_stream = fake_chat_stream

# clean slate for this worker
if os.path.isdir(WDIR):
    for f in os.listdir(WDIR):
        p = os.path.join(WDIR, f)
        if os.path.isfile(p):
            os.remove(p)

s = session.Session()
s.user_says("Ecris OK dans un fichier via un worker, puis confirme.")
lines = s.run_until_idle()

left_todo = [t.get("title") for t in todo.tasks("worker_01")]     # todo_ only (done_ ignored)
swept = todo.sweep_done()                                        # reap done_*

print("LIGNES UTILISATEUR:")
for ln in lines:
    print("  [%s] %s" % (ln["from"], ln["text"]))
print("WORKERS:", list(s.workers))
print("FICHIER:", open(DELIVERABLE).read().strip() if os.path.exists(DELIVERABLE) else "ABSENT")
print("TACHES todo_ RESTANTES:", left_todo)
print("done_ RAMASSES:", len(swept))
s.close()

ok = (open(DELIVERABLE).read().strip() == "OK"
      if os.path.exists(DELIVERABLE) else False) and not left_todo and len(swept) >= 1
if os.path.exists(DELIVERABLE):
    os.remove(DELIVERABLE)
print("\nRESULT:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
