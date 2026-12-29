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
