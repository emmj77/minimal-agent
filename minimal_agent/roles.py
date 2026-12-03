"""Role factories. System prompts come from ma_config (prompts.orchestrator / prompts.worker);
dynamic parts (skill catalog, RAM/workers/servers, the worker's tasks+skills) are injected
here at build time — fixed text in config, what moves built at runtime.
"""
from . import config, skills, stats, todo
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


def make_orchestrator(cwd=None, session=None, servers=()):
    tpl = config.get("prompts", "orchestrator", "")
    system = tpl.replace("{catalog}", skills.catalog() or "(no skills)")
    system = system.replace("{runtime}", _runtime_block(servers))
    return runtime.Agent("orchestrator", system, cwd=cwd, session=session)


def _worker_task_block(name):
    tasks = todo.for_worker(name)
    if not tasks:
        return "(no tasks assigned yet)"
    lines, ids = [], []
    for i, t in enumerate(tasks, 1):
        skills_list = ",".join(str(s) for s in t.get("skills", [])) or "none"
        lines.append("%d. %s  (skills: %s)" % (i, t.get("title", ""), skills_list))
        ids.extend(t.get("skills", []))
    body = "\n".join(lines)
    skill_text = skills.for_ids(sorted({int(i) for i in ids})) if ids else ""
    if skill_text:
        body += "\n\nSKILLS FOR THESE TASKS:\n" + skill_text
    return body


def make_worker(name, cwd=None, session=None):
    tpl = config.get("prompts", "worker", "")
    system = tpl.replace("{name}", name).replace("{tasks}", _worker_task_block(name))
    return runtime.Agent(name, system, cwd=cwd, session=session, role="worker")
