# ruff: noqa: RUF001
"""Tests for signed minutes PDF export and approval signing authorization."""

from __future__ import annotations

import base64
import io
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import auth
from backend.database import ApprovalSignature, Meeting, MeetingStatus, Organization, User, UserRole
from backend.main import app
from backend.meetings import approvals, signing
from backend.meetings.accounts import OrgUser

KAZAKH_MINUTES = (
    "Қазақ тіліндегі хаттама.\n\n"
    "Күн тәртібі: өндіріс жоспары, үнемдеу шаралары және қауіпсіздік мәселелері."
)

WHO = signing.SignerInfo(
    "900101300123",
    "123456789012",
    "Қайрат Әбішев",
    "AB12CD34",
    datetime(2026, 1, 1, tzinfo=UTC),
    datetime(2030, 1, 1, tzinfo=UTC),
)


def _extract_pdf_text_and_pages(pdf_bytes: bytes, tmp_path: Path) -> tuple[str, int]:
    try:
        from pypdf import PdfReader
    except ImportError:
        pdf_path = tmp_path / "signed.pdf"
        pdf_path.write_bytes(pdf_bytes)
        text = subprocess.check_output(["pdftotext", "-layout", str(pdf_path), "-"], text=True)
        # pdftotext separates pages with form feed (\f); trailing \f ends the last page.
        pages = len([p for p in text.split("\f") if p.strip()])
        return text, pages
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join(page.extract_text() or "" for page in reader.pages), len(reader.pages)


def _b64(data: bytes = b"cms-bytes") -> str:
    return base64.b64encode(data).decode()


@pytest.fixture
def signed_approval(db):
    org = Organization(name="KZ", slug="kz", settings={signing.FLAG: True})
    db.add(org)
    db.flush()
    meeting = Meeting(org_id=org.id, title="Board", status=MeetingStatus.COMPLETED.value)
    db.add(meeting)
    db.commit()
    draft = approvals.save_draft(db, org.id, meeting.id, KAZAKH_MINUTES)
    approvals.submit_for_review(db, draft.id, ["Dana"])
    row = approvals.approve(db, draft.id, approver_name="Dana")
    approvals.sign(db, row.id, cms_base64=_b64(), signed_by="u1", verifier=lambda *_: WHO)
    sig = db.get(ApprovalSignature, row.id)
    return org, row, sig


@pytest.fixture
def approved_unsigned(db):
    org = Organization(name="KZ Unsigned", slug="kz-unsigned", settings={signing.FLAG: True})
    db.add(org)
    db.flush()
    meeting = Meeting(org_id=org.id, title="Board 2", status=MeetingStatus.COMPLETED.value)
    db.add(meeting)
    db.commit()
    draft = approvals.save_draft(db, org.id, meeting.id, "Approved but not signed.")
    approvals.submit_for_review(db, draft.id, ["Dana"])
    return org, approvals.approve(db, draft.id, approver_name="Dana")


@pytest.mark.parametrize(
    ("lang", "expected_heading", "expected_note_phrase"),
    [
        ("en", "Signature Information", "no embedded signature"),
        ("ru", "Сведения об электронной подписи", "подпись не встроена"),
        ("kk", "Электрондық қолтаңба туралы мәлімет", "ендірілген қолтаңба жоқ"),
    ],
)
def test_render_signed_pdf_has_signature_page_and_kazakh_text(
    signed_approval, tmp_path, lang, expected_heading, expected_note_phrase
):
    from backend.meetings.signing_pdf import render_signed_pdf

    _org, row, sig = signed_approval
    pdf = render_signed_pdf(row, sig, language=lang)
    assert pdf.startswith(b"%PDF")

    text, pages = _extract_pdf_text_and_pages(pdf, tmp_path)
    assert pages >= 2
    assert expected_heading in text
    assert expected_note_phrase in text
    assert ".cms" in text
    for needle in (
        "Қазақ тіліндегі хаттама",
        "өндіріс жоспары",
        "үнемдеу",
        "қауіпсіздік",
        "Қайрат Әбішев",
        "900101300123",
        "123456789012",
        "AB12CD34",
        sig.content_sha256,
    ):
        assert needle in text, f"missing {needle!r} in extracted PDF text"


def test_signature_pdf_endpoint_returns_pdf_attachment(signed_approval, tmp_path):
    org, row, sig = signed_approval
    app.dependency_overrides[auth.current_org_user] = lambda: OrgUser(org.id, user_id=None, role=UserRole.ADMIN.value)
    try:
        client = TestClient(app)
        resp = client.get(f"/api/approvals/{row.id}/signature.pdf?language=kk")
    finally:
        app.dependency_overrides.pop(auth.current_org_user, None)

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert "attachment" in resp.headers["content-disposition"]
    assert f"minutes-{row.id[:8]}-signed.pdf" in resp.headers["content-disposition"]
    assert resp.content.startswith(b"%PDF")

    text, pages = _extract_pdf_text_and_pages(resp.content, tmp_path)
    assert pages >= 2
    assert "Электрондық қолтаңба туралы мәлімет" in text
    assert sig.content_sha256 in text


def test_signature_pdf_unsigned_approval_returns_404(approved_unsigned):
    org, row = approved_unsigned
    app.dependency_overrides[auth.current_org_user] = lambda: OrgUser(org.id, user_id=None, role=UserRole.ADMIN.value)
    try:
        client = TestClient(app)
        resp = client.get(f"/api/approvals/{row.id}/signature.pdf")
    finally:
        app.dependency_overrides.pop(auth.current_org_user, None)

    assert resp.status_code == 404


def test_signature_pdf_cross_org_returns_404(db, signed_approval, monkeypatch):
    _org, row, _sig = signed_approval
    other_org = Organization(name="Other", slug="other")
    db.add(other_org)
    db.flush()
    other_user = User(org_id=other_org.id, email="other@example.com", full_name="Other Admin", role=UserRole.ADMIN.value)
    db.add(other_user)
    db.commit()

    monkeypatch.setenv("SAIDKEEP_ORG_ID", other_org.id)
    app.dependency_overrides[auth.current_org_user] = lambda: OrgUser(
        other_org.id, user_id=other_user.id, role=UserRole.ADMIN.value
    )
    try:
        client = TestClient(app)
        resp = client.get(f"/api/approvals/{row.id}/signature.pdf")
    finally:
        app.dependency_overrides.pop(auth.current_org_user, None)

    assert resp.status_code == 404


def test_non_admin_cannot_sign_approval(db, approved_unsigned):
    org, row = approved_unsigned
    employee = User(org_id=org.id, email="member@example.com", full_name="Member", role=UserRole.EMPLOYEE.value)
    db.add(employee)
    db.commit()

    app.dependency_overrides[auth.current_org_user] = lambda: OrgUser(
        org.id, user_id=employee.id, role=UserRole.EMPLOYEE.value
    )
    try:
        client = TestClient(app)
        resp = client.post(f"/api/approvals/{row.id}/sign", json={"cms_base64": _b64()})
    finally:
        app.dependency_overrides.pop(auth.current_org_user, None)

    assert resp.status_code == 403
