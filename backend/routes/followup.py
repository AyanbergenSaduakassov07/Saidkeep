"""Follow-up agent API: draft a counterparty letter, send it once a person has approved it.

Review and approval use the existing ``/api/approvals/{id}/review`` and ``/approve`` routes.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..meetings import followup
from ..meetings.audit import AccessEvent
from .approvals import ApprovalOut
from .scoping import request_db

router = APIRouter(tags=["followup"])


class DraftIn(BaseModel):
    entity_id: str = Field(min_length=1, max_length=200)
    language: str = Field(max_length=10)


class SendIn(BaseModel):
    to: str = Field(max_length=254, pattern=r"^[^\s@<>,;]+@[^\s@<>,;]+$")


def _http(exc: followup.FollowupError) -> HTTPException:
    if isinstance(exc, followup.FollowupUnavailableError):
        return HTTPException(503, str(exc))
    if isinstance(exc, followup.FollowupDeliveryError):
        return HTTPException(502, str(exc))
    if isinstance(exc, followup.FollowupNotFoundError):
        return HTTPException(404, str(exc))
    return HTTPException(409, str(exc))


@router.post("/api/meetings/{meeting_id}/followup", status_code=201, response_model=ApprovalOut)
async def draft_followup(meeting_id: str, body: DraftIn, db: Session = Depends(request_db)) -> ApprovalOut:
    try:
        row = await followup.draft(db, db.info["actor"].org_id, meeting_id, body.entity_id, body.language)
    except followup.FollowupError as exc:
        raise _http(exc) from exc
    return ApprovalOut.of(row)


@router.post("/api/followup/{approval_id}/send")
def send_followup(approval_id: str, body: SendIn, request: Request, db: Session = Depends(request_db)) -> dict:
    # sync def: FastAPI runs it in the threadpool, so blocking SMTP does not stall the event loop
    try:
        result = followup.send(db, approval_id, body.to)
    except followup.FollowupError as exc:
        raise _http(exc) from exc
    request.state.access_event = AccessEvent("export", "approval", approval_id)
    return result
