"""Orchestrator + worker roles, with strictly separated mailboxes.

Orchestrator: the only one that talks to the human. It plans, decides, delegates and
supervises — but never runs technical work: it has NO shell. Tools: `delegate` (hand a
mission to a worker), `recall` (read session history), `todo_add` (author worker tasks).

Worker: runs ONE mission handed by the orchestrator with the `shell` tool, and marks
step progress with `worker_todo_update`. It NEVER sees the human's messages.

Todos & notifications: the worker's step updates are intercepted by the harness, which
moves the task file and pushes a one-line UI event — WITHOUT waking the orchestrator.
The orchestrator only hears back when the batch is finished or the worker is blocked.

Every raw event is written to log.db, never truncated.
"""
import time

from . import agent as agent_mod
from . import db, stats, todo

ORCH_SYSTEM = """You are the orchestrator. You talk to the human. You plan, decide, delegate and
supervise. You do NOT run technical work yourself: the shell is the worker's job, never
yours. You have no shell tool.
Tools: `todo_add` to author worker tasks (one file per task), `delegate` to hand a
self-standing mission to a worker, `recall` to read past session context.
To plan a multi-step job: first add the tasks, then delegate. When the worker returns,
read its result, check it against reality if needed (via a worker), and answer briefly.
Always answer in the human's language."""

WORKER_SYSTEM = """You are a worker. You execute ONE mission with the `shell` tool.
You never see the human; the mission is your whole instruction. Work step by step,
run commands to get real output. When a step of your plan is done, call
`worker_todo_update` with its number and status ("doing" or "done") to record progress.
Finish by stating plainly what you produced and where. Never invent a result: if a
command fails, report the real error."""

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

TODO_ADD_SCHEMA = {
    "type": "function",
    "function": {
        "name": "todo_add",
        "description": "Author a worker task file (todo_worker_NN). Use before delegating a multi-step job.",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "One-line task title."},
                "note": {"type": "string", "description": "Optional detail for the worker."},
            },
            "required": ["title"],
        },
    },
}

WORKER_TODO_SCHEMA = {
    "type": "function",
    "function": {
        "name": "worker_todo_update",
        "description": "Record progress on a worker task: set its status to doing or done.",
        "parameters": {
            "type": "object",
            "properties": {
                "number": {"type": "integer", "description": "Task number (todo_worker_NN)."},
                "status": {"type": "string", "enum": ["doing", "done"]},
                "note": {"type": "string", "description": "Optional note on this step."},
            },
            "required": ["number", "status"],
        },
    },
}


def _now_session():
    return "s" + str(int(time.time()))


class Orchestrator(agent_mod.Agent):
    def __init__(self, cwd=None, session=None):
        super().__init__("orchestrator", ORCH_SYSTEM, cwd=cwd,
                         tools=[TODO_ADD_SCHEMA, DELEGATE_SCHEMA, RECALL_SCHEMA])
        self.session = session or _now_session()
        self.ui = []                     # lines to show the human, incl. worker step events
        db.state_set("current_session", self.session)

    def say_user(self, text):
        super().say_user(text)
        db.log_event(self.session, "user", "message", text)

    def turn(self):
        return self._loop()

    def turn_from(self, prompt):
        """Autonomous continuation: inject an internal prompt (not a human message) and run."""
        self.messages.append({"role": "user", "content": prompt})
        db.log_event(self.session, "system", "continuation", prompt)
        return self._loop()

    def _loop(self):
        trace = []
        for _ in range(agent_mod._max_rounds()):
            stats.orch_call()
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
                stats.orch_message(text, "answer")
                return {"text": text, "trace": trace, "done": True, "ui": self.ui}
            for call in calls:
                fn = call.get("function", {})
                name = fn.get("name")
                args = agent_mod._parse_args(fn.get("arguments"))
                if name == "todo_add":
                    n = todo.create(args.get("title", ""), note=args.get("note", ""))
                    out = {"status": "ok", "result": "created todo_worker_%02d: %s" % (n, args.get("title", ""))}
                    trace.append({"tool": "todo_add", "number": n})
                elif name == "delegate":
                    mission = args.get("mission", "")
                    db.log_event(self.session, "orchestrator", "mission", mission)
                    worker = Worker(self.cwd, self.session, ui=self.ui,
                                    name=_worker_name())
                    stats.delegate(worker.name, mission)
                    res = worker.run_mission(mission)
                    stats.worker_done(worker.name, res["text"] or "")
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
                           "result": "unknown or forbidden tool: %s (orchestrator: todo_add/delegate/recall)" % name}
                    trace.append({"tool": name, "out": out})
                self.messages.append({
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "content": str(out.get("result", ""))[:4000],
                })
        return {"text": "", "trace": trace, "done": False, "bounded": True, "ui": self.ui}


class Worker(agent_mod.Agent):
    def __init__(self, cwd=None, session=None, ui=None):
        super().__init__("worker", WORKER_SYSTEM, cwd=cwd,
                         tools=[agent_mod.tool.SCHEMA, WORKER_TODO_SCHEMA])
        self.session = session or _now_session()
        self.ui = ui if ui is not None else []

    def run_mission(self, mission):
        self.messages = [{"role": "system", "content": WORKER_SYSTEM}]
        self.say_user(mission)
        return self._turn_logged()

    def _turn_logged(self):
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
                elif name == "worker_todo_update":
                    out = self._todo_update(args)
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

    def _todo_update(self, args):
        """Intercepted: the HARNESS moves the task file and pushes a UI line. It never
        wakes the orchestrator — only the human's UI sees this step."""
        try:
            number = int(args.get("number"))
        except (TypeError, ValueError):
            return {"status": "fault", "result": "worker_todo_update needs an integer number"}
        status = args.get("status", "done")
        note = args.get("note")
        ok, task = todo.update(number, status=status, note=note)
        if not ok:
            return {"status": "fault", "result": "no task todo_worker_%02d" % number}
        line = todo.notify_line(task)
        if line:
            self.ui.append(line)
            db.log_event(self.session, "worker", "todo", line)
        extra = ""
        if todo.batch_finished():
            extra = " [batch finished]"
        return {"status": "ok",
                "result": "todo_worker_%02d -> %s (%s)%s" % (number, status, task.get("title", ""), extra)}


def _fmt_events(events):
    lines = []
    for e in events:
        stamp = time.strftime("%H:%M:%S", time.localtime(e["ts"]))
        lines.append("[%s %s/%s] %s" % (stamp, e["role"], e["kind"], e["content"]))
    return "\n".join(lines) if lines else "(no past events)"
