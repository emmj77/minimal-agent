"""PTY shell: the agent's only action surface.

A command is written into a real pseudo-terminal and read reactively (select on the
master fd) until the child exits or goes quiet. Output is truncated before it reaches
the model's context.

Two harness-level guards live here, both driven by ma_config.yaml and both off by
default: a light `guard` (refuse forbidden verbs, rm -> gio trash) and the real
boundary, a `landrun` wrapper that uses the kernel's Landlock to grant access
explicitly (deny-by-default): anything not listed is simply not reachable.
"""
import os
import re
import select
import subprocess
import time
import pty

from . import config


def run(command, cwd=None, timeout=None):
    """Run `command` in a PTY. Return dict(exit, output, truncated, argv)."""
    s = config.section("shell")
    max_output = int(s.get("max_output", 4000))
    quiet = float(s.get("quiet_exit", 0.8))
    interp = s.get("interpreter", "/bin/bash")
    if timeout is None:
        timeout = float(s.get("timeout", 60))
    workdir = cwd or s.get("cwd") or os.getcwd()

    argv, refusal = _build(command, interp)
    if refusal is not None:
        return {"exit": 126, "output": refusal, "truncated": False, "argv": []}

    master, slave = pty.openpty()
    proc = subprocess.Popen(
        argv,
        stdin=slave, stdout=slave, stderr=slave,
        cwd=workdir, close_fds=True, preexec_fn=os.setsid,
    )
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


def _build(command, interp):
    """Return (argv, refusal). refusal is a message string if the guard blocks it."""
    g = config.section("guard")
    if g.get("enabled"):
        verb = _forbidden_hit(command, g.get("forbidden") or [])
        if verb:
            return None, "REFUSED by harness guard: '%s' is forbidden." % verb
        if g.get("rm_to_trash"):
            command = _rm_to_trash(command)

    base = [interp, "-lc", command]
    sb = config.section("sandbox")
    if not sb.get("enabled"):
        return base, None

    tool = sb.get("tool", "landrun")
    argv = [tool]
    for p in sb.get("read_only") or []:
        argv += ["--ro", str(p)]
    for p in sb.get("read_exec") or []:
        argv += ["--rox", str(p)]
    for p in sb.get("read_write") or []:
        argv += ["--rwx", str(p)]
    argv += ["--"] + base
    return argv, None


def _forbidden_hit(command, forbidden):
    for verb in forbidden:
        if re.search(r"(^|[;&|\s])" + re.escape(str(verb)) + r"(\s|$)", command):
            return str(verb)
    return None


def _rm_to_trash(command):
    """Best-effort: route `rm` to `gio trash` so nothing is ever really deleted.
    Flags like -rf are dropped; gio trash takes paths only."""
    def repl(m):
        seg = m.group(0)
        seg = re.sub(r"\brm\b", "gio trash", seg, count=1)
        seg = re.sub(r"\s+-[rfvdi]+", "", seg)
        return seg
    return re.sub(r"(?:^|(?<=[;&|]))\s*rm\b[^\n;|&]*", repl, command)
