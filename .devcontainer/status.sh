#!/bin/sh
# Shown in the terminal when you open the codespace. Also starts DocLens Lite
# if it is not running.
sh "$(dirname "$0")/start.sh" > /dev/null
cat <<TEXT

  DocLens Lite
  ------------
  The app is on port 8000 and Grafana on port 3000 (see the PORTS tab).
  To let other people open the app: PORTS tab, right-click port 8000,
  Port Visibility, Public. Then share its address. Keep port 3000 private.

  Grafana: user admin, password: ${GRAFANA_PASSWORD:-$(cat "$DATA_DIR/grafana-password.txt" 2>/dev/null || echo "(not made yet, open this terminal again in a minute)")}
  Progress: tail -f $DATA_DIR/start.log

TEXT
tail -n 3 "$DATA_DIR/start.log" 2>/dev/null
