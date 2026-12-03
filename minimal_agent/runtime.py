"""The runtime: agents driven by messages on channels.

Everything is a message. An Agent wakes when its inbox has one, thinks, and emits
`send_message(channel, text)` calls. The harness routes each:
  - channel 'terminal'   -> type into the shared living PTY, then deliver the output BACK
                            into the SENDER's inbox (that is the 'terminal return' wake);
  - any other channel     -> deliver the text to that channel's inbox (waking its owner).

Report safety net: if a worker ends its turn without ever having sent anything to
'orchestrator', the harness automatically forwards its last terminal output / final text
to the orchestrator — so a forgetful worker never leaves the orchestrator blind.

No timer, no fixed multi-round palace: a hard cap bounds one wake's work.
"""
import time

from . import config, db, model, shell, stats, todo
from . import bus as busmod
from . import tool

BUS = busmod.BUS


def _max_rounds():
    return int(config.get("agent", "max_rounds", 12))


class Agent:
    """One participant on the bus, identified by its channel name."""

    def __init__(self, name, system, cwd=None, session=None, role=None):
        self.name = name
        self.role = role or name       # model role for config lookup (worker_01 -> worker)
        self.system = system
        self.cwd = cwd
        self.session = session or ("s" + str(int(time.time())))
        self.messages = [{"role": "system", "content": system}]
        self.last_terminal = ""          # last terminal output (for the report net)
        self.sent_to_orchestrator = False
        BUS.register(name)

    # ── mailbox ──
    def post(self, text, sender="user"):
        """Put an incoming message into this agent's own history + inbox."""
        BUS.send(self.name, sender, text)

    def _receive(self, timeout=None):
        return BUS.receive(self.name, timeout=timeout)

    # ── one wake ──
    def wake(self, incoming_text=None, sender="user"):
        """Run one wake: think and act until the model stops calling tools.
        `incoming_text` (if given) is prepended as the human/worker message."""
        if incoming_text is not None:
            self.messages.append({"role": "user", "content": _framed(sender, incoming_text)})
            db.log_event(self.session, self.name, "recv:" + sender, incoming_text)

        trace = []
        self.sent_to_orchestrator = False
        sent_this_wake = set()               # dedup (channel, text) within one wake
        for _ in range(_max_rounds()):
            if self.name == "orchestrator":
                stats.orch_call()
            msg = model.chat(self.messages, tools=[tool.SCHEMA], role=self.role)
            calls = msg.get("tool_calls") or []
            self.messages.append({
                "role": "assistant",
                "content": msg.get("content") or "",
                **({"tool_calls": calls} if calls else {}),
            })
            if not calls:
                final = msg.get("content") or ""
                db.log_event(self.session, self.name, "say", final)
                if self.name == "orchestrator":
                    if final.strip():
                        BUS.send(busmod.USER, self.name, final)
                        stats.orch_message(final, "answer")
                else:
                    self._report(final, "final text")
                return {"text": final, "trace": trace, "done": True}

            for call in calls:
                fn = call.get("function", {})
                args = _parse_args(fn.get("arguments"))
                key = (str(args.get("channel", "")), str(args.get("text", "")))
                if key in sent_this_wake:
                    out = {"status": "skip", "result": "(already sent this message this wake)"}
                else:
                    out = self._act(args)
                    if key[0] and key[0] != busmod.TERMINAL:
                        sent_this_wake.add(key)
                trace.append({"tool": tool.NAME, "args": args, "out": out})
                self.messages.append({
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "content": _tool_result(out),
                })
        return {"text": "", "trace": trace, "done": False, "bounded": True}

    # ── routing one emitted message ──
    def _act(self, args):
        channel = str(args.get("channel", "")).strip()
        text = str(args.get("text", ""))
        if not channel:
            return {"status": "fault", "result": "missing channel"}

        if channel == busmod.TERMINAL:
            term = shell.terminal(self.cwd)
            res = term.type(text)
            self.last_terminal = res["output"]
            db.log_event(self.session, self.name, "terminal", text + "\n=> " + res["output"][:500])
            if self.name == "orchestrator":
                stats.orch_message(text, "terminal")
            else:
                stats.worker_step(self.name, "terminal", text[:60])
            # The terminal output is the TOOL RESULT of this call — returned synchronously
            # below via `out['result']`. We do NOT re-post it to our own inbox: that would
            # re-wake us on our own output and loop. (Async/long commands can add a real
            # wake later; a quick command is simply its result.)
            return {"status": "ok", "result": res["output"], "exit": res["exit"]}

        if channel == busmod.USER:
            BUS.send(busmod.USER, self.name, text)
            if self.name == "orchestrator":
                stats.orch_message(text, "to_user")
            return {"status": "ok", "result": "sent to user"}

        if channel == "orchestrator":
            self.sent_to_orchestrator = True
            BUS.send("orchestrator", self.name, text)
            stats.worker_done(self.name, text)
            return {"status": "ok", "result": "reported to orchestrator"}

        # worker_XX (or anything else) -> that channel's inbox
        if self.name == "orchestrator":
            stats.delegate(channel, text)
        BUS.send(channel, self.name, text)
        return {"status": "ok", "result": "delivered to " + channel}

    # ── report safety net ──
    def _report(self, text, why):
        """If a worker ends without reporting, forward something to the orchestrator."""
        if self.name == "orchestrator" or self.sent_to_orchestrator:
            return
        body = text.strip()
        if not body and self.last_terminal:
            body = self.last_terminal
        if not body:
            body = "(worker " + self.name + " finished with no output)"
        msg = "[auto-report from %s, %s] %s" % (self.name, why, body)
        BUS.send("orchestrator", self.name, msg)
        stats.worker_done(self.name, body)
        self.sent_to_orchestrator = True
        db.log_event(self.session, self.name, "auto-report", body)


def _framed(sender, text):
    if sender == busmod.USER:
        return text
    return "[from %s] %s" % (sender, text)


def _term_frame(res):
    head = "$ exit=%d\n" % res.get("exit", 0)
    return head + (res.get("output") or "")


def _tool_result(out):
    return str(out.get("result", ""))[:4000]


def _parse_args(raw):
    import json
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}")
    except Exception:
        return {}
