"""Negotiation ledger: red lines and concessions, org-scoped and never visible to guests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.auth import API_KEY_ENV
from backend.database import Meeting, Organization, ensure_default_org
from backend.database.models import LiveSession
from backend.database.negotiation import NegotiationItem
from backend.meetings import legal_hold, negotiation as svc, retention
from backend.routes import live as live_routes

KEY = "test-key-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {KEY}"}


@pytest.fixture
def env(monkeypatch, data_dir, db):
    monkeypatch.setenv(API_KEY_ENV, KEY)
    monkeypatch.setenv("SAIDKEEP_LIVE_ASR", "stub")
    monkeypatch.setattr(live_routes, "get_translator", lambda: SimpleNamespace(name="fake"))
    ensure_default_org()
    org = db.query(Organization).first()
    meeting = Meeting(org_id=org.id, title="Talks", status="ended")
    db.add(meeting)
    db.commit()
    with TestClient(create_app()) as client:
        yield client, meeting, org


def _url(meeting_id: str) -> str:
    return f"/api/meetings/{meeting_id}/negotiation"


def test_add_list_remove(env):
    client, meeting, _ = env
    url = _url(meeting.id)
    for kind, text in (("red_line", "No price below 40"), ("we_gave", "Net 60"), ("they_gave", "Free delivery")):
        assert client.post(url, json={"kind": kind, "text": f"  {text}  "}, headers=AUTH).status_code == 201
    items = client.get(url, headers=AUTH).json()["items"]
    assert [(i["kind"], i["text"]) for i in items] == [
        ("red_line", "No price below 40"),
        ("we_gave", "Net 60"),
        ("they_gave", "Free delivery"),
    ]
    assert client.delete(f"{url}/{items[1]['id']}", headers=AUTH).status_code == 204
    assert len(client.get(url, headers=AUTH).json()["items"]) == 2


@pytest.mark.parametrize("body", [{"kind": "other", "text": "x"}, {"kind": "we_gave", "text": "   "}])
def test_rejects_bad_input(env, body):
    client, meeting, _ = env
    assert client.post(_url(meeting.id), json=body, headers=AUTH).status_code == 422


def test_needs_auth_and_stays_in_its_org(env, db):
    client, meeting, org = env
    assert client.get(_url(meeting.id)).status_code == 401
    other = Organization(name="Other", slug="other")
    db.add(other)
    db.commit()
    foreign = Meeting(org_id=other.id, title="Theirs", status="ended")
    db.add(foreign)
    db.commit()
    with pytest.raises(svc.NegotiationNotFoundError):
        svc.add_item(db, org.id, foreign.id, "we_gave", "x", None)
    item = svc.add_item(db, other.id, foreign.id, "red_line", "secret", None)
    assert svc.list_items(db, org.id, foreign.id) == []
    with pytest.raises(svc.NegotiationNotFoundError):
        svc.remove_item(db, org.id, foreign.id, item.id)


def test_legal_hold_blocks_removal(env, db):
    client, meeting, org = env
    item = svc.add_item(db, org.id, meeting.id, "we_gave", "Net 60", None)
    legal_hold.place(db, meeting, reason="audit", placed_by="a")
    assert client.delete(f"{_url(meeting.id)}/{item.id}", headers=AUTH).status_code == 409


def test_red_lines_saved_with_the_session_and_hidden_from_guests(env, db):
    client, _, _ = env
    body = {"title": "Talks", "consent_confirmed": True, "red_lines": ["No exclusivity", "  "]}
    started = client.post("/api/live/sessions", json=body, headers=AUTH)
    assert started.status_code == 201, started.text
    session = started.json()
    items = client.get(_url(session["meeting_id"]), headers=AUTH).json()["items"]
    assert [(i["kind"], i["text"]) for i in items] == [("red_line", "No exclusivity")]
    token = session["viewer_token"]
    assert client.get(_url(session["meeting_id"]), params={"t": token}).status_code == 401
    snapshot = client.get(f"/api/live/view/{session['session_id']}/snapshot", params={"t": token})
    assert snapshot.status_code == 200 and "No exclusivity" not in snapshot.text
    client.post(f"/api/live/sessions/{session['session_id']}/end", headers=AUTH)
    assert db.get(LiveSession, session["session_id"]) is not None

    org = db.query(Organization).first()
    org.retention_days = 1
    db.get(Meeting, session["meeting_id"]).created_at = datetime.now(UTC) - timedelta(days=2)
    db.commit()
    assert retention.purge_expired(db, commit=True).meetings == 1
    assert db.query(NegotiationItem).filter_by(meeting_id=session["meeting_id"]).count() == 0


@pytest.mark.parametrize("role", ["board", "auditor"])
def test_read_only_roles_cannot_read_negotiation_ledger(env, db, monkeypatch, role):
    from backend.database.models import User
    from backend.meetings.accounts import issue_credential

    monkeypatch.delenv(API_KEY_ENV, raising=False)
    monkeypatch.setenv("SAIDKEEP_TEAMS", "1")
    client, meeting, org = env
    svc.add_item(db, org.id, meeting.id, "red_line", "Confidential floor price", None)
    user = User(org_id=org.id, email=f"{role}@example.com", full_name=role.title(), role=role)
    db.add(user)
    db.commit()
    _, token = issue_credential(db, org.id, user.id, "api")
    db.commit()

    response = client.get(_url(meeting.id), headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403
    assert "Confidential floor price" not in response.text
