# Setup

Saidkeep is a self-hosted FastAPI backend (`:8470`) with a React/Vite web UI (`:5173` in dev, served from `/app/frontend/` by the API in Docker). Data lives in SQLite under `data/` (`saidkeep.db`, or an existing `meetingos.db` kept automatically for pre-rename installs).

## Local development

Prerequisites: Python 3.13 (`.venv`), `uv` (or `pip`), and `bun >= 1.0.0`.

```bash
just setup
```

`just setup` creates `.venv`, installs `backend/requirements.txt` plus `pytest`, `pytest-asyncio`, and `ruff`, runs `bun install`, and copies `.env.example` to your local env file if one does not exist.

Optional, for scanned PDFs: local OCR (Kazakh, Russian, English) uses `tesseract` with the `kaz`, `rus`, `eng` language data plus poppler's `pdftoppm` and `pdfinfo` (macOS: `brew install tesseract tesseract-lang poppler`; Debian: `apt-get install tesseract-ocr tesseract-ocr-kaz tesseract-ocr-rus poppler-utils`). Without them, only the PDF text layer is read. The Docker image does not include them.

Generate a key for `SAIDKEEP_API_KEY` (minimum 16 characters; required for any bind other than `127.0.0.1`):

```bash
.venv/bin/python -c "import secrets; print(secrets.token_urlsafe(32))"
# or: just gen-key
```

Set `SAIDKEEP_API_KEY`, one LLM provider, and one transcription provider in your environment file (see [providers.md](providers.md)).

Start both servers:

```bash
bun run dev       # or: just dev
```

Or run them separately:

```bash
bun run dev:server   # .venv/bin/python -m uvicorn backend.main:app --reload --port 8470
bun run dev:web      # cd web && bun run dev (http://localhost:5173)
```

To run the API directly without uvicorn reload:

```bash
.venv/bin/python -m backend.main --host 127.0.0.1 --port 8470 --data-dir data
```

## Demo data (no API keys required)

Seed a deterministic dataset with three meetings, playable audio, speakers, and cited decisions/commitments:

```bash
.venv/bin/python -m backend.seed_demo --data-dir data/demo
# or: just seed-demo
```

To reset and run the demo stack in one command:

```bash
bun run demo:reset
```

## Self-hosting with Docker Compose

`docker-compose.yml` defines two ways to run Saidkeep:

- **Default (`saidkeep`)** — builds the app image, reads your env file, persists data in the `meetingos-data` volume (`/app/data`), and binds `127.0.0.1:8470:8470`.
  ```bash
  docker compose up --build
  ```
- **On-prem profile (`ollama` + `saidkeep-onprem`)** — pairs Saidkeep with a local `ollama/ollama:0.6.8` container sharing its loopback network namespace so `http://127.0.0.1:11434/v1` satisfies the inference allowlist. No cloud calls are configured.
  ```bash
  docker compose --profile onprem up -d --build saidkeep-onprem
  ```
  Note: the base `Dockerfile` does not yet install `backend/requirements-local.txt` (needed for `faster_whisper` and `pyannote_local`), so audio upload and live captions require an image build stage with those dependencies. See [live-interpretation/RUNNING.md](live-interpretation/RUNNING.md) for Ollama model pulls, `local_only` policy setup, and air-gapped bundle steps.

## Health check and ports

| Service | Default address | Notes |
|---|---|---|
| API + built SPA | `http://127.0.0.1:8470` | Production / Docker bind |
| Vite dev server | `http://localhost:5173` | Local dev UI |
| MCP endpoint | `http://127.0.0.1:8470/mcp` | Streamable HTTP, mounted inside the API process |
| Health check | `GET /health` | Returns DB status and configured AI/transcription providers without calling upstream APIs |

```bash
curl -s http://127.0.0.1:8470/health
```

Response shape:

```json
{
  "status": "ok",
  "version": "...",
  "db": "connected",
  "ai": { "provider": "...", "model": "...", "configured": true },
  "transcription": { "provider": "...", "model": "...", "configured": true, "supports_diarization": false }
}
```

## Key server environment variables

| Variable | Default | Purpose |
|---|---|---|
| `SAIDKEEP_API_KEY` | *(unset)* | Shared bearer token for REST API, MCP, and browser login. Required (min 16 chars) for any bind other than `127.0.0.1`. |
| `SAIDKEEP_ORG_ID` | *(unset)* | Pin the process to a single organization ID. Requests naming another org are refused. |
| `SAIDKEEP_CORS_ORIGINS` | `localhost:5173`, `127.0.0.1:5173`, `localhost:8470`, `127.0.0.1:8470` | Extra comma-separated CORS origins. Wildcard `*` is refused because credentials are enabled. |
| `SAIDKEEP_MAX_UPLOAD_BYTES` | `262144000` (250 MiB) | Maximum audio upload size in bytes. |
| `SAIDKEEP_UPLOAD_PER_MINUTE` | `5` | Fixed-window per-client IP rate limit for uploads. |
| `SAIDKEEP_ASK_PER_MINUTE` | `20` | Fixed-window per-client IP rate limit for copilot `/ask` requests. |
| `SAIDKEEP_MAX_CONCURRENT_PROCESSING` | `2` | Maximum parallel meeting-processing pipeline jobs. |
| `SAIDKEEP_REDIS_URL` | _unset_ | Queue meeting jobs on Redis (arq) instead of running them in the API process. Needs `pip install -r backend/requirements-queue.txt` and a worker: `python -m backend.meetings.jobs --data-dir <same as the API>`. |

Additional privacy and provider variables are documented in [providers.md](providers.md) and [privacy-model.md](privacy-model.md).
