"""Orchestrator + worker roles, with strictly separated mailboxes.

Orchestrator: the only one that talks to the human. It plans, decides, delegates and
supervises — but never runs technical work: it has NO shell. Its tools are `delegate`
(hand work to a worker) and `recall` (read past session history from log.db).

Worker: runs ONE mission handed by the orchestrator with the `shell` tool. It NEVER
sees the human's messages — only the mission string. That isolation is the whole point.

Every raw event (human turn, mission, command, output, answer) is written to log.db by
the harness, never truncated there.
"""
import time

from . import agent as agent_mod
from . import db

ORCH_SYSTEM = """You are the orchestrator. You talk to the human. You plan, decide, delegate and
supervise. You do NOT run technical work yourself: the shell is the worker's job, never
yours. You have no shell tool. You plan with the `delegate` tool: hand a self-standing
mission to a worker (what to produce, where, how to prove it), then read its result,
check it against reality if needed (via a worker), and answer the human briefly.
You may also recall past session context with `recall` when useful.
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

RECALL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "recall",
        "description": "Read back past events of this session from log.db (full, untruncated).",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Optional substring to filter events."},
                "limit": {"type": "integer", "description": "How many recent events (default 20)."},
            },
            "required": [],
        },
    },
}


def _now_session():
    return "s" + str(int(time.time()))


class Orchestrator(agent_mod.Agent):
    def __init__(self, cwd=None, session=None):
        # The orchestrator has NO shell: it delegates + reads state, never executes.
        super().__init__("orchestrator", ORCH_SYSTEM, cwd=cwd, tools=[DELEGATE_SCHEMA, RECALL_SCHEMA])
        self.session = session or _now_session()
        db.state_set("current_session", self.session)

    def say_user(self, text):
        super().say_user(text)
        db.log_event(self.session, "user", "message", text)

    def turn(self):
        """Like the base loop, but the `delegate` tool spawns a fresh worker."""
        trace = []
        for _ in range(agent_mod._max_rounds()):
            msg = agent_mod.model.chat(self.messages, tools=self.tools, role=self.name)
            calls = msg.get("tool_calls") or []
            self.messages.append({
                "role": "assistant",
                "content": msg.get("content") or "",
                **({"tool_calls": calls} if calls else {}),
            })
            if not calls:
                text = msg.get("content") or ""
                db.log_event(self.session, "orchestrator", "answer", text)
                return {"text": text, "trace": trace, "done": True}
            for call in calls:
                fn = call.get("function", {})
                name = fn.get("name")
                args = agent_mod._parse_args(fn.get("arguments"))
                if name == "delegate":
                    mission = args.get("mission", "")
                    db.log_event(self.session, "orchestrator", "mission", mission)
                    worker = Worker(self.cwd, self.session)
                    res = worker.run_mission(mission)
                    out = {"status": "ok", "result": res["text"] or res.get("raw", "")}
                    trace.append({"tool": "delegate", "mission": mission,
                                  "worker_trace": res["trace"]})
                elif name == "recall":
                    events = db.recall(self.session, args.get("query"),
                                       int(args.get("limit", 20) or 20))
                    out = {"status": "ok", "result": _fmt_events(events)}
                    trace.append({"tool": "recall", "query": args.get("query"), "n": len(events)})
                else:
                    out = {"status": "fault",
                           "result": "unknown or forbidden tool: %s (orchestrator can only delegate or recall)" % name}
                    trace.append({"tool": name, "out": out})
                self.messages.append({
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "content": str(out.get("result", ""))[:4000],
                })
        return {"text": "", "trace": trace, "done": False, "bounded": True}


class Worker(agent_mod.Agent):
    def __init__(self, cwd=None, session=None):
        super().__init__("worker", WORKER_SYSTEM, cwd=cwd, tools=[agent_mod.tool.SCHEMA])
        self.session = session or _now_session()

    def run_mission(self, mission):
        """A worker's whole life: one mission in, one result out. It sees nothing else."""
        self.messages = [{"role": "system", "content": WORKER_SYSTEM}]
        self.say_user(mission)
        return self._turn_logged()

    def _turn_logged(self):
        """Same loop as the base, but every command + output goes to log.db untruncated."""
        trace = []
        for _ in range(agent_mod._max_rounds()):
            msg = agent_mod.model.chat(self.messages, tools=self.tools, role=self.name)
            calls = msg.get("tool_calls") or []
            self.messages.append({
                "role": "assistant",
                "content": msg.get("content") or "",
                **({"tool_calls": calls} if calls else {}),
            })
            if not calls:
                text = msg.get("content") or ""
                db.log_event(self.session, "worker", "report", text)
                return {"text": text, "trace": trace, "done": True}
            for call in calls:
                fn = call.get("function", {})
                name = fn.get("name")
                args = agent_mod._parse_args(fn.get("arguments"))
                if name == agent_mod.tool.NAME:
                    out = agent_mod.tool.call(args, cwd=self.cwd)
                    db.log_event(self.session, "worker", "command", args.get("command", ""))
                    db.log_event(self.session, "worker", "output", out.get("result", ""))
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


def _fmt_events(events):
    lines = []
    for e in events:
        stamp = time.strftime("%H:%M:%S", time.localtime(e["ts"]))
        lines.append("[%s %s/%s] %s" % (stamp, e["role"], e["kind"], e["content"]))
    return "\n".join(lines) if lines else "(no past events)"
