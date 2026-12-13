#!/bin/bash
# Runs DocLens Lite on a Mac, using the Ollama app on the Mac for the models.
#   bash mac.sh start          start everything (first time takes a few minutes)
#   bash mac.sh start --lan    also let other devices on the same Wi-Fi open it
#   bash mac.sh start --local  only this Mac can open it again (the default)
#   bash mac.sh stop           stop everything (your accounts and charts are kept)
#   bash mac.sh logs           watch the app's log (press Ctrl+C to stop watching)
#   bash mac.sh status         show what is running
#   bash mac.sh reset-questions [email]   give everyone (or one account) their questions back
#   bash mac.sh reset-password <email>    give an account a new password (printed for you)
#   bash mac.sh delete-test-accounts      remove the accounts made by scripts/remote_test.py
# --lan and --local are remembered, so a plain "bash mac.sh start" (and the
# automatic deploy) keeps whichever you chose last.
# To change the Grafana/Prometheus password: GRAFANA_PASSWORD=... bash mac.sh start
# To change how many questions each account gets: QUESTIONS_PER_USER=10 bash mac.sh start
# (both are remembered too).
set -e
cd "$(dirname "$0")"
OLLAMA=http://localhost:11434

# Remembered choices live outside this folder, so every copy of it shares them.
export DOCLENS_SETTINGS_DIR="$HOME/.doclens-lite"
SETTINGS="$DOCLENS_SETTINGS_DIR/settings"
MODE=local
SAVED_PASSWORD=
SAVED_QUESTIONS=
[ -f "$SETTINGS" ] && . "$SETTINGS"

ACTION=${1:-start}
if [ "$ACTION" = start ]; then
  case "${2:-}" in
    --lan) MODE=lan ;;
    --local) MODE=local ;;
    "") ;;
    *) echo "Unknown option: $2 (use --lan or --local)"; exit 1 ;;
  esac
fi
export GRAFANA_PASSWORD="${GRAFANA_PASSWORD:-${SAVED_PASSWORD:-doclens}}"
export QUESTIONS_PER_USER="${QUESTIONS_PER_USER:-${SAVED_QUESTIONS:-15}}"

COMPOSE="docker compose -f docker-compose.yml -f docker-compose.mac.yml"
[ "$MODE" = lan ] && COMPOSE="$COMPOSE -f docker-compose.lan.yml"

need_docker() {
  if ! docker info > /dev/null 2>&1; then
    echo "Docker isn't running. Open the Docker Desktop app, wait until it says"
    echo "it is running, then try again."
    exit 1
  fi
}

case "$ACTION" in
  start)
    need_docker
    mkdir -p "$DOCLENS_SETTINGS_DIR"
    printf 'MODE=%q\nSAVED_PASSWORD=%q\nSAVED_QUESTIONS=%q\n' "$MODE" "$GRAFANA_PASSWORD" "$QUESTIONS_PER_USER" > "$SETTINGS"
    chmod 600 "$SETTINGS"

    if ! curl -s "$OLLAMA/api/tags" > /dev/null; then
      echo "Starting the Ollama app..."
      open -a Ollama || true
      for i in $(seq 1 30); do curl -s "$OLLAMA/api/tags" > /dev/null && break; sleep 2; done
      if ! curl -s "$OLLAMA/api/tags" > /dev/null; then
        echo "Ollama isn't answering. Open the Ollama app from Applications and try again."
        exit 1
      fi
    fi
    for model in llama3.2 nomic-embed-text; do
      if ! curl -s "$OLLAMA/api/tags" | grep -q "\"$model"; then
        echo "Downloading $model (one time only)..."
        ollama pull "$model"
      fi
    done

    for port in 8000 3000 9090; do
      if lsof -nP -iTCP:$port -sTCP:LISTEN > /dev/null 2>&1 \
         && ! $COMPOSE ps --format '{{.Ports}}' 2>/dev/null | grep -q ":$port->"; then
        echo "Port $port is already used by something else on this Mac."
        echo "If the full DocLens is running, stop it first (bash stop-mac in its folder)."
        exit 1
      fi
    done

    echo "Building the app..."
    $COMPOSE build app

    if [ "$MODE" = lan ]; then
      # Prometheus has no sign-in of its own, so on the Wi-Fi it gets the same
      # admin password as Grafana (stored hashed, never in plain text).
      $COMPOSE run --rm --no-deps -T -e PW="$GRAFANA_PASSWORD" --entrypoint python app -c \
        'import bcrypt, os; print("basic_auth_users:\n  admin: " + bcrypt.hashpw(os.environ["PW"].encode(), bcrypt.gensalt()).decode())' \
        > "$DOCLENS_SETTINGS_DIR/prometheus-web.yml"
    fi

    echo "Starting DocLens Lite, Prometheus and Grafana..."
    $COMPOSE up -d app prometheus grafana

    # Grafana only takes its password the first time it starts, so if it was
    # changed since, set it again (after Grafana has finished starting up).
    for i in $(seq 1 60); do curl -sf http://localhost:3000/api/health > /dev/null && break; sleep 2; done
    if [ "$(curl -s -o /dev/null -w '%{http_code}' -u "admin:$GRAFANA_PASSWORD" http://localhost:3000/api/user)" = 401 ]; then
      echo "Updating the Grafana password..."
      $COMPOSE exec -T grafana grafana cli admin reset-admin-password "$GRAFANA_PASSWORD" > /dev/null
    fi

    echo "Waiting for the app..."
    for i in $(seq 1 60); do curl -s http://localhost:8000/ > /dev/null && break; sleep 2; done
    if ! curl -s http://localhost:8000/ > /dev/null; then
      echo "The app didn't start. See what went wrong with: bash mac.sh logs"
      exit 1
    fi

    # Show the password only in Terminal, never in the automatic deploy's log
    # (GitHub Actions logs are public if the repo is public).
    SHOWN_PASSWORD="$GRAFANA_PASSWORD"
    [ -t 1 ] || SHOWN_PASSWORD="(your saved password)"
    echo
    echo "Ready on this Mac:"
    echo "  App:        http://localhost:8000"
    echo "  Grafana:    http://localhost:3000   (user admin, password $SHOWN_PASSWORD)"
    if [ "$MODE" = lan ]; then
      echo "  Prometheus: http://localhost:9090   (user admin, same password)"
      IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || true)
      echo
      if [ -n "$IP" ]; then
        echo "On other computers and phones on the same Wi-Fi:"
        echo "  App:        http://$IP:8000"
        echo "  Grafana:    http://$IP:3000"
        echo "  Prometheus: http://$IP:9090"
      else
        echo "Other devices on the same Wi-Fi can use this Mac's address with :8000, :3000 and :9090."
      fi
      echo "If macOS asks whether Docker may accept incoming connections, click Allow."
      if [ "$GRAFANA_PASSWORD" = doclens ]; then
        echo "Anyone on this Wi-Fi who knows the password 'doclens' can open Grafana and"
        echo "Prometheus. To pick your own: GRAFANA_PASSWORD=your-password bash mac.sh start"
      fi
      echo "To make it reachable from this Mac only again: bash mac.sh start --local"
    else
      echo "  Prometheus: http://localhost:9090"
      echo "Only this Mac can open these. To open them to your Wi-Fi: bash mac.sh start --lan"
    fi
    echo "Each account can ask $QUESTIONS_PER_USER questions (change it with QUESTIONS_PER_USER=10 bash mac.sh start)."
    echo "Answers take about half a minute on an Intel Mac. Stop it with: bash mac.sh stop"
    ;;
  stop)
    need_docker
    $COMPOSE down
    echo "Stopped. Your accounts and charts are kept for next time."
    ;;
  logs)
    need_docker
    $COMPOSE logs -f app
    ;;
  status)
    need_docker
    $COMPOSE ps
    ;;
  reset-password)
    need_docker
    if [ -z "${2:-}" ]; then echo "Usage: bash mac.sh reset-password someone@example.com"; exit 1; fi
    $COMPOSE exec -T app python auth.py reset-password "$2"
    ;;
  delete-test-accounts)
    need_docker
    $COMPOSE exec -T app python auth.py delete-test-accounts
    ;;
  reset-questions)
    need_docker
    $COMPOSE exec -T -e EMAIL="${2:-}" app python -c '
import os, auth
email = os.environ["EMAIL"].strip().lower()
with auth.db() as conn:
    if email:
        n = conn.execute("UPDATE users SET questions_asked = 0 WHERE email = ?", (email,)).rowcount
    else:
        n = conn.execute("UPDATE users SET questions_asked = 0").rowcount
print(f"Gave {n} account(s) their questions back.")
'
    ;;
  *)
    echo "Usage: bash mac.sh start [--lan | --local] | stop | logs | status | reset-questions [email] | reset-password <email> | delete-test-accounts"
    exit 1
    ;;
esac
