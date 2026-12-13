#!/bin/bash
# Runs DocLens Lite on a Mac, using the Ollama app on the Mac for the models.
#   bash mac.sh start   start everything (first time takes a few minutes)
#   bash mac.sh stop    stop everything (your accounts and charts are kept)
#   bash mac.sh logs    watch the app's log (press Ctrl+C to stop watching)
#   bash mac.sh status  show what is running
set -e
cd "$(dirname "$0")"
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.mac.yml"
OLLAMA=http://localhost:11434

need_docker() {
  if ! docker info > /dev/null 2>&1; then
    echo "Docker isn't running. Open the Docker Desktop app, wait until it says"
    echo "it is running, then try again."
    exit 1
  fi
}

case "${1:-start}" in
  start)
    need_docker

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

    echo "Starting DocLens Lite, Prometheus and Grafana..."
    $COMPOSE up -d --build app prometheus grafana

    echo "Waiting for the app..."
    for i in $(seq 1 60); do curl -s http://localhost:8000/ > /dev/null && break; sleep 2; done
    if ! curl -s http://localhost:8000/ > /dev/null; then
      echo "The app didn't start. See what went wrong with: bash mac.sh logs"
      exit 1
    fi
    echo
    echo "Ready:"
    echo "  App:        http://localhost:8000"
    echo "  Grafana:    http://localhost:3000   (user admin, password ${GRAFANA_PASSWORD:-doclens})"
    echo "  Prometheus: http://localhost:9090"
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
  *)
    echo "Usage: bash mac.sh start | stop | logs | status"
    exit 1
    ;;
esac
