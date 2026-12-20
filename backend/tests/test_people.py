"""People directory route."""

from fastapi.testclient import TestClient
from sqlalchemy import null

from backend.app import create_app
from backend.database import Organization, User
from backend.meetings.accounts import issue_credential


def test_people_requires_auth_and_lists_only_the_callers_org(db, monkeypatch):
    monkeypatch.setenv("SAIDKEEP_TEAMS", "1")
    org = Organization(name="Acme", slug="acme")
    other = Organization(name="Other", slug="other")
    db.add_all([org, other])
    db.flush()
    caller = User(org_id=org.id, email="aigerim@acme.kz", full_name="Aigerim")
    unnamed = User(org_id=org.id, email="unnamed@acme.kz", full_name="", is_active=null())
    foreign = User(org_id=other.id, email="person@other.kz", full_name="Other Person")
    inactive = User(org_id=org.id, email="inactive@acme.kz", full_name="Inactive", is_active=False)
    db.add_all([caller, unnamed, foreign, inactive])
    db.flush()
    db.refresh(unnamed)
    assert unnamed.is_active is None
    _, token = issue_credential(db, org.id, caller.id, "api")
    db.commit()

    with TestClient(create_app()) as client:
        assert client.get("/api/people").status_code == 401
        response = client.get("/api/people", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert sorted(response.json(), key=lambda person: person["id"]) == sorted(
        [
            {"id": caller.id, "name": "Aigerim", "is_active": True},
            {"id": unnamed.id, "name": None, "is_active": True},
            {"id": inactive.id, "name": "Inactive", "is_active": False},
        ],
        key=lambda person: person["id"],
    )
