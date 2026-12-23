"""Import pipeline: detect file type -> parse -> resolve account -> dedupe -> categorize
-> post-process (transfers, refunds, recurring, alerts)."""

import hashlib
import logging
import re
import shutil
from datetime import date
from pathlib import Path

from .. import alerts, categorize, narration, recurring, transfers
from ..config import ARCHIVE_DIR, FAILED_DIR
from ..db import get_setting, tx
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


def store_statement(conn, st: ParsedStatement, import_id: int, account_id: int) -> tuple[int, int]:
    acct_type = conn.execute("SELECT type FROM accounts WHERE id=?", (account_id,)).fetchone()["type"]
    ctx = categorize.Context(conn)
    added = dupes = merged = 0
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
    for t, h, found in hashed:
        if found:
            dupes += 1
            continue
        same = _same_payment(conn, account_id, import_id, t, used)
        if same:
            used.add(same)
            dupes += 1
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
        merged += merge_manual(conn, cur.lastrowid)
    return added, dupes, merged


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


def import_file(path: Path, password: str | None = None, move: bool = True, run_post: bool = True) -> dict:
    path = Path(path)
    data = path.read_bytes()
    sha = _sha(data)
    result = {"file": path.name, "status": "ok", "added": 0, "duplicates": 0}
    with tx() as conn:
        prev = conn.execute("SELECT id FROM imports WHERE sha256=? AND status='ok'", (sha,)).fetchone()
        if prev:
            result["status"] = "duplicate_file"
            conn.execute("INSERT INTO imports(filename, sha256, status) VALUES (?,?, 'duplicate_file')", (path.name, sha))
            _move(path, ARCHIVE_DIR, move)
            return result
        cur = conn.execute("INSERT INTO imports(filename, sha256, status) VALUES (?,?, 'processing')", (path.name, sha))
        import_id = cur.lastrowid
        try:
            kind, parsed = parse_file(data, path.name, password, bool(get_setting(conn, "llm_enabled")))
            if kind == "investment":
                from . import cas
                sub, payload = parsed
                info = (cas.import_cas(conn, payload, password) if sub == "cas"
                        else cas.import_holdings_snapshot(conn, payload) if sub == "holdings"
                        else cas.import_tradebook(conn, payload))
                result.update(info)
                conn.execute("UPDATE imports SET status='ok', parser=?, n_added=? WHERE id=?",
                             (sub, info.get("added", 0), import_id))
            else:
                st = parsed
                acct = resolve_account(conn, st, path.name)
                added, dupes, merged = store_statement(conn, st, import_id, acct)
                result.update(added=added, duplicates=dupes, merged=merged, parser=st.parser,
                              account=conn.execute("SELECT name FROM accounts WHERE id=?", (acct,)).fetchone()["name"])
                check = getattr(st, "ocr_check", None)
                if check and check["mismatches"]:
                    rows_ = ", ".join(st.txns[i].date for i in check["mismatches"][:5])
                    result["warning"] = (f"Read by OCR: {len(check['mismatches'])} row(s) don't match the running "
                                         f"balance ({rows_}). Check those amounts against the PDF.")
                conn.execute("""UPDATE imports SET status='ok', account_id=?, parser=?, n_added=?, n_duplicates=?,
                                period_start=?, period_end=?, closing_balance=?, statement_due=?, error=? WHERE id=?""",
                             (acct, st.parser, added, dupes, st.period_start, st.period_end,
                              st.closing_balance, st.total_due, result.get("warning"), import_id))
        except NeedsPassword as e:
            result.update(status="needs_password", error=str(e))
        except Exception as e:
            log.exception("Import failed for %s", path.name)
            result.update(status="failed", error=f"{type(e).__name__}: {e}")
        if result["status"] != "ok":
            conn.execute("UPDATE imports SET status=?, error=? WHERE id=?", (result["status"], result["error"], import_id))
        elif run_post:
            post_process(conn)
    if result["status"] == "ok":
        _move(path, ARCHIVE_DIR / date.today().strftime("%Y-%m"), move)
    else:
        _move(path, FAILED_DIR, move)
    return result


def import_paths(paths: list[Path]) -> list[dict]:
    results = [import_file(p, run_post=False) for p in paths]
    if any(r["status"] == "ok" for r in results):
        with tx() as conn:
            post_process(conn)
    return results


def _move(path: Path, dest_dir: Path, move: bool):
    if not move or not path.exists():
        return
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / path.name
    i = 1
    while dest.exists():
        dest = dest_dir / f"{path.stem}_{i}{path.suffix}"
        i += 1
    shutil.move(str(path), dest)
