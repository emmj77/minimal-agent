"""PTY shell — the single, persistent action surface.

Terminal: ONE real pseudo-terminal kept alive across commands. Whatever an agent "types"
goes into the same living shell (cd persists, env persists), exactly like a human at the
keyboard. Output is read reactively (select on the master fd) and truncated before it
reaches a model's context.

Guards (harness-level, off by default in config): refuse forbidden verbs, rm -> gio trash.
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

    def __init__(self, cwd=None, sandbox=None):
        self.interp = config.get("shell", "interpreter", "/bin/bash")
        self.cwd = cwd or config.get("shell", "cwd") or os.getcwd()
        self.max_output = int(config.get("shell", "max_output", 4000))
        # where to dump FULL output when it exceeds max_output (model can grep it later).
        # empty/None = no offload (just head+tail).
        self.offload_dir = config.get("shell", "offload_dir", "") or None
        self.quiet = float(config.get("shell", "quiet_exit", 0.6))
        self.timeout = float(config.get("shell", "timeout", 60))
        self.buf = int(config.get("limits", "pty_read_buffer", 4096))
        self.poll = float(config.get("limits", "pty_poll", 0.2))
        self.settle = float(config.get("limits", "pty_settle", 0.4))
        self.sandbox = sandbox or {}          # landrun rules for this agent, or {} = free
        self.master, self.proc = self._spawn()

    def _spawn(self):
        argv = [self.interp, "--norc", "--noprofile", "-i"]
        wrapped = self._landrun_argv()
        if wrapped:
            argv = wrapped + ["--"] + argv
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            argv,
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
        settle = self.settle
        if self.sandbox.get("active"):
            settle = max(settle, float(config.get("limits", "pty_settle_sandbox", 1.5)))
        self._drain(master, proc, settle=settle)
        # handshake: prove the shell is ready AND echo is off before any real command.
        # Under the landrun wrapper bash starts slower; without this the first type() races
        # the startup and reads the echoed printf instead of the output.
        for _ in range(8):
            hs = "__MA_HS_%d__" % int(time.time() * 1000)
            try:
                os.write(master, b"stty -echo; printf '%s:%s\\n' " + hs.encode() + b" \"$?\"\n")
            except OSError:
                break
            time.sleep(0.15)
            buf = b""
            deadline = time.time() + 1.0
            pat = re.compile(re.escape(hs) + r":\d+")
            while time.time() < deadline:
                if select.select([master], [], [], 0.1)[0]:
                    try:
                        buf += os.read(master, 4096)
                    except OSError:
                        break
                if pat.search(buf.decode("utf-8", "replace")):
                    break
            if pat.search(buf.decode("utf-8", "replace")):
                break
        return master, proc

    def _landrun_argv(self):
        """Build the landrun prefix that confines this shell, or None to run free.
        Rules: read_write (dirs the worker may write), read (extra read dirs), network flag."""
        if not self.sandbox.get("active"):
            return None
        tool = self.sandbox.get("tool", "landrun")
        argv = [tool, "--rox", "/usr", "--ro", "/etc", "--ro", "/proc", "--ro", "/sys",
                "--ro", "/dev", "--rw", "/dev/null"]
        if self.sandbox.get("network"):
            argv.append("--unrestricted-network")
        for d in self.sandbox.get("read") or []:
            argv += ["--ro", d]
        for d in self.sandbox.get("read_write") or []:
            argv += ["--rw", d]
        argv += ["--ldd", "--add-exec"]
        return argv

    def _drain(self, master, proc, settle=None):
        """Read whatever is available until quiet for `settle` seconds."""
        settle = self.quiet if settle is None else settle
        chunks = []
        started = time.time()
        last = started
        while True:
            if proc.poll() is not None and not select.select([master], [], [], 0)[0]:
                break
            r, _, _ = select.select([master], [], [], self.poll)
            now = time.time()
            if r:
                try:
                    data = os.read(master, self.buf)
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
        refusal = self._guard_check(command)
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
        text, truncated, logpath = _shrink(
            text, self.max_output,
            offload_dir=getattr(self, "offload_dir", None))
        res = {"exit": exit_code, "output": text, "truncated": truncated}
        if logpath:
            res["log"] = logpath
        return res

    def _read_until(self, marker):
        """Read master fd until the REAL sentinel result line (marker:<digits>) appears or
        timeout. Match marker:<digits>, not the bare marker: an echoed copy of the printf
        command also carries the marker literal and would make us stop too early."""
        pat = re.compile(re.escape(marker) + r":\d+")
        buf = b""
        started = time.time()
        while True:
            r, _, _ = select.select([self.master], [], [], self.poll)
            if r:
                try:
                    data = os.read(self.master, self.buf)
                except OSError:
                    break
                if not data:
                    break
                buf += data
                if pat.search(buf.decode("utf-8", "replace")):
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


    def _guard_check(self, command):
        """Per-terminal guard: forbidden verbs, sleep ban, and the project's mkdir/net bans."""
        g = config.section("guard")
        if g.get("enabled"):
            verb = _forbidden_hit(command, g.get("forbidden") or [])
            if verb:
                return "REFUSED by harness guard: '%s' is forbidden." % verb
            if re.search(r"\bsleep\s+([3-9]\d*|[1-9]\d+)\b", command):
                return ("REFUSED: never wait with sleep. The harness runs the worker and wakes "
                        "you when it reports — just end your turn.")
        if self.sandbox.get("active"):
            if not self.sandbox.get("create_folder", True):
                if re.search(r"(^|[;&|]\s*)\s*mkdir\b", command):
                    return "REFUSED: this project forbids creating folders (create_folder: false)."
            if not self.sandbox.get("network", False):
                if re.search(r"(^|[;&|]\s*)\s*(curl|wget|nc|ssh|scp|ftp)\b", command):
                    return "REFUSED: network is disabled for this project."
        return None


# ── module-level terminals, one per key (agent name) ─────────────────────────
_TERMS = {}


def terminal(cwd=None, key="_default", sandbox=None):
    """Return (creating if needed) the PTY for `key`. Distinct keys => distinct shells, so each
    agent (worker vs orchestrator) keeps its own sandbox rules and its own cwd."""
    if key not in _TERMS:
        _TERMS[key] = Terminal(cwd, sandbox=sandbox)
    return _TERMS[key]


def reset_terminal(key=None):
    """Close one terminal (by key) or all of them."""
    global _TERMS
    if key is None:
        for t in _TERMS.values():
            t.close()
        _TERMS = {}
    elif key in _TERMS:
        _TERMS[key].close()
        del _TERMS[key]


def _maybe_rewrite(command):
    if config.get("guard", "rm_to_trash", False):
        return _rm_to_trash(command)
    return command


def guard_command(command):
    """Apply the shared guard to a command run OUTSIDE the PTY (e.g. toolrun's bash -c).
    Returns (refusal, rewritten): refusal is a string to abort with, or None to proceed;
    rewritten is the rm->gio-trash-rewritten command (same rules the interactive shell uses)."""
    g = config.section("guard")
    if g.get("enabled"):
        verb = _forbidden_hit(command, g.get("forbidden") or [])
        if verb:
            return ("REFUSED by harness guard: '%s' is forbidden." % verb), command
    return None, _maybe_rewrite(command)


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


_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def _dedup(lines):
    """Collapse runs of consecutive identical lines into one + a count marker."""
    out, i, n = [], 0, len(lines)
    while i < n:
        j = i
        while j + 1 < n and lines[j + 1] == lines[i]:
            j += 1
        if j > i:
            out.append("%s  [×%d]" % (lines[i], j - i + 1))
        else:
            out.append(lines[i])
        i = j + 1
    return out


def _shrink(text, max_chars, offload_dir=None):
    """Deterministic shrink (0 token) BEFORE the model sees a command output.

    1) strip ANSI colour codes  2) collapse consecutive duplicate lines  3) if still longer
    than max_chars, keep head+tail (so the ERROR at the end survives) and, when offload_dir
    is set, write the FULL cleaned output to a file and point the model at it for digging.
    Returns (shown_text, truncated, logpath_or_None)."""
    clean = _ANSI.sub("", text.replace("\r", ""))
    clean = "\n".join(_dedup(clean.split("\n")))
    if len(clean) <= max_chars:
        return clean, False, None
    logpath = None
    if offload_dir:
        try:
            os.makedirs(offload_dir, exist_ok=True)
            logpath = os.path.join(offload_dir, "cmd_%d.log" % int(time.time() * 1000))
            with open(logpath, "w", encoding="utf-8") as f:
                f.write(clean)
        except Exception:
            logpath = None
    head = int(max_chars * 0.55)
    tail = max_chars - head
    hint = "\n[... %d octets, %d lignes — fin gardée" % (len(clean), clean.count("\n") + 1)
    hint += (" ; complet: %s ]\n" % logpath) if logpath else " ]\n"
    shown = clean[:head] + hint + clean[-tail:]
    return shown, True, logpath


def _clean(text, cmd, marker):
    """Cut at the REAL sentinel result line (marker:<digits>) then drop leading echoed lines.
    Under the landrun wrapper echo cannot be disabled (bash lacks a controlling tty), so the
    typed command AND the sentinel printf are echoed back before the real output. We strip
    leading lines that equal the command or carry the marker literal (the echoed printf)."""
    m = re.search(re.escape(marker) + r":\d+", text)
    if m:
        text = text[:m.start()]
    text = text.replace("\r", "")
    # bash -i ignores an empty PS1 and shows its default prompt (bash-5.2$); strip it.
    text = re.sub(r"bash-[\d.]+\$ ", "", text)
    lines = text.split("\n")
    last_echo = -1
    for i, ln in enumerate(lines):
        if marker in ln or ln.strip() == cmd.strip():
            last_echo = i
    if last_echo >= 0:
        lines = lines[last_echo + 1:]
    return "\n".join(lines).strip("\n")


def _extract_exit(text, marker):
    m = re.search(re.escape(marker) + r":(\d+)", text)
    return int(m.group(1)) if m else 0
