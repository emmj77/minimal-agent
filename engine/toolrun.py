"""Run one catalogue tool by name: route COMMAND -> shell, or machine:op -> bridge.

The tool.db index now carries the full body (command / machine / op / rules_json /
args_json), so toolrun() reads everything from one fast SQLite lookup — no walk of the
source YAML tree, no dependency on any external project. Dispatch: a shell command runs
under bash -c; a machine:op goes over engine.bridge.

No runtime/daemon imports here — config and bridge only, so there is no cycle.
"""
import json
import os
import re
import shlex
import sqlite3
import subprocess

from . import bridge, config, shell


def _db_path():
    return config.abspath(str(config.get("tools", "db_path", "state/tool.db")), "state/tool.db")


def _row(name):
    """_row("cut_subject_img"): the full tool row (by name or id), or None."""
    path = _db_path()
    if not os.path.exists(path):
        return None
    conn = sqlite3.connect(path)
    try:
        cols = [c[1] for c in conn.execute("PRAGMA table_info(tools)").fetchall()]
        if not cols:
            return None
        got = conn.execute("SELECT * FROM tools WHERE name=? OR id=?",
                           (str(name), str(name))).fetchone()
        return dict(zip(cols, got)) if got else None
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def _json(value, fallback):
    """Parse a JSON text column (args_json / rules_json); fallback if empty or bad."""
    if value in (None, "", b""):
        return fallback
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return fallback


def _expected_args(args_list):
    """Declared argument names, in order, from the ARGS list of {name,...}."""
    names = []
    for spec in (args_list if isinstance(args_list, list) else []):
        if isinstance(spec, dict) and spec.get("name"):
            names.append(str(spec["name"]))
    return names


_METACHAR = re.compile(r"[;|&$`><\s]")


def _in_quotes(template, pos):
    """Is pos inside a shell quote? A bare shell word is not."""
    quote = None
    for char in template[:pos]:
        if quote is None:
            if char in "\"'":
                quote = char
        elif char == quote:
            quote = None
    return quote is not None


def _substitute(command, values):
    """Fill {{name}} in the body. A value carrying a shell metacharacter that would land in
    a bare shell word is shlex.quoted; a value already inside quotes is inserted raw (the
    bodies were written to receive it that way)."""
    template = str(command)
    present = set(re.findall(r"\{\{(\w+)\}\}", template))
    line = template
    for name in present:
        raw = values.get(name, "")
        text = ("1" if raw else "0") if isinstance(raw, bool) else str(raw)
        token = "{{" + name + "}}"
        if text and _METACHAR.search(text):
            out, start = "", 0
            while True:
                at = line.find(token, start)
                if at < 0:
                    out += line[start:]
                    break
                out += line[start:at]
                out += text if _in_quotes(line, at) else shlex.quote(text)
                start = at + len(token)
            line = out
        else:
            line = line.replace(token, text)
    return line.strip()


def toolrun(name, args=None, cwd=None):
    """toolrun("cut_subject_img", {"source": "x.png"}): run one tool, never raise.

    Returns {'ok': bool, 'result': str, 'why': str}. COMMAND -> bash, machine:op -> bridge.
    """
    given = dict(args or {})
    row = _row(name)
    if row is None:
        return {"ok": False, "result": "", "why": "unknown tool"}

    args_list = _json(row.get("args_json"), [])
    declared = _expected_args(args_list)
    if declared:
        values = {k: given.get(k, "") for k in declared}
        values.update({k: v for k, v in given.items() if k not in declared})
    else:
        values = given

    command = str(row.get("command") or "").strip()
    machine = str(row.get("machine") or "").strip()
    op = str(row.get("op") or "").strip()
    rules = _json(row.get("rules_json"), {})
    if not isinstance(rules, dict):
        rules = {}
    timeout = int((rules or {}).get("timeout") or 0) or None

    if command:
        script = _substitute(command, values)
        # same guard as the interactive shell: forbidden verbs refused, rm -> gio trash
        refusal, script = shell.guard_command(script)
        if refusal is not None:
            return {"ok": False, "result": "", "why": refusal}
        env = dict(os.environ)
        env.setdefault("MA_ROOT", config.root())
        # expose les tokens outils (.env) à toute commande : git clone / hf download / curl GitHub
        for env_name, secret_name in (("HF_TOKEN", "hf_token"),
                                      ("HUGGING_FACE_HUB_TOKEN", "hf_token"),
                                      ("GITHUB_TOKEN", "github_token"),
                                      ("GH_TOKEN", "github_token")):
            val = config.secret(secret_name)
            if val and not env.get(env_name):
                env[env_name] = val
        # many tools call $(msg KEY ...) for their error strings -> provide the shim
        # (reads assets/texts.tsv) so they work without any LA dependency.
        if "$(msg " in script or "msg_has " in script:
            shim = os.path.join(os.path.dirname(os.path.abspath(__file__)), "msgshim.sh")
            if os.path.exists(shim):
                script = "source %s\n%s" % (shlex.quote(shim), script)
        try:
            done = subprocess.run(
                ["bash", "-c", script],
                capture_output=True, text=True,
                timeout=timeout or 120,
                cwd=cwd or None,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "result": "", "why": "timeout %ss" % (timeout or 120)}
        except (OSError, ValueError) as fault:
            return {"ok": False, "result": "", "why": "spawn fault: %s" % fault}
        out = (done.stdout or "") + ((done.stderr or "") if done.returncode else "")
        if done.returncode == 0:
            return {"ok": True, "result": out, "why": ""}
        return {"ok": False, "result": out, "why": "exit %s" % done.returncode}

    if machine and op:
        try:
            return bridge.bridge_call(machine, op, values, timeout, str(name))
        except Exception as err:
            return {"ok": False, "result": "", "why": "bridge fault: %s" % err}

    return {"ok": False, "result": "", "why": "tool has neither command nor machine:op"}
