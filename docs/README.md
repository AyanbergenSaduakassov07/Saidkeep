# Saidkeep Documentation

Core guides and reference documents:

- [Setup](setup.md) — local dev, demo data, Docker Compose, health check, and key server environment variables.
- [Providers](providers.md) — LLM/embedding providers, transcription, speaker diarization, local-only mode, and outbound host allowlist.
- [MCP Server](mcp.md) — Streamable HTTP `/mcp` setup, authentication, org resolution, and full tool reference.
- [Privacy Model](privacy-model.md) — cloud vs local data flow, transcript redaction, SQLite/FTS5 provenance, org scoping, audit log, retention, and legal hold.

Additional docs in this repository:

- [Roadmap](ROADMAP.md) — shipped milestones and open work.
- [v0.1 LLM Security & Data Privacy Review](security/v0.1-llm-and-privacy-review.md) — OWASP LLM Top 10 (2025) and privacy findings.
- [Running Live Captions & On-Prem Docker](live-interpretation/RUNNING.md) — live ASR, translation, Ollama on-prem profile, and air-gapped bundle instructions.
- [ЭЦП Signing (NCALayer)](ecp-signing.md) — CAdES signing setup, server checks, and test certificates.
- [Documentolog & 1C Connectors](integrations-documentolog-1c.md) — API verification findings and open gaps before building.
