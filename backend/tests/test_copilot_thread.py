"""The meeting copilot's conversation: follow-ups keep context, scoped per user, removed with the meeting."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import inspect, text

from backend import database
from backend.ai import ProviderError
from backend.database import CopilotTurn, Meeting, Organization, User
from backend.meetings import consent, copilot, redaction
from backend.meetings.accounts import OrgUser
from backend.meetings.retention import purge_expired
from backend.meetings.scope import scoped_session

from .test_meeting_copilot import FakeEmbedder, FakeLLM, meeting, reply, segment_id  # noqa: F401
from .test_teams import tenants  # noqa: F401


async def ask(meeting_id: str, actor: OrgUser, question: str, llm: FakeLLM, embedder=None):
    with scoped_session(actor) as db:
        return await copilot.answer_question(
            meeting_id, question, db=db, provider=llm, embedder=embedder or FakeEmbedder()
        )


@pytest.mark.asyncio
async def test_follow_up_keeps_context(db, meeting):  # noqa: F811
    actor = OrgUser(meeting.org_id)
    cited = segment_id(db, meeting, 3)
    llm = FakeLLM(reply(f"The sponsor money has not cleared [[{cited}]].", [cited]))
    await ask(meeting.id, actor, "What about the sponsor money?", llm)

    # Shares no vocabulary with the transcript: only the conversation can resolve it.
    follow_up = await ask(meeting.id, actor, "Who said that?", llm)

    prompt = llm.prompts[-1][1]
    assert "What about the sponsor money?" in prompt
    assert "The sponsor money has not cleared" in prompt
    assert f"[{cited}]" in prompt
    assert [c.segment_id for c in follow_up.citations] == [cited]
    assert db.query(CopilotTurn).count() == 2


@pytest.mark.asyncio
async def test_history_is_redacted_before_it_reaches_a_model(db, meeting, monkeypatch):  # noqa: F811
    actor = OrgUser(meeting.org_id)
    cited = segment_id(db, meeting, 3)
    llm = FakeLLM(reply("Sent to boss@example.org.", [cited]))
    await ask(meeting.id, actor, "Did payer@example.org get the sponsor money?", llm)

    # Switched on after the turn was stored: the current rules apply to old history.
    monkeypatch.setattr(redaction, "is_enabled", lambda: True)
    embedder = FakeEmbedder()
    await ask(meeting.id, actor, "Who said that?", llm, embedder)

    sent = llm.prompts[-1][1] + str(embedder.calls)
    assert "payer@example.org" not in sent
    assert "boss@example.org" not in sent


@pytest.mark.asyncio
async def test_off_the_record_removes_turns_and_is_never_sent(db, meeting):  # noqa: F811
    actor = OrgUser(meeting.org_id)
    cited = segment_id(db, meeting, 3)
    llm = FakeLLM(reply("The sponsor money has not cleared.", [cited]))
    await ask(meeting.id, actor, "What about the sponsor money?", llm)

    consent.add_gap(
        db, org_id=meeting.org_id, meeting_id=meeting.id, start_s=24, end_s=32, reason=None, created_by=None
    )

    assert db.query(CopilotTurn).count() == 0

    class NoEmbedder(FakeEmbedder):
        async def embed(self, texts):
            raise ProviderError("no embeddings")

    await ask(meeting.id, actor, "What happened?", llm, NoEmbedder())
    assert "money has not cleared yet" not in llm.prompts[-1][1]


def test_off_the_record_removes_every_users_turns(db, meeting):  # noqa: F811
    org_id = meeting.org_id
    users = [User(org_id=org_id, full_name=name, email=f"{name}@example.test") for name in ("actor", "other")]
    elsewhere = Meeting(org_id=org_id, title="Another meeting")
    db.add_all([*users, elsewhere])
    db.flush()
    gapped, on_record = segment_id(db, meeting, 3), segment_id(db, meeting, 0)

    def turn(user_id, question, segment_ids, meeting_id=meeting.id):
        return CopilotTurn(
            org_id=org_id,
            meeting_id=meeting_id,
            user_id=user_id,
            question=question,
            answer="a",
            segment_ids=segment_ids,
        )

    owners = [users[0].id, users[1].id, None]  # None is the shared-key actor
    db.add_all(turn(owner, "gapped", [on_record, gapped]) for owner in owners)
    db.add_all(turn(owner, "uncited", []) for owner in owners)
    db.add_all(turn(owner, "kept", [on_record]) for owner in owners)
    db.add(turn(users[1].id, "elsewhere", [], elsewhere.id))
    db.commit()

    with scoped_session(OrgUser(org_id, users[0].id)) as scoped:
        consent.add_gap(
            scoped, org_id=org_id, meeting_id=meeting.id, start_s=24, end_s=32, reason=None, created_by=users[0].id
        )

    assert sorted(q for (q,) in db.query(CopilotTurn.question)) == ["elsewhere", "kept", "kept", "kept"]


def test_retention_removes_the_conversation(db, meeting):  # noqa: F811
    llm = FakeLLM(reply("Not cleared.", [segment_id(db, meeting, 3)]))
    asyncio.run(ask(meeting.id, OrgUser(meeting.org_id), "What about the sponsor money?", llm))
    db.get(Organization, meeting.org_id).retention_days = 1
    db.commit()

    purge_expired(db, commit=True, now=datetime.now(UTC) + timedelta(days=2))

    assert db.query(Meeting).count() == 0
    assert db.query(CopilotTurn).count() == 0


def test_existing_database_gets_the_table(data_dir):
    with database.engine.begin() as connection:
        connection.execute(text("DROP TABLE copilot_turns"))

    database.init_db()

    assert "copilot_turns" in inspect(database.engine).get_table_names()


def test_thread_is_private_to_its_user_and_org(tenants, db):  # noqa: F811
    client, headers = tenants["client"], tenants["headers"]
    owner, teammate, outsider = tenants["owner"], tenants["teammate"], tenants["outsider"]
    shared = f"/api/meetings/{tenants['shared']}/copilot/thread"
    db.add_all(
        CopilotTurn(org_id=tenants["org_id"], meeting_id=tenants["shared"], user_id=user, question=question, answer="a")
        for user, question in ((owner, "owner's"), (teammate, "teammate's"))
    )
    db.commit()

    assert [t["question"] for t in client.get(shared, headers=headers[owner]).json()] == ["owner's"]
    assert client.get(shared, headers=headers[outsider]).status_code == 404

    # An account that cannot write records can still clear its own questions.
    db.get(User, teammate).role = "board"
    db.commit()
    assert client.delete(shared, headers=headers[teammate]).status_code == 204
    assert client.get(shared, headers=headers[teammate]).json() == []
    assert len(client.get(shared, headers=headers[owner]).json()) == 1

    db.get(Meeting, tenants["shared"]).legal_hold_at = datetime.now(UTC)
    db.commit()
    assert client.delete(shared, headers=headers[owner]).status_code == 409


def mark_off_record(meeting_id: str, org_id: str, start_s: float = 24, end_s: float = 32) -> None:
    """A gap committed by another request while this one is waiting on a model."""
    with database.new_session() as other:
        consent.add_gap(
            other, org_id=org_id, meeting_id=meeting_id, start_s=start_s, end_s=end_s, reason=None, created_by=None
        )


class GapWhileGenerating(FakeLLM):
    def __init__(self, text: str, gap: tuple) -> None:
        super().__init__(text)
        self.gap = gap

    async def generate(self, prompt, **kwargs):
        mark_off_record(*self.gap)
        return await super().generate(prompt, **kwargs)

    async def generate_stream(self, prompt, **kwargs):
        mark_off_record(*self.gap)
        yield self.reply


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
# 24-32 s is cited speech; 900-901 s overlaps nothing, but an uncited answer cannot be cleared.
@pytest.mark.parametrize(("cites", "span"), [(True, (24, 32)), (False, (24, 32)), (False, (900, 901))])
async def test_answer_generated_across_a_new_gap_is_not_saved(db, meeting, stream, cites, span):  # noqa: F811
    ids = [segment_id(db, meeting, 3)] if cites else []
    llm = GapWhileGenerating(reply("Not cleared.", ids), (meeting.id, meeting.org_id, *span))

    with scoped_session(OrgUser(meeting.org_id)) as scoped:
        kwargs = {"db": scoped, "provider": llm, "embedder": FakeEmbedder()}
        question = "What about the sponsor money?"
        if stream:
            assert [event async for event in copilot.stream_answer(meeting.id, question, **kwargs)]
        else:
            await copilot.answer_question(meeting.id, question, **kwargs)

    assert db.query(CopilotTurn).count() == 0


@pytest.mark.asyncio
async def test_gap_during_embedding_drops_history_and_the_turn(db, meeting):  # noqa: F811
    actor = OrgUser(meeting.org_id)
    llm = FakeLLM(reply("The sponsor money has not cleared.", [segment_id(db, meeting, 3)]))
    await ask(meeting.id, actor, "What about the sponsor money?", llm)

    class GapWhileEmbedding(FakeEmbedder):
        async def embed(self, texts):
            mark_off_record(meeting.id, meeting.org_id)
            return await super().embed(texts)

    # Nothing matches, so there is no model call: the refusal path saves turns too.
    await ask(meeting.id, actor, "Any hiring or salary news?", llm, GapWhileEmbedding())
    assert db.query(CopilotTurn).count() == 0

    db.query(consent.OffRecordGap).delete()
    db.commit()
    await ask(meeting.id, actor, "What about the sponsor money?", llm)
    await ask(meeting.id, actor, "Is the auditorium free?", llm, GapWhileEmbedding())
    assert "has not cleared" not in llm.prompts[-1][1]
