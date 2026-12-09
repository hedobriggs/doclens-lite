#!/bin/sh
# Starts Ollama, downloads the two models (once), then starts the app on port 8000.
set -e

# Keep models on the RunPod volume, so a restarted pod does not download them again.
if [ -d /workspace ]; then
  export OLLAMA_MODELS=/workspace/ollama
fi

ollama serve &
until ollama list > /dev/null 2>&1; do sleep 1; done

echo "Downloading models (first start only)..."
ollama pull "$CHAT_MODEL"
ollama pull "$EMBED_MODEL"

echo "DocLens Lite is ready on port 8000"
exec /venv/bin/uvicorn app:app --host 0.0.0.0 --port 8000
