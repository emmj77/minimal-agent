"""Orchestrator + worker roles, with strictly separated mailboxes.

Orchestrator: the only one that talks to the human. It plans and delegates.
Worker: runs ONE mission handed by the orchestrator. It NEVER sees the human's
messages — only the mission string the orchestrator wrote for it. That isolation
is the whole point: no context pollution, no contradictions.
"""
from . import agent as agent_mod
from . import shell

ORCH_SYSTEM = """You are the orchestrator. You talk to the human. You do NOT run technical
work yourself: you plan and you delegate to a worker with the `delegate` tool.
When you delegate, write a self-standing mission: what to produce, where, and how to
prove it. When the worker returns, read its result and answer the human briefly.
Always answer in the human's language."""

WORKER_SYSTEM = """You are a worker. You execute ONE mission with the `shell` tool.
You never see the human; the mission is your whole instruction. Work step by step,
run commands to get real output, and finish by stating plainly what you produced and
where. Never invent a result: if a command fails, report the real error."""

DELEGATE_SCHEMA = {
    "type": "function",
    "function": {
        "name": "delegate",
        "description": "Hand a self-standing technical mission to a worker and get its result back.",
        "parameters": {
            "type": "object",
            "properties": {
                "mission": {"type": "string", "description": "Complete mission the worker can do alone."}
            },
            "required": ["mission"],
        },
    },
}


class Orchestrator(agent_mod.Agent):
    def __init__(self, cwd=None):
        super().__init__("orchestrator", ORCH_SYSTEM, cwd=cwd,
                         tools=[agent_mod.tool.SCHEMA, DELEGATE_SCHEMA])

    def turn(self):
        """Like the base loop, but the `delegate` tool spawns a fresh worker."""
        trace = []
        for _ in range(agent_mod._max_rounds()):
            msg = agent_mod.model.chat(self.messages, tools=self.tools)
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
                args = agent_mod._parse_args(fn.get("arguments"))
                if name == "delegate":
                    worker = Worker(self.cwd)
                    res = worker.run_mission(args.get("mission", ""))
                    out = {"status": "ok", "result": res["text"] or res.get("raw", "")}
                    trace.append({"tool": "delegate", "mission": args.get("mission", ""),
                                  "worker_trace": res["trace"]})
                elif name == agent_mod.tool.NAME:
                    out = agent_mod.tool.call(args, cwd=self.cwd)
                    trace.append({"tool": name, "args": args, "out": out})
                else:
                    out = {"status": "fault", "result": "unknown tool: " + str(name)}
                    trace.append({"tool": name, "out": out})
                self.messages.append({
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "content": str(out.get("result", ""))[:4000],
                })
        return {"text": "", "trace": trace, "done": False, "bounded": True}


class Worker(agent_mod.Agent):
    def __init__(self, cwd=None):
        super().__init__("worker", WORKER_SYSTEM, cwd=cwd, tools=[agent_mod.tool.SCHEMA])

    def run_mission(self, mission):
        """A worker's whole life: one mission in, one result out. It sees nothing else."""
        self.messages = [{"role": "system", "content": WORKER_SYSTEM}]
        self.say_user(mission)
        return self.turn()
