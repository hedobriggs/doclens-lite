#!/bin/sh
# Starts Ollama, Prometheus and Grafana, downloads the models (once),
# then starts the app on port 8000. Grafana is on port 3000 and Prometheus on
# port 9090, both behind the admin password (GRAFANA_PASSWORD).
set -e

# Keep models, accounts and monitoring data on the RunPod volume, so they
# survive a pod restart. DATA_DIR picks another place (Codespaces uses it).
DATA=/data
[ -d /workspace ] && DATA=/workspace/doclens
[ -n "$DATA_DIR" ] && DATA=$DATA_DIR
mkdir -p "$DATA/ollama" "$DATA/prometheus" "$DATA/grafana"

# Optional settings file in the data folder, one NAME=value per line
# (for example ADMIN_EMAILS=you@example.com). Used in Codespaces.
if [ -f "$DATA/settings.env" ]; then
  set -a; . "$DATA/settings.env"; set +a
fi
export OLLAMA_MODELS="$DATA/ollama"
export DB_PATH="$DATA/doclens.db"

# Without GRAFANA_PASSWORD, make one up once and keep it in the data folder,
# so it stays the same after a restart.
if [ -z "$GRAFANA_PASSWORD" ]; then
  if [ -s "$DATA/grafana-password.txt" ]; then
    GRAFANA_PASSWORD=$(cat "$DATA/grafana-password.txt")
  else
    GRAFANA_PASSWORD=$(head -c 12 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')
    (umask 077; echo "$GRAFANA_PASSWORD" > "$DATA/grafana-password.txt")
  fi
  echo "GRAFANA_PASSWORD was not set. Using: $GRAFANA_PASSWORD (saved in $DATA/grafana-password.txt)"
fi

ollama serve > "$DATA/ollama.log" 2>&1 &

# Prometheus has no sign-in of its own, so give its web page the same
# admin password as Grafana (RunPod's port links are public URLs).
WEB_CONFIG=/tmp/prometheus-web.yml
HASH=$(GRAFANA_PASSWORD="$GRAFANA_PASSWORD" /venv/bin/python -c \
  'import bcrypt, os; print(bcrypt.hashpw(os.environ["GRAFANA_PASSWORD"].encode(), bcrypt.gensalt()).decode())')
printf 'basic_auth_users:\n  admin: %s\n' "$HASH" > "$WEB_CONFIG"

prometheus \
  --config.file=/app/monitoring/prometheus-single.yml \
  --web.config.file="$WEB_CONFIG" \
  --storage.tsdb.path="$DATA/prometheus" \
  --storage.tsdb.retention.time=7d \
  --web.listen-address=0.0.0.0:9090 \
  > "$DATA/prometheus.log" 2>&1 &

# Grafana only reads GF_SECURITY_ADMIN_PASSWORD when it first creates its database,
# so on later starts set the password again to match GRAFANA_PASSWORD.
if [ -f "$DATA/grafana/grafana.db" ]; then
  /usr/share/grafana/bin/grafana cli --homepath /usr/share/grafana \
    --configOverrides "cfg:default.paths.data=$DATA/grafana" \
    admin reset-admin-password "$GRAFANA_PASSWORD" > /dev/null
fi

GF_SECURITY_ADMIN_PASSWORD="$GRAFANA_PASSWORD" \
GF_USERS_ALLOW_SIGN_UP=false \
GF_AUTH_ANONYMOUS_ENABLED=false \
GF_PATHS_DATA="$DATA/grafana" \
GF_PATHS_LOGS="$DATA/grafana" \
GF_PATHS_PROVISIONING=/app/monitoring/grafana/provisioning \
GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH=/app/monitoring/grafana/dashboards/doclens.json \
PROMETHEUS_URL=http://127.0.0.1:9090 \
PROMETHEUS_PASSWORD="$GRAFANA_PASSWORD" \
DASHBOARDS_DIR=/app/monitoring/grafana/dashboards \
  /usr/share/grafana/bin/grafana server --homepath /usr/share/grafana \
  > "$DATA/grafana.log" 2>&1 &

until ollama list > /dev/null 2>&1; do sleep 1; done
echo "Downloading models (first start only)..."
ollama pull "$CHAT_MODEL"
ollama pull "$EMBED_MODEL"

# Load both models into memory now, so the first person doesn't wait a minute
# or two for it. OLLAMA_KEEP_ALIVE (set in the image) keeps them loaded.
echo "Loading the models into memory..."
/venv/bin/python - <<'PY' || true
import os, httpx
url = os.environ["OLLAMA_URL"]
httpx.post(f"{url}/api/generate", timeout=600, json={
    "model": os.environ["CHAT_MODEL"], "prompt": "Hi", "stream": False, "options": {"num_predict": 1}})
httpx.post(f"{url}/api/embed", timeout=600, json={"model": os.environ["EMBED_MODEL"], "input": "Hi"})
PY

echo "DocLens Lite is ready on port 8000 (Grafana on port 3000 and Prometheus on port 9090, user admin)"
exec /venv/bin/uvicorn app:app --host 0.0.0.0 --port 8000
