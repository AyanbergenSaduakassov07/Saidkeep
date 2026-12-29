"""Re-embed everything after the embedding model changes (or after embeddings were down).

``python -m backend.memory.reindex``
"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..ai import get_embedding_provider
from ..database import Document, Meeting, TranscriptSegment, init_db, new_session
from .backends.sqlite_index import model_name
from .base import IndexReport
from .retrieval import index_document, index_meeting

logger = logging.getLogger(__name__)


async def reindex(db: Session, *, embedder=None) -> IndexReport:
    """Bring every meeting and document up to the current embedding model.

    Probes the embedder first and lets its error escape, so an outage changes nothing.
    Segment vectors from another model are cleared; the meeting copilot re-embeds them on demand.
    """
    embedder = embedder or get_embedding_provider()
    dim = len((await embedder.embed(["probe"]))[0])
    db.query(TranscriptSegment).filter(
        TranscriptSegment.embedding.isnot(None),
        or_(
            TranscriptSegment.embedding_model.is_(None),
            TranscriptSegment.embedding_model != model_name(embedder),
            TranscriptSegment.embedding_dim != dim,
        ),
    ).update(
        {"embedding": None, "embedding_model": None, "embedding_dim": None},
        synchronize_session=False,
    )
    db.commit()

    total = IndexReport()
    for index, model in ((index_meeting, Meeting), (index_document, Document)):
        for (record_id,) in db.query(model.id).all():
            report = await index(record_id, embedder=embedder, db=db)
            total.embedded += report.embedded
            total.skipped += report.skipped
            total.errors.extend(report.errors)
    return total


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    init_db()
    db = new_session()
    try:
        report = asyncio.run(reindex(db))
    finally:
        db.close()
    logger.info("Re-embedded %d record(s), %d already current", report.embedded, report.skipped)
    for error in report.errors:
        logger.error("Not embedded: %s", error)
    return 1 if report.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
