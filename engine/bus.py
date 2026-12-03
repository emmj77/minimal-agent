"""Mailboxes / channels — the whole messaging fabric, deliberately dumb.

An agent is identified by a channel name: 'orchestrator', 'worker_01', ... The human is
the 'user' channel; the shell is the 'terminal' channel. Sending a message is:
    bus.send(dest, sender, text)
which drops it in the destination's inbox and wakes whoever is blocked on it.

Nothing here interprets content. One message shape: {sender, dest, text, ts}. That is the
entire protocol — orchestrator->worker, worker->orchestrator, anyone->user, anyone->
terminal all look identical. Simplicity is the point.
"""
import queue
import threading
import time

TERMINAL = "terminal"
USER = "user"


class Message:
    __slots__ = ("sender", "dest", "text", "ts")

    def __init__(self, sender, dest, text):
        self.sender = sender
        self.dest = dest
        self.text = str(text)
        self.ts = time.time()

    def __repr__(self):
        return "Message(%s->%s: %s)" % (self.sender, self.dest, self.text[:40])


class Bus:
    def __init__(self):
        self._inboxes = {}          # channel -> queue.Queue
        self._lock = threading.Lock()

    def register(self, channel):
        with self._lock:
            if channel not in self._inboxes:
                self._inboxes[channel] = queue.Queue()
            return self._inboxes[channel]

    def _inbox(self, channel):
        with self._lock:
            return self._inboxes.setdefault(channel, queue.Queue())

    def send(self, dest, sender, text):
        """Drop a message in `dest`'s inbox. Returns the Message."""
        msg = Message(sender, dest, text)
        self._inbox(dest).put(msg)
        return msg

    def receive(self, channel, timeout=None):
        """Block until a message for `channel`, or return None on timeout."""
        try:
            return self._inbox(channel).get(timeout=timeout)
        except queue.Empty:
            return None

    def poll(self, channel):
        """Non-blocking: return a message if one is waiting, else None."""
        try:
            return self._inbox(channel).get_nowait()
        except queue.Empty:
            return None

    def pending(self, channel):
        return self._inbox(channel).qsize()


# one process-wide bus; the runtime and the daemon share it
BUS = Bus()
