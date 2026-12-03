"""Offline end-to-end test: fake model drives the real orchestrator->worker->shell chain.
No network, no real LLM. Proves the harness mechanics (tool dispatch, delegation,
sandboxed execution) actually work.
"""
import json
import sys

sys.path.insert(0, ".")
from minimal_agent import roles, model


# --- fake model: scripted responses per agent role ---
CALLS = {"n": 0}


def fake_chat(messages, tools=None, tool_choice=None, role="orchestrator"):
    sys_role = messages[0]["content"]
    last = messages[-1]
    if "orchestrator" in sys_role.lower():
        # 1st orchestrator round: delegate; after the tool result, answer.
        if last["role"] == "user":
            return _tool_call("delegate", {"mission": "create la_workspace/test_ma.txt with the line OK"})
        return {"role": "assistant", "content": "Le worker a termine: fichier ecrit."}
    else:
        # worker: first shell call writes the file, then reports.
        if last["role"] == "user":
            return _tool_call("shell", {"command": "mkdir -p la_workspace && echo OK > la_workspace/test_ma.txt && cat la_workspace/test_ma.txt"})
        return {"role": "assistant", "content": "Rapport: fichier la_workspace/test_ma.txt ecrit, contenu OK."}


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


model.chat = fake_chat

orch = roles.Orchestrator(cwd=".")
orch.say_user("Cree un fichier de test et dis-moi ce qui se passe.")
res = orch.turn()
print("ORCH ANSWER:", res["text"])
print("TRACE:")
for step in res["trace"]:
    print(" ", json.dumps(step, ensure_ascii=False)[:200])
