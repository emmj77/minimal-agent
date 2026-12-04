"""Role factories. System prompts come from ma_config (prompts.orchestrator / prompts.worker);
dynamic parts (skill catalog, RAM/workers/servers, the worker's tasks+skills) are injected
here at build time — fixed text in config, what moves built at runtime.
"""
from . import config, memory, model, project, rerank, skills, stats, todo
from . import runtime


def _runtime_block(servers):
    info = stats.system_info(servers)
    ram = ""
    if info["ram_total_mb"]:
        used = info["ram_total_mb"] - (info["ram_avail_mb"] or 0)
        ram = "RAM %d/%d MB used" % (used, info["ram_total_mb"])
    sv = ", ".join("%s:%s" % (s["name"], s["port"]) for s in info["servers"]) or "none"
    return "%s | disk %s GB free | servers up: %s | workers active: %d" % (
        ram, info["disk_free_gb"], sv, stats.snapshot()["workers_active"])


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


def _volatile_fn(servers):
    """Closure producing the VOLATILE state block (sticky memory + runtime + token TOTAL).
    Kept OUT of the immutable system prompt so the cached prefix never changes; the Agent
    rewrites messages[1] only when this text actually changes."""
    def build():
        parts = []
        mem = memory.read()
        parts.append("MEMORY (recent one-line recap — your sticky notes):\n"
                     + (mem or "(no history yet)"))
        parts.append("RUNTIME: " + _runtime_block(servers))
        tot = _token_total_block()
        if tot:
            parts.append("TOTAL: " + tot)
        return "\n\n".join(parts)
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
    picked = rerank.pick_tools(_worker_tasks_text(name))
    if not picked:
        return "(search state/tool.db by keyword)"
    cut = int(config.get("limits", "tool_desc_preview", 80))
    return "\n".join("  %s  %s — %s" % (p["id"], p["name"], (p.get("description") or "")[:cut])
                     for p in picked)


def make_worker(name, cwd=None, session=None):
    tpl = config.get("prompts", "worker", "")
    system = (tpl.replace("{name}", name)
                 .replace("{todo_root}", str(todo._root()))
                 .replace("{tools}", _worker_tool_block(name))
                 .replace("{tasks}", _worker_task_block(name)))
    model_name, effort = _worker_model_effort(name)
    return runtime.Agent(name, system, cwd=cwd, session=session, role="worker",
                         model_name=model_name, effort=effort,
                         volatile=_volatile_fn(()))
