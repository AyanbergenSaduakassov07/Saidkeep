"""PDF document upload end-to-end test using a real text PDF."""

from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from backend.app import create_app
from backend.database import DocumentChunk, Organization, new_session


def _build_text_pdf(text: str) -> bytes:
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf)
    pdf.drawString(72, 720, text)
    pdf.showPage()
    pdf.save()
    return buf.getvalue()


def test_upload_real_text_pdf_extracts_chunks(data_dir: Path, monkeypatch) -> None:
    monkeypatch.delenv("SAIDKEEP_TEAMS", raising=False)
    monkeypatch.delenv("SAIDKEEP_API_KEY", raising=False)
    monkeypatch.delenv("SAIDKEEP_ORG_ID", raising=False)

    with new_session() as db:
        org = Organization(name="PDF Org", slug="pdf-org")
        db.add(org)
        db.commit()
        org_id = org.id

    payload = "Quarterly pipeline review confirmed Actau terminal budget."
    pdf_bytes = _build_text_pdf(payload)

    app = create_app()
    with TestClient(app) as client:
        response = client.post(
            "/api/documents",
            files={"file": ("brief.pdf", pdf_bytes, "application/pdf")},
            data={"title": "Brief PDF", "doc_type": "other", "org_id": org_id},
        )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["title"] == "Brief PDF"
    assert body["chunk_count"] >= 1
    assert not any("pypdf" in note for note in body["notes"])

    with new_session() as db:
        chunks = db.query(DocumentChunk).filter_by(document_id=body["id"]).all()
        assert chunks
        joined = " ".join(chunk.text for chunk in chunks)
        assert "Quarterly pipeline review confirmed Actau terminal budget." in joined
