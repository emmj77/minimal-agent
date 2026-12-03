#!/bin/bash
# Launch the GTK panel (single instance). Logs to state/panel.log.
cd "$(dirname "$0")" || exit 1
mkdir -p state

if pgrep -f "engine.panel" > /dev/null 2>&1; then
    echo "panel already running" >&2
    exit 0
fi

exec /usr/bin/python3 -m engine.panel >> state/panel.log 2>&1
