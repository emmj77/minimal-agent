"""PTY shell — the single, persistent action surface.

Terminal: ONE real pseudo-terminal kept alive across commands. Whatever an agent "types"
goes into the same living shell (cd persists, env persists), exactly like a human at the
keyboard. Output is read reactively (select on the master fd) and truncated before it
reaches a model's context.

`run()` (one isolated command) is kept for tests. Guards (harness-level, off by default in
config): refuse forbidden verbs, rm -> gio trash, optional landrun sandbox on the wrapper.
"""
import os
import pty
import re
import select
import subprocess
import time

from . import config


class Terminal:
    """A single persistent shell. type(command) -> (exit, output)."""

    def __init__(self, cwd=None):
        self.interp = config.get("shell", "interpreter", "/bin/bash")
        self.cwd = cwd or config.get("shell", "cwd") or os.getcwd()
        self.max_output = int(config.get("shell", "max_output", 4000))
        self.quiet = float(config.get("shell", "quiet_exit", 0.6))
        self.timeout = float(config.get("shell", "timeout", 60))
        self.master, self.proc = self._spawn()

    def _spawn(self):
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            [self.interp, "--norc", "--noprofile", "-i"],
            stdin=slave, stdout=slave, stderr=slave,
            cwd=self.cwd, close_fds=True, preexec_fn=os.setsid,
            env={**os.environ, "PS1": "", "TERM": "dumb", "PROMPT_COMMAND": "",
                 "BASH_SILENCE_DEPRECATION_WARNING": "1"},
        )
        os.close(slave)
        # silence the terminal echo so we only read real command output
        try:
            os.write(master, b"stty -echo\n")
        except OSError:
            pass
        # wait for the interactive prompt to settle
        self._drain(master, proc, settle=0.4)
        return master, proc

    def _drain(self, master, proc, settle=None):
        """Read whatever is available until quiet for `settle` seconds."""
        settle = self.quiet if settle is None else settle
        chunks = []
        started = time.time()
        last = started
        while True:
            if proc.poll() is not None and not select.select([master], [], [], 0)[0]:
                break
            r, _, _ = select.select([master], [], [], 0.1)
            now = time.time()
            if r:
                try:
                    data = os.read(master, 4096)
                except OSError:
                    break
                if not data:
                    break
                chunks.append(data)
                last = now
            else:
                if (now - last) > settle:
                    break
                if (now - started) > self.timeout:
                    break
        return b"".join(chunks)

    def type(self, command):
        """Type one command into the living shell. Returns dict(exit, output, truncated)."""
        refusal = _guard_check(command)
        if refusal is not None:
            return {"exit": 126, "output": refusal, "truncated": False}
        cmd = _maybe_rewrite(command)
        # sentinel so we know when THIS command finished (unique per call)
        marker = "__MA_DONE_%d_%d__" % (os.getpid(), int(time.time() * 1000))
        try:
            os.write(self.master, (cmd + "\n").encode())
            # sentinel on its own line; "$?" is the command's exit code.
            line = 'printf "\\n' + marker + ':%s\\n" "$?"\n'
            os.write(self.master, line.encode())
        except OSError:
            self.master, self.proc = self._spawn()
            return {"exit": 137, "output": "[shell respawned after crash]", "truncated": False}

        raw = self._read_until(marker)
        text = raw.decode("utf-8", "replace")
        exit_code = _extract_exit(text, marker)
        text = _clean(text, cmd, marker)
        truncated = len(text) > self.max_output
        if truncated:
            text = text[:self.max_output] + "\n[... tronqué, %d octets]" % len(text)
        return {"exit": exit_code, "output": text, "truncated": truncated}

    def _read_until(self, marker):
        """Read master fd until the marker line appears or timeout."""
        buf = b""
        started = time.time()
        while True:
            r, _, _ = select.select([self.master], [], [], 0.2)
            if r:
                try:
                    data = os.read(self.master, 4096)
                except OSError:
                    break
                if not data:
                    break
                buf += data
                if marker.encode() in buf:
                    break
            if (time.time() - started) > self.timeout:
                break
        return buf

    def close(self):
        try:
            os.write(self.master, b"exit\n")
        except OSError:
            pass
        try:
            self.proc.wait(timeout=2)
        except Exception:
            self.proc.kill()
        try:
            os.close(self.master)
        except OSError:
            pass


# ── module-level default terminal (the one shared by the harness) ─────────────
_DEFAULT = None


def terminal(cwd=None):
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = Terminal(cwd)
    return _DEFAULT


def reset_terminal():
    global _DEFAULT
    if _DEFAULT is not None:
        _DEFAULT.close()
    _DEFAULT = None


# ── guards ────────────────────────────────────────────────────────────────────
def _guard_check(command):
    g = config.section("guard")
    if not g.get("enabled"):
        return None
    verb = _forbidden_hit(command, g.get("forbidden") or [])
    if verb:
        return "REFUSED by harness guard: '%s' is forbidden." % verb
    return None


def _maybe_rewrite(command):
    if config.get("guard", "rm_to_trash", False):
        return _rm_to_trash(command)
    return command


def _forbidden_hit(command, forbidden):
    for verb in forbidden:
        if re.search(r"(^|[;&|\s])" + re.escape(str(verb)) + r"(\s|$)", command):
            return str(verb)
    return None


def _rm_to_trash(command):
    def repl(m):
        seg = m.group(0)
        seg = re.sub(r"\brm\b", "gio trash", seg, count=1)
        seg = re.sub(r"\s+-[rfvdi]+", "", seg)
        return seg
    return re.sub(r"(?:^|(?<=[;&|]))\s*rm\b[^\n;|&]*", repl, command)


def _clean(text, cmd, marker):
    """With echo off, output is exactly what the command printed, then the sentinel line.
    Keep everything before the sentinel, trim the leading newline we injected."""
    idx = text.find(marker)
    if idx != -1:
        text = text[:idx]
    return text.strip("\r\n")


def _extract_exit(text, marker):
    m = re.search(re.escape(marker) + r":(\d+)", text)
    return int(m.group(1)) if m else 0


# ── one-shot run (tests / isolated calls) ─────────────────────────────────────
def run(command, cwd=None, timeout=None):
    """Run one isolated command in its own PTY. Return dict(exit, output, truncated, argv)."""
    s = config.section("shell")
    max_output = int(s.get("max_output", 4000))
    quiet = float(s.get("quiet_exit", 0.8))
    interp = s.get("interpreter", "/bin/bash")
    if timeout is None:
        timeout = float(s.get("timeout", 60))
    workdir = cwd or s.get("cwd") or os.getcwd()

    refusal = _guard_check(command)
    if refusal is not None:
        return {"exit": 126, "output": refusal, "truncated": False, "argv": []}
    command = _maybe_rewrite(command)
    argv = [interp, "-lc", command]

    master, slave = pty.openpty()
    proc = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave,
                            cwd=workdir, close_fds=True, preexec_fn=os.setsid)
    os.close(slave)

    chunks = []
    started = time.time()
    last = started
    try:
        while True:
            if proc.poll() is not None and not select.select([master], [], [], 0)[0]:
                break
            readable, _, _ = select.select([master], [], [], 0.2)
            now = time.time()
            if readable:
                try:
                    data = os.read(master, 4096)
                except OSError:
                    break
                if not data:
                    break
                chunks.append(data)
                last = now
            else:
                if proc.poll() is not None and (now - last) > quiet:
                    break
                if (now - started) > timeout:
                    proc.kill()
                    break
            if (now - started) > timeout:
                proc.kill()
                break
    finally:
        os.close(master)

    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()

    raw = b"".join(chunks)
    text = raw.decode("utf-8", "replace")
    truncated = False
    if len(text) > max_output:
        text = text[:max_output] + "\n[... tronqué, %d octets au total]" % len(raw)
        truncated = True
    return {"exit": proc.returncode, "output": text, "truncated": truncated, "argv": argv}
