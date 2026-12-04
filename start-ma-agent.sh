#!/bin/bash
# Launch Ma Agent on the PC: watcher daemon + /api door + GTK panel.
# Each part is single-instance (its own start-*.sh guards). The panel is the visible
# window; daemon and webapi run in the background, logging to state/.
cd "$(dirname "$0")" || exit 1
mkdir -p state

./start-daemon.sh
./start-webapi.sh

exec ./start-panel.sh
