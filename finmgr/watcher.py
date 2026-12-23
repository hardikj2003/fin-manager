"""Watch data/inbox and import anything dropped there."""

import logging
import threading
import time
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from . import alerts
from .config import INBOX_DIR
from .db import connect, get_setting
from .importers import SUPPORTED_EXT, import_paths

log = logging.getLogger(__name__)
_lock = threading.Lock()


def pending_files() -> list[Path]:
    return sorted(p for p in INBOX_DIR.iterdir()
                  if p.is_file() and not p.name.startswith((".", "~$")) and p.suffix.lower() in SUPPORTED_EXT)


def import_inbox() -> list[dict]:
    with _lock:
        files = pending_files()
        if not files:
            return []
        results = import_paths(files)
    _notify(results)
    return results


def _notify(results):
    conn = connect()
    try:
        if not get_setting(conn, "notify"):
            return
    finally:
        conn.close()
    ok = [r for r in results if r["status"] == "ok"]
    bad = [r for r in results if r["status"] not in ("ok", "duplicate_file")]
    added = sum(r.get("added", 0) for r in ok)
    msg = f"Imported {len(ok)} file(s), {added} new transactions."
    if bad:
        msg += f" {len(bad)} need attention."
    alerts.notify("Fin Manager", msg)


class _Handler(FileSystemEventHandler):
    def __init__(self):
        self._timer = None

    def _schedule(self):
        # Debounce: wait for the copy to finish and for several files dropped together.
        if self._timer:
            self._timer.cancel()
        self._timer = threading.Timer(3.0, self._run)
        self._timer.daemon = True
        self._timer.start()

    def _run(self):
        # wait until file sizes stop changing
        sizes = None
        for _ in range(20):
            now = {p: p.stat().st_size for p in pending_files() if p.exists()}
            if now == sizes:
                break
            sizes = now
            time.sleep(1)
        try:
            res = import_inbox()
            if res:
                log.info("Inbox import: %s", res)
        except Exception:
            log.exception("Inbox import failed")

    def on_created(self, event):
        if not event.is_directory:
            self._schedule()

    def on_moved(self, event):
        if not event.is_directory:
            self._schedule()


def start() -> Observer:
    obs = Observer()
    obs.schedule(_Handler(), str(INBOX_DIR), recursive=False)
    obs.daemon = True
    obs.start()
    return obs
