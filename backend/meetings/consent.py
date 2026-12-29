# ruff: noqa: RUF001
"""Consent engine: per-jurisdiction notice text, consent log, and off-the-record gaps."""

from __future__ import annotations

import math
import re

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..database import (
    ConsentRecord,
    CopilotTurn,
    Evidence,
    EvidenceCitation,
    OffRecordGap,
    RecordEvent,
    TranscriptSegment,
)

JURISDICTIONS = ("KZ", "RU", "EU", "US", "default")
LANGS = ("en", "ru", "kk")
NOTICE_VERSION = "v1"
MAX_COMMAND_WORDS = 6  # a command is a short utterance; a long sentence that mentions it is not one
MAX_EXTRA_WORDS = 3  # words around the phrase ("please", "let's go"); more means it is part of a sentence

_NOTICES: dict[str, dict[str, str]] = {
    "KZ": {
        "en": "This meeting is recorded and transcribed. Under the Law of Kazakhstan on Personal Data, your voice is processed only with your consent.",
        "ru": "Эта встреча записывается и расшифровывается. По закону Республики Казахстан о персональных данных ваш голос обрабатывается только с вашего согласия.",
        "kk": "Бұл кездесу жазылады және мәтінге айналдырылады. Қазақстанның дербес деректер туралы заңына сәйкес даусыңыз тек сіздің келісіміңізбен өңделеді.",
    },
    "RU": {
        "en": "This meeting is recorded and transcribed. Under Russian Federal Law 152-FZ, your voice is processed only with your written or explicit consent.",
        "ru": "Эта встреча записывается и расшифровывается. В соответствии с ФЗ-152 ваш голос обрабатывается только с вашего явного согласия.",
        "kk": "Бұл кездесу жазылады және мәтінге айналдырылады. РФ-тың 152-ФЗ заңына сәйкес даусыңыз тек сіздің нақты келісіміңізбен өңделеді.",
    },
    "EU": {
        "en": "This meeting is recorded and transcribed. Under the GDPR we process your voice on the basis of your consent, which you may withdraw at any time.",
        "ru": "Эта встреча записывается и расшифровывается. Согласно GDPR мы обрабатываем ваш голос на основании вашего согласия, которое можно отозвать в любой момент.",
        "kk": "Бұл кездесу жазылады және мәтінге айналдырылады. GDPR бойынша даусыңыз сіздің келісіміңіз негізінде өңделеді, оны кез келген уақытта қайтарып алуға болады.",
    },
    "US": {
        "en": "This meeting is recorded and transcribed. Some US states require every participant to consent to recording; by staying you agree.",
        "ru": "Эта встреча записывается и расшифровывается. В ряде штатов США требуется согласие всех участников на запись; оставаясь, вы соглашаетесь.",
        "kk": "Бұл кездесу жазылады және мәтінге айналдырылады. АҚШ-тың кейбір штаттарында жазуға барлық қатысушылардың келісімі қажет; қалсаңыз, келісесіз.",
    },
    "default": {
        "en": "This meeting is recorded and transcribed. By taking part you consent to this.",
        "ru": "Эта встреча записывается и расшифровывается. Участвуя, вы соглашаетесь с этим.",
        "kk": "Бұл кездесу жазылады және мәтінге айналдырылады. Қатысу арқылы сіз осымен келісесіз.",
    },
}

_VERSIONS = frozenset(f"{NOTICE_VERSION}-{j}" for j in JURISDICTIONS)

_OFF_RECORD = {
    "en": ("off the record", "stop recording", "don't record"),
    "ru": ("не записывать", "не записывай", "без записи", "стоп запись", "не для записи"),
    "kk": ("жазбаңыз", "жазба жоқ", "жазуды тоқтат", "жазба болмасын"),
}

_RESUME = {
    "en": ("back on the record",),
    "ru": ("снова записываем", "продолжаем запись", "запись продолжена"),
    "kk": ("жазуды жалғастырамыз",),
}

MARKER_OFF_RECORD = {"en": "— off the record —", "ru": "— не для записи —", "kk": "— жазбадан тыс —"}
MARKER_RESUME = {"en": "— back on the record —", "ru": "— запись продолжена —", "kk": "— жазба жалғасты —"}


class ConsentError(ValueError):
    """The request is not a valid consent record or gap."""


def notice_text(jurisdiction: str | None, lang: str | None) -> dict[str, str]:
    """Notice for a jurisdiction (unknown falls back to default) in lang (unknown falls back to en)."""
    key = (jurisdiction or "").upper() if (jurisdiction or "").upper() in _NOTICES else "default"
    code = lang if lang in LANGS else "en"
    return {"jurisdiction": key, "lang": code, "version": f"{NOTICE_VERSION}-{key}", "text": _NOTICES[key][code]}


def record_consent(
    db: Session,
    *,
    org_id: str,
    meeting_id: str,
    notice_version: str,
    granted: bool,
    recorded_by: str | None = None,
    user_id: str | None = None,
    participant_name: str | None = None,
    participant_email: str | None = None,
) -> ConsentRecord:
    if not (user_id or (participant_name or "").strip() or (participant_email or "").strip()):
        raise ConsentError("Name, email or user is required to record consent")
    if notice_version not in _VERSIONS:
        raise ConsentError("Unknown notice version")
    row = ConsentRecord(
        org_id=org_id,
        recorded_by=recorded_by,
        meeting_id=meeting_id,
        user_id=user_id,
        participant_name=(participant_name or "").strip() or None,
        participant_email=(participant_email or "").strip() or None,
        notice_version=notice_version,
        granted=granted,
    )
    db.add(row)
    db.commit()
    return row


def list_consents(db: Session, meeting_id: str, org_id: str) -> list[ConsentRecord]:
    return (
        db.query(ConsentRecord).filter_by(meeting_id=meeting_id, org_id=org_id).order_by(ConsentRecord.created_at).all()
    )


def add_gap(
    db: Session,
    *,
    org_id: str,
    meeting_id: str,
    start_s: float,
    end_s: float,
    reason: str | None,
    created_by: str | None,
) -> OffRecordGap:
    if not (math.isfinite(start_s) and math.isfinite(end_s)) or start_s < 0 or end_s <= start_s:
        raise ConsentError("A gap needs 0 <= start_s < end_s")
    row = OffRecordGap(
        org_id=org_id, meeting_id=meeting_id, start_s=start_s, end_s=end_s, reason=reason, created_by=created_by
    )
    db.add(row)
    db.flush()
    purge_extracted(db, row)
    db.commit()
    return row


def list_gaps(db: Session, meeting_id: str, org_id: str) -> list[OffRecordGap]:
    return db.query(OffRecordGap).filter_by(meeting_id=meeting_id, org_id=org_id).order_by(OffRecordGap.start_s).all()


def in_gap(db: Session, meeting_id: str, t: float) -> bool:
    """True when second ``t`` falls inside an off-the-record gap of the meeting."""
    return (
        db.query(OffRecordGap)
        .filter(OffRecordGap.meeting_id == meeting_id, OffRecordGap.start_s <= t, OffRecordGap.end_s > t)
        .first()
        is not None
    )


def overlaps(gaps: list[OffRecordGap], segment: TranscriptSegment) -> bool:
    return any(segment.start_ms < g.end_s * 1000 and segment.end_ms > g.start_s * 1000 for g in gaps)


def drop_gapped(db: Session, meeting_id: str, segments: list[TranscriptSegment]) -> list[TranscriptSegment]:
    """Segments that do not overlap any off-the-record gap."""
    gaps = db.query(OffRecordGap).filter_by(meeting_id=meeting_id).all()
    return [s for s in segments if not overlaps(gaps, s)] if gaps else segments


def purge_extracted(db: Session, gap: OffRecordGap) -> int:
    """Delete records already extracted from segments inside ``gap`` (with evidence and history).

    An item citing a gapped segment goes even if it also cites others: it is partly off-record material.
    """
    from .ledger import RECORD_MODELS

    segments = db.query(TranscriptSegment).filter_by(meeting_id=gap.meeting_id).all()
    segment_ids = [s.id for s in segments if overlaps([gap], s)]
    if not segment_ids:
        return 0
    # A copilot turn citing gapped speech goes; so does one citing nothing, which cannot be ruled out.
    # Core statements on purpose: the scope policy would limit ORM ones to the acting user's own turns.
    turns = CopilotTurn.__table__
    in_meeting = (turns.c.org_id == gap.org_id, turns.c.meeting_id == gap.meeting_id)
    for turn in db.execute(select(turns.c.id, turns.c.segment_ids).where(*in_meeting)).all():
        if not turn.segment_ids or set(segment_ids).intersection(turn.segment_ids):
            db.execute(delete(turns).where(turns.c.id == turn.id))
    evidence_ids = [
        r.evidence_id
        for r in db.query(EvidenceCitation.evidence_id).filter(EvidenceCitation.segment_id.in_(segment_ids))
    ]
    if not evidence_ids:
        return 0
    removed = 0
    for model in RECORD_MODELS:
        ids = [r.id for r in db.query(model.id).filter(model.evidence_id.in_(evidence_ids))]
        if ids:
            db.query(RecordEvent).filter(RecordEvent.record_id.in_(ids)).delete(synchronize_session=False)
            removed += db.query(model).filter(model.id.in_(ids)).delete(synchronize_session=False)
    db.query(EvidenceCitation).filter(EvidenceCitation.evidence_id.in_(evidence_ids)).delete(synchronize_session=False)
    db.query(Evidence).filter(Evidence.id.in_(evidence_ids)).delete(synchronize_session=False)
    return removed


def _is_command(table: dict[str, tuple[str, ...]], text: str, lang: str | None) -> bool:
    lowered = " ".join(text.casefold().split())
    if len(lowered.split()) > MAX_COMMAND_WORDS:
        return False
    phrases = table.get(lang or "") or [p for group in table.values() for p in group]
    return any(
        re.search(rf"(?<!\w){re.escape(p)}(?!\w)", lowered) and len(lowered.split()) - len(p.split()) <= MAX_EXTRA_WORDS
        for p in phrases
    )


def is_off_record_command(text: str, lang: str | None = None) -> bool:
    """Whether a short utterance asks to stop recording; checks lang's phrases, or all when lang is unknown."""
    return _is_command(_OFF_RECORD, text, lang)


def is_resume_command(text: str, lang: str | None = None) -> bool:
    """Whether a short utterance says recording is back on."""
    return _is_command(_RESUME, text, lang)
