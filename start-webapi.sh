#!/bin/bash
# Launch the /api HTTP door (single instance). The mobile app and the panel share
# the same flat files (ui.json / inbox.txt), so this is the app's one source.
# Port comes from ma_config.yaml (web.port). Logs to state/webapi.log.
cd "$(dirname "$0")" || exit 1
mkdir -p state

if pgrep -f "engine.webapi" > /dev/null 2>&1; then
    echo "webapi already running" >&2
    exit 0
fi

exec /usr/bin/python3 -m engine.webapi >> state/webapi.log 2>&1
