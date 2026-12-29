"""Upgrade test: a v0.2.0-era SQLite database upgrades cleanly via init_db."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from sqlalchemy import inspect

from backend import config, database
from backend.database import (
    ActionItem,
    Commitment,
    Decision,
    Evidence,
    LedgerNote,
    Meeting,
    Organization,
    RecordEvent,
    Risk,
    Speaker,
    TranscriptSegment,
    User,
    new_session,
)
from backend.database.models import Base

_FIXTURE = Path(__file__).parent / "fixtures" / "v020_schema.sql"


def _seed_v020(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(_FIXTURE.read_text(encoding="utf-8"))
        conn.execute(
            "INSERT INTO organizations (id, name, slug, retention_days) "
            "VALUES ('org-1', 'Legacy Org', 'legacy-org', 365)"
        )
        conn.execute(
            "INSERT INTO users (id, org_id, email, full_name, role, timezone, is_active) "
            "VALUES ('user-1', 'org-1', 'alice@legacy.kz', 'Alice', 'admin', 'UTC', 1)"
        )
        conn.execute(
            "INSERT INTO meetings (id, org_id, title, status, source, visibility, created_by_id) "
            "VALUES ('mtg-1', 'org-1', 'Legacy Board', 'completed', 'upload', 'org', 'user-1')"
        )
        conn.execute(
            "INSERT INTO speakers (id, meeting_id, display_label, is_confirmed) "
            "VALUES ('spk-1', 'mtg-1', 'Alice', 1)"
        )
        conn.execute(
            "INSERT INTO transcript_segments (id, meeting_id, speaker_id, sequence, start_ms, end_ms, text) "
            "VALUES ('seg-1', 'mtg-1', 'spk-1', 0, 0, 5000, 'Approved Q4 budget')"
        )
        conn.execute(
            "INSERT INTO evidence (id, org_id, meeting_id, claim_text, quote, verification_status) "
            "VALUES ('ev-1', 'org-1', 'mtg-1', 'Approved Q4 budget', 'Approved Q4 budget', 'verified')"
        )
        conn.execute(
            "INSERT INTO decisions (id, org_id, meeting_id, title, status, evidence_id) "
            "VALUES ('dec-1', 'org-1', 'mtg-1', 'Approved Q4 budget', 'agreed', 'ev-1')"
        )
        conn.execute(
            "INSERT INTO action_items (id, org_id, meeting_id, title, priority, status, assignee_id, evidence_id) "
            "VALUES ('act-1', 'org-1', 'mtg-1', 'Send memo', 'medium', 'open', 'user-1', 'ev-1')"
        )
        conn.execute(
            "INSERT INTO risks (id, org_id, meeting_id, title, severity, status, evidence_id) "
            "VALUES ('rsk-1', 'org-1', 'mtg-1', 'Vendor delay', 'medium', 'open', 'ev-1')"
        )
        conn.execute(
            "INSERT INTO commitments (id, org_id, meeting_id, committer_id, text, status, evidence_id) "
            "VALUES ('cmt-1', 'org-1', 'mtg-1', 'user-1', 'Share deck', 'pending', 'ev-1')"
        )
        conn.commit()
    finally:
        conn.close()


def test_v020_database_upgrades_cleanly_via_init_db(data_dir: Path) -> None:
    db_path = config.get_db_path()
    if database.session.engine is not None:
        database.session.engine.dispose()
    for suffix in ("", "-wal", "-shm"):
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)
    _seed_v020(db_path)

    # First upgrade via init_db.
    database.init_db()
    # Second call must be idempotent.
    database.init_db()

    inspector = inspect(database.session.engine)
    actual_tables = set(inspector.get_table_names())
    for table in Base.metadata.sorted_tables:
        assert table.name in actual_tables, f"Missing table after upgrade: {table.name}"
        actual_cols = {c["name"] for c in inspector.get_columns(table.name)}
        expected_cols = {c.name for c in table.columns}
        missing = expected_cols - actual_cols
        assert not missing, f"Missing columns on {table.name}: {sorted(missing)}"

    # Existing rows remain intact and new writes succeed.
    with new_session() as db:
        assert db.get(Organization, "org-1").name == "Legacy Org"
        assert db.get(User, "user-1").email == "alice@legacy.kz"
        assert db.get(Meeting, "mtg-1").title == "Legacy Board"
        assert db.get(Speaker, "spk-1").display_label == "Alice"
        assert db.get(TranscriptSegment, "seg-1").text == "Approved Q4 budget"
        assert db.get(Evidence, "ev-1").verification_status == "verified"
        assert db.get(Decision, "dec-1").title == "Approved Q4 budget"
        action = db.get(ActionItem, "act-1")
        assert action.title == "Send memo"
        assert action.kind == "action_item"
        assert db.get(Risk, "rsk-1").title == "Vendor delay"
        assert db.get(Commitment, "cmt-1").text == "Share deck"

        new_meeting = Meeting(org_id="org-1", title="Post-upgrade Meeting", client_upload_id="up-1")
        db.add(new_meeting)
        db.flush()
        db.add(Decision(org_id="org-1", meeting_id=new_meeting.id, title="New decision", dissent=[]))
        db.add(ActionItem(org_id="org-1", meeting_id=new_meeting.id, title="New action", kind="poruchenie"))
        db.add(Commitment(org_id="org-1", meeting_id=new_meeting.id, text="New commitment", counterparty="Acme"))
        db.add(LedgerNote(org_id="org-1", meeting_id=new_meeting.id, kind="concession", text="Discount 5%"))
        db.add(
            RecordEvent(
                id="evt-1",
                org_id="org-1",
                record_kind="decision",
                record_id="dec-1",
                from_status="proposed",
                to_status="agreed",
                seq=0,
                hash="0" * 64,
            )
        )
        db.commit()
