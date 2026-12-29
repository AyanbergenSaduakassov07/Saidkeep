"""Dashboard endpoint tests, including top risks in the reader's language."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.database import Meeting, Organization, Risk


class _FakeTranslator:
    def __init__(self, mapping: dict[tuple[str, str], str] | None = None, *, fail: bool = False) -> None:
        self.mapping = mapping or {}
        self.fail = fail
        self.calls: list[tuple[str, str | None, list[str]]] = []

    async def translate(
        self,
        text: str,
        *,
        source: str | None,
        targets: list[str],
        context: list[str],
    ) -> dict[str, str]:
        self.calls.append((text, source, list(targets)))
        if self.fail:
            raise RuntimeError("translator offline")
        return {target: self.mapping[(text, target)] for target in targets if (text, target) in self.mapping}


@pytest.fixture
def dashboard_env(data_dir, db):
    org = Organization(name="Acme", slug="acme")
    db.add(org)
    db.commit()
    ru_meeting = Meeting(org_id=org.id, title="Совет", language="ru")
    en_meeting = Meeting(org_id=org.id, title="Board", language="en")
    db.add_all([ru_meeting, en_meeting])
    db.commit()
    db.add_all(
        [
            Risk(
                org_id=org.id,
                meeting_id=ru_meeting.id,
                title="Срыв срока поставки",
                severity="critical",
                status="open",
            ),
            Risk(
                org_id=org.id,
                meeting_id=en_meeting.id,
                title="Budget overrun",
                severity="high",
                status="open",
            ),
        ]
    )
    db.commit()
    with TestClient(create_app()) as client:
        yield client, org


@pytest.fixture(autouse=True)
def _clear_translation_cache():
    from backend.routes import dashboard

    if hasattr(dashboard, "clear_risk_translation_cache"):
        dashboard.clear_risk_translation_cache()
    yield
    if hasattr(dashboard, "clear_risk_translation_cache"):
        dashboard.clear_risk_translation_cache()


def test_top_risks_without_lang_does_not_translate(dashboard_env, monkeypatch):
    from backend.routes import dashboard

    client, org = dashboard_env
    fake = _FakeTranslator({("Срыв срока поставки", "en"): "Delivery deadline slip"})
    monkeypatch.setattr(dashboard, "get_translator", lambda: fake, raising=False)

    response = client.get("/api/dashboard", params={"org_id": org.id})
    assert response.status_code == 200
    assert fake.calls == []
    risks = {r["title"]: r for r in response.json()["top_risks"]}
    assert risks["Срыв срока поставки"]["title_translation"] is None
    assert risks["Срыв срока поставки"]["source_language"] == "ru"


def test_top_risks_translated_to_reader_language(dashboard_env, monkeypatch):
    from backend.routes import dashboard

    client, org = dashboard_env
    fake = _FakeTranslator({("Срыв срока поставки", "en"): "Delivery deadline slip"})
    monkeypatch.setattr(dashboard, "get_translator", lambda: fake, raising=False)

    response = client.get("/api/dashboard", params={"org_id": org.id, "lang": "en-US"})
    assert response.status_code == 200
    risks = {r["title"]: r for r in response.json()["top_risks"]}

    ru_risk = risks["Срыв срока поставки"]
    assert ru_risk["title"] == "Срыв срока поставки"
    assert ru_risk["title_translation"] == "Delivery deadline slip"
    assert ru_risk["title_translation_language"] == "en"
    assert ru_risk["source_language"] == "ru"

    en_risk = risks["Budget overrun"]
    assert en_risk["title_translation"] is None
    assert en_risk["source_language"] == "en"

    assert len(fake.calls) == 1
    assert fake.calls[0] == ("Срыв срока поставки", "ru", ["en"])


def test_top_risks_same_language_skipped(dashboard_env, monkeypatch):
    from backend.routes import dashboard

    client, org = dashboard_env
    fake = _FakeTranslator({("Budget overrun", "ru"): "Превышение бюджета"})
    monkeypatch.setattr(dashboard, "get_translator", lambda: fake, raising=False)

    response = client.get("/api/dashboard", params={"org_id": org.id, "lang": "ru-KZ"})
    assert response.status_code == 200
    risks = {r["title"]: r for r in response.json()["top_risks"]}
    assert risks["Срыв срока поставки"]["title_translation"] is None
    assert risks["Budget overrun"]["title_translation"] == "Превышение бюджета"
    assert risks["Budget overrun"]["title_translation_language"] == "ru"
    assert len(fake.calls) == 1


def test_top_risks_translation_failure_falls_back_gracefully(dashboard_env, monkeypatch):
    from backend.routes import dashboard

    client, org = dashboard_env
    fake = _FakeTranslator(fail=True)
    monkeypatch.setattr(dashboard, "get_translator", lambda: fake, raising=False)

    response = client.get("/api/dashboard", params={"org_id": org.id, "lang": "en"})
    assert response.status_code == 200
    risks = {r["title"]: r for r in response.json()["top_risks"]}
    assert risks["Срыв срока поставки"]["title"] == "Срыв срока поставки"
    assert risks["Срыв срока поставки"]["title_translation"] is None


def test_top_risks_translation_is_cached(dashboard_env, monkeypatch):
    from backend.routes import dashboard

    client, org = dashboard_env
    fake = _FakeTranslator({("Срыв срока поставки", "en"): "Delivery deadline slip"})
    monkeypatch.setattr(dashboard, "get_translator", lambda: fake, raising=False)

    first = client.get("/api/dashboard", params={"org_id": org.id, "lang": "en"})
    second = client.get("/api/dashboard", params={"org_id": org.id, "lang": "en"})
    assert first.status_code == 200
    assert second.status_code == 200
    assert len(fake.calls) == 1
    second_risks = {r["title"]: r for r in second.json()["top_risks"]}
    assert second_risks["Срыв срока поставки"]["title_translation"] == "Delivery deadline slip"


def test_top_risks_caches_failure(dashboard_env, monkeypatch):
    from backend.routes import dashboard

    client, org = dashboard_env
    fake = _FakeTranslator(fail=True)
    now = [100.0]
    monkeypatch.setattr(dashboard, "get_translator", lambda: fake, raising=False)
    monkeypatch.setattr(dashboard, "FAILURE_CACHE_TTL_S", 60.0, raising=False)
    monkeypatch.setattr(dashboard.time, "monotonic", lambda: now[0])

    first = client.get("/api/dashboard", params={"org_id": org.id, "lang": "en"})
    second = client.get("/api/dashboard", params={"org_id": org.id, "lang": "en"})
    assert first.status_code == 200
    assert second.status_code == 200
    assert len(fake.calls) == 1
    risks = {r["title"]: r for r in second.json()["top_risks"]}
    assert risks["Срыв срока поставки"]["title_translation"] is None

    # After TTL expires, the failure entry is retried.
    now[0] += 61.0
    third = client.get("/api/dashboard", params={"org_id": org.id, "lang": "en"})
    assert third.status_code == 200
    assert len(fake.calls) == 2


def test_top_risks_enforces_translate_policy(dashboard_env, db, monkeypatch):
    from backend.ai import router
    from backend.routes import dashboard

    client, org = dashboard_env
    router.set_policy(db, org.id, "translate", router.LOCAL_ONLY)
    fake = _FakeTranslator({("Срыв срока поставки", "en"): "Delivery deadline slip"})
    monkeypatch.setattr(dashboard, "get_translator", lambda: fake, raising=False)

    response = client.get("/api/dashboard", params={"org_id": org.id, "lang": "en"})
    assert response.status_code == 200
    assert fake.calls == []
    risks = {r["title"]: r for r in response.json()["top_risks"]}
    assert risks["Срыв срока поставки"]["title_translation"] is None


def test_top_risks_redacts_before_translation(dashboard_env, db, monkeypatch):
    from backend.routes import dashboard

    monkeypatch.setenv("SAIDKEEP_REDACT_TRANSCRIPTS", "1")
    client, org = dashboard_env
    ru_meeting = db.query(Meeting).filter_by(org_id=org.id, language="ru").one()
    db.add(
        Risk(
            org_id=org.id,
            meeting_id=ru_meeting.id,
            title="Письмо boss@example.com про срыв",
            severity="critical",
            status="open",
        )
    )
    db.commit()

    fake = _FakeTranslator(
        {
            ("Письмо [redacted:email] про срыв", "en"): "Email [redacted:email] about slip",
            ("Срыв срока поставки", "en"): "Delivery deadline slip",
        }
    )
    monkeypatch.setattr(dashboard, "get_translator", lambda: fake, raising=False)

    response = client.get("/api/dashboard", params={"org_id": org.id, "lang": "en"})
    assert response.status_code == 200
    seen_texts = [call[0] for call in fake.calls]
    assert "Письмо boss@example.com про срыв" not in seen_texts
    assert any("[redacted:email]" in text and "boss@example.com" not in text for text in seen_texts)
    risks = {r["title"]: r for r in response.json()["top_risks"]}
    assert risks["Письмо boss@example.com про срыв"]["title_translation"] == "Email [redacted:email] about slip"


def test_top_risks_runs_concurrently_and_times_out(dashboard_env, db, monkeypatch):
    import asyncio

    from backend.routes import dashboard

    client, org = dashboard_env
    ru_meeting = db.query(Meeting).filter_by(org_id=org.id, language="ru").one()
    db.add(
        Risk(
            org_id=org.id,
            meeting_id=ru_meeting.id,
            title="Второй риск поставки",
            severity="critical",
            status="open",
        )
    )
    db.commit()

    in_flight = 0
    max_in_flight = 0

    class _ConcurrentTranslator:
        async def translate(self, text, *, source, targets, context):
            nonlocal in_flight, max_in_flight
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            try:
                await asyncio.sleep(0.05)
                return {targets[0]: f"translated:{text}"}
            finally:
                in_flight -= 1

    monkeypatch.setattr(dashboard, "get_translator", lambda: _ConcurrentTranslator(), raising=False)
    monkeypatch.setattr(dashboard, "TRANSLATION_TIMEOUT_S", 1.0, raising=False)
    response = client.get("/api/dashboard", params={"org_id": org.id, "lang": "en"})
    assert response.status_code == 200
    assert max_in_flight >= 2

    # Timeout case: returns 200 with title_translation=None and caches failure.
    dashboard.clear_risk_translation_cache()
    calls = 0

    class _SlowTranslator:
        async def translate(self, text, *, source, targets, context):
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.5)
            return {targets[0]: "too late"}

    monkeypatch.setattr(dashboard, "get_translator", lambda: _SlowTranslator(), raising=False)
    monkeypatch.setattr(dashboard, "TRANSLATION_TIMEOUT_S", 0.05, raising=False)
    first = client.get("/api/dashboard", params={"org_id": org.id, "lang": "en"})
    assert first.status_code == 200
    calls_after_first = calls
    assert calls_after_first >= 1
    second = client.get("/api/dashboard", params={"org_id": org.id, "lang": "en"})
    assert second.status_code == 200
    assert calls == calls_after_first


def test_dashboard_rejects_unsupported_lang(dashboard_env):
    client, org = dashboard_env
    bad = client.get("/api/dashboard", params={"org_id": org.id, "lang": "fr"})
    assert bad.status_code == 422
    for allowed in ("en", "ru", "kk", "kk-KZ"):
        ok = client.get("/api/dashboard", params={"org_id": org.id, "lang": allowed})
        assert ok.status_code == 200
