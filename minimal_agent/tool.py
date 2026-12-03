"""The single tool: send a message to a channel.

Every action an agent takes is one message to one channel. There is no separate 'shell'
tool and no 'delegate' tool — those are just channels:
    user        -> talk to the human
    orchestrator-> (a worker) report to the orchestrator
    worker_XX   -> (the orchestrator) give a mission to that worker
    terminal    -> type a command in the shared living shell

The harness routes the message. It never invents behaviour: it delivers to an inbox, or
types into the PTY and sends the output back to the sender's inbox.
"""
NAME = "send_message"

SCHEMA = {
    "type": "function",
    "function": {
        "name": NAME,
        "description": ("Send a message to a channel. 'terminal' types a shell command and "
                        "returns its output; 'user' talks to the human; 'orchestrator' reports "
                        "to the orchestrator; 'worker_01'... gives a mission to that worker."),
        "parameters": {
            "type": "object",
            "properties": {
                "channel": {"type": "string",
                            "description": "user | orchestrator | worker_XX | terminal"},
                "text": {"type": "string",
                         "description": "message body, or a shell command if channel=terminal"},
            },
            "required": ["channel", "text"],
        },
    },
}
