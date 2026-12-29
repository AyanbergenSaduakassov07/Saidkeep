# Saidkeep Codex lead handoff

## Task 1 · Install-wide local-only model policy

- Done. `SAIDKEEP_MODEL_POLICY=local_only` overrides organization model policies and blocks cloud inference before requests. Loopback endpoints stay available.
- Verified. Independent review approved. Backend pytest 831 passed, Ruff and web typecheck passed. Web lint completed with three warnings in unchanged code.
- Skipped. Live provider calls. Offline speech requires local or cached model weights.

## Task 4 · Optional local ASR image

- Done. `INSTALL_LOCAL_ASR=1` installs the local requirements. The on-prem Compose profile and air-gap bundle select it. Runtime instructions cover transferring Whisper weights.
- Verified. Independent review completed. Both Dockerfile install branches passed with a stub pip. Compose configuration, bundle shell syntax and build arguments passed. After merging the execution report, backend pytest 838 passed and Ruff passed.
- Skipped. Docker image build and offline transcription smoke test because the local Docker daemon was stopped. The README is owned by the backup work in flight, so its older ASR note needs updating there.

## Pending

Task 2 (Postgres) waits for the chaser merge to main, per TASK.md. Task 3 (job queue) follows task 2.
