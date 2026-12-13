# One image with Ollama, DocLens Lite, Prometheus and Grafana inside, for hosts
# that run a single container (such as RunPod) instead of Docker Compose.
FROM prom/prometheus:v3.16.0 AS prometheus
FROM grafana/grafana:13.4.0-ubuntu AS grafana

FROM ollama/ollama:latest
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY --from=prometheus /bin/prometheus /usr/local/bin/prometheus
COPY --from=grafana /usr/share/grafana /usr/share/grafana

WORKDIR /app
COPY requirements.txt .
# bcrypt hashes the Prometheus password in start.sh.
RUN python3 -m venv /venv && /venv/bin/pip install --no-cache-dir -r requirements.txt bcrypt
COPY app.py auth.py metrics.py ./
COPY static static
COPY samples samples
COPY monitoring monitoring
COPY runpod/start.sh /start.sh
RUN chmod +x /start.sh

ENV OLLAMA_HOST=127.0.0.1:11434 \
    OLLAMA_URL=http://127.0.0.1:11434 \
    CHAT_MODEL=llama3.2 \
    EMBED_MODEL=nomic-embed-text
# 8000 = the app, 3000 = Grafana, 9090 = Prometheus (both password protected).
# The raw metrics (9100) stay inside.
EXPOSE 8000 3000 9090
ENTRYPOINT ["/start.sh"]
