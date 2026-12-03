"""Offline event-loop test for the todo-file delegation model. No network, no real LLM.

Flow proven: human -> orchestrator writes a task file via terminal -> session spawns the
worker from disk (tasks+skills injected) -> worker runs commands + gio trash the task ->
reports to orchestrator -> orchestrator answers human.
"""
import json
import os
import sys

sys.path.insert(0, ".")
from minimal_agent import model, session, todo


def send(ch, text):
    return {"role": "assistant", "content": "",
            "tool_calls": [{"id": "c", "type": "function",
                            "function": {"name": "send_message",
                                         "arguments": json.dumps({"channel": ch, "text": text})}}]}


def fake_chat(messages, tools=None, tool_choice=None, role="orchestrator"):
    last = messages[-1]
    if role == "orchestrator":
        if "from worker_01" in (last.get("content") or ""):
            return {"role": "assistant", "content": "Le worker a fini: rapport recu."}
        toolm = [m for m in messages if m.get("role") == "tool"]
        if not toolm:
            cmd = ("mkdir -p state/workers/worker_01 && "
                   "printf 'title: ecrire OK dans /tmp/ma_evt.txt\\nskills: [1]\\n' "
                   "> state/workers/worker_01/todo_worker_01.yaml")
            return send("terminal", cmd)
        return {"role": "assistant", "content": "Mission confiee au worker_01, j'attends."}
    else:
        toolm = [m for m in messages if m.get("role") == "tool"]
        tasks = [t for t in todo.all_tasks() if t[1].get("worker") == "worker_01"]
        if not toolm:
            return send("terminal", "echo OK > /tmp/ma_evt.txt && cat /tmp/ma_evt.txt")
        if tasks:
            return send("terminal", "gio trash state/workers/worker_01/todo_worker_01.yaml")
        return send("orchestrator", "Fait: /tmp/ma_evt.txt contient OK, tache validee.")


model.chat = fake_chat

root = os.path.dirname(os.path.abspath(__file__))
wdir = os.path.join(root, "state/workers/worker_01")
if os.path.isdir(wdir):
    for f in os.listdir(wdir):
        p = os.path.join(wdir, f)
        if os.path.isfile(p):
            os.remove(p)

s = session.Session()
s.user_says("Ecris OK dans un fichier via un worker, puis confirme.")
lines = s.run_until_idle()
print("LIGNES UTILISATEUR:")
for ln in lines:
    print("  [%s] %s" % (ln["from"], ln["text"]))
print("WORKERS:", list(s.workers))
print("FICHIER:", open("/tmp/ma_evt.txt").read().strip() if os.path.exists("/tmp/ma_evt.txt") else "ABSENT")
print("TACHES RESTANTES:", [t[1].get("title") for t in todo.all_tasks()])
s.close()
