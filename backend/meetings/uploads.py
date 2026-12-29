"""Uploads a client may queue and resend: bound to one account and safe to repeat."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..database import Meeting
from .accounts import OrgUser


def is_same_account(actor: OrgUser, expected_org_id: str | None, expected_user_id: str | None) -> bool:
    """False when the client consented under another account than the one now sending."""
    if expected_org_id is None and expected_user_id is None:
        return True
    return expected_org_id == actor.org_id and (expected_user_id or None) == actor.user_id


def find_upload(db: Session, actor: OrgUser, client_upload_id: str) -> Meeting | None:
    return db.scalar(
        select(Meeting).where(
            Meeting.org_id == actor.org_id,
            func.coalesce(Meeting.created_by_id, "") == (actor.user_id or ""),
            Meeting.client_upload_id == client_upload_id,
        )
    )
