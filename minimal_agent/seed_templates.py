"""Seed the three templates (project, skill, todo) into agent.db. Run once or to refresh."""
from minimal_agent import agentdb

PROJECT_TPL = """slug: my-project
name: My Project
description: One line on what this project is and what the worker should achieve.
rules:
  # write zones: the worker may ONLY write inside these dirs (and their subdirs).
  # everything else is read-only for the worker (enforced by landrun at the shell).
  write_zones:
    - ~/Documents/my-project/work
  # allow the worker to create new folders inside write_zones?
  create_folder: false
  # restrict the skills the orchestrator may offer once this project is loaded.
  # empty list = no restriction (all skills allowed).
  allowed_skills: []
  # hard limits the harness enforces on the worker shell
  network: false          # no outbound network for the worker unless true
  max_runtime_s: 120      # kill a worker command that runs longer than this
"""

SKILL_TPL = """title: short-kebab-name
description: One line: what this skill lets a worker do, and when to use it.
tags: tool1,tool2,topic
body: |
  Concrete moves, not prose. 3-6 short lines.
  - the exact commands / tools, one per line
  - the pitfall to avoid
  - how to verify it worked
"""

TODO_TPL = """worker: worker_01
project: my-project
task: One sentence: the concrete outcome expected.
skills: [1, 5]
steps:
  - text: first concrete step
    done: false
  - text: second concrete step
    done: false
validate: deleting is forbidden; to clear a target use: gio trash TARGET (never destroy).
"""

TOOLS_TPL = """id: "V000"                 # unique catalog id (V### for vision, S### shell, ...)
tool: my_tool_name         # the kebab/snake name workers call
date: "2026-01-01"
tags: [topic, shell, tool] # searchable keywords

RULES:
  enabled: true
  timeout: 120             # seconds before the harness kills it
  writable_workspace: ""   # dir the tool may write in; empty = none
  approval: none           # none | ask
  paths: read              # read | read_write

DESCRIPTION: "One line: what the tool does and when a worker should reach for it."

# COMMAND is a shell snippet run by the harness. {{arg}} placeholders are filled from ARGS.
COMMAND: |
  # exact commands, one per line; the pitfall to avoid; a self-check before returning
  echo "{{input}}"

ARGS:
  - {name: input, type: path}   # type: path | str | int | bool
"""

agentdb.template_put("project", PROJECT_TPL)
agentdb.template_put("skill", SKILL_TPL)
agentdb.template_put("todo", TODO_TPL)
agentdb.template_put("tools", TOOLS_TPL)

for t in agentdb.templates_all():
    print("==", t["kind"], "==", len(t["body"]), "chars")
