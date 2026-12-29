"""Optional arq/Redis queue for meeting jobs.

Without ``SAIDKEEP_REDIS_URL`` jobs run inside the API process (see ``ingestion``).
With it, the API enqueues and ``python -m backend.meetings.jobs`` runs them on the
same data directory. The meeting's status is the durable record either way, so a
lost or repeated job is safe: startup re-queues whatever is unfinished.

Agent jobs: none run in the background yet; add them as worker functions here.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

REDIS_ENV = "SAIDKEEP_REDIS_URL"
# shortcut: arq redelivers a hard-killed worker's job only after this long (or on an API restart);
# add a heartbeat if that wait matters. A job running longer than this is cancelled and retried.
JOB_TIMEOUT_SECONDS = 4 * 60 * 60

_pool = None
_pool_lock: asyncio.Lock | None = None


def redis_url() -> str:
    return os.environ.get(REDIS_ENV, "").strip()


async def _connect():
    """One shared pool; arq is imported here so installs without Redis do not need it."""
    global _pool, _pool_lock
    from arq import create_pool
    from arq.connections import RedisSettings

    _pool_lock = _pool_lock or asyncio.Lock()
    async with _pool_lock:
        if _pool is None:
            _pool = await create_pool(RedisSettings.from_dsn(redis_url()))
    return _pool


async def enqueue(meeting_id: str) -> None:
    """Queue one meeting. The job id makes a second enqueue of a pending meeting a no-op."""
    pool = await _connect()
    await pool.enqueue_job("run_meeting", meeting_id, _job_id=f"meeting:{meeting_id}")


async def run_meeting(ctx: dict, meeting_id: str) -> None:
    """Worker side of :func:`enqueue`."""
    from .. import database
    from ..routes.privacy import load_org_redaction
    from .ingestion import run_meeting_job

    # Redaction settings are cached per process and the API may have changed them since we started.
    with database.new_session() as db:
        load_org_redaction(db)
    await run_meeting_job(meeting_id)


async def _startup(ctx: dict) -> None:
    from .. import database
    from ..ai.router import installation_local_only

    installation_local_only()
    database.init_db()


def main() -> None:
    from dotenv import load_dotenv

    from .. import config, mirror_legacy_env

    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    mirror_legacy_env()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(message)s")

    parser = argparse.ArgumentParser(description="Saidkeep job worker")
    parser.add_argument("--data-dir", default=None, help="Same data directory as the API server")
    args = parser.parse_args()
    if args.data_dir:
        config.set_data_dir(args.data_dir)
    if not redis_url():
        parser.error(f"{REDIS_ENV} is not set; without it jobs run inside the API process")

    from arq import run_worker
    from arq.connections import RedisSettings

    from .ingestion import MAX_CONCURRENT_PROCESSING

    run_worker(
        {},
        functions=[run_meeting],
        redis_settings=RedisSettings.from_dsn(redis_url()),
        on_startup=_startup,
        max_jobs=MAX_CONCURRENT_PROCESSING,
        job_timeout=JOB_TIMEOUT_SECONDS,
        keep_result=0,  # a stored result would block re-queuing the same meeting
    )


if __name__ == "__main__":
    main()
