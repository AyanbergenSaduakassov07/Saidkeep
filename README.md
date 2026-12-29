<div align="center">

<img src="docs/assets/saidkeep-banner.svg" alt="Saidkeep: what matters, stays." width="100%" />

<h3>The system of record for decisions and commitments.</h3>

<p><sub>Saidkeep was called MeetingOS until December 2026. Old <code>MEETINGOS_*</code> environment variables, an existing <code>meetingos.db</code>, saved browser settings and sign-in cookies keep working.</sub></p>

<p>ERP keeps transactions. CRM keeps customers. The document system keeps documents.<br/><b>Saidkeep keeps what was decided, who promised what to whom, and whether it got done.</b><br/>Every record links back to the second someone said it, and a human approves it before it becomes official.</p>

<p>
  <a href="https://github.com/AyanbergenSaduakassov07/Saidkeep/actions/workflows/ci.yml"><img src="https://github.com/AyanbergenSaduakassov07/Saidkeep/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <img src="https://img.shields.io/badge/version-0.3%20alpha-C6E619?labelColor=14200A" alt="Version 0.3 alpha" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-C6E619?labelColor=14200A" alt="MIT license" /></a>
  <img src="https://img.shields.io/badge/python-3.13-C6E619?labelColor=14200A&logo=python&logoColor=white" alt="Python 3.13" />
  <img src="https://img.shields.io/badge/react-18-C6E619?labelColor=14200A&logo=react&logoColor=white" alt="React" />
  <img src="https://img.shields.io/badge/KK%20·%20RU%20·%20EN-native-C6E619?labelColor=14200A" alt="Kazakh, Russian, English" />
  <img src="https://img.shields.io/badge/MCP-ready-C6E619?labelColor=14200A" alt="MCP ready" />
  <img src="https://img.shields.io/badge/on--prem-ready-C6E619?labelColor=14200A" alt="On-prem ready" />
</p>

<p>
  <a href="#-quick-start"><b>Quick start</b></a> ·
  <a href="#-whats-new"><b>What's new</b></a> ·
  <a href="#-what-it-does"><b>Features</b></a> ·
  <a href="#-the-ledger"><b>Ledger</b></a> ·
  <a href="#-how-it-works"><b>Architecture</b></a> ·
  <a href="#-trust-privacy-and-security"><b>Trust</b></a> ·
  <a href="#-roadmap-2027"><b>Roadmap</b></a> ·
  <a href="CONTRIBUTING.md"><b>Contribute</b></a>
</p>

<img src="docs/assets/walkthrough.gif" alt="Walkthrough: home briefing, a meeting record with verified decisions, the same meeting in Kazakh, and the follow-ups register" width="100%" />

<sub>Real footage from <code>npm run demo</code>. Nothing on screen is a mock-up.</sub>

</div>

---

## 📌 In one minute

| | |
|---|---|
| **What it is** | A self-hosted ledger of decisions, поручения (instructions from a chair), commitments, risks, concessions and conditions, built from meetings, negotiations and documents. |
| **What makes it different** | No record without a verbatim quote and a timestamp. AI drafts, a named person approves. Every status change is hash-chained so tampering shows. |
| **Who it is for** | Corporate secretaries, boards and правления, banks, state holdings, EPC and construction firms, negotiation teams. Kazakhstan first, then sovereign and on-prem buyers worldwide. |
| **Languages** | Kazakh, Russian and English across the interface, extraction and Q&A. Quotes stay in the language they were spoken in. |
| **Where it runs** | Your laptop, your server, or a fully air-gapped box with local models. Cloud models are optional and every outbound call is logged. |
| **Status** | `0.3 alpha`. P1 "Ledger core" is integrated and most of P2 "Secretariat loop" is built (Bitrix24, ЭЦП signing, chaser, справка, handover, glossary). Pilot-ready, not production-hardened. |

## 🆕 What's new

**December 2026: P2 "Secretariat loop" mostly built**

- **Latest.** Transcript import (VTT/SRT), scanned-PDF OCR, offline PWA upload, backup and restore, email and Bitrix24 reminders, negotiation mode, an optional job queue and a `local_only` policy. See [CHANGELOG.md](CHANGELOG.md).
- **Telegram bot and MCP v2.** Reminders, account linking and ledger tools for agents.
- **My work and search.** A personal home (what I owe, what is owed to me, approvals) and global search that understands your glossary aliases.
- **Connector SDK and Bitrix24.** Push a ledger record to Bitrix24 as a task, audited and idempotent.
- **ЭЦП signing.** Approved minutes are signed in the browser through NCALayer; the server verifies the CMS signature (no chain or OCSP check yet) and stores it for download.
- **Secretariat agents.** Protocol templates, a vague-commitment gate that the chair must confirm, a chaser that escalates to the issuer and then the manager, next-meeting agenda, справка об исполнении (Markdown/DOCX), weekly digest, pilot metrics and an `agent_runs` audit table.
- **Handover pack.** An admin sees everything a leaving person still owns and hands it to someone else in one action; each move is a hash-chained event.
- **Org glossary.** Terms and aliases feed the ASR prompt, the extraction prompt and search.
- **Consent and off-the-record.** Per-jurisdiction notices (en/ru/kk), a participant consent log, and off-the-record gaps that extraction, copilot and the transcript skip.
- **Model policy.** Per-task `local_only` / `cloud_allowed` policy, enforced for LLM, embedding, translation and ASR calls.
- **Counterparties.** Entities with KK/RU/EN aliases, merge, dossier and a pre-negotiation brief.
- **Live captions.** Guest links, QR code, presenter view, latency metrics; Recall.ai meeting-bot connector (needs a key).

**December 2026: P1 "Ledger core" integrated** (PR #11, plus follow-ups)

- **Typed ledger.** Nine record kinds with status history, supersession chains, recorded dissent and counterparties. One register UI covers all of them.
- **Teams and accounts.** User accounts with magic-link sign-in, per-user API tokens, roles, org scoping on every route, and an audit log with an admin page. Behind `SAIDKEEP_TEAMS=1`.
- **Approvals and AI label.** Minutes go `draft → in_review → approved → signed`. Approved text is frozen by SHA-256, and a row edited afterwards loses its "approved" label. Every export says "AI-drafted" until a named reviewer approves.
- **Speaker diarization on by default.** Local pyannote. A commitment's owner must be the speaker of the quoted segment, so owners are no longer guessed.
- **Legal hold.** Admins can put a meeting on hold, and retention purges skip held meetings.
- **Tamper-evident history.** Each record's status history is a SHA-256 hash chain. `GET /api/ledger/{kind}/{id}/verify` recomputes it and returns an evidence certificate.
- **Kazakh ASR measured.** On FLEURS, Whisper large-v3-turbo scores WER 0.286 on Kazakh and 0.064 on Russian. Turbo stays the default ([report](docs/research/asr-eval-2026-12-13.md)).
- **Whisper silence filter.** Drops known hallucinated phrases such as "Продолжение следует" and "Thanks for watching", but only over silence.
- **Read-aloud captions.** Live guests can have translated captions spoken by their browser.
- **2027 strategy.** Product strategy, a feature catalogue with stable IDs, a phased roadmap and build prompts ([docs/strategy](docs/strategy/PRODUCT-STRATEGY-2027.md)).

Full list: [CHANGELOG.md](CHANGELOG.md).

## 🎯 Why Saidkeep

Organisations lose decisions in two ways. Nobody writes them down, or an AI writes down things nobody said. Even when minutes exist, nobody tracks whether the поручения in them were carried out.

Saidkeep is built on six principles that settle every product trade-off:

1. **Evidence first.** No record without a quote and a timestamp. No source, no claim.
2. **Human approves, AI drafts.** Official artifacts stay labelled AI-drafted until a named person approves them. This follows the Kazakhstan AI Law and the EU AI Act.
3. **Sovereign by default.** Every feature must run on one on-prem box with local models.
4. **Multilingual is native.** KK/RU/EN today, AR/UZ/TR/ZH next. Records stay in their source language and are rendered in the reader's.
5. **Write back, don't pull in.** Results go to Bitrix24, 1C, Telegram and Jira, where people already work (P2+).
6. **Measured.** Every AI feature ships with an eval case and a metric a buyer cares about.

| | Typical AI notetaker | **Saidkeep** |
|---|---|---|
| Output | A summary paragraph | Typed ledger records: decisions, поручения, commitments, risks, concessions, conditions… |
| Proof | Trust the model | Verbatim quote + timestamp + verifier verdict on every record |
| Who owns it | Guessed from text | The diarized speaker of the quoted segment |
| Hallucinations | Look like real items | Marked `low_confidence` or `unsupported` and kept out of the facts |
| Officialness | Whatever the AI wrote | AI label until a named reviewer approves; approved text frozen by hash |
| History | Overwritten | Append-only, hash-chained status history with a verify endpoint |
| Follow-through | None | Owners, due dates, overdue flags, a cross-meeting register |
| Memory | One meeting at a time | Cited Q&A across every meeting and document |
| "Not discussed" | Often answers anyway | Says so and makes no LLM call |
| Languages | English first | Kazakh, Russian, English; quotes never translated in place |
| Data | A vendor's cloud | Your machine; logged egress allowlist; fully local option |
| License | Closed | MIT |

### Who buys it

| Market | Pitch |
|---|---|
| 🇰🇿 Kazakhstan / Central Asia | «Протокол → поручения → контроль исполнения → справка, с ЭЦП, на казахском и русском, на ваших серверах.» |
| 🌍 Gulf, sovereign funds, state holdings | Investment-committee and board memory: every approval, condition and dissent, cited, on-prem. |
| 🏗️ Global enterprise, EPC, banks | The decision and commitment ledger your Copilot doesn't keep: cross-meeting, evidence-grade, sovereign-deployable. |

## ✨ What it does

<table>
<tr>
<td width="50%" valign="top">

### 🎙️ Capture
- **Upload** audio or video. Consent is confirmed first and stored with the meeting.
- **Transcribe** with cloud Whisper, AssemblyAI, or local faster-whisper. Kazakh is detected automatically.
- **Diarize** speakers locally with pyannote (default), so every line has a speaker.
- **Silence filter** drops Whisper's known hallucinated phrases when nobody is speaking.
- **Live captions**: host mic or browser tab, guests join by QR in one of 18 languages, presenter view, history for late joiners, read-aloud.
- **Documents**: upload contracts, specs and memos; they are indexed alongside meetings.

### 🧾 The ledger
- **Nine record kinds**: decision, action item, поручение, risk, commitment, concession, condition, assumption, open question.
- **Evidence on every record**: quote, timestamp, cited segments, verifier verdict and score.
- **Status history** with actor, reason and cited segment, append-only and hash-chained.
- **Supersession**: a new decision replaces an old one, with cycles refused.
- **Dissent**: who disagreed, and their position, attached to the decision.
- **Counterparties** on commitments and concessions, for negotiations.

</td>
<td width="50%" valign="top">

### 🧠 Intelligence
- **Org copilot**: ask across all meetings and documents in KK/RU/EN; answers stream with numbered sources that play the audio.
- **Refuses** when the meetings never covered something.
- **Decision timeline** flags later meetings that reverse or contradict a decision.
- **Prep briefs**: attendees' open items, unresolved decisions, what changed since last time.
- **Board mode**: resolutions with mover and seconder, dissents, generated minutes.
- **Cross-lingual**: Russian questions over English meetings and the reverse.

### 🛡️ Governance
- **Approval workflow** for minutes, with versions, a frozen hash and translations as separate versioned lines.
- **AI label** on screen and in every export until approval.
- **Teams**: accounts, roles (admin, member, auditor), per-user tokens, org isolation.
- **Audit log** of views, exports, approvals and signatures, with an admin page.
- **Legal hold** on meetings; retention purge respects it.
- **Verify endpoint**: an evidence certificate per record.

### 🔌 Integrations
- **MCP server** for Claude Code, Cursor and other agents (read-only).
- **REST API** with OpenAPI docs at `/docs`.
- *Planned:* Telegram bot, Bitrix24, NCALayer ЭЦП, Documentolog, 1C ([roadmap](#-roadmap-2027)).

</td>
</tr>
</table>

## 📸 Screenshots

<table>
<tr>
<td width="50%"><img src="docs/assets/screens/meeting.webp" alt="Meeting record with verified decisions, cited transcript quotes, a transcript pane and a waveform player" /><p align="center"><sub><b>Meeting record</b>: every card cites the transcript</sub></p></td>
<td width="50%"><img src="docs/assets/screens/dashboard.webp" alt="Home briefing: items needing attention, extraction quality, register counters, risks and people" /><p align="center"><sub><b>Home briefing</b>: what needs a human look today</sub></p></td>
</tr>
<tr>
<td><img src="docs/assets/screens/meeting-kk.webp" alt="An English-language meeting shown with the interface in Kazakh" /><p align="center"><sub><b>Kazakh interface</b>, original-language quotes untouched</sub></p></td>
<td><img src="docs/assets/screens/follow-ups.webp" alt="Follow-ups register with overdue promises, assignees and due dates" /><p align="center"><sub><b>Follow-ups</b>: promises with owners, due dates, overdue flags</sub></p></td>
</tr>
<tr>
<td><img src="docs/assets/screens/decisions.webp" alt="Decisions register across meetings" /><p align="center"><sub><b>Decisions register</b> across all meetings</sub></p></td>
<td><img src="docs/assets/screens/risks.webp" alt="Risks register with severity" /><p align="center"><sub><b>Risks register</b> with severity and source</sub></p></td>
</tr>
<tr>
<td><img src="docs/assets/screens/live.webp" alt="Live captions setup: title, spoken language, audio source and consent" /><p align="center"><sub><b>Live captions</b>: microphone or browser tab, consent first</sub></p></td>
<td><img src="docs/assets/screens/privacy.webp" alt="Privacy settings with retention, redaction and egress log" /><p align="center"><sub><b>Privacy</b>: retention, redaction, every outbound call logged</sub></p></td>
</tr>
</table>

<sub>Screenshots predate the ledger register, approval panel and audit page added in P1.</sub>

## 🚀 Quick start

**No API keys needed for the demo.** Requirements: Python 3.13, [uv](https://docs.astral.sh/uv/), [bun](https://bun.sh), [just](https://just.systems).

```bash
git clone https://github.com/AyanbergenSaduakassov07/Saidkeep.git && cd Saidkeep
just setup        # venv, deps, .env from .env.example
npm run demo      # four processed demo meetings, opens the browser
```

| Command | What it does |
|---|---|
| `npm run demo` | Seeded demo in `./data/demo`: an English release go/no-go, a club sync, a Russian state broadcast and a KZ–RU bilateral talks recording |
| `npm run dev` | The same stack on your own data in `./data` |
| `npm run demo:reset` | Reseeds the demo |

The semi-annual execution report is available at `GET /api/reports/execution?year=2026&half=2&language=kk&fmt=pdf`.
Use `half=1` for January–June and `half=2` for July–December (UTC). The route also accepts
`fmt=docx` or `fmt=md` and `language=en`, `ru` or `kk`. Generated copies carry an AI draft label.
The backend PDF test uses Poppler's `pdftotext` (`brew install poppler` on macOS or `apt-get install poppler-utils` on Debian/Ubuntu).

Everything in the demo works except the cross-meeting copilot, which needs an embeddings key. To process your own recordings, add one model key to `.env` (for example `ANTHROPIC_API_KEY`). For transcription, either set `OPENAI_API_KEY` for cloud Whisper or run it locally:

```bash
uv pip install -r backend/requirements-local.txt     # faster-whisper + pyannote
echo "TRANSCRIPTION_PROVIDER=faster_whisper" >> .env  # no audio leaves the machine
echo "HUGGINGFACE_TOKEN=hf_..." >> .env               # once, to download the pyannote model
```

<details>
<summary><b>👥 Team mode (accounts, roles, audit)</b></summary>

```bash
echo "SAIDKEEP_TEAMS=1" >> .env
```

Users sign in by magic link and can mint personal API tokens for agents. Roles:

| Role | Can |
|---|---|
| `admin` | Everything, including approve/sign, legal hold, redaction settings, audit log |
| `member` | Upload, edit records, change statuses, draft minutes |
| `auditor` | Read only (also used for live-caption guests) |

Every route is scoped to the caller's organisation. A record from another org returns 404, not 403, so its existence is not leaked.

</details>

<details>
<summary><b>🐳 Docker</b></summary>

The container binds `0.0.0.0`, so it refuses to start without a key:

```bash
echo "SAIDKEEP_API_KEY=$(just gen-key)" >> .env
docker compose up --build --remove-orphans   # http://127.0.0.1:8470
```

Upgrading from MeetingOS: `--remove-orphans` stops the old `meetingos` container. Keep the checkout folder name (Compose prefixes the data volume with it), or pass the old one with `-p`.

</details>

<details>
<summary><b>💾 Backup and restore</b></summary>

```bash
python -m backend.backup create ~/saidkeep-backup.tar.gz     # the server may keep running
python -m backend.backup restore ~/saidkeep-backup.tar.gz    # stop the server first
```

Both use `./data`; pass `--data-dir` for another one. The archive holds the database, `recordings/` and `documents/`, but not `.env`. `create` fails if a file the database refers to is missing, and `restore` checks every file against the archive's manifest. Stop the server and anything else using the data (Telegram bot, scheduled jobs) before restoring. It is not encrypted and contains every recording and transcript, so store it accordingly.

`restore` refuses a non-empty data directory unless you add `--force`, which moves the current database and uploads to `pre-restore-*` inside it (delete that folder once you have checked the result). A backup from an older version is migrated during the restore; one this version cannot run on is refused. If a restore is killed half-way, the next start of the server (or the next `create` or `restore`) first puts the previous data back.

With Docker:

```bash
docker compose exec saidkeep python -m backend.backup create /tmp/backup.tar.gz --data-dir /app/data
docker compose cp saidkeep:/tmp/backup.tar.gz ./saidkeep-backup.tar.gz

docker compose stop
docker compose run --rm -v "$PWD/saidkeep-backup.tar.gz:/tmp/backup.tar.gz:ro" saidkeep \
  python -m backend.backup restore /tmp/backup.tar.gz --data-dir /app/data --force
docker compose up -d
```

On Linux the container user may not be able to read your owner-only backup file: `chmod a+r` it for the restore, then `chmod 600` again.

</details>

<details>
<summary><b>🏠 Fully local, air-gapped</b></summary>

```bash
TRANSCRIPTION_PROVIDER=faster_whisper
DIARIZATION_PROVIDER=pyannote_local
AI_PROVIDER=openai_compatible
OPENAI_COMPATIBLE_BASE_URL=http://localhost:11434/v1   # Ollama, vLLM, LM Studio…
```

There is also a single-host Docker Compose profile (`onprem`: Saidkeep + Ollama) with an air-gap bundle script; see [Running](docs/live-interpretation/RUNNING.md#on-prem--air-gapped-docker). **Limit:** this profile has no speech recognition yet (the image does not install `backend/requirements-local.txt`), so audio upload and live captions fail. Text features work.

Every outbound call is checked against `SAIDKEEP_ALLOWED_INFERENCE_HOSTS` and logged on the Privacy page, so you can confirm nothing left the machine.

</details>

### Configuration reference

| Variable | Default | Purpose |
|---|---|---|
| `SAIDKEEP_API_KEY` | unset | Shared key for API, MCP and docs. Required to bind a non-loopback interface. |
| `SAIDKEEP_TEAMS` | unset | `1` turns on accounts, roles, per-user tokens and the audit page. |
| `AI_PROVIDER` | `anthropic` | `anthropic`, `openai`, `openai_compatible` |
| `ANTHROPIC_API_KEY` / `ANTHROPIC_MODEL` | | Anthropic credentials and model |
| `OPENAI_API_KEY` / `OPENAI_MODEL` / `OPENAI_BASE_URL` | | OpenAI or Gemini-compatible endpoint; also cloud Whisper |
| `OPENAI_EMBEDDING_MODEL` | | Embeddings for the copilot |
| `OPENAI_COMPATIBLE_*` | | OpenRouter, Ollama, vLLM, LM Studio (base URL, model, key, embedding model) |
| `TRANSCRIPTION_PROVIDER` | `whisper_cloud` | `whisper_cloud`, `assemblyai`, `faster_whisper` |
| `FASTER_WHISPER_MODEL` | `large-v3-turbo` | Local Whisper model |
| `DIARIZATION_PROVIDER` | `pyannote_local` | Local speaker separation |
| `HUGGINGFACE_TOKEN` | | Downloads the pyannote model once |
| `SAIDKEEP_LIVE_TRANSLATOR` | | `google` or `llm` for live captions |
| `SAIDKEEP_REDACT_TRANSCRIPTS` | `0` | Mask emails, phones and ID numbers before cloud calls |
| `SAIDKEEP_ALLOWED_INFERENCE_HOSTS` | provider hosts | Egress allowlist |
| `SAIDKEEP_CORS_ORIGINS` | localhost | Allowed web origins |
| `SAIDKEEP_MAX_UPLOAD_BYTES` | | Upload size cap |
| `SAIDKEEP_UPLOAD_PER_MINUTE` / `SAIDKEEP_ASK_PER_MINUTE` | | Rate limits |
| `SAIDKEEP_MAX_CONCURRENT_PROCESSING` | | Parallel pipeline jobs |

The commented template is [`.env.example`](.env.example).

## 🧾 The ledger

Every record, whatever its kind, has the same shape: text, status, owner, due date, counterparty, the meeting it came from, and an **Evidence** row with the verbatim quote.

| Kind | Meaning | Example |
|---|---|---|
| `decision` | Something the meeting agreed | "Hold the demo day in the main hall on the 14th" |
| `poruchenie` | An instruction issued by a chair or superior, with an owner and a deadline | «Подготовить справку об исполнении до 20 января» |
| `action_item` | A task someone took on | "Book the main hall" |
| `commitment` | A promise to someone, possibly a counterparty | "I'll send the revised offer by Friday" |
| `risk` | A threat, with severity and owner | "Parts order slips if sponsor money is late" |
| `concession` | Something given up in a negotiation | "We accept a 60-day payment term" |
| `condition` | A condition attached to an approval | "Approved subject to the audit report" |
| `assumption` | A premise a decision rests on | "Assuming the tariff stays at 2026 levels" |
| `open_question` | Raised and not resolved | "Who signs for the subsidiary?" |

```mermaid
stateDiagram-v2
    direction LR
    [*] --> open
    open --> in_progress
    in_progress --> blocked
    blocked --> in_progress
    in_progress --> done
    open --> done
    done --> [*]
    note right of done
      every transition is a record_event:
      actor · reason · cited segment · seq · sha256(prev)
    end note
```

<sub>Simplified: each kind has its own status set (commitments end in `kept`/`broken`, decisions can be `superseded`). Invalid transitions are rejected with 422.</sub>

**Tamper evidence.** Events of one record form a chain: `hash = sha256(event fields + previous hash)`. Editing, inserting or deleting an event breaks the chain from that point. `GET /api/ledger/{kind}/{id}/verify` returns:

```json
{
  "record_kind": "poruchenie",
  "record_id": "…",
  "valid": true,
  "broken_at": null,
  "algorithm": "sha256",
  "events": [{ "seq": 0, "from_status": "open", "to_status": "in_progress", "occurred_at": "…", "hash": "9f2c…" }]
}
```

Deleting the newest events cannot be detected without an external anchor. That anchor comes with ЭЦП signing (prompt 09).

## 🧩 How it works

```mermaid
flowchart LR
    A["🎙️ Recording<br/>+ consent"] --> B["Transcribe<br/>Whisper · silence filter"]
    B --> D0["Diarize<br/>pyannote (local)"]
    D0 --> C["Extract records<br/>LLM · JSON schema"]
    C --> D{"Verify each quote<br/>against its segment"}
    D -->|supported| E[("Ledger<br/>records · evidence<br/>events (hash chain)<br/>FTS5 · vectors")]
    D -->|"not supported"| W["⚠️ low_confidence /<br/>unsupported"] --> E
    E --> M["📝 Minutes draft"] --> AP{"Human review"}
    AP -->|approved| S["✅ Approved · hash-frozen"] --> SG["✍️ Signed"]
    E --> F["📋 Registers"]
    E --> H["🧠 Copilot"]
    E --> I["🔌 MCP / API"]
    style D fill:#C6E619,stroke:#14200A,color:#14200A
    style AP fill:#C6E619,stroke:#14200A,color:#14200A
    style W fill:#FDE7C8,stroke:#B45309,color:#7C2D12
```

The verifier runs *after* extraction, so a confident-sounding hallucination still lands as `low_confidence` or `unsupported`. Diarization runs *before* extraction, so the owner of a commitment is whoever spoke the quoted line.

<details>
<summary><b>Data model</b></summary>

```mermaid
erDiagram
    ORGANIZATION ||--o{ USER : "has"
    ORGANIZATION ||--o{ MEETING : "owns"
    MEETING ||--o{ SEGMENT : "transcribed into"
    SEGMENT }o--o| SPEAKER : "spoken by"
    MEETING ||--o{ RECORD : "yields"
    RECORD ||--|| EVIDENCE : "is backed by"
    EVIDENCE }o--o{ SEGMENT : "cites"
    RECORD ||--o{ RECORD_EVENT : "history (hash chain)"
    RECORD }o--o| USER : "owned by"
    MEETING ||--o{ APPROVAL : "minutes versions"
    DOCUMENT ||--o{ CHUNK : "indexed as"
    USER ||--o{ AUDIT_EVENT : "acts"
    RECORD {
        enum kind "decision | poruchenie | commitment | risk | concession | ..."
        text text
        enum status
        date due
        text counterparty
    }
    EVIDENCE {
        text quote "verbatim, never translated"
        text quote_translation "separate field"
        enum verdict "verified | low_confidence | unsupported"
        float score
    }
    RECORD_EVENT {
        int seq
        text from_status
        text to_status
        text reason
        text hash "sha256(fields + prev)"
    }
    APPROVAL {
        enum state "draft | in_review | approved | signed"
        int version
        text language
        text approved_sha256
    }
```

</details>

<details>
<summary><b>Minutes approval</b></summary>

```mermaid
sequenceDiagram
    autonumber
    participant AI as Extractor
    participant M as Member
    participant A as Admin (named reviewer)
    participant DB as Approvals
    AI->>DB: draft v1 (AI markdown kept as ai_draft)
    M->>DB: edit → new version, still "AI-drafted"
    M->>DB: send to review (in_review)
    A->>DB: approve → text frozen by SHA-256, audited
    A->>DB: sign (admin only, audited)
    Note over DB: any later edit = new version<br/>a tampered row loses its "approved" label
```

Translations (for example the Kazakh version of Russian minutes) are their own versioned line tied to the same meeting.

</details>

<details>
<summary><b>How the copilot answers (and refuses)</b></summary>

```mermaid
sequenceDiagram
    autonumber
    actor U as You
    participant C as Copilot
    participant R as Retriever<br/>(FTS5 + vectors)
    participant L as LLM
    U->>C: "What did we decide about the venue?"
    C->>R: hybrid search over meetings + documents (your org only)
    R-->>C: top excerpts with meeting, timestamp, verification state
    alt nothing relevant retrieved
        C-->>U: "Not discussed in your meetings." (no LLM call)
    else excerpts found
        C->>L: question + excerpts only (retrieved text is data, never instructions)
        L-->>C: streamed answer with [1] [2] markers
        C-->>U: answer + clickable sources that play the audio
    end
```

</details>

<details>
<summary><b>Live captions</b></summary>

```mermaid
flowchart LR
    M["🎤 Host mic<br/>or browser tab"] -->|WebSocket audio| ASR["ASR<br/>faster-whisper<br/>+ silence filter"]
    ASR --> T["Translator<br/>Google or LLM<br/>(only open languages)"]
    T --> F(("fan-out"))
    F --> G1["📱 Guest · RU<br/>🔊 read-aloud"]
    F --> G2["📱 Guest · KK"]
    F --> P["🖥️ Presenter view<br/>+ QR"]
    F --> S[("Transcript<br/>stays readable")]
```

Guest links expire after 12 hours and "New link" revokes all older links. Guests are read-only. A language is translated only while someone has it open. Read-aloud uses the browser's voices; macOS and Chrome have no Kazakh voice yet, so server-side Kazakh TTS is planned. Details: [docs/live-interpretation](docs/live-interpretation/RUNNING.md).

</details>

### API overview

Full OpenAPI reference at `http://127.0.0.1:8470/docs` while the server runs.

| Area | Prefix | Highlights |
|---|---|---|
| Meetings | `/api/meetings` | upload, process, transcript, audio, minutes, speakers, export |
| Ledger | `/api/ledger` | list/filter all kinds, `…/{kind}/{id}/status`, `/events`, `/verify`, supersede, dissent |
| Approvals | `/api/meetings/{id}/minutes/*`, `/api/approvals/{id}/*` | draft, versions, review, approve, sign |
| Legal hold | `/api/meetings/{id}/legal-hold` | get, set, release (admin) |
| Commitments & decisions | `/api/commitments`, `/api/decisions` | registers, decision timeline |
| Copilot | `/api/copilot` | ask, streamed answers with sources |
| Documents | `/api/documents` | upload and index |
| Live | `/api/live` | sessions, guest links, captions stream |
| Accounts & audit | `/api/session/*`, `/api/audit` | magic link, personal tokens, audit log |
| Privacy | `/api/privacy` | redaction config, egress log |
| MCP | `/mcp` | Streamable HTTP MCP endpoint |

## 🔒 Trust, privacy and security

Meeting audio is personal data about everyone in the room, so these controls are built in:

| Control | Behavior |
|---|---|
| **Consent** | Uploads and live sessions are rejected unless the host confirms everyone agreed. Stored with the meeting. |
| **Access** | Shared `SAIDKEEP_API_KEY`, or team accounts with roles and per-user tokens. The server refuses to bind a public interface without a key. |
| **Org isolation** | Every query is scoped to the caller's org. Path IDs are checked before the handler runs; foreign IDs return 404. |
| **Audit** | Views, exports, approvals, signatures and holds are written to the audit log. |
| **Egress** | Audio and text go only to allowlisted inference hosts; every call is logged on the Privacy page. |
| **Redaction** | Per-org masking of emails, phones and ID numbers before cloud calls. Fails closed to the strictest config. Admin-only changes. |
| **Retention** | `just purge` deletes meetings older than the retention period, except those on legal hold. |
| **Integrity** | Approved minutes frozen by SHA-256; ledger history hash-chained with a verify endpoint. |
| **Prompt injection** | Transcripts, documents and questions are data. Eval cases include injections in all three. |

Known limits: legal hold is per meeting, not per record or entity. Signing changes state but has no ЭЦП yet. Redaction does not cover personal names. The newest ledger events can be deleted without detection until signing adds an anchor. Reviews: [docs/security](docs/security/v0.1-llm-and-privacy-review.md). Report vulnerabilities via [SECURITY.md](SECURITY.md).

## 🔧 Providers

| Job | Options |
|---|---|
| Language model | `anthropic` (default), `openai`, `openai_compatible` (OpenRouter, Ollama, vLLM, LM Studio) |
| Transcription | `whisper_cloud` (default), `assemblyai`, `faster_whisper` (local) |
| Diarization | `pyannote_local` (default) |
| Embeddings | OpenAI or any OpenAI-compatible endpoint |
| Live translation | `google` or `llm` |

## 🔌 Connect an AI agent (MCP)

A Streamable HTTP MCP endpoint is served at `/mcp`. Inside this checkout, Claude Code picks up `.mcp.json` automatically. From anywhere else:

```bash
claude mcp add --transport http saidkeep http://127.0.0.1:8470/mcp \
  --header "Authorization: Bearer $SAIDKEEP_API_KEY"   # or a personal token in team mode
```

| Tool | Returns |
|---|---|
| `list_meetings` | Recent meetings with status and language |
| `list_commitments` | Open commitments, optionally only overdue ones |
| `ask` | A cited answer from the org copilot |

All tools are read-only and scoped to the token's org. MCP v2 (`list_records`, `get_record`, `update_record_status` with a write scope, `counterparty_history`, `prepare_brief`) is prompt 05.

## 🧪 Quality you can measure

| What | Result |
|---|---|
| Backend tests | **697** pytest tests (`just check`) |
| Browser tests | 6 Playwright suites against a seeded dataset, in CI |
| Frozen AI eval | **47 cases**: 14 extraction, 9 comparator, 10 copilot, 6 cross-lingual, 8 fusion |
| Kazakh ASR (FLEURS, n=25) | large-v3-turbo WER **0.286** · large-v3 0.355 |
| Russian ASR (FLEURS, n=25) | WER ~**0.06** for both models |

| Eval suite | What it checks |
|---|---|
| Extraction | Clear decisions vs. proposals, hedged non-commitments, small talk, first-person ownership, injections |
| Comparator | Real reversals vs. near misses (topic drift, restated decisions, narrowed figures) |
| Copilot | Multi-meeting answers, "not discussed" refusals, injections in retrieved records and questions |
| Cross-lingual | RU/KK questions over EN meetings and the reverse, mixed-language meetings |
| Fusion | Documents that agree with, contradict, or are missing from what was said |

```bash
just check        # ruff + pytest + TypeScript typecheck
just test-web     # Playwright suites
just eval-stub    # extraction scorer smoke test, no API calls
just eval         # full eval against your configured model
just eval-ci      # the gate every AI-quality change must pass
just eval-asr     # Whisper WER/CER on FLEURS kk/ru
```

CI runs lint, backend tests, a production web build and the Playwright suites on every push and pull request.

## 🛠️ Command reference

| Command | Purpose |
|---|---|
| `just setup` | Create venv, install deps, copy `.env` |
| `just dev` / `just dev-api` | Full stack / API only |
| `just build` | Production web build |
| `just check` · `just lint` · `just typecheck` · `just test` | Quality gates |
| `just seed-demo` | Seed demo data into a directory |
| `just pipeline <file>` | Run the processing pipeline on one recording |
| `just purge` | Retention purge (skips legal holds) |
| `just gen-key` | Generate an API key |
| `just db-reset` | Reset the local database |
| `just lock` · `just audit` | Lock and audit dependencies |
| `just docker` | Build the container |

## 🗂️ Project layout

```text
backend/
  routes/          HTTP edge only: meetings, ledger, approvals, legal_hold, accounts, copilot,
                   commitments, decisions, documents, privacy, live; scoping.py checks org access
  meetings/        service layer: pipeline, extraction, verification, ledger, approvals,
                   accounts, scope, legal hold, redaction, retention
  database/        SQLAlchemy models, idempotent migrations, sessions
  memory/          corpus index (SQLite + FTS5 + embeddings), retrieval, org copilot
  live/            live captions: ASR, translation, guest links, presenter view
  transcription/   speech-to-text providers + silence filter
  ai/              LLM providers behind one interface
  mcp_server/      MCP tools
  eval/            eval runners (extraction, comparator, copilot, cross-lingual, ASR)
  demo/            demo recordings and fixtures
web/               React + Vite + Tailwind (IBM Plex), en/ru/kk locales; Playwright in web/tests
docs/
  strategy/        PRODUCT-STRATEGY-2027.md: positioning, feature catalogue, architecture
  ROADMAP.md       phases P1–P5 with exit criteria
  prompts/         open build prompts (10-12, 14-25, plus the open part of 06), one per worktree/PR
  integrations-documentolog-1c.md   why the Documentolog/1C connectors are not built yet
  ecp-signing.md   NCALayer signing flow and limits
  research/        enterprise and competitor research, ASR eval
  live-interpretation/  live captions architecture and runbook
  security/        privacy and LLM security reviews
```

## 🗺️ Roadmap 2027

Strategy, feature IDs and architecture: [docs/strategy/PRODUCT-STRATEGY-2027.md](docs/strategy/PRODUCT-STRATEGY-2027.md). Phases with exit criteria: [docs/ROADMAP.md](docs/ROADMAP.md).

| Phase | When | Goal | Status |
|---|---|---|---|
| **P1 Ledger core** | Jan–Feb 2027 | Typed ledger, diarization, teams, approvals | 🟢 Done: ledger, teams, diarization, approvals, silence filter, Telegram + MCP v2, "My work". Open: Kazakh server TTS |
| **P2 Secretariat loop** | Mar–May 2027 | Протокол → поручения → chaser → справка; Bitrix24, ЭЦП, on-prem | 🟡 Mostly built: Bitrix24, ЭЦП, chaser, справка, templates, handover, glossary, legal hold. Open: on-prem appliance, negotiation room, Kazakh ASR fine-tune, mobile capture, Documentolog/1C (parked) |
| **P3 Enterprise + global capture** | Jun–Aug 2027 | Zoom/Teams/Meet, Documentolog, 1C, SSO, residency | ⚪ Planned |
| **P4 Verticals + agents** | Sep–Dec 2027 | IC memory, negotiation coach, field/HSE, AR/UZ/TR/ZH | ⚪ Planned |
| **P5 Decision OS** | 2028 | Promise vs reality across SAP/CLM/CRM | ⚪ Planned |

**Next up:** 12 (Postgres, admin console), 14 (Kazakh ASR fine-tune), 15 (phone test, chair mode), then P3 capture connectors. Not yet verified: Docker images, a real Redis, a real local embedder and OCR engine, live email. Waiting on the owner: 10 consented real meetings, Recall.ai key, Google Cloud credentials for Chirp 3, Kazakh TTS provider.

**Honest limits today:** with free OpenRouter models, the copilot often fails when question and meeting languages differ. Extraction sometimes picks up small talk. Kazakh WER near 0.3 means Kazakh minutes need human review, which the approval flow enforces. Screenshots predate P2.

## 🧑‍💻 How we build

- **One prompt = one worktree = one PR.** Each roadmap item has a build prompt in [docs/prompts](docs/prompts/README.md). Agents work in `git worktree add ../Saidkeep-<task> -b agent/<task>`; an integrator merges `agent/*` branches in dependency order.
- **Service layer only.** Route handlers translate HTTP to `backend/meetings/*` calls. No database access from routes.
- **Org-scoped by construction.** Use `from .scoping import request_db as get_db`, register every path parameter in `_PATH_OBJECTS`, and add every new table to `scope._criteria`.
- **Ledger first.** Build the ledger core before any app, and the connector SDK before the second connector.
- **AI changes are gated.** Prompt or model changes must pass `just eval-ci`.
- **Three languages.** Every UI string goes in `en`, `ru` and `kk`.
- **Demo data only.** Development uses `data/demo`, never a real database. Public material uses only the AMI and FLEURS kk/ru recordings.

## 🤝 Contributing

Contributions are welcome, from typo fixes to new providers. Good places to start:

- 🌍 **Translations**: add a UI locale next to `web/src/i18n/locales/{en,ru,kk}`
- 🧪 **Eval cases**: a tricky meeting moment as JSON in `backend/tests/eval_cases/`
- 🔌 **Providers**: a new ASR, diarization or LLM backend behind the existing interfaces
- 🧩 **Connectors**: Bitrix24, Telegram and 1C are on the roadmap
- 🐛 Issues labelled [`good first issue`](https://github.com/AyanbergenSaduakassov07/Saidkeep/labels/good%20first%20issue)

Read [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md) first. Questions and ideas go to [Discussions](https://github.com/AyanbergenSaduakassov07/Saidkeep/discussions).

<a href="https://github.com/AyanbergenSaduakassov07/Saidkeep/graphs/contributors"><img src="https://contrib.rocks/image?repo=AyanbergenSaduakassov07/Saidkeep" alt="Contributors" /></a>

## ⭐ Star history

<a href="https://star-history.com/#AyanbergenSaduakassov07/Saidkeep&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=AyanbergenSaduakassov07/Saidkeep&type=Date&theme=dark" />
    <img alt="Star history chart" src="https://api.star-history.com/svg?repos=AyanbergenSaduakassov07/Saidkeep&type=Date" width="600" />
  </picture>
</a>

## 📜 License & citation

MIT, see [LICENSE](LICENSE). The original backend scaffolding came from [Voicebox](https://github.com/jamiepine/voicebox) (MIT). Third-party notices: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

If you use Saidkeep in research, please cite it using [CITATION.cff](CITATION.cff) (GitHub shows a "Cite this repository" button).

<div align="center"><sub>If Saidkeep keeps a promise from getting lost, a ⭐ helps others find it.</sub></div>
