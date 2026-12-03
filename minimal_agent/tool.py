"""The single tool the agent has: run a shell command.

There is no separate 'press Enter' tool. Everything the agent does goes through this
one verb. The description is kept short on purpose (token economy).
"""
from . import shell

NAME = "shell"

SCHEMA = {
    "type": "function",
    "function": {
        "name": NAME,
        "description": "Run one shell command in the terminal and return its output and exit code.",
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "The shell command to run."}
            },
            "required": ["command"],
        },
    },
}


def call(arguments, cwd=None):
    """Execute the tool. `arguments` is the dict the model produced."""
    command = str(arguments.get("command", "")).strip()
    if not command:
        return {"status": "fault", "result": "empty command"}
    result = shell.run(command, cwd=cwd)
    return {
        "status": "ok" if result["exit"] == 0 else "error",
        "result": result["output"],
        "exit": result["exit"],
    }
