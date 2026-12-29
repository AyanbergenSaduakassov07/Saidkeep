"""Live captions API.

Host (API key, like every /api route): start, end, audio WebSocket, viewer links.
Viewer (/api/live/view/*): snapshot + SSE stream, open to a valid join token
or the API key. The auth middleware skips /api/live/view/ and the audio
WebSocket, so both check access here.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import time
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy.orm import Session

from .. import auth
from ..ai.router import installation_local_only
from ..database import Meeting, MeetingSource, MeetingStatus, TranscriptSegment
from ..database.models import LiveSession, SegmentTranslation, Visibility
from ..live import access
from ..live.asr import get_asr
from ..live.connectors import AUDIO_PATH, create_connector, decode_audio
from ..live.connectors.base import ConnectorError, ConnectorUnavailableError, LiveConnection, audio_secret, token_digest
from ..live.eventlog import CLOSED
from ..live.languages import codes, languages
from ..live.session import LiveRuntime, get_runtime, start_runtime
from ..live.translate import get_translator
from ..meetings.audit import AccessEvent
from ..meetings.live_access import guest_org, live_host, viewer_still_allowed
from ..meetings.negotiation import MAX_TEXT, new_item
from ..meetings.scope import require_record, resolve_org, scoped_session
from .limits import limit_live_view, limit_upload
from .scoping import request_db as get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/live", tags=["live"])

MAX_FRAME_BYTES = 64 * 1024  # 2 s of 16 kHz PCM16; the client sends ~100 ms frames
KEEPALIVE_S = 15.0
RECHECK_S = 15.0  # a revoked or expired link stops streaming within this long
CONNECTOR_RECHECK_S = 1.0

# Like live runtimes, connections belong to the server process that started them.
_connections: dict[str, LiveConnection] = {}
_browser_audio: dict[str, int] = {}  # sessions with a host mic socket open; one audio source at a time
LEAVE_BACKOFF_S = (5.0, 30.0, 120.0)
_retry_tasks: set[asyncio.Task] = set()


class StartIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    consent_confirmed: bool = False
    source_language: str | None = None
    org_id: str | None = None
    red_lines: list[Annotated[str, Field(max_length=MAX_TEXT)]] = Field(default_factory=list, max_length=20)


class StartOut(BaseModel):
    session_id: str
    meeting_id: str
    viewer_token: str
    asr: str
    translator: str | None


class LinkOut(BaseModel):
    viewer_token: str


class ConnectIn(BaseModel):
    meeting_url: str = Field(min_length=1, max_length=4096)
    consent: StrictBool = False


def _validate_lang(lang: str | None) -> str | None:
    if lang and lang not in codes():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unsupported language '{lang}'.")
    return lang or None


async def _viewer_access(request: Request, session_id: str, token: str | None):
    try:
        actor = await auth.current_org_user(request)
        guest = False
    except HTTPException as exc:
        if exc.status_code != 401 or "authorization" in request.headers:
            raise
        actor = guest_org(session_id, token)
        guest = True
    with scoped_session(actor) as db:
        row = require_record(db, LiveSession, session_id)
    request.state.org_user = actor
    request.state.guest = guest
    request.state.access_event = AccessEvent("view", "live_session", session_id)
    return actor, row, guest


@router.get("/languages")
async def list_languages() -> list[dict]:
    return languages()


@router.post("/sessions", response_model=StartOut, status_code=201, dependencies=[Depends(limit_upload)])
async def start_session(body: StartIn, db: Session = Depends(get_db)) -> StartOut:
    if not body.consent_confirmed:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Confirm that everyone in the meeting agreed to live captioning (consent_confirmed=true).",
        )
    source = _validate_lang(body.source_language)
    organization = resolve_org(db, db.info["actor"].org_id, body.org_id)
    now = datetime.now(UTC)
    meeting = Meeting(
        org_id=organization.id,
        title=body.title,
        status=MeetingStatus.RECORDING.value,
        source=MeetingSource.LIVE.value,
        language=source,
        actual_start=now,
        consent_confirmed_at=now,
        created_by_id=db.info["actor"].user_id,
    )
    db.add(meeting)
    db.flush()
    row = LiveSession(meeting_id=meeting.id, org_id=organization.id, source_language=source)
    db.add(row)
    for text in filter(str.strip, body.red_lines):
        db.add(new_item(organization.id, meeting.id, "red_line", text, db.info["actor"].user_id))
    db.commit()
    try:
        asr, translator = get_asr(db=db, org_id=organization.id), get_translator()
        await start_runtime(row, asr, translator)
    except Exception as exc:
        logger.exception("Could not start live session %s", row.id)
        db.delete(row)
        db.delete(meeting)
        db.commit()
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"Live captioning is unavailable: {exc}") from exc
    token = access.issue_token(db, row.id)
    return StartOut(
        session_id=row.id, meeting_id=meeting.id, viewer_token=token, asr=asr.name, translator=translator.name
    )


@router.post("/sessions/{session_id}/end")
async def end_session(session_id: str, db: Session = Depends(get_db)) -> dict:
    row = live_host(db, db.info["actor"], session_id)
    runtime = get_runtime(session_id)
    bot_removed = await _leave_ending_session(session_id)
    if runtime is not None:
        await runtime.end()
    if not bot_removed:
        raise HTTPException(502, "Live session ended. Retry DELETE on its meeting connector to remove the bot.")
    return {"session_id": session_id, "meeting_id": row.meeting_id, "state": "ended"}


@router.post("/sessions/{session_id}/links", response_model=LinkOut)
async def new_link(session_id: str, db: Session = Depends(get_db)) -> LinkOut:
    live = live_host(db, db.info["actor"], session_id)
    meeting = require_record(db, Meeting, live.meeting_id)
    if meeting.visibility == Visibility.PRIVATE.value or meeting.source_acl_user_ids is not None:
        raise HTTPException(403, "This meeting cannot be shared with guests.")
    return LinkOut(viewer_token=access.issue_token(db, session_id))


@router.post("/sessions/{session_id}/links/revoke")
async def revoke_links(session_id: str, db: Session = Depends(get_db)) -> dict:
    live_host(db, db.info["actor"], session_id)
    return {"revoked": access.revoke_all(db, session_id)}


@router.websocket("/sessions/{session_id}/audio")
async def audio_ingest(websocket: WebSocket, session_id: str) -> None:
    try:
        actor = await auth.current_org_user(websocket)
        if not actor.can_write:
            raise HTTPException(403)
        origin = websocket.headers.get("origin")
        if (
            origin
            and (websocket.cookies.get(auth.SESSION_COOKIE) or websocket.cookies.get(auth.LEGACY_SESSION_COOKIE))
            and origin not in websocket.app.state.allowed_origins
            and origin != f"{'https' if websocket.url.scheme == 'wss' else 'http'}://{websocket.url.netloc}"
        ):
            raise HTTPException(403)
        with scoped_session(actor) as db:
            live_host(db, actor, session_id)
    except HTTPException as exc:
        await websocket.close(code={401: 4401, 403: 4403}.get(exc.status_code, 4404))
        return
    runtime = get_runtime(session_id)
    if runtime is None:
        await websocket.close(code=4404)
        return
    if session_id in _connections:
        await websocket.close(code=4409)  # the meeting bot is the audio source
        return
    await websocket.accept()
    _browser_audio[session_id] = _browser_audio.get(session_id, 0) + 1
    try:
        while not runtime.ending:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
            data = message.get("bytes")
            if data is None:
                continue
            if len(data) > MAX_FRAME_BYTES:
                await websocket.close(code=1009)
                break
            await runtime.ingest(data)
    except WebSocketDisconnect:
        pass  # the host may reconnect; ending is explicit
    finally:
        left = _browser_audio.get(session_id, 1) - 1
        if left > 0:
            _browser_audio[session_id] = left
        else:
            _browser_audio.pop(session_id, None)


async def _retry_leave(session_id: str, connection: LiveConnection) -> None:
    for delay in LEAVE_BACKOFF_S:
        await asyncio.sleep(delay)
        try:
            await connection.leave(retry=False)
        except ConnectorError as exc:
            logger.warning("Meeting bot leave retry failed for live session %s: %s", session_id, exc)
            continue
        if _connections.get(session_id) is connection:
            _connections.pop(session_id)
        return
    logger.error("Meeting bot for live session %s may still be in the meeting; remove it in Recall.", session_id)


async def shutdown_connectors() -> None:
    """Remove every bot on server shutdown so a deploy cannot strand a paid bot."""
    for session_id in list(_connections):
        try:
            await _stop_connector(session_id, retry=True)
        except ConnectorError as exc:
            logger.error("Could not remove the meeting bot for live session %s on shutdown: %s", session_id, exc)


async def _stop_connector(session_id: str, *, retry: bool = False) -> None:
    connection = _connections.get(session_id)
    if connection is None:
        return
    try:
        await connection.leave(retry=retry)
    except ConnectorError:
        task = asyncio.create_task(_retry_leave(session_id, connection))
        _retry_tasks.add(task)
        task.add_done_callback(_retry_tasks.discard)
        raise
    if _connections.get(session_id) is connection:
        _connections.pop(session_id)


async def _leave_ending_session(session_id: str) -> bool:
    try:
        await _stop_connector(session_id, retry=True)
    except ConnectorError as exc:
        logger.warning("Could not remove the meeting bot for live session %s: %s", session_id, exc)
        return False
    return True


async def _watch_connector(runtime: LiveRuntime, connection: LiveConnection) -> None:
    while not connection.stopping and not runtime.ending:
        await asyncio.sleep(CONNECTOR_RECHECK_S)
    if not connection.stopping:
        await _leave_ending_session(runtime.session_id)


def _validate_meeting_url(raw: str) -> None:
    try:
        url = urlsplit(raw)
        if (
            url.scheme == "https"
            and url.hostname
            and not (url.username or url.password)
            and not any(char.isspace() or not char.isprintable() for char in raw)
        ):
            return
    except ValueError:
        pass
    raise HTTPException(422, "Provide a valid HTTPS meeting URL.")


@router.post("/sessions/{session_id}/connectors", status_code=201, dependencies=[Depends(limit_upload)])
async def connect_meeting(session_id: str, body: ConnectIn, db: Session = Depends(get_db)) -> dict:
    row = live_host(db, db.info["actor"], session_id)
    if not body.consent:
        raise HTTPException(422, "Confirm that everyone agreed to live captioning by the meeting bot (consent=true).")
    _validate_meeting_url(body.meeting_url)
    runtime = get_runtime(session_id)
    if runtime is None or runtime.ending:
        raise HTTPException(409, "This live session has ended.")
    if session_id in _connections:
        raise HTTPException(409, "This live session already has a meeting connector.")
    if _browser_audio.get(session_id):
        raise HTTPException(409, "Stop the browser microphone before attaching the meeting bot.")
    logger.info(
        "Meeting bot consent confirmed: session=%s org=%s user=%s", session_id, row.org_id, db.info["actor"].user_id
    )

    token, digest = audio_secret()
    try:
        connector = create_connector(
            route_prefix=router.prefix, token=token, org_id=row.org_id, meeting_id=row.meeting_id
        )
    except ConnectorUnavailableError as exc:
        raise HTTPException(503, str(exc)) from exc
    connection = LiveConnection(connector, digest)
    _connections[session_id] = connection
    try:
        async with connection.lock:
            connection.handle = await connector.join(body.meeting_url, session_id)
            connection.watcher = asyncio.create_task(_watch_connector(runtime, connection))
    except ConnectorError as exc:
        raise HTTPException(502, str(exc)) from exc
    finally:
        if connection.handle is None and _connections.get(session_id) is connection:
            connection.stopping = True
            _connections.pop(session_id)
    if connection.stopping or runtime.ending:
        raise HTTPException(409, "The meeting connector is closing.")
    return {"session_id": session_id, "state": "joining"}


@router.delete("/sessions/{session_id}/connectors", status_code=204)
async def disconnect_meeting(session_id: str, db: Session = Depends(get_db)) -> None:
    live_host(db, db.info["actor"], session_id)
    try:
        await _stop_connector(session_id)
    except ConnectorError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.websocket(AUDIO_PATH)
async def connector_audio(websocket: WebSocket, session_id: str) -> None:
    token = websocket.query_params.get("token", "")
    # Uvicorn logs the query string when it accepts or rejects an upgrade.
    websocket.scope["query_string"] = b""
    connection = _connections.get(session_id)
    if (
        connection is None
        or connection.stopping
        or not token
        or len(token) > 128
        or not hmac.compare_digest(connection.token_hash, token_digest(token))
    ):
        await websocket.close(code=4401)
        return
    runtime = get_runtime(session_id)
    if runtime is None or runtime.ending:
        await websocket.close(code=4404)
        return
    if connection.streaming:
        await websocket.close(code=1013)
        return
    connection.streaming = True
    try:
        await websocket.accept()
        await _receive_connector_audio(websocket, runtime, connection)
    except WebSocketDisconnect:
        pass
    finally:
        connection.streaming = False


async def _receive_connector_audio(websocket: WebSocket, runtime: LiveRuntime, connection: LiveConnection) -> None:
    while not runtime.ending and not connection.stopping:
        try:
            message = await asyncio.wait_for(websocket.receive(), timeout=CONNECTOR_RECHECK_S)
        except TimeoutError:
            continue
        if message["type"] == "websocket.disconnect":
            return
        if runtime.ending or connection.stopping:
            break
        try:
            audio = decode_audio(message.get("text") or "", MAX_FRAME_BYTES)
        except OverflowError:
            await websocket.close(code=1009)
            return
        except ValueError:
            await websocket.close(code=1007)
            return
        if audio:
            await runtime.ingest(audio)
    await websocket.close(code=1000)


@router.get("/view/{session_id}/snapshot", dependencies=[Depends(limit_live_view)])
async def snapshot(
    request: Request,
    session_id: str,
    t: str | None = Query(None),
    lang: str | None = Query(None),
) -> dict:
    actor, row, _ = await _viewer_access(request, session_id, t)
    lang = _validate_lang(lang)
    runtime = get_runtime(session_id)
    last_seq = runtime.log.seq if runtime else 0  # taken before the read, so nothing falls between
    with scoped_session(actor) as db:
        meeting = db.query(Meeting).filter_by(id=row.meeting_id).first()
        segments = (
            db.query(TranscriptSegment).filter_by(meeting_id=row.meeting_id).order_by(TranscriptSegment.sequence).all()
        )
        translated: dict[str, str] = {}
        if lang and segments:
            rows = (
                db.query(SegmentTranslation)
                .filter(
                    SegmentTranslation.segment_id.in_([s.id for s in segments]), SegmentTranslation.target_lang == lang
                )
                .order_by(SegmentTranslation.revision)
                .all()
            )
            translated = {r.segment_id: r.text for r in rows}  # highest revision wins
    return {
        "session_id": session_id,
        "meeting_id": row.meeting_id,
        "title": meeting.title if meeting else "",
        "state": row.state if runtime is None else "live",
        "source_language": row.source_language,
        "local_only": installation_local_only(),
        "last_seq": last_seq,
        "segments": [
            {
                "segment_id": s.id,
                "sequence": s.sequence,
                "text": s.text,
                "language": s.language,
                "start_ms": s.start_ms,
                "end_ms": s.end_ms,
                "translation": translated.get(s.id),
            }
            for s in segments
        ],
    }


def _wanted(event, lang: str | None) -> bool:
    if event.type == "translation.final":
        return event.data.get("lang") == lang
    if event.type == "translation.failed":
        return lang in event.data.get("langs", [])
    return True


async def _stream(runtime, after: int, lang: str | None, recheck=None):
    backlog, queue = runtime.log.subscribe(after)
    runtime.join(lang)
    checked = time.monotonic()
    try:
        for event in backlog:
            if _wanted(event, lang):
                yield event.sse()
        while True:
            if recheck is not None and time.monotonic() - checked > RECHECK_S:
                if not recheck():
                    return
                checked = time.monotonic()
            try:
                event = await asyncio.wait_for(queue.get(), KEEPALIVE_S)
            except TimeoutError:
                yield ": keepalive\n\n"
                continue
            if event is CLOSED:
                return
            if _wanted(event, lang):
                yield event.sse()
    finally:
        runtime.log.unsubscribe(queue)
        runtime.leave(lang)


@router.get("/view/{session_id}/events")
async def events(
    request: Request,
    session_id: str,
    t: str | None = Query(None),
    lang: str | None = Query(None),
    after: int = Query(0, ge=0),
    last_event_id: str | None = Header(None),
) -> StreamingResponse:
    actor, _, guest = await _viewer_access(request, session_id, t)

    def recheck() -> bool:
        return viewer_still_allowed(actor, session_id, t, guest)

    lang = _validate_lang(lang)
    runtime = get_runtime(session_id)
    if runtime is None:
        raise HTTPException(status.HTTP_410_GONE, "This live session has ended.")
    if last_event_id and last_event_id.isdigit():
        after = int(last_event_id)  # EventSource reconnect resumes from the last event it saw
    return StreamingResponse(
        _stream(runtime, after, lang, recheck),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
