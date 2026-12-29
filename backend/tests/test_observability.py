"""Tests for observability: metrics registry, structured JSON logging, middleware, and admin endpoints."""

from __future__ import annotations

import json
import logging
import threading
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import app as app_module, observability
from backend.app import create_app
from backend.auth import API_KEY_ENV
from backend.database import Approval, Meeting, Organization, User
from backend.meetings.accounts import issue_credential

KEY = "test-key-0123456789abcdef"


@pytest.fixture(autouse=True)
def _reset_metrics():
    observability.metrics.reset()
    yield
    observability.metrics.reset()


@pytest.fixture
def team_with_data(db, monkeypatch):
    monkeypatch.setenv("SAIDKEEP_TEAMS", "1")
    org_a = Organization(name="Alpha Secret Corp", slug="alpha-obs")
    org_b = Organization(name="Beta Other Corp", slug="beta-obs")
    db.add_all([org_a, org_b])
    db.flush()

    headers: dict[str, dict[str, str]] = {}
    for role in ("admin", "employee", "auditor"):
        user = User(
            org_id=org_a.id,
            email=f"{role}.pii@alpha.example.org",
            full_name=f"Private {role.title()}",
            role=role,
        )
        db.add(user)
        db.flush()
        headers[role] = {"Authorization": f"Bearer {issue_credential(db, org_a.id, user.id, 'api')[1]}"}

    meeting_a1 = Meeting(org_id=org_a.id, title="Confidential Alpha Title 1")
    meeting_a2 = Meeting(org_id=org_a.id, title="Confidential Alpha Title 2")
    meeting_b1 = Meeting(org_id=org_b.id, title="Confidential Beta Title 1")
    db.add_all([meeting_a1, meeting_a2, meeting_b1])
    db.flush()

    approval_a1 = Approval(
        org_id=org_a.id,
        artifact_type="minutes",
        artifact_id=meeting_a1.id,
        version=1,
        ai_draft="draft",
        text="text",
    )
    approval_b1 = Approval(
        org_id=org_b.id,
        artifact_type="minutes",
        artifact_id=meeting_b1.id,
        version=1,
        ai_draft="draft",
        text="text",
    )
    db.add_all([approval_a1, approval_b1])
    db.commit()

    with TestClient(create_app()) as client:
        yield client, headers, org_a, meeting_a1


def test_metrics_registry_groups_by_method_route_and_status_class():
    reg = observability.MetricsRegistry()
    reg.record("GET", "/api/meetings/{meeting_id}", 200, 12.5)
    reg.record("GET", "/api/meetings/{meeting_id}", 201, 27.5)
    reg.record("GET", "/api/meetings/{meeting_id}", 404, 5.0)
    reg.record("POST", "/api/meetings", 500, 40.0)

    snap = reg.snapshot()
    assert snap["total"] == 4
    assert snap["errors_4xx"] == 1
    assert snap["errors_5xx"] == 1
    assert snap["avg_duration_ms"] == pytest.approx((12.5 + 27.5 + 5.0 + 40.0) / 4, rel=1e-3)
    assert snap["max_duration_ms"] == pytest.approx(40.0, rel=1e-3)

    by_key = {(r["method"], r["route"], r["status_class"]): r for r in snap["routes"]}
    assert by_key[("GET", "/api/meetings/{meeting_id}", "2xx")]["count"] == 2
    assert by_key[("GET", "/api/meetings/{meeting_id}", "4xx")]["count"] == 1
    assert by_key[("POST", "/api/meetings", "5xx")]["count"] == 1


def test_json_log_formatter_includes_exception_type_and_frames_without_message():
    import sys

    formatter = observability.JsonLogFormatter()
    secret = "alice@example.org secret-password-123"
    try:
        raise ValueError(f"failed for {secret}")
    except ValueError:
        exc_info = sys.exc_info()

    record = logging.LogRecord(
        name="backend.observability",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="unhandled_error",
        args=(),
        exc_info=exc_info,
    )
    rendered = formatter.format(record)
    parsed = json.loads(rendered)
    assert parsed["exception"]["type"] == "ValueError"
    frames = parsed["exception"]["frames"]
    assert isinstance(frames, list) and len(frames) >= 1
    assert frames[-1]["function"] == "test_json_log_formatter_includes_exception_type_and_frames_without_message"
    assert frames[-1]["file"].endswith("test_observability.py")
    assert isinstance(frames[-1]["line"], int)
    assert secret not in rendered


def test_json_log_formatter_emits_only_safe_structured_fields():
    formatter = observability.JsonLogFormatter()
    record = logging.LogRecord(
        name="backend.observability",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="http_request",
        args=(),
        exc_info=None,
    )
    record.event = "http_request"
    record.request_id = "req_123"
    record.method = "GET"
    record.route = "/api/meetings/{meeting_id}"
    record.status_code = 200
    record.duration_ms = 12.34
    # Sensitive extras that must never appear in formatted JSON
    record.authorization = "Bearer secret-token"
    record.query_string = "email=alice@example.org"
    record.body = '{"secret": true}'
    record.email = "alice@example.org"
    record.full_name = "Alice Secret"

    line = formatter.format(record)
    assert "\n" not in line
    payload = json.loads(line)
    assert payload["level"] == "INFO"
    assert payload["logger"] == "backend.observability"
    assert payload["message"] == "http_request"
    assert payload["ts"]
    assert payload["event"] == "http_request"
    assert payload["request_id"] == "req_123"
    assert payload["method"] == "GET"
    assert payload["route"] == "/api/meetings/{meeting_id}"
    assert payload["status_code"] == 200
    assert payload["duration_ms"] == 12.34
    for forbidden in ("authorization", "query_string", "body", "email", "full_name"):
        assert forbidden not in payload
    assert "secret-token" not in line
    assert "alice@example.org" not in line


def test_build_log_formatter_respects_env(monkeypatch):
    monkeypatch.setenv("SAIDKEEP_LOG_FORMAT", "json")
    assert isinstance(app_module._build_log_formatter(), observability.JsonLogFormatter)

    monkeypatch.setenv("SAIDKEEP_LOG_FORMAT", "JSON")
    assert isinstance(app_module._build_log_formatter(), observability.JsonLogFormatter)

    monkeypatch.delenv("SAIDKEEP_LOG_FORMAT", raising=False)
    assert isinstance(app_module._build_log_formatter(), app_module.ColoredFormatter)


def test_middleware_sets_safe_request_id_and_uses_route_template(data_dir, caplog):
    caplog.set_level(logging.INFO, logger="backend.observability")
    with TestClient(create_app()) as client:
        # Generated request id when none provided
        res = client.get("/health")
        assert res.status_code == 200
        req_id = res.headers.get("X-Request-Id")
        assert req_id and req_id.replace("-", "").replace("_", "").isalnum()
        assert len(req_id) <= 64

        # Propagates valid alphanumeric request id
        res2 = client.get("/health", headers={"X-Request-Id": "client_req-42"})
        assert res2.headers.get("X-Request-Id") == "client_req-42"

        # Replaces unsafe or overly long request id
        res3 = client.get("/health", headers={"X-Request-Id": "bad header\r\ninjected!"})
        safe_id = res3.headers.get("X-Request-Id")
        assert safe_id and safe_id != "bad header\r\ninjected!"
        assert safe_id.isalnum() and len(safe_id) <= 64

        # Unmatched route must not record raw path or query string
        res4 = client.get("/api/does-not-exist/secret-id-999?email=bob@example.org")
        assert res4.status_code in (404, 401)

    snap = observability.metrics.snapshot()
    routes = {r["route"] for r in snap["routes"]}
    assert "/health" in routes
    assert "unmatched" in routes
    assert not any("secret-id-999" in r or "bob@example.org" in r for r in routes)

    http_logs = [r for r in caplog.records if getattr(r, "event", None) == "http_request"]
    assert http_logs
    for rec in http_logs:
        assert "secret-id-999" not in str(getattr(rec, "route", ""))
        assert "bob@example.org" not in str(getattr(rec, "route", ""))


def test_metrics_system_admin_only_and_no_pii(team_with_data):
    client, headers, org_a, meeting_a1 = team_with_data

    # Unauthenticated -> 401
    assert client.get("/api/metrics/system").status_code == 401

    # Non-admin roles -> 403
    assert client.get("/api/metrics/system", headers=headers["employee"]).status_code == 403
    assert client.get("/api/metrics/system", headers=headers["auditor"]).status_code == 403

    # Admin -> 200
    res = client.get("/api/metrics/system", headers=headers["admin"])
    assert res.status_code == 200
    body = res.json()

    assert body["status"] == "ok"
    assert body["version"]
    assert body["uptime_seconds"] >= 0
    assert body["db"]["status"] == "connected"
    assert body["db"]["latency_ms"] >= 0
    assert body["requests"]["total"] >= 3
    assert "errors_4xx" in body["requests"]
    assert "errors_5xx" in body["requests"]
    assert "avg_duration_ms" in body["requests"]
    assert "max_duration_ms" in body["requests"]
    assert isinstance(body["requests"]["routes"], list)
    # Scoped strictly to org_a (2 meetings, 1 approval; org_b excluded)
    assert body["counts"] == {"meetings": 2, "approvals": 1}

    serialized = json.dumps(body)
    for forbidden in (
        "Confidential Alpha Title",
        "Confidential Beta Title",
        "pii@alpha.example.org",
        "Private Admin",
        "Alpha Secret Corp",
        org_a.id,
        meeting_a1.id,
    ):
        assert forbidden not in serialized


def test_health_details_admin_only_and_public_health_unchanged(team_with_data):
    client, headers, _org_a, _meeting_a1 = team_with_data

    # Public /health stays reachable without auth
    pub = client.get("/health")
    assert pub.status_code == 200
    assert pub.json()["status"] == "ok"

    # /api/health/details requires admin
    assert client.get("/api/health/details").status_code == 401
    assert client.get("/api/health/details", headers=headers["employee"]).status_code == 403
    assert client.get("/api/health/details", headers=headers["auditor"]).status_code == 403

    res = client.get("/api/health/details", headers=headers["admin"])
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["version"]
    assert body["uptime_seconds"] >= 0
    assert body["db"]["status"] == "connected"
    assert body["db"]["latency_ms"] >= 0
    assert "ai" in body
    assert "transcription" in body
    assert "total" in body["requests"]
    assert "errors_4xx" in body["requests"]
    assert "errors_5xx" in body["requests"]


def test_shared_key_and_single_user_can_access_observability(monkeypatch, data_dir):
    monkeypatch.setenv(API_KEY_ENV, KEY)
    with TestClient(create_app()) as client:
        assert client.get("/api/metrics/system").status_code == 401
        res = client.get("/api/metrics/system", headers={"Authorization": f"Bearer {KEY}"})
        assert res.status_code == 200
        assert client.get("/api/health/details", headers={"Authorization": f"Bearer {KEY}"}).status_code == 200

    monkeypatch.delenv(API_KEY_ENV, raising=False)
    with TestClient(create_app()) as client:
        assert client.get("/api/metrics/system").status_code == 200
        assert client.get("/api/health/details").status_code == 200


def test_method_allowlist_and_max_routes_overflow_bucket():
    reg = observability.MetricsRegistry(max_routes=2)
    reg.record("PROPFIND", "/a", 200, 1.0)
    reg.record("get", "/b", 200, 2.0)
    # Third distinct key overflows into ("OTHER", "overflow", status_class)
    reg.record("POST", "/c", 500, 3.0)
    reg.record("DELETE", "/d", 500, 7.0)

    snap = reg.snapshot()
    assert snap["total"] == 4
    assert snap["errors_5xx"] == 2
    by_key = {(r["method"], r["route"], r["status_class"]): r for r in snap["routes"]}
    assert ("OTHER", "/a", "2xx") in by_key
    assert ("GET", "/b", "2xx") in by_key
    assert by_key[("OTHER", "overflow", "5xx")]["count"] == 2
    assert by_key[("OTHER", "overflow", "5xx")]["max_duration_ms"] == pytest.approx(7.0, rel=1e-3)

    summary = reg.summary()
    assert "routes" not in summary
    assert summary["total"] == 4
    assert summary["errors_5xx"] == 2


def test_metrics_registry_thread_safety():
    reg = observability.MetricsRegistry()
    errors: list[Exception] = []

    def worker() -> None:
        try:
            for _ in range(100):
                reg.record("GET", "/health", 200, 1.5)
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert reg.summary()["total"] == 800


def test_cors_and_request_id_on_401_from_api_key_middleware(monkeypatch, data_dir):
    monkeypatch.setenv(API_KEY_ENV, KEY)
    with TestClient(create_app()) as client:
        res = client.get(
            "/api/metrics/system",
            headers={"Origin": "http://localhost:5173"},
        )
    assert res.status_code == 401
    assert res.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert res.headers.get("X-Request-Id")
    assert observability.metrics.summary()["errors_4xx"] == 1


def test_unhandled_exception_records_5xx_and_propagates(caplog):
    mini = FastAPI()
    mini.add_middleware(observability.RequestObservabilityMiddleware)

    @mini.get("/boom/{item_id}")
    async def boom(item_id: str):
        raise RuntimeError(f"explode {item_id}")

    caplog.set_level(logging.INFO, logger="backend.observability")
    with TestClient(mini, raise_server_exceptions=False) as client:
        res = client.get("/boom/secret-123")
    assert res.status_code == 500
    snap = observability.metrics.snapshot()
    assert snap["errors_5xx"] == 1
    assert snap["routes"][0]["route"] == "/boom/{item_id}"
    assert "secret-123" not in json.dumps(snap)

    # Also verify exception is NOT swallowed when raise_server_exceptions=True
    with TestClient(mini, raise_server_exceptions=True) as client, pytest.raises(RuntimeError):
        client.get("/boom/secret-456")
    assert observability.metrics.summary()["errors_5xx"] == 2


def test_parameterized_route_template_and_json_formatter_end_to_end(team_with_data, caplog):
    client, headers, _org_a, meeting_a1 = team_with_data
    observability.metrics.reset()
    caplog.set_level(logging.INFO, logger="backend.observability")

    res = client.get(f"/api/meetings/{meeting_a1.id}", headers=headers["admin"])
    assert res.status_code in (200, 404)

    snap = observability.metrics.snapshot()
    routes = {r["route"] for r in snap["routes"]}
    assert "/api/meetings/{meeting_id}" in routes
    assert meeting_a1.id not in json.dumps(snap)

    formatter = observability.JsonLogFormatter()
    http_logs = [r for r in caplog.records if getattr(r, "event", None) == "http_request"]
    assert http_logs
    parsed = json.loads(formatter.format(http_logs[-1]))
    assert parsed["event"] == "http_request"
    assert parsed["route"] == "/api/meetings/{meeting_id}"
    assert parsed["request_id"]
    assert meeting_a1.id not in json.dumps(parsed)


def test_json_log_formatter_handles_non_json_values():
    class _Weird:
        def __str__(self) -> str:
            return "weird-value"

    formatter = observability.JsonLogFormatter()
    record = logging.LogRecord(
        name="backend.observability",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="test",
        args=(),
        exc_info=None,
    )
    record.event = _Weird()
    parsed = json.loads(formatter.format(record))
    assert parsed["event"] == "weird-value"


def test_degraded_db_path_rolls_back_and_does_not_500(monkeypatch, data_dir):
    failing_db = MagicMock()
    failing_db.execute.side_effect = RuntimeError("db down")

    health_info = observability.db_health(failing_db)
    assert health_info["status"] == "error"
    assert failing_db.rollback.called

    snap = observability.snapshot(failing_db, "org-1")
    assert snap["status"] == "degraded"
    assert snap["counts"] is None

    # Endpoint level: returns HTTP 200 with status="degraded"
    from backend.routes import observability as obs_routes

    monkeypatch.delenv(API_KEY_ENV, raising=False)
    monkeypatch.setattr(observability, "db_health", lambda _db: {"status": "error", "latency_ms": 0.5})
    monkeypatch.setattr(obs_routes, "db_health", lambda _db: {"status": "error", "latency_ms": 0.5})
    with TestClient(create_app()) as client:
        r_sys = client.get("/api/metrics/system")
        assert r_sys.status_code == 200
        assert r_sys.json()["status"] == "degraded"
        assert r_sys.json()["counts"] is None

        r_det = client.get("/api/health/details")
        assert r_det.status_code == 200
        assert r_det.json()["status"] == "degraded"


def test_health_details_excludes_pii(team_with_data):
    client, headers, org_a, meeting_a1 = team_with_data
    res = client.get("/api/health/details", headers=headers["admin"])
    assert res.status_code == 200
    serialized = json.dumps(res.json())
    for forbidden in (
        "Confidential Alpha Title",
        "pii@alpha.example.org",
        "Private Admin",
        "Alpha Secret Corp",
        org_a.id,
        meeting_a1.id,
    ):
        assert forbidden not in serialized
