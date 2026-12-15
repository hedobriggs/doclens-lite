#!/bin/sh
# Runs when the codespace's container starts (before the editor opens).
sh /workspaces/*/.devcontainer/start.sh 2> /dev/null || {
  mkdir -p "$DATA_DIR"
  setsid sh /start.sh > "$DATA_DIR/start.log" 2>&1 < /dev/null &
}
exec sleep infinity
