"""Role factories. System prompts come from ma_config (prompts.orchestrator / prompts.worker);
dynamic parts (skill catalog, RAM/workers/servers, the worker's tasks+skills) are injected
here at build time — fixed text in config, what moves built at runtime.
"""
import os

from . import codemap, config, memory, model, project, rerank, skills, stats, todo, tunnel
from . import runtime


def _vram_block():
    """Per-GPU VRAM used/total (nvidia-smi). Small, best-effort."""
    import subprocess
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=index,name,memory.used,memory.total",
             "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=4)
        rows = []
        for line in (out.stdout or "").strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 4:
                rows.append("GPU%s %s: %s/%s MiB" % (parts[0], parts[1][:24], parts[2], parts[3]))
        return " | ".join(rows) or "no GPU"
    except Exception:
        return "no GPU"


def _servers_block(servers):
    """Active/inactive state of the configured local servers. `servers` is the config
    list under servers.liste ([{name, port|proc|unit|bin, idle}])."""
    try:
        lst = servers or config.get("servers", "liste", []) or []
        bits = []
        for s in lst:
            name = s.get("name", "?")
            up = False
            if s.get("port"):
                up = stats.port_up(s.get("port"))
            elif s.get("proc"):
                up = stats.proc_up(s.get("proc"))
            elif s.get("unit"):
                up = stats.unit_up(s.get("unit"))
            elif s.get("bin"):
                up = stats.bin_up(s.get("bin"))
            tag = "UP" if up else ("idle" if s.get("idle") else "DOWN")
            bits.append("%s %s" % (name, tag))
        return ", ".join(bits) or "none"
    except Exception:
        return "none"


def _workers_block(focus=None):
    """Workers and their tasks: finished / in-progress / next. `focus` (a worker name)
    shows ONLY that worker's tasks with full detail; otherwise a one-line-per-worker view."""
    try:
        root = todo._root()
    except Exception:
        return ""
    import os
    lines = []
    try:
        names = sorted(os.listdir(root)) if os.path.isdir(str(root)) else []
    except Exception:
        names = []
    for w in names:
        if not os.path.isdir(os.path.join(str(root), w)):
            continue
        if focus and w != focus:
            continue
        try:
            ts = todo.tasks(w)
        except Exception:
            ts = []
        done = [t for t in ts if str(t.get("status", "")) == "done"]
        todoq = [t for t in ts if str(t.get("status", "")) != "done"]
        cur = todoq[0]["title"] if todoq else "—"
        nxt = todoq[1]["title"] if len(todoq) > 1 else "—"
        fin = done[-1]["title"] if done else "—"
        if focus:
            lines.append("  done: %s | EN COURS: %s | suivante: %s" % (fin, cur, nxt))
        else:
            lines.append("%s → %s" % (w, cur))
    return "\n".join(lines)


def _token_total_block():
    """The running token TOTAL, injected in the model's context (volatile state block)."""
    try:
        from . import ui
        t = (ui._load().get("tokens") or {})
        return "tokens this session: %s in / %s out (total %s)" % (
            format(int(t.get("prompt", 0)), ","), format(int(t.get("completion", 0)), ","),
            format(int(t.get("total", 0)), ","))
    except Exception:
        return ""


def _volatile_fn(servers, worker=None):
    """Closure producing TWO state blocks, ordered for maximum prompt caching:
      STABLE   (messages[1]): sticky memory + the worker's task list — changes rarely, so it
               becomes an extension of the cached prefix.
      VOLATILE (messages[2]): RAM/VRAM/servers up-down/token TOTAL/clock — the part that moves
               on every call. Kept LAST so a change here never invalidates the stable prefix
               above it.
    Returns (stable_text, volatile_text)."""
    def build():
        # ── STABLE part (cached): memory + tasks ──
        stable = []
        mem = memory.read()
        stable.append("MEMORY (sticky notes — recent one-line recap):\n" + (mem or "(none yet)"))
        if worker is not None:
            wb = _workers_block(focus=worker)
            if wb:
                stable.append("MY TASKS (done / in progress / next):\n" + wb)
            # Rolling Intent Anchor: the deterministic compass, cached with the stable block
            gb = todo.goal_block(worker)
            if gb:
                stable.append("INTENT ANCHOR (stay on target, do not drift):\n" + gb)
        # ── VOLATILE part (moves every call): system load, servers, totals, clock ──
        vol = []
        # active tunnel: the deterministic flow compass (moves when the step advances)
        if worker is not None:
            tb = tunnel.block(worker)
            if tb:
                vol.append(tb)
        info = {}
        try:
            info = stats.system_info(servers) or {}
        except Exception:
            info = {}
        ram = ""
        if info.get("ram_total_mb"):
            ram = "RAM %d/%d MB" % (info["ram_total_mb"] - (info.get("ram_avail_mb") or 0),
                                    info["ram_total_mb"])
        vol.append("SYSTEM: %s | disk %s GB free" % (ram, info.get("disk_free_gb", "?")))
        vol.append("VRAM: " + _vram_block())
        vol.append("SERVERS: " + _servers_block(servers))
        if worker is None:
            wb = _workers_block(focus=None)
            if wb:
                vol.append("WORKERS:\n" + wb)
        tot = _token_total_block()
        if tot:
            vol.append("TOTAL: " + tot)
        import datetime as _dt
        now = _dt.datetime.now().astimezone()
        _days = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
        _months = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
                   "août", "septembre", "octobre", "novembre", "décembre"]
        vol.append("NOW: %s %d %s %d, %02d:%02d %s" % (
            _days[now.weekday()], now.day, _months[now.month - 1], now.year,
            now.hour, now.minute, now.strftime("%Z%z")))
        return ("\n\n".join(p for p in stable if p),
                "\n\n".join(p for p in vol if p))
    return build


def make_orchestrator(cwd=None, session=None, servers=(), task=None):
    tpl = config.get("prompts", "orchestrator", "")
    # catalog: project-restricted (if a project is loaded) then task-reranked, capped
    allowed = project.allowed_skills()
    picked_skills = rerank.pick_skills(task, allowed_ids=allowed)
    cat_lines = ["#%d %s [%s]: %s" % (s["id"], s["title"], s["tags"] or "",
                                      s["description"] or "") for s in picked_skills]
    system = tpl.replace("{catalog}", "\n".join(cat_lines) or "(no skills)")
    picked = rerank.pick_models(task) if task else model.curated()
    models_line = ", ".join("%s (%s)" % (m.get("id"), m.get("provider")) for m in picked) or "(none)"
    system = system.replace("{models}", models_line)
    system = system.replace("{user}", str(config.top("user", "Moussa")))
    system = system.replace("{project}", _project_block())
    system = system.replace("{todo_root}", str(todo._root()))
    system = system.replace("{ma_root}", str(config.root()))
    # volatile placeholders belong to the state block now, not the cached system prompt
    system = (system.replace("{memory}", "").replace("{runtime}", "")).rstrip()
    return runtime.Agent("orchestrator", system, cwd=cwd, session=session,
                         volatile=_volatile_fn(servers))


def _project_block():
    """One line on the active project and its rules, injected via {project}."""
    p = project.active()
    if not p:
        return "no project loaded (all skills available; worker has no project restrictions)"
    r = p.get("rules") or {}
    wz = ", ".join(project.write_zones()) or "(none)"
    return ("project '%s' — write zones: %s | create_folder: %s | network: %s | skills: %s"
            % (p.get("slug"), wz, project.create_folder(), project.network(),
               "restricted to %d" % len(project.allowed_skills()) if project.allowed_skills()
               else "all"))


def _worker_task_block(name):
    tasks = todo.tasks(name)
    if not tasks:
        return "(no tasks assigned yet)"
    lines, ids = [], []
    for i, t in enumerate(tasks, 1):
        skill_id = int(t.get("skill", 0))
        lines.append("%d. %s  (skill: %s)" % (i, t.get("title", ""), skill_id or "none"))
        if skill_id:
            ids.append(skill_id)
    body = "\n".join(lines)
    skill_text = skills.for_ids(sorted(set(ids))) if ids else ""
    if skill_text:
        body += "\n\nSKILLS FOR THESE TASKS:\n" + skill_text
    return body


def _worker_model_effort(name):
    """The first task dictates the worker's model + effort (empty -> the worker's own
    pinned settings from state/overrides.json, else role defaults)."""
    tasks = todo.tasks(name)
    if tasks:
        t = tasks[0]
        m, e = t.get("model") or None, t.get("effort") or None
        if m or e:
            return m, e
    # pinned per-worker override (panel: roles.worker_01.model / .effort)
    return (config.get("roles", name + ".model") or None,
            config.get("roles", name + ".effort") or None)


def _worker_tasks_text(name):
    return " ".join(str(t.get("title", "")) for t in todo.tasks(name))


def _worker_tool_block(name):
    tasks = todo.tasks(name)
    if not tasks:
        return "(no tasks)"
    # if a tunnel step is active, the toolset IS the step's tools (nothing else is legal)
    tset = tunnel.toolset(name)
    picked = rerank.pick_tools(_worker_tasks_text(name))
    if tset:
        picked = [p for p in (picked or []) if p["name"] in tset] or \
                 [{"id": "", "name": t, "description": "(tunnel step tool)"} for t in tset]
    if not picked:
        return "(search state/tool.db by keyword)"
    cut = int(config.get("limits", "tool_desc_preview", 80))
    return "\n".join("  %s  %s — %s" % (p["id"], p["name"], (p.get("description") or "")[:cut])
                     for p in picked)


def _worker_codemap(name, cwd=None):
    """Pre-computed project map, filtered to the worker's task: 10-15 relevant files with
    their symbols/keys, so the worker goes straight to the right file+line on turn 1 instead
    of ls/find/grep exploration. Mapped on the worker's OWN project dir (cwd), not MA's root.
    0 tokens (stdlib), best-effort."""
    task = _worker_tasks_text(name)
    if not task.strip():
        return "(no task)"
    root = cwd if (cwd and os.path.isdir(cwd)) else str(config.root())
    try:
        entries = codemap.relevant(task, root=root, n=12)
    except Exception:
        return "(map unavailable)"
    if not entries:
        return "(empty project map)"
    return "\n".join("  " + e for e in entries)


def make_worker(name, cwd=None, session=None):
    tpl = config.get("prompts", "worker", "")
    system = (tpl.replace("{name}", name)
                 .replace("{todo_root}", str(todo._root()))
                 .replace("{tools}", _worker_tool_block(name))
                 .replace("{codemap}", _worker_codemap(name, cwd))
                 .replace("{tasks}", _worker_task_block(name)))
    model_name, effort = _worker_model_effort(name)
    return runtime.Agent(name, system, cwd=cwd, session=session, role="worker",
                         model_name=model_name, effort=effort,
                         volatile=_volatile_fn((), worker=name))
