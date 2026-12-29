"""Recall live connector tests with no vendor credentials or network."""

from __future__ import annotations

import base64
import json
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend import auth
from backend.app import create_app
from backend.database import Meeting, ProviderCall, UserRole
from backend.live import session as live_session
from backend.live.session import get_runtime
from backend.meetings.accounts import OrgUser
from backend.routes import live

MEETING_URL = "https://meet.google.com/abc-defg-hij"
BOT_ID = "a067ccfc-2c78-4317-8d41-7a2dd56334a9"
BODY = {"meeting_url": MEETING_URL, "consent": True}


@pytest.fixture
def host(monkeypatch, data_dir):
    monkeypatch.delenv(auth.API_KEY_ENV, raising=False)
    monkeypatch.delenv("SAIDKEEP_TEAMS", raising=False)
    monkeypatch.delenv("RECALL_API_KEY", raising=False)
    monkeypatch.setenv("SAIDKEEP_LIVE_ASR", "stub")
    monkeypatch.setenv("SAIDKEEP_PUBLIC_URL", "https://caption.example")
    monkeypatch.setattr(live, "get_translator", lambda: SimpleNamespace(name="stub"))
    with TestClient(create_app()) as client:
        response = client.post("/api/live/sessions", json={"title": "Standup", "consent_confirmed": True})
        assert response.status_code == 201
        path = f"/api/live/sessions/{response.json()['session_id']}"
        yield client, path, response.json()["meeting_id"]
        client.post(f"{path}/end")


@pytest.fixture
def vendor(host, monkeypatch, request):
    from backend.live.connectors import recall

    calls = []
    leave_responses = iter(getattr(request, "param", ()))

    def reply(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/api/v1/bot/":
            return httpx.Response(201, json={"id": BOT_ID})
        code, body = next(leave_responses, (200, {"id": BOT_ID}))
        return httpx.Response(code, json=body)

    client_class = httpx.AsyncClient
    monkeypatch.setattr(
        recall, "AsyncClient", lambda **kwargs: client_class(transport=httpx.MockTransport(reply), **kwargs)
    )
    monkeypatch.setenv("RECALL_API_KEY", "test-recall-key")
    monkeypatch.setenv("RECALL_REGION", "eu-central-1")
    return calls


def _join(client: TestClient, path: str, calls: list[httpx.Request]) -> str:
    response = client.post(f"{path}/connectors", json=BODY)
    assert response.status_code == 201, response.text
    request = calls[-1]
    assert str(request.url) == "https://eu-central-1.recall.ai/api/v1/bot/"
    assert request.headers["authorization"] == "test-recall-key"
    payload = json.loads(request.content)
    assert payload["meeting_url"] == MEETING_URL
    assert payload["bot_name"] == "Saidkeep notetaker (live captions)"
    recording = payload["recording_config"]
    assert recording["audio_mixed_raw"] == {}
    assert recording["retention"] is None
    (endpoint,) = recording["realtime_endpoints"]
    assert endpoint["type"] == "websocket"
    assert endpoint["events"] == ["audio_mixed_raw.data"]
    callback = urlsplit(endpoint["url"])
    assert callback.scheme == "wss" and callback.netloc == "caption.example"
    assert callback.path.endswith("/") and callback.query
    assert callback.query not in response.text
    return f"{callback.path}?{callback.query}"


def _frame(pcm: bytes) -> dict:
    return {
        "event": "audio_mixed_raw.data",
        "data": {"data": {"buffer": base64.b64encode(pcm).decode()}, "bot": {"id": BOT_ID}},
    }


def test_join_requires_explicit_consent_and_vendor_key(host):
    client, path, _ = host
    for consent in ({}, {"consent": False}, {"consent": "true"}):
        assert client.post(f"{path}/connectors", json={"meeting_url": MEETING_URL, **consent}).status_code == 422
    response = client.post(f"{path}/connectors", json=BODY)
    assert response.status_code == 503 and "RECALL_API_KEY" in response.text


def test_local_only_blocks_recall_connector(host, vendor, monkeypatch):
    client, path, _ = host
    monkeypatch.setenv("SAIDKEEP_MODEL_POLICY", "local_only")
    response = client.post(f"{path}/connectors", json=BODY)
    assert response.status_code == 503
    assert "SAIDKEEP_MODEL_POLICY" in response.text
    assert vendor == []


def test_audio_auth_order_reconnect_and_session_end(host, vendor, monkeypatch, db):
    client, path, meeting_id = host
    callback = _join(client, path, vendor)
    runtime = get_runtime(path.rsplit("/", 1)[-1])
    frames = []

    async def ingest(frame: bytes) -> None:
        frames.append(frame)

    monkeypatch.setattr(runtime, "ingest", ingest)
    with (
        pytest.raises(WebSocketDisconnect) as closed,
        client.websocket_connect(callback.split("?")[0] + "?token=wrong"),
    ):
        pass
    assert closed.value.code == 4401

    with client.websocket_connect(callback) as ws:
        ws.send_json(_frame(b"\x01\x00"))
        ws.send_json(_frame(b"\x02\x00"))
        ws.send_json(_frame(b"\x00\x00" * (live.MAX_FRAME_BYTES // 2 + 1)))
        assert ws.receive()["code"] == 1009

    with client.websocket_connect(callback) as ws:
        assert client.post(f"{path}/end").status_code == 200
        assert ws.receive()["code"] == 1000
    assert frames == [b"\x01\x00", b"\x02\x00"]
    assert [call.url.path for call in vendor] == ["/api/v1/bot/", f"/api/v1/bot/{BOT_ID}/leave_call/"]
    calls = db.query(ProviderCall).filter_by(meeting_id=meeting_id, provider="recall").all()
    assert {(call.operation, call.succeeded) for call in calls} == {("join", True), ("leave", True)}


@pytest.mark.parametrize(
    ("user_id", "role", "cross_org", "expected"),
    [
        ("another-host", UserRole.EMPLOYEE, False, 403),
        (None, UserRole.AUDITOR, False, 403),
        (None, UserRole.ADMIN, True, 404),
    ],
)
def test_only_writable_host_can_attach_or_detach(host, vendor, db, user_id, role, cross_org, expected):
    client, path, meeting_id = host
    org_id = db.get(Meeting, meeting_id).org_id
    actor = OrgUser("another-org" if cross_org else org_id, user_id=user_id, role=role.value)
    client.app.dependency_overrides[auth.current_org_user] = lambda: actor
    try:
        assert client.post(f"{path}/connectors", json=BODY).status_code == expected
        assert client.delete(f"{path}/connectors").status_code == expected
    finally:
        del client.app.dependency_overrides[auth.current_org_user]
    assert vendor == []


@pytest.mark.parametrize("vendor", [(), ((400, {"code": "cannot_command_completed_bot"}),)], indirect=True)
def test_delete_removes_bot_and_revokes_callback(host, vendor):
    client, path, _ = host
    callback = _join(client, path, vendor)
    assert client.post(f"{path}/connectors", json=BODY).status_code == 409
    assert client.delete(f"{path}/connectors").status_code == 204
    assert vendor[-1].url.path == f"/api/v1/bot/{BOT_ID}/leave_call/"
    assert client.delete(f"{path}/connectors").status_code == 204
    assert len(vendor) == 2
    with pytest.raises(WebSocketDisconnect) as closed, client.websocket_connect(callback):
        pass
    assert closed.value.code == 4401


@pytest.mark.parametrize("vendor", [((503, {}), (503, {}))], indirect=True)
def test_failed_session_end_leave_can_be_retried(host, vendor):
    client, path, _ = host
    callback = _join(client, path, vendor)
    response = client.post(f"{path}/end")
    assert response.status_code == 502 and "Live session ended." in response.text
    assert get_runtime(path.rsplit("/", 1)[-1]) is None
    assert len(vendor) == 3
    with pytest.raises(WebSocketDisconnect) as closed, client.websocket_connect(callback):
        pass
    assert closed.value.code == 4401
    assert client.delete(f"{path}/connectors").status_code == 204
    assert len(vendor) == 4


def test_idle_session_removes_bot(host, vendor, monkeypatch):
    client, path, _ = host
    callback = _join(client, path, vendor)
    with client.websocket_connect(callback) as ws:
        monkeypatch.setattr(live_session, "IDLE_END_S", 0)
        assert ws.receive()["code"] == 1000
    deadline = time.monotonic() + 5
    while len(vendor) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert [call.url.path for call in vendor] == ["/api/v1/bot/", f"/api/v1/bot/{BOT_ID}/leave_call/"]


def test_bot_and_browser_mic_are_exclusive_sources(host, vendor):
    client, path, _ = host
    with client.websocket_connect(f"{path}/audio"):
        response = client.post(f"{path}/connectors", json=BODY)
        assert response.status_code == 409
    _join(client, path, vendor)
    with pytest.raises(WebSocketDisconnect) as closed, client.websocket_connect(f"{path}/audio") as socket:
        socket.receive()
    assert closed.value.code == 4409


def test_shutdown_removes_attached_bots(host, vendor):
    import asyncio

    client, path, _ = host
    _join(client, path, vendor)
    asyncio.run(live.shutdown_connectors())
    assert vendor[-1].url.path.endswith("/leave_call/")
    assert not live._connections


@pytest.mark.parametrize("vendor", [((500, {}),)], indirect=True)
def test_failed_delete_schedules_a_background_retry(host, vendor, monkeypatch):
    client, path, _ = host
    _join(client, path, vendor)
    monkeypatch.setattr(live, "LEAVE_BACKOFF_S", (0.01,))
    assert client.delete(f"{path}/connectors").status_code == 502
    deadline = time.monotonic() + 3
    while live._connections and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not live._connections
