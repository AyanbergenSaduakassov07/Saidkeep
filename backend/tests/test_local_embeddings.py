"""Switching embedding models, and carrying on when the embedder is unavailable."""

from __future__ import annotations

import asyncio

import pytest

from backend.ai.base import ProviderConfig, ProviderError
from backend.ai.router import PolicyError
from backend.database import Decision, TranscriptSegment, VerificationStatus
from backend.meetings import verifier
from backend.memory import index_meeting, reset_backends, search_corpus
from backend.memory.reindex import reindex

from .test_memory_retrieval import build_meeting, org  # noqa: F401 — fixture

CLAIM = "Approve the Aktau expansion capex budget"


class Embedder:
    def __init__(self, model: str, dim: int = 3, error: Exception | None = None) -> None:
        self.config = ProviderConfig(
            name="fake", model=model, api_key_env="NONE", embedding_model=model, supports_embeddings=True
        )
        self.dim, self.error, self.embedded = dim, error, []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if self.error:
            raise self.error
        self.embedded.extend(texts)
        return [[1.0] * self.dim for _ in texts]


@pytest.fixture(autouse=True)
def _fresh_backend():
    reset_backends()
    yield
    reset_backends()


@pytest.fixture
def meeting(db, org):  # noqa: F811
    return build_meeting(db, org, "January board", [("decision", CLAIM)], topic_label="Aktau expansion")


def _search(db, org, embedder, **kwargs):  # noqa: F811
    return asyncio.run(search_corpus("Aktau expansion", org_id=org.id, embedder=embedder, db=db, **kwargs))


def test_model_change_reembeds_unchanged_text(db, meeting):
    asyncio.run(index_meeting(meeting.id, embedder=Embedder("old"), db=db))
    report = asyncio.run(index_meeting(meeting.id, embedder=Embedder("new"), db=db))
    assert report.embedded == 3 and report.skipped == 0


def test_vectors_from_another_model_are_not_compared(db, org, meeting):  # noqa: F811
    asyncio.run(index_meeting(meeting.id, embedder=Embedder("old"), db=db))
    assert _search(db, org, Embedder("new"), mode="vector") == []


@pytest.mark.parametrize("error", [ProviderError("no credits"), PolicyError("local_only")])
def test_hybrid_search_and_indexing_fall_back_to_keyword(db, org, meeting, error):  # noqa: F811
    broken = Embedder("m", error=error)
    report = asyncio.run(index_meeting(meeting.id, embedder=broken, db=db))
    assert report.embedded == 0 and report.errors
    results = _search(db, org, broken, min_score=0.0)
    assert results and {r.match for r in results} == {"keyword"}
    with pytest.raises(type(error)):
        _search(db, org, broken, mode="vector")
    # Once the embedder is back, the rows gain their vectors.
    assert asyncio.run(index_meeting(meeting.id, embedder=Embedder("m"), db=db)).embedded == 3


def test_outage_during_model_change_keeps_the_old_vectors(db, org, meeting):  # noqa: F811
    asyncio.run(index_meeting(meeting.id, embedder=Embedder("old"), db=db))
    asyncio.run(index_meeting(meeting.id, embedder=Embedder("new", error=ProviderError("down")), db=db))
    assert _search(db, org, Embedder("old"), mode="vector")


def test_reindex_replaces_every_stale_vector(db, org, meeting):  # noqa: F811
    segment = db.query(TranscriptSegment).filter_by(meeting_id=meeting.id).one()
    segment.embedding, segment.embedding_model, segment.embedding_dim = b"\x00" * 8, "old", 2
    db.commit()
    result = asyncio.run(reindex(db, embedder=Embedder("new")))  # never indexed before
    db.refresh(segment)
    assert segment.embedding is None  # the copilot re-embeds it on the next question
    assert result.embedded == 3 and not result.errors
    assert _search(db, org, Embedder("new"), mode="vector")


def test_reindex_touches_nothing_when_the_embedder_is_down(db, meeting):
    segment = db.query(TranscriptSegment).filter_by(meeting_id=meeting.id).one()
    segment.embedding, segment.embedding_model, segment.embedding_dim = b"\x00" * 8, "old", 2
    db.commit()
    with pytest.raises(ProviderError):
        asyncio.run(reindex(db, embedder=Embedder("new", error=ProviderError("down"))))
    db.refresh(segment)
    assert segment.embedding is not None


def test_verifier_checks_quotes_without_embeddings(db, meeting):
    segment = db.query(TranscriptSegment).filter_by(meeting_id=meeting.id).one()
    quoted = db.query(Decision).filter_by(meeting_id=meeting.id).one()
    quoted.source_segment_id, quoted.source_quote = segment.id, CLAIM
    quoted.verification_status = VerificationStatus.UNVERIFIED.value
    unquoted = Decision(
        org_id=meeting.org_id,
        meeting_id=meeting.id,
        title="Hire a rig crew",
        source_segment_id=segment.id,
        verification_status=VerificationStatus.UNVERIFIED.value,
    )
    db.add(unquoted)
    db.commit()
    report = asyncio.run(verifier.verify_meeting(meeting.id, embedder=Embedder("m", error=ProviderError("down"))))
    db.refresh(quoted)
    db.refresh(unquoted)
    assert quoted.verification_status == VerificationStatus.VERIFIED.value
    assert unquoted.verification_status == VerificationStatus.UNVERIFIED.value
    assert (report.verified, report.skipped, report.low_confidence) == (1, 1, 0)
