# One image with Ollama and DocLens Lite inside, for hosts that run a single
# container (such as RunPod) instead of Docker Compose.
FROM ollama/ollama:latest

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN python3 -m venv /venv && /venv/bin/pip install --no-cache-dir -r requirements.txt
COPY app.py .
COPY static static
COPY samples samples
COPY runpod/start.sh /start.sh
RUN chmod +x /start.sh

ENV OLLAMA_HOST=127.0.0.1:11434 \
    OLLAMA_URL=http://127.0.0.1:11434 \
    CHAT_MODEL=llama3.2 \
    EMBED_MODEL=nomic-embed-text
EXPOSE 8000
ENTRYPOINT ["/start.sh"]
