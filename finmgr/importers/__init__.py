"""Import pipeline: detect file type -> parse -> resolve account -> dedupe -> categorize
-> post-process (transfers, refunds, recurring, alerts)."""

import hashlib
import json
import logging
import re
import shutil
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .. import alerts, categorize, narration, recurring, transfers
from ..config import ARCHIVE_DIR, FAILED_DIR
from ..db import connect, get_setting, tx
from .base import NeedsPassword, ParsedStatement, UnsupportedFile, detect_institution
from .tabular import parse_table, read_rows, rows_text, sniff

log = logging.getLogger(__name__)

SUPPORTED_EXT = {".csv", ".xlsx", ".xls", ".pdf", ".txt", ".html", ".htm", ".tsv"}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_file(data: bytes, filename: str, password: str | None, llm_enabled: bool):
    """Returns ('statement', ParsedStatement) or ('investment', handler-result)."""
    kind = sniff(data)
    if kind == "pdf":
        from . import cas
        if cas.is_cas(data, password):
            return "investment", ("cas", data)
        from .pdf import parse_pdf
        return "statement", parse_pdf(data, filename, password, llm_enabled)
    rows = read_rows(data, kind)
    text = filename + "\n" + rows_text(rows)
    from . import cas
    if cas.is_tradebook(rows):
        return "investment", ("tradebook", rows)
    if cas.is_holdings_snapshot(rows):
        return "investment", ("holdings", rows)
    st = parse_table(rows, text, f"{kind}_table")
    if st is None:
        raise UnsupportedFile("No transaction table found (looked for Date / Description / Debit / Credit columns).")
    st.institution = st.institution or detect_institution(filename)
    return "statement", st


def resolve_account(conn, st: ParsedStatement, filename: str) -> int:
    typ = st.account_type or "savings"
    if typ == "savings" and re.search(r"credit.?card|\bcc\b", filename, re.I):
        typ = "credit_card"
    # An account number we've seen before beats any guess from the statement's text.
    if st.number_hint:
        r = conn.execute("SELECT id FROM accounts WHERE number_hint=? AND type=? ORDER BY active DESC, id LIMIT 1",
                         (st.number_hint, typ)).fetchone()
        if r:
            return r["id"]
    inst = st.institution or detect_institution(filename) or "unknown"
    r = conn.execute("SELECT id FROM accounts WHERE institution=? AND type=? AND active=1 ORDER BY id LIMIT 1",
                     (inst, typ)).fetchone()
    if r:
        acct_id = r["id"]
    else:
        label = {"hsbc": "HSBC", "kotak": "Kotak", "yes": "Yes Bank", "hdfc": "HDFC", "icici": "ICICI",
                 "axis": "Axis", "sbi": "SBI"}.get(inst, inst.title())
        name = f"{label} {'Credit Card' if typ == 'credit_card' else 'Savings'}"
        conn.execute("INSERT OR IGNORE INTO accounts(name, institution, type) VALUES (?,?,?)", (name, inst, typ))
        acct_id = conn.execute("SELECT id FROM accounts WHERE name=?", (name,)).fetchone()["id"]
    if st.number_hint:
        conn.execute("UPDATE accounts SET number_hint=? WHERE id=? AND number_hint IS NULL", (st.number_hint, acct_id))
    return acct_id


def _txn_hash(account_id, t, n) -> str:
    desc = re.sub(r"\s+", " ", t.description.upper()).strip()
    key = f"{account_id}|{t.date}|{t.amount:.2f}|{desc}|{n}"
    return hashlib.sha1(key.encode()).hexdigest()


def _ref_tokens(*texts) -> set[str]:
    """Bank reference numbers (UPI/IMPS/NEFT ids) found in a row's narration or reference column."""
    return set(re.findall(r"\d{9,}", " ".join(str(t) for t in texts if t)))


def _same_payment(conn, account_id: int, import_id: int, t, used: set[int]) -> int | None:
    """The same payment from another file format (HSBC's PDF and Excel word the narration differently, so
    the text hash differs). Needs the same date and amount plus proof: a shared reference number or an
    identical running balance. Each stored row can stand for only one row of the new file."""
    for o in conn.execute("""SELECT id, description, ref, balance FROM transactions
                             WHERE account_id=? AND date=? AND amount=? AND import_id IS NOT NULL AND import_id != ?
                             ORDER BY id""", (account_id, t.date, t.amount, import_id)).fetchall():
        if o["id"] in used:
            continue
        same_balance = t.balance is not None and o["balance"] is not None and abs(t.balance - o["balance"]) < 0.005
        if same_balance or _ref_tokens(t.description, t.ref) & _ref_tokens(o["description"], o["ref"]):
            return o["id"]
    return None


def store_statement(conn, st: ParsedStatement, import_id: int, account_id: int,
                    skip: frozenset = frozenset()) -> tuple[int, int, int, list]:
    """Returns (added, duplicates, merged, log); log has (row index, new | duplicate | merged, transaction id)."""
    acct_type = conn.execute("SELECT type FROM accounts WHERE id=?", (account_id,)).fetchone()["type"]
    ctx = categorize.Context(conn)
    added = dupes = merged = 0
    log = []
    seen: dict[str, int] = {}
    hashed = []
    for t in st.txns:
        base = f"{t.date}|{t.amount:.2f}|{t.description}"
        n = seen.get(base, 0)
        seen[base] = n + 1
        h = _txn_hash(account_id, t, n)
        found = conn.execute("SELECT id FROM transactions WHERE hash=?", (h,)).fetchone()
        hashed.append((t, h, found["id"] if found else None))
    # Exact matches claim their rows first, so a looser match can't take a row that belongs to another.
    used = {found for _, _, found in hashed if found}

    def seen_in_file(txn_id):
        conn.execute("INSERT OR IGNORE INTO import_seen(import_id, txn_id) VALUES (?,?)", (import_id, txn_id))

    for i, (t, h, found) in enumerate(hashed):
        if i in skip:  # you unticked it in the preview
            continue
        if found:
            dupes += 1
            seen_in_file(found)
            log.append((i, "duplicate", found))
            continue
        same = _same_payment(conn, account_id, import_id, t, used)
        if same:
            used.add(same)
            dupes += 1
            seen_in_file(same)
            log.append((i, "duplicate", same))
            continue
        p = narration.parse(t.description)
        channel = p["channel"]
        if acct_type == "credit_card" and channel == "OTHER":
            channel = "CARD"
        rec = {"amount": t.amount, "description": t.description, "counterparty": p["counterparty"],
               "channel": channel, "account_type": acct_type}
        c = categorize.classify(ctx, rec)
        tax_tag = conn.execute("SELECT tax_tag FROM categories WHERE name=?", (c["category"],)).fetchone()
        cur = conn.execute("""
            INSERT INTO transactions(account_id, import_id, date, amount, description, counterparty, channel, ref,
                                     balance, fx_amount, fx_currency, category, kind, cat_source, person_id, iou,
                                     tax_tag, hash)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (account_id, import_id, t.date, t.amount, t.description, p["counterparty"], channel, t.ref or p["ref"],
             t.balance, t.fx_amount, t.fx_currency, c["category"], c["kind"], c["cat_source"], c["person_id"],
             c["iou"], tax_tag["tax_tag"] if tax_tag else None, h))
        added += 1
        seen_in_file(cur.lastrowid)
        was_logged = merge_manual(conn, cur.lastrowid)
        merged += was_logged
        log.append((i, "merged" if was_logged else "new", cur.lastrowid))
    return added, dupes, merged, log


def merge_manual(conn, txn_id: int) -> int:
    """A payment you logged by hand and the same payment on the statement (same account and amount,
    within 3 days) become one row: the bank's row, carrying your category, note, person and splits."""
    t = conn.execute("SELECT * FROM transactions WHERE id=?", (txn_id,)).fetchone()
    m = conn.execute("""SELECT * FROM transactions WHERE channel='MANUAL' AND account_id=? AND amount=?
                          AND date BETWEEN date(?, '-3 day') AND date(?, '+3 day')
                        ORDER BY ABS(julianday(date) - julianday(?)), id LIMIT 1""",
                     (t["account_id"], t["amount"], t["date"], t["date"], t["date"])).fetchone()
    if not m:
        return 0
    note = " · ".join(x for x in (m["description"], m["notes"]) if x)
    fields = {"notes": note or t["notes"], "person_id": m["person_id"] or t["person_id"],
              "iou": m["iou"] or t["iou"], "excluded": m["excluded"]}
    if m["cat_source"] in ("user", "user_rule"):
        fields.update(category=m["category"], kind=m["kind"], cat_source="user", tax_tag=m["tax_tag"])
    conn.execute(f"UPDATE transactions SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?", [*fields.values(), txn_id])
    conn.execute("INSERT INTO merged_manual(txn_id, data) VALUES (?,?)", (txn_id, json.dumps(dict(m))))  # for undo
    conn.execute("UPDATE splits SET txn_id=? WHERE txn_id=?", (txn_id, m["id"]))
    conn.execute("DELETE FROM transactions WHERE id=?", (m["id"],))
    return 1


def post_process(conn):
    """Everything that depends on the whole history, run after each batch of imports."""
    try:
        res = categorize.llm_categorize_unknown(conn)
        if res.get("asked"):
            log.info("Claude categorized %s counterparties (%s learned)", res["asked"], res.get("learned"))
    except Exception as e:  # never fail an import because the API is unavailable
        log.warning("LLM categorization skipped: %s", e)
    transfers.match_transfers(conn)
    transfers.link_refunds(conn)
    recurring.detect(conn)
    alerts.generate(conn)
    from .. import networth
    networth.snapshot(conn)


@dataclass
class Ingested:
    import_id: int
    account_id: int | None = None
    result: dict = field(default_factory=dict)
    info: dict = field(default_factory=dict)  # investments: what the CAS / broker importer reported
    log: list = field(default_factory=list)


def open_file(path: Path, password: str | None = None) -> tuple[str, str, object]:
    """Read and parse without a database transaction: OCR can take a while and must not lock the app."""
    data = path.read_bytes()
    conn = connect()
    try:
        llm_enabled = bool(get_setting(conn, "llm_enabled"))
    finally:
        conn.close()
    kind, parsed = parse_file(data, path.name, password, llm_enabled)
    return _sha(data), kind, parsed


def ingest(conn, name: str, sha: str, kind: str, parsed, password: str | None = None, account_id: int | None = None,
           skip: frozenset = frozenset()) -> Ingested:
    """Store a parsed file. The caller commits it, or rolls it back for a preview."""
    from . import undo
    import_id = conn.execute("INSERT INTO imports(filename, sha256, status) VALUES (?,?, 'processing')", (name, sha)).lastrowid
    if kind == "investment":
        from . import cas
        sub, payload = parsed
        saved = {"before": undo.investments_before(conn, sub)}
        info = (cas.import_cas(conn, payload, password) if sub == "cas"
                else cas.import_holdings_snapshot(conn, payload) if sub == "holdings"
                else cas.import_tradebook(conn, payload))
        if "mf_cas_json" in info:
            saved["cas_file_before"] = undo.MF_CAS_FILE.read_text() if undo.MF_CAS_FILE.exists() else None
        conn.execute("UPDATE imports SET status='ok', parser=?, n_added=? WHERE id=?", (sub, info.get("added", 0), import_id))
        out = Ingested(import_id, info=info, result={k: v for k, v in info.items() if k != "mf_cas_json"})
    else:
        st = parsed
        before = {a["id"]: a["number_hint"] for a in conn.execute("SELECT id, number_hint FROM accounts").fetchall()}
        if account_id is None:
            account_id = resolve_account(conn, st, name)
        elif st.number_hint:  # remember your correction for the next statement from this account
            conn.execute("UPDATE accounts SET number_hint=NULL WHERE number_hint=? AND id != ?", (st.number_hint, account_id))
            conn.execute("UPDATE accounts SET number_hint=? WHERE id=? AND number_hint IS NULL", (st.number_hint, account_id))
        acct = conn.execute("SELECT name FROM accounts WHERE id=?", (account_id,)).fetchone()
        after = conn.execute("SELECT id, number_hint FROM accounts").fetchall()
        saved = {"account_created": account_id not in before,
                 "hints_before": [[a["id"], before.get(a["id"])] for a in after if before.get(a["id"]) != a["number_hint"]]}
        added, dupes, merged, log = store_statement(conn, st, import_id, account_id, skip)
        result = {"added": added, "duplicates": dupes, "merged": merged, "parser": st.parser, "account": acct["name"]}
        check = getattr(st, "ocr_check", None)
        if check and check["mismatches"]:
            rows_ = ", ".join(st.txns[i].date for i in check["mismatches"][:5])
            result["warning"] = (f"Read by OCR: {len(check['mismatches'])} row(s) don't match the running "
                                 f"balance ({rows_}). Check those amounts against the PDF.")
        conn.execute("""UPDATE imports SET status='ok', account_id=?, parser=?, n_added=?, n_duplicates=?,
                        period_start=?, period_end=?, closing_balance=?, statement_due=?, error=? WHERE id=?""",
                     (account_id, st.parser, added, dupes, st.period_start, st.period_end,
                      st.closing_balance, st.total_due, result.get("warning"), import_id))
        out = Ingested(import_id, account_id, result, log=log)
    conn.execute("INSERT INTO import_undo(import_id, data) VALUES (?,?)", (import_id, json.dumps(saved)))
    return out


def run_import(path: Path, sha: str, kind: str, parsed, password: str | None = None, account_id: int | None = None,
               skip: frozenset = frozenset(), move: bool = True, run_post: bool = True) -> dict:
    """Save a parsed file and file it away. If anything fails, none of its rows are kept."""
    from . import undo
    result = {"file": path.name, "status": "ok", "added": 0, "duplicates": 0}
    with tx() as conn:
        if conn.execute("SELECT 1 FROM imports WHERE sha256=? AND status='ok'", (sha,)).fetchone():
            conn.execute("INSERT INTO imports(filename, sha256, status) VALUES (?,?, 'duplicate_file')", (path.name, sha))
            result["status"] = "duplicate_file"
    if result["status"] == "duplicate_file":
        _move(path, ARCHIVE_DIR, move)
        return result
    try:
        with tx() as conn:
            r = ingest(conn, path.name, sha, kind, parsed, password, account_id, skip)
            if run_post:
                post_process(conn)
    except Exception as e:
        return _failed(path, sha, e, move)
    result.update(r.result, import_id=r.import_id)
    if "mf_cas_json" in r.info:
        undo.MF_CAS_FILE.write_text(r.info["mf_cas_json"])
    _move(path, ARCHIVE_DIR / date.today().strftime("%Y-%m"), move)
    return result


def _failed(path: Path, sha: str, e: Exception, move: bool) -> dict:
    if isinstance(e, NeedsPassword):
        status, error = "needs_password", str(e)
    else:
        log.error("Import failed for %s", path.name, exc_info=e)
        status, error = "failed", f"{type(e).__name__}: {e}"
    with tx() as conn:
        conn.execute("INSERT INTO imports(filename, sha256, status, error) VALUES (?,?,?,?)", (path.name, sha, status, error))
    _move(path, FAILED_DIR, move)
    return {"file": path.name, "status": status, "error": error, "added": 0, "duplicates": 0}


def import_file(path: Path, password: str | None = None, move: bool = True, run_post: bool = True) -> dict:
    path = Path(path)
    try:
        sha, kind, parsed = open_file(path, password)
    except Exception as e:
        return _failed(path, _sha(path.read_bytes()), e, move)
    return run_import(path, sha, kind, parsed, password, move=move, run_post=run_post)


def undo_import(import_id: int) -> dict:
    """Back up, then take the import back. The statement file stays in the archive."""
    from .. import backup
    from . import undo
    with tx() as conn:
        undo.summary(conn, import_id)  # refuse before making a backup
    backup.create("before-undo")
    with tx() as conn:
        out = undo.undo(conn, import_id)
    before = out.pop("cas_file_before")
    if before is None:
        undo.MF_CAS_FILE.unlink(missing_ok=True)
    elif before is not False:
        undo.MF_CAS_FILE.write_text(before)
    return out


def import_paths(paths: list[Path]) -> list[dict]:
    results = [import_file(p, run_post=False) for p in paths]
    if any(r["status"] == "ok" for r in results):
        with tx() as conn:
            post_process(conn)
    return results


def _move(path: Path, dest_dir: Path, move: bool):
    if not move or not path.exists() or path.parent == dest_dir:
        return
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / path.name
    i = 1
    while dest.exists():
        dest = dest_dir / f"{path.stem}_{i}{path.suffix}"
        i += 1
    shutil.move(str(path), dest)
