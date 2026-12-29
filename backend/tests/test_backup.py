"""Backup and restore of the data directory."""

from __future__ import annotations

import hashlib
import io
import json
import signal
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from backend import backup, config, database, datalock
from backend.database import Base, Document, Meeting, Organization


@pytest.fixture
def populated(data_dir: Path, db) -> Path:
    org = Organization(name="Acme", slug="acme")
    db.add(org)
    db.flush()
    db.add(Meeting(org_id=org.id, title="Sync", recording_path="recordings/a.wav"))
    db.commit()  # stays in the WAL: the engine's pooled connection is still open
    for name in ("recordings/a.wav", "documents/d.pdf"):
        (data_dir / name).parent.mkdir(exist_ok=True)
        (data_dir / name).write_bytes(name.encode())
    (data_dir / "demo").mkdir()
    (data_dir / "demo" / "other.txt").write_text("not part of this install")
    return data_dir


def _slugs(db_path: Path) -> list[str]:
    conn = sqlite3.connect(db_path)
    try:
        return [row[0] for row in conn.execute("SELECT slug FROM organizations")]
    finally:
        conn.close()


def test_round_trip_from_a_live_database(populated: Path, tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    archive = out / "b.tar.gz"
    backup.create(populated, archive)
    target = out / "restored"
    backup.restore(archive, target)

    assert _slugs(target / "saidkeep.db") == ["acme"]
    assert (target / "recordings" / "a.wav").read_bytes() == b"recordings/a.wav"
    assert (target / "documents" / "d.pdf").read_bytes() == b"documents/d.pdf"
    assert sorted(p.name for p in target.iterdir()) == [".lock", "documents", "recordings", "saidkeep.db"]
    assert archive.stat().st_mode & 0o077 == 0


def test_create_refuses(populated: Path, tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    existing = out / "b.tar.gz"
    existing.write_bytes(b"keep")
    for data_dir, archive in (
        (populated, existing),  # never overwrite an earlier backup
        (populated, populated / "recordings" / "self.tar.gz"),
        (out / "missing", out / "c.tar.gz"),
    ):
        with pytest.raises(backup.BackupError):
            backup.create(data_dir, archive)
    assert existing.read_bytes() == b"keep"
    assert not (out / "missing").exists()


def test_restore_needs_force_and_keeps_old_data(populated: Path, tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    backup.create(populated, out / "b.tar.gz")
    target = out / "target"
    (target / "recordings").mkdir(parents=True)
    (target / "recordings" / "old.wav").write_bytes(b"old")
    (target / "meetingos.db").write_bytes(b"corrupt legacy database")
    (target / "meetingos.db-wal").write_bytes(b"stale")

    with pytest.raises(backup.BackupError, match="--force"):
        backup.restore(out / "b.tar.gz", target)
    assert (target / "recordings" / "old.wav").exists()
    assert not (target / "saidkeep.db").exists()

    backup.restore(out / "b.tar.gz", target, force=True)
    assert _slugs(target / "saidkeep.db") == ["acme"]
    assert not (target / "meetingos.db").exists()  # would otherwise be a stale sibling
    assert not (target / "meetingos.db-wal").exists()
    assert not (target / "recordings" / "old.wav").exists()
    (kept,) = target.glob("pre-restore-*")
    assert (kept / "recordings" / "old.wav").read_bytes() == b"old"
    assert (kept / "meetingos.db-wal").read_bytes() == b"stale"


def test_restore_refuses_a_database_in_use(populated: Path, tmp_path_factory):
    archive = tmp_path_factory.mktemp("out") / "b.tar.gz"
    backup.create(populated, archive)
    with pytest.raises(backup.BackupError, match="in use"):
        backup.restore(archive, populated, force=True)
    assert _slugs(populated / "saidkeep.db") == ["acme"]
    assert not list(populated.glob("pre-restore-*"))


def _tar(path: Path, *members: tuple[str, bytes, str]) -> None:
    with tarfile.open(path, "w:gz") as tar:
        for name, kind, link in members:
            info = tarfile.TarInfo(name)
            info.type, info.linkname = kind, link
            tar.addfile(info, io.BytesIO(b""))


_DB = ("saidkeep.db", tarfile.REGTYPE, "")


@pytest.mark.parametrize(
    "member",
    [
        ("../evil", tarfile.REGTYPE, ""),
        ("recordings/../../evil", tarfile.REGTYPE, ""),
        ("/tmp/evil", tarfile.REGTYPE, ""),
        ("recordings/..\\evil", tarfile.REGTYPE, ""),
        ("recordings/link", tarfile.SYMTYPE, "/etc/passwd"),
        ("recordings/hard", tarfile.LNKTYPE, "saidkeep.db"),
        ("recordings/fifo", tarfile.FIFOTYPE, ""),
        (".env", tarfile.REGTYPE, ""),
        ("saidkeep.db-wal", tarfile.REGTYPE, ""),
        _DB,  # duplicate
    ],
)
def test_malicious_archive_writes_nothing(tmp_path: Path, member):
    _tar(tmp_path / "bad.tar.gz", _DB, member)
    with pytest.raises(backup.BackupError, match="Unsafe"):
        backup.restore(tmp_path / "bad.tar.gz", tmp_path / "target")
    assert not (tmp_path / "target").exists()
    assert not (tmp_path / "evil").exists()


@pytest.mark.parametrize("content", [None, b"not a tar"])
def test_unusable_archive_leaves_data_alone(tmp_path: Path, content):
    archive = tmp_path / "bad.tar.gz"
    if content is None:
        _tar(archive, ("recordings/a.wav", tarfile.REGTYPE, ""))  # no database
    else:
        archive.write_bytes(content)
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep").write_text("x")
    with pytest.raises(backup.BackupError):
        backup.restore(archive, target, force=True)
    assert sorted(p.name for p in target.iterdir() if p.name != ".lock") == ["keep"]


def test_restored_older_schema_is_migrated(populated: Path, tmp_path_factory):
    with database.session.engine.begin() as conn:
        conn.execute(text("ALTER TABLE meetings DROP COLUMN closed_at"))
    out = tmp_path_factory.mktemp("out")
    backup.create(populated, out / "b.tar.gz")
    backup.restore(out / "b.tar.gz", out / "restored")

    config.set_data_dir(out / "restored")
    database.init_db()

    assert "closed_at" in {c["name"] for c in inspect(database.session.engine).get_columns("meetings")}
    assert _slugs(out / "restored" / "saidkeep.db") == ["acme"]


def test_command_line(populated: Path, tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    archive, target = str(out / "b.tar.gz"), str(out / "restored")
    assert backup.main(["create", archive, "--data-dir", str(populated)]) == 0
    assert backup.main(["restore", archive, "--data-dir", target]) == 0
    assert backup.main(["restore", archive, "--data-dir", target]) == 1


def _tree(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file() and p.name != ".lock"
    }


def _archive(path: Path, files: dict[str, bytes], manifest: dict[str, bytes] | None = None) -> Path:
    """An archive as ``create`` writes it; ``manifest`` describes other contents than ``files``."""
    described = files if manifest is None else manifest
    entries = {n: {"size": len(c), "sha256": hashlib.sha256(c).hexdigest()} for n, c in described.items()}
    with tarfile.open(path, "w:gz") as tar:
        for name, content in [*files.items(), ("manifest.json", json.dumps(entries).encode())]:
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return path


def _legacy_db(path: Path, recording: str | None = None, document: str | None = None, slug: str = "new") -> bytes:
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Organization(id="o", name=slug, slug=slug))
        session.flush()
        session.add(Meeting(org_id="o", title="Sync", recording_path=recording))
        if document is not None:
            session.add(Document(org_id="o", title="Doc", doc_type="other", storage_path=document))
        session.commit()
    engine.dispose()
    return path.read_bytes()


def _existing_target(root: Path) -> Path:
    target = root / "target"
    (target / "recordings").mkdir(parents=True)
    (target / "recordings" / "old.wav").write_bytes(b"old")
    (target / "meetingos.db").write_bytes(b"old database")
    (target / "meetingos.db-wal").write_bytes(b"old wal")
    return target


@pytest.mark.parametrize("error", [OSError, KeyboardInterrupt])
@pytest.mark.parametrize("fail_at", range(1, 6))  # 3 moves aside, then 2 moves in
def test_failed_swap_restores_the_originals(tmp_path: Path, monkeypatch, error, fail_at):
    files = {"saidkeep.db": _legacy_db(tmp_path / "src.db"), "recordings/a.wav": b"new"}
    archive = _archive(tmp_path / "b.tar.gz", files)
    target = _existing_target(tmp_path)
    before = _tree(target)
    rename, calls = Path.rename, []

    def failing(self, destination):
        calls.append(self)
        if len(calls) == fail_at:
            raise error("boom")
        return rename(self, destination)

    monkeypatch.setattr(Path, "rename", failing)
    with pytest.raises(backup.BackupError if error is OSError else error):
        backup.restore(archive, target, force=True)
    assert _tree(target) == before
    assert not list(target.glob("pre-restore-*")) and not list(target.glob(".restore-*"))


def test_server_cannot_start_during_a_restore(tmp_path: Path, monkeypatch):
    archive = _archive(tmp_path / "b.tar.gz", {"saidkeep.db": _legacy_db(tmp_path / "src.db")})
    target = tmp_path / "target"

    def server_starts(*_args):
        with pytest.raises(datalock.LockedError):
            datalock.acquire(target, exclusive=False)

    monkeypatch.setattr(backup, "_swap_in", server_starts)
    backup.restore(archive, target)

    previous = config.get_data_dir()
    config.set_data_dir(target)
    try:
        with datalock.acquire(target, exclusive=True), pytest.raises(datalock.LockedError):
            database.init_db()
    finally:
        config.set_data_dir(previous)


def test_restore_refuses_while_an_idle_server_holds_the_lock(tmp_path: Path):
    archive = _archive(tmp_path / "b.tar.gz", {"saidkeep.db": _legacy_db(tmp_path / "src.db")})
    target = _existing_target(tmp_path)
    with datalock.acquire(target, exclusive=False), pytest.raises(backup.BackupError, match="in use"):
        backup.restore(archive, target, force=True)
    assert (target / "meetingos.db").read_bytes() == b"old database"


def test_restore_refuses_a_database_open_outside_the_lock(tmp_path: Path):
    content = _legacy_db(tmp_path / "src.db")
    archive = _archive(tmp_path / "b.tar.gz", {"saidkeep.db": content})
    (tmp_path / "target").mkdir()
    (tmp_path / "target" / "saidkeep.db").write_bytes(content)
    conn = sqlite3.connect(tmp_path / "target" / "saidkeep.db")
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("SELECT * FROM meetings").fetchall()
        with pytest.raises(backup.BackupError, match="in use"):
            backup.restore(archive, tmp_path / "target", force=True)
    finally:
        conn.close()


@pytest.mark.parametrize("table", ["recording", "document"])
def test_create_fails_when_a_referenced_file_is_missing(populated: Path, db, tmp_path_factory, table):
    meeting = db.query(Meeting).one()
    if table == "recording":
        (populated / "recordings" / "a.wav").unlink()
    else:
        db.add(Document(org_id=meeting.org_id, title="Gone", doc_type="other", storage_path="documents/gone.pdf"))
        db.commit()
    out = tmp_path_factory.mktemp("out")
    with pytest.raises(backup.BackupError, match="missing"):
        backup.create(populated, out / "b.tar.gz")
    assert not list(out.iterdir())


@pytest.mark.parametrize("column", ["recording", "document"])
@pytest.mark.parametrize(
    "stored",
    [
        "/etc/passwd",
        "../outside.wav",
        "recordings/../../outside.wav",
        "/srv/data/../../etc/passwd",
        "data/../outside.wav",
        "saidkeep.db",
        "recordings/not-in-archive.wav",
    ],
)
def test_restore_rejects_database_paths_outside_the_uploads(tmp_path: Path, column, stored):
    files = {"saidkeep.db": _legacy_db(tmp_path / "src.db", **{column: stored}), "recordings/a.wav": b"a"}
    target = _existing_target(tmp_path)
    before = _tree(target)
    with pytest.raises(backup.BackupError, match="missing or outside"):
        backup.restore(_archive(tmp_path / "b.tar.gz", files), target, force=True)
    assert _tree(target) == before


@pytest.mark.parametrize("stored", ["recordings/a.wav", "data/recordings/a.wav", "/old/data/recordings/a.wav", ""])
def test_restore_accepts_legacy_paths(tmp_path: Path, stored):
    files = {"meetingos.db": _legacy_db(tmp_path / "src.db", recording=stored), "recordings/a.wav": b"a"}
    backup.restore(_archive(tmp_path / "b.tar.gz", files), tmp_path / "target")
    assert (tmp_path / "target" / "meetingos.db").is_file()


@pytest.mark.parametrize("content", ["empty", "unrelated"])
def test_restore_rejects_a_database_that_is_not_saidkeep(tmp_path: Path, content):
    if content == "unrelated":
        conn = sqlite3.connect(tmp_path / "src.db")
        conn.execute("CREATE TABLE notes (body TEXT)")
        conn.close()
    else:
        (tmp_path / "src.db").write_bytes(b"")
    archive = _archive(tmp_path / "b.tar.gz", {"saidkeep.db": (tmp_path / "src.db").read_bytes()})
    target = _existing_target(tmp_path)
    before = _tree(target)
    with pytest.raises(backup.BackupError, match="not a Saidkeep database"):
        backup.restore(archive, target, force=True)
    assert _tree(target) == before


@pytest.mark.parametrize("damage", ["missing file", "extra file", "shortened", "same size", "no manifest"])
def test_restore_verifies_the_manifest(tmp_path: Path, damage):
    described = {"saidkeep.db": _legacy_db(tmp_path / "src.db"), "recordings/a.wav": b"audio"}
    files = dict(described)
    if damage == "missing file":
        del files["recordings/a.wav"]
    elif damage == "extra file":
        files["recordings/b.wav"] = b"b"
    elif damage == "shortened":
        files["recordings/a.wav"] = b"aud"
    elif damage == "same size":
        files["recordings/a.wav"] = b"AUDIO"
    archive = _archive(tmp_path / "b.tar.gz", files, manifest=described)
    if damage == "no manifest":
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(tmp_path / "src.db", arcname="saidkeep.db")
    target = _existing_target(tmp_path)
    before = _tree(target)
    with pytest.raises(backup.BackupError, match="manifest"):
        backup.restore(archive, target, force=True)
    assert _tree(target) == before


def test_create_never_overwrites_a_backup_written_meanwhile(populated: Path, tmp_path_factory, monkeypatch):
    out = tmp_path_factory.mktemp("out")
    add_uploads = backup._add_uploads

    def other_create_wins(*args):
        (out / "b.tar.gz").write_bytes(b"first")
        return add_uploads(*args)

    monkeypatch.setattr(backup, "_add_uploads", other_create_wins)
    with pytest.raises(backup.BackupError, match="already exists"):
        backup.create(populated, out / "b.tar.gz")
    assert (out / "b.tar.gz").read_bytes() == b"first"
    assert [p.name for p in out.iterdir()] == ["b.tar.gz"]


_KILLED_RESTORE = """
import os, signal, sys
from pathlib import Path
from backend import backup

archive, target, kill_at = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
rename, unlink, calls = Path.rename, Path.unlink, []

def killing_rename(self, destination):
    calls.append(self)
    if len(calls) == kill_at:
        os.kill(os.getpid(), signal.SIGKILL)
    return rename(self, destination)

def killing_unlink(self, *args, **kwargs):
    if self.name == ".restore-journal":  # everything moved, not yet committed
        os.kill(os.getpid(), signal.SIGKILL)
    return unlink(self, *args, **kwargs)

Path.rename, Path.unlink = killing_rename, killing_unlink
backup.restore(archive, target, force=True)
"""


def _killed_restore(root: Path, kill_at: int) -> tuple[Path, Path]:
    """A data directory whose restore got SIGKILL before move ``kill_at`` (or before the commit)."""
    files = {"saidkeep.db": _legacy_db(root / "src.db"), "recordings/a.wav": b"new"}
    archive = _archive(root / "b.tar.gz", files)
    target = _existing_target(root)
    (target / "meetingos.db-wal").unlink()
    (target / "meetingos.db").write_bytes(_legacy_db(root / "old.db", slug="old"))
    command = [sys.executable, "-c", _KILLED_RESTORE, str(archive), str(target), str(kill_at)]
    result = subprocess.run(command, cwd=Path(backup.__file__).parents[1], check=False)
    assert result.returncode == -signal.SIGKILL
    return archive, target


@pytest.fixture
def start_server():
    """Run ``init_db`` on a directory, and leave the configured one as it was."""
    previous = config.get_data_dir()

    def start(target: Path) -> None:
        config.set_data_dir(target)
        database.init_db()

    yield start
    config.set_data_dir(previous)


@pytest.mark.parametrize("kill_at", range(1, 6))  # 2 moves aside, 2 moves in, then the commit
def test_server_start_undoes_a_killed_restore(tmp_path: Path, start_server, kill_at):
    _, target = _killed_restore(tmp_path, kill_at)
    start_server(target)
    assert config.get_db_path().name == "meetingos.db"
    assert _slugs(target / "meetingos.db") == ["old"]
    assert [p.name for p in (target / "recordings").iterdir()] == ["old.wav"]
    left = {p.name for p in target.iterdir()} - {"meetingos.db-wal", "meetingos.db-shm"}
    assert left == {".lock", "meetingos.db", "recordings"}


def test_interrupted_recovery_can_be_repeated(tmp_path: Path, start_server, monkeypatch):
    _, target = _killed_restore(tmp_path, 5)
    rename = Path.rename
    for allowed in (1, 1, 1):
        calls = []

        def failing(self, destination, calls=calls, allowed=allowed):
            calls.append(self)
            if len(calls) > allowed:
                raise OSError("power loss")
            return rename(self, destination)

        monkeypatch.setattr(Path, "rename", failing)
        with pytest.raises(OSError, match="power loss"):
            start_server(target)
    monkeypatch.setattr(Path, "rename", rename)
    start_server(target)
    assert _slugs(target / "meetingos.db") == ["old"]
    assert [p.name for p in (target / "recordings").iterdir()] == ["old.wav"]


def test_restore_can_be_rerun_after_being_killed(tmp_path: Path):
    archive, target = _killed_restore(tmp_path, 3)
    backup.restore(archive, target, force=True)
    assert _slugs(target / "saidkeep.db") == ["new"]
    (kept,) = target.glob("pre-restore-*")
    assert _slugs(kept / "meetingos.db") == ["old"]


def test_server_refuses_to_start_when_a_killed_restore_cannot_be_undone(tmp_path: Path, start_server):
    _, target = _killed_restore(tmp_path, 3)
    (aside,) = target.glob("pre-restore-*")
    aside.rename(tmp_path / "moved-away")
    for _ in range(2):
        with pytest.raises(OSError, match="cannot be undone"):
            start_server(target)
    assert not list(target.glob("*.db"))


def test_failed_rollback_keeps_everything_for_the_next_start(tmp_path: Path, monkeypatch):
    files = {"saidkeep.db": _legacy_db(tmp_path / "src.db"), "recordings/a.wav": b"new"}
    archive = _archive(tmp_path / "b.tar.gz", files)
    target = _existing_target(tmp_path)
    before = _tree(target)
    rename, calls = Path.rename, []

    def failing(self, destination):
        calls.append(self)
        if len(calls) >= 5:  # the last move in, and every rollback move
            raise OSError("disk gone")
        return rename(self, destination)

    monkeypatch.setattr(Path, "rename", failing)
    with pytest.raises(backup.BackupError, match="disk gone"):
        backup.restore(archive, target, force=True)
    monkeypatch.setattr(Path, "rename", rename)
    datalock.acquire(target, exclusive=False).close()
    assert _tree(target) == before


def test_leftovers_of_a_restore_killed_while_unpacking_are_removed(tmp_path: Path):
    archive = _archive(tmp_path / "b.tar.gz", {"saidkeep.db": _legacy_db(tmp_path / "src.db")})
    (tmp_path / "target" / ".restore-dead" / "recordings").mkdir(parents=True)
    backup.restore(archive, tmp_path / "target")
    assert sorted(p.name for p in (tmp_path / "target").iterdir()) == [".lock", "saidkeep.db"]


def test_create_refuses_during_a_restore(tmp_path: Path):
    target = _existing_target(tmp_path)
    before = _tree(target)
    with datalock.acquire(target, exclusive=True), pytest.raises(backup.BackupError, match="in use"):
        backup.create(target, tmp_path / "b.tar.gz")
    assert _tree(target) == before
    assert not list(tmp_path.glob("*.tar.gz"))


@pytest.mark.parametrize("step", ["get_db_path", "_add_uploads"])
def test_restore_cannot_start_while_a_backup_is_running(tmp_path: Path, start_server, monkeypatch, step):
    source = tmp_path / "source"
    source.mkdir()
    (source / "saidkeep.db").write_bytes(_legacy_db(tmp_path / "src.db"))
    module = config if step == "get_db_path" else backup
    original, checked = getattr(module, step), []

    def checking(*args):
        with pytest.raises(datalock.LockedError):
            datalock.acquire(source, exclusive=True)
        checked.append(step)
        return original(*args)

    monkeypatch.setattr(module, step, checking)
    backup.create(source, tmp_path / "b.tar.gz")
    assert checked


def _unstartable_db(path: Path) -> bytes:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE organizations (id TEXT)")
    conn.execute("CREATE TABLE meetings (id TEXT, recording_path TEXT)")
    conn.commit()
    conn.close()
    return path.read_bytes()


def test_restore_rejects_a_database_the_app_cannot_use(tmp_path: Path):
    archive = _archive(tmp_path / "b.tar.gz", {"saidkeep.db": _unstartable_db(tmp_path / "src.db")})
    target = _existing_target(tmp_path)
    before = _tree(target)
    with pytest.raises(backup.BackupError, match="cannot run on"):
        backup.restore(archive, target, force=True)
    assert _tree(target) == before
    assert not list(target.glob("pre-restore-*"))


def test_create_rejects_a_database_restore_would_reject(tmp_path: Path, start_server):
    source = tmp_path / "source"
    source.mkdir()
    (source / "saidkeep.db").write_bytes(_unstartable_db(tmp_path / "src.db"))
    with pytest.raises(backup.BackupError, match="cannot run on"):
        backup.create(source, tmp_path / "b.tar.gz")
    assert not (tmp_path / "b.tar.gz").exists()
