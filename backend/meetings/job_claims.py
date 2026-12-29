"""One runner per meeting: a lease row shared by the API, the queue worker and the CLI.

The holder renews the lease from a thread, so a busy event loop does not lose it,
and a holder that crashed simply stops renewing: the lease expires and the next
runner takes over.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import Column, Float, MetaData, String, Table, delete, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.schema import CreateTable

logger = logging.getLogger(__name__)

LEASE_SECONDS = 60.0
POLL_SECONDS = 1.0

_claims = Table(
    "meeting_job_claims",
    MetaData(),  # own metadata: transient rows, created on first use, no migration
    Column("meeting_id", String, primary_key=True),
    Column("owner", String, nullable=False),
    Column("expires_at", Float, nullable=False),
)


def _execute(statement) -> int:
    """Run one statement in its own short transaction and return the row count."""
    from ..database import new_session

    with new_session() as db:
        db.execute(CreateTable(_claims, if_not_exists=True))
        count = db.execute(statement).rowcount
        db.commit()
    return count


def try_claim(meeting_id: str, owner: str) -> bool:
    """Atomically take the meeting if nobody holds it or its holder stopped renewing."""
    now = time.time()
    statement = insert(_claims).values(meeting_id=meeting_id, owner=owner, expires_at=now + LEASE_SECONDS)
    statement = statement.on_conflict_do_update(
        index_elements=[_claims.c.meeting_id],
        set_={"owner": owner, "expires_at": now + LEASE_SECONDS},
        where=_claims.c.expires_at < now,
    )
    return _execute(statement) == 1


def _mine(statement, meeting_id: str, owner: str):
    return statement.where(_claims.c.meeting_id == meeting_id, _claims.c.owner == owner)


def _renew_until(stop: threading.Event, meeting_id: str, owner: str, on_lost) -> None:
    while not stop.wait(LEASE_SECONDS / 4):
        try:
            renewal = update(_claims).values(expires_at=time.time() + LEASE_SECONDS)
            if _execute(_mine(renewal, meeting_id, owner)) == 0:
                logger.error("Lost the claim on meeting %s; stopping this run", meeting_id)
                on_lost()
                return
        except Exception:
            logger.exception("Could not renew the claim on meeting %s", meeting_id)


@asynccontextmanager
async def meeting_claim(meeting_id: str) -> AsyncIterator[None]:
    """Wait until this process is the only one working on ``meeting_id``.

    If the lease is taken over (this process stalled past it), the body is
    cancelled at its next await.
    """
    owner = uuid.uuid4().hex
    while not try_claim(meeting_id, owner):
        await asyncio.sleep(POLL_SECONDS)

    stop = threading.Event()
    loop, task = asyncio.get_running_loop(), asyncio.current_task()
    renewer = threading.Thread(
        target=_renew_until,
        args=(stop, meeting_id, owner, lambda: loop.call_soon_threadsafe(task.cancel)),
        daemon=True,
    )
    renewer.start()
    try:
        yield
    finally:
        stop.set()
        renewer.join()
        _execute(_mine(delete(_claims), meeting_id, owner))
