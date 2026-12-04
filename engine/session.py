"""Session: the scheduler and the single event loop.

  - the human posts -> the orchestrator wakes;
  - the orchestrator writes task files with the terminal under state/workers/<worker>/;
  - the session SCANS those folders: a worker with task files and no live agent gets
    built (tasks + skills injected) and woken;
  - a worker works via the terminal, validates tasks (gio trash), then reports to
    'orchestrator' -> the orchestrator wakes again;
  - pump until every inbox is quiet (bounded).

No 'delegate' message, no synchronous call: the todo folder IS the delegation channel.
"""
import time

from . import bus as busmod
from . import roles, shell, todo, tunnel, ui, agentdb
from . import config

BUS = busmod.BUS


class Session:
    def __init__(self, cwd=None, max_pumps=300, effort=None, task=None):
        self.cwd = cwd
        self.session_id = "s" + str(int(time.time()))
        self.max_pumps = max_pumps
        self.orchestrator = roles.make_orchestrator(cwd=cwd, session=self.session_id, task=task)
        if effort:
            self.orchestrator.effort = effort
        self._publish_orchestrator()
        self.workers = {}
        self.user_lines = []
        self._drain_user()

    def user_says(self, text, sender=None):
        BUS.send("orchestrator", sender or busmod.USER, text)
        return self

    def _drain_user(self):
        while True:
            m = BUS.poll(busmod.USER)
            if m is None:
                return
            self.user_lines.append({"from": m.sender, "text": m.text})

    def run_until_idle(self):
        todo.sweep_done()          # reap task files workers finished last run (they only mv->done_)
        for _ in range(self.max_pumps):
            self._drain_inbox()
            launched = self._spawn_workers()
            delivered = self._pump_once()
            self._drain_user()
            if not launched and not delivered and not self._any_pending():
                break
        self._drain_user()
        return self.user_lines

    def _drain_inbox(self):
        """Read user messages the Cinnamon applet wrote to state/inbox.txt."""
        for text in ui.pop_inbox():
            BUS.send("orchestrator", busmod.USER, text)

    def _sync_ui_workers(self):
        ui.set_workers(list(self.workers))

    def _publish_orchestrator(self):
        """Expose the active orchestrator model+provider to the applet."""
        import engine.model as model_mod
        spec = model_mod._resolve("orchestrator")
        ui.set_orchestrator(spec.get("model", ""), 
                            (config.section("roles").get("orchestrator", {}) or {}).get("provider", ""))

    def _pump_once(self):
        """Deliver one pending message to each agent that has one. True if any delivered."""
        did = False
        targets = [("orchestrator", self.orchestrator)] + list(self.workers.items())
        for name, agent in targets:
            if BUS.pending(name):
                m = BUS.receive(name, timeout=0)
                if m is not None:
                    did = True
                    agent.wake(incoming_text=m.text, sender=m.sender)
                    self._drain_user()
        return did

    def _spawn_workers(self):
        """Build+wake a worker for each folder that has tasks but no live agent."""
        launched = False
        for name in todo.workers_with_tasks():
            if name in self.workers:
                continue
            # attach the tunnel declared on the worker's open task. Do NOT reset a tunnel the
            # worker already started: only bind it when there is no state yet, or a DIFFERENT
            # tunnel is now declared (then start fresh). Otherwise the step would rewind on each
            # daemon re-spawn and the worker would never finish a long tunnel.
            tname = todo.tunnel_of(name)
            if tname:
                try:
                    cur = agentdb.tunnel_state_get(name)
                    if not cur or cur.get("tunnel") != tname:
                        tunnel.start(name, tname)
                except Exception:
                    pass
            self.workers[name] = roles.make_worker(name, cwd=self.cwd, session=self.session_id)
            self.workers[name].wake(incoming_text="Commence tes taches.", sender="orchestrator")
            launched = True
        if launched:
            self._sync_ui_workers()
        return launched

    def _any_pending(self):
        return BUS.pending("orchestrator") or any(BUS.pending(n) for n in self.workers)

    def close(self):
        shell.reset_terminal()
