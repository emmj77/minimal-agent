"""Offline event-loop test: no network, no real LLM. A fake model plays orchestrator and
worker through the real bus + persistent PTY. Proves the channel architecture:
human -> orchestrator -> worker_01 (terminal) -> orchestrator -> human.
"""
import json
import sys

sys.path.insert(0, ".")
from minimal_agent import model, session


def send(channel, text):
    return {"role": "assistant", "content": "",
            "tool_calls": [{"id": "c", "type": "function",
                            "function": {"name": "send_message",
                                         "arguments": json.dumps({"channel": channel, "text": text})}}]}


def fake_chat(messages, tools=None, tool_choice=None, role="orchestrator"):
    last = messages[-1]

    if role == "orchestrator":
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        # after a worker report arrived (a user frame '[from worker_01]'), answer human
        if "from worker_01" in (last.get("content") or ""):
            return {"role": "assistant", "content": "Le worker a fini, fichier ecrit."}
        # first turn: delegate to worker_01 (no tool call yet)
        if not tool_msgs:
            return send("worker_01", "ecris OK dans /tmp/ma_evt.txt puis dis-moi")
        return {"role": "assistant", "content": "ok"}
    else:
        tool_msgs = [m for m in messages if m["role"] == "tool"]
        # worker: type the command, then report to orchestrator
        if not tool_msgs:
            return send("terminal", "echo OK > /tmp/ma_evt.txt && cat /tmp/ma_evt.txt")
        return send("orchestrator", "Fait: /tmp/ma_evt.txt contient OK")


model.chat = fake_chat

s = session.Session(cwd="/tmp")
s.user_says("Ecris OK dans un fichier via un worker, puis confirme.")
lines = s.run_until_idle()
print("LIGNES UTILISATEUR (ce que voit l'humain) :")
for ln in lines:
    print("  [%s] %s" % (ln["from"], ln["text"]))
print("WORKERS créés:", list(s.workers))
import os
print("FICHIER /tmp/ma_evt.txt:", open("/tmp/ma_evt.txt").read().strip() if os.path.exists("/tmp/ma_evt.txt") else "ABSENT")
s.close()
