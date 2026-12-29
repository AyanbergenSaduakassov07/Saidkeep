"""Back up and restore the data directory: ``python -m backend.backup create|restore``.

The archive is a ``.tar.gz`` of the database (copied with SQLite's online
backup API, so a running server is fine), the uploaded files and, last, a
manifest of their sizes and SHA-256 hashes.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import os
import sqlite3
import tarfile
import tempfile
import zlib
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config, datalock
from .database.models import Base
from .database.session import open_engine

logger = logging.getLogger(__name__)

_DB_NAMES = ("saidkeep.db", "meetingos.db")
# shortcut: only these folders are saved, and a DB path pointing outside the data dir is not followed;
# add here when the server starts writing uploads anywhere else.
_UPLOAD_DIRS = ("recordings", "documents")
_MANIFEST = "manifest.json"


class BackupError(Exception):
    """A backup or restore was refused; the message is meant for the operator."""


class _Hashed:
    """Hashes exactly the bytes tarfile reads, even if the file is still growing."""

    def __init__(self, source) -> None:
        self.source, self.digest = source, hashlib.sha256()

    def read(self, size: int = -1) -> bytes:
        chunk = self.source.read(size)
        self.digest.update(chunk)
        return chunk


def _add(tar: tarfile.TarFile, path: Path, name: str, manifest: dict) -> None:
    with path.open("rb") as source:
        info = tar.gettarinfo(arcname=name, fileobj=source)
        hashed = _Hashed(source)
        tar.addfile(info, hashed)
    manifest[name] = {"size": info.size, "sha256": hashed.digest.hexdigest()}


def create(data_dir: Path, archive: Path) -> None:
    """Write a consistent copy of ``data_dir`` to a new ``archive``."""
    data_dir, archive = data_dir.resolve(), archive.resolve()
    if not data_dir.is_dir():
        raise BackupError(f"No data directory at {data_dir}")
    if archive.exists():
        raise BackupError(f"{archive} already exists")
    if archive.is_relative_to(data_dir):
        raise BackupError("Write the backup outside the data directory")
    try:
        # Held from choosing the database to reading the last upload, so no restore can swap them meanwhile.
        with datalock.acquire(data_dir, exclusive=False):
            _write_archive(data_dir, archive)
    except datalock.LockedError as exc:
        raise BackupError(str(exc)) from exc
    logger.info("Backup written: %s", archive)


def _write_archive(data_dir: Path, archive: Path) -> None:
    config.set_data_dir(data_dir)
    db_path = config.get_db_path()
    if not db_path.is_file():
        raise BackupError(f"No database in {data_dir}")
    # mkstemp is owner-only: the archive holds every recording and transcript.
    handle, partial = tempfile.mkstemp(dir=archive.parent, suffix=".partial")
    try:
        with (
            os.fdopen(handle, "wb") as out,
            tarfile.open(fileobj=out, mode="w:gz", dereference=True) as tar,
            tempfile.TemporaryDirectory(dir=archive.parent) as scratch,
        ):
            # Database first: a file uploaded meanwhile is then a harmless extra, not a missing one.
            snapshot = Path(scratch) / db_path.name
            read_only = f"{db_path.as_uri()}?mode=ro"
            with closing(sqlite3.connect(read_only, uri=True)) as source, closing(sqlite3.connect(snapshot)) as copy:
                source.backup(copy)
            _check_database(snapshot)  # now, not on the day the backup is needed
            manifest: dict = {}
            _add(tar, snapshot, db_path.name, manifest)
            _add_uploads(tar, data_dir, manifest)
            _check_references(snapshot, manifest)
            encoded = json.dumps(manifest).encode()
            info = tarfile.TarInfo(_MANIFEST)
            info.size = len(encoded)
            tar.addfile(info, io.BytesIO(encoded))
        datalock.fsync(Path(partial))
        try:
            # A link, unlike a rename, fails if another backup took the name meanwhile.
            # shortcut: needs hard links (not exFAT); write locally and copy if that matters.
            os.link(partial, archive)
        except FileExistsError as exc:
            raise BackupError(f"{archive} already exists") from exc
        datalock.fsync(archive.parent)
    finally:
        Path(partial).unlink(missing_ok=True)


def _add_uploads(tar: tarfile.TarFile, data_dir: Path, manifest: dict) -> None:
    for name in _UPLOAD_DIRS:
        for path in sorted((data_dir / name).rglob("*")):
            if not path.is_file():
                continue
            try:
                _add(tar, path, path.relative_to(data_dir).as_posix(), manifest)
            except FileNotFoundError:
                logger.warning("Deleted while backing up, skipped: %s", path)


def _archive_name(stored: str) -> str:
    """The archive entry a stored path will resolve to (see ``config.resolve_storage_path``)."""
    path = Path(stored)
    if path.is_absolute():
        rebased = config._path_relative_to_any_data_dir(path)
        return stored if rebased is None else rebased.as_posix()
    parts = path.parts[1:] if path.parts[:1] == ("data",) else path.parts
    return "/".join(parts)


def _check_references(db_path: Path, files: dict) -> None:
    """Require every file path in a checked database to be one of the uploads in ``files``."""
    with closing(sqlite3.connect(db_path)) as conn:
        stored = conn.execute("SELECT recording_path FROM meetings").fetchall()
        stored += conn.execute("SELECT storage_path FROM documents").fetchall()
    uploads = {name for name in files if name.split("/")[0] in _UPLOAD_DIRS}
    bad = [str(path) for (path,) in stored if path and _archive_name(str(path)) not in uploads]
    if bad:
        raise BackupError(f"{len(bad)} file(s) named in the database are missing or outside the uploads: {bad[:5]}")


def restore(archive: Path, data_dir: Path, *, force: bool = False) -> None:
    """Replace the database and uploads in ``data_dir`` with those in ``archive``.

    Existing ones are moved to ``pre-restore-*`` inside ``data_dir``, never deleted.
    """
    data_dir = data_dir.resolve()
    try:
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            db_name = _check_members(members)
            data_dir.mkdir(parents=True, exist_ok=True)
            with datalock.acquire(data_dir, exclusive=True):
                _check_target(data_dir, force)
                # Staged inside data_dir so the final moves are renames, also on a mounted volume.
                staging = Path(tempfile.mkdtemp(dir=data_dir, prefix=datalock.STAGING_PREFIX))
                try:
                    tar.extractall(staging, members=members, filter="data")
                    manifest = _check_manifest(staging, members)
                    _check_database(staging / db_name)
                    _check_references(staging / db_name, manifest)
                    _swap_in(staging, data_dir)
                finally:
                    # Undoes a failed swap. If that fails too, the journal and staging stay for the next start.
                    datalock.undo_restore(data_dir)
    except datalock.LockedError as exc:
        raise BackupError(f"{exc}; stop the server first") from exc
    except (tarfile.TarError, EOFError, zlib.error, OSError) as exc:
        raise BackupError(f"Restore failed: {exc}") from exc
    logger.info("Restored %s into %s", archive, data_dir)


def _check_members(members: list[tarfile.TarInfo]) -> str:
    """Accept only what ``create`` writes; return the database's name."""
    seen: set[str] = set()
    for member in members:
        parts = member.name.split("/")
        is_db = member.isfile() and member.name in _DB_NAMES
        is_upload = (
            parts[0] in _UPLOAD_DIRS
            and not {"", ".", ".."} & set(parts)
            and "\\" not in member.name
            and (member.isdir() or (member.isfile() and len(parts) > 1))
        )
        is_manifest = member.isfile() and member.name == _MANIFEST
        if not (is_db or is_upload or is_manifest) or member.name in seen:
            raise BackupError(f"Unsafe or unexpected entry in archive: {member.name!r}")
        seen.add(member.name)
    databases = seen.intersection(_DB_NAMES)
    if len(databases) != 1:
        raise BackupError("The archive must contain exactly one database")
    return databases.pop()


def _check_manifest(staging: Path, members: list[tarfile.TarInfo]) -> dict:
    """Refuse an archive that lost, gained or altered a file since it was written."""
    found = {}
    for member in members:
        if member.isfile() and member.name != _MANIFEST:
            with (staging / member.name).open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            found[member.name] = {"size": member.size, "sha256": digest}
    try:
        expected = json.loads((staging / _MANIFEST).read_bytes())
    except (FileNotFoundError, ValueError) as exc:
        raise BackupError("The archive has no readable manifest; it is incomplete") from exc
    if found != expected:
        raise BackupError("The archive does not match its manifest; it is incomplete or altered")
    return expected


def _check_target(data_dir: Path, force: bool) -> None:
    if not data_dir.exists():
        return
    if not force and any(p.name not in (".gitkeep", ".DS_Store", datalock.LOCK_NAME) for p in data_dir.iterdir()):
        raise BackupError(f"{data_dir} is not empty; pass --force to replace its database and uploads")
    for name in _DB_NAMES:
        if (data_dir / name).is_file():
            _check_not_in_use(data_dir / name)


def _check_not_in_use(db_path: Path) -> None:
    # The data lock covers Saidkeep processes; this also catches older versions and other SQLite clients.
    with db_path.open("rb") as handle:
        # SQLite deletes the -wal of a file it cannot read, and that may be needed for recovery.
        if handle.read(16) != b"SQLite format 3\x00":
            logger.warning("%s is not a readable database; it will be moved aside", db_path)
            return
    try:
        with closing(sqlite3.connect(db_path, timeout=0, isolation_level=None)) as conn:
            conn.execute("PRAGMA locking_mode = EXCLUSIVE")
            conn.execute("BEGIN EXCLUSIVE")
            conn.execute("ROLLBACK")
    except sqlite3.OperationalError as exc:
        if "locked" not in str(exc) and "busy" not in str(exc):
            raise BackupError(f"Cannot open {db_path}: {exc}") from exc
        raise BackupError(f"{db_path} is in use; stop the server first") from exc
    except sqlite3.DatabaseError:
        logger.warning("%s is not a readable database; it will be moved aside", db_path)


def _check_database(path: Path) -> None:
    """Require a sound database the app runs on, by migrating this copy and reading every model from it."""
    try:
        with closing(sqlite3.connect(path)) as conn:
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"The database is unreadable: {exc}") from exc
    if result != "ok":
        raise BackupError(f"The database is damaged: {result}")
    # Migrating would turn an empty or unrelated file into a valid, empty install.
    if not {"organizations", "meetings"} <= tables:
        raise BackupError("The file is not a Saidkeep database")
    try:
        engine = open_engine(path)
        try:
            with Session(engine) as session:
                for mapper in Base.registry.mappers:
                    session.execute(select(mapper.class_).limit(1)).all()
        finally:
            engine.dispose()
        # Only the main file is archived or moved, so nothing may stay behind in a -wal.
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("PRAGMA journal_mode = DELETE")
    except Exception as exc:  # whatever it is, the server would fail on it too
        raise BackupError(f"This version of Saidkeep cannot run on the database: {exc}") from exc


def _swap_in(staging: Path, data_dir: Path) -> None:
    """Move the old data aside and the staged data in. Until the commit, ``undo_restore`` reverts it."""
    old = [db + suffix for db in _DB_NAMES for suffix in ("", "-wal", "-shm", "-journal")]
    present = [name for name in (*old, *_UPLOAD_DIRS) if os.path.lexists(data_dir / name)]
    new = [name for name in (*_DB_NAMES, *_UPLOAD_DIRS) if (staging / name).exists()]
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    aside = f"pre-restore-{stamp}-{staging.name.removeprefix(datalock.STAGING_PREFIX)}"
    moves = [(name, f"{aside}/{name}") for name in present] + [(f"{staging.name}/{name}", name) for name in new]

    for path in (staging, *staging.rglob("*")):
        datalock.fsync(path)
    datalock.write_journal(data_dir, staging, moves)
    if present:
        (data_dir / aside).mkdir(mode=0o700)
    for source, destination in moves:
        (data_dir / source).rename(data_dir / destination)
    datalock.commit_restore(data_dir, moves)
    if present:
        logger.info("Previous data is kept in %s", data_dir / aside)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.backup", description="Back up or restore Saidkeep data")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("create", "write a backup"), ("restore", "restore a backup (stop the server first)")):
        command = commands.add_parser(name, help=text)
        command.add_argument("archive", type=Path, help="the .tar.gz file")
        command.add_argument("--data-dir", type=Path, default=config.get_data_dir())
    commands.choices["restore"].add_argument("--force", action="store_true", help="replace existing data")
    args = parser.parse_args(argv)

    try:
        if args.command == "create":
            create(args.data_dir, args.archive)
        else:
            restore(args.archive, args.data_dir, force=args.force)
    except (BackupError, sqlite3.Error, OSError) as exc:
        logger.error("%s", exc)
        return 1
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    raise SystemExit(main())
