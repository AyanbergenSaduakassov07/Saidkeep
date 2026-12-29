# Roadmap

Target: **v1.0 is a version a small team (a student club, a 5–20 person startup) can self-host and trust with real meetings.** Every milestone ends with something you can demo.

## Shipped so far (v0.2 to v0.4, 2026)

Self-hosted base, API-key auth, consent on upload, MCP tools, Docker, Playwright CI; measured extraction quality on real recordings; redesigned copilot and meeting record; speaker diarization by default; user accounts, org scoping on every route, per-user API tokens and an audit log. Details are in [CHANGELOG.md](../CHANGELOG.md) and git history.

## Still open from v0.3 to v1.0

Quality
- [ ] Record 5-10 real meetings (with consent), annotate by hand, freeze them in `backend/eval`, report precision and recall per item type; gate PRs with `just eval-ci`
- [ ] AMI precision: chatter rule and frozen eval cases are in; not re-measured on a live model (was 38 items for about 8 real ones)
- [ ] A stronger default model for copilot and extraction (free model loops on Kazakh questions and repeats items)
- [ ] Local embeddings (`bge-m3`): provider, model tracking and re-index are in; not yet run against a real Ollama
- [ ] Kazakh transcription: about 1 word in 6 wrong on `large-v3-turbo`; try a Kazakh fine-tune and punctuation restoration (prompt 14)
- [ ] Russian interviews: past-activity rule and eval case are in; not measured on a live model

Product
- [ ] Local-only mode: `SAIDKEEP_MODEL_POLICY=local_only` and the offline ASR Dockerfile are in; image never built
- [ ] Copilot: follow-ups keep context and the conversation is kept per meeting; open: generated follow-up suggestions
- [x] Cross-meeting memory in the UI ("you promised this three weeks ago")
- [x] Dashboard: upload call-to-action on an empty org; top risks in the reader's language; "not checked yet" instead of a bare dash
- [x] Audio player: play while the waveform loads

v1.0 ship list
- [ ] Hosted demo with consented sample meetings
- [x] Backup and restore for the data directory; upgrade path tested from v0.2 data
- [ ] Docs site: setup, providers, MCP, privacy model

## 2027 roadmap: decision & commitment OS

Strategy, the full feature catalogue (IDs below) and the architecture are in [strategy/PRODUCT-STRATEGY-2027.md](strategy/PRODUCT-STRATEGY-2027.md). It is based on [research/enterprise-research-2026-12.md](research/enterprise-research-2026-12.md). Build prompts: [prompts/](prompts/README.md) (one prompt = one worktree = one PR).

Positioning: the system of record for decisions and commitments. Capture (meetings, negotiations, live interpretation, voice) feeds the ledger. The deployment wedge is Kazakhstan's secretariat loop; outside Kazakhstan the entry points are sovereign deployment and the negotiation room.

### P1 Ledger core (Jan–Feb 2027): absorbs v0.3 remainder and v0.4
Exit: 10 annotated real meetings; precision ≥ 0.8 on поручения with an owner and deadline.
- [x] 01 Speaker diarization on by default (C1)
- [x] 02 Typed ledger: поручения, commitments, decisions with dissent and supersession, concessions (M1 M2 M3 M9)
- [x] 03 Users, org scoping on every route, audit log (P1 P2 M6)
- [x] 04 AI label + approval flow + minutes editor + KK version (P6 U5 G5)
- [x] 05 Telegram bot + MCP v2 ledger tools (X2 X14)
- [ ] 06 (captions and read-aloud done; open: server Kazakh TTS) Server Kazakh TTS, Whisper silence filter, GPU, bilingual captions (C2 C3 C4 U3)
- [x] 07 "My work" home + global search (U1 U4)

### P2 Secretariat loop, KZ wedge (Mar–May 2027)
Exit: paid pilot with one Samruk subsidiary or bank; ≥ 70% of поручения have an owner and deadline within 24 h.
- [x] 08 Connector SDK + Bitrix24 + webhooks/public API (X13 X1 X15)
- [x] 09 ЭЦП signing via NCALayer (X3)
- [x] 10 Протокол → поручения → chaser → справка об исполнении, agenda/report agents (A1 G2 G3 G4 I5 I7 G8)
- [ ] 11 Negotiation room, entity graph, counterparty dossier, brief, follow-up (A4 M4 M5 I3 G1)
- [ ] 12 On-prem appliance, Postgres, model router, default redaction, admin console (P3 P4 P7 P8 P11)
- [x] 13 Evidence hashes, retention, legal hold, handover pack, glossary (M7 M8 M10 M11)
- [ ] 14 (offline KK/RU eval harness done; open: fine-tune) Kazakh ASR fine-tune + code-switching eval (C5 C6)
- [ ] 15 (offline PWA upload, scanned-PDF OCR done; open: phone test) Mobile PWA capture, document ingest, consent engine, chair mode (C10 C12 C16 U2)

### P3 Enterprise readiness + global capture (Jun–Aug 2027)
Exit: 2 KZ pilots + 1 global design partner; security questionnaire passes.
- [ ] 16 (Teams/Meet/Zoom VTT and SRT import done) Zoom RTMS, Teams/Meet transcripts, email/Telegram ingest, Slack/Teams bot (C7 C8 C9 C13 X10)
- [ ] 17 (parked, see integrations-documentolog-1c.md) Documentolog (→ ЕСЭДО) and 1C connectors (X4 X5)
- [ ] 18 (metrics and JSON logs done) SSO/SCIM, KZ/EU/UAE tenants, residency, observability, billing, compliance packs (X16 P5 P9 P10 P13 M12)
- [ ] 19 Board, bank-committee and GR modules, compliance agent (A2 A3 A8 G7 I13)
- [ ] 20 Construction claims, contradiction detector, risk score, precedents (A5 I2 I4 I6)

### P4 Verticals + agents (Sep–Dec 2027)
Exit: first paid vertical module beyond the secretariat; first non-KZ revenue.
- [ ] 21 Investment-committee memory, procurement and sales apps (A6 A9 A10)
- [ ] 22 Live negotiation coach, voice Q&A (I10 U7)
- [ ] 23 Field mode + HSE shift handover (C14 A7)
- [ ] 24 Arabic, Uzbek, Turkish, Chinese language packs (C15)

### P5 Decision OS (2028)
- [ ] 25 Promise vs reality across SAP/CLM/CRM, strategy alignment, M&A log (I11 I12 X9 X11 A11)
- [ ] Akimat/ministry edition, HR and IR modules, partner/white-label edition (A12 A13 A14 P12)

## Not planned

- Visible bots that join Zoom or Meet calls as a participant. Zoom RTMS streams (C7) and post-meeting transcript imports (C8, C9) are planned, behind the consent engine (C16).
- A desktop app. It is a web app; run it locally or on a server; mobile capture is a PWA.
