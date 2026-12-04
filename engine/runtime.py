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

from . import config, db, memory, model, project, rerank, shell, stats, ui
from . import bus as busmod
from . import tool

BUS = busmod.BUS


def _max_rounds():
    return int(config.get("agent", "max_rounds", 12))


class Agent:
    """One participant on the bus, identified by its channel name."""

    def __init__(self, name, system, cwd=None, session=None, role=None,
                 model_name=None, effort=None, volatile=None):
        self.name = name
        self.role = role or name       # model role for config lookup (worker_01 -> worker)
        self.model_name = model_name   # override the role's model (dictated per task)
        self.effort = effort           # reasoning level (none|low|medium|high)
        self.system = system           # IMMUTABLE prefix (cached): instructions + catalog
        self.cwd = cwd
        self.session = session or ("s" + str(int(time.time())))
        # messages[0] = immutable system; if a volatile block (memory + runtime + TOTAL) is
        # given it becomes messages[1], rewritten ONLY when it changes so the prefix stays
        # byte-identical between calls -> the provider's prompt cache can hit.
        self.messages = [{"role": "system", "content": system}]
        self._volatile_fn = volatile   # callable -> (stable_text, volatile_text) or None
        if volatile is not None:
            self._refresh_state()
        self.last_terminal = ""          # last terminal output (for the report net)
        self.sent_to_orchestrator = False
        self._last_reasoning = ""        # chain-of-thought of the current turn (for bubbles)
        self._spin_last = ""             # last (channel|text) action, to detect exact repeats
        self._spin_repeat = 0            # consecutive identical actions (0 token anti-spin)
        self._spin_tunnel_step = None    # last tunnel step seen (to detect no-progress)
        self._spin_step_stuck = 0        # consecutive tool calls without the tunnel advancing
        BUS.register(name)

    # ── context management: immutable prefix + volatile state + sliding window ──
    _STABLE_MARK = "[STATE — memory, tasks]"
    _VOLATILE_MARK = "[RUNTIME — system, servers, totals, clock]"

    def _refresh_state(self):
        """Refresh the two state blocks, ordered so the cached prefix never breaks:
          messages[1] = STABLE block (memory + tasks) — rewritten only when it changes, so it
                        extends the cached prefix (system -> stable).
          messages[2] = VOLATILE block (RAM/VRAM/servers/totals/clock) — the moving part, kept
                        LAST so its churn never invalidates system+stable above it."""
        if self._volatile_fn is None:
            return
        try:
            res = self._volatile_fn()
        except Exception:
            return
        stable_body, vol_body = res if isinstance(res, tuple) else (res, "")
        stable_txt = self._STABLE_MARK + "\n" + stable_body
        vol_txt = self._VOLATILE_MARK + "\n" + vol_body
        # ensure the two state slots exist right after the system message
        if len(self.messages) < 2 or not str(self.messages[1].get("content", "")).startswith(self._STABLE_MARK):
            self.messages.insert(1, {"role": "system", "content": self._STABLE_MARK})
        if len(self.messages) < 3 or not str(self.messages[2].get("content", "")).startswith(self._VOLATILE_MARK):
            self.messages.insert(2, {"role": "system", "content": self._VOLATILE_MARK})
        if self.messages[1]["content"] != stable_txt:
            self.messages[1] = {"role": "system", "content": stable_txt}
        if self.messages[2]["content"] != vol_txt:
            self.messages[2] = {"role": "system", "content": vol_txt}

    def _window(self):
        """Sliding window, PER ROLE (user spec):
          - orchestrator: keep only the last `agent.window_orchestrator` messages (~4) — the
            last exchanges with the human. Older turns are dropped (essence survives in the
            sticky memory block).
          - worker: keep NO conversation (0). A worker has no exchange: it gets its task +
            state block, reports once, and ends. Nothing else belongs in its context.
        The protected headers (system=0, stable=1, volatile=2) always stay. A character cap
        (`agent.history_max_chars`) is a secondary guard against one huge tool output."""
        default = 4 if self.role == "orchestrator" else 0
        key = "window_orchestrator" if self.role == "orchestrator" else "window_worker"
        keep = int(config.get("agent", key, default))
        # count protected state headers sitting right after system (stable, then volatile)
        start = 1
        while start < len(self.messages) and str(
                self.messages[start].get("content", "")).startswith(
                    (self._STABLE_MARK, self._VOLATILE_MARK)):
            start += 1
        convo = self.messages[start:]
        if keep <= 0:
            convo = []                   # worker (or window off): no conversation kept
        elif len(convo) > keep:
            convo = convo[-keep:]        # orchestrator: last N turns only
        self.messages = self.messages[:start] + convo
        # secondary size guard: stub an oversized NON-newest tool/assistant body
        budget = int(config.get("agent", "history_max_chars", 0))
        if budget > 0:
            total, n = 0, len(self.messages)
            for i in range(n - 1, start - 1, -1):
                m = self.messages[i]
                c = str(m.get("content") or "")
                if i < n - 2 and total + len(c) > budget and len(c) > 80 and not c.startswith("[…"):
                    m["content"] = "[… %d car. tronqués …]" % len(c)
                    c = m["content"]
                total += len(c)
        # a turn that ends on a `system` block (worker with window 0, or after trimming) makes
        # most chat APIs return an EMPTY message: the model has no user turn to answer.
        # Guarantee the prompt ends on a user/tool turn so the model always has something to do.
        if self.messages and self.messages[-1].get("role") not in ("user", "tool"):
            self.messages.append({"role": "user",
                                  "content": "Continue."})

    def _refresh_memory(self):
        """Backwards-compatible alias: memory now lives in the volatile state block,
        not in the immutable system prompt. Refreshing it == refreshing the state."""
        self._refresh_state()

    def _model_call(self):
        """Get the assistant message. The orchestrator streams its text live to the panel
        (ui.set_streaming), then we clear it once the full message is in hand. Workers use
        the plain blocking call (their internals are private). Falls back to chat() if the
        stream fails on every provider. The turn's reasoning is stashed on self._last_reasoning
        so the send_message tool path can attach it to the user bubble."""
        self._refresh_state()           # update sticky notes + totals if changed
        self._window()                  # sliding window of the last N messages
        if self.name != "orchestrator":
            msg = model.chat(self.messages, tools=[tool.SCHEMA], role=self.role,
                             model=self.model_name, effort=self.effort)
            self._last_reasoning = msg.get("_reasoning") or ""
            return msg
        acc = ""
        try:
            for kind, val in model.chat_stream(self.messages, tools=[tool.SCHEMA],
                                               role=self.role, model=self.model_name,
                                               effort=self.effort):
                if kind == "text":
                    acc += val
                    ui.set_streaming(acc)
                elif kind == "done":
                    ui.set_streaming("")            # clear the live buffer; final is persisted
                    self._last_reasoning = val.get("_reasoning") or ""
                    return val
            ui.set_streaming("")
        except Exception:
            ui.set_streaming("")
            # stream failed everywhere -> ordinary call
        msg = model.chat(self.messages, tools=[tool.SCHEMA], role=self.role,
                         model=self.model_name, effort=self.effort)
        self._last_reasoning = msg.get("_reasoning") or ""
        return msg

    # ── one wake ──
    def wake(self, incoming_text=None, sender="user"):
        """Run one wake: think and act until the model stops calling tools.
        `incoming_text` (if given) is prepended as the human/worker message."""
        if incoming_text is not None:
            self.messages.append({"role": "user", "content": _framed(sender, incoming_text)})
            db.log_event(self.session, self.name, "recv:" + sender, incoming_text)
            # NOTE: a "recv" is an inbound message (the human/worker side). It is logged and
            # fed to the model, but NOT shown as a chat bubble — the human side is already
            # persisted as from_user, and showing recv duplicated it as "orchestrator said X".
            if self.name == "orchestrator":
                # only remember what the HUMAN actually said. Internal turns (anti-block todo,
                # mail watch, idle-project advance) are marked sender != user and must not
                # pollute the sticky memory with \"prêt\" / \"Une tâche reste ouverte…\" noise.
                if sender == busmod.USER and str(incoming_text).strip():
                    memory.add(incoming_text, who=sender)
                    self._refresh_memory()

        trace = []
        self.sent_to_orchestrator = False
        self._user_msg_sent_this_wake = False   # dedup: user got a bubble this wake
        sent_this_wake = set()               # dedup (channel, text) within one wake
        for _ in range(_max_rounds()):
            if self.name == "orchestrator":
                stats.orch_call()
            msg = self._model_call()
            if msg.get("_reasoning"):
                ui.set_reasoning(msg["_reasoning"])   # show chain-of-thought in the panel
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
                    # avoid a duplicate bubble: if this wake already pushed a user message via
                    # the "user" channel, the final text is the model restating it -> skip.
                    if final.strip() and not self._user_msg_sent_this_wake:
                        BUS.send(busmod.USER, self.name, final)
                        ui.add_message(self.name, final, kind="to_user", for_user=True,
                                       reasoning=msg.get("_reasoning") or "")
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
                # anti-spin: if this action repeated or the tunnel is stuck, nudge the model now
                # (0 token — a deterministic string, not a reranker/LLM call).
                nudge = self._spin_check(key[0], key[1], out)
                if nudge:
                    self.messages.append({"role": "user", "content": nudge})
                    db.log_event(self.session, self.name, "anti-spin", nudge[:120])
        return {"text": "", "trace": trace, "done": False, "bounded": True}

    # ── routing one emitted message ──
    def _spin_check(self, channel, text, out):
        """0-token anti-spinning gate. Returns a nudge string when the worker is stuck, else ''.
        Two deterministic signals (no reranker, no LLM):
          1. the SAME action (channel|text) repeats 3x in a row -> it is spinning;
          2. an active tunnel stays on the SAME step across 4 tool calls -> it cannot make the
             proof the step wants -> tell it to change angle or fail cleanly."""
        sig = "%s|%s" % (channel, text.strip())
        if sig == self._spin_last:
            self._spin_repeat += 1
        else:
            self._spin_last = sig
            self._spin_repeat = 0
        from . import tunnel as _tun
        st = _tun.state(self.name)
        if not st["done"] and st.get("step_no"):
            if st["step_no"] == self._spin_tunnel_step:
                self._spin_step_stuck += 1
            else:
                self._spin_tunnel_step = st["step_no"]
                self._spin_step_stuck = 0
        else:
            self._spin_tunnel_step = None
            self._spin_step_stuck = 0
        if self._spin_repeat >= 2:
            self._spin_repeat = 0        # nudge once, then let the model try a different action
            self._spin_last = ""         # (a real change of command must re-arm the counter)
            return ("[anti-spin] You already ran this exact command; it did not change anything. "
                    "Do NOT repeat it. Change angle, use a different command, or report the blocker.")
        if self._spin_step_stuck >= 3:
            self._spin_step_stuck = 0    # nudge once per 3 stuck calls, not every call
            return ("[anti-spin] The tunnel step is not advancing: your last outputs did not "
                    "satisfy the required proof. Re-read the step's proof, produce exactly that, "
                    "or report `verdict: blocked` with what you tried.")
        return ""

    def _tunnel_gate(self, tool, text_preview=""):
        """Before running an action: if this worker has an active tunnel and `tool` is not part
        of the current step, REFUSE (return an error dict). Returns None when allowed."""
        from . import tunnel as _tun
        st = _tun.state(self.name)
        if st["done"] or not st.get("step_no"):
            return None
        allowed = st["tools"]
        if allowed and tool not in allowed:
            return {"status": "fault",
                    "result": "tunnel refuses: '%s' is not part of step %s (allowed: %s)"
                              % (tool, st["step_no"], ", ".join(allowed))}
        return None

    def _tunnel_close(self, tool, shape):
        """After a successful action: try to close the tunnel step on its proof. Returns a short
        note to append to the result (advance or stay), or ''."""
        from . import tunnel as _tun
        st = _tun.state(self.name)
        if st["done"] or not st.get("step_no"):
            return ""
        r = _tun.close(self.name, tool, shape)
        if r.get("ok"):
            if r.get("done"):
                return "\n[tunnel: COMPLETE — all steps done]"
            return "\n[tunnel: step %s opens — next: %s]" % (
                r.get("at"), _tun.state(self.name).get("text", ""))
        return "\n[tunnel: step stays — %s]" % r.get("refused", "proof not met")

    def _act(self, args):
        channel = str(args.get("channel", "")).strip()
        text = str(args.get("text", ""))
        if not channel:
            return {"status": "fault", "result": "missing channel"}

        if channel == "gmail":
            return self._gmail_act(text)

        if channel == "tool":
            # tunnel gate: refuse a tool that is not part of the current step
            tname = (text or "").strip().split(None, 1)[0] if text.strip() else ""
            gate = self._tunnel_gate(tname)
            if gate:
                return gate
            res = self._tool_act(text)
            # tunnel close: advance on proof
            note = self._tunnel_close(tname, {"status": res.get("status"), "result": res.get("result", "")})
            if note:
                res["result"] = (res.get("result", "") or "") + note
            return res

        if channel == "note":
            # tunnel gate: if the active step does not include 'note', refuse
            gate = self._tunnel_gate("note")
            if gate:
                return gate
            # the model's OWN sticky note: it decides something matters and must persist
            # (its raw history is windowed away). Written into the cached STABLE block.
            ok = memory.add_note(text, who=self.name)
            res = {"status": "ok", "result": "note saved" if ok else "note ignored (dup/empty)"}
            note = self._tunnel_close("note", {"status": "ok", "result": res["result"]})
            if note:
                res["result"] += note
            return res

        if channel == busmod.TERMINAL:
            # tunnel gate: if the active step does not include 'terminal', refuse
            gate = self._tunnel_gate("terminal")
            if gate:
                return gate
            is_worker = (self.role == "worker" or str(self.name).startswith("worker"))
            term = shell.terminal(self.cwd, key=self.name,
                                  sandbox=project.shell_sandbox(is_worker, self.name))
            t0 = time.time()                    # start stamp: real time the command began
            tid = ui.begin_tool_call(self.name, text)   # live chrono starts NOW
            res = term.type(text)
            out_text = res["output"]
            # keep the agent oriented: append the shell's cwd after every command
            cwd_now = term.type("pwd")["output"].strip()
            if cwd_now:
                out_text = out_text + "\n[cwd: %s]" % cwd_now
            # the reranker triages multi-line output before it reaches the model
            filtered, kept, total = rerank.filter_output(text, out_text)
            self.last_terminal = out_text
            lp = int(config.get("limits", "log_preview", 500))
            db.log_event(self.session, self.name, "terminal", text + "\n=> " + out_text[:lp])
            ui.end_tool_call(tid, out_text, dur=time.time() - t0)   # freeze final duration
            # tunnel close: advance the step if the proof is in the result
            note = self._tunnel_close("terminal", {"status": "ok" if res["exit"] == 0 else "error",
                                                    "result": out_text})
            # terminal output is the synchronous TOOL RESULT (no self re-wake loop).
            return {"status": "ok", "result": filtered + note, "exit": res["exit"],
                    "filtered": kept, "total": total}

        if channel == busmod.USER:
            BUS.send(busmod.USER, self.name, text)
            if self.name == "orchestrator":
                ui.add_message(self.name, text, kind="to_user", for_user=True,
                               reasoning=getattr(self, "_last_reasoning", ""))
                self._user_msg_sent_this_wake = True
            return {"status": "ok", "result": "sent to user"}

        if channel == "orchestrator":
            self.sent_to_orchestrator = True
            # Proof-carrying handoff: annotate the worker's report with a deterministic trust tag
            # so the orchestrator knows whether to re-verify or can build on it directly.
            outbound = text
            if self.name != "orchestrator":
                tag = stats.verify_report(text)
                if tag:
                    outbound = tag + " " + text
            BUS.send("orchestrator", self.name, outbound)
            stats.worker_done(self.name, text)
            if self.name != "orchestrator":     # surface worker -> orchestrator in the UI
                ui.add_message(self.name, outbound, kind="worker_report")
            return {"status": "ok", "result": "reported to orchestrator"}

        # worker_XX (or anything else) -> that channel's inbox
        if self.name == "orchestrator":
            stats.delegate(channel, text)
        BUS.send(channel, self.name, text)
        if self.name != "orchestrator":         # surface worker <-> worker in the UI
            ui.add_message(self.name + "→" + channel, text, kind="worker_report")
        return {"status": "ok", "result": "delivered to " + channel}

    # ── tool channel: run one catalogue tool by name (shell COMMAND or machine:op bridge) ──
    def _tool_act(self, text):
        """The orchestrator runs an inventory tool. Syntax: 'name' or 'name {json}' or 'name k=v k=v'."""
        from . import toolrun as _tr
        import json as _json
        raw = (text or "").strip()
        if not raw:
            return {"status": "fault", "result": "tool: missing tool name"}
        # name = first token; args = the rest, either JSON or key=value pairs
        parts = raw.split(None, 1)
        name = parts[0]
        rest = parts[1].strip() if len(parts) > 1 else ""
        args = {}
        if rest:
            if rest.startswith("{"):
                try:
                    args = _json.loads(rest)
                except ValueError:
                    return {"status": "fault", "result": "tool: arguments are not valid JSON"}
            else:
                for pair in rest.split():
                    k, _, v = pair.partition("=")
                    if k:
                        args[k] = v
        res = _tr.toolrun(name, args, cwd=self.cwd)
        shown = (res.get("result") or res.get("why") or "")[:800]
        ui.add_tool_call(self.name, "tool:" + name, shown)
        db.log_event(self.session, self.name, "tool:" + name,
                     ("ok" if res.get("ok") else "fail") + " " + shown)
        return {"status": "ok" if res.get("ok") else "fault",
                "result": res.get("result") or res.get("why") or "",
                "tool": name, "args": args}

    # ── gmail channel (orchestrator tool) ──
    def _gmail_act(self, text):
        """The orchestrator asks the mailbox. Commands: 'digest', 'unread', 'read <id>', 'mark <id>'."""
        import engine.gmail as gmail
        from . import google_oauth as gauth
        cmd = (text or "").strip()
        low = cmd.lower()
        try:
            if not gauth.available() or not gauth.access_token():
                return {"status": "fault", "result": "Gmail non connecte (lance l'autorisation Google)."}
            if low.startswith("read "):
                mid = cmd.split(None, 1)[1].strip()
                body = gmail.get_body(mid)
                db.log_event(self.session, self.name, "gmail:read", mid)
                return {"status": "ok", "result": body[:4000]}
            if low.startswith("mark "):
                mid = cmd.split(None, 1)[1].strip()
                gmail.mark_read(mid)
                return {"status": "ok", "result": "message %s marque lu" % mid}
            # default: digest / unread
            d = gmail.digest()
            ui.add_tool_call(self.name, "gmail:digest", d["plain"])
            db.log_event(self.session, self.name, "gmail:digest", d["plain"])
            return {"status": "ok", "result": d["plain"], "count": d["count"],
                    "messages": d["messages"]}
        except Exception as e:
            return {"status": "fault", "result": "gmail erreur: %s" % e}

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


def _tool_result(out):
    return str(out.get("result", ""))[:int(config.get("limits", "result_max", 4000))]


def _parse_args(raw):
    import json
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}")
    except Exception:
        return {}
