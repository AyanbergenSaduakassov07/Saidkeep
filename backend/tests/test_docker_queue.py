"""Deployment checks for the opt-in arq/Redis job queue in Dockerfile and docker-compose.yml."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = ROOT / "Dockerfile"
COMPOSE_FILE = ROOT / "docker-compose.yml"


def _compose_section(text: str, section: str) -> str:
    """Extract a top-level YAML section (e.g. 'services' or 'volumes')."""
    match = re.search(rf"^{re.escape(section)}:\s*\n(.*?)(?=^\S|\Z)", text, flags=re.MULTILINE | re.DOTALL)
    assert match, f"missing top-level '{section}:' section in docker-compose.yml"
    return match.group(1)


def _service_block(services_text: str, service: str) -> str:
    """Extract one service block indented by 2 spaces under 'services:'."""
    match = re.search(
        rf"^  {re.escape(service)}:\s*\n(.*?)(?=^  [A-Za-z0-9_-]+:|\Z)",
        services_text,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert match, f"missing service '{service}' in docker-compose.yml"
    return match.group(1)


def test_dockerfile_supports_optional_queue_build_arg():
    content = DOCKERFILE.read_text(encoding="utf-8")

    assert re.search(r"^ARG INSTALL_QUEUE=0$", content, flags=re.MULTILINE)
    assert 'case "$INSTALL_QUEUE" in 0|1)' in content
    assert re.search(r"^COPY .*backend/requirements-queue\.txt.*/tmp/", content, flags=re.MULTILINE)
    assert re.search(
        r'if \[ "\$INSTALL_QUEUE" = "1" \]; then\s+\\\s+pip install --no-cache-dir -r /tmp/requirements-queue\.txt;',
        content,
    )
    assert re.search(r"rm -f .*?/tmp/requirements-queue\.txt", content)


def test_compose_defines_opt_in_queue_profile():
    text = COMPOSE_FILE.read_text(encoding="utf-8")
    services = _compose_section(text, "services")
    volumes = _compose_section(text, "volumes")

    saidkeep = _service_block(services, "saidkeep")
    assert re.search(r"INSTALL_QUEUE:\s*\$\{INSTALL_QUEUE:-0\}", saidkeep)
    assert re.search(r"SAIDKEEP_REDIS_URL:\s*\$\{SAIDKEEP_REDIS_URL:-\}", saidkeep)

    redis = _service_block(services, "redis")
    assert re.search(r'profiles:\s*\[\s*["\']queue["\']\s*\]', redis)
    assert re.search(r"container_name:\s*saidkeep-redis\b", redis)
    assert re.search(r"^\s+ports:", redis, flags=re.MULTILINE) is None
    assert re.search(r"redis-data:/data", redis)
    assert re.search(r'test:\s*\[\s*["\']CMD["\']\s*,\s*["\']redis-cli["\']\s*,\s*["\']ping["\']\s*\]', redis)

    worker = _service_block(services, "saidkeep-worker")
    assert re.search(r'profiles:\s*\[\s*["\']queue["\']\s*\]', worker)
    assert re.search(r'INSTALL_QUEUE:\s*["\']?1["\']?', worker)
    assert re.search(r"depends_on:\s*\n\s+redis:\s*\n\s+condition:\s*service_healthy", worker)
    assert "SAIDKEEP_REDIS_URL:" in worker
    assert "meetingos-data:/app/data" in worker
    assert re.search(
        r'command:\s*\[\s*"python"\s*,\s*"-m"\s*,\s*"backend\.meetings\.jobs"\s*,\s*"--data-dir"\s*,\s*"/app/data"\s*\]',
        worker,
    )
    assert re.search(r"healthcheck:\s*\n\s+disable:\s*true", worker)

    assert re.search(r"^  redis-data:\s*$", volumes, flags=re.MULTILINE)
