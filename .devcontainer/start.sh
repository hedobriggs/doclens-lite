#!/bin/sh
# Starts DocLens Lite in the background when the codespace starts.
# The log is in /workspaces/doclens-data/start.log.
mkdir -p "$DATA_DIR"
PID_FILE="$DATA_DIR/start.pid"
# start.sh becomes the app (uvicorn) once everything is up.
if [ -s "$PID_FILE" ] && grep -qa -e start.sh -e uvicorn "/proc/$(cat "$PID_FILE")/cmdline" 2> /dev/null; then
  echo "DocLens Lite is already running."
  exit 0
fi
cd /app
setsid nohup /start.sh > "$DATA_DIR/start.log" 2>&1 < /dev/null &
echo $! > "$PID_FILE"
echo "DocLens Lite is starting. The first start downloads the models (a few minutes)."
