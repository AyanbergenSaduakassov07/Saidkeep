"""The ledger: one view over every typed record, plus status history.

Records stay in their own tables (decisions, action_items incl. поручения,
risks, commitments, ledger_notes). This module is the single place that knows
the mapping, so routes, bots and agents ask for "records" and never name a
table. Every status change goes through ``update_status`` and leaves a
``RecordEvent``; supersession goes through ``supersede`` and nothing else.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from ..database import (
    NOTE_KINDS,
    ActionItem,
    ActionItemStatus,
    ApprovalState,
    Commitment,
    CommitmentStatus,
    Decision,
    DecisionEvent,
    DecisionEventType,
    DecisionStatus,
    LedgerNote,
    LedgerNoteStatus,
    Meeting,
    RecordEvent,
    RecordKind,
    Risk,
    RiskStatus,
    TranscriptSegment,
    User,
    chain_hash,
)
from ..database.models import RecordEntity
from . import approvals
from .vague import VAGUE_KINDS, vague_flags

logger = logging.getLogger(__name__)

ALL_KINDS: tuple[str, ...] = tuple(kind.value for kind in RecordKind)
_ACTION_KINDS = (RecordKind.ACTION_ITEM.value, RecordKind.PORUCHENIE.value)

STATUSES: dict[str, frozenset[str]] = {
    RecordKind.DECISION.value: frozenset(s.value for s in DecisionStatus),
    RecordKind.ACTION_ITEM.value: frozenset(s.value for s in ActionItemStatus),
    RecordKind.PORUCHENIE.value: frozenset(s.value for s in ActionItemStatus),
    RecordKind.RISK.value: frozenset(s.value for s in RiskStatus),
    RecordKind.COMMITMENT.value: frozenset(s.value for s in CommitmentStatus),
    **{kind: frozenset(s.value for s in LedgerNoteStatus) for kind in NOTE_KINDS},
}

# Statuses still outstanding: the only ones that can be overdue.
OPEN_STATUSES: dict[str, frozenset[str]] = {
    RecordKind.DECISION.value: frozenset({"proposed", "deferred"}),
    RecordKind.ACTION_ITEM.value: frozenset({"open", "in_progress", "blocked"}),
    RecordKind.PORUCHENIE.value: frozenset({"open", "in_progress", "blocked"}),
    RecordKind.RISK.value: frozenset({"open", "mitigating"}),
    RecordKind.COMMITMENT.value: frozenset({"pending"}),
    **{kind: frozenset({"open"}) for kind in NOTE_KINDS},
}

RECORD_MODELS = (Decision, ActionItem, Risk, Commitment, LedgerNote)

DEFAULT_LIMIT = 200
MAX_LIMIT = 1000


class LedgerError(ValueError):
    """A request the ledger refuses: unknown kind or status, bad transition."""


class RecordNotFoundError(LookupError):
    """No record of that kind and id in this org."""


@dataclass
class RecordView:
    id: str
    kind: str
    text: str
    status: str
    priority: str | None
    owner_id: str | None
    owner_name: str | None
    counterparty: str | None
    due_date: str | None
    overdue: bool
    meeting_id: str | None
    meeting_title: str | None
    evidence_id: str | None
    quote: str | None
    quote_translation: str | None
    quote_translation_language: str | None
    verification_status: str | None
    start_ms: int | None
    supersedes_id: str | None = None
    dissent: list[dict[str, Any]] = field(default_factory=list)
    created_at: str | None = None
    vague: list[str] = field(default_factory=list)


# ── kind → table mapping ──────────────────────────────────────────────────


def _model(kind: str):
    if kind == RecordKind.DECISION.value:
        return Decision
    if kind in _ACTION_KINDS:
        return ActionItem
    if kind == RecordKind.RISK.value:
        return Risk
    if kind == RecordKind.COMMITMENT.value:
        return Commitment
    if kind in NOTE_KINDS:
        return LedgerNote
    raise LedgerError(f"Unknown record kind {kind!r}")


def _owner_column(model):
    return {
        Decision: Decision.decision_maker_id,
        ActionItem: ActionItem.assignee_id,
        Risk: Risk.owner_id,
        Commitment: Commitment.committer_id,
        LedgerNote: LedgerNote.owner_id,
    }[model]


def _kind_query(db: Session, org_id: str, kind: str):
    model = _model(kind)
    query = db.query(model).filter(model.org_id == org_id)
    if model in (ActionItem, LedgerNote):
        query = query.filter(model.kind == kind)
    return query


def _get(db: Session, org_id: str, kind: str, record_id: str):
    row = _kind_query(db, org_id, kind).filter(_model(kind).id == record_id).first()
    if row is None:
        raise RecordNotFoundError(f"No {kind} {record_id} in this organisation")
    return row


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _is_overdue(kind: str, status: str, due: datetime | None, now: datetime) -> bool:
    if due is None or status not in OPEN_STATUSES[kind]:
        return False
    if due.tzinfo is None:
        due = due.replace(tzinfo=UTC)
    return due < now


def _view(row, kind: str, users: dict[str, User], meetings: dict[str, Meeting], now: datetime) -> RecordView:
    model = type(row)
    owner_id = getattr(row, _owner_column(model).key)
    owner = users.get(owner_id) if owner_id else None
    meeting = meetings.get(row.meeting_id) if row.meeting_id else None
    evidence = row.evidence
    due = getattr(row, "due_date", None)
    text = getattr(row, "text", None) or getattr(row, "title", None) or ""
    vague = (
        vague_flags(text, has_owner=bool(owner_id or getattr(row, "owner_name", None)), has_due=due is not None)
        if kind in VAGUE_KINDS and row.status in OPEN_STATUSES[kind]
        else []
    )
    return RecordView(
        id=row.id,
        kind=kind,
        text=text,
        status=row.status,
        priority=getattr(row, "priority", None),
        owner_id=owner_id,
        owner_name=owner.full_name if owner else getattr(row, "owner_name", None),
        counterparty=getattr(row, "counterparty", None),
        due_date=_iso(due),
        overdue=_is_overdue(kind, row.status, due, now),
        meeting_id=row.meeting_id,
        meeting_title=meeting.title if meeting else None,
        evidence_id=row.evidence_id,
        quote=evidence.quote if evidence else None,
        quote_translation=evidence.quote_translation if evidence else None,
        quote_translation_language=evidence.quote_translation_language if evidence else None,
        verification_status=evidence.verification_status if evidence else None,
        start_ms=evidence.start_ms if evidence else None,
        supersedes_id=getattr(row, "supersedes_id", None),
        dissent=list(getattr(row, "dissent", None) or []),
        created_at=_iso(row.created_at),
        vague=vague,
    )


# ── reads ─────────────────────────────────────────────────────────────────


def list_records(
    db: Session,
    org_id: str,
    *,
    kinds: tuple[str, ...] | None = None,
    status: str | None = None,
    owner_id: str | None = None,
    meeting_id: str | None = None,
    counterparty: str | None = None,
    overdue: bool | None = None,
    limit: int | None = DEFAULT_LIMIT,
    now: datetime | None = None,
) -> list[RecordView]:
    """Records in one org, newest first, overdue ones on top. ``limit=None`` returns every match."""
    kinds = kinds or ALL_KINDS
    for kind in kinds:
        _model(kind)  # validates before any query runs
    now = now or datetime.now(UTC)
    limit = None if limit is None else max(1, min(limit, MAX_LIMIT))
    users = {u.id: u for u in db.query(User).filter(User.org_id == org_id).all()}
    meetings = {m.id: m for m in db.query(Meeting).filter(Meeting.org_id == org_id).all()}

    results: list[RecordView] = []
    for kind in kinds:
        model = _model(kind)
        # shortcut: loads every matching row and limits in Python so overdue-first ordering is exact; page in SQL past ~10k records.
        query = _kind_query(db, org_id, kind).options(selectinload(model.evidence))
        if status:
            query = query.filter(model.status == status)
        if owner_id:
            query = query.filter(_owner_column(model) == owner_id)
        if meeting_id:
            query = query.filter(model.meeting_id == meeting_id)
        if counterparty:
            if not hasattr(model, "counterparty"):
                continue
            query = query.filter(model.counterparty.ilike(f"%{counterparty}%"))
        results.extend(_view(row, kind, users, meetings, now) for row in query.all())

    if overdue is not None:
        results = [r for r in results if r.overdue is overdue]
    results.sort(key=lambda r: r.created_at or "", reverse=True)
    results.sort(key=lambda r: not r.overdue)  # stable: overdue first, then newest
    return _clear_confirmed(db, org_id, results[:limit])


def records_for_entity(
    db: Session, org_id: str, entity_id: str, matches_name: Callable[[str], bool]
) -> list[tuple[RecordView, set[str]]]:
    """Read linked ledger records and older records that name the party exactly.

    shortcut: loads every counterparty record of the org and filters in Python; narrow in SQL when an org passes ~10k records.
    """
    users = {u.id: u for u in db.query(User).filter(User.org_id == org_id)}
    meetings = {m.id: m for m in db.query(Meeting).filter(Meeting.org_id == org_id)}
    now = datetime.now(UTC)
    results = []
    for kind in ALL_KINDS:
        model = _model(kind)
        links = select(RecordEntity.record_id, RecordEntity.role).where(
            RecordEntity.entity_id == entity_id, RecordEntity.record_kind == kind
        )
        roles_by_id: dict[str, set[str]] = {}
        for record_id, role in db.execute(links):
            roles_by_id.setdefault(record_id, set()).add(role)
        linked = model.id.in_(links.with_only_columns(RecordEntity.record_id))
        counterparty = getattr(model, "counterparty", None)
        criteria = linked if counterparty is None else or_(linked, counterparty.is_not(None))
        for row in _kind_query(db, org_id, kind).filter(criteria).options(selectinload(model.evidence)):
            roles = roles_by_id.get(row.id)
            name = getattr(row, "counterparty", None)
            if roles is None and not (name and matches_name(name)):
                continue
            roles = roles or {"related"}
            if kind == RecordKind.COMMITMENT and roles == {"related"}:
                if row.committer_id in users:
                    roles = {"recipient"}
                elif row.committed_to_id in users:
                    roles = {"promisor"}
            results.append((_view(row, kind, users, meetings, now), roles))
    return sorted(results, key=lambda entry: (entry[0].created_at or "", entry[0].id), reverse=True)


VAGUE_CONFIRMED = "vague_confirmed"
CHAIR_CONFIRMED = "chair_confirmed"


def _reserved(reason: str | None) -> bool:
    return bool(reason) and (reason == VAGUE_CONFIRMED or reason.startswith(CHAIR_CONFIRMED))


def _clear_confirmed(db: Session, org_id: str, views: list[RecordView]) -> list[RecordView]:
    """Drop vague flags the chair has already confirmed (recorded as a history event)."""
    flagged = [v.id for v in views if v.vague]
    if not flagged:
        return views
    confirmed = {
        row[0]
        for row in db.query(RecordEvent.record_id).filter(
            RecordEvent.org_id == org_id,
            RecordEvent.reason == VAGUE_CONFIRMED,
            RecordEvent.from_status == RecordEvent.to_status,
            RecordEvent.record_id.in_(flagged),
        )
    }
    return [replace(v, vague=[]) if v.id in confirmed else v for v in views]


def get_record(db: Session, org_id: str, kind: str, record_id: str) -> RecordView:
    row = _get(db, org_id, kind, record_id)
    users = {u.id: u for u in db.query(User).filter(User.org_id == org_id).all()}
    meetings = {m.id: m for m in db.query(Meeting).filter(Meeting.id == row.meeting_id).all()}
    return _clear_confirmed(db, org_id, [_view(row, kind, users, meetings, datetime.now(UTC))])[0]


def record_history(db: Session, org_id: str, kind: str, record_id: str) -> list[RecordEvent]:
    _get(db, org_id, kind, record_id)
    return (
        db.query(RecordEvent)
        .filter(RecordEvent.org_id == org_id, RecordEvent.record_kind == kind, RecordEvent.record_id == record_id)
        .order_by(RecordEvent.seq, RecordEvent.occurred_at)
        .all()
    )


@dataclass(frozen=True)
class ApprovalEntry:
    id: str
    name: str
    occurred_at: datetime
    version: int | None
    language: str | None = None


@dataclass(frozen=True)
class RecordLink:
    id: str
    kind: str
    title: str
    meeting_id: str | None


@dataclass(frozen=True)
class DecisionAttribution:
    name: str
    occurred_at: datetime


@dataclass(frozen=True)
class RecordDetails:
    approvals: list[ApprovalEntry]
    linked_records: list[RecordLink]
    decision_attribution: DecisionAttribution | None
    vague: list[str] = field(default_factory=list)


def _approval_history(db: Session, org_id: str, kind: str, record_id: str) -> list[ApprovalEntry]:
    trail = [
        ApprovalEntry(row.id, row.approver_name, _as_utc(row.approved_at), row.version, row.language)
        for row in approvals.versions(db, record_id, artifact_type=kind)
        if row.org_id == org_id
        and row.state in (ApprovalState.APPROVED.value, ApprovalState.SIGNED.value)
        and row.approver_name
        and row.approved_at
        and approvals.verify(row)
    ]
    if kind == RecordKind.DECISION.value:
        events = [
            event
            for event in record_history(db, org_id, kind, record_id)
            if event.to_status == DecisionStatus.AGREED.value and event.actor_id
        ]
        names = (
            dict(
                db.query(User.id, User.full_name)
                .filter(User.org_id == org_id, User.id.in_({event.actor_id for event in events}))
                .all()
            )
            if events
            else {}
        )
        trail.extend(
            ApprovalEntry(event.id, names[event.actor_id], _as_utc(event.occurred_at), None)
            for event in events
            if names.get(event.actor_id)
        )
    return sorted(trail, key=lambda entry: entry.occurred_at, reverse=True)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _linked_records(db: Session, org_id: str, row) -> list[RecordLink]:
    decisions = db.query(Decision).filter(Decision.org_id == org_id)
    if isinstance(row, ActionItem) and row.decision_id:
        linked = decisions.filter(Decision.id == row.decision_id).all()
    elif isinstance(row, Decision):
        linked = decisions.filter((Decision.id == row.supersedes_id) | (Decision.supersedes_id == row.id)).all()
    else:
        return []
    links = [RecordLink(item.id, RecordKind.DECISION.value, item.title, item.meeting_id) for item in linked]
    if isinstance(row, Decision):
        actions = db.query(ActionItem).filter(ActionItem.org_id == org_id, ActionItem.decision_id == row.id)
        links.extend(RecordLink(item.id, item.kind, item.title, item.meeting_id) for item in actions.all())
    return links


def record_details(db: Session, org_id: str, kind: str, record_id: str) -> RecordDetails:
    row = _get(db, org_id, kind, record_id)
    trail = _approval_history(db, org_id, kind, record_id)
    attribution = None
    if not trail and isinstance(row, Decision) and row.decided_at and row.decision_maker_id:
        name = db.query(User.full_name).filter(User.org_id == org_id, User.id == row.decision_maker_id).scalar()
        if name:
            attribution = DecisionAttribution(name, _as_utc(row.decided_at))
    return RecordDetails(
        trail, _linked_records(db, org_id, row), attribution, get_record(db, org_id, kind, record_id).vague
    )


# ── writes ────────────────────────────────────────────────────────────────


def _check_segment(db: Session, org_id: str, segment_id: str | None) -> None:
    """A cited segment must exist and belong to a meeting of this org."""
    if segment_id is None:
        return
    found = (
        db.query(TranscriptSegment.id)
        .join(Meeting, Meeting.id == TranscriptSegment.meeting_id)
        .filter(TranscriptSegment.id == segment_id, Meeting.org_id == org_id)
        .first()
    )
    if found is None:
        raise LedgerError(f"Segment {segment_id} not found in this organisation")


def purge_meeting_records(db: Session, meeting_id: str) -> int:
    """Delete a meeting's typed records and their status history. Returns history rows removed.

    Callers delete Evidence and segments afterwards; history goes first because
    it references segments.
    """
    record_ids = [
        row.id for model in RECORD_MODELS for row in db.query(model.id).filter(model.meeting_id == meeting_id)
    ]
    segment_ids = db.query(TranscriptSegment.id).filter(TranscriptSegment.meeting_id == meeting_id)
    removed = (
        db.query(RecordEvent)
        .filter(RecordEvent.record_id.in_(record_ids) | RecordEvent.segment_id.in_(segment_ids))
        .delete(synchronize_session=False)
    )
    db.query(RecordEntity).filter(RecordEntity.record_id.in_(record_ids)).delete(synchronize_session=False)
    for model in RECORD_MODELS:
        db.query(model).filter(model.meeting_id == meeting_id).delete(synchronize_session=False)
    return removed


def _log(db: Session, org_id: str, kind: str, record_id: str, **fields) -> RecordEvent:
    """Append an event, chained to the record's previous event by hash."""
    last = (
        db.query(RecordEvent)
        .filter(RecordEvent.record_kind == kind, RecordEvent.record_id == record_id)
        .order_by(RecordEvent.seq.desc())
        .first()
    )
    fields.setdefault("occurred_at", datetime.now(UTC))
    event = RecordEvent(
        id=str(uuid.uuid4()),
        org_id=org_id,
        record_kind=kind,
        record_id=record_id,
        seq=(last.seq + 1 if last else 0),
        **fields,
    )
    event.hash = chain_hash(event, last.hash if last else None)
    db.add(event)
    return event


@dataclass(frozen=True)
class ChainCheck:
    valid: bool
    events: list[RecordEvent]
    broken_at: int | None = None  # seq of the first event that fails


def verify_history(db: Session, org_id: str, kind: str, record_id: str) -> ChainCheck:
    """Recompute the record's hash chain. An edited, inserted or deleted event breaks it.

    shortcut: deleting the newest events is not detectable without an external anchor; add one with prompt 09 (ЭЦП).
    """
    events = sorted(record_history(db, org_id, kind, record_id), key=lambda e: e.seq if e.seq is not None else -1)
    prev = None
    for expected_seq, event in enumerate(events):
        if event.seq != expected_seq or event.hash != chain_hash(event, prev):
            return ChainCheck(False, events, expected_seq)
        prev = event.hash
    return ChainCheck(True, events)


def update_status(
    db: Session,
    org_id: str,
    kind: str,
    record_id: str,
    status: str,
    *,
    actor_id: str | None = None,
    reason: str | None = None,
    segment_id: str | None = None,
    now: datetime | None = None,
) -> RecordView:
    """Move a record to ``status`` and append the change to its history."""
    if _reserved(reason):
        raise LedgerError("That reason is reserved for the chair's confirmation")
    row = _get(db, org_id, kind, record_id)
    if status not in STATUSES[kind]:
        raise LedgerError(f"{status!r} is not a status of {kind}; expected one of {sorted(STATUSES[kind])}")
    if kind == RecordKind.DECISION.value and status == DecisionStatus.SUPERSEDED.value:
        raise LedgerError("Use supersede() to name the decision that replaces this one")
    previous = row.status
    if kind == RecordKind.DECISION.value and previous == DecisionStatus.SUPERSEDED.value:
        raise LedgerError("A superseded decision stays superseded; supersede its replacement instead")
    if previous == status:
        raise LedgerError(f"{kind} is already {status!r}")

    _check_segment(db, org_id, segment_id)
    now = now or datetime.now(UTC)
    row.status = status
    if isinstance(row, ActionItem):
        row.completed_at = now if status == ActionItemStatus.DONE.value else None
    elif isinstance(row, Commitment):
        row.fulfilled_at = now if status == CommitmentStatus.KEPT.value else None
    _log(
        db,
        org_id,
        kind,
        record_id,
        actor_id=actor_id,
        from_status=previous,
        to_status=status,
        reason=reason,
        segment_id=segment_id,
        occurred_at=now,
    )
    db.commit()
    logger.info("Ledger %s %s: %s -> %s", kind, record_id, previous, status)
    return get_record(db, org_id, kind, record_id)


def set_owner(
    db: Session,
    org_id: str,
    kind: str,
    record_id: str,
    new_owner_id: str,
    *,
    actor_id: str | None = None,
    reason: str | None = None,
    commit: bool = True,
) -> None:
    """Hand a record to another person; the change lands in its hash-chained history. ``commit=False`` lets a caller batch."""
    if _reserved(reason):
        raise LedgerError("That reason is reserved for the chair's confirmation")
    row = _get(db, org_id, kind, record_id)
    column = _owner_column(type(row)).key
    previous = getattr(row, column)
    if previous == new_owner_id:
        return
    setattr(row, column, new_owner_id)
    _log(db, org_id, kind, record_id, actor_id=actor_id, from_status=row.status, to_status=row.status, reason=reason)
    if commit:
        db.commit()


def supersede(
    db: Session,
    org_id: str,
    old_id: str,
    new_id: str,
    *,
    actor_id: str | None = None,
    reason: str | None = None,
) -> RecordView:
    """Record that decision ``new_id`` replaces ``old_id``. Refuses cycles."""
    if _reserved(reason):
        raise LedgerError("That reason is reserved for the chair's confirmation")
    if old_id == new_id:
        raise LedgerError("A decision cannot supersede itself")
    kind = RecordKind.DECISION.value
    old = _get(db, org_id, kind, old_id)
    new = _get(db, org_id, kind, new_id)
    if old.status == DecisionStatus.SUPERSEDED.value:
        raise LedgerError("That decision is already superseded")
    if new.supersedes_id and new.supersedes_id != old_id:
        raise LedgerError("That decision already supersedes another one")

    # Walking back from `old` must not reach `new`, or the chain becomes a loop.
    seen: set[str] = set()
    cursor = old
    while cursor is not None and cursor.supersedes_id and cursor.id not in seen:
        seen.add(cursor.id)
        if cursor.supersedes_id == new_id:
            raise LedgerError("Superseding would create a cycle in the decision chain")
        cursor = db.query(Decision).filter(Decision.org_id == org_id, Decision.id == cursor.supersedes_id).first()

    previous = old.status
    new.supersedes_id = old.id
    old.status = DecisionStatus.SUPERSEDED.value
    db.add(
        DecisionEvent(
            decision_id=old.id,
            meeting_id=new.meeting_id,
            event_type=DecisionEventType.SUPERSEDED.value,
            actor_id=actor_id,
            notes=reason,
            payload={"superseded_by": new.id},
        )
    )
    _log(db, org_id, kind, old.id, actor_id=actor_id, from_status=previous, to_status=old.status, reason=reason)
    db.commit()
    return get_record(db, org_id, kind, old.id)


def add_dissent(
    db: Session,
    org_id: str,
    decision_id: str,
    speaker: str,
    position: str,
    *,
    segment_id: str | None = None,
) -> RecordView:
    """Append a dissenting opinion (osoboe mnenie) to a decision."""
    speaker, position = speaker.strip(), position.strip()
    if not speaker or not position:
        raise LedgerError("Dissent needs a speaker and a position")
    decision = _get(db, org_id, RecordKind.DECISION.value, decision_id)
    _check_segment(db, org_id, segment_id)
    # New list, not in-place append: a mutated JSON value is not flagged dirty.
    decision.dissent = [*(decision.dissent or []), {"speaker": speaker, "position": position, "segment_id": segment_id}]
    db.commit()
    return get_record(db, org_id, RecordKind.DECISION.value, decision_id)


def confirm_vague(db: Session, org_id: str, kind: str, record_id: str, *, actor_id: str | None = None) -> RecordView:
    """The chair accepts a flagged record as written; the flags stop showing and the event is chained."""
    view = get_record(db, org_id, kind, record_id)
    if not view.vague:
        raise LedgerError(f"{kind} has nothing to confirm")
    _log(
        db,
        org_id,
        kind,
        record_id,
        actor_id=actor_id,
        from_status=view.status,
        to_status=view.status,
        reason=VAGUE_CONFIRMED,
    )
    db.commit()
    return get_record(db, org_id, kind, record_id)


def mark_chair_confirmed(
    db: Session, org_id: str, kind: str, record_id: str, *, actor_id: str | None, detail: str | None = None
) -> None:
    """Chain a chair confirmation after any pending edits (flushed first, so seq and prev hash are right)."""
    db.flush()
    status = _get(db, org_id, kind, record_id).status
    reason = f"{CHAIR_CONFIRMED}: {detail}" if detail else CHAIR_CONFIRMED
    _log(db, org_id, kind, record_id, actor_id=actor_id, from_status=status, to_status=status, reason=reason)


def may_confirm_vague(db: Session, org_id: str, kind: str, record_id: str, name: str | None) -> bool:
    """The chair is a named reviewer of this meeting's minutes; a record outside a meeting has no chair."""
    meeting_id = _get(db, org_id, kind, record_id).meeting_id
    draft = approvals.latest(db, meeting_id) if meeting_id else None
    return bool(draft and name and name.strip().casefold() in {n.casefold() for n in draft.reviewers or []})
