# The RunPod image, started a little differently: DocLens Lite runs in the
# background and the container stays up even if something in it fails, so the
# codespace always opens and you can read the log.
FROM ghcr.io/hedobriggs/doclens-lite:latest
COPY runpod/start.sh /start.sh
COPY .devcontainer/run.sh /codespace-run.sh
ENTRYPOINT ["sh", "/codespace-run.sh"]
