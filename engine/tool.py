"""The single tool: send a message to a channel.

Every action an agent takes is one message to one channel. There is no separate 'shell'
tool and no 'delegate' tool — those are just channels:
    user        -> talk to the human
    orchestrator-> (a worker) report to the orchestrator
    worker_XX   -> (the orchestrator) give a mission to that worker
    terminal    -> type a command in the shared living shell
    gmail       -> query the mailbox (digest | read <id> | mark <id>)

The harness routes the message. It never invents behaviour: it delivers to an inbox, or
types into the PTY and sends the output back to the sender's inbox, or runs a mailbox query
and returns its result.
"""
NAME = "send_message"

SCHEMA = {
    "type": "function",
    "function": {
        "name": NAME,
        "description": ("Send a message to a channel. 'terminal' types a shell command and "
                        "returns its output; 'tool' runs a catalogue tool by name "
                        "(e.g. 'krita_set_color color=red', 'blender_mesh_dissolve_faces n=2'), "
                        "either a shell command or an app server call over the bridge; "
                        "'user' talks to the human; 'orchestrator' reports "
                        "to the orchestrator; 'worker_01'... gives a mission to that worker; "
                        "'gmail' queries the mailbox: text='digest' (unread summary), "
                        "'read <id>', or 'mark <id>' (mark read)."),
        "parameters": {
            "type": "object",
            "properties": {
                "channel": {"type": "string",
                            "description": "user | orchestrator | worker_XX | terminal | tool | gmail"},
                "text": {"type": "string",
                         "description": ("message body, a shell command if channel=terminal, "
                                         "a tool call 'name k=v' if channel=tool, "
                                         "or a gmail command (digest | read <id> | mark <id>) "
                                         "if channel=gmail")},
            },
            "required": ["channel", "text"],
        },
    },
}
