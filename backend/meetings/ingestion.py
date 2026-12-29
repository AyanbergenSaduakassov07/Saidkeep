"""Meeting ingestion: audio in, attributed transcript out.

Runs detached from the request that triggered it, so it owns its own database
session — the request's session is closed long before this finishes.

Failure policy, which is most of what this module is:

- Transcription failing fails the meeting.  Without text there is nothing.
- Diarization failing does **not**.  Losing speaker labels degrades the
  result; discarding a transcript that cost real money and minutes to produce
  because the diarizer was down would be worse than serving it unattributed.
- Segmentation failing does not either, for the same reason — topics are
  derived data and can be recomputed later.
- Any unexpected exception still lands the meeting in ``failed`` with the
  reason recorded.  A meeting stuck in ``processing`` forever is the one
  outcome with no recovery path from the UI.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from sqlalchemy.orm import Session

from .. import config
from ..database import Meeting, MeetingSource, MeetingStatus, Speaker, TranscriptSegment
from ..database.models import SegmentTranslation
from ..transcription import TranscriptionProvider, get_transcription_provider
from ..transcription.base import DiarizationResult, TranscriptionResult, merge_diarization
from ..transcription.diarization import get_diarizer
from ..transcription.postprocess import postprocess_text
from . import job_claims

logger = logging.getLogger(__name__)

MAX_ERROR_LENGTH = 1000

# asyncio holds only a weak reference to a bare task, so a task nobody keeps
# can be garbage-collected mid-flight. Holding them here until they finish is
# what backend/services/task_queue.py did before it was stripped.
_background_tasks: set[asyncio.Task] = set()

# Concurrency ceiling for transcription. Without it, N uploads start N
# transcriptions at once: N times the third-party spend in the same instant,
# and enough event-loop pressure to make the API unresponsive while it happens.
# Queued meetings still run, just one after another.
MAX_CONCURRENT_PROCESSING = int(os.environ.get("SAIDKEEP_MAX_CONCURRENT_PROCESSING", "2"))

_processing_slots: asyncio.Semaphore | None = None


def _slots() -> asyncio.Semaphore:
    """Created lazily so the semaphore binds to the running loop, not import time."""
    global _processing_slots
    if _processing_slots is None:
        _processing_slots = asyncio.Semaphore(MAX_CONCURRENT_PROCESSING)
    return _processing_slots


async def run_meeting_job(meeting_id: str) -> None:
    """Do whatever the meeting's status says is left, so a repeated or resumed job is safe.

    Holds the meeting's claim, so the status is read only after any other runner has finished.
    """
    async with job_claims.meeting_claim(meeting_id):
        await _run_remaining(meeting_id)


async def _run_remaining(meeting_id: str) -> None:
    from ..database import new_session

    with new_session() as db:
        status = db.query(Meeting.status).filter(Meeting.id == meeting_id).scalar()

    if status == MeetingStatus.ANALYZING.value:
        # The transcript is saved; transcribing again would cost money and replace it.
        await _try_segment(meeting_id)
        await _try_extract(meeting_id)
    elif status in (MeetingStatus.PROCESSING.value, None):  # None: process_meeting logs the missing row
        await process_meeting(meeting_id)
    else:
        logger.info("Nothing left to do for meeting %s (%s)", meeting_id, status)


async def dispatch(meeting_id: str) -> None:
    """Queue the job on Redis when configured, otherwise run it here when a slot frees."""
    from . import jobs  # here so that ``python -m backend.meetings.jobs`` imports it only once

    if jobs.redis_url():
        try:
            await jobs.enqueue(meeting_id)
            return
        except Exception:
            logger.exception("Job queue unavailable; running meeting %s in the API process", meeting_id)
    async with _slots():
        await run_meeting_job(meeting_id)


def store_imported_transcript(db: Session, meeting: Meeting, result: TranscriptionResult) -> None:
    """Persist a transcript that arrived as text; ``process_meeting`` then only analyzes it."""
    _write_transcript(db, meeting, result)
    meeting.status = MeetingStatus.ANALYZING.value
    meeting.audio_duration_seconds = _duration_seconds(result)


def schedule_processing(meeting_id: str) -> None:
    """Hand a meeting off to the background and return immediately.

    Called from the upload route, which must not block on transcription. The
    meeting waits for a processing slot or a queue worker.
    """
    task = asyncio.create_task(dispatch(meeting_id))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


def resume_interrupted() -> int:
    """Re-queue meetings a restart left mid-pipeline; they would otherwise spin forever.

    In-process tasks die with the process, so nothing else would finish them. A meeting still
    ``processing`` is transcribed from the stored audio; an ``analyzing`` one keeps its transcript.
    """
    from ..database import new_session

    db: Session = new_session()
    try:
        stuck = [
            meeting_id
            for (meeting_id,) in db.query(Meeting.id).filter(
                Meeting.status.in_([MeetingStatus.PROCESSING.value, MeetingStatus.ANALYZING.value]),
                # Live meetings have no batch transcript to redo; live.session recovers them.
                Meeting.source != MeetingSource.LIVE.value,
            )
        ]
    finally:
        db.close()
    for meeting_id in stuck:
        logger.info("Resuming meeting %s interrupted by a restart", meeting_id)
        schedule_processing(meeting_id)
    return len(stuck)


async def process_meeting(
    meeting_id: str,
    *,
    provider: TranscriptionProvider | None = None,
    run_segmentation: bool = True,
) -> None:
    """Transcribe, diarize, and persist the transcript for one meeting.

    Never raises: the outcome is recorded on the meeting row instead, because
    the only caller is a background task with nowhere to report an exception.
    """
    from ..database import new_session

    provider = provider or get_transcription_provider()
    db: Session = new_session()

    try:
        meeting = db.query(Meeting).filter(Meeting.id == meeting_id).first()
        if meeting is None:
            logger.warning("Ingestion skipped: meeting %s no longer exists", meeting_id)
            return

        # An imported transcript has segments and no recording: nothing to transcribe, only analyze.
        imported = (
            meeting.recording_path is None
            and db.query(TranscriptSegment.id).filter_by(meeting_id=meeting_id).first() is not None
        )
        audio_path = None if imported else config.resolve_storage_path(meeting.recording_path)
        if not imported and audio_path is None:
            _mark_failed(db, meeting, "Meeting has no recording to process.")
            return

        if not imported:
            await _transcribe_recording(db, meeting, provider, audio_path, run_segmentation)

    except Exception as exc:
        logger.exception("Ingestion failed for meeting %s", meeting_id)
        db.rollback()
        meeting = db.query(Meeting).filter(Meeting.id == meeting_id).first()
        if meeting is not None:
            _mark_failed(db, meeting, str(exc))
        return
    finally:
        db.close()

    if run_segmentation:
        await _try_segment(meeting_id)
        await _try_extract(meeting_id)


async def _transcribe_recording(
    db: Session, meeting: Meeting, provider: TranscriptionProvider, audio_path: Path, run_segmentation: bool
) -> None:
    meeting.status = MeetingStatus.PROCESSING.value
    meeting.processing_error = None
    db.commit()

    from . import glossary

    result = await provider.transcribe(
        audio_path, language=meeting.language, prompt=glossary.asr_prompt(db, meeting.org_id)
    )
    diarization = await _try_diarize(provider, audio_path)
    if diarization is not None:
        merge_diarization(result, diarization)

    local_diarization = False
    if result.segments and not any(segment.speaker_label for segment in result.segments):
        try:
            local = await get_diarizer().diarize(audio_path)
            merge_diarization(result, local)
            local_diarization = bool(local.turns)
        except Exception as exc:
            logger.warning("Local diarization failed, keeping the transcript (%s)", type(exc).__name__)

    _write_transcript(db, meeting, result, number_speakers=local_diarization)

    # The transcript is readable now, but an empty report must not look final while the LLM runs.
    meeting.status = (MeetingStatus.ANALYZING if run_segmentation else MeetingStatus.COMPLETED).value
    meeting.audio_duration_seconds = _duration_seconds(result)
    meeting.language = result.language or meeting.language
    meeting.processing_error = None
    db.commit()

    logger.info(
        "Ingested meeting %s: %d segments, %d speakers",
        meeting.id,
        len(result.segments),
        len({s.speaker_label for s in result.segments if s.speaker_label}),
    )


async def _try_diarize(provider: TranscriptionProvider, audio_path: Path) -> DiarizationResult | None:
    """Diarize if the provider can, returning None instead of raising."""
    if not provider.config.supports_diarization:
        return None
    try:
        return await provider.diarize(audio_path)
    except Exception as exc:
        logger.warning("Diarization failed, continuing without speaker labels: %s", exc)
        return None


async def _try_extract(meeting_id: str) -> None:
    """Extract decisions/actions/risks/commitments, swallowing failures.

    Best-effort for the same reason as segmentation: a transcript that exists
    is worth serving even when the extraction provider is down or
    uncredentialed. The meeting stays ``completed``; the intelligence endpoint
    simply returns fewer items until it is re-run.
    """
    from . import intelligence

    try:
        report = await intelligence.extract_meeting_intelligence(meeting_id)
        logger.info("Extracted %d intelligence item(s) for meeting %s", report.total, meeting_id)
        problems = report.errors
    except Exception as exc:
        logger.warning("Intelligence extraction skipped for meeting %s: %s", meeting_id, exc)
        problems = [str(exc)]
    # Without this, a meeting whose extractors all failed reads as "no decisions were made".
    _record_extraction_problems(meeting_id, problems)


def _summarize_problems(problems: list[str]) -> str | None:
    """Collapse "<kind> extraction failed: <cause>" lines that share a cause into one sentence."""
    if not problems:
        return None
    kinds_by_cause: dict[str, list[str]] = {}
    for problem in problems:
        head, sep, cause = problem.partition(" extraction failed: ")
        kinds_by_cause.setdefault(cause if sep else problem, []).append(head if sep else "")
    parts = [
        f"{', '.join(k for k in kinds if k)} not extracted: {cause}" if any(kinds) else cause
        for cause, kinds in kinds_by_cause.items()
    ]
    return ("Extraction incomplete. " + " ".join(parts))[:MAX_ERROR_LENGTH]


def _record_extraction_problems(meeting_id: str, problems: list[str]) -> None:
    """Mark extraction finished, storing why it was incomplete; the status becomes ``completed``."""
    from ..database import new_session

    db: Session = new_session()
    try:
        meeting = db.query(Meeting).filter(Meeting.id == meeting_id).first()
        if meeting is None:
            return
        meeting.processing_error = _summarize_problems(problems)
        meeting.status = MeetingStatus.COMPLETED.value
        db.commit()
    finally:
        db.close()


async def _try_segment(meeting_id: str) -> None:
    """Derive topics, swallowing failures — they are recomputable."""
    from . import segmentation

    try:
        topics = await segmentation.segment_meeting(meeting_id)
        logger.info("Segmented meeting %s into %d topic(s)", meeting_id, len(topics))
    except Exception as exc:
        logger.warning("Topic segmentation skipped for meeting %s: %s", meeting_id, exc)


def _duration_seconds(result: TranscriptionResult) -> float | None:
    """Prefer the provider's duration; fall back to the last segment's end."""
    if result.duration_seconds is not None:
        return float(result.duration_seconds)
    if result.segments:
        return max(segment.end_ms for segment in result.segments) / 1000
    return None


def _write_transcript(
    db: Session, meeting: Meeting, result: TranscriptionResult, *, number_speakers: bool = False
) -> None:
    """Replace the meeting's transcript with ``result``.

    Reprocessing is a supported operation (a better model, a fixed diarizer),
    so this clears prior rows rather than appending to them. Segments go
    before speakers because segments reference them.
    """
    segment_ids = db.query(TranscriptSegment.id).filter_by(meeting_id=meeting.id)
    db.query(SegmentTranslation).filter(SegmentTranslation.segment_id.in_(segment_ids.scalar_subquery())).delete(
        synchronize_session=False
    )
    db.query(TranscriptSegment).filter_by(meeting_id=meeting.id).delete(synchronize_session=False)
    db.query(Speaker).filter_by(meeting_id=meeting.id).delete(synchronize_session=False)
    db.flush()

    speakers = _create_speakers(db, meeting, result, number_speakers=number_speakers)

    for sequence, segment in enumerate(result.segments):
        speaker = speakers.get(segment.speaker_label) if segment.speaker_label else None
        # Providers that report only a file-level language leave the segment tag empty.
        language = segment.language or result.language
        db.add(
            TranscriptSegment(
                meeting_id=meeting.id,
                speaker_id=speaker.id if speaker else None,
                sequence=sequence,
                start_ms=segment.start_ms,
                end_ms=segment.end_ms,
                text=postprocess_text(segment.text, language),
                confidence=segment.confidence,
                language=language,
            )
        )

    db.flush()


def _create_speakers(
    db: Session, meeting: Meeting, result: TranscriptionResult, *, number_speakers: bool
) -> dict[str, Speaker]:
    """Create one ``Speaker`` per distinct label, with talk time and word counts.

    Labels come from the segments rather than the diarization turns: a turn
    that overlapped no segment attributes no speech, and a speaker row with
    zero segments is noise in the UI.
    """
    speakers: dict[str, Speaker] = {}
    labels = list(
        dict.fromkeys(s.speaker_label for s in sorted(result.segments, key=lambda s: s.start_ms) if s.speaker_label)
    )
    attendees = meeting.attendee_names or []
    # shortcut: only map rosters supplied in speaking order with matching counts, upgrade when identity matching lands
    if attendees and len(attendees) == len(labels):
        display_labels = dict(zip(labels, attendees, strict=True))
    elif number_speakers:
        display_labels = {label: f"Speaker {index}" for index, label in enumerate(labels, start=1)}
    else:
        display_labels = {}

    for segment in result.segments:
        label = segment.speaker_label
        if not label:
            continue
        if label not in speakers:
            speaker = Speaker(
                meeting_id=meeting.id,
                display_label=display_labels.get(label, label),
                talk_time_seconds=0.0,
                word_count=0,
            )
            db.add(speaker)
            speakers[label] = speaker
        speakers[label].talk_time_seconds += max(0, segment.end_ms - segment.start_ms) / 1000
        speakers[label].word_count += len(segment.text.split())

    if speakers:
        db.flush()  # assign ids before segments reference them
    return speakers


def _mark_failed(db: Session, meeting: Meeting, reason: str) -> None:
    """Record a terminal failure on the meeting."""
    meeting.status = MeetingStatus.FAILED.value
    meeting.processing_error = reason
    db.commit()
    logger.error("Meeting %s failed: %s", meeting.id, reason)
