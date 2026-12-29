"""Recall.ai meeting bot adapter."""

# https://docs.recall.ai/reference/bot_create and /docs/how-to-get-mixed-audio-real-time
# POST /api/v1/bot/ with Authorization: <key>, meeting_url, bot_name and
# recording_config.audio_mixed_raw + realtime_endpoints[{type, url, events}].
# audio_mixed_raw.data is JSON with data.data.buffer (base64 mono PCM S16LE, 16 kHz).
# POST /api/v1/bot/{id}/leave_call/ leaves. GET /api/v1/bot/{id}/ reads status_changes.
# https://docs.recall.ai/reference/errors: completed bots may return a 400 on leave.
# WebSocket callback URLs with query tokens need a slash before the question mark.

from __future__ import annotations

import base64
import json
import os
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from httpx import AsyncClient, RequestError, Response
from pydantic import BaseModel, ValidationError

from ...ai.router import PolicyError, enforce_installation
from ...meetings.egress_log import logged_call
from .base import ConnectorError, ConnectorUnavailableError

AUDIO_EVENT = "audio_mixed_raw.data"
AUDIO_PATH = "/sessions/{session_id}/connectors/audio/"
REGIONS = {"us-east-1", "us-west-2", "eu-central-1", "ap-northeast-1"}


class _StatusChange(BaseModel):
    code: str


class _Bot(BaseModel):
    id: UUID
    status_changes: tuple[_StatusChange, ...] = ()


class RecallConnector:
    def __init__(self, *, route_prefix: str, token: str, org_id: str, meeting_id: str) -> None:
        region = os.environ.get("RECALL_REGION", "us-east-1")
        if region not in REGIONS:
            raise ConnectorUnavailableError("RECALL_REGION must be a supported Recall region.")
        self._host = f"{region}.recall.ai"
        try:
            enforce_installation(self._host)
        except PolicyError as exc:
            raise ConnectorUnavailableError(str(exc)) from exc
        self._key = os.environ.get("RECALL_API_KEY", "").strip()
        if not self._key or not self._key.isascii() or not self._key.isprintable() or " " in self._key:
            raise ConnectorUnavailableError("Set a valid RECALL_API_KEY to use the meeting bot.")
        self._websocket_base = _websocket_base() + route_prefix
        self._token = token
        self._org_id = org_id
        self._meeting_id = meeting_id

    async def join(self, meeting_url: str, session_id: str) -> str:
        path = AUDIO_PATH.format(session_id=session_id)
        query = urlencode({"token": self._token})
        self._token = ""
        body = {
            "meeting_url": meeting_url,
            "bot_name": "Saidkeep notetaker (live captions)",
            # Backstop: a bot we lose track of still leaves on its own.
            "automatic_leave": {"waiting_room_timeout": 600, "noone_joined_timeout": 600, "everyone_left_timeout": 30},
            "recording_config": {
                "retention": None,
                "video_mixed_mp4": None,
                "audio_mixed_raw": {},
                "realtime_endpoints": [
                    {"type": "websocket", "url": f"{self._websocket_base}{path}?{query}", "events": [AUDIO_EVENT]}
                ],
            },
        }
        bot = await self._request("join", "POST", "", body=body)
        assert bot is not None
        return str(bot.id)

    async def leave(self, handle: str) -> None:
        await self._request("leave", "POST", f"{UUID(handle)}/leave_call/")

    async def status(self, handle: str) -> str | None:
        bot = await self._request("status", "GET", f"{UUID(handle)}/")
        assert bot is not None
        return bot.status_changes[-1].code if bot.status_changes else None

    async def _request(self, operation: str, method: str, path: str, *, body: dict | None = None) -> _Bot | None:
        with logged_call(
            "recall", operation, endpoint_host=self._host, org_id=self._org_id, meeting_id=self._meeting_id
        ):
            try:
                async with AsyncClient(timeout=10.0) as client:
                    response = await client.request(
                        method,
                        f"https://{self._host}/api/v1/bot/{path}",
                        headers={"Authorization": self._key},
                        json=body,
                    )
            except RequestError:
                raise ConnectorError("Could not reach Recall.") from None
            if operation == "leave" and _bot_left(response):
                return None
            if not response.is_success:
                raise ConnectorError(f"Recall returned HTTP {response.status_code}.")
            try:
                return _Bot.model_validate_json(response.content)
            except ValidationError:
                raise ConnectorError("Recall returned an invalid bot response.") from None


def _bot_left(response: Response) -> bool:
    if response.is_success or response.status_code == 404:
        return True
    if response.status_code != 400:
        return False
    try:
        error = response.json()
    except ValueError:
        return False
    return isinstance(error, dict) and error.get("code") == "cannot_command_completed_bot"


def _websocket_base() -> str:
    try:
        url = urlsplit(os.environ.get("SAIDKEEP_PUBLIC_URL", "").rstrip("/"))
        if url.scheme == "https" and url.hostname and not (url.username or url.password or url.query or url.fragment):
            return f"wss://{url.netloc}{url.path}"
    except ValueError:
        pass
    raise ConnectorUnavailableError("Set SAIDKEEP_PUBLIC_URL to the public HTTPS address for live captions.")


def decode_audio(message: str, max_bytes: int) -> bytes:
    """Decode a Recall event, allowing bounded room for its JSON metadata."""
    encoded_limit = 4 * ((max_bytes + 2) // 3)
    if len(message) > encoded_limit + 4096:
        raise OverflowError
    try:
        event = json.loads(message)
        if event["event"] != AUDIO_EVENT:
            return b""
        buffer = event["data"]["data"]["buffer"]
        if not isinstance(buffer, str):
            raise ValueError
        if len(buffer) > encoded_limit:
            raise OverflowError
        audio = base64.b64decode(buffer, validate=True)
    except (KeyError, TypeError, ValueError, RecursionError):
        raise ValueError("Invalid Recall audio event.") from None
    if len(audio) > max_bytes:
        raise OverflowError
    if len(audio) % 2:
        raise ValueError("Invalid PCM16 frame.")
    return audio
