"""Shared row policy for HTTP, live access and MCP service sessions."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Integer, and_, case, event, exists, false, func, or_, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria
from sqlalchemy.sql.expression import FunctionElement

from ..database import CopilotTurn, models as m, new_session
from ..database.negotiation import NegotiationItem
from .accounts import OrgUser


class _position(FunctionElement):  # noqa: N801 SQL function name
    """1-based index of a substring: SQLite ``instr``, PostgreSQL ``strpos``."""

    type = Integer()
    inherit_cache = True


@compiles(_position)
def _position_default(element, compiler, **kw):
    return f"instr({compiler.process(element.clauses, **kw)})"


@compiles(_position, "postgresql")
def _position_pg(element, compiler, **kw):
    return f"strpos({compiler.process(element.clauses, **kw)})"


def _followup_meeting_id(art):
    """Meeting part of a "{meeting}:{entity}" id; empty when there is no ':' (Postgres substr rejects negative lengths)."""
    pos = _position(art, ":")
    return func.substr(art, 1, case((pos > 0, pos - 1), else_=0))


def meeting_ids(actor: OrgUser):
    meetings = m.Meeting.__table__
    visible = select(meetings.c.id).where(meetings.c.org_id == actor.org_id)
    if actor.user_id is None:
        return visible
    users = m.User.__table__
    same_team = (
        exists(
            select(users.c.id).where(
                users.c.id == meetings.c.created_by_id,
                users.c.org_id == actor.org_id,
                users.c.department == actor.department,
            )
        )
        if actor.department
        else false()
    )
    # shortcut: the ACL check below (json_each/json_type) is SQLite-only; port it when Postgres is wired.
    acl = func.json_each(meetings.c.source_acl_user_ids).table_valued("value")
    return visible.where(
        or_(
            meetings.c.visibility == m.Visibility.ORG.value,
            meetings.c.created_by_id == actor.user_id,
            and_(
                meetings.c.visibility == m.Visibility.TEAM.value,
                or_(meetings.c.created_by_id.is_(None), same_team),
            ),
        ),
        or_(
            func.json_type(meetings.c.source_acl_user_ids).is_(None),
            exists(select(acl.c.value).where(acl.c.value == actor.user_id)),
        ),
    )


def document_ids(actor: OrgUser):
    documents = m.Document.__table__
    links = m.MeetingDocument.__table__
    visible = meeting_ids(actor)
    return select(documents.c.id).where(
        documents.c.org_id == actor.org_id,
        or_(documents.c.meeting_id.is_(None), documents.c.meeting_id.in_(visible)),
        ~exists(
            select(links.c.document_id).where(links.c.document_id == documents.c.id, links.c.meeting_id.not_in(visible))
        ),
    )


def _criteria(actor: OrgUser):
    org_id = actor.org_id
    meetings = meeting_ids(actor)
    documents = document_ids(actor)
    live = m.LiveSession.__table__
    segments = m.TranscriptSegment.__table__
    decisions = m.Decision.__table__
    evidence = m.Evidence.__table__

    def visible_parent(model):
        return or_(model.meeting_id.is_(None), model.meeting_id.in_(meetings))

    conditions = {
        m.Organization: m.Organization.id == org_id,
        m.Entity: m.Entity.org_id == org_id,
        m.GlossaryTerm: m.GlossaryTerm.org_id == org_id,
        m.User: m.User.org_id == org_id,
        m.MeetingTemplate: m.MeetingTemplate.org_id == org_id,
        m.Meeting: m.Meeting.id.in_(meetings),
        m.Document: m.Document.id.in_(documents),
        m.DocumentChunk: m.DocumentChunk.document_id.in_(documents),
        m.MeetingDocument: and_(
            m.MeetingDocument.document_id.in_(documents), m.MeetingDocument.meeting_id.in_(meetings)
        ),
        m.EvidenceCitation: and_(
            m.EvidenceCitation.evidence_id.in_(
                select(evidence.c.id).where(evidence.c.org_id == org_id, evidence.c.meeting_id.in_(meetings))
            ),
            m.EvidenceCitation.segment_id.in_(select(segments.c.id).where(segments.c.meeting_id.in_(meetings))),
        ),
        m.SegmentTranslation: m.SegmentTranslation.segment_id.in_(
            select(segments.c.id).where(segments.c.meeting_id.in_(meetings))
        ),
        m.LiveSession: and_(m.LiveSession.org_id == org_id, m.LiveSession.meeting_id.in_(meetings)),
        m.LiveJoinToken: m.LiveJoinToken.session_id.in_(
            select(live.c.id).where(live.c.org_id == org_id, live.c.meeting_id.in_(meetings))
        ),
        m.DecisionEvent: and_(
            m.DecisionEvent.decision_id.in_(
                select(decisions.c.id).where(decisions.c.org_id == org_id, visible_parent(decisions.c))
            ),
            visible_parent(m.DecisionEvent),
        ),
    }
    conditions[m.RecordEvent] = m.RecordEvent.org_id == org_id
    conditions[NegotiationItem] = and_(NegotiationItem.org_id == org_id, NegotiationItem.meeting_id.in_(meetings))
    conditions[CopilotTurn] = and_(
        CopilotTurn.org_id == org_id, CopilotTurn.meeting_id.in_(meetings), CopilotTurn.user_id == actor.user_id
    )
    # Minutes and follow-up approvals inherit their meeting's visibility (follow-up ids are "{meeting}:{entity}").
    art = m.Approval.artifact_id
    conditions[m.Approval] = and_(
        m.Approval.org_id == org_id,
        or_(
            m.Approval.artifact_type.not_in(("minutes", "followup")),
            and_(m.Approval.artifact_type == "minutes", art.in_(meetings)),
            and_(m.Approval.artifact_type == "followup", _followup_meeting_id(art).in_(meetings)),
        ),
    )
    conditions[m.LedgerNote] = and_(m.LedgerNote.org_id == org_id, visible_parent(m.LedgerNote))
    for model in (m.Speaker, m.TranscriptSegment, m.Topic, m.ConsentRecord, m.OffRecordGap, m.AgreedPointSet):
        conditions[model] = model.meeting_id.in_(meetings)
    for model in (m.ActionItem, m.Commitment, m.Decision, m.Evidence, m.ProviderCall, m.Risk):
        org = model.org_id == org_id
        if model in (m.Evidence, m.ProviderCall):
            # Older rows can be attributed through a meeting.
            org = or_(org, and_(model.org_id.is_(None), model.meeting_id.in_(meetings)))
        if model is m.ProviderCall and (actor.user_id is None or actor.role == m.UserRole.ADMIN.value):
            # shortcut: provider call sites do not pass org_id yet, so unattributed calls are shown to the
            # shared-key actor and admins (privacy audit); attribute calls at the source before multi-tenant hosting.
            org = or_(org, and_(model.org_id.is_(None), model.meeting_id.is_(None)))
        conditions[model] = and_(org, visible_parent(model))
    return tuple(
        with_loader_criteria(model, criterion, include_aliases=True, propagate_to_loaders=False)
        for model, criterion in conditions.items()
    )


@contextmanager
def scoped_session(actor: OrgUser) -> Iterator[Session]:
    """Bind policy to one session. Background jobs use their own sessions."""
    with new_session() as db:
        db.info["actor"] = actor
        criteria = _criteria(actor)

        @event.listens_for(db, "do_orm_execute")
        def apply_scope(state: ORMExecuteState) -> None:
            if state.is_orm_statement and not state.is_column_load:
                state.statement = state.statement.options(*criteria)

        yield db


def resolve_org(db: Session, org_id: str, requested: str | None = None) -> m.Organization:
    from fastapi import HTTPException

    if requested and requested != org_id:
        raise HTTPException(404, "Organization not found")
    organization = db.scalar(select(m.Organization).where(m.Organization.id == org_id))
    if organization is None:
        raise HTTPException(404, "Organization not found")
    return organization


def require_record(db: Session, model, record_id: str):
    from fastapi import HTTPException

    row = db.get(model, record_id)
    if row is None:
        raise HTTPException(404, "Record not found")
    return row


def require_owner(actor: OrgUser, owner_id: str | None) -> None:
    from fastapi import HTTPException

    if actor.user_id and actor.user_id != owner_id and actor.role != m.UserRole.ADMIN.value:
        raise HTTPException(403, "Only the owner or an administrator can change this record.")


def update_visibility(db: Session, actor: OrgUser, meeting_id: str, visibility: m.Visibility) -> m.Meeting:
    meeting = require_record(db, m.Meeting, meeting_id)
    require_owner(actor, meeting.created_by_id)
    meeting.visibility = visibility.value
    db.commit()
    return meeting


def rename_meeting(db: Session, actor: OrgUser, meeting_id: str, title: str) -> m.Meeting:
    meeting = require_record(db, m.Meeting, meeting_id)
    require_owner(actor, meeting.created_by_id)
    meeting.title = title
    db.commit()
    return meeting
