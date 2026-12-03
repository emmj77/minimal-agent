"""Offline end-to-end test: fake model drives the real orchestrator->worker chain.

No network, no real LLM. Proves: todo_add, worker_todo_update interception (file moved
by the harness, UI line pushed, orchestrator NOT woken per step), shell execution,
batch-finished detection.
"""
import json
import os
import sys

sys.path.insert(0, ".")
from minimal_agent import roles, model, todo


# --- fake model: scripted responses per agent role ---
CALLS = {"n": 0}


def fake_chat(messages, tools=None, tool_choice=None, role="orchestrator"):
    sys_role = messages[0]["content"]
    last = messages[-1]
    if "orchestrator" in sys_role.lower():
        # round 1: author a task; round 2: delegate; then answer.
        if last["role"] == "user":
            return _tool_call("todo_add", {"title": "write test file", "note": "line OK"})
        if last["role"] == "tool" and "todo_worker_01" in last["content"]:
            return _tool_call("delegate", {"mission": "write la_workspace/test_ma.txt with OK"})
        return {"role": "assistant", "content": "Le worker a termine: fichier ecrit, todo valide."}
    else:
        # worker: mark todo doing, run shell, mark todo done, report.
        seq = [m for m in messages if m["role"] == "tool"]
        if last["role"] == "user":
            return _tool_call("worker_todo_update", {"number": 1, "status": "doing"})
        if len(seq) == 1:
            return _tool_call("shell", {"command": "mkdir -p la_workspace && echo OK > la_workspace/test_ma.txt && cat la_workspace/test_ma.txt"})
        if len(seq) == 2:
            return _tool_call("worker_todo_update", {"number": 1, "status": "done", "note": "file written"})
        return {"role": "assistant", "content": "Rapport: fichier ecrit, contenu OK."}


def _tool_call(name, args):
    CALLS["n"] += 1
    return {
        "role": "assistant", "content": "",
        "tool_calls": [{
            "id": "call_%d" % CALLS["n"],
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)},
        }],
    }


# clean slate
d = todo._dir()
for f in list(os.listdir(d)):
    if f.startswith("todo_worker_"):
        os.remove(os.path.join(d, f))

model.chat = fake_chat

orch = roles.Orchestrator(cwd=".")
orch.say_user("Cree un fichier de test avec un todo et dis-moi ce qui se passe.")
res = orch.turn()
print("ORCH ANSWER:", res["text"])
print("UI (step events, shown to human, no orchestrator wake):")
for line in res.get("ui", []):
    print("  " + line)
print("TRACE:")
for step in res["trace"]:
    print(" ", json.dumps(step, ensure_ascii=False)[:160])
print("BATCH FINISHED:", todo.batch_finished(), "| summary:", todo.summary())
