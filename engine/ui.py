"""Shared UI state for the Cinnamon applet.

The harness writes state/ui.json on every event; the applet polls it. The applet writes
user messages to state/inbox.txt, which the harness reads. Flat files only (no sockets):
the same "everything goes through the terminal/files" rule.
"""
import json
import os
import time

from . import config

_LOCK = None


def _ui_path():
    p = config.abspath(config.get("ui", "path", "state/ui.json"), "state/ui.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def _inbox_path():
    p = config.abspath(config.get("ui", "inbox", "state/inbox.txt"), "state/inbox.txt")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def _blank():
    return {"ts": 0, "tokens": {"prompt": 0, "completion": 0, "total": 0, "cached": 0},
            "workers": [], "servers": [], "models": [], "messages": [], "tool_calls": [],
            "orchestrator": {"model": "", "provider": ""},
            "chat": {"no": 1, "since": 0, "chars": 0, "tokens": 0},
            "pending_for_user": 0, "thinking": False, "reasoning": "", "streaming": "",
            "speaking": False}


def _load():
    p = _ui_path()
    if not os.path.exists(p):
        return _blank()
    try:
        with open(p, encoding="utf-8") as fh:
            d = json.load(fh)
    except Exception:
        return _blank()
    base = _blank()
    base.update(d if isinstance(d, dict) else {})
    return base


def _save(d):
    d["ts"] = time.time()
    p = _ui_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False)
    os.replace(tmp, p)                     # atomic swap, applet never reads a half file


# ── tokens ──
def _chat_meta(d):
    """Session counter for the visible chat: number, start time, and usage since start."""
    c = d.get("chat")
    if not isinstance(c, dict) or "no" not in c:
        c = {"no": 1, "since": time.time(), "chars": 0, "tokens": 0}
        d["chat"] = c
    return c


def _rotate_if_needed(d):
    """Start a new numbered chat session once the current one crosses the token or char
    budget. The old thread is archived to one flat jsonl (no folder), the visible thread
    is cleared, and the session number goes up. Returns d (mutated in place)."""
    if not bool(config.get("chat", "enabled", True)):
        return d
    lim_tok = int(config.get("chat", "rotate_tokens", 200000))
    lim_chr = int(config.get("chat", "rotate_chars", 800000))
    c = _chat_meta(d)
    if c["tokens"] < lim_tok and c["chars"] < lim_chr:
        return d
    # archive the closed session on one line of a flat jsonl
    try:
        arch = config.abspath(config.get("chat", "archive", "state/chat_sessions.jsonl"),
                              "state/chat_sessions.jsonl")
        os.makedirs(os.path.dirname(arch), exist_ok=True)
        with open(arch, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"no": c["no"], "since": c["since"], "closed": time.time(),
                                 "tokens": c["tokens"], "chars": c["chars"],
                                 "messages": d.get("messages", [])}, ensure_ascii=False) + "\n")
    except Exception:
        pass
    d["messages"] = []
    d["pending_for_user"] = 0
    d["chat"] = {"no": int(c["no"]) + 1, "since": time.time(), "chars": 0, "tokens": 0}
    return d


def add_tokens(prompt=0, completion=0, cached=0):
    d = _load()
    t = d["tokens"]
    t["prompt"] += int(prompt or 0)
    t["completion"] += int(completion or 0)
    t["cached"] = int(t.get("cached", 0)) + int(cached or 0)
    t["total"] = t["prompt"] + t["completion"]
    c = _chat_meta(d)
    c["tokens"] += int(prompt or 0) + int(completion or 0)
    _rotate_if_needed(d)
    _save(d)


# ── workers / servers ──
def set_workers(names):
    d = _load()
    d["workers"] = list(names)
    _save(d)


def set_servers(servers):
    """servers = [{name, port|proc|unit|bin, up, idle}] — status probes for the panel."""
    d = _load()
    out = []
    for s in servers:
        e = {"name": s["name"], "up": bool(s.get("up")), "idle": bool(s.get("idle")),
             "line": int(s.get("line", 1) or 1)}
        for k in ("port", "proc", "unit", "bin"):
            if s.get(k) is not None:
                e[k] = s[k]
        out.append(e)
    d["servers"] = out
    _save(d)


def set_models(ids):
    """The curated model ids, for the applet's model dropdown."""
    d = _load()
    d["models"] = [str(x) for x in ids]
    _save(d)


def set_orchestrator(model, provider):
    d = _load()
    d["orchestrator"] = {"model": model, "provider": provider}
    _save(d)


def set_thinking(flag):
    """Toggle the 'model is thinking/writing' indicator the applet shows as animated … .
    When thinking goes False the live reasoning/streaming buffers are cleared too — else a
    leftover chain-of-thought keeps being served as the 'thinking' text and looks stuck."""
    d = _load()
    d["thinking"] = bool(flag)
    if not flag:
        d["reasoning"] = ""
        d["streaming"] = ""
    _save(d)


def set_reasoning(text):
    """Store the last chain-of-thought so the panel can show it in plain text under the reply."""
    d = _load()
    d["reasoning"] = str(text or "")
    _save(d)


def set_streaming(text: str):
    """Live buffer of the orchestrator's reply while it streams token-by-token (panel shows it
    growing). Empty string clears it once the final message is persisted."""
    d = _load()
    d["streaming"] = str(text or "")
    _save(d)


def set_speaking(flag):
    """True while the voice pipeline is playing a reply (app shows a Stop button)."""
    d = _load()
    flag = bool(flag)
    if d.get("speaking") == flag:
        return
    d["speaking"] = flag
    _save(d)


# ── message speak-hooks (decoupled: the daemon registers a voice callback) ──
_user_listeners = []


def on_user_message(fn):
    """Register fn(text) called whenever a message is addressed to the human."""
    if fn not in _user_listeners:
        _user_listeners.append(fn)


def _emit_user(text):
    for fn in list(_user_listeners):
        try:
            fn(str(text))
        except Exception:
            pass


# ── messages / tool calls (ring, bounded) ──
def _max(kind):
    return int(config.get("limits", "ui_max_%s" % kind, 200))


def add_message(agent, text, kind="msg", for_user=False, reasoning=""):
    """Append a message to the UI feed. for_user=True -> it's addressed to the human.
    `reasoning` is stored ON the message so it stays attached to its turn (never floats)."""
    d = _load()
    entry = {"ts": time.time(), "agent": agent, "kind": kind, "text": str(text)}
    if reasoning:
        entry["reasoning"] = str(reasoning)
    # Startup/status bubble ("Maya est prête.") must not pile up across daemon restarts:
    # drop any earlier identical one so only the freshest stays on screen.
    if for_user and kind == "to_user" and str(text).strip():
        d["messages"] = [m for m in d["messages"]
                         if not (m.get("kind") == "to_user" and m.get("text") == str(text))]
    d["messages"].append(entry)
    d["messages"] = d["messages"][-_max("messages"):]
    c = _chat_meta(d)
    c["chars"] += len(entry["text"]) + len(str(agent))
    _rotate_if_needed(d)
    if for_user:
        d["pending_for_user"] = int(d.get("pending_for_user", 0)) + 1
    _save(d)
    if for_user and str(text).strip():
        _emit_user(text)


def tool_meta(command, agent=""):
    """Derive a clear tool name, an emoji and the touched file from a raw command.

    Returns {"tool": str, "emoji": str, "file": str}. Pure, no side effects.
    """
    cmd = str(command or "").strip()
    first = cmd.split()[0] if cmd.split() else ""
    base = os.path.basename(first) if first else ""
    low = cmd.lower()
    file = ""
    # premiere cible plausible : un chemin absolu ou relatif present dans la commande
    import re as _re
    for tok in _re.split(r"\s+", cmd):
        tok = tok.strip("'\";|&<>()")
        if not tok or tok.startswith("-"):
            continue
        if "/" in tok or tok.endswith((".py", ".sh", ".txt", ".md", ".js", ".kt", ".cs", ".json", ".yaml", ".yml", ".db")):
            file = tok
            break
    # table (mots-cles -> emoji, nom lisible) ; premier match gagne
    rules = [
        (("pytest", "unittest", "test"), "🧪", "test"),
        (("git",), "🌿", "git"),
        (("gradle", "assemble", "build"), "🔨", "build"),
        (("adb", "install", "apk"), "📲", "android"),
        (("curl", "wget", "http"), "🌐", "web"),
        (("pip", "apt", "npm", "install"), "📦", "install"),
        (("systemctl", "service", "journalctl"), "⚙️", "service"),
        (("ps ", "pgrep", "kill", "ss ", "top", "htop"), "📊", "process"),
        (("cat ", "less", "head ", "tail ", "read", "grep", "rg ", "find ", "search"), "🔎", "lecture"),
        (("mkdir", "cp ", "mv ", "ln ", "chmod", "gio"), "📁", "fichiers"),
        (("python", "py ", "python3"), "🐍", "python"),
        (("node", "npm", "deno", "bun"), "🟢", "node"),
        (("krita", "kri ", "comfy", "blender", "mesh"), "🎨", "graphique"),
        (("cd ", "pwd", "ls ", "ls$"), "📂", "navigation"),
        (("echo", "printf"), "💬", "echo"),
    ]
    emoji, tool = "💻", (base or "shell")
    for keys, em, nm in rules:
        if any(k in low for k in keys):
            emoji, tool = em, nm
            break
    return {"tool": tool, "emoji": emoji, "file": file}


def add_tool_call(agent, command, result="", ts=None, dur=None):
    d = _load()
    cut = int(config.get("limits", "ui_preview", 500))
    meta = tool_meta(command, agent)
    entry = {"ts": float(ts) if ts else time.time(), "agent": agent, "command": str(command)[:cut],
             "result": str(result)[:cut], "tool": meta["tool"], "emoji": meta["emoji"],
             "file": meta["file"], "done": True}
    if dur is not None:                     # real wall-clock duration (covers sleep/long shell)
        entry["dur"] = round(float(dur), 2)
    d["tool_calls"].append(entry)
    d["tool_calls"] = d["tool_calls"][-_max("tool_calls"):]
    _save(d)


def begin_tool_call(agent, command):
    """Open a running tool call right as the command arrives. Returns its id so the
    UI can show a live chrono (ts..now) until end_tool_call stamps the final duration."""
    d = _load()
    cut = int(config.get("limits", "ui_preview", 500))
    meta = tool_meta(command, agent)
    tid = "%d-%d" % (int(time.time() * 1000), len(d.get("tool_calls", [])))
    entry = {"id": tid, "ts": time.time(), "agent": agent, "command": str(command)[:cut],
             "result": "", "tool": meta["tool"], "emoji": meta["emoji"],
             "file": meta["file"], "done": False}
    d["tool_calls"].append(entry)
    d["tool_calls"] = d["tool_calls"][-_max("tool_calls"):]
    _save(d)
    return tid


def end_tool_call(tid, result="", dur=None):
    """Close a running tool call: store its output, dur (secs) and done=True."""
    d = _load()
    cut = int(config.get("limits", "ui_preview", 500))
    for c in reversed(d.get("tool_calls", [])):
        if c.get("id") == tid:
            c["result"] = str(result)[:cut]
            c["done"] = True
            dur = float(dur) if dur is not None else (time.time() - float(c.get("ts", time.time())))
            c["dur"] = round(dur, 2)
            break
    _save(d)


# ── inbox (applet -> harness): one user message per line ──
def pop_inbox():
    """Return and consume all pending user messages written by the applet."""
    p = _inbox_path()
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as fh:
        lines = [ln.rstrip("\n") for ln in fh if ln.strip()]
    open(p, "w", encoding="utf-8").close()   # truncate
    return lines
