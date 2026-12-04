"""Watcher daemon: keeps the orchestrator alive.

Loops forever and reacts to events (no external scheduler):
  - inbox.txt has a user message  -> wake the orchestrator now (never miss a human);
  - a worker reported             -> wake it (handled inside the session pump);
  - a todo is active but unfinished -> wake it to finish (anti-block: an agent can answer
    a final message and then stall with a todo still open);
  - idle for `daemon.idle_hours`  -> wake the orchestrator to ADVANCE a project (round-robin
    over projects/, injecting project.yml + project.md + bigtodo.md).

State lives on disk (todos, memory.md, log.db, ui.json), so each event runs a fresh tour.
Run:  python3 -m engine.daemon
"""
import time

from . import config, projects, rerank, stats, todo, ui
from .session import Session


def _sleep(seconds):
    time.sleep(max(0.2, seconds))


def _run_turn(text=None, effort=None, cwd=None, sender=None):
    """One tour: optionally seeded with a user message, then pump until idle.
    `cwd` (default: active project's path) roots the shell the agents work in.
    `sender` marks internal turns (anti-block, mail, idle) so they are NOT memorised."""
    level = (effort
             or config.get("roles", "orchestrator.effort")
             or (rerank.effort_of(text) if text else "medium"))
    if cwd is None:
        from . import project as _proj
        _p = _proj.active()
        cwd = (_p or {}).get("path") if _p else None
    s = Session(effort=level, task=text or "advance", cwd=cwd)
    if text:
        s.user_says(text, sender=sender)
    ui.set_thinking(True)          # applet shows animated "…" while the model works
    try:
        s.run_until_idle()
    finally:
        ui.set_thinking(False)
        s.close()


def _pending_user():
    return ui.pop_inbox()


def _server_status():
    """Probe each configured server -> [{name, kind, up, idle}].
    A server is a TCP port (port:), a running process (proc:), a systemd --user unit (unit:),
    or an installed executable (bin:). `idle: true` marks a unit that sleeps by design — its
    down state is not a fault (rendered as a quiet grey dot)."""
    lst = config.get("servers", "liste", []) or []
    out = []
    for s in lst:
        name = s.get("name", "?")
        idle = bool(s.get("idle"))
        line = int(s.get("line", 1) or 1)
        if s.get("port"):
            out.append({"name": name, "port": s.get("port"), "idle": idle, "line": line,
                        "up": stats.port_up(s.get("port"))})
        elif s.get("proc"):
            out.append({"name": name, "proc": s.get("proc"), "idle": idle, "line": line,
                        "up": stats.proc_up(s.get("proc"))})
        elif s.get("unit"):
            out.append({"name": name, "unit": s.get("unit"), "idle": idle, "line": line,
                        "up": stats.unit_up(s.get("unit"))})
        elif s.get("bin"):
            out.append({"name": name, "bin": s.get("bin"), "idle": idle, "line": line,
                        "up": stats.bin_up(s.get("bin"))})
    return out


def _todo_unfinished():
    """Any active todo file left unfinished (anti-block trigger)."""
    return bool(todo.workers_with_tasks())


def run():
    idle_hours = float(config.get("daemon", "idle_hours", 1))
    poll = float(config.get("daemon", "inbox_poll", 1.5))
    server_every = float(config.get("daemon", "server_poll_s", 10))
    last_active = time.time()
    last_project = None
    last_server = 0.0
    last_mail = time.time()                      # mail watch clock
    # ── voice: speak the orchestrator's replies to the human (streaming + barge-in) ──
    voice = None
    if config.get("voice", "speak_every_turn", True):
        try:
            from .voice import VoicePipeline
            voice = VoicePipeline()
            ui.on_user_message(voice.say)   # every for_user message is spoken, sentence by sentence
        except Exception as _e:
            print("[voice] disabled:", _e)
            voice = None
    # publish server status right away so the applet shows it at once
    ui.set_servers(_server_status())
    ui.set_models([m.get("id") for m in (config.section("models") or []) if m.get("id")])
    last_server = time.time()
    # load the active project (memorised) so worker shells start in its cwd
    from . import project as _proj0
    if not _proj0.active_slug():
        _cfg = config.get("project", "default", None)
        if _cfg:
            _proj0.load(_cfg)
    # light startup: announce locally (NO model call) AND speak it — it is addressed to the
    # human, so it must be read aloud like any other to_user message (voice.enabled is
    # normally False except during human turns; flip it just for this announce).
    if voice is not None:
        voice.enabled = True
    ui.add_message("orchestrator", "Maya est prête.", kind="to_user", for_user=True)
    if voice is not None:
        voice.enabled = False
    ui.set_thinking(False)          # clear any stale 'busy' left by a previous killed run
    last_active = time.time()

    while True:
        # barge-in: the app/panel drops state/interrupt -> stop the voice immediately
        if voice is not None:
            ipath = config.abspath("state/interrupt", "state/interrupt")
            import os as _os
            if _os.path.exists(ipath):
                try:
                    voice.interrupt()
                finally:
                    try:
                        _os.unlink(ipath)
                    except OSError:
                        pass

        # keep the applet's server lamps fresh, cheaply (every server_every seconds)
        if time.time() - last_server >= server_every:
            ui.set_servers(_server_status())
            last_server = time.time()
            if voice is not None:
                ui.set_speaking(voice.busy())

        # 1. human messages from the applet -> always wake immediately
        msgs = _pending_user()
        if msgs:
            for m in msgs:
                ui.add_message("moi", m, kind="from_user")   # persist the human side
                if voice is not None:
                    voice.enabled = True        # speak ONLY replies to the human
                # reflex: a clean status question (heure/date/ram/disque/serveurs/projet)
                # is answered locally, never hitting the cloud LLM. Empty -> normal turn.
                answered = ""
                if config.get("system1", "reflex", True):
                    try:
                        answered = rerank.reflex(m)
                    except Exception as _re:
                        print("[reflex] error:", _re)
                if answered:
                    ui.add_message("orchestrator", answered, kind="to_user", for_user=True)
                    if voice is not None:      # _emit_user already spoke it via the listener
                        voice.enabled = False
                else:
                    try:
                        _run_turn(m)
                    except Exception as _e:
                        print("[daemon] turn error:", _e)
                        ui.add_message("orchestrator",
                                       "(erreur interne du tour: %s)" % _e, kind="to_user",
                                       for_user=True)
                    finally:
                        if voice is not None:
                            voice.enabled = False   # queued sentences still play; autonomous turns stay silent
            last_active = time.time()
            continue

        # 2. anti-block: an unfinished todo -> wake to finish it (bounded, then back off).
        # Gated by daemon.auto_todo so a task that cannot run (e.g. path outside the sandbox)
        # does not spin and burn tokens in the background. Flip it off in state/overrides.json.
        if config.get("daemon", "auto_todo", True) and _todo_unfinished():
            try:
                _run_turn("Une tâche reste ouverte: termine-la.", effort="low", sender="internal")
            except Exception as _e:
                print("[daemon] todo turn error:", _e)
            last_active = time.time()
            _sleep(float(config.get("daemon", "backoff_s", 60)))  # don't hammer a stuck todo
            continue

        # 2b. new mail -> wake the orchestrator to judge relevance and tell the human
        mail_every = float(config.get("daemon", "mail_check_min", 5)) * 60
        if config.get("daemon", "mail_watch", True) and time.time() - last_mail >= mail_every:
            last_mail = time.time()
            try:
                from . import mailwatch
                fresh, first_run = mailwatch.new_mail()
                if fresh and not first_run:
                    lines = "\n".join("- %s | %s" % (m["from"], m["subject"]) for m in fresh)
                    _run_turn(
                        "Nouveaux mails (%d) dans la boite emmj77@gmail.com :\n%s\n"
                        "Juge la pertinence de chacun. Ne signale a l'utilisateur que ce qui "
                        "compte vraiment (reponds-lui en une phrase s'il y a quelque chose "
                        "d'important, sinon reste bref)." % (len(fresh), lines),
                        effort="low", sender="internal")
            except Exception as _me:
                print("[mail] watch error:", _me)

        # 3. idle for idle_hours -> advance a project (round-robin)
        idle_hours = float(config.get("daemon", "idle_hours", 1))   # re-read each turn: tunable live
        if time.time() - last_active >= idle_hours * 3600:
            slug = projects.pick_project(rotate_from=last_project)
            if slug:
                last_project = slug
                try:
                    from . import project as _proj
                    _proj.load(slug)                       # make it active -> workers get its cwd
                    ctx = projects.context_block(slug)
                    _run_turn("Avance sur le projet %s. Contexte:\n%s" % (slug, ctx), effort="medium",
                              cwd=(_proj.active() or {}).get("path"), sender="internal")
                except Exception as _e:
                    print("[daemon] idle project turn error:", _e)
            last_active = time.time()
            continue

        _sleep(poll)


if __name__ == "__main__":
    # safety net: run() owns an infinite loop, so it only returns by raising. Never let an
    # unexpected exception kill the daemon for good — log it and restart with fresh state.
    while True:
        try:
            run()
        except Exception as _e:
            print("[daemon] crashed, restarting in 5s:", _e)
            time.sleep(5)
