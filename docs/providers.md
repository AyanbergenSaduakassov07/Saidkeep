# Providers

Only one language model provider and one transcription provider need credentials. Provider selection is logged at startup and reported on `GET /health`.

## Language model and embeddings (`AI_PROVIDER`)

| `AI_PROVIDER` | Env vars (from `.env.example`) | Notes |
|---|---|---|
| `anthropic` *(default)* | `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | Anthropic exposes no embeddings endpoint; set `AI_EMBEDDING_PROVIDER` (or `OPENAI_API_KEY`) for embeddings. |
| `openai` | `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL`, `OPENAI_MAX_TOKENS` (example: `16000`), `OPENAI_EMBEDDING_MODEL` | Default embeddings provider. Works with any OpenAI-wire service such as OpenRouter (`OPENAI_BASE_URL=https://openrouter.ai/api/v1`). |
| `openai_compatible` | `OPENAI_COMPATIBLE_BASE_URL`, `OPENAI_COMPATIBLE_MODEL`, `OPENAI_COMPATIBLE_EMBEDDING_MODEL`, `OPENAI_COMPATIBLE_API_KEY` | Self-hosted servers (Ollama, vLLM, LM Studio). Nothing leaves your network when pointed at localhost. |

`AI_EMBEDDING_PROVIDER` can be set separately when the text model provider does not serve embeddings (for example `AI_PROVIDER=anthropic` with `AI_EMBEDDING_PROVIDER=openai`, or `AI_EMBEDDING_PROVIDER=openai_compatible` with Ollama `bge-m3`).

### Local embeddings (`bge-m3`) without paid credits

The text model can stay in the cloud while embeddings run locally:

```bash
ollama pull bge-m3
```

```dotenv
AI_EMBEDDING_PROVIDER=openai_compatible
OPENAI_COMPATIBLE_BASE_URL=http://127.0.0.1:11434/v1
OPENAI_COMPATIBLE_EMBEDDING_MODEL=bge-m3
```

After changing the embedding model, re-embed what is already stored (from the repository root, same environment as the server):

```bash
uv run python -m backend.memory.reindex
```

It checks the model answers before changing anything. Vectors from another model are never compared; until you re-index, those records are found by keyword only. Meeting-copilot segment vectors are cleared and rebuilt on the next question.

If the embedding model is unreachable or blocked by `local_only`:

- cross-meeting search and copilot use keyword matching only, and new records are indexed without vectors (re-index to add them);
- the verifier confirms items whose quote is in the cited segment and leaves the rest unverified;
- decision linking, which needs vectors, is skipped.

The similarity thresholds were not calibrated for `bge-m3`.

## Transcription (`TRANSCRIPTION_PROVIDER`)

| `TRANSCRIPTION_PROVIDER` | Env vars | Notes |
|---|---|---|
| `whisper_cloud` *(default)* | `OPENAI_API_KEY` (and optional `OPENAI_BASE_URL`) | Sends raw audio to `/audio/transcriptions`. |
| `assemblyai` | `ASSEMBLYAI_API_KEY` | Cloud transcription via AssemblyAI. |
| `faster_whisper` | `FASTER_WHISPER_MODEL` (default: `large-v3-turbo`), `HF_HUB_OFFLINE` | Runs locally; audio never leaves the machine. Requires `uv pip install -r backend/requirements-local.txt`. |

Model notes for `faster_whisper`:
- `large-v3-turbo` (~1.6 GB) is the default and handles EN/RU/KK.
- `small` is ~3× smaller and faster, but unusable for Kazakh.
- After the first download, set `HF_HUB_OFFLINE=1` to stop update checks to `huggingface.co`.

## Speaker diarization (`DIARIZATION_PROVIDER`)

| Value | Env vars | Notes |
|---|---|---|
| `pyannote_local` *(default)* | `HUGGINGFACE_TOKEN` | Local diarization when the transcription provider does not supply speaker labels. Requires `backend/requirements-local.txt`, accepting Hugging Face terms for `pyannote/speaker-diarization-3.1` and `pyannote/segmentation-3.0`, and a read token. Only model weights are downloaded; audio is processed locally. |
| `off` | — | Keep only speaker labels supplied by the transcription provider. |

## Local-only mode (Ollama / vLLM / LM Studio)

Point Saidkeep at a local OpenAI-compatible server and local Whisper so no audio or transcript leaves your machine:

```dotenv
AI_PROVIDER=openai_compatible
AI_EMBEDDING_PROVIDER=openai_compatible
OPENAI_COMPATIBLE_BASE_URL=http://127.0.0.1:11434/v1
OPENAI_COMPATIBLE_MODEL=qwen2.5:7b
OPENAI_COMPATIBLE_EMBEDDING_MODEL=bge-m3

TRANSCRIPTION_PROVIDER=faster_whisper
FASTER_WHISPER_MODEL=large-v3-turbo
# Uncomment after model weights are cached locally:
# HF_HUB_OFFLINE=1

DIARIZATION_PROVIDER=off   # or pyannote_local with weights cached locally
```

To also run via Docker Compose (`--profile onprem`) or build an air-gapped bundle, see [live-interpretation/RUNNING.md](live-interpretation/RUNNING.md). That guide also covers setting the per-task `local_only` model router policy via `PUT /api/model-policy` (which has no env var).

## Outbound host allowlist & HTTPS enforcement

`validate_inference_base_url()` in `backend/config.py` validates every custom inference base URL at startup and logs the resolved host:

- **Default allowlisted hosts:** `api.openai.com`, `api.anthropic.com`, `openrouter.ai`.
- **Loopback exempt:** `localhost`, `127.0.0.1`, and `::1` are allowed over `http://` or `https://`.
- **Plaintext HTTP refusal:** `http://` to any non-loopback host raises `ValueError` so meeting audio and transcripts never cross the network unencrypted.
- **Scheme check:** Only `http` and `https` schemes are accepted.
- **Extending the allowlist:** Add extra remote hosts explicitly via a comma-separated list:
  ```dotenv
  SAIDKEEP_ALLOWED_INFERENCE_HOSTS=llm.internal.example,gateway.corp.local
  ```
