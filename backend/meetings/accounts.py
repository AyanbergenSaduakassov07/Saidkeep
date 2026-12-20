"""Account authentication and credential lifecycle."""

from __future__ import annotations

import hashlib
import os
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from .. import config
from ..database import Organization, User, new_session
from ..database.models import AccountCredential, UserRole

CredentialKind = Literal["api", "session", "magic", "telegram"]
TTL = {"session": timedelta(days=7), "magic": timedelta(minutes=15), "telegram": timedelta(minutes=15)}
MIN_PASSWORD_LENGTH = 12


@dataclass(frozen=True)
class OrgUser:
    org_id: str
    user_id: str | None = None
    role: str = UserRole.ADMIN.value
    department: str | None = None
    credential_id: str | None = None

    @property
    def can_write(self) -> bool:
        return self.role not in (UserRole.BOARD.value, UserRole.AUDITOR.value)


def teams_enabled() -> bool:
    return os.environ.get("SAIDKEEP_TEAMS") == "1"


def legacy_actor(db: Session) -> OrgUser:
    pinned = config.pinned_org_id()
    query = select(Organization.id)
    if pinned:
        query = query.where(Organization.id == pinned)
    ids = list(db.scalars(query.limit(2)))
    if len(ids) != 1:
        raise ValueError("SAIDKEEP_ORG_ID must identify the organization served in shared-key mode.")
    return OrgUser(ids[0])


def _actor(user: User, credential_id: str | None = None) -> OrgUser:
    return OrgUser(user.org_id, user.id, user.role, user.department, credential_id)


def find_account(db: Session, organization: str, email: str) -> User | None:
    return db.scalar(
        select(User)
        .join(Organization, Organization.id == User.org_id)
        .where(
            Organization.slug == organization.strip().lower(),
            Organization.is_active.is_(True),
            User.is_active.is_(True),
            func.unicode_casefold(User.email) == email.strip().casefold(),
        )
    )


def list_people(db: Session, org_id: str) -> list[tuple[str, str | None, bool]]:
    rows = db.execute(
        select(User.id, User.full_name, User.is_active).where(User.org_id == org_id).order_by(User.full_name)
    )
    return [(user_id, full_name or None, is_active is not False) for user_id, full_name, is_active in rows]


def _hash_password(password: str) -> str:
    return Argon2id(
        salt=secrets.token_bytes(16), length=32, iterations=3, lanes=4, memory_cost=65536
    ).derive_phc_encoded(password.encode())


def set_password(db: Session, org_id: str, user_id: str, password: str) -> None:
    if not MIN_PASSWORD_LENGTH <= len(password) <= 512:
        raise ValueError(f"Password must contain {MIN_PASSWORD_LENGTH} to 512 characters.")
    user = db.scalar(select(User).where(User.org_id == org_id, User.id == user_id))
    if user is None:
        raise ValueError("Account not found.")
    user.password_hash = _hash_password(password)
    db.execute(
        update(AccountCredential)
        .where(AccountCredential.org_id == org_id, AccountCredential.user_id == user_id)
        .values(revoked_at=datetime.now(UTC))
    )


def password_actor(db: Session, organization: str, email: str, password: str) -> OrgUser | None:
    user = find_account(db, organization, email)
    encoded = user.password_hash if user else None
    if encoded is None:
        _hash_password(password)  # comparable work for unknown and passwordless accounts
        return None
    try:
        Argon2id.verify_phc_encoded(password.encode(), encoded)
    except InvalidKey:
        return None
    return _actor(user)


def _digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def issue_credential(db: Session, org_id: str, user_id: str, kind: CredentialKind) -> tuple[str, str]:
    raw = secrets.token_urlsafe(32)
    ttl = TTL.get(kind)
    row = AccountCredential(
        org_id=org_id,
        user_id=user_id,
        kind=kind,
        token_hash=_digest(raw),
        expires_at=datetime.now(UTC) + ttl if ttl else None,
    )
    db.add(row)
    db.flush()
    return row.id, raw


def credential_actor(db: Session, raw: str | None, kind: CredentialKind) -> OrgUser | None:
    if not raw or len(raw) > 128:
        return None
    now = datetime.now(UTC)
    match = db.execute(
        select(User, AccountCredential.id)
        .join(AccountCredential, (AccountCredential.user_id == User.id) & (AccountCredential.org_id == User.org_id))
        .join(Organization, Organization.id == User.org_id)
        .where(
            AccountCredential.token_hash == _digest(raw),
            AccountCredential.kind == kind,
            AccountCredential.revoked_at.is_(None),
            or_(AccountCredential.expires_at.is_(None), AccountCredential.expires_at > now),
            User.is_active.is_(True),
            Organization.is_active.is_(True),
        )
    ).first()
    if not match:
        return None
    user, credential_id = match
    actor = _actor(user, credential_id)
    if kind == "magic" and not revoke_credential(db, actor, credential_id, kind):
        return None
    return actor


def revoke_credential(db: Session, actor: OrgUser, credential_id: str, kind: CredentialKind) -> bool:
    result = db.execute(
        update(AccountCredential)
        .where(
            AccountCredential.org_id == actor.org_id,
            AccountCredential.user_id == actor.user_id,
            AccountCredential.id == credential_id,
            AccountCredential.kind == kind,
            AccountCredential.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(UTC))
    )
    return result.rowcount == 1


def list_tokens(db: Session, actor: OrgUser) -> list[str]:
    return list(
        db.scalars(
            select(AccountCredential.id)
            .where(
                AccountCredential.org_id == actor.org_id,
                AccountCredential.user_id == actor.user_id,
                AccountCredential.kind == "api",
                AccountCredential.revoked_at.is_(None),
            )
            .order_by(AccountCredential.created_at.desc())
        )
    )


def authenticate(bearer: str | None, cookie: str | None) -> OrgUser | None:
    with new_session() as db:
        return credential_actor(db, bearer, "api") if bearer is not None else credential_actor(db, cookie, "session")
