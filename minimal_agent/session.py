"""Session: the scheduler that owns the agents and routes messages until things go quiet.

This is the event loop the whole design hangs on:
  - the human posts to 'user' -> wakes the orchestrator;
  - the orchestrator emits send_message; if the target is 'worker_XX', the session
    creates that worker (once) and wakes it with the mission as its incoming message;
  - a worker types at the terminal and reports to 'orchestrator', which wakes it again;
  - we keep pumping while any agent still has a pending message, bounded so a runaway
    pair cannot spin forever.

No fixed turn count, no synchronous delegate: purely message-driven. `run_until_idle`
returns the list of human-facing lines produced (what the applet/overlay shows).
"""
import time

from . import bus as busmod
from . import runtime
from . import roles

BUS = busmod.BUS


class Session:
    def __init__(self, cwd=None, max_pumps=200):
        self.cwd = cwd
        self.session_id = "s" + str(int(time.time()))
        self.max_pumps = max_pumps
        self.orchestrator = roles.make_orchestrator(cwd=cwd, session=self.session_id)
        self.workers = {}                  # name -> runtime.Agent
        self.user_lines = []               # everything said to the human, in order
        self._drain_user()

    # ── human input ──
    def user_says(self, text):
        BUS.send("orchestrator", busmod.USER, text)
        return self

    def _drain_user(self):
        """Move any messages sitting in the 'user' inbox into user_lines."""
        while True:
            m = BUS.poll(busmod.USER)
            if m is None:
                break
            self.user_lines.append({"from": m.sender, "text": m.text})

    # ── the pump ──
    def run_until_idle(self):
        """Process messages until every inbox is empty (or we hit max_pumps)."""
        pumps = 0
        while pumps < self.max_pumps:
            pumps += 1
            progressed = False

            # orchestrator first (it drives)
            if BUS.pending("orchestrator"):
                m = BUS.receive("orchestrator", timeout=0)
                if m is not None:
                    progressed = True
                    self._wake_agent(self.orchestrator, m)

            # then every existing worker
            for name, agent in list(self.workers.items()):
                if BUS.pending(name):
                    m = BUS.receive(name, timeout=0)
                    if m is not None:
                        progressed = True
                        self._wake_agent(agent, m)

            self._drain_user()
            if not progressed:
                # nothing pending anywhere -> quiet
                if not self._any_pending():
                    break
        self._drain_user()
        return self.user_lines

    def _any_pending(self):
        if BUS.pending("orchestrator"):
            return True
        return any(BUS.pending(n) for n in self.workers)

    def _wake_agent(self, agent, msg):
        # ensure the sender exists as a peer (a worker must be created before it can answer)
        if msg.sender.startswith("worker_") and msg.sender not in self.workers:
            self.workers[msg.sender] = roles.make_worker(msg.sender, cwd=self.cwd,
                                                         session=self.session_id)
        res = agent.wake(incoming_text=msg.text, sender=msg.sender)
        # if the orchestrator delegated to a new worker, spawn it (its inbox has the mission)
        for m in self._pending_senders():
            if m.startswith("worker_") and m not in self.workers:
                self.workers[m] = roles.make_worker(m, cwd=self.cwd, session=self.session_id)
        return res

    def _pending_senders(self):
        """Channel names that have a pending message but no agent yet."""
        return [n for n in self._all_pending_channels()
                if n.startswith("worker_") and n not in self.workers]

    def _all_pending_channels(self):
        names = set()
        if BUS.pending("orchestrator"):
            names.add("orchestrator")
        for name in self.workers:
            if BUS.pending(name):
                names.add(name)
        # discover newly-targeted worker_XX that only exist as inboxes
        for ch, q in list(BUS._inboxes.items()):
            if ch.startswith("worker_") and q.qsize() and ch not in self.workers:
                names.add(ch)
        return names

    def close(self):
        from . import shell
        shell.reset_terminal()
