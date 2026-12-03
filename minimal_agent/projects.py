"""Projects: per-project context the orchestrator uses to advance work.

Layout (state-managed by the agent, one source of truth per project):
  projects/<slug>/project.yml   context: id, path, tags, RULES, SUMMARY
  projects/<slug>/project.md    human-readable vision
  projects/<slug>/bigtodo.md    the project's general tasks (agent-owned)
"""
import os

import yaml

from . import config


def _root():
    return config.abspath(config.get("projects", "dir", "projects"), "projects")


def _slugs():
    root = _root()
    if not os.path.isdir(root):
        return []
    out = []
    for name in sorted(os.listdir(root)):
        if os.path.isdir(os.path.join(root, name)):
            out.append(name)
    return out


def list_projects():
    """[{slug, id, path, tags, summary}] for every project folder."""
    res = []
    for slug in _slugs():
        yml = os.path.join(_root(), slug, "project.yml")
        d = {}
        if os.path.exists(yml):
            with open(yml, encoding="utf-8") as fh:
                d = yaml.safe_load(fh) or {}
        res.append({"slug": slug, "id": d.get("id", ""), "path": d.get("path", ""),
                    "tags": d.get("tags", []), "summary": d.get("SUMMARY", {})})
    return res


def read(slug, name):
    """Read a project file ('project.yml'|'project.md'|'bigtodo.md'), '' if absent."""
    p = os.path.join(_root(), slug, name)
    if not os.path.exists(p):
        return ""
    with open(p, encoding="utf-8") as fh:
        return fh.read().strip()


def context_block(slug):
    """A compact block (yml summary + project.md + bigtodo.md) to inject when advancing."""
    yml = read(slug, "project.yml")
    md = read(slug, "project.md")
    big = read(slug, "bigtodo.md")
    parts = []
    if yml:
        parts.append("--- project.yml ---\n" + yml)
    if md:
        parts.append("--- project.md ---\n" + md)
    if big:
        parts.append("--- bigtodo.md (your general tasks) ---\n" + big)
    return "\n\n".join(parts)


def pick_project(rotate_from=None):
    """Pick the next project to advance (simple round-robin after rotate_from)."""
    slugs = _slugs()
    if not slugs:
        return None
    if rotate_from in slugs:
        i = (slugs.index(rotate_from) + 1) % len(slugs)
        return slugs[i]
    return slugs[0]
