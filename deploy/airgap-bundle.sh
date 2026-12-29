#!/bin/sh
# Pre-pull Docker images and Ollama model weights for an air-gapped Saidkeep
# on-prem install, save them as archives, and write SHA256SUMS.
#
# Usage:
#   deploy/airgap-bundle.sh [OUTPUT_DIR]
#
# Env overrides:
#   SAIDKEEP_IMAGE                    (default: saidkeep:onprem)
#   OLLAMA_IMAGE                      (default: ollama/ollama:0.6.8)
#   OPENAI_COMPATIBLE_MODEL           (default: qwen2.5:7b)
#   OPENAI_COMPATIBLE_EMBEDDING_MODEL (default: bge-m3)
#   INSTALL_LOCAL_DIARIZATION         (default: 0; set to 1 to install CPU PyTorch and pyannote.audio)
#
# shortcut: local ASR dependencies are installed in the image, but speech model
# weights must be transferred separately; automate that when the bundle supports
# selecting speech models and supplying gated Hugging Face credentials.
# shortcut: saves images for the host architecture only; set
# DOCKER_DEFAULT_PLATFORM when targeting another CPU/OS.
# shortcut: sha256 checksums only; add cosign verification for signed supply chain.

set -eu

OUT_DIR="${1:-./airgap-bundle}"
SAIDKEEP_IMAGE="${SAIDKEEP_IMAGE:-saidkeep:onprem}"
OLLAMA_IMAGE="${OLLAMA_IMAGE:-ollama/ollama:0.6.8}"
LLM_MODEL="${OPENAI_COMPATIBLE_MODEL:-qwen2.5:7b}"
EMBED_MODEL="${OPENAI_COMPATIBLE_EMBEDDING_MODEL:-bge-m3}"
INSTALL_LOCAL_DIARIZATION="${INSTALL_LOCAL_DIARIZATION:-0}"

ROOT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
IMAGES_DIR="$OUT_DIR/images"
MODELS_DIR="$OUT_DIR/ollama-models"

mkdir -p "$IMAGES_DIR" "$MODELS_DIR"

echo "Building app image: $SAIDKEEP_IMAGE"
docker build \
  --build-arg INSTALL_LOCAL_ASR=1 \
  --build-arg INSTALL_LOCAL_DIARIZATION="$INSTALL_LOCAL_DIARIZATION" \
  -t "$SAIDKEEP_IMAGE" \
  "$ROOT_DIR"

echo "Pulling Ollama image: $OLLAMA_IMAGE"
docker pull "$OLLAMA_IMAGE"

echo "Saving Docker images to $IMAGES_DIR"
docker save -o "$IMAGES_DIR/saidkeep-onprem.tar" "$SAIDKEEP_IMAGE"
docker save -o "$IMAGES_DIR/ollama.tar" "$OLLAMA_IMAGE"

echo "Pulling Ollama models: $LLM_MODEL, $EMBED_MODEL"
docker run --rm \
  -v "$(cd "$MODELS_DIR" && pwd):/root/.ollama" \
  --entrypoint /bin/sh \
  "$OLLAMA_IMAGE" \
  -c '
    set -eu
    ollama serve >/tmp/ollama.log 2>&1 &
    server_pid=$!
    trap "kill $server_pid 2>/dev/null || true; wait $server_pid 2>/dev/null || true" EXIT
    i=0
    while ! ollama list >/dev/null 2>&1; do
      i=$((i + 1))
      if [ "$i" -ge 30 ]; then
        echo "Ollama server did not start in time" >&2
        cat /tmp/ollama.log >&2 || true
        exit 1
      fi
      sleep 1
    done
    ollama pull "$1"
    ollama pull "$2"
  ' sh "$LLM_MODEL" "$EMBED_MODEL"

echo "Archiving Ollama models"
tar --exclude='id_ed25519*' -cf "$OUT_DIR/ollama-models.tar" -C "$OUT_DIR" ollama-models

cp "$ROOT_DIR/docker-compose.yml" "$OUT_DIR/docker-compose.yml"

echo "Writing SHA256SUMS"
if command -v sha256sum >/dev/null 2>&1; then
  (cd "$OUT_DIR" && sha256sum images/saidkeep-onprem.tar images/ollama.tar ollama-models.tar docker-compose.yml > SHA256SUMS)
elif command -v shasum >/dev/null 2>&1; then
  (cd "$OUT_DIR" && shasum -a 256 images/saidkeep-onprem.tar images/ollama.tar ollama-models.tar docker-compose.yml > SHA256SUMS)
else
  echo "Error: neither sha256sum nor shasum is installed" >&2
  exit 1
fi

echo "Done. Bundle written to: $OUT_DIR"
echo "Verify on the target host with: (cd $OUT_DIR && sha256sum -c SHA256SUMS)"
