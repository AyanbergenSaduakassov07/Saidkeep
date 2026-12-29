"""Red lines and "we gave / they gave" concessions of one negotiation meeting."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database.models import Meeting
from ..database.negotiation import NEGOTIATION_KINDS, NegotiationItem

MAX_TEXT = 1000
MAX_ITEMS = 200  # per meeting


class NegotiationError(ValueError):
    """The entry is not valid."""


class NegotiationNotFoundError(LookupError):
    """Unknown meeting or entry, or one belonging to another organization."""


class LegalHoldActiveError(RuntimeError):
    """The meeting is under legal hold, so nothing recorded about it may be removed."""


def _meeting(db: Session, org_id: str, meeting_id: str) -> Meeting:
    meeting = db.scalar(select(Meeting).where(Meeting.id == meeting_id, Meeting.org_id == org_id))
    if meeting is None:
        raise NegotiationNotFoundError("Meeting not found")
    return meeting


def new_item(org_id: str, meeting_id: str, kind: str, text: str, created_by: str | None) -> NegotiationItem:
    """A validated, unsaved entry, for callers that commit it with their own rows."""
    text = text.strip()
    if kind not in NEGOTIATION_KINDS:
        raise NegotiationError("Unknown kind")
    if not text or len(text) > MAX_TEXT:
        raise NegotiationError(f"Text must be 1 to {MAX_TEXT} characters")
    return NegotiationItem(org_id=org_id, meeting_id=meeting_id, kind=kind, text=text, created_by=created_by)


def list_items(db: Session, org_id: str, meeting_id: str) -> list[NegotiationItem]:
    query = (
        select(NegotiationItem)
        .where(NegotiationItem.org_id == org_id, NegotiationItem.meeting_id == meeting_id)
        .order_by(NegotiationItem.created_at, NegotiationItem.id)
    )
    return list(db.scalars(query))


def add_item(db: Session, org_id: str, meeting_id: str, kind: str, text: str, created_by: str | None) -> NegotiationItem:
    _meeting(db, org_id, meeting_id)
    item = new_item(org_id, meeting_id, kind, text, created_by)
    if len(list_items(db, org_id, meeting_id)) >= MAX_ITEMS:
        raise NegotiationError("This meeting has too many entries")
    db.add(item)
    db.commit()
    return item


def remove_item(db: Session, org_id: str, meeting_id: str, item_id: str) -> None:
    if _meeting(db, org_id, meeting_id).legal_hold_at is not None:
        raise LegalHoldActiveError("legal_hold")
    item = db.scalar(
        select(NegotiationItem).where(
            NegotiationItem.id == item_id,
            NegotiationItem.meeting_id == meeting_id,
            NegotiationItem.org_id == org_id,
        )
    )
    if item is None:
        raise NegotiationNotFoundError("Entry not found")
    db.delete(item)
    db.commit()
