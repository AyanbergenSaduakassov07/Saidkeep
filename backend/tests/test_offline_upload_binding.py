"""Queued uploads: bound to the account that consented, and safe to send twice."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from backend import database
from backend.database import Meeting, Organization, User
from backend.database.migrations import run_migrations
from backend.meetings import accounts
from backend.tests.test_meeting_pipeline import _wav_bytes

PASSWORD = "correct horse battery"


@pytest.fixture
def org(db, monkeypatch) -> Organization:
    organization = Organization(name="Club", slug="club")
    db.add(organization)
    db.commit()
    monkeypatch.setenv("SAIDKEEP_ORG_ID", organization.id)
    return organization


@pytest.fixture
def client(data_dir, monkeypatch):
    monkeypatch.setattr("backend.routes.meetings.schedule_processing", lambda meeting_id: None)
    from backend.app import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


def _upload(client, **data):
    return client.post(
        "/api/meetings/upload",
        files={"file": ("m.wav", _wav_bytes(), "audio/wav")},
        data={"title": "Weekly", "consent_confirmed": "true", **data},
    )


def test_session_reports_the_org_it_serves(client, org):
    body = client.get("/api/session").json()
    assert body["org_id"] == org.id
    assert "user_id" not in body  # shared-key mode has no user


@pytest.mark.parametrize("expected", [{"expected_org_id": "someone-else"}, {"expected_user_id": "someone-else"}])
def test_upload_for_another_account_is_refused_and_stores_nothing(client, db, org, expected):
    response = _upload(client, **{"expected_org_id": org.id, **expected})

    assert response.status_code == 409
    assert db.query(Meeting).count() == 0


def test_same_upload_id_creates_one_meeting(client, db, org):
    data = {"expected_org_id": org.id, "client_upload_id": "a" * 32}
    first, second = _upload(client, **data), _upload(client, **data)

    assert (first.status_code, second.status_code) == (202, 202)
    assert second.json()["id"] == first.json()["id"]
    assert db.query(Meeting).count() == 1
    assert _upload(client, client_upload_id="b" * 32).json()["id"] != first.json()["id"]


def test_upload_id_is_scoped_to_the_account(client, db, org, monkeypatch):
    monkeypatch.setenv("SAIDKEEP_TEAMS", "1")
    ids = []
    for email in ("a@club.kz", "b@club.kz"):
        user = User(org_id=org.id, email=email, full_name=email, role="employee")
        db.add(user)
        db.commit()
        accounts.set_password(db, org.id, user.id, PASSWORD)
        db.commit()
        client.cookies.clear()
        login = {"organization": "club", "email": email, "password": PASSWORD}
        assert client.post("/api/session", json=login).status_code == 204
        session = client.get("/api/session").json()
        assert (session["org_id"], session["user_id"]) == (org.id, user.id)
        response = _upload(client, client_upload_id="c" * 32, expected_org_id=org.id, expected_user_id=user.id)
        assert response.status_code == 202
        ids.append(response.json()["id"])

    assert ids[0] != ids[1]


def test_existing_database_gains_the_upload_id(data_dir):
    engine = database.new_session().get_bind()
    with engine.begin() as connection:  # recreate the pre-upgrade schema
        connection.execute(text("DROP INDEX uq_meetings_client_upload"))
        connection.execute(text("ALTER TABLE meetings DROP COLUMN client_upload_id"))

    run_migrations(engine)
    run_migrations(engine)  # safe on every start

    assert "client_upload_id" in {c["name"] for c in inspect(engine).get_columns("meetings")}
    with engine.connect() as connection:
        names = connection.execute(text("SELECT name FROM sqlite_master WHERE type = 'index'")).scalars().all()
    assert "uq_meetings_client_upload" in names
