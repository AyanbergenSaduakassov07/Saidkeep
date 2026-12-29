# Running live captions

Host page: `/live` (behind the normal sign-in). Guest link: `/watch/<session>?t=<token>`,
shown on the host page. No sign-in for guests. A link works for 12 h (the live stream stops
at session end; the transcript stays readable), and "New link" revokes every older link.

The host page also shows a QR code for the link and a **Presenter view** button:
a full-screen page for a projector (last three lines, large type, QR in the corner
so the room can join). Add `&lang=<code>` to show one translation there.

When a guest opens a language nobody had open, the last 20 lines are translated
too, so they are not left with untranslated history.

## Speech recognition — `SAIDKEEP_LIVE_ASR`

| Value | What it does |
|---|---|
| `local` (default) | faster-whisper on this machine, utterance by utterance (cut at ~0.7 s pauses). Install: `uv pip install -r backend/requirements-local.txt`. Model: `SAIDKEEP_LIVE_WHISPER_MODEL` (default: the batch model). Captions lag a few seconds; no partials. |
| `stub` | Emits "Test caption N." every 3 s of audio. For UI work and tests; no model. |

Cloud streaming (Google Chirp 3, Azure) is not built yet; it needs an account and key.

## Translation — `SAIDKEEP_LIVE_TRANSLATOR`

| Value | What it does |
|---|---|
| `google` (default when `GOOGLE_TRANSLATE_API_KEY` is set) | Cloud Translation v2, one request per target language. |
| `llm` (default otherwise) | The configured LLM provider (`ANTHROPIC_API_KEY` / OpenAI-compatible), one call per sentence for all open languages, with the last 3 sentences as context. |

Only languages a viewer has open are translated; a language stays warm 60 s after its
last viewer leaves. Every outbound call goes through the egress log.

## Try it without keys or a microphone

```bash
SAIDKEEP_LIVE_ASR=stub .venv/bin/python -m backend.main --data-dir /tmp/live-demo
cd web && bun run dev      # open http://localhost:5173/live
```

Translations show "Translation unavailable" until a translator key is set.

For the Recall meeting bot, set `RECALL_API_KEY`, `RECALL_REGION` (defaults to `us-east-1`), and the public HTTPS `SAIDKEEP_PUBLIC_URL`. Allow WebSocket upgrades on `/api/live/sessions/*/connectors/audio/` and omit callback query strings from server and proxy logs.

## On-prem / air-gapped (Docker)

Saidkeep alongside a local Ollama container, with no cloud providers configured.

**Limit:** this profile has no speech recognition yet (the image does not install `backend/requirements-local.txt`), so audio upload and live captions fail. Text features work.

`.env` must exist and contain `SAIDKEEP_API_KEY` (see the Docker section of `README.md`). Name the service, or the default app also starts and takes the same port.

```bash
docker compose --profile onprem up -d --build saidkeep-onprem
# first run only: the model volume starts empty
docker compose --profile onprem exec ollama ollama pull qwen2.5:7b
docker compose --profile onprem exec ollama ollama pull bge-m3
```

The model router policy (`local_only`) has no env var; it is stored per org and task. Set it after startup:

```bash
SAIDKEEP_API_KEY=$(grep '^SAIDKEEP_API_KEY=' .env | tail -1 | cut -d= -f2-)
for task in live_asr final_asr extract answer translate embed; do
  curl -fsS -X PUT http://127.0.0.1:8470/api/model-policy \
    -H "Authorization: Bearer $SAIDKEEP_API_KEY" \
    -H "Content-Type: application/json" \
    -d "{\"task\":\"$task\",\"policy\":\"local_only\"}"
done
```

Air-gapped host: build the bundle on a connected machine, then load it on the target.

```bash
sh deploy/airgap-bundle.sh ./airgap-bundle     # connected machine; copy the folder across
cd airgap-bundle                               # target host from here on
sha256sum -c SHA256SUMS
docker load -i images/saidkeep-onprem.tar
docker load -i images/ollama.tar
# create .env here with SAIDKEEP_API_KEY (and any image/model overrides used when bundling)
docker compose --profile onprem run --rm --no-deps -v "$PWD:/bundle:ro" \
  --entrypoint tar ollama -xf /bundle/ollama-models.tar -C /root/.ollama --strip-components=1
docker compose --profile onprem up -d --no-build --pull never saidkeep-onprem
```

## Limits

- One server process: sessions live in memory. A restart marks running sessions
  `interrupted` and analyses what was captured.
- Behind a reverse proxy, allow WebSocket upgrade on `/api/live/sessions/*/audio`
  and disable buffering for `/api/live/view/*/events` (SSE).
