# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow [SemVer](https://semver.org/).

## [Unreleased]

### Changed
- Renamed MeetingOS to **Saidkeep**: new logo, Evergreen & Porcelain design system, `SAIDKEEP_*` env vars, `saidkeep.db`, MCP server `saidkeep`, repository `Saidkeep`. Old `MEETINGOS_*` vars, `meetingos.db`, browser settings and session cookies keep working.

### Added
- Teams, Meet and Zoom transcript import (VTT/SRT); local OCR for scanned PDFs.
- Email and Bitrix24 reminder channels; semi-annual PDF report; signed-minutes PDF with signature details; Bitrix24 webhook settings.
- Meeting job queue with a per-meeting lease, optional arq/Redis compose profile.
- Backup and restore; offline upload in the PWA; on-prem compose profile.
- Saved copilot conversations per meeting; cross-meeting commitment memory; negotiation mode.
- `local_only` installation policy; embedding model tracking and re-index command.
- Admin metrics and JSON logs; offline KK/RU ASR eval harness.

### Fixed
- Keyword search ranked stronger matches lower; a restart during analysis re-transcribed the audio.

- Consent engine and off-the-record gaps; per-task model policy (`local_only`); counterparty entities, dossier and brief; glossary in live ASR and Kazakh punctuation; CER in the ASR eval.
- Handover pack and one-action reassign for a leaving person; org glossary with aliases used by ASR, extraction and search.
- ЭЦП signing of approved minutes through NCALayer with server-side CMS verification.
- Secretariat loop: templates, vague-commitment gate, chaser with escalation, agenda, справка об исполнении, weekly digest, pilot metrics, `agent_runs`.
- Telegram bot, MCP v2 ledger tools, My work home and global search, Bitrix24 connector SDK.
- Typed ledger: nine record kinds (decision, поручение, action item, commitment, risk, concession, condition, assumption, open question) with status history, supersession, dissent and counterparties.
- Teams mode (`SAIDKEEP_TEAMS=1`): magic-link accounts, roles, per-user API tokens, org scoping on every route, audit log page.
- Minutes approval workflow (draft → in review → approved → signed) with SHA-256-frozen approved text and an AI-drafted label until approval.
- Legal hold per meeting; retention purge skips held meetings.
- Hash-chained ledger history and `GET /api/ledger/{kind}/{id}/verify` evidence certificate.
- Speaker diarization on by default (local pyannote); commitment owner must be the quoted speaker.
- Whisper silence-hallucination filter; read-aloud for live captions.
- Kazakh/Russian ASR eval on FLEURS (`just eval-asr`).
- 2027 product strategy, roadmap P1–P5 and 25 build prompts in `docs/`.

### Earlier
- Live multilingual captions: guest links, QR code, presenter view, translated history for late joiners, 18 languages.
- Redesigned app shell: labelled sidebar, ⌘K palette, New menu, IBM Plex light theme.
- Home briefing (needs attention, extraction quality, register counters), decisions and risks registers, follow-ups register, person records, prep brief screen.
- Meeting record as one scroll with a transcript / ask side pane and waveform player.
- Kazakh interface locale alongside English and Russian.
- `openai_compatible` provider for OpenRouter, vLLM, Ollama and LM Studio.
- `npm run dev | demo | demo:reset`; the demo opens with three recorded meetings.
- Loading skeletons, offline banner, shared error notice with retry.

### Fixed
- Accessibility (axe AA): underlined inline links, 24 px link targets, select focus rings.
- Every dashboard counter is a working drill-down.
- Demo audio resolves when the data directory is nested under `data/`.

## [0.2.0] - 2026-11-10

### Added
- API key auth, recording consent, egress allowlist with a logged Privacy page, redaction, retention purge.
- MCP server with read-only `list_meetings`, `list_commitments` and `ask`.
- Docker image and compose file.
- Playwright suites in CI against a seeded dataset.
- Evidence-first extraction with a quote verifier, commitments tracker, org copilot with citations, decision timeline, board mode, documents library.

[Unreleased]: https://github.com/AyanbergenSaduakassov07/Saidkeep/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/AyanbergenSaduakassov07/Saidkeep/releases/tag/v0.2.0
