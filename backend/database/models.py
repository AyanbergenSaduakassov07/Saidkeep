"""ORM model definitions for the Saidkeep database.

Domain shape
------------
A ``Meeting`` belongs to an ``Organization`` and produces raw signal
(``Speaker``, ``TranscriptSegment``, ``Topic``) which the extraction layer
turns into governance objects (``Decision``, ``ActionItem``, ``Risk``,
``Commitment``).  ``DecisionEvent`` is the append-only audit trail that lets a
decision be traced across the meetings that touched it — that lineage is the
reason this schema exists and is why extracted rows keep a
``source_segment_id`` pointing back at the exact utterance they came from.

Conventions (carried over from the previous schema)
---------------------------------------------------
- String UUID primary keys, generated app-side, so rows can be created
  without a round-trip to the database.
- ``Column``-style declarative rather than 2.0 ``Mapped[]`` annotations,
  matching the rest of the backend.
- Enumerated values live in Python ``str`` enums and are stored as plain
  strings; SQLite has no native enum and string columns keep migrations
  additive.
- Timestamps are timezone-aware UTC.  ``datetime.utcnow`` is deprecated from
  Python 3.12 onward, so ``_utcnow`` is used in its place.
"""

from __future__ import annotations

import enum
import hashlib
import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


def _utcnow() -> datetime:
    """Timezone-aware UTC now, used as the default for every timestamp column."""
    return datetime.now(UTC)


def _uuid() -> str:
    """Generate a string UUID primary key."""
    return str(uuid.uuid4())


# ── Enumerations ──────────────────────────────────────────────────────────


class UserRole(enum.StrEnum):
    """Org-chart role. Drives what a user may see, not just what they may do.

    ``board`` and ``auditor`` are read-mostly roles that exist so board packs
    and compliance exports can be scoped without granting write access.
    """

    EMPLOYEE = "employee"
    MANAGER = "manager"
    EXECUTIVE = "executive"
    BOARD = "board"
    ADMIN = "admin"
    AUDITOR = "auditor"


class MeetingStatus(enum.StrEnum):
    SCHEDULED = "scheduled"
    RECORDING = "recording"
    PROCESSING = "processing"
    ANALYZING = "analyzing"  # transcript saved; extraction still running
    COMPLETED = "completed"
    FAILED = "failed"


class MeetingSource(enum.StrEnum):
    LIVE = "live"
    UPLOAD = "upload"
    ZOOM = "zoom"
    GOOGLE_MEET = "google_meet"
    TEAMS = "teams"


class Visibility(enum.StrEnum):
    PRIVATE = "private"
    TEAM = "team"
    ORG = "org"


class DecisionStatus(enum.StrEnum):
    PROPOSED = "proposed"
    AGREED = "agreed"
    DEFERRED = "deferred"
    REVERSED = "reversed"
    SUPERSEDED = "superseded"


class DecisionEventType(enum.StrEnum):
    PROPOSED = "proposed"
    DISCUSSED = "discussed"
    AGREED = "agreed"
    REVISITED = "revisited"
    REVERSED = "reversed"
    SUPERSEDED = "superseded"


class ActionItemStatus(enum.StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    DONE = "done"
    CANCELLED = "cancelled"


class Priority(enum.StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class RiskSeverity(enum.StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class RiskStatus(enum.StrEnum):
    OPEN = "open"
    MITIGATING = "mitigating"
    ACCEPTED = "accepted"
    CLOSED = "closed"


class CommitmentStatus(enum.StrEnum):
    PENDING = "pending"
    KEPT = "kept"
    BROKEN = "broken"
    RENEGOTIATED = "renegotiated"


class RecordKind(enum.StrEnum):
    """Every kind of ledger record, across the tables that hold them.

    ``poruchenie`` (поручение: an instruction issued by a chair or superior) is
    an ``ActionItem`` row with ``kind='poruchenie'``. The last four live in
    ``ledger_notes``.
    """

    DECISION = "decision"
    ACTION_ITEM = "action_item"
    PORUCHENIE = "poruchenie"
    RISK = "risk"
    COMMITMENT = "commitment"
    CONCESSION = "concession"
    CONDITION = "condition"
    ASSUMPTION = "assumption"
    OPEN_QUESTION = "open_question"


NOTE_KINDS = (
    RecordKind.CONCESSION.value,
    RecordKind.CONDITION.value,
    RecordKind.ASSUMPTION.value,
    RecordKind.OPEN_QUESTION.value,
)


class LedgerNoteStatus(enum.StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    WITHDRAWN = "withdrawn"


class VerificationStatus(enum.StrEnum):
    """Whether an extracted claim is actually supported by the segment it cites.

    ``UNSUPPORTED`` is reserved for a citation that does not resolve to a real
    segment of this meeting — the model invented an id. That is categorically
    different from a weak-but-real citation (``LOW_CONFIDENCE``), and the two
    must not be collapsed: one is a hallucinated reference, the other is a
    judgement call a reviewer can make.
    """

    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    LOW_CONFIDENCE = "low_confidence"
    UNSUPPORTED = "unsupported"


class DocumentType(enum.StrEnum):
    AGENDA = "agenda"
    DECK = "deck"
    MINUTES = "minutes"
    CONTRACT = "contract"
    REPORT = "report"
    OTHER = "other"


class EvalTask(enum.StrEnum):
    """Which extraction path an eval case exercises."""

    TRANSCRIPTION = "transcription"
    DIARIZATION = "diarization"
    SUMMARY = "summary"
    DECISION = "decision"
    ACTION_ITEM = "action_item"
    RISK = "risk"
    COMMITMENT = "commitment"


# ── Tenancy and identity ──────────────────────────────────────────────────


class Organization(Base):
    """A customer tenant. Every domain row hangs off exactly one org."""

    __tablename__ = "organizations"

    id = Column(String, primary_key=True, default=_uuid)
    name = Column(String, nullable=False)
    slug = Column(String, unique=True, nullable=False)
    domain = Column(String, nullable=True)  # email domain for auto-join
    plan = Column(String, default="trial")
    # Hard-delete horizon for recordings and transcripts. Enterprise buyers
    # ask for this before they ask for features.
    retention_days = Column(Integer, default=365)
    settings = Column(JSON, default=dict)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    users = relationship("User", back_populates="organization", foreign_keys="User.org_id")
    meetings = relationship("Meeting", back_populates="organization")


class User(Base):
    """A person inside an organization.

    ``manager_id`` is a self-referential edge so the reporting line can be
    walked when deciding who sees an escalated risk or an overdue commitment.
    """

    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("org_id", "email", name="uq_users_org_email"),)

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    email = Column(String, nullable=False, index=True)
    full_name = Column(String, nullable=False)
    role = Column(String, nullable=False, default=UserRole.EMPLOYEE.value)
    title = Column(String, nullable=True)
    department = Column(String, nullable=True)
    manager_id = Column(String, ForeignKey("users.id"), nullable=True)
    avatar_url = Column(String, nullable=True)
    timezone = Column(String, default="UTC")
    is_active = Column(Boolean, default=True)
    last_seen_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    organization = relationship("Organization", back_populates="users", foreign_keys=[org_id])
    # `id` is this class's Column, not the builtin — the standard SQLAlchemy
    # self-referential idiom. Renaming the primary key to satisfy the lint
    # would be the wrong way round.
    reports = relationship("User", backref="manager", remote_side=[id])  # noqa: A003
    password_hash = Column(String, nullable=True)


# ── Meetings and raw signal ───────────────────────────────────────────────


class Meeting(Base):
    """A single meeting: its scheduling metadata, its audio, and its outcome."""

    __tablename__ = "meetings"
    __table_args__ = (
        # coalesce: the shared-key caller has no user id, and NULLs never collide.
        Index(
            "uq_meetings_client_upload",
            "org_id",
            text("coalesce(created_by_id, '')"),
            "client_upload_id",
            unique=True,
        ),
    )

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    title = Column(String, nullable=False)
    description = Column(Text, nullable=True)

    scheduled_start = Column(DateTime(timezone=True), nullable=True)
    scheduled_end = Column(DateTime(timezone=True), nullable=True)
    actual_start = Column(DateTime(timezone=True), nullable=True)
    actual_end = Column(DateTime(timezone=True), nullable=True)

    status = Column(String, nullable=False, default=MeetingStatus.SCHEDULED.value, index=True)
    source = Column(String, nullable=False, default=MeetingSource.UPLOAD.value)
    external_id = Column(String, nullable=True)  # Zoom/Meet/Teams conference id
    attendee_names = Column(JSON, nullable=True)  # Optional names in first-speaking order.

    recording_path = Column(String, nullable=True)
    audio_duration_seconds = Column(Float, nullable=True)
    language = Column(String, nullable=True)  # None until set or auto-detected

    template_id = Column(String, ForeignKey("meeting_templates.id"), nullable=True)
    created_by_id = Column(String, ForeignKey("users.id"), nullable=True)
    visibility = Column(String, nullable=False, default=Visibility.TEAM.value)

    summary = Column(Text, nullable=True)
    sentiment_score = Column(Float, nullable=True)
    processing_error = Column(Text, nullable=True)
    closed_at = Column(DateTime(timezone=True), nullable=True)  # set by the chair close step

    # When the uploader confirmed every participant agreed to be recorded, and
    # how ("verbal at start", "calendar notice"). Uploads without it are refused.
    consent_confirmed_at = Column(DateTime(timezone=True), nullable=True)
    consent_note = Column(String, nullable=True)

    client_upload_id = Column(String, nullable=True)  # makes a resent offline upload return this row

    # Legal hold: while set, retention and deletion must leave the meeting alone.
    legal_hold_at = Column(DateTime(timezone=True), nullable=True)
    legal_hold_reason = Column(String, nullable=True)
    legal_hold_by = Column(String, nullable=True)

    created_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    organization = relationship("Organization", back_populates="meetings")
    template = relationship("MeetingTemplate")
    speakers = relationship("Speaker", back_populates="meeting", cascade="all, delete-orphan")
    segments = relationship("TranscriptSegment", back_populates="meeting", cascade="all, delete-orphan")
    topics = relationship("Topic", back_populates="meeting", cascade="all, delete-orphan")
    source_acl_user_ids = Column(JSON(none_as_null=True), nullable=True)


class Speaker(Base):
    """A distinct voice in a meeting, resolved to a ``User`` when we can.

    Diarization produces anonymous voices first (``display_label`` = "Speaker
    1").  ``voice_embedding`` is the fingerprint used to match that voice to a
    known person, here and in later meetings.  It is stored as raw little-endian
    float32 bytes rather than JSON: a 192- or 256-dim embedding per speaker per
    meeting adds up, and the bytes go straight into a numpy buffer for cosine
    comparison without a parse step.  ``embedding_model`` and ``embedding_dim``
    travel with it because embeddings from different models are not comparable
    and the model will be swapped.
    """

    __tablename__ = "speakers"

    id = Column(String, primary_key=True, default=_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)

    display_label = Column(String, nullable=False)  # "Speaker 1" until identified
    voice_embedding = Column(LargeBinary, nullable=True)
    embedding_model = Column(String, nullable=True)  # e.g. "pyannote/embedding-3.0"
    embedding_dim = Column(Integer, nullable=True)
    identification_confidence = Column(Float, nullable=True)
    is_confirmed = Column(Boolean, default=False)  # a human accepted the match

    talk_time_seconds = Column(Float, default=0.0)
    word_count = Column(Integer, default=0)

    created_at = Column(DateTime(timezone=True), default=_utcnow)

    meeting = relationship("Meeting", back_populates="speakers")
    user = relationship("User")
    segments = relationship("TranscriptSegment", back_populates="speaker")


class TranscriptSegment(Base):
    """One contiguous utterance. The provenance anchor for everything extracted."""

    __tablename__ = "transcript_segments"

    id = Column(String, primary_key=True, default=_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False, index=True)
    speaker_id = Column(String, ForeignKey("speakers.id"), nullable=True, index=True)

    sequence = Column(Integer, nullable=False)  # ordering within the meeting
    start_ms = Column(Integer, nullable=False)
    end_ms = Column(Integer, nullable=False)
    text = Column(Text, nullable=False)
    confidence = Column(Float, nullable=True)
    language = Column(String, nullable=True)
    is_final = Column(Boolean, default=True)  # False while streaming a live meeting
    is_redacted = Column(Boolean, default=False)

    # Retrieval index for the copilot.  Same storage choice as
    # ``Speaker.voice_embedding``: raw little-endian float32 bytes rather than
    # JSON, because a 1536-dim vector per segment per meeting adds up and the
    # bytes go straight into a numpy buffer without a parse step.
    #
    # This is not pgvector.  Saidkeep runs on SQLite, which has no vector
    # index, so similarity is computed in Python over the segments of one
    # meeting — a few hundred rows at most, which is well inside the range
    # where a brute-force scan beats maintaining an index.  ``embedding_model``
    # travels with the vector because embeddings from different models are not
    # comparable and the model will be swapped.
    embedding = Column(LargeBinary, nullable=True)
    embedding_model = Column(String, nullable=True)
    embedding_dim = Column(Integer, nullable=True)

    created_at = Column(DateTime(timezone=True), default=_utcnow)

    meeting = relationship("Meeting", back_populates="segments")
    speaker = relationship("Speaker", back_populates="segments")


class Topic(Base):
    """A discussion topic occupying a span of the meeting."""

    __tablename__ = "topics"

    id = Column(String, primary_key=True, default=_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False, index=True)

    label = Column(String, nullable=False)
    summary = Column(Text, nullable=True)
    start_ms = Column(Integer, nullable=True)
    end_ms = Column(Integer, nullable=True)
    salience = Column(Float, nullable=True)  # 0..1 share of meeting attention
    keywords = Column(JSON, default=list)

    created_at = Column(DateTime(timezone=True), default=_utcnow)

    meeting = relationship("Meeting", back_populates="topics")


# ── Extracted governance objects ──────────────────────────────────────────


class Evidence(Base):
    """One claim and the transcript that backs it.

    Before this existed, every extracted item carried five loose columns —
    ``source_segment_id``, ``source_quote``, ``extraction_confidence``,
    ``verification_status``, ``verification_score`` — duplicated across four
    tables. That is a data clump: the same fields always travelling together,
    which is a type asking to be born. Worse, it made provenance unqueryable.
    "Show me every low-confidence claim in this org" meant four UNIONs, and
    "which claims cite this segment?" meant four more.

    Evidence is that type. One row per claim, holding what was asserted, the
    verbatim words behind it, the segments it cites, and the verdict on
    whether those segments actually support it.

    **A claim can cite more than one segment.** A decision reached across three
    turns of conversation has three sources, and the old single ``source_segment_id``
    could only ever record the first. Citations live in ``evidence_citations``
    and keep their order.

    The extracted items keep their five original attribute names as properties
    that read and write through to here, so Phase 3 code and its tests are
    unaffected by the move. The interface stayed; the implementation moved.
    """

    __tablename__ = "evidence"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=True, index=True)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=True, index=True)
    owner_speaker_id = Column(String, ForeignKey("speakers.id", ondelete="SET NULL"), nullable=True)

    # What is being asserted. Denormalised from the owning item so Evidence can
    # be searched and embedded without joining back to four different tables.
    claim_text = Column(Text, nullable=True)
    # The verbatim words the extractor cited. Checking that this appears in the
    # cited segment is a deterministic fabrication test that costs nothing and
    # beats any similarity score.
    quote = Column(Text, nullable=True)
    # Optional reader-language rendering of ``quote`` (M9). Always a
    # translation: ``quote`` stays the source-language words.
    quote_translation = Column(Text, nullable=True)
    quote_translation_language = Column(String, nullable=True)

    # Span across the cited segments. Maintained by ``cite``; denormalised so a
    # timeline query does not have to join through the citation table.
    start_ms = Column(Integer, nullable=True)
    end_ms = Column(Integer, nullable=True)

    confidence = Column(Float, nullable=True)
    verification_status = Column(String, nullable=False, default=VerificationStatus.UNVERIFIED.value, index=True)
    verification_score = Column(Float, nullable=True)

    created_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    meeting = relationship("Meeting")
    owner_speaker = relationship("Speaker")
    citations = relationship(
        "EvidenceCitation",
        back_populates="evidence",
        order_by="EvidenceCitation.sequence",
        cascade="all, delete-orphan",
    )

    def cite(self, segment) -> EvidenceCitation:
        """Add a source segment and widen the span to include it."""
        citation = EvidenceCitation(evidence=self, segment_id=segment.id, sequence=len(self.citations))
        self.citations.append(citation)
        if segment.start_ms is not None:
            self.start_ms = segment.start_ms if self.start_ms is None else min(self.start_ms, segment.start_ms)
        if segment.end_ms is not None:
            self.end_ms = segment.end_ms if self.end_ms is None else max(self.end_ms, segment.end_ms)
        return citation

    @property
    def segment_ids(self) -> list[str]:
        """Cited segment ids, in citation order."""
        return [citation.segment_id for citation in self.citations]

    @property
    def is_grounded(self) -> bool:
        """True when this claim cites at least one real segment."""
        return bool(self.citations)

    def __repr__(self) -> str:
        return f"<Evidence {self.id} {self.verification_status} cites={len(self.citations)}>"


class EvidenceCitation(Base):
    """One (Evidence -> TranscriptSegment) link, ordered.

    A separate table rather than a JSON array because "which claims cite this
    segment?" is a question the timeline and memory-index work needs to answer
    with an index, not a scan.
    """

    __tablename__ = "evidence_citations"

    id = Column(String, primary_key=True, default=_uuid)
    evidence_id = Column(String, ForeignKey("evidence.id"), nullable=False, index=True)
    segment_id = Column(String, ForeignKey("transcript_segments.id"), nullable=False, index=True)
    sequence = Column(Integer, nullable=False, default=0)

    evidence = relationship("Evidence", back_populates="citations")
    segment = relationship("TranscriptSegment")


class _EvidenceBacked:
    """Compatibility shim: the five original citation attributes.

    Phase 3's extractor and verifier read and write ``item.source_segment_id``,
    ``item.verification_status`` and friends. Those names are the established
    interface, and there is no reason to churn every call site to prove a
    schema change happened — so they stay, delegating to ``evidence``.

    Assigning any of them to an item that has no Evidence creates one, which is
    what lets ``_persist`` keep building items field by field.
    """

    def _ensure_evidence(self) -> Evidence:
        if self.evidence is None:
            self.evidence = Evidence(org_id=self.org_id, meeting_id=self.meeting_id)
        return self.evidence

    @property
    def source_segment_id(self):
        evidence = self.evidence
        if evidence is None or not evidence.citations:
            return None
        return evidence.citations[0].segment_id

    @source_segment_id.setter
    def source_segment_id(self, value):
        evidence = self._ensure_evidence()
        evidence.citations.clear()
        if value is not None:
            evidence.citations.append(EvidenceCitation(evidence=evidence, segment_id=value, sequence=0))

    @property
    def source_quote(self):
        return self.evidence.quote if self.evidence else None

    @source_quote.setter
    def source_quote(self, value):
        self._ensure_evidence().quote = value

    @property
    def extraction_confidence(self):
        return self.evidence.confidence if self.evidence else None

    @extraction_confidence.setter
    def extraction_confidence(self, value):
        self._ensure_evidence().confidence = value

    @property
    def verification_status(self):
        if self.evidence is None:
            return VerificationStatus.UNVERIFIED.value
        return self.evidence.verification_status

    @verification_status.setter
    def verification_status(self, value):
        self._ensure_evidence().verification_status = value

    @property
    def verification_score(self):
        return self.evidence.verification_score if self.evidence else None

    @verification_score.setter
    def verification_score(self, value):
        self._ensure_evidence().verification_score = value


class Decision(_EvidenceBacked, Base):
    """Something the meeting settled.

    ``supersedes_id`` chains decisions so a reversal three months later still
    points at what it replaced; the full history lives in ``DecisionEvent``.
    """

    __tablename__ = "decisions"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=True, index=True)

    title = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    rationale = Column(Text, nullable=True)
    status = Column(String, nullable=False, default=DecisionStatus.PROPOSED.value, index=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    decision_maker_id = Column(String, ForeignKey("users.id"), nullable=True)

    supersedes_id = Column(String, ForeignKey("decisions.id"), nullable=True)
    # Dissenting opinions (osoboe mnenie): [{"speaker": str, "position": str, "segment_id": str|None}]
    dissent = Column(JSON, default=list)
    # Provenance lives in Evidence. The five original attribute names remain
    # available via _EvidenceBacked, delegating here.
    evidence_id = Column(String, ForeignKey("evidence.id"), nullable=True, index=True)

    created_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    meeting = relationship("Meeting")
    evidence = relationship("Evidence")
    decision_maker = relationship("User")
    supersedes = relationship("Decision", remote_side=[id])  # noqa: A003
    events = relationship("DecisionEvent", back_populates="decision", cascade="all, delete-orphan")


class DecisionEvent(Base):
    """Append-only entry in a decision's life.

    Kept separate from ``Decision`` so the current state stays cheap to query
    while the trail survives — an auditor asking "when did this change, in
    which meeting, and who was in the room" is answered from this table.
    """

    __tablename__ = "decision_events"

    id = Column(String, primary_key=True, default=_uuid)
    decision_id = Column(String, ForeignKey("decisions.id"), nullable=False, index=True)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=True, index=True)

    event_type = Column(String, nullable=False, default=DecisionEventType.DISCUSSED.value)
    actor_id = Column(String, ForeignKey("users.id"), nullable=True)
    occurred_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)
    notes = Column(Text, nullable=True)
    payload = Column(JSON, default=dict)  # before/after snapshot for reversals

    created_at = Column(DateTime(timezone=True), default=_utcnow)

    decision = relationship("Decision", back_populates="events")
    meeting = relationship("Meeting")
    actor = relationship("User")


class ActionItem(_EvidenceBacked, Base):
    """Tracked work assigned in a meeting."""

    __tablename__ = "action_items"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=True, index=True)
    decision_id = Column(String, ForeignKey("decisions.id"), nullable=True)

    # "action_item" or "poruchenie" (an instruction issued to the assignee).
    kind = Column(String, nullable=False, default=RecordKind.ACTION_ITEM.value, index=True)
    title = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    counterparty = Column(String, nullable=True)  # external party, free text
    assignee_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    assigned_by_id = Column(String, ForeignKey("users.id"), nullable=True)

    status = Column(String, nullable=False, default=ActionItemStatus.OPEN.value, index=True)
    priority = Column(String, nullable=False, default=Priority.MEDIUM.value)
    due_date = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Provenance lives in Evidence. The five original attribute names remain
    # available via _EvidenceBacked, delegating here.
    evidence_id = Column(String, ForeignKey("evidence.id"), nullable=True, index=True)
    external_ticket_url = Column(String, nullable=True)  # Jira/Linear round-trip

    created_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    meeting = relationship("Meeting")
    evidence = relationship("Evidence")
    decision = relationship("Decision")
    assignee = relationship("User", foreign_keys=[assignee_id])
    assigned_by = relationship("User", foreign_keys=[assigned_by_id])


class Risk(_EvidenceBacked, Base):
    """A risk raised in conversation, with an owner and a mitigation path."""

    __tablename__ = "risks"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=True, index=True)

    title = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    category = Column(String, nullable=True)  # financial, legal, technical, people, ...
    severity = Column(String, nullable=False, default=RiskSeverity.MEDIUM.value, index=True)
    likelihood = Column(Float, nullable=True)  # 0..1
    status = Column(String, nullable=False, default=RiskStatus.OPEN.value, index=True)
    owner_id = Column(String, ForeignKey("users.id"), nullable=True)
    mitigation = Column(Text, nullable=True)

    # Provenance lives in Evidence. The five original attribute names remain
    # available via _EvidenceBacked, delegating here.
    evidence_id = Column(String, ForeignKey("evidence.id"), nullable=True, index=True)

    created_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    meeting = relationship("Meeting")
    evidence = relationship("Evidence")
    owner = relationship("User")


class Commitment(_EvidenceBacked, Base):
    """A verbal promise — "I'll have the numbers by Friday".

    Distinct from ``ActionItem`` on purpose.  An action item is tracked work
    someone agreed to own; a commitment is a statement a person made, scored
    later on whether it was kept.  Conflating the two loses the follow-through
    signal, which is the thing executives actually want out of this product.
    """

    __tablename__ = "commitments"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=True, index=True)

    committer_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    committed_to_id = Column(String, ForeignKey("users.id"), nullable=True)
    text = Column(Text, nullable=False)
    counterparty = Column(String, nullable=True)  # external party, free text
    due_date = Column(DateTime(timezone=True), nullable=True)
    status = Column(String, nullable=False, default=CommitmentStatus.PENDING.value, index=True)
    fulfilled_at = Column(DateTime(timezone=True), nullable=True)

    # Provenance lives in Evidence. The five original attribute names remain
    # available via _EvidenceBacked, delegating here.
    evidence_id = Column(String, ForeignKey("evidence.id"), nullable=True, index=True)

    created_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    meeting = relationship("Meeting")
    evidence = relationship("Evidence")
    committer = relationship("User", foreign_keys=[committer_id])
    committed_to = relationship("User", foreign_keys=[committed_to_id])


class LedgerNote(_EvidenceBacked, Base):
    """A concession, condition, assumption or open question (``NOTE_KINDS``).

    One table for four kinds: they share every field, and none has machinery
    of its own yet. A kind that grows some moves to its own table.
    """

    __tablename__ = "ledger_notes"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=True, index=True)

    kind = Column(String, nullable=False, index=True)
    text = Column(Text, nullable=False)
    owner_id = Column(String, ForeignKey("users.id"), nullable=True, index=True)
    owner_name = Column(String, nullable=True)  # as spoken, when no user matched
    counterparty = Column(String, nullable=True)
    status = Column(String, nullable=False, default=LedgerNoteStatus.OPEN.value, index=True)
    priority = Column(String, nullable=False, default=Priority.MEDIUM.value)
    due_date = Column(DateTime(timezone=True), nullable=True)

    evidence_id = Column(String, ForeignKey("evidence.id"), nullable=True, index=True)

    created_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    meeting = relationship("Meeting")
    evidence = relationship("Evidence")
    owner = relationship("User", foreign_keys=[owner_id])


class RecordEvent(Base):
    """Append-only status history for any ledger record.

    Polymorphic by (``record_kind``, ``record_id``) rather than one FK per
    table: history is read per record, never joined across kinds.
    """

    __tablename__ = "record_events"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    record_kind = Column(String, nullable=False)
    record_id = Column(String, nullable=False, index=True)
    actor_id = Column(String, ForeignKey("users.id"), nullable=True)
    from_status = Column(String, nullable=True)
    to_status = Column(String, nullable=True)
    reason = Column(Text, nullable=True)
    segment_id = Column(String, ForeignKey("transcript_segments.id"), nullable=True)
    occurred_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)
    # Tamper evidence: rows of one record form a hash chain (see ``chain_hash``).
    seq = Column(Integer, nullable=True)
    hash = Column(String(64), nullable=True)


def chain_hash(event: RecordEvent, prev_hash: str | None) -> str:
    """SHA-256 over an event's content and the previous event's hash in the same record's history."""
    occurred = event.occurred_at
    if occurred.tzinfo is not None:  # SQLite hands back naive UTC; hash the same form either way
        occurred = occurred.astimezone(UTC).replace(tzinfo=None)
    content = {
        "id": event.id,
        "org_id": event.org_id,
        "record_kind": event.record_kind,
        "record_id": event.record_id,
        "actor_id": event.actor_id,
        "from_status": event.from_status,
        "to_status": event.to_status,
        "reason": event.reason,
        "segment_id": event.segment_id,
        "occurred_at": occurred.isoformat(timespec="microseconds"),
        "seq": event.seq,
        "prev": prev_hash,
    }
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# ── Configuration, context, and quality ───────────────────────────────────


class ApprovalState(enum.StrEnum):
    DRAFT = "draft"
    IN_REVIEW = "in_review"
    APPROVED = "approved"
    SIGNED = "signed"


class Approval(Base):
    """One version of a generated artifact and where it is in human review.

    Approved text is frozen by its hash; any later edit is a new version, so
    the AI draft, every human edit and what was approved all stay on record.
    """

    __tablename__ = "approvals"
    __table_args__ = (UniqueConstraint("artifact_type", "artifact_id", "language", "version"),)

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    artifact_type = Column(String, nullable=False)  # "minutes" today
    artifact_id = Column(String, nullable=False, index=True)  # meeting id for minutes
    language = Column(String, nullable=False, default="original")
    version = Column(Integer, nullable=False)
    state = Column(String, nullable=False, default=ApprovalState.DRAFT.value)
    ai_draft = Column(Text, nullable=False)  # the generated text this line started from
    text = Column(Text, nullable=False)
    reviewers = Column(JSON, default=list)
    approver_name = Column(String, nullable=True)
    approver_id = Column(String, ForeignKey("users.id"), nullable=True)
    comment = Column(Text, nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    approved_sha256 = Column(String, nullable=True)
    translation_of_id = Column(String, ForeignKey("approvals.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow)


class ApprovalSignature(Base):
    """The ЭЦП (CMS) over one approved text. One signature per approval; the text it covers is frozen by the approval hash."""

    __tablename__ = "approval_signatures"

    approval_id = Column(String, ForeignKey("approvals.id"), primary_key=True)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    cms = Column(Text, nullable=False)  # base64 DER, as received from NCALayer
    content_sha256 = Column(String, nullable=False)
    signer_iin = Column(String, nullable=True)
    signer_bin = Column(String, nullable=True)
    signer_name = Column(String, nullable=False, default="")
    cert_serial = Column(String, nullable=False)
    cert_not_after = Column(DateTime(timezone=True), nullable=False)
    signed_by_user_id = Column(String, nullable=True)
    signed_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class GlossaryTerm(Base):
    """An org's own vocabulary: a canonical term and the other ways people say or misspell it."""

    __tablename__ = "glossary_terms"
    __table_args__ = (UniqueConstraint("org_id", "term_key", name="uq_glossary_org_term"),)

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    term = Column(String, nullable=False)
    term_key = Column(String, nullable=False)  # casefolded term, for the uniqueness rule
    aliases = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ModelPolicy(Base):
    """An org's routing policy for one AI task: local_only | cloud_allowed | cloud_preferred."""

    __tablename__ = "model_policies"
    __table_args__ = (UniqueConstraint("org_id", "task", name="uq_model_policy_org_task"),)

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    task = Column(String, nullable=False)
    policy = Column(String, nullable=False)
    model = Column(String, nullable=True)


class ConsentRecord(Base):
    """One participant's answer to the recording notice they were shown."""

    __tablename__ = "consent_records"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False, index=True)
    recorded_by = Column(String, nullable=True)  # who logged it: the signed-in user
    user_id = Column(String, ForeignKey("users.id"), nullable=True)  # set only when the participant is that user
    participant_name = Column(String, nullable=True)
    participant_email = Column(String, nullable=True)
    notice_version = Column(String, nullable=False)
    granted = Column(Boolean, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class OffRecordGap(Base):
    """A stretch of the meeting that is off the record: its transcript is not extracted from."""

    __tablename__ = "off_record_gaps"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False, index=True)
    start_s = Column(Float, nullable=False)
    end_s = Column(Float, nullable=False)
    reason = Column(String, nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class MeetingTemplate(Base):
    """Per-meeting-type configuration: agenda, extraction schema, prompt tweaks.

    A board meeting and a standup want different structured output out of the
    same pipeline; the template is what varies, not the code.
    """

    __tablename__ = "meeting_templates"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)

    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    agenda = Column(JSON, default=list)  # ordered agenda items
    extraction_schema = Column(JSON, default=dict)  # JSON Schema the LLM must fill
    prompt_overrides = Column(JSON, default=dict)
    required_roles = Column(JSON, default=list)  # UserRole values expected to attend
    default_visibility = Column(String, nullable=False, default=Visibility.TEAM.value)
    is_active = Column(Boolean, default=True)

    created_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class Document(Base):
    """A file attached to a meeting or to the org — agenda, deck, contract."""

    __tablename__ = "documents"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=True, index=True)

    title = Column(String, nullable=False)
    doc_type = Column(String, nullable=False, default=DocumentType.OTHER.value)
    storage_path = Column(String, nullable=False)
    mime_type = Column(String, nullable=True)
    size_bytes = Column(Integer, nullable=True)
    checksum = Column(String, nullable=True)  # sha256, for dedupe
    uploaded_by_id = Column(String, ForeignKey("users.id"), nullable=True)
    extracted_text = Column(Text, nullable=True)  # feeds retrieval
    language = Column(String, nullable=True)
    # Documents carry contracts and financials far more often than a casual
    # meeting does. This flags the ones an operator has marked as needing care
    # before they leave the machine; see backend/meetings/redaction.py.
    is_sensitive = Column(Boolean, default=False)

    created_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    meeting = relationship("Meeting")
    uploaded_by = relationship("User")
    chunks = relationship("DocumentChunk", back_populates="document", cascade="all, delete-orphan")


class DocumentChunk(Base):
    """One indexable slice of a document.

    Documents are chunked rather than embedded whole for the same reason
    transcripts are segmented: a fifty-page contract embedded as one vector
    matches everything weakly and nothing precisely, and a citation pointing at
    "the contract" tells a reader nothing about where to look.

    ``page`` and ``ordinal`` are the document equivalent of a transcript
    timestamp — the coordinates a citation needs to be checkable.
    """

    __tablename__ = "document_chunks"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=True, index=True)
    document_id = Column(String, ForeignKey("documents.id"), nullable=False, index=True)

    ordinal = Column(Integer, nullable=False, default=0)
    page = Column(Integer, nullable=True)
    text = Column(Text, nullable=False)
    language = Column(String, nullable=True)

    created_at = Column(DateTime(timezone=True), default=_utcnow)

    document = relationship("Document", back_populates="chunks")


class MeetingDocument(Base):
    """An explicit link between a meeting and a document discussed in it.

    Explicit, not inferred. Detecting that a transcript refers to a particular
    document is its own extraction problem — "the contract we talked about" has
    no id in it — and guessing wrong attaches a contract to the wrong meeting,
    which is worse than not linking at all. ``Document.meeting_id`` remains for
    the document's own home meeting; this table is the many-to-many for
    documents referenced across several.
    """

    __tablename__ = "meeting_documents"

    id = Column(String, primary_key=True, default=_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False, index=True)
    document_id = Column(String, ForeignKey("documents.id"), nullable=False, index=True)
    linked_by_id = Column(String, ForeignKey("users.id"), nullable=True)
    note = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), default=_utcnow)

    meeting = relationship("Meeting")
    document = relationship("Document")


class ProviderCall(Base):
    """One outbound call to a third-party model or transcription API.

    The audit log the privacy page reads. Answers the question an operator
    cannot otherwise answer: *what left this machine, to whom, and when.*

    **Content is never stored here.** The point is accountability, not a second
    copy of the transcript — a log holding the prompts would double the
    exposure it exists to document. What is kept is the shape of the call: how
    many characters went out, whether redaction was on and how many spans it
    removed, the destination host, and the token cost.
    """

    __tablename__ = "provider_calls"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=True, index=True)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=True, index=True)

    provider = Column(String, nullable=False, index=True)
    model = Column(String, nullable=True)
    # generate | extract | embed | transcribe
    operation = Column(String, nullable=False, index=True)
    # The host the payload actually went to, resolved from the base URL.
    endpoint_host = Column(String, nullable=True, index=True)
    # True when the destination is not this machine.
    is_cloud = Column(Boolean, default=True, index=True)

    # Size, not content.
    characters_sent = Column(Integer, nullable=True)
    items_sent = Column(Integer, nullable=True)
    input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)

    redaction_enabled = Column(Boolean, default=False)
    redactions_applied = Column(Integer, default=0)

    succeeded = Column(Boolean, default=True, index=True)
    error = Column(Text, nullable=True)
    duration_ms = Column(Integer, nullable=True)

    created_at = Column(DateTime(timezone=True), default=_utcnow, index=True)

    meeting = relationship("Meeting")


class EvalCase(Base):
    """A frozen input/expected-output pair for regression-testing extraction.

    Nullable ``org_id`` because the shipped baseline suite belongs to no
    tenant, while customers can add their own cases on top.
    """

    __tablename__ = "eval_cases"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=True, index=True)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=True)

    name = Column(String, nullable=False)
    task = Column(String, nullable=False, default=EvalTask.SUMMARY.value, index=True)
    input_payload = Column(JSON, nullable=False, default=dict)
    expected_output = Column(JSON, nullable=False, default=dict)

    provider = Column(String, nullable=True)  # provider the last run used
    model = Column(String, nullable=True)
    last_score = Column(Float, nullable=True)
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    is_active = Column(Boolean, default=True)
    notes = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    meeting = relationship("Meeting")


# ── Live interpretation ───────────────────────────────────────────────────


class LiveSession(Base):
    """A meeting being captioned as it happens. The transcript itself stays in
    ``transcript_segments``; this row holds what only exists while it runs."""

    __tablename__ = "live_sessions"

    id = Column(String, primary_key=True, default=_uuid)
    meeting_id = Column(String, ForeignKey("meetings.id"), nullable=False, index=True)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    state = Column(String, nullable=False, default="live")  # live | ended | interrupted
    source_language = Column(String, nullable=True)  # None = auto-detect
    started_at = Column(DateTime(timezone=True), default=_utcnow)
    ended_at = Column(DateTime(timezone=True), nullable=True)


class LiveJoinToken(Base):
    """A viewer link for people without an account. Only the hash is stored."""

    __tablename__ = "live_join_tokens"

    id = Column(String, primary_key=True, default=_uuid)
    session_id = Column(String, ForeignKey("live_sessions.id"), nullable=False, index=True)
    token_hash = Column(String, nullable=False, unique=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow)


class AgreedPointSet(Base):
    """Bilingual agreed points of a negotiation, confirmed by the counterparty through a guest link.

    Only the token hash is stored. ``points`` is a list of ``{"id": str, "text": {lang: text}}``.
    """

    __tablename__ = "agreed_point_sets"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    meeting_id = Column(String, ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False, index=True)
    points = Column(JSON, nullable=False)
    token_hash = Column(String, nullable=False, unique=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow)
    revoked_at = Column(DateTime(timezone=True), nullable=True)  # set: the guest link is dead


class AgreedPointConfirmation(Base):
    """A counterparty's confirmation or comment. ``point_id`` is None for the whole set."""

    __tablename__ = "agreed_point_confirmations"

    id = Column(String, primary_key=True, default=_uuid)
    set_id = Column(String, ForeignKey("agreed_point_sets.id", ondelete="CASCADE"), nullable=False, index=True)
    point_id = Column(String, nullable=True)
    status = Column(String, nullable=False)  # "confirmed" | "commented"
    comment = Column(Text, nullable=True)
    guest_name = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_utcnow)


class SegmentTranslation(Base):
    """One translation of one final segment. The source text is never replaced."""

    __tablename__ = "segment_translations"
    __table_args__ = (UniqueConstraint("segment_id", "target_lang", "revision"),)

    id = Column(String, primary_key=True, default=_uuid)
    segment_id = Column(String, ForeignKey("transcript_segments.id"), nullable=False, index=True)
    target_lang = Column(String, nullable=False)
    revision = Column(Integer, nullable=False, default=0)
    text = Column(Text, nullable=False)
    provider = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow)


class AccountCredential(Base):
    """Hashed API, browser-session and single-use sign-in credentials."""

    __tablename__ = "account_credentials"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    kind = Column(String, nullable=False)
    token_hash = Column(String, nullable=False, unique=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class AuditLog(Base):
    """Append-only access history. Object IDs are retained after deletion."""

    __tablename__ = "audit_log"
    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    user_id = Column(String, nullable=True)
    actor = Column(String, nullable=False)
    object_type = Column(String, nullable=False)
    object_id = Column(String, nullable=True)
    action = Column(String, nullable=False)
    ip = Column(String, nullable=True)
    at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ReminderSent(Base):
    """The highest reminder stage already pushed for one record to one user; keeps the chaser from repeating."""

    __tablename__ = "reminders_sent"

    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    record_id = Column(String, primary_key=True)
    stage = Column(Integer, nullable=False)
    sent_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ReminderDelivery(Base):
    """A durable claim for one reminder stage on one channel.

    ``submitted_at`` empty means only reserved: nothing reached the provider, so an old reservation is recoverable.
    """

    __tablename__ = "reminder_deliveries"

    org_id = Column(String, ForeignKey("organizations.id"), primary_key=True)
    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    record_id = Column(String, primary_key=True)
    channel = Column(String, primary_key=True)
    stage = Column(Integer, primary_key=True)
    claimed_at = Column(DateTime(timezone=True), nullable=True)
    submitted_at = Column(DateTime(timezone=True), nullable=True)


class ReminderChannel(Base):
    """A channel whose backlog was already recorded for an org, so only later stages are sent."""

    __tablename__ = "reminder_channels"

    org_id = Column(String, ForeignKey("organizations.id"), primary_key=True)
    channel = Column(String, primary_key=True)


SENT_ONCE_INDEX = "uq_agent_runs_sent_once"


class AgentRun(Base):
    """One automated action (chaser, agenda, report...) and the record that triggered it.

    ``approver_id`` is the human who approved the output, or None while it is still a draft or
    the action needs no approval (a reminder). Append-only: nothing updates or deletes rows.
    """

    __tablename__ = "agent_runs"
    # One "sent" per (agent, trigger): the atomic claim that stops a double send. Existing DBs get it in migrations.
    __table_args__ = (
        Index(
            SENT_ONCE_INDEX,
            "agent",
            "trigger_id",
            unique=True,
            sqlite_where=text("action = 'sent'"),
            postgresql_where=text("action = 'sent'"),
        ),
    )

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    agent = Column(String, nullable=False, index=True)
    action = Column(String, nullable=False)
    trigger_kind = Column(String, nullable=True)
    trigger_id = Column(String, nullable=True, index=True)
    target_user_id = Column(String, ForeignKey("users.id"), nullable=True)
    approver_id = Column(String, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ExternalLink(Base):
    """A ledger record mirrored into an external system, so a retry updates instead of duplicating."""

    __tablename__ = "external_links"
    __table_args__ = (
        UniqueConstraint("org_id", "system", "record_kind", "record_id", name="uq_external_links_record"),
    )

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    system = Column(String, nullable=False)
    record_kind = Column(String, nullable=False)
    record_id = Column(String, nullable=False)
    external_id = Column(String, nullable=True)  # None while a push is reserved but not confirmed
    direction = Column(String, nullable=False, default="push")
    last_sync = Column(DateTime(timezone=True), nullable=False, default=_utcnow)
    error = Column(String, nullable=True)


class TelegramLink(Base):
    """A Telegram chat linked to one Saidkeep user by a one-time code."""

    __tablename__ = "telegram_links"

    chat_id = Column(String, primary_key=True)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class Entity(Base):
    """A counterparty registered in an organization."""

    __tablename__ = "entities"

    id = Column(String, primary_key=True, default=_uuid)
    org_id = Column(String, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String, nullable=False)


class EntityAlias(Base):
    """A name, including the canonical name, used to resolve a counterparty."""

    __tablename__ = "entity_aliases"

    org_id = Column(String, ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True)
    normalized_name = Column(String, primary_key=True)
    entity_id = Column(String, ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String, nullable=False)


class RecordEntity(Base):
    """A counterparty's role on a polymorphic ledger record."""

    __tablename__ = "record_entities"

    entity_id = Column(String, ForeignKey("entities.id", ondelete="CASCADE"), primary_key=True)
    record_kind = Column(String, primary_key=True)
    record_id = Column(String, primary_key=True, index=True)
    role = Column(String, primary_key=True, default="related")
