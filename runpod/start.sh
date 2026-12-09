#!/bin/sh
# Starts Ollama, Prometheus and Grafana, downloads the models (once),
# then starts the app on port 8000. Grafana is on port 3000.
set -e

# Keep models, accounts and monitoring data on the RunPod volume, so they
# survive a pod restart.
DATA=/data
[ -d /workspace ] && DATA=/workspace/doclens
mkdir -p "$DATA/ollama" "$DATA/prometheus" "$DATA/grafana"
export OLLAMA_MODELS="$DATA/ollama"
export DB_PATH="$DATA/doclens.db"

if [ -z "$GRAFANA_PASSWORD" ]; then
  GRAFANA_PASSWORD=$(head -c 12 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')
  echo "GRAFANA_PASSWORD was not set. Generated one for this start: $GRAFANA_PASSWORD"
fi

ollama serve > "$DATA/ollama.log" 2>&1 &

prometheus \
  --config.file=/app/monitoring/prometheus-single.yml \
  --storage.tsdb.path="$DATA/prometheus" \
  --storage.tsdb.retention.time=7d \
  --web.listen-address=127.0.0.1:9090 \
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
DASHBOARDS_DIR=/app/monitoring/grafana/dashboards \
  /usr/share/grafana/bin/grafana server --homepath /usr/share/grafana \
  > "$DATA/grafana.log" 2>&1 &

until ollama list > /dev/null 2>&1; do sleep 1; done
echo "Downloading models (first start only)..."
ollama pull "$CHAT_MODEL"
ollama pull "$EMBED_MODEL"

echo "DocLens Lite is ready on port 8000 (Grafana on port 3000, user admin)"
exec /venv/bin/uvicorn app:app --host 0.0.0.0 --port 8000
