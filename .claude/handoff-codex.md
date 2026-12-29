# Saidkeep Codex lead handoff

## Task 1 · Install-wide local-only model policy

- Done. `SAIDKEEP_MODEL_POLICY=local_only` overrides organization model policies and blocks cloud inference before requests. Loopback endpoints stay available.
- Verified. Independent review approved. Backend pytest 831 passed, Ruff and web typecheck passed. Web lint completed with three warnings in unchanged code.
- Skipped. Live provider calls. Offline speech requires local or cached model weights.
