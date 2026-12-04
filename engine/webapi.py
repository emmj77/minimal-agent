"""webapi — the single HTTP door `/api` for the mobile app (Ma Agent).

One source of truth: this server reads state/ui.json and writes state/inbox.txt, the SAME
flat files the GTK panel uses. The phone and the desktop therefore never diverge — they
read one state, they post to one inbox. No second database, no second queue.

Routes (the contract the Android Bridge speaks):
  GET  /api           -> full state (turn, model, usage, agents, thinking, timeline,
                         skills, projects, engines, head.sections, thread, spoken, ...)
  GET  /api?lite=1    -> the light payload the phone polls during a turn
                         (thread, timeline, thinking, journal)
  GET  /ping          -> {ok, at}
  POST /api  {gesture,args}:
        user_say  {text}        append to inbox, wait for the reply, return it (synchronous)
        engine_take {alias}      set the orchestrator model override
        chat_post {to,body}      not wired yet (returns ok=false, honest)
        voice_hear / voice_say   not wired yet (the sound pipeline is the next step)
        client_note {text}       accepted, dropped

Run:  python3 -m engine.webapi        (port from config web.port, default 8771)
"""
import json
import os
import hmac
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from . import agentdb, config, project, ui

MAX_BODY = 1 << 20   # 1 MiB : plafond du corps POST (aucune requête légitime ne le dépasse)

# how long a user_say waits for the orchestrator's reply before returning what it has
_REPLY_TIMEOUT = float(config.get("web", "reply_timeout_s", 170))


def _mute_flag_path():
    return config.abspath(config.get("voice", "mute_flag", "state/voice_muted"),
                          "state/voice_muted")


def _is_muted():
    return os.path.exists(_mute_flag_path())


def _set_muted(flag):
    """Create/remove the mute flag file the voice pipeline checks. Returns the state."""
    p = _mute_flag_path()
    try:
        if flag and not os.path.exists(p):
            open(p, "w").close()
        elif not flag and os.path.exists(p):
            os.remove(p)
    except Exception:
        pass
    return _is_muted()


def _version():
    try:
        head = os.path.join(config.root(), ".git", "HEAD")
        with open(head) as fh:
            ref = fh.read().strip()
        if ref.startswith("ref:"):
            with open(os.path.join(config.root(), ".git", ref.split(":", 1)[1].strip())) as fh:
                return fh.read().strip()[:7]
        return ref[:7]
    except Exception:
        return "ma"


def _thread(msgs, tool_calls=None):
    """Messages -> the thread the phone draws: role user/assistant, steps kept per turn.

    Tool calls are attached to the assistant message that immediately follows them
    (chronologically), so the phone can draw them inside that reply's bubble.
    """
    calls = sorted((tool_calls or []), key=lambda t: t.get("ts", 0))
    out = []
    used = set()
    for m in msgs:
        role = "user" if (m.get("kind") == "from_user" or m.get("agent") == "moi") else "assistant"
        item = {"role": role, "text": m.get("text", ""), "ts": m.get("ts", 0)}
        if m.get("reasoning"):
            item["reasoning"] = m["reasoning"]
        # pour un message assistant, ramasse les appels d'outil posterieurs au message
        # precedent et anterieurs (ou egaux) a celui-ci
        if role == "assistant":
            steps = []
            mts = m.get("ts", 0)
            for c in calls:
                if id(c) in used:
                    continue
                if c.get("ts", 0) <= mts:
                    meta = {"tool": c.get("tool", ""), "emoji": c.get("emoji", ""),
                            "file": c.get("file", "")}
                    if not (meta["tool"] and meta["emoji"]):
                        # vieux event sans meta : on la derive a la volee
                        meta = ui.tool_meta(c.get("command", ""), c.get("agent", ""))
                    steps.append({"kind": "tool", "ts": c.get("ts", 0), "dur": c.get("dur"),
                                  "done": c.get("done", True),
                                  "agent": c.get("agent", ""), "command": c.get("command", ""),
                                  "tool": meta["tool"], "emoji": meta["emoji"],
                                  "file": meta["file"]})
                    used.add(id(c))
            if steps:
                item["steps"] = steps
        out.append(item)
    return out


def _enrich(t):
    """Return {tool, emoji, file} for a tool_call, deriving from the command if the
    stored event predates those fields."""
    tool, emoji, file = t.get("tool", ""), t.get("emoji", ""), t.get("file", "")
    if not (tool and emoji):
        meta = ui.tool_meta(t.get("command", ""), t.get("agent", ""))
        tool, emoji, file = meta["tool"], meta["emoji"], meta["file"]
    return {"tool": tool, "emoji": emoji, "file": file}


def _feed_row(t):
    """One terminal-feed entry: agent, command, time, done flag, and derived tool meta."""
    m = _enrich(t)
    return {"kind": t.get("agent", ""), "text": t.get("command", ""),
            "ts": t.get("ts", 0), "dur": t.get("dur"), "done": t.get("done", True),
            "tool": m["tool"], "emoji": m["emoji"], "file": m["file"]}


def _timeline(d, msgs):
    """Recent tool calls, in the shape the phone's timeline reads."""
    out = []
    for t in (d.get("tool_calls") or [])[-40:]:
        m = _enrich(t)
        out.append({"agent": t.get("agent", ""), "command": t.get("command", ""),
                    "result": t.get("result", ""), "ts": t.get("ts", 0), "dur": t.get("dur"),
                    "done": t.get("done", True),
                    "tool": m["tool"], "emoji": m["emoji"], "file": m["file"], "kind": "tool"})
    return out


def _head_sections(d):
    """The labelled sections the Bridge.legacy() reads by exact label."""
    proj = project.active()
    proj_name = (proj or {}).get("name") or (proj or {}).get("slug") or "—"
    workers = d.get("workers") or []
    return [
        {"label": "THE ACTIVE PROJECT", "body": proj_name},
        {"label": "THE ACTIVE SKILL", "body": "—"},
        {"label": "THE AGENTS", "body": "\n".join(workers) if workers else ""},
        {"label": "THE LOADED SKILL PLAN", "body": ""},
    ]


_BOARD_CACHE = {"at": 0.0, "data": []}


def _board_cached():
    """Machine state (GPU/RAM/network/system) for the Info page, cached ~2s (nvidia-smi cost)."""
    now = time.time()
    if now - _BOARD_CACHE["at"] < 2.0 and _BOARD_CACHE["data"]:
        return _BOARD_CACHE["data"]
    try:
        from . import board
        data = board.sections()
    except Exception:
        data = []
    _BOARD_CACHE["at"] = now
    _BOARD_CACHE["data"] = data
    return data


def _state():
    d = ui._load()
    msgs = d.get("messages") or []
    orch = d.get("orchestrator") or {}
    tokens = d.get("tokens") or {}
    thinking_on = bool(d.get("thinking"))
    streaming = d.get("streaming") or ""
    reasoning = d.get("reasoning") or ""
    thinking_text = streaming or reasoning

    try:
        skills = [{"id": s["id"], "title": s.get("title", ""), "description": s.get("description", "")}
                  for s in agentdb.skills_all()]
    except Exception:
        skills = []
    try:
        projects = agentdb.projects_all()
    except Exception:
        projects = []

    models = d.get("models") or []
    active_model = orch.get("model", "")
    engines = [{"alias": m, "model": m, "active": m == active_model} for m in models]

    try:
        from . import todo as _todo
        _tasks = {a["worker"]: a["title"] for a in _todo.active()}
    except Exception:
        _tasks = {}
    agents = []
    for w in (d.get("workers") or []):
        agents.append({"name": w, "role": "worker", "active": True, "pid": None,
                       "task": _tasks.get(w, "")})
    agents.insert(0, {"name": "orchestrator", "role": "orchestrator", "active": thinking_on,
                      "pid": None, "task": ""})

    return {
        "at": d.get("ts", time.time()),
        "version": _version(),
        "turn": {"status": "busy" if thinking_on else "idle", "running": thinking_on},
        "model": {"alias": active_model, "provider": orch.get("provider", "")},
        "usage": {"prompt": tokens.get("prompt", 0), "out": tokens.get("completion", 0),
                  "session": tokens.get("total", 0), "turn": 0},
        "agents": agents,
        "main": "orchestrator",
        "chat": d.get("chat") or {"no": 1},
        "thinking": {"text": thinking_text},
        "timeline": _timeline(d, msgs),
        "skills": skills,
        "projects": projects,
        "project": (project.active() or {}).get("name") or "",
        "servers": d.get("servers") or [],
        "board": _board_cached(),
        "engines": engines,
        "head": {"sections": _head_sections(d)},
        "thread": _thread(msgs, d.get("tool_calls")),
        "spoken": {},
        "speaking": bool(d.get("speaking")),
        "muted": _is_muted(),
        "terminal": {"feed": [_feed_row(t) for t in (d.get("tool_calls") or [])[-40:]]},
    }


def _lite():
    d = ui._load()
    msgs = d.get("messages") or []
    return {
        "thread": _thread(msgs, d.get("tool_calls")),
        "timeline": _timeline(d, msgs),
        "thinking": {"text": (d.get("streaming") or d.get("reasoning") or "")},
        "journal": [{"kind": t.get("agent", ""), "text": t.get("command", "")}
                    for t in (d.get("tool_calls") or [])[-40:]],
    }


def _append_inbox(text):
    p = config.abspath(config.get("ui", "inbox", "state/inbox.txt"), "state/inbox.txt")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(str(text).replace("\n", " ").strip() + "\n")


def _wait_reply(baseline_ts, timeout):
    """Block until the orchestrator posts a to_user message newer than baseline_ts."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        d = ui._load()
        for m in reversed(d.get("messages") or []):
            if (m.get("kind") == "to_user" or m.get("agent") == "orchestrator") \
                    and float(m.get("ts", 0)) > baseline_ts:
                return m.get("text", "")
        time.sleep(0.3)
    return ""


def _user_say(text):
    d = ui._load()
    base = max([float(m.get("ts", 0)) for m in (d.get("messages") or [])] or [time.time()])
    _append_inbox(text)
    reply = _wait_reply(base, _REPLY_TIMEOUT)
    ok = bool(reply)
    return {"ok": ok, "text": text,
            "turn": {"reply": reply, "said": text},
            "response": reply}


def _engine_take(alias):
    """Persist the orchestrator model override (read live by config.get)."""
    p = os.path.join(config.root(), "state", "overrides.json")
    try:
        with open(p) as fh:
            obj = json.load(fh) or {}
    except Exception:
        obj = {}
    obj["roles.orchestrator.model"] = alias
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False)
    os.replace(tmp, p)
    return {"ok": True, "alias": alias}


def _tts_synth(text):
    """Synthesise speech via the ma-tts service (:8092) and return the wav basename ('' if
    it produced nothing). The service answers the contract line 'speech : /path/x.wav'."""
    import urllib.request
    port = int(config.get("voice", "tts_port", 8092))
    body = json.dumps({"text": str(text)}).encode("utf-8")
    req = urllib.request.Request("http://127.0.0.1:%d/voice_text" % port, data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        ans = r.read().decode("utf-8", "replace")
    path = ans.split(":", 1)[1].strip() if ":" in ans else ""
    return os.path.basename(path) if path else ""


def _gesture(gesture, args):
    g = (gesture or "").strip()
    args = args or {}
    if g == "user_say":
        return _user_say(args.get("text", ""))
    if g == "engine_take":
        return _engine_take(args.get("alias", ""))
    if g == "client_note":
        return {"ok": True}
    if g == "gmail_digest":
        # the app's Gmail shortcut: recent unread messages as a compact list
        try:
            import engine.gmail as gmail
            from . import google_oauth as gauth
            if not gauth.available() or not gauth.access_token():
                return {"ok": False, "error": "Gmail non connecte"}
            d = gmail.digest()
            return {"ok": True, "count": d["count"], "messages": d["messages"]}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    if g == "interrupt":
        # barge-in: drop the signal the daemon watches to stop the voice
        try:
            p = config.abspath("state/interrupt", "state/interrupt")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as fh:
                fh.write("1")
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    if g == "voice_hear":
        return {"ok": False, "text": "", "error": "voice_hear non branché"}
    if g == "voice_say":
        text = str(args.get("text", "")).strip()
        if not text:
            return {"ok": False, "text": "", "error": "text vide"}
        try:
            name = _tts_synth(text)
        except Exception as e:
            return {"ok": False, "text": "", "error": "tts: %s" % e}
        if not name:
            return {"ok": False, "text": "", "error": "tts vide"}
        # the phone parses text as JSON and downloads GET /audio/<name>
        return {"ok": True, "text": json.dumps({"audio": "/audio/" + name}), "said": text}
    if g == "chat_post":
        return {"ok": False, "text": "chat non branché", "error": "not wired"}
    return {"ok": False, "error": "geste inconnu: %s" % g}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):        # keep the terminal quiet
        pass

    def _authorized(self):
        """Token gate. The token is read from .env by its secret name (web.secret,
        default 'ma_web_token') — never stored in the versioned ma_config. If unset/empty,
        the door is open. Otherwise the caller must send 'X-Token: <token>' (or ?token=)."""
        name = str(config.get("web", "secret", "ma_web_token") or "")
        want = str(config.secret(name, "") or "") if name else ""
        if not want:
            return True
        got = self.headers.get("X-Token", "")
        if not got:
            q = parse_qs(urlparse(self.path).query)
            got = (q.get("token") or [""])[0]
        return hmac.compare_digest(got.encode("utf-8"), want.encode("utf-8"))

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _send_file(self, path, ctype):
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except Exception:
            return self._send(404, {"ok": False, "error": "apk introuvable"})
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass


    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path == "/ping":
                return self._send(200, {"ok": True, "at": time.time()})
            if u.path == "/mute":
                on = (q.get("on") or [None])[0]
                if on in ("1", "true", "on"):
                    muted = _set_muted(True)
                elif on in ("0", "false", "off"):
                    muted = _set_muted(False)
                else:
                    muted = _set_muted(not _is_muted())
                return self._send(200, {"ok": True, "muted": muted})
            if u.path == "/apk":
                # l'APK construit le plus récent — la MAJ in-app le télécharge puis l'installe
                apk = os.path.join(config.root(), "android", "app", "build",
                                   "outputs", "apk", "debug", "app-debug.apk")
                return self._send_file(apk, "application/vnd.android.package-archive")
            if u.path.startswith("/audio/"):
                # the phone downloads the wav Maya's voice produced (voice_say)
                name = os.path.basename(u.path[len("/audio/"):])
                audio_dir = config.abspath(config.get("voice", "audio_dir", "state/audio"), "state/audio")
                return self._send_file(os.path.join(audio_dir, name), "audio/wav")
            if u.path == "/api":
                if not self._authorized():
                    return self._send(401, {"ok": False, "error": "unauthorized"})
                if q.get("lite", ["0"])[0] in ("1", "true"):
                    return self._send(200, _lite())
                return self._send(200, _state())
            return self._send(404, {"ok": False, "error": "not found"})
        except Exception as e:
            return self._send(500, {"ok": False, "error": str(e)})

    def do_POST(self):
        u = urlparse(self.path)
        try:
            n = int(self.headers.get("Content-Length", 0))
            if n < 0 or n > MAX_BODY:            # plafond : un client du tailnet ne peut pas forcer une grosse alloc
                return self._send(413, {"ok": False, "error": "body too large"})
            raw = self.rfile.read(n) if n else b"{}"
            obj = json.loads(raw.decode("utf-8") or "{}")
        except Exception as e:
            return self._send(400, {"ok": False, "error": "bad json: %s" % e})
        try:
            if u.path == "/api":
                if not self._authorized():
                    return self._send(401, {"ok": False, "error": "unauthorized"})
                return self._send(200, _gesture(obj.get("gesture"), obj.get("args")))
            return self._send(404, {"ok": False, "error": "not found"})
        except Exception as e:
            return self._send(500, {"ok": False, "error": str(e)})


def run():
    host = config.get("web", "host", "0.0.0.0")
    port = int(config.get("web", "port", 8771))
    srv = ThreadingHTTPServer((host, port), _Handler)
    srv.daemon_threads = True
    print("webapi on http://%s:%d/api" % (host, port), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    run()
