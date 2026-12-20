"""Chair mode: the decisions and поручения detected in a meeting, and the owner/deadline step before it closes.

No new table: the owner and deadline live on the record, and "confirmed" is a hash-chained
``RecordEvent`` (reason ``CHAIR_CONFIRMED``), so the confirmation is audited like any ledger edit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from heapq import merge
from itertools import islice

from sqlalchemy.orm import Session

from ..database import ActionItem, Commitment, Decision, EvidenceCitation, Meeting, RecordEvent, TranscriptSegment, User
from . import consent, ledger

CHAIR_CONFIRMED = ledger.CHAIR_CONFIRMED
CHAIR_MAX_ITEMS = 500
# model -> (kind, owner column, deadline column or None, text column)
_TRACKED = (
    (Decision, "decision", "decision_maker_id", None, "title"),
    (ActionItem, None, "assignee_id", "due_date", "title"),  # kind is the row's own: action_item / poruchenie
    (Commitment, "commitment", "committer_id", "due_date", "text"),
)


class ChairError(ValueError):
    """The confirmation is not valid (unknown owner, still incomplete)."""


class ChairNotFoundError(LookupError):
    pass


@dataclass
class ChairItem:
    id: str
    kind: str
    text: str
    owner_id: str | None
    deadline: datetime | None
    confirmed: bool
    missing: list[str] = field(default_factory=list)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _gapped_evidence_ids(db: Session, meeting_id: str) -> set[str]:
    gaps = consent.list_gaps(db, meeting_id, db.query(Meeting.org_id).filter_by(id=meeting_id).scalar())
    if not gaps:
        return set()
    segments = [s for s in db.query(TranscriptSegment).filter_by(meeting_id=meeting_id) if consent.overlaps(gaps, s)]
    if not segments:
        return set()
    rows = db.query(EvidenceCitation.evidence_id).filter(EvidenceCitation.segment_id.in_([s.id for s in segments]))
    return {r.evidence_id for r in rows}


def _confirmed_ids(db: Session, org_id: str, record_ids: list[str]) -> set[str]:
    """Records whose latest owner/deadline-relevant event is a chair confirmation (a later edit makes it stale)."""
    if not record_ids:
        return set()
    rows = (
        db.query(RecordEvent.record_id, RecordEvent.reason)
        .filter(
            RecordEvent.org_id == org_id,
            RecordEvent.record_id.in_(record_ids),
            RecordEvent.from_status == RecordEvent.to_status,
            RecordEvent.reason.is_not(None),
        )
        .order_by(RecordEvent.seq)
    )
    latest: dict[str, str] = {}
    for record_id, reason in rows:
        if reason != ledger.VAGUE_CONFIRMED:
            latest[record_id] = reason
    return {rid for rid, reason in latest.items() if reason.startswith(CHAIR_CONFIRMED)}


def _item(row, kind, owner_col, due_col, text_col, confirmed: set[str]) -> ChairItem:
    owner, due = getattr(row, owner_col), getattr(row, due_col) if due_col else None
    missing = [
        name
        for name, value, needed in (("owner", owner, True), ("deadline", due, bool(due_col)))
        if needed and not value
    ]
    return ChairItem(
        row.id, kind or row.kind, getattr(row, text_col) or "", owner, due, row.id in confirmed and not missing, missing
    )


def _list_items(db: Session, org_id: str, meeting_id: str, limit: int | None) -> list[ChairItem]:
    hidden = _gapped_evidence_ids(db, meeting_id)

    def stream(spec):
        query = db.query(spec[0]).filter_by(org_id=org_id, meeting_id=meeting_id)
        for row in query.order_by(spec[0].created_at, spec[0].id).yield_per(CHAIR_MAX_ITEMS):
            if row.evidence_id not in hidden:  # off-the-record material is never shown
                yield row, spec

    visible = merge(*(stream(spec) for spec in _TRACKED), key=lambda pair: (pair[0].created_at, pair[0].id))
    rows = list(islice(visible, limit))
    confirmed = _confirmed_ids(db, org_id, [row.id for row, _ in rows])
    return [_item(row, *spec[1:], confirmed) for row, spec in rows]


def list_items(db: Session, org_id: str, meeting_id: str) -> tuple[list[ChairItem], bool]:
    items = _list_items(db, org_id, meeting_id, CHAIR_MAX_ITEMS + 1)
    return items[:CHAIR_MAX_ITEMS], len(items) > CHAIR_MAX_ITEMS


def unconfirmed(db: Session, org_id: str, meeting_id: str) -> list[ChairItem]:
    """Items the chair has not confirmed yet; the close step must refuse or warn while this is non-empty."""
    return [i for i in _list_items(db, org_id, meeting_id, None) if not i.confirmed]


def confirm(
    db: Session,
    org_id: str,
    meeting_id: str,
    record_id: str,
    owner_id: str | None,
    deadline: datetime | None,
    actor_id: str | None,
) -> ChairItem:
    """Set owner/deadline (either may be omitted if already set) and mark the record confirmed."""
    for model, kind, owner_col, due_col, text_col in _TRACKED:  # noqa: B007 loop vars used after break
        row = db.query(model).filter_by(id=record_id, org_id=org_id, meeting_id=meeting_id).first()
        if row is not None:
            break
    else:
        raise ChairNotFoundError(f"No decision or commitment {record_id} in this meeting")
    kind = kind or row.kind
    if owner_id and not db.query(User.id).filter_by(id=owner_id, org_id=org_id, is_active=True).first():
        raise ChairError("Unknown owner")
    if deadline is not None and not due_col:
        raise ChairError("A decision has no deadline")
    old_due = getattr(row, due_col) if due_col else None
    if owner_id:
        ledger.set_owner(db, org_id, kind, record_id, owner_id, actor_id=actor_id, reason="chair", commit=False)
    if deadline is not None:
        deadline = _utc(deadline)
        setattr(row, due_col, deadline)
    item = _item(row, kind, owner_col, due_col, text_col, {record_id})
    if item.missing:
        db.rollback()
        raise ChairError(f"Still missing: {', '.join(item.missing)}")
    detail = f"deadline {old_due and old_due.isoformat()} -> {deadline.isoformat()}" if deadline is not None else None
    ledger.mark_chair_confirmed(db, org_id, kind, record_id, actor_id=actor_id, detail=detail)
    db.commit()
    return item
