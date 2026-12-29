"""Cross-meeting memory: earlier commitments by the same person, org-scoped and visibility-safe."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.database import (
    Commitment,
    Evidence,
    Meeting,
    MeetingStatus,
    Organization,
    Speaker,
    TranscriptSegment,
    User,
)
from backend.meetings import cross_memory
from backend.meetings.accounts import issue_credential
from backend.memory import index_meeting, reset_backends


@pytest.fixture(autouse=True)
def _fresh_memory_backend():
    reset_backends()
    yield
    reset_backends()


def _make_meeting(
    db,
    org: Organization,
    title: str,
    when: datetime,
    *,
    visibility: str = "org",
    created_by_id: str | None = None,
) -> Meeting:
    meeting = Meeting(
        org_id=org.id,
        title=title,
        status=MeetingStatus.COMPLETED.value,
        source="upload",
        language="en",
        scheduled_start=when,
        visibility=visibility,
        created_by_id=created_by_id,
    )
    db.add(meeting)
    db.flush()
    return meeting


def _add_commitment(
    db,
    org: Organization,
    meeting: Meeting,
    text: str,
    *,
    committer_id: str | None = None,
    speaker_label: str | None = None,
    status: str = "pending",
    start_ms: int = 12000,
) -> Commitment:
    speaker = None
    if speaker_label:
        speaker = Speaker(meeting_id=meeting.id, display_label=speaker_label)
        db.add(speaker)
        db.flush()

    segment = TranscriptSegment(
        meeting_id=meeting.id,
        sequence=0,
        start_ms=start_ms,
        end_ms=start_ms + 5000,
        text=text,
        speaker_id=speaker.id if speaker else None,
    )
    db.add(segment)
    db.flush()

    evidence = Evidence(
        org_id=org.id,
        meeting_id=meeting.id,
        claim_text=text,
        quote=text,
        confidence=0.9,
        verification_status="verified",
        owner_speaker_id=speaker.id if speaker else None,
    )
    evidence.cite(segment)
    db.add(evidence)
    db.flush()

    row = Commitment(
        org_id=org.id,
        meeting_id=meeting.id,
        committer_id=committer_id,
        text=text,
        status=status,
        evidence=evidence,
    )
    db.add(row)
    db.flush()
    return row


def test_matches_earlier_commitment_by_same_user(db):
    org = Organization(name="Acme", slug="acme-mem")
    db.add(org)
    db.flush()
    alice = User(org_id=org.id, email="alice@acme.kz", full_name="Alice Smith")
    bob = User(org_id=org.id, email="bob@acme.kz", full_name="Bob Jones")
    db.add_all([alice, bob])
    db.flush()

    now = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)
    earlier = _make_meeting(db, org, "Budget Sync", now - timedelta(days=21))
    current = _make_meeting(db, org, "Weekly Check-in", now)
    later = _make_meeting(db, org, "Future Planning", now + timedelta(days=7))

    prior_alice = _add_commitment(
        db,
        org,
        earlier,
        "I will send the updated vendor invoice to finance",
        committer_id=alice.id,
        start_ms=42000,
    )
    _add_commitment(
        db,
        org,
        earlier,
        "I will send the updated vendor invoice to finance",
        committer_id=bob.id,
    )
    _add_commitment(
        db,
        org,
        later,
        "I will send the updated vendor invoice to finance",
        committer_id=alice.id,
    )
    curr_alice = _add_commitment(
        db,
        org,
        current,
        "I will send the updated vendor invoice by Friday",
        committer_id=alice.id,
    )
    unowned = _add_commitment(
        db,
        org,
        current,
        "Someone will send the updated vendor invoice",
        committer_id=None,
    )
    db.commit()

    matches = cross_memory.find_prior_commitments_sync(db, org.id, current.id)

    assert curr_alice.id in matches
    assert len(matches[curr_alice.id]) == 1
    hit = matches[curr_alice.id][0]
    assert hit.prior_id == prior_alice.id
    assert hit.prior_meeting_id == earlier.id
    assert hit.prior_meeting_title == "Budget Sync"
    assert hit.days_ago == 21
    assert hit.owner_name == "Alice Smith"
    assert hit.start_ms == 42000
    assert hit.prior_status == "pending"
    assert unowned.id not in matches


def test_matches_by_speaker_name_when_no_user_id(db):
    org = Organization(name="Acme", slug="acme-speaker")
    db.add(org)
    db.flush()

    now = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)
    earlier = _make_meeting(db, org, "Kickoff", now - timedelta(days=14))
    current = _make_meeting(db, org, "Follow-up", now)

    prior = _add_commitment(
        db,
        org,
        earlier,
        "Prepare the security audit checklist for launch",
        speaker_label="Dana Karim",
    )
    curr = _add_commitment(
        db,
        org,
        current,
        "Prepare the security audit checklist before release",
        speaker_label="dana karim",
    )
    db.commit()

    matches = cross_memory.find_prior_commitments_sync(db, org.id, current.id)
    assert [m.prior_id for m in matches[curr.id]] == [prior.id]
    assert matches[curr.id][0].days_ago == 14


def test_retrieval_and_org_isolation_via_api(db, monkeypatch):
    import asyncio

    monkeypatch.setenv("SAIDKEEP_TEAMS", "1")
    org_a = Organization(name="Alpha", slug="alpha-mem")
    org_b = Organization(name="Beta", slug="beta-mem")
    db.add_all([org_a, org_b])
    db.flush()

    owner = User(org_id=org_a.id, email="owner@alpha.kz", full_name="Owner", department="Eng", role="admin")
    teammate = User(org_id=org_a.id, email="peer@alpha.kz", full_name="Peer", department="Eng")
    colleague = User(org_id=org_a.id, email="other@alpha.kz", full_name="Other", department="Finance")
    outsider = User(org_id=org_b.id, email="out@beta.kz", full_name="Owner", role="admin")
    db.add_all([owner, teammate, colleague, outsider])
    db.flush()

    now = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)
    private_earlier = _make_meeting(
        db, org_a, "Private 1:1", now - timedelta(days=21), visibility="private", created_by_id=owner.id
    )
    team_earlier = _make_meeting(
        db, org_a, "Eng Sync", now - timedelta(days=10), visibility="team", created_by_id=owner.id
    )
    beta_earlier = _make_meeting(
        db, org_b, "Beta Sync", now - timedelta(days=20), visibility="org", created_by_id=outsider.id
    )
    current = _make_meeting(
        db, org_a, "All Hands", now, visibility="org", created_by_id=owner.id
    )

    p_priv = _add_commitment(
        db,
        org_a,
        private_earlier,
        "Deliver the quarterly migration plan to leadership",
        committer_id=owner.id,
    )
    p_team = _add_commitment(
        db,
        org_a,
        team_earlier,
        "Deliver the quarterly migration plan draft",
        committer_id=owner.id,
    )
    _add_commitment(
        db,
        org_b,
        beta_earlier,
        "Deliver the quarterly migration plan to leadership",
        committer_id=outsider.id,
    )
    curr = _add_commitment(
        db,
        org_a,
        current,
        "Deliver the quarterly migration plan next week",
        committer_id=owner.id,
    )
    db.commit()

    # Index meetings so keyword retrieval path is exercised.
    class _FakeEmbedder:
        async def embed(self, texts: list[str]) -> list[list[float]]:
            return [[1.0, 0.0, 0.0] for _ in texts]

    fake = _FakeEmbedder()
    for m in (private_earlier, team_earlier, beta_earlier, current):
        asyncio.run(index_meeting(m.id, embedder=fake, db=db))

    headers = {
        u.id: {"Authorization": f"Bearer {issue_credential(db, u.org_id, u.id, 'api')[1]}"}
        for u in (owner, teammate, colleague, outsider)
    }
    db.commit()

    app = create_app()
    with TestClient(app) as client:
        # Owner sees both private and team earlier commitments, never org_b.
        r_owner = client.get(f"/api/meetings/{current.id}/memory", headers=headers[owner.id])
        assert r_owner.status_code == 200
        owner_ids = {m["prior_id"] for m in r_owner.json()["items"]}
        assert owner_ids == {p_priv.id, p_team.id}
        assert all(m["record_id"] == curr.id for m in r_owner.json()["items"])

        # Teammate sees team earlier commitment only, never private or org_b.
        r_peer = client.get(f"/api/meetings/{current.id}/memory", headers=headers[teammate.id])
        assert r_peer.status_code == 200
        peer_ids = {m["prior_id"] for m in r_peer.json()["items"]}
        assert peer_ids == {p_team.id}

        # Colleague in another department sees neither private nor team.
        r_col = client.get(f"/api/meetings/{current.id}/memory", headers=headers[colleague.id])
        assert r_col.status_code == 200
        assert r_col.json()["items"] == []

        # Outsider from another org gets 404 for Alpha's meeting.
        r_out = client.get(f"/api/meetings/{current.id}/memory", headers=headers[outsider.id])
        assert r_out.status_code == 404
