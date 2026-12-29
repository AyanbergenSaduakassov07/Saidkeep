"""Job queue: in-process by default, arq when configured, safe to re-run, no write lock across awaits."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from datetime import UTC, datetime, timedelta

import pytest

from backend import config, database
from backend.database import Decision, Meeting, MeetingStatus, Organization, TranscriptSegment
from backend.meetings import ingestion, job_claims, jobs
from backend.meetings.intelligence import DecisionList, ExtractedDecision
from backend.tests.test_meeting_intelligence import FakeEmbedder, FakeLLM
from backend.tests.test_meeting_pipeline import FakeTranscriber
from backend.transcription.base import TranscribedSegment


@pytest.fixture(autouse=True)
def _fresh_queue(monkeypatch):
    monkeypatch.delenv(jobs.REDIS_ENV, raising=False)
    monkeypatch.setattr(ingestion, "_processing_slots", None)


@pytest.fixture
def org(db):
    organization = Organization(name="Org", slug="org")
    db.add(organization)
    db.commit()
    return organization


def _meeting(db, org, status: MeetingStatus, **fields) -> Meeting:
    meeting = Meeting(org_id=org.id, title=status.value, status=status.value, **fields)
    db.add(meeting)
    db.commit()
    return meeting


@pytest.fixture
def calls(monkeypatch):
    """Record which pipeline stages a job runs."""
    seen: list[tuple[str, str]] = []

    def stage(name):
        async def fake(meeting_id):
            seen.append((name, meeting_id))

        return fake

    for name in ("process_meeting", "_try_segment", "_try_extract"):
        monkeypatch.setattr(ingestion, name, stage(name))
    return seen


def _schedule_and_wait(*meeting_ids: str) -> None:
    async def drive() -> None:
        for meeting_id in meeting_ids:
            ingestion.schedule_processing(meeting_id)
        await asyncio.gather(*list(ingestion._background_tasks))

    asyncio.run(drive())


def test_analyzing_meeting_is_not_transcribed_again(db, org, calls):
    meeting = _meeting(db, org, MeetingStatus.ANALYZING)
    _schedule_and_wait(meeting.id)
    assert calls == [("_try_segment", meeting.id), ("_try_extract", meeting.id)]


@pytest.mark.parametrize("status", [MeetingStatus.COMPLETED, MeetingStatus.FAILED])
def test_finished_meeting_is_skipped_when_a_job_is_redelivered(db, org, calls, status):
    _schedule_and_wait(_meeting(db, org, status).id)
    assert calls == []


class FakePool:
    def __init__(self, error: Exception | None = None):
        self.jobs: list[tuple[str, str, str]] = []
        self.error = error

    async def enqueue_job(self, name, meeting_id, *, _job_id):
        if self.error:
            raise self.error
        self.jobs.append((name, meeting_id, _job_id))


@pytest.mark.parametrize("error", [None, ConnectionError("redis down")])
def test_configured_redis_takes_the_job_and_an_outage_runs_it_here(db, org, calls, monkeypatch, error):
    meeting = _meeting(db, org, MeetingStatus.PROCESSING)
    pool = FakePool(error)

    async def connect():
        return pool

    monkeypatch.setenv(jobs.REDIS_ENV, "redis://queue:6379/0")
    monkeypatch.setattr(jobs, "_connect", connect)
    _schedule_and_wait(meeting.id)

    if error:
        assert calls == [("process_meeting", meeting.id)]
    else:
        assert pool.jobs == [("run_meeting", meeting.id, f"meeting:{meeting.id}")]
        assert calls == []


def test_worker_job_picks_up_redaction_changed_after_it_started(db, org, calls):
    from backend.meetings import redaction

    org.settings = {"redaction": {"enabled": True, "categories": ["email"]}}
    db.commit()
    meeting = _meeting(db, org, MeetingStatus.PROCESSING)

    asyncio.run(jobs.run_meeting({}, meeting.id))

    assert calls == [("process_meeting", meeting.id)]
    assert org.id in redaction._org_configs


def test_no_write_transaction_is_held_across_a_provider_await(db, org, data_dir, monkeypatch):
    """Every fake provider call takes the SQLite write lock from a second connection."""
    probed: list[str] = []
    blocked: list[str] = []  # collected, because most stages swallow exceptions

    def probe(stage: str) -> None:
        other = sqlite3.connect(config.get_db_path(), timeout=0, isolation_level=None)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.execute("ROLLBACK")
        except sqlite3.OperationalError:
            blocked.append(stage)
        finally:
            other.close()
        probed.append(stage)

    class Transcriber(FakeTranscriber):
        async def transcribe(self, *args, **kwargs):
            probe("asr")
            return await super().transcribe(*args, **kwargs)

    class Embedder(FakeEmbedder):
        async def embed(self, texts):
            probe("embed")
            return await super().embed(texts)

    class LLM(FakeLLM):
        async def extract(self, prompt, schema, **kwargs):
            probe("extract")
            if schema is not DecisionList:
                return schema()
            segment = db.query(TranscriptSegment).first()
            item = ExtractedDecision(
                title="Sponsor budget approved",
                segment_id=segment.id,
                quote=segment.text,
                confidence=0.9,
                status="agreed",
            )
            return DecisionList(items=[item])

    # An earlier decision on the same subject, so the timeline linker has something to chain onto.
    old = _meeting(db, org, MeetingStatus.COMPLETED, created_at=datetime.now(UTC) - timedelta(days=7))
    db.add(Decision(org_id=org.id, meeting_id=old.id, title="Sponsor budget draft"))
    db.commit()
    audio = data_dir / "a.wav"
    audio.write_bytes(b"\0" * 64)
    meeting = _meeting(db, org, MeetingStatus.PROCESSING, recording_path=config.to_storage_path(audio))

    embedder = Embedder()
    transcriber = Transcriber(
        segments=[TranscribedSegment(text="The sponsor budget is approved.", start_ms=0, end_ms=4000)],
        supports_diarization=False,
    )
    monkeypatch.setattr("backend.ai.get_embedding_provider", lambda *a, **k: embedder)
    monkeypatch.setattr("backend.meetings.intelligence.get_llm_provider", lambda *a, **k: LLM())
    monkeypatch.setattr(ingestion, "get_transcription_provider", lambda: transcriber)

    async def drive() -> None:
        from backend.memory import index_meeting

        await index_meeting(old.id, embedder=embedder)
        await ingestion.run_meeting_job(meeting.id)

    asyncio.run(drive())

    db.expire_all()
    done = db.get(Meeting, meeting.id)
    assert done.status == MeetingStatus.COMPLETED.value
    assert done.processing_error is None
    assert blocked == []
    assert {"asr", "embed", "extract"} <= set(probed)
    assert db.query(Decision).filter_by(meeting_id=meeting.id).one().supersedes_id, "timeline link did not run"


# ── per-meeting claim ─────────────────────────────────────────────────────


def test_two_runners_of_one_meeting_do_the_work_once(db, org, monkeypatch):
    """A worker plus the in-process fallback or a startup resume, arriving together."""
    meeting = _meeting(db, org, MeetingStatus.PROCESSING)
    runs: list[str] = []

    async def slow_process(meeting_id):
        runs.append(meeting_id)
        await asyncio.sleep(0.2)
        with database.new_session() as session:
            session.get(Meeting, meeting_id).status = MeetingStatus.COMPLETED.value
            session.commit()

    monkeypatch.setattr(ingestion, "process_meeting", slow_process)

    async def drive() -> None:
        await asyncio.gather(ingestion.run_meeting_job(meeting.id), ingestion.run_meeting_job(meeting.id))

    asyncio.run(drive())
    assert runs == [meeting.id]


def _run_job_for(meeting_id: str, seconds: float) -> None:
    async def drive() -> None:
        await asyncio.wait_for(ingestion.run_meeting_job(meeting_id), seconds)

    asyncio.run(drive())


def test_a_live_holder_is_waited_for(db, org, calls, monkeypatch):
    monkeypatch.setattr(job_claims, "POLL_SECONDS", 0.02)
    meeting = _meeting(db, org, MeetingStatus.PROCESSING)
    assert job_claims.try_claim(meeting.id, "worker")
    assert not job_claims.try_claim(meeting.id, "api")

    with pytest.raises(TimeoutError):
        _run_job_for(meeting.id, 0.2)
    assert calls == []


def test_a_crashed_holder_is_taken_over_once_its_lease_expires(db, org, calls, monkeypatch):
    monkeypatch.setattr(job_claims, "POLL_SECONDS", 0.02)
    monkeypatch.setattr(job_claims, "LEASE_SECONDS", 0.2)
    meeting = _meeting(db, org, MeetingStatus.PROCESSING)
    assert job_claims.try_claim(meeting.id, "dead")  # never renewed, never released

    _run_job_for(meeting.id, 5)

    assert calls == [("process_meeting", meeting.id)]
    assert job_claims.try_claim(meeting.id, "next"), "a finished job releases its claim"


@pytest.mark.parametrize("stalled", [False, True])
def test_a_job_longer_than_the_lease_keeps_it_even_when_the_loop_stalls(db, monkeypatch, stalled):
    monkeypatch.setattr(job_claims, "LEASE_SECONDS", 0.4)

    async def drive() -> None:
        async with job_claims.meeting_claim("m"):
            if stalled:
                time.sleep(1)  # blocks the loop, as a synchronous model call would
            else:
                await asyncio.sleep(1)
            assert not job_claims.try_claim("m", "intruder")

    asyncio.run(drive())


def test_losing_the_lease_cancels_the_run(db, monkeypatch):
    monkeypatch.setattr(job_claims, "LEASE_SECONDS", 0.2)

    async def drive() -> None:
        async with job_claims.meeting_claim("m"):
            job_claims._execute(job_claims._claims.update().values(owner="someone-else"))
            await asyncio.sleep(5)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(drive())
