"""Resolve the request identity and pass a scoped session to domain handlers."""

from collections.abc import Iterator

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session
from starlette.requests import HTTPConnection

from ..auth import current_org_user
from ..database.models import (
    AgreedPointSet,
    Approval,
    Decision,
    Document,
    Entity,
    GlossaryTerm,
    LiveSession,
    Meeting,
    Speaker,
    User,
    UserRole,
)
from ..database.negotiation import NegotiationItem
from ..meetings import ledger
from ..meetings.accounts import OrgUser
from ..meetings.audit import AccessEvent
from ..meetings.scope import require_record, scoped_session

_PATH_OBJECTS = {
    "meeting_id": Meeting,
    "decision_id": Decision,
    "document_id": Document,
    "person_id": User,
    "session_id": LiveSession,
    "speaker_id": Speaker,
    "approval_id": Approval,
    "set_id": AgreedPointSet,
    "item_id": NegotiationItem,
    "term_id": GlossaryTerm,
    "entity_id": Entity,
    # Ledger paths: the handler checks these against the caller's org itself.
    "kind": None,
    "record_id": None,
}


def request_db(connection: HTTPConnection, actor: OrgUser = Depends(current_org_user)) -> Iterator[Session]:
    with scoped_session(actor) as db:
        for name, value in connection.path_params.items():
            if name not in _PATH_OBJECTS:
                raise HTTPException(404, "Record not found")
            if (model := _PATH_OBJECTS[name]) is not None:
                require_record(db, model, value)
        query = connection.query_params
        if any(value != actor.org_id for value in query.getlist("org_id")):
            raise HTTPException(404, "Organization not found")
        for key, model in (("meeting_id", Meeting), ("since", Meeting), ("owner", User)):
            if actor.user_id:
                for value in query.getlist(key):
                    require_record(db, model, value)
        path = connection.url.path
        read = connection.scope["method"] == "GET" or path.endswith(("/ask", "/ask/stream", "/prepare", "/minutes"))
        # Clearing your own copilot conversation changes no record.
        if not read and not actor.can_write and not path.endswith("/copilot/thread"):
            raise HTTPException(403, "This account has read-only access.")
        if read:
            action = "listen" if path.endswith("/audio") else "export" if path.endswith("/minutes") else "view"
            params = connection.path_params
            if "record_id" in params:  # ledger: log the record, not its kind
                label, identifier = f"{params['kind']}_id", params["record_id"]
            else:
                label, identifier = next(iter(params.items()), ("collection", None))
            object_type = label.removesuffix("_id") if identifier else path.split("/")[2]
            connection.state.access_event = AccessEvent(action, object_type, identifier)
        connection.state.defer_access_audit = True
        yield db


def actor_name(db: Session) -> str | None:
    """The signed-in user's name; None for the shared-key actor, who has no account."""
    user_id = db.info["actor"].user_id
    user = db.get(User, user_id) if user_id else None
    return user.full_name if user else None


def require_admin(db: Session, message: str) -> None:
    actor = db.info["actor"]
    if actor.user_id is not None and actor.role != UserRole.ADMIN.value:
        raise HTTPException(403, message)


def ensure_meeting_open(db: Session, meeting_id: str | None) -> None:
    """409 ``meeting_closed`` when the meeting was closed: closing locks records (decisions, chair confirmation, title, agreed points, speaker names), not the minutes text."""
    if meeting_id and (meeting := db.get(Meeting, meeting_id)) is not None and meeting.closed_at is not None:
        raise HTTPException(409, "meeting_closed")


def ensure_record_open(db: Session, kind: str, record_id: str) -> None:
    """Same guard for a ledger record, via the meeting that owns it (``meeting_id`` on the row itself)."""
    try:
        row = ledger._get(db, db.info["actor"].org_id, kind, record_id)
    except (ledger.RecordNotFoundError, ledger.LedgerError):
        return  # the handler reports unknown records itself
    ensure_meeting_open(db, getattr(row, "meeting_id", None))
