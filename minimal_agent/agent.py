"""One agent = a system prompt + a message history + the turn loop.

The loop is dead simple and matches the design: one model call per round; if it asks
for a tool we run it and loop; if it talks, the turn ends. No timer, no 20-round
palace — a hard cap guards against a runaway loop and nothing more.
"""
from . import config, model, tool


def _max_rounds():
    return int(config.get("agent", "max_rounds", 12))


class Agent:
    def __init__(self, name, system, cwd=None, tools=None):
        self.name = name
        self.system = system
        self.cwd = cwd
        self.tools = tools if tools is not None else [tool.SCHEMA]
        self.messages = [{"role": "system", "content": system}]

    def say_user(self, text):
        """The human (or the orchestrator, for a worker) says one thing."""
        self.messages.append({"role": "user", "content": text})

    def turn(self):
        """Run one turn. Returns the assistant's final text and the trace of calls."""
        trace = []
        for _ in range(_max_rounds()):
            msg = model.chat(self.messages, tools=self.tools, role=self.name)
            calls = msg.get("tool_calls") or []
            self.messages.append({
                "role": "assistant",
                "content": msg.get("content") or "",
                **({"tool_calls": calls} if calls else {}),
            })
            if not calls:
                return {"text": msg.get("content") or "", "trace": trace, "done": True}
            for call in calls:
                fn = call.get("function", {})
                name = fn.get("name")
                args = _parse_args(fn.get("arguments"))
                if name == tool.NAME:
                    out = tool.call(args, cwd=self.cwd)
                else:
                    out = {"status": "fault", "result": "unknown tool: " + str(name)}
                trace.append({"tool": name, "args": args, "out": out})
                self.messages.append({
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "content": str(out.get("result", ""))[:4000],
                })
        return {"text": "", "trace": trace, "done": False, "bounded": True}


def _parse_args(raw):
    import json
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}")
    except Exception:
        return {}
