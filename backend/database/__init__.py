"""Database package — ORM models, session management, and migrations.

Re-exports the public symbols so importers can use ``from .database import
get_db`` and ``from .database import Meeting`` without reaching into
submodules.
"""

from .copilot_thread import CopilotTurn
from .models import (
    NOTE_KINDS,
    ActionItem,
    ActionItemStatus,
    Approval,
    ApprovalSignature,
    ApprovalState,
    Base,
    Commitment,
    CommitmentStatus,
    ConsentRecord,
    Decision,
    DecisionEvent,
    DecisionEventType,
    DecisionStatus,
    Document,
    DocumentChunk,
    DocumentType,
    EvalCase,
    EvalTask,
    Evidence,
    EvidenceCitation,
    GlossaryTerm,
    LedgerNote,
    LedgerNoteStatus,
    Meeting,
    MeetingDocument,
    MeetingSource,
    MeetingStatus,
    MeetingTemplate,
    ModelPolicy,
    OffRecordGap,
    Organization,
    Priority,
    ProviderCall,
    RecordEvent,
    RecordKind,
    Risk,
    RiskSeverity,
    RiskStatus,
    Speaker,
    Topic,
    TranscriptSegment,
    User,
    UserRole,
    VerificationStatus,
    Visibility,
    chain_hash,
)
from .session import ensure_default_org, get_db, init_db, new_session

# ``engine``, ``SessionLocal``, and ``_db_path`` are deliberately NOT imported
# by value: ``init_db`` rebinds them inside ``session``, and a value imported
# here would stay pinned to the pre-init ``None``. PEP 562 module __getattr__
# forwards the attribute lookup so ``database.SessionLocal`` always resolves
# to the live object. Prefer ``new_session()`` in new code.
_FORWARDED = {"engine", "SessionLocal", "_db_path"}


def __getattr__(name: str):
    if name in _FORWARDED:
        from . import session

        return getattr(session, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "CopilotTurn",
    "Approval",
    "ApprovalSignature",
    "ApprovalState",
    "ensure_default_org",
    "DocumentChunk",
    "Evidence",
    "EvidenceCitation",
    "MeetingDocument",
    "ProviderCall",
    # Entities
    "Base",
    "Organization",
    "User",
    "Meeting",
    "Speaker",
    "TranscriptSegment",
    "Topic",
    "Decision",
    "DecisionEvent",
    "ActionItem",
    "ConsentRecord",
    "GlossaryTerm",
    "ModelPolicy",
    "OffRecordGap",
    "LedgerNote",
    "LedgerNoteStatus",
    "NOTE_KINDS",
    "RecordEvent",
    "chain_hash",
    "RecordKind",
    "Risk",
    "Commitment",
    "MeetingTemplate",
    "Document",
    "EvalCase",
    # Enumerations
    "UserRole",
    "MeetingStatus",
    "MeetingSource",
    "Visibility",
    "DecisionStatus",
    "DecisionEventType",
    "ActionItemStatus",
    "Priority",
    "RiskSeverity",
    "RiskStatus",
    "CommitmentStatus",
    "DocumentType",
    "EvalTask",
    "VerificationStatus",
    # Session
    "engine",
    "SessionLocal",
    "_db_path",
    "init_db",
    "get_db",
    "new_session",
]
