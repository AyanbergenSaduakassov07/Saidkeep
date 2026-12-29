"""Cross-meeting memory: earlier commitments by the same person.

Reuses the existing ledger (``backend.meetings.ledger``). Never calls an LLM or
weak keyword retrieval. When invoked through ``scoped_session``
(``request_db``), every ORM query is automatically org-scoped and filtered by
meeting visibility; results are additionally whitelisted against the set of
earlier visible meetings in the same org.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy.orm import Session, selectinload

from ..database import Commitment, Meeting, User
from . import ledger
from .speakers import owner_display_name

logger = logging.getLogger(__name__)

MAX_PER_COMMITMENT = 3
MIN_OVERLAP_SCORE = 0.4
MIN_SHARED_TOKENS = 2

_PLACEHOLDER_LABEL_RE = re.compile(
    r"^(speaker|спикер|участник|гость|person|unknown|voice|mic|channel)[\s_-]*\d*$",
    re.IGNORECASE,
)

_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "will",
        "shall",
        "have",
        "has",
        "had",
        "not",
        "but",
        "are",
        "was",
        "were",
        "been",
        "our",
        "your",
        "their",
        "next",
        "before",
        "after",
        "into",
        "about",
        "что",
        "это",
        "для",
        "или",
        "как",
        "при",
        "про",
        "без",
        "над",
        "под",
        "мен",
        "пен",
        "бен",
        "және",
        "үшін",
        "туралы",
    }
)


@dataclass(frozen=True)
class PriorCommitmentMatch:
    """One earlier commitment by the same person linked to a current commitment."""

    record_id: str
    prior_id: str
    prior_kind: str
    prior_text: str
    prior_status: str
    prior_meeting_id: str
    prior_meeting_title: str | None
    prior_meeting_date: str | None
    days_ago: int | None
    owner_id: str | None
    owner_name: str | None
    evidence_id: str | None
    start_ms: int | None
    score: float
    source: Literal["retrieval", "ledger"]


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _meeting_when(meeting: Meeting) -> datetime | None:
    return _as_utc(meeting.actual_start or meeting.scheduled_start or meeting.created_at)


def _content_tokens(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall((text or "").lower()) if len(w) >= 3 and w not in _STOPWORDS}


def _overlap_score(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    shared = len(a & b)
    if shared < MIN_SHARED_TOKENS:
        return 0.0
    return shared / min(len(a), len(b))


def _same_person(
    current_owner_id: str | None,
    current_owner_name: str | None,
    prior_owner_id: str | None,
    prior_owner_name: str | None,
) -> bool:
    if current_owner_id:
        return prior_owner_id == current_owner_id
    if current_owner_name and prior_owner_name:
        return current_owner_name.strip().casefold() == prior_owner_name.strip().casefold()
    return False


def _is_placeholder_label(label: str | None) -> bool:
    if not label or not label.strip():
        return True
    return bool(_PLACEHOLDER_LABEL_RE.match(label.strip()))


def _speaker_names_for_commitments(
    db: Session, org_id: str, record_ids: list[str]
) -> dict[str, tuple[str | None, str | None, str | None]]:
    """Map commitment id -> (committer_id, display_name, matchable_name).

    ``matchable_name`` is suppressed for unconfirmed placeholder labels like
    ``Speaker 1`` or ``SPEAKER_00`` so different people are never merged by
    a diarizer's generic label.
    """
    if not record_ids:
        return {}
    users = {u.id: u for u in db.query(User).filter(User.org_id == org_id).all()}
    rows = (
        db.query(Commitment)
        .options(selectinload(Commitment.evidence))
        .filter(Commitment.org_id == org_id, Commitment.id.in_(record_ids))
        .all()
    )
    out: dict[str, tuple[str | None, str | None, str | None]] = {}
    for row in rows:
        owner = users.get(row.committer_id) if row.committer_id else None
        display = owner_display_name(row.evidence, owner)
        speaker = row.evidence.owner_speaker if row.evidence is not None else None
        is_confirmed = bool(speaker.is_confirmed) if speaker is not None else owner is not None
        matchable = display if (display and (is_confirmed or not _is_placeholder_label(display))) else None
        out[row.id] = (row.committer_id, display, matchable)
    return out


def _load_context(
    db: Session, org_id: str, meeting_id: str
) -> tuple[Meeting | None, datetime | None, list[ledger.RecordView], dict[str, Meeting], dict[str, ledger.RecordView], dict[str, tuple[str | None, str | None]]]:
    meeting = db.query(Meeting).filter(Meeting.org_id == org_id, Meeting.id == meeting_id).first()
    if meeting is None:
        return None, None, [], {}, {}, {}

    current_when = _meeting_when(meeting)
    current_items = ledger.list_records(db, org_id, kinds=("commitment",), meeting_id=meeting_id)
    if not current_items or current_when is None:
        return meeting, current_when, current_items, {}, {}, {}

    earlier_meetings: dict[str, Meeting] = {}
    for candidate in db.query(Meeting).filter(Meeting.org_id == org_id, Meeting.id != meeting_id).all():
        when = _meeting_when(candidate)
        if when is not None and when < current_when:
            earlier_meetings[candidate.id] = candidate
    if not earlier_meetings:
        return meeting, current_when, current_items, {}, {}, {}

    all_commitments = ledger.list_records(db, org_id, kinds=("commitment",), limit=ledger.MAX_LIMIT)
    prior_by_id = {
        rec.id: rec
        for rec in all_commitments
        if rec.meeting_id in earlier_meetings and rec.id not in {c.id for c in current_items}
    }
    if not prior_by_id:
        return meeting, current_when, current_items, earlier_meetings, {}, {}

    all_ids = [c.id for c in current_items] + list(prior_by_id.keys())
    owners = _speaker_names_for_commitments(db, org_id, all_ids)
    return meeting, current_when, current_items, earlier_meetings, prior_by_id, owners


def _build_matches(
    current: ledger.RecordView,
    current_when: datetime,
    current_owner: tuple[str | None, str | None, str | None],
    earlier_meetings: dict[str, Meeting],
    prior_by_id: dict[str, ledger.RecordView],
    owners: dict[str, tuple[str | None, str | None, str | None]],
    *,
    max_per_item: int,
) -> list[PriorCommitmentMatch]:
    current_owner_id, _current_display, current_match_name = current_owner
    if not current_owner_id and not current_match_name:
        return []

    current_tokens = _content_tokens(current.text)
    scored: list[PriorCommitmentMatch] = []

    for prior_id, prior in prior_by_id.items():
        if prior.meeting_id not in earlier_meetings:
            continue
        prior_owner_id, prior_display, prior_match_name = owners.get(
            prior_id, (prior.owner_id, prior.owner_name, None)
        )
        if not _same_person(current_owner_id, current_match_name, prior_owner_id, prior_match_name):
            continue

        overlap = _overlap_score(current_tokens, _content_tokens(prior.text))
        if overlap < MIN_OVERLAP_SCORE:
            continue

        prior_meeting = earlier_meetings[prior.meeting_id]
        prior_when = _meeting_when(prior_meeting)
        days_ago = max(0, (current_when.date() - prior_when.date()).days) if prior_when else None

        scored.append(
            PriorCommitmentMatch(
                record_id=current.id,
                prior_id=prior.id,
                prior_kind=prior.kind,
                prior_text=prior.text,
                prior_status=prior.status,
                prior_meeting_id=prior.meeting_id,
                prior_meeting_title=prior.meeting_title or prior_meeting.title,
                prior_meeting_date=prior_when.isoformat() if prior_when else None,
                days_ago=days_ago,
                owner_id=prior_owner_id,
                owner_name=prior_display or prior.owner_name,
                evidence_id=prior.evidence_id,
                start_ms=prior.start_ms,
                score=round(overlap, 4),
                source="ledger",
            )
        )

    scored.sort(key=lambda m: (m.score, m.prior_meeting_date or ""), reverse=True)
    return scored[:max_per_item]


def find_prior_commitments_sync(
    db: Session,
    org_id: str,
    meeting_id: str,
    *,
    max_per_item: int = MAX_PER_COMMITMENT,
) -> dict[str, list[PriorCommitmentMatch]]:
    """Rank earlier visible commitments by the same person using token overlap."""
    meeting, current_when, current_items, earlier_meetings, prior_by_id, owners = _load_context(
        db, org_id, meeting_id
    )
    if meeting is None or current_when is None or not prior_by_id:
        return {}

    results: dict[str, list[PriorCommitmentMatch]] = {}
    for current in current_items:
        matches = _build_matches(
            current,
            current_when,
            owners.get(current.id, (current.owner_id, current.owner_name, None)),
            earlier_meetings,
            prior_by_id,
            owners,
            max_per_item=max_per_item,
        )
        if matches:
            results[current.id] = matches
    return results


async def find_prior_commitments(
    db: Session,
    org_id: str,
    meeting_id: str,
    *,
    max_per_item: int = MAX_PER_COMMITMENT,
) -> dict[str, list[PriorCommitmentMatch]]:
    """Async wrapper over ``find_prior_commitments_sync``."""
    return find_prior_commitments_sync(db, org_id, meeting_id, max_per_item=max_per_item)
