"""Read, write and clear one user's conversation with the meeting copilot.

Only a session bound to an actor (``scoped_session``) has a conversation;
background jobs and evals ask one-off questions.
"""

from __future__ import annotations

import logging

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import CopilotTurn, Meeting, OffRecordGap, TranscriptSegment
from . import consent

logger = logging.getLogger(__name__)

# A panel reload shows this many turns at most; the model sees far fewer.
MAX_LISTED_TURNS = 100


class ThreadHeldError(RuntimeError):
    """The meeting is on legal hold, so nothing about it is deleted on request."""


def _mine(db: Session, meeting_id: str):
    actor = db.info["actor"]
    return db.query(CopilotTurn).filter(
        CopilotTurn.org_id == actor.org_id,
        CopilotTurn.meeting_id == meeting_id,
        CopilotTurn.user_id == actor.user_id,  # ``== None`` compiles to IS NULL
    )


def list_turns(db: Session, meeting_id: str, limit: int = MAX_LISTED_TURNS) -> list[CopilotTurn]:
    """The newest ``limit`` turns, oldest first, minus any that touch off-the-record speech."""
    if "actor" not in db.info:
        return []
    turns = _mine(db, meeting_id).order_by(CopilotTurn.created_at.desc()).limit(limit).all()[::-1]
    kept = {segment.id for segment in cited_segments(db, meeting_id, turns)}
    everything = {segment_id for turn in turns for segment_id in turn.segment_ids}
    return [turn for turn in turns if not (everything - kept).intersection(turn.segment_ids)]


def cited_segments(db: Session, meeting_id: str, turns: list[CopilotTurn]) -> list[TranscriptSegment]:
    """The segments these turns cite that still exist and are on the record."""
    ids = {segment_id for turn in turns for segment_id in turn.segment_ids}
    if not ids:
        return []
    segments = (
        db.query(TranscriptSegment)
        .filter(TranscriptSegment.meeting_id == meeting_id, TranscriptSegment.id.in_(ids))
        .order_by(TranscriptSegment.sequence)
        .all()
    )
    return consent.drop_gapped(db, meeting_id, segments)


def gap_spans(db: Session, meeting_id: str) -> set[tuple[str, float, float]]:
    """The off-the-record gaps as they stand; a live gap widens in place, so ids alone are not enough."""
    rows = db.query(OffRecordGap.id, OffRecordGap.start_s, OffRecordGap.end_s).filter_by(meeting_id=meeting_id)
    return {tuple(row) for row in rows}


def record_turn(
    db: Session,
    meeting_id: str,
    *,
    question: str,
    answer: str,
    segment_ids: list[str],
    not_discussed: bool,
    unsupported: bool,
    gaps_before: set[tuple[str, float, float]],
) -> None:
    """Save the turn, unless the off-the-record gaps changed while it was being answered."""
    actor = db.info.get("actor")
    if actor is None:
        return
    db.add(
        CopilotTurn(
            org_id=actor.org_id,
            meeting_id=meeting_id,
            user_id=actor.user_id,
            question=question,
            answer=answer,
            segment_ids=segment_ids,
            not_discussed=not_discussed,
            unsupported=unsupported,
        )
    )
    try:
        db.flush()  # takes the write lock: no gap can be committed between this check and our commit
        if gap_spans(db, meeting_id) != gaps_before:
            db.rollback()
            logger.info("Copilot turn for meeting %s not saved: it went off the record meanwhile", meeting_id)
            return
        db.commit()
    except IntegrityError:  # the meeting or user was deleted while the model was answering
        db.rollback()
        logger.warning("Copilot turn for meeting %s not saved: its meeting or user is gone", meeting_id)


def clear_turns(db: Session, meeting_id: str) -> None:
    if db.get(Meeting, meeting_id).legal_hold_at is not None:
        raise ThreadHeldError("legal_hold")
    _mine(db, meeting_id).delete(synchronize_session=False)
    db.commit()
