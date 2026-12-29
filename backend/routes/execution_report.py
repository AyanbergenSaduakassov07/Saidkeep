# ruff: noqa: RUF002
"""Execution report (справка об исполнении). GET only; routes translate HTTP to the service."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from ..meetings import execution_report as report
from ..meetings.ledger import LedgerError
from .scoping import request_db as get_db

router = APIRouter(prefix="/api/reports", tags=["reports"])
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _day(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except ValueError as exc:
        raise HTTPException(422, f"{value!r} is not an ISO date") from exc


@router.get("/execution")
async def execution(
    start: str | None = None,
    end: str | None = None,
    language: str = Query("en", pattern="^(en|ru|kk)$"),
    fmt: str = Query("md", pattern="^(md|docx|pdf)$"),
    meeting_id: str | None = None,
    db: Session = Depends(get_db),
    year: int | None = Query(None, ge=1, le=9998),
    half: int | None = Query(None, ge=1, le=2),
) -> Response:
    org_id = db.info["actor"].org_id
    filename = "execution-report"
    try:
        if year is not None and half is not None and start is None and end is None:
            built = report.build_semiannual_report(db, org_id, year, half, meeting_id=meeting_id)
            filename = f"{filename}-{year:04d}-H{half}"
        elif start is not None and end is not None and year is None and half is None:
            built = report.build_report(db, org_id, _day(start), _day(end) + timedelta(days=1), meeting_id=meeting_id)
        else:
            raise HTTPException(422, "Supply either start and end or year and half")
    except (LedgerError, OverflowError) as exc:
        raise HTTPException(422, str(exc)) from exc
    if fmt == "docx":
        headers = {"Content-Disposition": f'attachment; filename="{filename}.docx"'}
        return Response(report.render_docx(built, language), media_type=DOCX, headers=headers)
    if fmt == "pdf":
        pdf = await run_in_threadpool(report.render_pdf, built, language)
        headers = {"Content-Disposition": f'attachment; filename="{filename}.pdf"'}
        return Response(pdf, media_type="application/pdf", headers=headers)
    return Response(report.render_markdown(built, language), media_type="text/markdown; charset=utf-8")
