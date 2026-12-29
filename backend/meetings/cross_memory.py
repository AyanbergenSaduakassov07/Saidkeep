"""Cross-meeting memory: earlier commitments by the same person.

Reuses the existing ledger (``backend.meetings.ledger``) and corpus retrieval
(``backend.memory.retrieval.search_corpus``). Never creates a new store or
calls an LLM. When invoked through ``scoped_session`` (``request_db``), every
ORM query and ``search_corpus`` call is automatically org-scoped and filtered
by meeting visibility; results are additionally whitelisted against the set of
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
from ..memory import search_corpus
from . import ledger
from .speakers import owner_display_name

logger = logging.getLogger(__name__)

MAX_PER_COMMITMENT = 3
MIN_RETRIEVAL_SCORE = 0.35
MIN_OVERLAP_SCORE = 0.4
MIN_SHARED_TOKENS = 2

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


def _speaker_names_for_commitments(
    db: Session, org_id: str, record_ids: list[str]
) -> dict[str, tuple[str | None, str | None]]:
    """Map commitment id -> (committer_id, display_name using Evidence.owner_speaker fallback)."""
    if not record_ids:
        return {}
    users = {u.id: u for u in db.query(User).filter(User.org_id == org_id).all()}
    rows = (
        db.query(Commitment)
        .options(selectinload(Commitment.evidence))
        .filter(Commitment.org_id == org_id, Commitment.id.in_(record_ids))
        .all()
    )
    out: dict[str, tuple[str | None, str | None]] = {}
    for row in rows:
        owner = users.get(row.committer_id) if row.committer_id else None
        out[row.id] = (row.committer_id, owner_display_name(row.evidence, owner))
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
    current_owner: tuple[str | None, str | None],
    earlier_meetings: dict[str, Meeting],
    prior_by_id: dict[str, ledger.RecordView],
    owners: dict[str, tuple[str | None, str | None]],
    retrieval_scores: dict[str, float],
    *,
    max_per_item: int,
) -> list[PriorCommitmentMatch]:
    current_owner_id, current_owner_name = current_owner
    if not current_owner_id and not current_owner_name:
        return []

    current_tokens = _content_tokens(current.text)
    scored: list[PriorCommitmentMatch] = []

    for prior_id, prior in prior_by_id.items():
        if prior.meeting_id not in earlier_meetings:
            continue
        prior_owner_id, prior_owner_name = owners.get(prior_id, (prior.owner_id, prior.owner_name))
        if not _same_person(current_owner_id, current_owner_name, prior_owner_id, prior_owner_name):
            continue

        ret_score = retrieval_scores.get(prior_id)
        overlap = _overlap_score(current_tokens, _content_tokens(prior.text))

        if ret_score is not None and ret_score >= MIN_RETRIEVAL_SCORE:
            score = max(ret_score, overlap)
            source: Literal["retrieval", "ledger"] = "retrieval"
        elif overlap >= MIN_OVERLAP_SCORE:
            score = overlap
            source = "ledger"
        else:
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
                owner_name=prior_owner_name or prior.owner_name,
                evidence_id=prior.evidence_id,
                start_ms=prior.start_ms,
                score=round(score, 4),
                source=source,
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
    """Synchronous ledger-based lookup (no event loop / no index required)."""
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
            owners.get(current.id, (current.owner_id, current.owner_name)),
            earlier_meetings,
            prior_by_id,
            owners,
            {},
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
    """Find earlier visible commitments by the same person using retrieval + ledger."""
    meeting, current_when, current_items, earlier_meetings, prior_by_id, owners = _load_context(
        db, org_id, meeting_id
    )
    if meeting is None or current_when is None or not prior_by_id:
        return {}

    results: dict[str, list[PriorCommitmentMatch]] = {}
    for current in current_items:
        current_owner = owners.get(current.id, (current.owner_id, current.owner_name))
        if not current_owner[0] and not current_owner[1]:
            continue

        retrieval_scores: dict[str, float] = {}
        try:
            hits = await search_corpus(
                current.text,
                org_id=org_id,
                record_types=("commitment",),
                limit=12,
                min_score=MIN_RETRIEVAL_SCORE,
                mode="keyword",
                db=db,
            )
            for hit in hits:
                # Whitelist against earlier visible meetings in this org.
                if hit.meeting_id in earlier_meetings and hit.record_id in prior_by_id:
                    retrieval_scores[hit.record_id] = max(retrieval_scores.get(hit.record_id, 0.0), hit.score)
        except Exception as exc:
            logger.warning("Cross-meeting retrieval unavailable for %s: %s", current.id, exc)

        matches = _build_matches(
            current,
            current_when,
            current_owner,
            earlier_meetings,
            prior_by_id,
            owners,
            retrieval_scores,
            max_per_item=max_per_item,
        )
        if matches:
            results[current.id] = matches
    return results
