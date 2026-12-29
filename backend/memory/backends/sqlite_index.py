"""SQLite corpus index: brute-force cosine plus FTS5 keyword search.

Two retrieval paths over the same rows.

**Vector.** Embeddings are stored as little-endian float32 blobs on
``memory_records``, matching how ``TranscriptSegment.embedding`` and
``Speaker.voice_embedding`` are already stored. Similarity is cosine, computed
in Python over every candidate in the org. That is O(corpus) per query and
exact — no recall loss, no index to tune, no dependency. For a club or a small
team's corpus it is comfortably fast; past roughly ten thousand records it will
not be, and that is the point at which ``MemoryIndexConfig.supports_ann_index``
stops being a description and starts being a prompt to swap the backend.

**Keyword.** SQLite's own FTS5, as the brief asked — Postgres full-text search
is not available here, and adding a search dependency for one feature would be
worse than using what ships with the database. FTS5 gives stemming-free but
prefix- and phrase-capable matching with BM25 ranking, which is exactly what
the vector path is bad at: proper nouns, project codenames, and numbers.

**Why both.** They fail in opposite directions. Embeddings find "the Aktau
expansion" when someone said "the Kazakhstan site rollout", and miss it when
the only shared token is a codename the embedding model has never seen. BM25
does the reverse. Hybrid takes the max of the two normalised scores rather than
a weighted sum, so a strong hit on either path survives instead of being
diluted by a zero from the other.
"""

from __future__ import annotations

import logging
import struct

from sqlalchemy import and_, column, func, literal_column, or_, select, table, text as sql_text

from ...ai.base import ProviderError
from ...ai.router import PolicyError
from ...meetings.redaction import redact_many_for_egress
from ...meetings.scope import document_ids, meeting_ids
from ..base import (
    RECORD_TYPES,
    IndexReport,
    MatchKind,
    MemoryIndex,
    MemoryIndexConfig,
    MemoryRecord,
    RecordType,
)

logger = logging.getLogger(__name__)

# Half-saturation point for normalising FTS5 BM25 ranks into [0, 1) before
# comparing them with cosine similarity. FTS5 returns negative BM25 values
# where more negative means a stronger match, so ``magnitude / (magnitude +
# KEYWORD_SCALE)`` maps weak noise near 0 and strong matches upward without
# inverting the order.
KEYWORD_SCALE = 1.0
_RECORDS = table(
    "memory_records",
    *(
        column(name)
        for name in (
            "id",
            "org_id",
            "meeting_id",
            "record_type",
            "record_id",
            "text",
            "evidence_id",
            "verification_status",
            "start_ms",
            "end_ms",
            "embedding",
            "embedding_dim",
            "language",
            "document_id",
            "page",
            "embedding_model",
        )
    ),
)
_FTS = table("memory_fts", column("record_key"))


def pack(vector: list[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def unpack(blob: bytes) -> list[float]:
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def model_name(embedder) -> str | None:
    """Which model made a vector: vectors from different models are not comparable."""
    config = getattr(embedder, "config", None)
    return getattr(config, "embedding_model", None) or getattr(config, "model", None)


class SqliteMemoryIndex(MemoryIndex):
    """The default backend. Exact similarity, no ANN index."""

    def __init__(self) -> None:
        super().__init__(
            MemoryIndexConfig(
                name="sqlite",
                supports_vector=True,
                supports_keyword=True,
                supports_ann_index=False,
                notes=(
                    "Brute-force cosine over the org's records plus FTS5 keyword search. "
                    "Exact but O(corpus) per query; move to a pgvector backend when the "
                    "corpus outgrows a full scan."
                ),
            )
        )

    # -- schema ------------------------------------------------------------

    def _ensure_schema(self, db) -> None:
        """Create the index tables on first use. Idempotent."""
        db.execute(
            sql_text(
                """
                CREATE TABLE IF NOT EXISTS memory_records (
                    id TEXT PRIMARY KEY,
                    org_id TEXT,
                    meeting_id TEXT,
                    record_type TEXT NOT NULL,
                    record_id TEXT NOT NULL,
                    text TEXT NOT NULL,
                    evidence_id TEXT,
                    verification_status TEXT,
                    start_ms INTEGER,
                    end_ms INTEGER,
                    embedding BLOB,
                    embedding_dim INTEGER,
                    language TEXT,
                    document_id TEXT,
                    page INTEGER,
                    embedding_model TEXT,
                    UNIQUE (record_type, record_id)
                )
                """
            )
        )
        # Columns added after the table shipped. SQLite has no
        # "ADD COLUMN IF NOT EXISTS", so this checks first.
        #
        # This runs BEFORE the index statements below and must stay there. On a
        # database whose memory_records predates document support, CREATE TABLE
        # IF NOT EXISTS is a no-op, so indexing document_id before adding it
        # raised "no such column: document_id" — and because every caller
        # catches indexing errors and logs a warning, the whole corpus index
        # died silently on exactly the installs that had been running longest.
        existing = {row[1] for row in db.execute(sql_text("PRAGMA table_info(memory_records)"))}
        for name, ddl in (
            ("language", "language TEXT"),
            ("document_id", "document_id TEXT"),
            ("page", "page INTEGER"),
            ("embedding_model", "embedding_model TEXT"),
        ):
            if name not in existing:
                db.execute(sql_text(f"ALTER TABLE memory_records ADD COLUMN {ddl}"))

        for statement in (
            "CREATE INDEX IF NOT EXISTS ix_memory_org ON memory_records (org_id)",
            "CREATE INDEX IF NOT EXISTS ix_memory_meeting ON memory_records (meeting_id)",
            "CREATE INDEX IF NOT EXISTS ix_memory_type ON memory_records (record_type)",
            "CREATE INDEX IF NOT EXISTS ix_memory_document ON memory_records (document_id)",
        ):
            db.execute(sql_text(statement))

        # FTS5 mirror. `content=` would avoid duplicating the text, but an
        # external-content table needs triggers kept in sync by hand; at this
        # corpus size a plain copy is the simpler thing that cannot drift.
        db.execute(
            sql_text(
                "CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts "
                "USING fts5(text, record_key UNINDEXED, tokenize='porter unicode61')"
            )
        )
        db.commit()

    # -- indexing ----------------------------------------------------------

    def _collect(self, db, meeting_id: str) -> list[dict]:
        """Every indexable record for one meeting, flattened."""
        from ...database import Commitment, Decision, Evidence, Meeting, Topic, TranscriptSegment

        meeting = db.query(Meeting).filter_by(id=meeting_id).first()
        if meeting is None:
            return []

        rows: list[dict] = []

        for topic in db.query(Topic).filter_by(meeting_id=meeting_id).all():
            if not (topic.label or "").strip():
                continue
            rows.append(
                {
                    "record_type": "topic",
                    "record_id": topic.id,
                    "text": topic.label,
                    "evidence_id": None,
                    "verification_status": None,
                    "start_ms": topic.start_ms,
                    "end_ms": topic.end_ms,
                }
            )

        for evidence in db.query(Evidence).filter_by(meeting_id=meeting_id).all():
            claim = (evidence.claim_text or evidence.quote or "").strip()
            if not claim:
                continue
            rows.append(
                {
                    "record_type": "evidence",
                    "record_id": evidence.id,
                    "text": claim,
                    "evidence_id": evidence.id,
                    "verification_status": evidence.verification_status,
                    "start_ms": evidence.start_ms,
                    "end_ms": evidence.end_ms,
                }
            )

        for model, kind, attribute in (
            (Decision, "decision", "title"),
            (Commitment, "commitment", "text"),
        ):
            for item in db.query(model).filter_by(meeting_id=meeting_id).all():
                claim = (getattr(item, attribute, None) or "").strip()
                if not claim:
                    continue
                description = getattr(item, "description", None)
                evidence = item.evidence
                rows.append(
                    {
                        "record_type": kind,
                        "record_id": item.id,
                        "text": f"{claim} {description}".strip() if description else claim,
                        "evidence_id": evidence.id if evidence else None,
                        "verification_status": item.verification_status,
                        "start_ms": evidence.start_ms if evidence else None,
                        "end_ms": evidence.end_ms if evidence else None,
                    }
                )

        # Language is tagged per segment, so a meeting's records inherit the
        # language of the segment they cite rather than the meeting's default.
        # A bilingual meeting is the norm here, not the exception.
        segment_language = {
            row[0]: row[1]
            for row in db.query(TranscriptSegment.id, TranscriptSegment.language).filter_by(meeting_id=meeting_id).all()
        }
        citation_language = {}
        for evidence in db.query(Evidence).filter_by(meeting_id=meeting_id).all():
            for citation in evidence.citations:
                language = segment_language.get(citation.segment_id)
                if language:
                    citation_language[evidence.id] = language
                    break

        for row in rows:
            row["org_id"] = meeting.org_id
            row["meeting_id"] = meeting_id
            row.setdefault("document_id", None)
            row.setdefault("page", None)
            row["language"] = citation_language.get(row.get("evidence_id")) or meeting.language
        return rows

    def _collect_document(self, db, document_id: str) -> list[dict]:
        """Every indexable chunk of one document.

        A document the operator flagged ``is_sensitive`` is redacted here,
        before it is indexed, regardless of the org-wide redaction setting.
        Until now that flag changed nothing at all — a contract marked
        sensitive was embedded and quoted to a third-party model exactly like a
        standup transcript, which made it a label rather than a control.

        Redacting at index time rather than at each egress point is the choice
        that cannot be forgotten later: every downstream path — the embedding
        call, the copilot excerpt, anything added next — reads from the index,
        so none of them can reintroduce the raw text. The cost is that
        searching a sensitive document *for* a redacted span no longer works.
        That is the trade the flag is asking for. The source text is untouched
        in ``documents.extracted_text`` and ``document_chunks.text``.
        """
        from ...database import Document, DocumentChunk
        from ...meetings.redaction import redact_for_egress

        document = db.query(Document).filter_by(id=document_id).first()
        if document is None:
            return []

        sensitive = bool(document.is_sensitive)
        if sensitive:
            logger.info("Document %s is marked sensitive; indexing it redacted", document_id)

        rows = []
        for chunk in db.query(DocumentChunk).filter_by(document_id=document_id).order_by(DocumentChunk.ordinal).all():
            text = (chunk.text or "").strip()
            if sensitive:
                text = redact_for_egress(text, force=True)
            if not text:
                continue
            rows.append(
                {
                    "record_type": "document",
                    "record_id": chunk.id,
                    "text": text,
                    "evidence_id": None,
                    "verification_status": None,
                    # A document has no timeline; page is its coordinate.
                    "start_ms": None,
                    "end_ms": None,
                    "org_id": document.org_id,
                    # meeting_id carries the document's home meeting so a
                    # citation can name where it was filed; document_id is what
                    # actually identifies the source.
                    "meeting_id": document.meeting_id,
                    "document_id": document_id,
                    "page": chunk.page,
                    "language": chunk.language or document.language,
                }
            )
        return rows

    async def index_meeting(self, meeting_id: str, *, embedder=None, db=None) -> IndexReport:
        return await self._index(
            lambda session: self._collect(session, meeting_id),
            scope_column="meeting_id",
            scope_value=meeting_id,
            embedder=embedder,
            db=db,
        )

    async def index_document(self, document_id: str, *, embedder=None, db=None) -> IndexReport:
        return await self._index(
            lambda session: self._collect_document(session, document_id),
            scope_column="document_id",
            scope_value=document_id,
            embedder=embedder,
            db=db,
        )

    async def _index(self, collect, *, scope_column: str, scope_value: str, embedder=None, db=None) -> IndexReport:
        from ...database import new_session

        owns = db is None
        db = db or new_session()
        try:
            self._ensure_schema(db)
            report = IndexReport()
            if scope_column == "meeting_id":
                report.meeting_id = scope_value
            rows = collect(db)
            if not rows:
                return report
            report.org_id = rows[0]["org_id"]

            # Only embed what changed: the text, the embedding model, or a row
            # that was stored without a vector while the embedder was down.
            existing = {
                (r[0], r[1]): (r[2], r[3], r[4])
                for r in db.execute(
                    sql_text(
                        "SELECT record_type, record_id, text, embedding_model, embedding IS NOT NULL "
                        f"FROM memory_records WHERE {scope_column} = :scope"
                    ),
                    {"scope": scope_value},
                )
            }
            if embedder is None:
                from ...ai import get_embedding_provider

                embedder = get_embedding_provider()
            model = model_name(embedder)
            stale = [
                row for row in rows if existing.get((row["record_type"], row["record_id"])) != (row["text"], model, 1)
            ]
            report.skipped = len(rows) - len(stale)

            vectors: list[list[float] | None] = []
            if stale:
                # Embedding is egress: the text of every transcript claim and
                # every document chunk is posted to the embedding provider.
                # Redacting only the text that reaches the *generate* call
                # leaves this path wide open, which is the same bypass already
                # closed once in the per-meeting copilot.
                try:
                    vectors = await embedder.embed(redact_many_for_egress([row["text"] for row in stale]))
                except (ProviderError, PolicyError) as exc:
                    logger.warning("Embeddings unavailable (%s); indexing %s for keyword search only", exc, scope_value)
                    report.errors.append(str(exc))
                    # Rows whose text is unchanged keep the vector they already have.
                    stale = [
                        row
                        for row in stale
                        if existing.get((row["record_type"], row["record_id"]), (None,))[0] != row["text"]
                    ]
                    vectors = [None] * len(stale)
                if len(vectors) != len(stale):
                    raise ValueError(f"Embedder returned {len(vectors)} vectors for {len(stale)} records")

            for row, vector in zip(stale, vectors, strict=True):
                key = f"{row['record_type']}:{row['record_id']}"
                db.execute(sql_text("DELETE FROM memory_fts WHERE record_key = :k"), {"k": key})
                db.execute(
                    sql_text(
                        "INSERT INTO memory_records (id, org_id, meeting_id, record_type, "
                        "record_id, text, evidence_id, verification_status, start_ms, end_ms, "
                        "embedding, embedding_dim, language, document_id, page, embedding_model) VALUES "
                        "(:id, :org, :meeting, :type, :rid, :text, :ev, :vs, :start, :end, "
                        ":emb, :dim, :lang, :doc, :page, :model) "
                        "ON CONFLICT(record_type, record_id) DO UPDATE SET "
                        "text=excluded.text, evidence_id=excluded.evidence_id, "
                        "verification_status=excluded.verification_status, "
                        "start_ms=excluded.start_ms, end_ms=excluded.end_ms, "
                        "embedding=excluded.embedding, embedding_dim=excluded.embedding_dim, "
                        "language=excluded.language, document_id=excluded.document_id, "
                        "page=excluded.page, embedding_model=excluded.embedding_model"
                    ),
                    {
                        "id": key,
                        "org": row["org_id"],
                        "meeting": row["meeting_id"],
                        "type": row["record_type"],
                        "rid": row["record_id"],
                        "text": row["text"],
                        "ev": row["evidence_id"],
                        "vs": row["verification_status"],
                        "start": row["start_ms"],
                        "end": row["end_ms"],
                        "emb": None if vector is None else pack(vector),
                        "dim": None if vector is None else len(vector),
                        "model": None if vector is None else model,
                        "lang": row.get("language"),
                        "doc": row.get("document_id"),
                        "page": row.get("page"),
                    },
                )
                db.execute(
                    sql_text("INSERT INTO memory_fts (text, record_key) VALUES (:t, :k)"),
                    {"t": row["text"], "k": key},
                )
                report.embedded += vector is not None

            db.commit()
            if report.embedded:
                logger.info(
                    "Indexed %d record(s) for %s=%s (%d unchanged)",
                    report.embedded,
                    scope_column,
                    scope_value,
                    report.skipped,
                )
            return report
        finally:
            if owns:
                db.close()

    async def delete_document(self, document_id: str, *, db=None) -> int:
        return await self._delete("document_id", document_id, db=db)

    async def delete_meeting(self, meeting_id: str, *, db=None) -> int:
        return await self._delete("meeting_id", meeting_id, db=db)

    async def _delete(self, scope_column: str, scope_value: str, *, db=None) -> int:
        from ...database import new_session

        owns = db is None
        db = db or new_session()
        try:
            self._ensure_schema(db)
            keys = [
                r[0]
                for r in db.execute(
                    sql_text(f"SELECT id FROM memory_records WHERE {scope_column} = :scope"),
                    {"scope": scope_value},
                )
            ]
            for key in keys:
                db.execute(sql_text("DELETE FROM memory_fts WHERE record_key = :k"), {"k": key})
            db.execute(
                sql_text(f"DELETE FROM memory_records WHERE {scope_column} = :scope"),
                {"scope": scope_value},
            )
            db.commit()
            return len(keys)
        finally:
            if owns:
                db.close()

    # -- retrieval ---------------------------------------------------------

    def _keyword_hits(self, db, query: str, limit: int, visible) -> dict[str, float]:
        """FTS5 BM25 scores, normalised to [0, 1]. Lower BM25 = better match."""
        # FTS5 treats punctuation as syntax; quote each term so a query like
        # "Aktau expansion (Q3)" cannot become a malformed MATCH expression.
        terms = [t for t in "".join(c if c.isalnum() else " " for c in query).split() if t]
        if not terms:
            return {}
        expression = " OR ".join(f'"{term}"' for term in terms)
        try:
            rank = func.bm25(literal_column("memory_fts"))
            rows = db.execute(
                select(_FTS.c.record_key, rank)
                .join(_RECORDS, _RECORDS.c.id == _FTS.c.record_key)
                .where(literal_column("memory_fts").match(expression), *visible)
                .order_by(rank)
                .limit(limit * 4)
            ).fetchall()
        except Exception as exc:
            logger.warning("FTS query failed for %r: %s", query, exc)
            return {}
        return {
            key: (
                (magnitude := max(0.0, -rank)) / (magnitude + KEYWORD_SCALE)
                if rank is not None
                else 0.0
            )
            for key, rank in rows
        }

    async def search(
        self,
        query: str,
        *,
        org_id: str | None = None,
        record_types: tuple[RecordType, ...] = RECORD_TYPES,
        limit: int = 10,
        min_score: float = 0.0,
        mode: MatchKind = "hybrid",
        embedder=None,
        db=None,
    ) -> list[MemoryRecord]:
        from ...database import Document, Meeting, new_session
        from ...meetings.segmentation import cosine_similarity

        self._check_mode(mode)
        query = (query or "").strip()
        if not query:
            return []

        owns = db is None
        db = db or new_session()
        try:
            self._ensure_schema(db)

            columns = _RECORDS.c
            visible = [columns.record_type.in_(record_types)]
            if org_id:
                visible.append(columns.org_id == org_id)
            if actor := db.info.get("actor"):
                visible.extend(
                    (
                        columns.org_id == actor.org_id,
                        or_(
                            columns.document_id.in_(document_ids(actor)),
                            and_(columns.document_id.is_(None), columns.meeting_id.in_(meeting_ids(actor))),
                        ),
                    )
                )

            rows = db.execute(select(_RECORDS).where(*visible)).fetchall()
            if not rows:
                return []

            keyword_scores: dict[str, float] = {}
            if mode in ("keyword", "hybrid"):
                keyword_scores = self._keyword_hits(db, query, limit, visible)

            vector_scores: dict[str, float] = {}
            if mode in ("vector", "hybrid"):
                if embedder is None:
                    from ...ai import get_embedding_provider

                    embedder = get_embedding_provider()
                try:
                    query_vector = (await embedder.embed(redact_many_for_egress([query])))[0]
                except (ProviderError, PolicyError) as exc:
                    if mode == "vector":
                        raise
                    logger.warning("Embeddings unavailable (%s); searching by keyword only", exc)
                else:
                    model = model_name(embedder)
                    other_model = 0
                    for row in rows:
                        if not row.embedding:
                            continue
                        # Rows from before the model was recorded are trusted if the dimension fits.
                        if (row.embedding_model and row.embedding_model != model) or (
                            row.embedding_dim and row.embedding_dim != len(query_vector)
                        ):
                            other_model += 1
                            continue
                        vector_scores[row.id] = cosine_similarity(unpack(row.embedding), query_vector)
                    if other_model:
                        logger.warning(
                            "%d record(s) were embedded by another model; run python -m backend.memory.reindex",
                            other_model,
                        )

            titles = dict(
                db.execute(
                    select(Meeting.id, Meeting.title).where(
                        Meeting.id.in_({r.meeting_id for r in rows if r.meeting_id})
                    )
                ).all()
            )
            doc_titles = dict(
                db.execute(
                    select(Document.id, Document.title).where(
                        Document.id.in_({r.document_id for r in rows if r.document_id})
                    )
                ).all()
            )

            results: list[MemoryRecord] = []
            for row in rows:
                key = row[0]
                vector_score = vector_scores.get(key)
                keyword_score = keyword_scores.get(key)
                # Max, not a weighted sum: the two paths fail in opposite
                # directions, so a strong hit on either is real signal and must
                # not be halved by the other returning nothing.
                candidates = [s for s in (vector_score, keyword_score) if s is not None]
                if not candidates:
                    continue
                score = max(candidates)
                if score < min_score:
                    continue

                if vector_score is not None and keyword_score is not None:
                    match: MatchKind = "hybrid"
                elif keyword_score is not None and (vector_score is None or keyword_score > vector_score):
                    match = "keyword"
                else:
                    match = "vector"

                document_id = row[13]
                # A document record is titled by its document, not its meeting:
                # a citation has to say which file it came from.
                title = doc_titles.get(document_id) if document_id else titles.get(row[2])
                results.append(
                    MemoryRecord(
                        record_type=row[3],
                        record_id=row[4],
                        text=row[5],
                        meeting_id=document_id or row[2],
                        meeting_title=title,
                        org_id=row[1],
                        start_ms=row[8],
                        end_ms=row[9],
                        evidence_id=row[6],
                        verification_status=row[7],
                        language=row[12],
                        document_id=document_id,
                        page=row[14],
                        score=score,
                        match=match,
                        vector_score=vector_score,
                        keyword_score=keyword_score,
                    )
                )

            results.sort(key=lambda record: record.score, reverse=True)
            return results[:limit]
        finally:
            if owns:
                db.close()
