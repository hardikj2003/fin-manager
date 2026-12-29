"""Check a statement before it is saved.

The file waits in data/staging while you look at it. The preview runs the real import inside a database
transaction and rolls it back, so what you see is exactly what importing would do."""

import re
import shutil
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

from .. import transfers
from ..config import STAGING_DIR
from ..db import connect, one, rows
from . import ingest, open_file, run_import
from .base import NeedsPassword, check_balances


@dataclass
class Item:
    token: str
    path: Path
    sha: str = ""
    kind: str | None = None
    parsed: object = None
    password: str | None = None      # kept in memory only, for as long as the preview is open
    account_id: int | None = None    # your correction of the detected account
    status: str = "ready"            # ready | needs_password | failed
    error: str | None = None
    investment: dict | None = None   # result of the dry run; reading a CAS is slow, so do it once


_items: dict[str, Item] = {}
_lock = threading.RLock()


class Gone(Exception):
    pass


def clear():
    """Previews live in memory, so files left from a previous run have no preview to go with them."""
    with _lock:
        _items.clear()
        if STAGING_DIR.exists():
            shutil.rmtree(STAGING_DIR)


def _get(token: str) -> Item:
    item = _items.get(token)
    if not item:
        raise Gone("This preview has expired. Add the file again.")
    return item


def add(filename: str, fileobj) -> str:
    name = re.sub(r"[\x00-\x1f/\\:]", "_", Path(filename or "").name).lstrip(".") or "statement"
    token = uuid.uuid4().hex
    folder = STAGING_DIR / token
    folder.mkdir(parents=True, mode=0o700)
    path = folder / name
    with path.open("wb") as out:
        shutil.copyfileobj(fileobj, out)
    item = Item(token, path)
    _read(item)
    with _lock:
        _items[token] = item
    return token


def _read(item: Item):
    item.status, item.error, item.investment = "ready", None, None
    try:
        item.sha, item.kind, item.parsed = open_file(item.path, item.password)
        if item.kind == "investment":
            item.investment = _dry_run(item)
    except NeedsPassword as e:
        item.status, item.error = "needs_password", str(e)
    except Exception as e:
        item.status, item.error = "failed", str(e) or type(e).__name__


def change(token: str, password: str | None = None, account_id: int | None = None):
    with _lock:
        item = _get(token)
        if password:
            item.password = password
            _read(item)
            if item.status == "needs_password":
                item.password, item.error = None, "That password didn't work."
        if account_id is not None:
            conn = connect()
            try:
                if not one(conn, "SELECT 1 x FROM accounts WHERE id=?", (account_id,)):
                    raise Gone("Unknown account.")
            finally:
                conn.close()
            item.account_id = account_id


def discard(token: str):
    with _lock:
        item = _items.pop(token, None)
    if item:
        shutil.rmtree(item.path.parent, ignore_errors=True)


def views() -> list[dict]:
    with _lock:
        return [_view(i) for i in list(_items.values())]


def _view(item: Item) -> dict:
    out = {"token": item.token, "file": item.path.name, "status": item.status, "error": item.error}
    if item.status != "ready":
        return out
    conn = connect()
    try:
        prev = one(conn, "SELECT imported_at FROM imports WHERE sha256=? AND status='ok'", (item.sha,))
    finally:
        conn.close()
    if prev:
        return {**out, "status": "duplicate_file", "error": f"You already imported this file on {prev['imported_at'][:10]}."}
    try:
        return {**out, **(item.investment or _dry_run(item))}
    except Exception as e:  # one bad file must not hide the other previews
        return {**out, "status": "failed", "error": str(e) or type(e).__name__}


def _dry_run(item: Item) -> dict:
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        known = {a["id"] for a in rows(conn, "SELECT id FROM accounts")}
        r = ingest(conn, item.path.name, item.sha, item.kind, item.parsed, item.password, item.account_id)
        if item.kind == "investment":
            return {"kind": "investment", "added": r.info.get("added", 0), "what": r.info.get("kind"),
                    "as_of": r.info.get("period_end"), "warning": r.info.get("warning")}
        transfers.match_transfers(conn)
        transfers.link_refunds(conn)
        st = item.parsed
        check = check_balances(st)
        bad = set(check["mismatches"]) if check else set()
        acct = one(conn, "SELECT id, name, type FROM accounts WHERE id=?", (r.account_id,))
        lines = []
        for i, status, tid in r.log:
            t = one(conn, "SELECT date, counterparty, category, kind FROM transactions WHERE id=?", (tid,))
            raw = st.txns[i]
            lines.append({"i": i, "status": status, "date": raw.date, "description": raw.description.replace("\n", " "),
                          "amount": raw.amount, "balance": raw.balance, "balance_ok": i not in bad,
                          "counterparty": t["counterparty"], "category": t["category"], "kind": t["kind"]})
        return {"kind": "statement", "account": acct, "account_is_new": acct["id"] not in known, "parser": st.parser,
                "period_start": st.period_start, "period_end": st.period_end, "closing_balance": st.closing_balance,
                "total_due": st.total_due, "rows": lines,
                "balance_check": {"checked": check["checked"], "mismatches": len(bad)} if check else None}
    finally:
        conn.rollback()  # always: a preview never saves anything
        conn.close()


def confirm(token: str, skip: list[int]) -> dict:
    with _lock:
        item = _get(token)
        if item.status != "ready":
            raise Gone(item.error or "This file can't be imported yet.")
        result = run_import(item.path, item.sha, item.kind, item.parsed, item.password, item.account_id, frozenset(skip))
        if result["status"] != "ok" and item.path.exists():
            return result  # nothing was saved; keep the preview so you can try again
        _items.pop(token, None)
        shutil.rmtree(item.path.parent, ignore_errors=True)
        return result
