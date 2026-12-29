# Privacy Model

This document summarizes what data leaves the machine, what controls exist before egress, how evidence and storage work, and how retention is enforced. For the static security audit of v0.1, see [security/v0.1-llm-and-privacy-review.md](security/v0.1-llm-and-privacy-review.md).

## What data leaves the machine

### Cloud provider mode

When using cloud providers (`anthropic`, `openai`, OpenRouter, `whisper_cloud`, `assemblyai`, Google live ASR, Google Translate), meeting audio and/or text leave the machine during processing:

| Stage | Payload sent | Destination |
|---|---|---|
| Transcription (batch) | Raw audio bytes | `OPENAI_BASE_URL` (`/audio/transcriptions`) or AssemblyAI |
| Live ASR (`google_chirp3`) | Live audio stream | `speech.googleapis.com` / `<location>-speech.googleapis.com` |
| Live translation (`google_translate`) | Transcript segment text | `translation.googleapis.com/language/translate/v2` |
| Segmentation | Segment text, batched | Embeddings endpoint |
| Extraction | Full transcript text, per topic | Chat completions endpoint |
| Topic titling | Up to 2,000 chars of transcript per topic | Chat completions endpoint |
| Verification | Claims + cited segment text | Embeddings endpoint |
| Copilot backfill | Segment text, once per meeting | Embeddings endpoint |
| Copilot question | Up to 12 retrieved segments + question | Chat completions endpoint |

Speaker labels travel with the transcript text. `Speaker.voice_embedding` (biometric) does **not** leave the machine; it is stored locally only.

### Local-only mode

With `AI_PROVIDER=openai_compatible` (e.g. Ollama or vLLM on `127.0.0.1`), `AI_EMBEDDING_PROVIDER=openai_compatible`, `TRANSCRIPTION_PROVIDER=faster_whisper`, and `DIARIZATION_PROVIDER=off` or cached `pyannote_local`, audio and transcript text stay on your host or local network. Do **not** enable cloud batch transcription (`whisper_cloud`, `assemblyai`), cloud live ASR (`google_chirp3` to `speech.googleapis.com`), or cloud live translation (`google_translate` to `translation.googleapis.com`). Set `HF_HUB_OFFLINE=1` after model downloads to prevent update checks to `huggingface.co`. See [providers.md](providers.md).

### Outbound host guard

`validate_inference_base_url()` (`backend/config.py`) restricts only LLM and Whisper base URLs to `api.openai.com`, `api.anthropic.com`, `openrouter.ai`, and loopback addresses (`localhost`, `127.0.0.1`, `::1`). Any other remote host must be explicitly listed in `SAIDKEEP_ALLOWED_INFERENCE_HOSTS`. Plaintext `http://` to any non-loopback host is refused. It does **not** gate AssemblyAI, Google Translate (`translation.googleapis.com`), or Google live ASR (`speech.googleapis.com` / `<location>-speech.googleapis.com`).

## Transcript redaction (`SAIDKEEP_REDACT_TRANSCRIPTS=1`)

Pattern-based redaction lives in `backend/meetings/redaction.py` and `backend/meetings/redaction_rules.py`. It is **off by default** because replacing details with placeholders degrades extraction fidelity, and can be enabled globally with `SAIDKEEP_REDACT_TRANSCRIPTS=1` or per organization via the privacy settings (when multiple org configs exist, the strictest config wins).

When enabled, it runs before **both** chat/extraction prompts and embedding calls, replacing matched spans with typed placeholders (e.g. `[redacted:phone]`):

| Category | Rules |
|---|---|
| `identifier` | `email`, `url`, `phone`, `postcode` |
| `financial` | `iban`, `card`, `sort_code` |
| `national_id` | `ni_number`, `ssn`, `kz_iin` (12 digits), `labelled_id` (passport, IIN, INN, tax ID) |
| `salary` | `salary`, `salary_reversed` (amounts near compensation words) |
| `health` | `health` (clauses containing diagnosis/medical-leave keywords) |

**Why names are not stripped by the identifier rules:** pattern-based redaction deliberately does not strip arbitrary person names — *"Priya will chase the invoice"* *is* the action item, and stripping names from free text would turn it into unusable output. Separately, at the cloud text provider boundary, `redact_name_batch()` masks **known roster names** (from `User.full_name`) with per-request placeholders (`[person:<nonce>:<n>]`) and restores them locally when the model returns them intact (unlisted names still require local NER, which is not yet built).

**Bottom line:** redaction is mitigation, not anonymization. Meetings that must never expose personal or regulated data to a third party should use local models, not this flag.

## Storage, evidence, and provenance

**The datastore is SQLite, not Postgres.** There is no `pgvector` and no Postgres full-text search:
- Embeddings are stored as little-endian float32 blobs in SQLite, searched by exact full scan in Python.
- Keyword search uses **SQLite FTS5**.
- Corpus retrieval sits behind the `MemoryIndex` interface (`backend/memory/base.py`) so swapping backends later does not require rewriting callers.
- Every `Decision`, `ActionItem`, `Risk`, and `Commitment` resolves to an `Evidence` record citing real `TranscriptSegment`(s) with a verbatim quote, time span, confidence, and verification verdict (`verified`, `low_confidence`, `unsupported`, `unverified`, `superseded`).
- Note on embeddings: text embeddings are partially invertible and should be treated as personal data. They are deleted alongside their source transcript during retention purges.

## Org scoping and audit log

- **Tenant pinning:** `SAIDKEEP_ORG_ID` pins the process to a single organization in legacy/single-key mode.
- **Teams mode (`SAIDKEEP_TEAMS=1`):** enables user accounts, roles, per-user API tokens, and org scoping across routes.
- **Append-only audit log:** `backend/meetings/audit.py` records access events (`view`, `listen`, `export`, `approve`, `sign`, `push`, `configure`, `handover`, `confirm`, `revoke`, `close`, `close_forced`, `reopen`) in `audit_log`. SQLite triggers (`audit_log_no_update`, `audit_log_no_delete`) block `UPDATE` and `DELETE` on `audit_log`.

## Retention and legal hold

`backend/meetings/retention.py` enforces `Organization.retention_days` (default `365`; `0` or `null` keeps meetings indefinitely).

```bash
.venv/bin/python -m backend.meetings.retention           # dry run (default)
.venv/bin/python -m backend.meetings.retention --commit  # actually delete
# or: just purge --commit
```

- **Dry run by default:** reports what would be deleted unless `--commit` is passed.
- **What is removed:** expired meetings, their recording files on disk, corpus index entries (including document text and embeddings), `TranscriptSegment` rows (**including embeddings**), `Speaker` rows (**including biometric `voice_embedding`**), extracted items, ledger records, evidence citations, documents/chunks, live sessions/translations/tokens, consent records, off-the-record gaps, topics, and approvals/signatures.
- **Legal hold:** meetings with `legal_hold_at` set are **skipped** by retention purges and counted in `PurgeReport.held`.
