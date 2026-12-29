"""One advisory lock per data directory: processes using it share it, a restore takes it alone.

A restore killed half-way leaves its journal behind; whoever locks the directory next undoes it first.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
from pathlib import Path
from typing import IO

try:
    import fcntl
except ImportError:  # shortcut: no locking on Windows; use msvcrt.locking if it is ever deployed there
    fcntl = None

logger = logging.getLogger(__name__)

LOCK_NAME = ".lock"
STAGING_PREFIX = ".restore-"
JOURNAL_NAME = ".restore-journal"


class LockedError(RuntimeError):
    """Another process holds the data directory in a conflicting mode."""


def acquire(data_dir: Path, *, exclusive: bool) -> IO[str]:
    """Lock ``data_dir`` without waiting, undoing a killed restore. Closing the file (or exiting) releases it."""
    journal = data_dir / JOURNAL_NAME
    handle = (data_dir / LOCK_NAME).open("a")
    try:
        if exclusive or journal.exists():
            if fcntl is None and not exclusive:
                raise LockedError(f"A restore of {data_dir} is running or was interrupted; run it again")
            _flock(handle, data_dir, exclusive=True)
            undo_restore(data_dir)
        if not exclusive:
            _flock(handle, data_dir, exclusive=False)
            if journal.exists():  # another restore got in while the lock changed mode, and was killed too
                raise LockedError(f"Another restore of {data_dir} was interrupted; try again")
    except BaseException:
        handle.close()
        raise
    return handle


def _flock(handle: IO[str], data_dir: Path, *, exclusive: bool) -> None:
    if fcntl is None:
        return
    try:
        fcntl.flock(handle, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise LockedError(f"{data_dir} is in use by another Saidkeep process") from exc


def write_journal(data_dir: Path, staging: Path, moves: list[tuple[str, str]]) -> None:
    """Durably record the ``moves`` (relative to ``data_dir``) a restore is about to make."""
    draft = staging / JOURNAL_NAME
    draft.write_text(json.dumps(moves))
    fsync(draft)
    os.replace(draft, data_dir / JOURNAL_NAME)
    fsync(data_dir)


def commit_restore(data_dir: Path, moves: list[tuple[str, str]]) -> None:
    """Make the moved files durable, then drop the journal: from here on the new state is the valid one."""
    for folder in {(data_dir / name).parent for move in moves for name in move} | {data_dir}:
        if folder.is_dir():
            fsync(folder)
    (data_dir / JOURNAL_NAME).unlink()
    fsync(data_dir)


def undo_restore(data_dir: Path) -> None:
    """Put back what an unfinished restore moved. Needs the exclusive lock; safe to repeat if interrupted."""
    journal = data_dir / JOURNAL_NAME
    if journal.exists():
        moves = json.loads(journal.read_text())
        for source, destination in reversed(moves):
            if os.path.lexists(data_dir / source):
                continue  # never moved, or already put back
            if not os.path.lexists(data_dir / destination):
                raise OSError(f"An interrupted restore cannot be undone: {data_dir / destination} is missing")
            (data_dir / destination).rename(data_dir / source)
        commit_restore(data_dir, moves)
        for folder in {(data_dir / destination).parent for _, destination in moves} - {data_dir}:
            with contextlib.suppress(OSError):
                folder.rmdir()  # the emptied pre-restore folder
        logger.warning("Undid an unfinished restore; %s is as it was before", data_dir)
    # Without a journal, a staging folder only holds files that are also in the archive.
    for staging in data_dir.glob(f"{STAGING_PREFIX}*"):
        shutil.rmtree(staging, ignore_errors=True)


def fsync(path: Path) -> None:
    """Flush a file or directory to disk."""
    if os.name == "nt":  # cannot open directories
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
