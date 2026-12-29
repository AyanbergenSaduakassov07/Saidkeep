# Saidkeep: two-stage build. The web UI is compiled with Bun, then served by
# the FastAPI process from a slim Python image. Set INSTALL_LOCAL_ASR=1 for
# local faster-whisper transcription, INSTALL_LOCAL_DIARIZATION=1 to also
# install CPU PyTorch and pyannote.audio speaker diarization, and
# INSTALL_QUEUE=1 to install the optional arq/Redis job queue worker deps.

FROM oven/bun:1 AS web
WORKDIR /build
COPY package.json bun.lock ./
COPY web/package.json ./web/
RUN bun install --frozen-lockfile
COPY web/ ./web/
RUN cd web && bun run build

FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r saidkeep && useradd -r -g saidkeep -m saidkeep
WORKDIR /app
ARG INSTALL_LOCAL_ASR=0
ARG INSTALL_LOCAL_DIARIZATION=0
ARG INSTALL_QUEUE=0
COPY backend/requirements.txt backend/requirements-local.txt backend/requirements-queue.txt /tmp/
RUN set -eu; \
    case "$INSTALL_LOCAL_ASR" in 0|1) ;; *) echo "INSTALL_LOCAL_ASR must be 0 or 1 (got: $INSTALL_LOCAL_ASR)" >&2; exit 1 ;; esac; \
    case "$INSTALL_LOCAL_DIARIZATION" in 0|1) ;; *) echo "INSTALL_LOCAL_DIARIZATION must be 0 or 1 (got: $INSTALL_LOCAL_DIARIZATION)" >&2; exit 1 ;; esac; \
    case "$INSTALL_QUEUE" in 0|1) ;; *) echo "INSTALL_QUEUE must be 0 or 1 (got: $INSTALL_QUEUE)" >&2; exit 1 ;; esac; \
    if [ "$INSTALL_LOCAL_ASR" = "1" ] || [ "$INSTALL_LOCAL_DIARIZATION" = "1" ]; then \
        apt-get update \
        && apt-get install -y --no-install-recommends ffmpeg libsndfile1 \
        && rm -rf /var/lib/apt/lists/*; \
    fi; \
    pip install --no-cache-dir -r /tmp/requirements.txt; \
    if [ "$INSTALL_LOCAL_ASR" = "1" ]; then \
        grep -E '^(faster-whisper|av)([<>=!~ ]|$)' /tmp/requirements-local.txt > /tmp/requirements-local-asr.txt; \
        pip install --no-cache-dir -r /tmp/requirements-local-asr.txt; \
    fi; \
    if [ "$INSTALL_LOCAL_DIARIZATION" = "1" ]; then \
        pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu "torchaudio<2.9"; \
        grep -E '^(pyannote\.audio|torchaudio|huggingface-hub)([<>=!~ ]|$)' /tmp/requirements-local.txt > /tmp/requirements-local-diarization.txt; \
        pip install --no-cache-dir -r /tmp/requirements-local-diarization.txt; \
    fi; \
    if [ "$INSTALL_QUEUE" = "1" ]; then \
        pip install --no-cache-dir -r /tmp/requirements-queue.txt; \
    fi; \
    rm -f /tmp/requirements.txt /tmp/requirements-local.txt /tmp/requirements-queue.txt /tmp/requirements-local-asr.txt /tmp/requirements-local-diarization.txt
COPY --chown=saidkeep:saidkeep backend/ /app/backend/
COPY --from=web --chown=saidkeep:saidkeep /build/web/dist /app/frontend/
RUN mkdir -p /app/data && chown saidkeep:saidkeep /app/data
USER saidkeep

EXPOSE 8470
HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=20s \
    CMD curl -fs http://localhost:8470/health || exit 1

# 0.0.0.0 is the container's own interface; compose publishes it on the host's
# loopback only. The server refuses to start on a non-loopback bind without
# SAIDKEEP_API_KEY, so a container is never an open endpoint.
CMD ["python", "-m", "backend.main", "--host", "0.0.0.0", "--port", "8470", "--data-dir", "/app/data"]
