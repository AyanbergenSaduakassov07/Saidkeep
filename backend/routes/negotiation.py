"""Negotiation ledger of a meeting. Signed-in staff only."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database.negotiation import NegotiationItem
from ..meetings import negotiation as svc
from ..meetings.audit import AccessEvent
from .scoping import ensure_meeting_open, request_db

router = APIRouter(prefix="/api/meetings/{meeting_id}/negotiation", tags=["negotiation"])


class ItemIn(BaseModel):
    kind: str = Field(max_length=20)
    text: str = Field(max_length=svc.MAX_TEXT)


def _out(item: NegotiationItem) -> dict:
    return {"id": item.id, "kind": item.kind, "text": item.text, "created_at": item.created_at}


@router.get("")
async def list_items(meeting_id: str, db: Session = Depends(request_db)) -> dict:
    actor = db.info["actor"]
    if not actor.can_write:
        raise HTTPException(403, "Negotiation ledger is restricted to staff")
    return {"items": [_out(i) for i in svc.list_items(db, actor.org_id, meeting_id)]}


@router.post("", status_code=201)
async def add_item(meeting_id: str, body: ItemIn, db: Session = Depends(request_db)) -> dict:
    ensure_meeting_open(db, meeting_id)
    actor = db.info["actor"]
    try:
        return _out(svc.add_item(db, actor.org_id, meeting_id, body.kind, body.text, actor.user_id))
    except svc.NegotiationNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except svc.NegotiationError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/{item_id}", status_code=204)
async def remove_item(request: Request, meeting_id: str, item_id: str, db: Session = Depends(request_db)) -> Response:
    ensure_meeting_open(db, meeting_id)
    try:
        svc.remove_item(db, db.info["actor"].org_id, meeting_id, item_id)
    except svc.LegalHoldActiveError as exc:
        raise HTTPException(409, str(exc)) from exc
    except svc.NegotiationNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    request.state.access_event = AccessEvent("revoke", "negotiation_item", item_id)
    return Response(status_code=204)
