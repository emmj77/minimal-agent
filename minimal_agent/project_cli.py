"""Project CLI — load/unload/list projects from the terminal (the orchestrator's only door).

Usage:
  python3 -m minimal_agent.project_cli list
  python3 -m minimal_agent.project_cli load SLUG
  python3 -m minimal_agent.project_cli unload
  python3 -m minimal_agent.project_cli show

Loading a project sets it active (state/project.json). From then on the harness restricts the
skill catalog and applies the project's rules (write zones, create_folder, network) to workers.
"""
import sys

from . import agentdb, project


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "show"
    if cmd == "list":
        rows = agentdb.projects_all()
        if not rows:
            print("(no projects)")
        for p in rows:
            print("%s\t%s\t%s" % (p["slug"], p["name"] or "", p["description"] or ""))
        return 0
    if cmd == "load":
        if len(argv) < 3:
            print("usage: load SLUG")
            return 2
        slug = argv[2]
        proj = project.load(slug)
        if not proj:
            print("unknown project: %s" % slug)
            return 1
        print("loaded project: %s (%s)" % (proj["slug"], proj.get("name") or ""))
        for k, v in (proj.get("rules") or {}).items():
            print("  %s: %s" % (k, v))
        return 0
    if cmd == "unload":
        project.unload()
        print("unloaded (no active project)")
        return 0
    if cmd == "show":
        p = project.active()
        if not p:
            print("no project loaded")
            return 0
        print("active: %s (%s)" % (p["slug"], p.get("name") or ""))
        for k, v in (p.get("rules") or {}).items():
            print("  %s: %s" % (k, v))
        return 0
    print("unknown command: %s" % cmd)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
