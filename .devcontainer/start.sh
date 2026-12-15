#!/bin/sh
# Starts DocLens Lite in the background, unless it is already running.
# It runs by itself when the codespace starts; run it by hand to start it again:
#   sh .devcontainer/start.sh
# The log is in /workspaces/doclens-data/start.log.
mkdir -p "$DATA_DIR"
for cmd in /proc/[0-9]*/cmdline; do
  if tr '\0' ' ' < "$cmd" 2> /dev/null | grep -qE '^((/bin/)?sh )?/start\.sh|uvicorn app:app'; then
    echo "DocLens Lite is already running. Log: tail -f $DATA_DIR/start.log"
    exit 0
  fi
done
cd /app
setsid sh /start.sh > "$DATA_DIR/start.log" 2>&1 < /dev/null &
echo "DocLens Lite is starting. The first start downloads the models (a few minutes)."
echo "Watch it with: tail -f $DATA_DIR/start.log"
