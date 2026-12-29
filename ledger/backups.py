import os
import sqlite3
import tempfile
from datetime import datetime, timezone as datetime_timezone
from pathlib import Path

from django.conf import settings
from django.db import connections

CORE_REQUIRED_TABLES = frozenset(
    {
        "django_migrations",
        "ledger_bankaccount",
        "ledger_bucket",
        "ledger_ledgerentry",
    }
)

BACKUP_FILENAME_PREFIX = "peculium-backup-"
BACKUP_FILENAME_SUFFIX = ".sqlite3"


class BackupError(Exception):
    """Raised when a SQLite backup or restore operation cannot complete safely."""


def _utc_stamp(now=None):
    moment = now or datetime.now(datetime_timezone.utc)
    return moment.astimezone(datetime_timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _unique_backup_path(directory, now=None):
    moment = now or datetime.now(datetime_timezone.utc)
    stamp = _utc_stamp(moment)
    candidate = directory / f"{BACKUP_FILENAME_PREFIX}{stamp}{BACKUP_FILENAME_SUFFIX}"
    if not candidate.exists():
        return candidate
    micros = moment.astimezone(datetime_timezone.utc).strftime("%f")
    candidate = directory / f"{BACKUP_FILENAME_PREFIX}{stamp}-{micros}{BACKUP_FILENAME_SUFFIX}"
    counter = 1
    while candidate.exists():
        candidate = (
            directory
            / f"{BACKUP_FILENAME_PREFIX}{stamp}-{micros}-{counter}{BACKUP_FILENAME_SUFFIX}"
        )
        counter += 1
    return candidate


def get_sqlite_db_path(using="default"):
    db_config = connections[using].settings_dict
    engine = db_config.get("ENGINE", "")
    if "sqlite3" not in engine:
        raise BackupError(
            f"Database alias '{using}' uses engine '{engine}', which is not SQLite."
        )
    raw_name = str(db_config.get("NAME", "")).strip()
    if (
        not raw_name
        or raw_name == ":memory:"
        or "mode=memory" in raw_name
        or raw_name.startswith("file:memorydb")
    ):
        raise BackupError(
            f"Database alias '{using}' is an in-memory SQLite database and cannot be backed up to disk."
        )
    return Path(raw_name)


def verify_sqlite_file(path, *, require_tables=True):
    file_path = Path(path)
    if not file_path.exists():
        raise BackupError(f"SQLite file does not exist: {file_path}")
    if not file_path.is_file():
        raise BackupError(f"Path is not a regular file: {file_path}")

    uri = f"file:{file_path.resolve()}?mode=ro"
    conn = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=20.0)
        rows = conn.execute("PRAGMA integrity_check").fetchall()
        if rows != [("ok",)]:
            details = "; ".join(str(row[0]) for row in rows)
            raise BackupError(f"SQLite integrity check failed for {file_path}: {details}")
        if require_tables:
            existing = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            missing = sorted(CORE_REQUIRED_TABLES - existing)
            if missing:
                raise BackupError(
                    f"SQLite file {file_path} is missing required Peculium tables: {', '.join(missing)}"
                )
    except BackupError:
        raise
    except (sqlite3.DatabaseError, OSError) as exc:
        raise BackupError(f"Invalid or unreadable SQLite file {file_path}: {exc}") from exc
    finally:
        if conn is not None:
            conn.close()


def _copy_sqlite_online(src_path, dst_path):
    src_conn = None
    dst_conn = None
    try:
        # Open without ?mode=ro so WAL-mode shared-memory (-shm) readers work cleanly.
        src_conn = sqlite3.connect(str(src_path), timeout=20.0)
        dst_conn = sqlite3.connect(str(dst_path), timeout=20.0)
        src_conn.backup(dst_conn)
        dst_conn.commit()
    except (sqlite3.DatabaseError, OSError) as exc:
        raise BackupError(f"SQLite online backup failed: {exc}") from exc
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()


def _prune_old_backups(directory, retain, *, keep_path):
    candidates = sorted(
        (
            path
            for path in directory.glob(f"{BACKUP_FILENAME_PREFIX}*{BACKUP_FILENAME_SUFFIX}")
            if path.is_file()
        ),
        key=lambda p: (p.stat().st_mtime_ns, p.name),
        reverse=True,
    )
    resolved_keep = keep_path.resolve()
    kept = [path for path in candidates if path.resolve() == resolved_keep]
    others = [path for path in candidates if path.resolve() != resolved_keep]
    ordered = kept + others
    pruned = []
    for stale in ordered[retain:]:
        stale.unlink(missing_ok=True)
        pruned.append(stale)
    return pruned


def create_sqlite_backup(
    *,
    output_path=None,
    backup_dir=None,
    retain=None,
    verify=True,
    source_path=None,
    using="default",
):
    if retain is not None:
        if isinstance(retain, bool) or not isinstance(retain, int) or retain < 1:
            raise BackupError("Retention count must be a positive integer (>= 1).")

    src_path = Path(source_path) if source_path is not None else get_sqlite_db_path(using)
    if not src_path.exists():
        raise BackupError(f"Source SQLite database does not exist: {src_path}")

    now_utc = datetime.now(datetime_timezone.utc)
    if output_path is not None:
        dest_path = Path(output_path)
    else:
        target_dir = Path(backup_dir) if backup_dir is not None else (
            Path(settings.PECULIUM_DATA_DIR) / "backups"
        )
        dest_path = _unique_backup_path(target_dir, now=now_utc)

    dest_path.parent.mkdir(parents=True, exist_ok=True)

    tmp_fd, tmp_name = tempfile.mkstemp(
        dir=dest_path.parent,
        prefix=".peculium-backup-",
        suffix=".tmp",
    )
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)

    try:
        os.chmod(tmp_path, 0o600)
        _copy_sqlite_online(src_path, tmp_path)
        os.chmod(tmp_path, 0o600)
        if verify:
            verify_sqlite_file(tmp_path, require_tables=True)
        os.replace(tmp_path, dest_path)
        os.chmod(dest_path, 0o600)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    pruned = []
    if retain is not None:
        pruned = _prune_old_backups(dest_path.parent, retain, keep_path=dest_path)

    return {
        "path": dest_path,
        "size_bytes": dest_path.stat().st_size,
        "created_at_utc": now_utc,
        "verified": verify,
        "pruned": pruned,
    }


def restore_sqlite_backup(
    backup_path,
    *,
    target_path=None,
    force=False,
    pre_backup=True,
    using="default",
):
    src = Path(backup_path)
    verify_sqlite_file(src, require_tables=True)

    dst = Path(target_path) if target_path is not None else get_sqlite_db_path(using)
    if src.resolve() == dst.resolve():
        raise BackupError("Source backup path and target database path must differ.")

    if dst.exists() and not force:
        raise BackupError(
            f"Target database already exists ({dst}); pass --force to overwrite."
        )

    pre_backup_path = None
    if dst.exists() and pre_backup:
        pre_dir = dst.parent / "backups"
        pre_dir.mkdir(parents=True, exist_ok=True)
        pre_dest = _unique_backup_path(pre_dir)
        pre_result = create_sqlite_backup(
            output_path=pre_dest,
            source_path=dst,
            verify=True,
        )
        pre_backup_path = pre_result["path"]

    connections.close_all()
    dst.parent.mkdir(parents=True, exist_ok=True)

    tmp_fd, tmp_name = tempfile.mkstemp(
        dir=dst.parent,
        prefix=".peculium-restore-",
        suffix=".tmp",
    )
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)

    try:
        os.chmod(tmp_path, 0o600)
        _copy_sqlite_online(src, tmp_path)
        os.chmod(tmp_path, 0o600)
        verify_sqlite_file(tmp_path, require_tables=True)
        Path(f"{dst}-wal").unlink(missing_ok=True)
        Path(f"{dst}-shm").unlink(missing_ok=True)
        os.replace(tmp_path, dst)
        os.chmod(dst, 0o600)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    return {
        "restored_to": dst,
        "source": src,
        "pre_backup_path": pre_backup_path,
    }
