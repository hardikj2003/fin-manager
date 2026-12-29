"""Take back an import: remove what it added and put back what it changed."""

import json

from .. import alerts, categorize, networth, recurring, transfers
from ..config import CAS_DIR
from ..db import one, rows

MF_CAS_FILE = CAS_DIR / "latest_mf_cas.json"

# Holdings imports overwrite the previous picture instead of adding rows, so each keeps a copy of what it replaced.
INVESTMENT_SOURCES = {"cas": ("cas_mf", "cas_demat"), "tradebook": ("broker",), "holdings": ("broker_snapshot",)}


class CannotUndo(Exception):
    pass


def investments_before(conn, parser: str) -> dict:
    src = INVESTMENT_SOURCES[parser]
    marks = ",".join("?" * len(src))
    out = {"holdings": rows(conn, f"SELECT * FROM holdings WHERE source IN ({marks})", src),
           "inv_transactions": rows(conn, f"""SELECT * FROM inv_transactions WHERE holding_id IN
                                              (SELECT id FROM holdings WHERE source IN ({marks}))""", src)}
    if parser == "tradebook":
        out["stock_trades"] = rows(conn, "SELECT * FROM stock_trades")
    return out


def _insert(conn, table: str, row: dict, keep_id: bool = True) -> int:
    r = dict(row)
    if not keep_id or one(conn, f"SELECT 1 x FROM {table} WHERE id=?", (r["id"],)):
        r.pop("id")  # the id was reused in the meantime
    return conn.execute(f"INSERT INTO {table}({','.join(r)}) VALUES ({','.join('?' * len(r))})", list(r.values())).lastrowid


def _load(conn, import_id: int) -> tuple[dict, dict]:
    imp = one(conn, "SELECT * FROM imports WHERE id=?", (import_id,))
    if not imp:
        raise CannotUndo("Import not found.")
    if imp["status"] != "ok":
        raise CannotUndo("Only a completed import can be undone.")
    saved = one(conn, "SELECT data FROM import_undo WHERE import_id=?", (import_id,))
    if not saved:
        raise CannotUndo("This import was made before undo existed, so it can't be undone.")
    if imp["parser"] in INVESTMENT_SOURCES:
        later = one(conn, "SELECT filename FROM imports WHERE parser=? AND status='ok' AND id>? ORDER BY id DESC LIMIT 1",
                    (imp["parser"], import_id))
        if later:
            raise CannotUndo(f"Undo the newer import first: {later['filename']}")
    return imp, json.loads(saved["data"])


def _other_import(conn, txn_id: int, import_id: int) -> int | None:
    """Another live import whose file contained this row too (it was skipped there as a duplicate)."""
    r = one(conn, """SELECT MIN(s.import_id) i FROM import_seen s JOIN imports i ON i.id=s.import_id
                     WHERE s.txn_id=? AND s.import_id != ? AND i.status='ok'""", (txn_id, import_id))
    return r["i"]


def summary(conn, import_id: int) -> dict:
    """What undo would do, for the confirmation message."""
    imp, _ = _load(conn, import_id)
    out = {"filename": imp["filename"], "investment": imp["parser"] in INVESTMENT_SOURCES,
           "removed": 0, "kept": 0, "edited": 0, "restored": 0}
    for t in rows(conn, """SELECT t.id, t.cat_source, t.notes, t.excluded,
                                  (SELECT COUNT(*) FROM splits s WHERE s.txn_id=t.id) splits,
                                  (SELECT COUNT(*) FROM merged_manual m WHERE m.txn_id=t.id) manual
                           FROM transactions t WHERE t.import_id=?""", (import_id,)):
        if _other_import(conn, t["id"], import_id):
            out["kept"] += 1
            continue
        out["removed"] += 1
        out["restored"] += t["manual"]
        out["edited"] += bool(not t["manual"] and (t["cat_source"] == "user" or t["notes"] or t["splits"] or t["excluded"]))
    return out


def undo(conn, import_id: int) -> dict:
    imp, saved = _load(conn, import_id)
    out = summary(conn, import_id)
    if out["investment"]:
        _restore_investments(conn, imp["parser"], saved["before"])
    else:
        _remove_transactions(conn, import_id)
    conn.execute("UPDATE imports SET status='undone' WHERE id=?", (import_id,))
    conn.execute("DELETE FROM import_seen WHERE import_id=?", (import_id,))
    conn.execute("DELETE FROM import_undo WHERE import_id=?", (import_id,))
    _undo_account(conn, imp["account_id"], saved)
    _recompute(conn)
    out["cas_file_before"] = saved.get("cas_file_before", False)  # False = the file wasn't touched
    return out


def _remove_transactions(conn, import_id: int):
    for t in rows(conn, "SELECT id FROM transactions WHERE import_id=?", (import_id,)):
        tid = t["id"]
        other = _other_import(conn, tid, import_id)
        if other:
            conn.execute("UPDATE transactions SET import_id=? WHERE id=?", (other, tid))
            continue
        for m in rows(conn, "SELECT data FROM merged_manual WHERE txn_id=?", (tid,)):
            new_id = _insert(conn, "transactions", json.loads(m["data"]))
            conn.execute("UPDATE splits SET txn_id=? WHERE txn_id=?", (new_id, tid))
        # The other half of a matched transfer stays, but is no longer a matched pair.
        conn.execute("UPDATE transactions SET transfer_id=NULL, cat_source='none' WHERE transfer_id=?", (tid,))
        # SQLite can hand this id to a new row, which must not inherit the old alert.
        conn.execute("DELETE FROM alerts WHERE type='large_txn' AND ref=?", (str(tid),))
        conn.execute("DELETE FROM transactions WHERE id=?", (tid,))


def _restore_investments(conn, parser: str, before: dict):
    src = INVESTMENT_SOURCES[parser]
    conn.execute(f"DELETE FROM holdings WHERE source IN ({','.join('?' * len(src))})", src)  # cascades to inv_transactions
    ids = {h["id"]: _insert(conn, "holdings", h) for h in before["holdings"]}
    for t in before["inv_transactions"]:
        _insert(conn, "inv_transactions", {**t, "holding_id": ids[t["holding_id"]]})
    if parser == "tradebook":
        conn.execute("DELETE FROM stock_trades")
        for t in before["stock_trades"]:
            _insert(conn, "stock_trades", t)


def _undo_account(conn, account_id: int | None, saved: dict):
    """A wrongly detected account must not stay behind or keep attracting the same statement."""
    if not account_id:
        return
    for aid, hint in saved.get("hints_before", []):
        conn.execute("UPDATE accounts SET number_hint=? WHERE id=?", (hint, aid))
    if saved.get("account_created"):
        used = one(conn, """SELECT (SELECT COUNT(*) FROM transactions WHERE account_id=:a) +
                                   (SELECT COUNT(*) FROM imports WHERE account_id=:a AND status='ok') n""", {"a": account_id})
        if not used["n"]:
            conn.execute("UPDATE imports SET account_id=NULL WHERE account_id=?", (account_id,))
            conn.execute("DELETE FROM accounts WHERE id=?", (account_id,))


def _recompute(conn):
    """Everything derived from the full history, rebuilt without the removed rows."""
    conn.execute("""DELETE FROM people WHERE relation IS NULL AND track_balance=0
                      AND id NOT IN (SELECT person_id FROM transactions WHERE person_id IS NOT NULL)
                      AND id NOT IN (SELECT person_id FROM splits)
                      AND id NOT IN (SELECT person_id FROM rules WHERE person_id IS NOT NULL)""")
    categorize.reclassify(conn)
    transfers.match_transfers(conn)
    transfers.link_refunds(conn)
    # Forget automatic subscription guesses and detect again; your own decisions stay.
    conn.execute("DELETE FROM recurring WHERE user_confirmed=0 AND status IN ('active','lapsed')")
    recurring.detect(conn)
    conn.execute("DELETE FROM alerts WHERE type='subscription_new' AND dismissed=0 AND ref NOT IN (SELECT key FROM recurring)")
    conn.execute("""DELETE FROM alerts WHERE type='price_hike' AND dismissed=0
                      AND ref NOT IN (SELECT key || ':' || last_date FROM recurring)""")
    if one(conn, "SELECT 1 x FROM transactions LIMIT 1"):
        alerts.generate(conn)
    else:
        conn.execute("DELETE FROM alerts WHERE type IN ('budget','unusual') AND dismissed=0")
    first = one(conn, "SELECT MIN(date) d FROM transactions")["d"]
    conn.execute("DELETE FROM networth_snapshots WHERE COALESCE(investments, 0)=0 AND (? IS NULL OR date < ?)", (first, first))
    networth.snapshot(conn)
