# ruff: noqa: RUF001, RUF002
"""Справка об исполнении: period filter, counts, tenant isolation, AI label, DOCX validity."""

from __future__ import annotations

import io
import subprocess
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app import create_app
from backend.database import ActionItem, Organization
from backend.meetings import approvals, execution_report as er, ledger

NOW = datetime(2026, 12, 15, tzinfo=UTC)


def _org(db, slug):
    org = Organization(name=slug, slug=slug)
    db.add(org)
    db.flush()
    return org


def _item(db, org, title, *, due, status="open", created=NOW):
    row = ActionItem(org_id=org.id, title=title, kind="poruchenie", due_date=due, status=status)
    row.created_at = created
    db.add(row)
    db.commit()
    return row


def test_counts_period_and_tenant_isolation(db):
    org, other = _org(db, "a"), _org(db, "b")
    _item(db, org, "Done one", due=NOW + timedelta(days=1), status="done")
    _item(db, org, "Late one", due=NOW - timedelta(days=5), created=NOW - timedelta(days=9))
    _item(db, org, "Outside", due=NOW + timedelta(days=200), created=NOW - timedelta(days=300))
    _item(db, other, "Foreign", due=NOW + timedelta(days=1))
    report = er.build_report(db, org.id, NOW - timedelta(days=30), NOW + timedelta(days=30))
    assert [r.text for r in report.rows] == ["Late one", "Done one"]
    assert (report.done, report.open, report.overdue, report.rate) == (1, 1, 1, 50)


def test_empty_period_and_bad_range(db):
    org = _org(db, "c")
    assert er.build_report(db, org.id, NOW, NOW + timedelta(days=1)).rate == 0
    with pytest.raises(ledger.LedgerError):
        er.build_report(db, org.id, NOW, NOW)


@pytest.mark.parametrize("language", ["en", "ru", "kk"])
def test_markdown_labelled_until_approved_and_docx_is_valid(db, language):
    org = _org(db, f"d{language}")
    _item(db, org, "Send | report", due=NOW + timedelta(days=1))
    report = er.build_report(db, org.id, NOW - timedelta(days=1), NOW + timedelta(days=5))
    md = er.render_markdown(report, language)
    assert approvals.DRAFT_LABEL in md and "Send \\| report" in md
    with zipfile.ZipFile(io.BytesIO(er.render_docx(report, language))) as z:
        assert z.testzip() is None
        xml = z.read("word/document.xml").decode()
    assert "Send | report" in xml and er.TEXT[language]["title"] in xml


def test_route_returns_markdown_and_docx(data_dir):
    with TestClient(create_app()) as client:
        q = "?start=2026-01-01&end=2026-12-31"
        assert client.get(f"/api/reports/execution{q}&language=ru").status_code == 200
        docx = client.get(f"/api/reports/execution{q}&fmt=docx")
        assert docx.content[:2] == b"PK"
        assert client.get("/api/reports/execution?start=x&end=2026-12-31").status_code == 422
        assert client.get(f"/api/reports/execution{q}&language=de").status_code == 422


def test_docx_is_well_formed_with_control_characters_and_period_is_inclusive(db):
    from xml.etree import ElementTree

    org = _org(db, "ctl")
    _item(db, org, "Prepare\x0breport", due=NOW + timedelta(days=1))
    report = er.build_report(db, org.id, NOW - timedelta(days=1), NOW + timedelta(days=5))
    with zipfile.ZipFile(io.BytesIO(er.render_docx(report, "ru"))) as z:
        ElementTree.fromstring(z.read("word/document.xml"))
    last_day = (NOW + timedelta(days=4)).date().isoformat()
    assert last_day in er.render_markdown(report, "en")


@pytest.mark.parametrize(
    ("half", "first", "last", "next_day"),
    [(1, "2024-01-01", "2024-06-30", "2024-07-01"), (2, "2024-07-01", "2024-12-31", "2025-01-01")],
)
def test_semiannual_calendar_boundaries(db: Session, half: int, first: str, last: str, next_day: str) -> None:
    org = _org(db, "report")
    start = datetime.fromisoformat(first).replace(tzinfo=UTC)
    before = start - timedelta(microseconds=1)
    end = datetime.fromisoformat(next_day).replace(tzinfo=UTC)
    _item(db, org, "Created at start", created=start, due=None)
    _item(db, org, "Due on last day", created=before, due=end - timedelta(microseconds=1))
    _item(db, org, "Before the start", created=before, due=before)
    _item(db, org, "At the next half", created=end, due=end)

    with TestClient(create_app()) as client:
        response = client.get("/api/reports/execution", params={"year": 2024, "half": half})
    assert response.status_code == 200
    assert "Semi-annual" in response.text
    assert f"{first} – {last}" in response.text
    assert "Created at start" in response.text and "Due on last day" in response.text
    assert "Before the start" not in response.text and "At the next half" not in response.text


def test_semiannual_pdf_preserves_kazakh_text_and_org_scope(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    own, foreign = _org(db, "own"), _org(db, "foreign")
    title = "Ә Қ Ң Ғ Ү Ұ Ө І Һ — Проверить смету"
    _item(db, own, title, due=NOW)
    _item(db, foreign, "Чужое поручение", due=NOW)

    monkeypatch.setenv("SAIDKEEP_ORG_ID", own.id)
    with TestClient(create_app()) as client:
        response = client.get("/api/reports/execution?year=2026&half=2&language=kk&fmt=pdf")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'attachment; filename="execution-report-2026-H2.pdf"'
    assert response.content.startswith(b"%PDF-")
    extracted = subprocess.run(
        ["pdftotext", "-", "-"], input=response.content, capture_output=True, check=True, timeout=15
    ).stdout.decode()
    extracted = " ".join(extracted.split())
    assert title in extracted
    assert "Чужое поручение" not in extracted
    assert "ЖИ көмегімен әзірленген" in extracted


@pytest.mark.parametrize("query", ["year=2026", "half=2", "year=2026&half=3", "year=2026&half=2&start=2026-01-01"])
def test_rejects_invalid_half_year_selectors(data_dir, query: str) -> None:
    with TestClient(create_app()) as client:
        response = client.get(f"/api/reports/execution?{query}")
    assert response.status_code == 422
