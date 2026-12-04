#!/bin/bash
# Launch Ma Agent on the PC: watcher daemon + /api door + GTK panel.
# daemon and webapi are BACKGROUND services (detached, they never return);
# the panel is the visible FOREGROUND window (exec so its exit ends this script).
# Each part is single-instance (its own start-*.sh guards).
cd "$(dirname "$0")" || exit 1
mkdir -p state

# background: detach fully (setsid + &) so the launcher returns instantly and the
# panel opens WITHOUT waiting on these infinite services. No hang on the shortcut.
setsid ./start-daemon.sh >/dev/null 2>&1 < /dev/null &
setsid ./start-webapi.sh >/dev/null 2>&1 < /dev/null &

# foreground: the panel is the window you see; exec replaces this shell with it
exec ./start-panel.sh
