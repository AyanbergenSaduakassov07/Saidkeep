"""API-key authentication.

One deployment serves one team, guarded by one key (``SAIDKEEP_API_KEY``).
Agents and scripts send ``Authorization: Bearer <key>``. The browser exchanges
the key once at ``POST /api/session`` for an HttpOnly, SameSite=Strict cookie,
so ``<audio src>`` and the OpenAPI page work without the key living in JS.

Without a key the server is open, which is only acceptable on loopback:
``require_safe_bind`` refuses to start on any other interface. Per-user
accounts are on the roadmap; this is the control that must exist before them.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import time
from http.cookies import SimpleCookie

from anyio import CancelScope
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .database import new_session
from .database.models import UserRole
from .meetings.accounts import OrgUser, authenticate, legacy_actor, teams_enabled
from .meetings.audit import record_access

logger = logging.getLogger(__name__)

API_KEY_ENV = "SAIDKEEP_API_KEY"
SESSION_COOKIE = "saidkeep_session"
LEGACY_SESSION_COOKIE = "meetingos_session"  # set before the rename; still accepted
MIN_KEY_LENGTH = 16
SESSION_MAX_AGE_S = 7 * 24 * 3600
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

PROTECTED_PREFIXES = ("/api", "/mcp", "/docs", "/redoc", "/openapi.json")
# Login has to be reachable without credentials, or nobody can log in.
PUBLIC_PATHS = frozenset({"/api/session", "/api/session/magic", "/api/session/magic/consume"})
# Guest caption viewers: these routes accept a join token or the key, and check it themselves.
SELF_CHECKED_PREFIXES = ("/api/live/view/", "/api/guest/agreed/")


def configured_key() -> str | None:
    return os.environ.get(API_KEY_ENV, "").strip() or None


def _session_token(key: str) -> str:
    # Derived, not the key: a leaked cookie cannot be replayed as a bearer key,
    # and rotating the key logs every browser out.
    return hmac.new(key.encode(), b"meetingos-session-v1", hashlib.sha256).hexdigest()


def _matches(candidate: str | None, expected: str) -> bool:
    return bool(candidate) and secrets.compare_digest(candidate.encode(), expected.encode())


def _bearer(headers: dict[bytes, bytes]) -> str | None:
    value = headers.get(b"authorization", b"").decode("latin-1")
    scheme, _, token = value.partition(" ")
    return token.strip() if scheme.lower() == "bearer" else None


def _cookie(headers: dict[bytes, bytes]) -> str | None:
    raw = headers.get(b"cookie", b"").decode("latin-1")
    jar = SimpleCookie(raw) if raw else {}
    morsel = jar.get(SESSION_COOKIE) or jar.get(LEGACY_SESSION_COOKIE)
    return morsel.value if morsel else None


def is_authenticated(headers: dict[bytes, bytes], key: str) -> bool:
    return _matches(_bearer(headers), key) or _matches(_cookie(headers), _session_token(key))


def has_access(headers: dict[bytes, bytes]) -> bool:
    """True when no key is configured or the request carries it. For routes the middleware skips."""
    key = configured_key()
    return key is None or is_authenticated(headers, key)


def _is_protected(path: str) -> bool:
    if path in PUBLIC_PATHS or path.startswith(SELF_CHECKED_PREFIXES):
        return False
    return any(path == p or path.startswith(p + "/") for p in PROTECTED_PREFIXES)


LISTEN_DEDUP_SECONDS = 30.0


class ApiKeyMiddleware:
    """Pure ASGI so streaming responses (MCP over HTTP) pass through untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._recent_listens: dict[tuple[object, ...], float] = {}

    def _should_record_access(
        self, actor: OrgUser, event, ip: str | None, *, guest: bool
    ) -> bool:
        if event.action != "listen":
            return True
        now = time.monotonic()
        if len(self._recent_listens) > 1024:
            cutoff = now - LISTEN_DEDUP_SECONDS
            self._recent_listens = {k: ts for k, ts in self._recent_listens.items() if ts > cutoff}
        key = (actor.org_id, actor.user_id, event.object_type, event.object_id, ip, guest)
        last = self._recent_listens.get(key)
        if last is not None and now - last < LISTEN_DEDUP_SECONDS:
            return False
        self._recent_listens[key] = now
        return True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        connection = HTTPConnection(scope)
        if _is_protected(connection.url.path):
            try:
                await current_org_user(connection)
            except HTTPException as exc:
                await JSONResponse({"detail": exc.detail}, exc.status_code, exc.headers)(scope, receive, send)
                return

        async def audit_access() -> None:
            event = getattr(connection.state, "access_event", None)
            actor = getattr(connection.state, "org_user", None)
            if event and actor:
                ip = connection.client.host if connection.client else None
                guest = getattr(connection.state, "guest", False)
                if self._should_record_access(actor, event, ip, guest=guest):
                    await run_in_threadpool(record_access, actor, event, ip, guest=guest)

        audit_after_response = False

        async def audited_send(message: Message) -> None:
            nonlocal audit_after_response
            if message["type"] == "http.response.start" and 200 <= message["status"] < 300:
                audit_after_response = getattr(connection.state, "defer_access_audit", False)
                if not audit_after_response:
                    await audit_access()
            await send(message)

        try:
            await self.app(scope, receive, audited_send)
        finally:
            if audit_after_response:
                # The route has unwound its session, even if the client disconnected.
                with CancelScope(shield=True):
                    await audit_access()


def _legacy_actor() -> OrgUser:
    with new_session() as db:
        return legacy_actor(db)


async def current_org_user(connection: HTTPConnection) -> OrgUser:
    """Resolve identity from this connection and never from caller-supplied org IDs."""
    actor = getattr(connection.state, "org_user", None)
    if actor is not None:
        return actor
    headers = dict(connection.scope["headers"])
    if teams_enabled():
        actor = await run_in_threadpool(authenticate, _bearer(headers), _cookie(headers))
    elif has_access(headers):
        try:
            actor = await run_in_threadpool(_legacy_actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if actor is None:
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    connection.state.org_user = actor
    return actor


def require_safe_bind(host: str) -> None:
    """Exit before serving if the bind would expose an open or weakly keyed API."""
    if teams_enabled():
        return
    if host in LOOPBACK_HOSTS:
        if configured_key() is None:
            logger.warning("%s not set: API is open to anything on this machine.", API_KEY_ENV)
        return
    key = configured_key()
    if key is None or len(key) < MIN_KEY_LENGTH:
        raise SystemExit(
            f"Refusing to bind {host}: set {API_KEY_ENV} to at least {MIN_KEY_LENGTH} characters "
            "(generate one with `just gen-key`). Meeting audio and transcripts must not be served "
            "unauthenticated beyond this machine."
        )


# -- session endpoints -------------------------------------------------------

router = APIRouter(prefix="/api/session", tags=["auth"])


class LoginRequest(BaseModel):
    api_key: str | None = Field(None, min_length=1, max_length=512)
    organization: str | None = Field(None, min_length=1, max_length=100)
    email: str | None = Field(None, min_length=3, max_length=254)
    password: str | None = Field(None, min_length=1, max_length=512)


class SessionOut(BaseModel):
    auth_required: bool
    authenticated: bool
    teams: bool | None = None
    org_id: str | None = None
    user_id: str | None = None  # absent for the shared-key caller
    role: str | None = None
    is_admin: bool | None = None  # same rule as require_admin: the shared-key caller (no user_id) counts as admin


async def _served_org_id(request: Request) -> str | None:
    try:
        return (await current_org_user(request)).org_id
    except HTTPException:
        return None  # several organisations and none pinned: status still answers


@router.get("", response_model=SessionOut, response_model_exclude_none=True)
async def session_status(request: Request) -> SessionOut:
    if teams_enabled():
        try:
            actor = await current_org_user(request)
        except HTTPException:
            return SessionOut(auth_required=True, authenticated=False, teams=True)
        admin = actor.user_id is None or actor.role == UserRole.ADMIN.value
        return SessionOut(
            auth_required=True,
            authenticated=True,
            teams=True,
            role=actor.role,
            is_admin=admin,
            org_id=actor.org_id,
            user_id=actor.user_id,
        )
    key = configured_key()
    if key is None:
        org_id = await _served_org_id(request)
        return SessionOut(auth_required=False, authenticated=True, is_admin=True, org_id=org_id)
    headers = {k.lower(): v for k, v in request.headers.raw}
    ok = is_authenticated(headers, key)
    org_id = await _served_org_id(request) if ok else None
    return SessionOut(auth_required=True, authenticated=ok, is_admin=True if ok else None, org_id=org_id)


@router.post("", status_code=status.HTTP_204_NO_CONTENT)
async def login(payload: LoginRequest, request: Request) -> Response:
    if teams_enabled():
        from .routes.accounts import password_login

        return await password_login(payload, request)
    key = configured_key()
    if key is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    if not _matches(payload.api_key, key):
        logger.warning("Failed login from %s", request.client.host if request.client else "unknown")
        return Response(status_code=status.HTTP_401_UNAUTHORIZED)
    return session_cookie(request, _session_token(key))


def session_cookie(request: Request, token: str) -> Response:
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_MAX_AGE_S,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
        path="/",
    )
    return response


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request) -> Response:
    if teams_enabled():
        from .meetings.accounts import credential_actor, revoke_credential

        with new_session() as db:
            actor = credential_actor(db, _cookie(dict(request.scope["headers"])), "session")
            if actor:
                revoke_credential(db, actor, actor.credential_id, "session")
                db.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(LEGACY_SESSION_COOKIE, path="/")
    return response
