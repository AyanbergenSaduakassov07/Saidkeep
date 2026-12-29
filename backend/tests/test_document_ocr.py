"""OCR for scanned PDFs: local binaries, optional, never required.

`tesseract` and `pdftoppm` are faked, so this runs with or without them.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.meetings import documents


@pytest.fixture
def engine(monkeypatch):
    state = SimpleNamespace(
        installed={"tesseract", "pdftoppm", "pdfinfo"},
        langs="eng\nkaz\nrus\nosd",
        fail=set(),
        calls=[],
        timeouts=[],
        images=[],
        pages=2,
        seconds_per_page=0,
        now=0.0,
    )

    def run(cmd, **kwargs):
        state.calls.append(cmd)
        assert kwargs["timeout"] > 0
        state.timeouts.append(kwargs["timeout"])
        name = Path(cmd[0]).name
        if name == "pdfinfo":
            return subprocess.CompletedProcess(cmd, 0, f"Title: x\nPages:          {state.pages}\n", "")
        if name == "pdftoppm":
            first = int(cmd[cmd.index("-f") + 1]) if "-f" in cmd else 1
            last = int(cmd[cmd.index("-l") + 1])
            for number in range(first, min(last, state.pages) + 1):
                Path(f"{cmd[-1]}-{number}.png").write_bytes(b"png")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if "--list-langs" in cmd:
            return subprocess.CompletedProcess(cmd, 0, f"List of available languages (4):\n{state.langs}\n", "")
        number = int(Path(cmd[1]).stem.rsplit("-", 1)[1])
        state.images.append(len(list(Path(cmd[1]).parent.glob("*.png"))))
        state.now += state.seconds_per_page
        if number in state.fail:
            raise subprocess.CalledProcessError(1, cmd)
        return subprocess.CompletedProcess(cmd, 0, f"Келісім шарт {number}\n", "")

    monkeypatch.setattr(documents.shutil, "which", lambda name: name if name in state.installed else None)
    monkeypatch.setattr(documents.subprocess, "run", run)
    monkeypatch.setattr(documents.time, "monotonic", lambda: state.now)
    return state


def fake_pypdf(monkeypatch, *texts):
    pages = [SimpleNamespace(extract_text=lambda t=t: t) for t in texts]
    monkeypatch.setitem(sys.modules, "pypdf", SimpleNamespace(PdfReader=lambda _: SimpleNamespace(pages=pages)))


def extract(tmp_path):
    notes: list[str] = []
    text, pages = documents.extract_text(tmp_path / "scan.pdf", notes=notes)
    return text, pages, " ".join(notes)


def test_only_pages_without_a_text_layer_are_ocred(tmp_path, monkeypatch, engine):
    fake_pypdf(monkeypatch, "typed page", "")

    _, pages, notes = extract(tmp_path)

    assert pages == [(1, "typed page"), (2, "Келісім шарт 2")]
    assert "OCR" in notes
    ocr = [c for c in engine.calls if c[0] == "tesseract" and "--list-langs" not in c]
    assert len(ocr) == 1
    assert ocr[0][ocr[0].index("-l") + 1] == "kaz+rus+eng"


def test_scan_is_readable_without_pypdf(tmp_path, monkeypatch, engine):
    monkeypatch.setitem(sys.modules, "pypdf", None)

    _, pages, _ = extract(tmp_path)

    assert pages == [(1, "Келісім шарт 1"), (2, "Келісім шарт 2")]


def test_without_engine_the_text_layer_is_kept_and_the_user_is_told(tmp_path, monkeypatch, engine):
    engine.installed = set()
    fake_pypdf(monkeypatch, "typed page", "")

    text, pages, notes = extract(tmp_path)

    assert (text, pages) == ("typed page", [(1, "typed page")])
    assert "tesseract" in notes
    assert engine.calls == []


def test_without_engine_or_pypdf_the_old_error_remains(tmp_path, monkeypatch, engine):
    engine.installed = set()
    monkeypatch.setitem(sys.modules, "pypdf", None)

    with pytest.raises(documents.DocumentError, match="pypdf"):
        extract(tmp_path)


def test_missing_language_pack_is_named(tmp_path, monkeypatch, engine):
    engine.langs = "eng"
    fake_pypdf(monkeypatch, "")

    text, _, notes = extract(tmp_path)

    assert text
    assert "kaz, rus" in notes


def test_one_failed_page_does_not_lose_the_others(tmp_path, monkeypatch, engine):
    engine.fail = {1}
    fake_pypdf(monkeypatch, "", "")

    _, pages, notes = extract(tmp_path)

    assert pages == [(2, "Келісім шарт 2")]
    assert "page 1" in notes


def test_page_cap_is_reported(tmp_path, monkeypatch, engine):
    monkeypatch.setattr(documents, "MAX_OCR_PAGES", 1)
    fake_pypdf(monkeypatch, "", "")

    _, pages, notes = extract(tmp_path)

    assert [n for n, _ in pages] == [1]
    assert "first 1" in notes


def renders(engine):
    return [int(c[c.index("-f") + 1]) for c in engine.calls if c[0] == "pdftoppm"]


def test_pages_are_rendered_one_at_a_time(tmp_path, monkeypatch, engine):
    engine.pages = 3
    monkeypatch.setitem(sys.modules, "pypdf", None)

    extract(tmp_path)

    assert [c[0] for c in engine.calls[2:]] == ["pdftoppm", "tesseract"] * 3
    assert engine.images == [1, 1, 1]


def test_ocr_stops_at_the_extraction_cap(tmp_path, monkeypatch, engine):
    engine.pages = 50
    monkeypatch.setattr(documents, "MAX_EXTRACT_CHARS", 20)
    monkeypatch.setitem(sys.modules, "pypdf", None)

    _, pages, notes = extract(tmp_path)

    assert renders(engine) == [1, 2]
    assert len(pages) == 2
    assert "character limit" in notes


def test_a_text_layer_at_the_cap_leaves_nothing_to_ocr(tmp_path, monkeypatch, engine):
    monkeypatch.setattr(documents, "MAX_EXTRACT_CHARS", 5)
    fake_pypdf(monkeypatch, "long typed page", "")

    extract(tmp_path)

    assert renders(engine) == []


def test_one_deadline_covers_the_whole_document(tmp_path, monkeypatch, engine):
    engine.pages = 50
    engine.seconds_per_page = 100
    monkeypatch.setattr(documents, "OCR_DEADLINE_S", 250)
    monkeypatch.setitem(sys.modules, "pypdf", None)

    _, pages, notes = extract(tmp_path)

    assert renders(engine) == [1, 2, 3]
    assert len(pages) == 3
    assert "time limit" in notes
    assert engine.timeouts[-1] == 50  # a command cannot outlive the document deadline


def test_concurrent_ocr_is_capped_and_the_slot_is_returned(tmp_path, monkeypatch, engine):
    fake_pypdf(monkeypatch, "typed page", "")
    for _ in range(documents.MAX_CONCURRENT_OCR):
        assert documents._ocr_slots.acquire(blocking=False)
    try:
        _, pages, notes = extract(tmp_path)
    finally:
        for _ in range(documents.MAX_CONCURRENT_OCR):
            documents._ocr_slots.release()

    assert pages == [(1, "typed page")]
    assert "busy" in notes
    assert renders(engine) == []
    for _ in range(documents.MAX_CONCURRENT_OCR + 1):  # a leaked slot would end in "busy"
        assert "busy" not in extract(tmp_path)[2]


def test_uploading_a_scan_indexes_the_ocr_text(db, monkeypatch, engine):
    """Through the route, where ingestion runs on a worker thread."""
    from fastapi.testclient import TestClient

    from backend import memory
    from backend.app import create_app
    from backend.database import DocumentChunk, Organization

    async def no_index(*args, **kwargs):
        return None

    monkeypatch.setattr(memory, "index_document", no_index)
    monkeypatch.setitem(sys.modules, "pypdf", None)
    db.add(Organization(name="Alpha", slug="alpha"))
    db.commit()

    with TestClient(create_app(), base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        response = client.post(
            "/api/documents", files={"file": ("scan.pdf", b"%PDF", "application/pdf")}, data={"title": "Scan"}
        )

    assert response.status_code == 201, response.text
    assert response.json()["chunk_count"] == 2
    assert any("OCR read 2" in note for note in response.json()["notes"])
    assert db.query(DocumentChunk).count() == 2
