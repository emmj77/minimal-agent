#!/bin/bash
# Launch the watcher daemon (single instance). Logs to state/daemon.log.
cd "$(dirname "$0")" || exit 1
mkdir -p state

# single instance: exit if one is already running
if pgrep -f "minimal_agent.daemon" > /dev/null 2>&1; then
    echo "daemon already running" >&2
    exit 0
fi

exec /usr/bin/python3 -m minimal_agent.daemon >> state/daemon.log 2>&1
