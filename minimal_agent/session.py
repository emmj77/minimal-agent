"""Session: the scheduler and the single event loop.

  - the human posts -> the orchestrator wakes;
  - the orchestrator writes task files with the terminal under state/workers/<worker>/;
  - after it acts, the session SCANS those folders: every worker that has task files and
    is not running yet is created (its tasks + skills injected into its system prompt) and
    woken;
  - a worker works via the terminal, validates tasks (gio trash), then reports to
    'orchestrator' -> the orchestrator wakes again;
  - we pump until every inbox is quiet (bounded).

No 'delegate' message, no synchronous call: the todo folder IS the delegation channel.
"""
import os
import time

from . import bus as busmod
from . import config, todo
from . import roles

BUS = busmod.BUS


def _workers_root():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    d = config.get("todo", "dir", "state/workers")
    if not os.path.isabs(d):
        d = os.path.join(root, d)
    return d


def _worker_dirs_with_tasks():
    """Worker names that have at least one todo file on disk."""
    root = _workers_root()
    names = []
    if not os.path.isdir(root):
        return names
    for name in os.listdir(root):
        wdir = os.path.join(root, name)
        if os.path.isdir(wdir) and any(f.startswith("todo_worker_") for f in os.listdir(wdir)):
            names.append(name)
    return names


class Session:
    def __init__(self, cwd=None, max_pumps=300):
        self.cwd = cwd
        self.session_id = "s" + str(int(time.time()))
        self.max_pumps = max_pumps
        self.orchestrator = roles.make_orchestrator(cwd=cwd, session=self.session_id)
        self.workers = {}                  # name -> runtime.Agent
        self.user_lines = []
        self._drain_user()

    def user_says(self, text):
        BUS.send("orchestrator", busmod.USER, text)
        return self

    def _drain_user(self):
        while True:
            m = BUS.poll(busmod.USER)
            if m is None:
                break
            self.user_lines.append({"from": m.sender, "text": m.text})

    def run_until_idle(self):
        pumps = 0
        while pumps < self.max_pumps:
            pumps += 1
            # 1) a worker appeared on disk? launch it
            launched = self._spawn_workers_from_disk()
            # 2) deliver all pending messages
            delivered = self._pump_once()
            self._drain_user()
            # 3) stop when nothing was launched, nothing delivered, nothing pending
            if not launched and not delivered and not self._any_pending():
                break
        self._drain_user()
        return self.user_lines

    def _pump_once(self):
        """Deliver one message to each agent that has one pending. Returns True if any."""
        did = False
        if BUS.pending("orchestrator"):
            m = BUS.receive("orchestrator", timeout=0)
            if m is not None:
                did = True
                self.orchestrator.wake(incoming_text=m.text, sender=m.sender)
                self._drain_user()
        for name, agent in list(self.workers.items()):
            if BUS.pending(name):
                m = BUS.receive(name, timeout=0)
                if m is not None:
                    did = True
                    agent.wake(incoming_text=m.text, sender=m.sender)
                    self._drain_user()
        return did

    def _spawn_workers_from_disk(self):
        """Create+wake any worker that has task files but no live agent. Returns True if
        it launched at least one."""
        launched = False
        for name in _worker_dirs_with_tasks():
            if name in self.workers:
                continue
            self.workers[name] = roles.make_worker(name, cwd=self.cwd, session=self.session_id)
            launched = True
            # wake it right now with a synthetic kick (tasks are in its system prompt)
            self.workers[name].wake(incoming_text="Commence tes taches.", sender="orchestrator")
        return launched

    def _any_pending(self):
        if BUS.pending("orchestrator"):
            return True
        return any(BUS.pending(n) for n in self.workers)

    def close(self):
        from . import shell
        shell.reset_terminal()
