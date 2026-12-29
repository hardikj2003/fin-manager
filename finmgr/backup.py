"""Automatic database backups and restore.

Backups live outside the project folder on purpose: losing or resetting the project folder must not
take the backups with it. They are plain SQLite files readable only by you, protected on disk the same
way as the live database (FileVault)."""

import logging
import os
import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from .config import BACKUP_DIR, DB_PATH

log = logging.getLogger(__name__)

NAME_RE = re.compile(r"^fin-(\d{4}-\d{2}-\d{2})-(\d{6})-(daily|manual|before-restore|before-upgrade|before-undo)(?:-\d+)?\.db$")
KEEP_DAILY = 30           # plus the newest daily backup of every older month
KEEP_AUTOMATIC_OTHER = 10  # before-restore / -upgrade / -undo; manual backups are never deleted
CHECK_EVERY = 3600
_lock = threading.RLock()


class BackupError(Exception):
    pass


def _open_ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)


def has_data(conn) -> bool:
    """An empty database is never backed up, so a wiped one can't push out good backups."""
    for sql in ("SELECT 1 FROM transactions LIMIT 1", "SELECT 1 FROM holdings LIMIT 1",
                "SELECT 1 FROM goals LIMIT 1", "SELECT 1 FROM budgets LIMIT 1", "SELECT 1 FROM liabilities LIMIT 1",
                "SELECT 1 FROM tax_entries LIMIT 1", "SELECT 1 FROM rules WHERE source='user' LIMIT 1"):
        try:
            if conn.execute(sql).fetchone():
                return True
        except sqlite3.OperationalError:  # table doesn't exist yet
            continue
    return False


def _check(conn):
    try:
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        conn.execute("SELECT COUNT(*) FROM transactions").fetchone()
    except sqlite3.DatabaseError as e:
        raise BackupError(f"Not a readable Fin Manager backup: {e}") from e
    if not ok:
        raise BackupError("The backup file is damaged.")


def create(kind: str = "manual") -> dict | None:
    """Copy the live database with SQLite's backup API (safe while the app is writing).
    Returns None when there is nothing to back up."""
    with _lock:
        if not DB_PATH.exists():
            return None
        src = sqlite3.connect(DB_PATH, timeout=30)
        try:
            if not has_data(src):
                return None
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            os.chmod(BACKUP_DIR, 0o700)
            stem = f"fin-{datetime.now():%Y-%m-%d-%H%M%S}-{kind}"
            dest, i = BACKUP_DIR / f"{stem}.db", 1
            while dest.exists():
                dest, i = BACKUP_DIR / f"{stem}-{i}.db", i + 1
            # Write under a temporary name so a half-written file is never listed as a backup.
            tmp = dest.with_suffix(".partial")
            os.close(os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600))
            try:
                out = sqlite3.connect(tmp)
                try:
                    src.backup(out)
                    out.execute("PRAGMA journal_mode = DELETE")  # one self-contained file
                    _check(out)
                finally:
                    out.close()
                tmp.rename(dest)
            finally:
                tmp.unlink(missing_ok=True)
        finally:
            src.close()
        _prune()
        return _info(dest)


def _info(p: Path) -> dict:
    m = NAME_RE.match(p.name)
    t = m.group(2)
    return {"name": p.name, "date": m.group(1), "time": f"{t[:2]}:{t[2:4]}", "kind": m.group(3), "size": p.stat().st_size}


def list_backups() -> list[dict]:
    if not BACKUP_DIR.exists():
        return []
    return [_info(p) for p in sorted(BACKUP_DIR.iterdir(), key=lambda p: p.name, reverse=True) if NAME_RE.match(p.name)]


def _prune():
    items = list_backups()
    daily = [b for b in items if b["kind"] == "daily"]
    drop, months = [], set()
    for i, b in enumerate(daily):
        month = b["date"][:7]
        if i >= KEEP_DAILY and month in months:
            drop.append(b)
        months.add(month)
    for kind in ("before-restore", "before-upgrade", "before-undo"):
        drop += [b for b in items if b["kind"] == kind][KEEP_AUTOMATIC_OTHER:]
    for b in drop:
        (BACKUP_DIR / b["name"]).unlink(missing_ok=True)


def ensure_daily() -> dict | None:
    today = f"{datetime.now():%Y-%m-%d}"
    with _lock:
        if any(b["date"] == today and b["kind"] == "daily" for b in list_backups()):
            return None
        return create("daily")


def restore(name: str) -> dict:
    """Replace the live data with a backup, after saving the current data as its own backup."""
    if not NAME_RE.match(name):
        raise BackupError("Unknown backup")
    path = BACKUP_DIR / name
    if not path.is_file():
        raise BackupError("Backup not found")
    with _lock:
        src = _open_ro(path)
        try:
            _check(src)  # before touching anything
            safety = create("before-restore")
            dest = sqlite3.connect(DB_PATH, timeout=30)
            try:
                src.backup(dest)
            finally:
                dest.close()
        finally:
            src.close()
    from .db import init_db
    init_db()  # an older backup may need upgrading
    return {"restored": name, "safety_backup": safety["name"] if safety else None}


def start() -> threading.Event:
    """Check at startup and then hourly, so an app left running in the menu bar still gets daily backups."""
    stop = threading.Event()

    def loop():
        while True:
            try:
                ensure_daily()
            except Exception:  # a failed backup must not stop the app, but it must be visible in the log
                log.exception("Automatic backup failed")
            if stop.wait(CHECK_EVERY):
                return

    threading.Thread(target=loop, daemon=True, name="backup").start()
    return stop
