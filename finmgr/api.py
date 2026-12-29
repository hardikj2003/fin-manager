"""FastAPI app: JSON API under /api plus the built dashboard."""

import json
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import alerts, analytics, backup, categorize, investments, networth, secrets, tax, watcher
from .config import BACKUP_DIR, FAILED_DIR, INBOX_DIR, WEB_DIST
from .db import all_settings, connect, get_setting, init_db, one, rows, set_setting, tx
from .importers import import_file, preview, undo, undo_import

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    init_db()
    preview.clear()
    backups = backup.start()
    obs = watcher.start()
    try:
        watcher.import_inbox()  # anything dropped while the app was closed
    except Exception:
        log.exception("Initial inbox import failed")
    yield
    backups.set()
    obs.stop()


app = FastAPI(title="Fin Manager", lifespan=lifespan)

LOCAL_HOSTS = ["127.0.0.1", "localhost"]


@app.middleware("http")
async def block_other_sites(request: Request, call_next):
    """A web page open in your browser must not be able to send requests (uploads, edits) to this app."""
    origin = request.headers.get("origin")
    if (origin and urlsplit(origin).hostname not in LOCAL_HOSTS) or request.headers.get("sec-fetch-site") == "cross-site":
        return JSONResponse({"detail": "Requests from other sites are blocked."}, status_code=403)
    return await call_next(request)


# Added last so it runs first: stops DNS rebinding, where a site points its own name at 127.0.0.1.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)


def q(fn, *a, **kw):
    conn = connect()
    try:
        return fn(conn, *a, **kw)
    finally:
        conn.close()


def _refresh(conn):
    """Keep alerts and net worth in step after an edit."""
    alerts.generate(conn)
    networth.snapshot(conn)


# --- Dashboard --------------------------------------------------------------

@app.get("/api/overview")
def overview(month: str | None = None):
    return q(analytics.overview, month)


@app.get("/api/trends")
def trends(month: str | None = None, months: int = 6):
    conn = connect()
    try:
        month = month or (analytics.months_available(conn) or [date.today().strftime("%Y-%m")])[0]
        return analytics.category_trend(conn, month, months)
    finally:
        conn.close()


def _require_llm():
    conn = connect()
    try:
        if not get_setting(conn, "llm_enabled"):
            raise HTTPException(400, "Claude is turned off (offline mode). Turn it on in Settings to use this.")
    finally:
        conn.close()


@app.get("/api/insights")
def insights(month: str):
    from . import llm
    _require_llm()
    conn = connect()
    try:
        agg = {
            "month": month,
            "this_month": analytics.month_totals(conn, month),
            "last_6_months": analytics.cashflow(conn, 6, month),
            "categories": analytics.by_category(conn, month),
            "top_merchants": analytics.top_merchants(conn, month, 10),
            "budgets": analytics.budgets_status(conn, month),
            "subscriptions": analytics.subscriptions(conn)["items"][:20],
        }
    finally:
        conn.close()
    try:
        return {"text": llm.monthly_insights(agg)}
    except llm.LLMUnavailable as e:
        raise HTTPException(400, str(e))


# --- Transactions -----------------------------------------------------------

@app.get("/api/transactions")
def transactions(month: str | None = None, account_id: int | None = None, category: str | None = None,
                 kind: str | None = None, search: str | None = None, person_id: int | None = None,
                 limit: int = 500, offset: int = 0):
    where, params = ["1=1"], []
    if month:
        where.append("substr(t.date,1,7)=?"); params.append(month)
    if account_id:
        where.append("t.account_id=?"); params.append(account_id)
    if category:
        where.append("t.category=?"); params.append(category)
    if kind:
        where.append("t.kind=?"); params.append(kind)
    if person_id:
        where.append("t.person_id=?"); params.append(person_id)
    if search:
        where.append("(t.description LIKE ? OR t.counterparty LIKE ? OR t.notes LIKE ?)")
        params += [f"%{search}%"] * 3
    sql = f"""SELECT t.*, a.name AS account, p.name AS person,
                     (SELECT COALESCE(SUM(share),0) FROM splits s WHERE s.txn_id=t.id) AS split_total
              FROM transactions t JOIN accounts a ON a.id=t.account_id LEFT JOIN people p ON p.id=t.person_id
              WHERE {' AND '.join(where)} ORDER BY t.date DESC, t.id LIMIT ? OFFSET ?"""
    conn = connect()
    try:
        total = one(conn, f"SELECT COUNT(*) n FROM transactions t WHERE {' AND '.join(where)}", params)["n"]
        return {"total": total, "items": rows(conn, sql, params + [limit, offset])}
    finally:
        conn.close()


class TxnPatch(BaseModel):
    category: str | None = None
    kind: str | None = None
    notes: str | None = None
    excluded: bool | None = None
    iou: bool | None = None
    person_id: int | None = None
    tax_tag: str | None = None
    apply_to_counterparty: bool = False


@app.patch("/api/transactions/{tid}")
def patch_txn(tid: int, body: TxnPatch):
    with tx() as conn:
        t = one(conn, "SELECT * FROM transactions WHERE id=?", (tid,))
        if not t:
            raise HTTPException(404)
        fields = body.model_dump(exclude_unset=True, exclude={"apply_to_counterparty"})
        if "category" in fields:
            cat = one(conn, "SELECT kind, tax_tag FROM categories WHERE name=?", (fields["category"],))
            if not cat:
                raise HTTPException(400, "Unknown category")
            if "kind" not in fields:
                k = cat["kind"]
                fields["kind"] = "refund" if k == "expense" and t["amount"] > 0 else k
            fields.setdefault("tax_tag", cat["tax_tag"])
            fields["cat_source"] = "user"
            if fields["kind"] not in ("transfer", "cc_payment") and t["transfer_id"]:
                conn.execute("UPDATE transactions SET transfer_id=NULL WHERE id IN (?,?)", (tid, t["transfer_id"]))
        for k in ("excluded", "iou"):
            if k in fields:
                fields[k] = int(fields[k])
        if {"kind", "iou", "person_id"} & fields.keys():
            fields["cat_source"] = "user"  # your choice: automatic re-categorization must not undo it
        if fields:
            conn.execute(f"UPDATE transactions SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?",
                         [*fields.values(), tid])
        n = 0
        if body.apply_to_counterparty and body.category and t["counterparty"]:
            # The choice is the rule, so this row follows it too, unless this edit also set something just for it.
            follows = not {"kind", "iou", "person_id"} & body.model_fields_set
            if follows:
                conn.execute("UPDATE transactions SET cat_source='user_rule' WHERE id=?", (tid,))
            n = categorize.set_counterparty_rule(conn, t["counterparty"], body.category,
                                                 fields.get("kind") if fields.get("kind") == "p2p" else None,
                                                 body.person_id)
            if follows and not one(conn, "SELECT transfer_id FROM transactions WHERE id=?", (tid,))["transfer_id"]:
                n -= 1  # don't count this row among the "other" ones
        _refresh(conn)
        return {"ok": True, "also_updated": n}


class ManualTxnIn(BaseModel):
    date: str
    account_id: int
    amount: float                # positive; direction says which way
    direction: str = "out"       # out | in
    description: str             # payee or what it was for
    category: str | None = None  # None = categorize automatically
    notes: str | None = None
    person_id: int | None = None


@app.post("/api/transactions")
def add_transaction(body: ManualTxnIn):
    """Log a transaction by hand: cash spends, or a UPI/card payment you want to remember. A logged
    bank/card payment merges into the statement's row when that statement is imported."""
    from . import recurring
    from .narration import clean_counterparty
    if body.amount <= 0 or body.direction not in ("out", "in"):
        raise HTTPException(400, "Amount must be positive; direction is 'out' or 'in'")
    amount = round(-body.amount if body.direction == "out" else body.amount, 2)
    with tx() as conn:
        acct = one(conn, "SELECT * FROM accounts WHERE id=?", (body.account_id,))
        if not acct:
            raise HTTPException(400, "Unknown account")
        cp = clean_counterparty(body.description)
        if body.category:
            cat = one(conn, "SELECT kind, tax_tag FROM categories WHERE name=?", (body.category,))
            if not cat:
                raise HTTPException(400, "Unknown category")
            kind = "refund" if cat["kind"] == "expense" and amount > 0 else cat["kind"]
            c = {"category": body.category, "kind": kind, "cat_source": "user", "tax_tag": cat["tax_tag"],
                 "person_id": None, "iou": 0}
        else:
            c = categorize.classify(categorize.Context(conn), {
                "amount": amount, "description": body.description, "counterparty": cp,
                "channel": "MANUAL", "account_type": acct["type"]})
            c["tax_tag"] = None
        if body.person_id:
            p = one(conn, "SELECT track_balance FROM people WHERE id=?", (body.person_id,))
            c.update(person_id=body.person_id, iou=1 if p and p["track_balance"] else 0, cat_source="user")
            if not body.category:  # otherwise a loan would also count as spending
                c.update(category="People & P2P", kind="p2p")
        cur = conn.execute("""
            INSERT INTO transactions(account_id, date, amount, description, counterparty, channel, category, kind,
                                     cat_source, person_id, iou, tax_tag, notes, hash)
            VALUES (?,?,?,?,?, 'MANUAL', ?,?,?,?,?,?,?,?)""",
            (body.account_id, body.date, amount, body.description, cp, c["category"], c["kind"], c["cat_source"],
             c["person_id"], c["iou"], c["tax_tag"], body.notes, f"manual:{uuid.uuid4().hex}"))
        recurring.detect(conn)
        alerts.generate(conn)
        networth.snapshot(conn)
        return {"id": cur.lastrowid, "category": c["category"], "kind": c["kind"]}


@app.delete("/api/transactions/{tid}")
def delete_transaction(tid: int):
    """Only hand-logged rows can be deleted; statement rows are hidden instead, so a re-import
    can't bring them back as duplicates."""
    with tx() as conn:
        t = one(conn, "SELECT channel FROM transactions WHERE id=?", (tid,))
        if not t:
            raise HTTPException(404)
        if t["channel"] != "MANUAL":
            raise HTTPException(400, "Statement transactions can't be deleted; use Hide instead.")
        conn.execute("DELETE FROM splits WHERE txn_id=?", (tid,))
        conn.execute("DELETE FROM transactions WHERE id=?", (tid,))
        _refresh(conn)
    return {"ok": True}


class SplitIn(BaseModel):
    person_id: int
    share: float


@app.put("/api/transactions/{tid}/splits")
def set_splits(tid: int, splits: list[SplitIn]):
    with tx() as conn:
        conn.execute("DELETE FROM splits WHERE txn_id=?", (tid,))
        for s in splits:
            if s.share:
                conn.execute("INSERT INTO splits(txn_id, person_id, share) VALUES (?,?,?)", (tid, s.person_id, s.share))
        alerts.generate(conn)
    return {"ok": True}


@app.get("/api/transactions/{tid}/splits")
def get_splits(tid: int):
    return q(lambda c: rows(c, "SELECT s.*, p.name FROM splits s JOIN people p ON p.id=s.person_id WHERE txn_id=?", (tid,)))


# --- Review queue -----------------------------------------------------------

@app.get("/api/review")
def review():
    return q(analytics.review_queue)


class ReviewIn(BaseModel):
    counterparty: str
    category: str
    as_person: bool = False
    track_balance: bool = False


@app.post("/api/review")
def review_assign(body: ReviewIn):
    with tx() as conn:
        person_id = None
        if body.as_person:
            p = categorize.ensure_person(conn, body.counterparty)
            conn.execute("UPDATE people SET relation=COALESCE(relation,'other'), track_balance=? WHERE id=?",
                         (int(body.track_balance), p["id"]))
            person_id = p["id"]
        n = categorize.set_counterparty_rule(conn, body.counterparty, "People & P2P" if body.as_person else body.category,
                                             "p2p" if body.as_person else None, person_id)
        _refresh(conn)
        return {"updated": n}


@app.post("/api/llm/categorize")
def llm_categorize():
    from . import llm
    _require_llm()
    with tx() as conn:
        try:
            return categorize.llm_categorize_unknown(conn)
        except llm.LLMUnavailable as e:
            raise HTTPException(400, str(e))


# --- Reference data ---------------------------------------------------------

@app.get("/api/categories")
def categories():
    return q(lambda c: rows(c, "SELECT * FROM categories ORDER BY grp, name"))


class CategoryIn(BaseModel):
    name: str
    grp: str = "Lifestyle"
    kind: str = "expense"
    tax_tag: str | None = None


@app.post("/api/categories")
def add_category(body: CategoryIn):
    with tx() as conn:
        conn.execute("INSERT OR REPLACE INTO categories(name, grp, kind, tax_tag) VALUES (?,?,?,?)",
                     (body.name, body.grp, body.kind, body.tax_tag))
    return {"ok": True}


@app.get("/api/rules")
def list_rules():
    return q(lambda c: rows(c, "SELECT * FROM rules WHERE source != 'seed' ORDER BY priority DESC, pattern"))


@app.delete("/api/rules/{rid}")
def delete_rule(rid: int):
    with tx() as conn:
        r = one(conn, "SELECT pattern FROM rules WHERE id=?", (rid,))
        conn.execute("DELETE FROM rules WHERE id=?", (rid,))
        if r:
            conn.execute("UPDATE transactions SET cat_source='none' WHERE counterparty=? AND cat_source != 'user'", (r["pattern"],))
            categorize.reclassify(conn, "t.counterparty=?", (r["pattern"],))
    return {"ok": True}


@app.get("/api/accounts")
def accounts():
    return q(networth.balances)


class AccountPatch(BaseModel):
    name: str | None = None
    credit_limit: float | None = None
    active: bool | None = None


@app.patch("/api/accounts/{aid}")
def patch_account(aid: int, body: AccountPatch):
    f = body.model_dump(exclude_unset=True)
    if "active" in f:
        f["active"] = int(f["active"])
    with tx() as conn:
        if f:
            conn.execute(f"UPDATE accounts SET {', '.join(f'{k}=?' for k in f)} WHERE id=?", [*f.values(), aid])
    return {"ok": True}


class BalanceIn(BaseModel):
    date: str          # yyyy-mm-dd the balance is "as of" (end of that day)
    balance: float     # savings: account balance; card: amount you owe


@app.post("/api/accounts/{aid}/balance")
def set_balance(aid: int, body: BalanceIn):
    """A balance you type in becomes an anchor like a statement's closing balance:
    transactions after that date roll it forward, and a later statement supersedes it."""
    with tx() as conn:
        a = one(conn, "SELECT * FROM accounts WHERE id=?", (aid,))
        if not a:
            raise HTTPException(404)
        is_card = a["type"] == "credit_card"
        if a["type"] == "cash":
            # Less cash than expected means you spent some without logging it: record that as spending.
            expected = networth.account_balance(conn, a, body.date)
            gap = round((expected or 0) - body.balance, 2)
            if expected is not None and gap > 0:
                conn.execute("""INSERT INTO transactions(account_id, date, amount, description, counterparty, channel,
                                                         category, kind, cat_source, hash)
                                VALUES (?,?,?, 'Cash spent but not logged', 'UNLOGGED CASH', 'MANUAL',
                                        'Unlogged Cash', 'expense', 'user', ?)""",
                             (aid, body.date, -gap, f"manual:{uuid.uuid4().hex}"))
        conn.execute("""INSERT INTO imports(filename, sha256, account_id, parser, status, period_start, period_end,
                                            closing_balance, statement_due)
                        VALUES ('Balance entered by you', ?, ?, 'manual_balance', 'ok', ?, ?, ?, ?)""",
                     (f"manual:{aid}:{body.date}:{body.balance}", aid, body.date, body.date,
                      None if is_card else body.balance, abs(body.balance) if is_card else None))
        _refresh(conn)
    return {"ok": True}


# --- Imports ----------------------------------------------------------------

@app.get("/api/imports")
def imports():
    conn = connect()
    try:
        return {
            "history": rows(conn, """SELECT i.*, a.name account,
                                        i.status='ok' AND EXISTS (SELECT 1 FROM import_undo u WHERE u.import_id=i.id) can_undo
                                     FROM imports i LEFT JOIN accounts a ON a.id=i.account_id
                                     ORDER BY i.id DESC LIMIT 100"""),
            "inbox": [p.name for p in watcher.pending_files()],
            "failed": sorted(p.name for p in FAILED_DIR.iterdir() if p.is_file() and not p.name.startswith(".")),
            "inbox_path": str(INBOX_DIR),
        }
    finally:
        conn.close()


# Plain functions, not async: reading a PDF is slow, and FastAPI runs these in a worker thread so the
# rest of the app stays responsive.
@app.post("/api/imports/preview")
def preview_files(files: list[UploadFile] = File(...)):
    return {"tokens": [preview.add(f.filename, f.file) for f in files]}


@app.get("/api/imports/preview")
def list_previews():
    return {"items": preview.views()}


class PreviewPatch(BaseModel):
    password: str | None = None
    account_id: int | None = None


@app.patch("/api/imports/preview/{token}")
def change_preview(token: str, body: PreviewPatch):
    try:
        preview.change(token, body.password, body.account_id)
    except preview.Gone as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


@app.delete("/api/imports/preview/{token}")
def discard_preview(token: str):
    preview.discard(token)
    return {"ok": True}


class ConfirmIn(BaseModel):
    skip: list[int] = []  # row numbers you unticked


@app.post("/api/imports/preview/{token}/confirm")
def confirm_preview(token: str, body: ConfirmIn):
    with watcher._lock:
        try:
            return preview.confirm(token, body.skip)
        except preview.Gone as e:
            raise HTTPException(404, str(e))


@app.get("/api/imports/{import_id}/undo")
def undo_summary(import_id: int):
    try:
        return q(undo.summary, import_id)
    except undo.CannotUndo as e:
        raise HTTPException(400, str(e))


@app.post("/api/imports/{import_id}/undo")
def undo_one_import(import_id: int):
    with watcher._lock:
        try:
            return undo_import(import_id)
        except undo.CannotUndo as e:
            raise HTTPException(400, str(e))


@app.post("/api/imports/scan")
def scan_inbox():
    return {"results": watcher.import_inbox()}


class RetryIn(BaseModel):
    filename: str
    password: str | None = None


@app.post("/api/imports/retry")
def retry(body: RetryIn):
    path = FAILED_DIR / Path(body.filename).name
    if not path.exists():
        raise HTTPException(404, "File not found in failed folder")
    return import_file(path, password=body.password)


# --- Subscriptions, budgets, people ----------------------------------------

@app.get("/api/subscriptions")
def subscriptions():
    return q(analytics.subscriptions)


class RecurringPatch(BaseModel):
    status: str | None = None
    user_confirmed: bool | None = None


@app.patch("/api/subscriptions/{rid}")
def patch_sub(rid: int, body: RecurringPatch):
    f = body.model_dump(exclude_unset=True)
    if "user_confirmed" in f:
        f["user_confirmed"] = int(f["user_confirmed"])
    with tx() as conn:
        if f:
            conn.execute(f"UPDATE recurring SET {', '.join(f'{k}=?' for k in f)} WHERE id=?", [*f.values(), rid])
        r = one(conn, "SELECT key FROM recurring WHERE id=?", (rid,))
        if r:
            conn.execute("UPDATE alerts SET dismissed=1 WHERE type='subscription_new' AND ref=?", (r["key"],))
    return {"ok": True}


@app.get("/api/budgets")
def budgets(month: str | None = None):
    conn = connect()
    try:
        month = month or (analytics.months_available(conn) or [date.today().strftime("%Y-%m")])[0]
        return {"month": month, "items": analytics.budgets_status(conn, month),
                "trend": analytics.category_trend(conn, month, 6)}
    finally:
        conn.close()


class BudgetIn(BaseModel):
    category: str
    monthly_limit: float | None


@app.put("/api/budgets")
def put_budget(body: BudgetIn):
    with tx() as conn:
        if body.monthly_limit:
            conn.execute("INSERT OR REPLACE INTO budgets(category, monthly_limit) VALUES (?,?)",
                         (body.category, body.monthly_limit))
        else:
            conn.execute("DELETE FROM budgets WHERE category=?", (body.category,))
    return {"ok": True}


@app.get("/api/people")
def people():
    return q(analytics.people)


class PersonPatch(BaseModel):
    name: str | None = None
    relation: str | None = None
    track_balance: bool | None = None


@app.patch("/api/people/{pid}")
def patch_person(pid: int, body: PersonPatch):
    f = body.model_dump(exclude_unset=True)
    with tx() as conn:
        if "track_balance" in f:
            f["track_balance"] = int(f["track_balance"])
            conn.execute("UPDATE transactions SET iou=? WHERE person_id=? AND cat_source != 'user'",
                         (f["track_balance"], pid))
        f.setdefault("relation", "other")
        conn.execute(f"UPDATE people SET {', '.join(f'{k}=?' for k in f)} WHERE id=?", [*f.values(), pid])
    return {"ok": True}


class MerchantIn(BaseModel):
    category: str


@app.post("/api/people/{pid}/not-a-person")
def not_a_person(pid: int, body: MerchantIn):
    """A UPI name that's really a shop: turn it into a merchant rule."""
    with tx() as conn:
        p = one(conn, "SELECT * FROM people WHERE id=?", (pid,))
        if not p:
            raise HTTPException(404)
        # Rows you marked as an IOU are locked to "person"; unlock them so the shop's category applies.
        conn.execute("UPDATE transactions SET cat_source='none' WHERE person_id=? AND category='People & P2P'", (pid,))
        conn.execute("UPDATE transactions SET person_id=NULL, iou=0 WHERE person_id=?", (pid,))
        conn.execute("DELETE FROM splits WHERE person_id=?", (pid,))
        conn.execute("DELETE FROM people WHERE id=?", (pid,))
        n = 0
        for alias in set(json.loads(p["aliases"]) + [p["name"]]):
            n += categorize.set_counterparty_rule(conn, alias, body.category)
    return {"updated": n}


# --- Investments, net worth, goals -----------------------------------------

@app.get("/api/investments")
def get_investments():
    return q(investments.summary)


@app.post("/api/investments/refresh")
def refresh_prices():
    with tx() as conn:
        r = investments.refresh_prices(conn)
        networth.snapshot(conn)
        return r


class HoldingIn(BaseModel):
    asset_type: str
    name: str
    units: float | None = None
    invested: float | None = None
    value: float | None = None
    price: float | None = None
    symbol: str | None = None
    interest_rate: float | None = None
    start_date: str | None = None
    maturity_date: str | None = None
    tax_tag: str | None = None


@app.post("/api/holdings")
def add_holding(body: HoldingIn):
    h = body.model_dump()
    if h["value"] is None and h["units"] and h["price"]:
        h["value"] = h["units"] * h["price"]
    if h["value"] is None:
        h["value"] = h["invested"]
    if h["tax_tag"] is None and h["asset_type"] == "ppf":
        h["tax_tag"] = "80C"
    with tx() as conn:
        cols = ["source", *h.keys()]
        conn.execute(f"INSERT INTO holdings({','.join(cols)}, folio) VALUES ({','.join('?' * len(cols))}, '')",
                     ["manual", *h.values()])
        networth.snapshot(conn)
    return {"ok": True}


@app.patch("/api/holdings/{hid}")
def patch_holding(hid: int, body: HoldingIn):
    f = body.model_dump(exclude_unset=True)
    with tx() as conn:
        conn.execute(f"UPDATE holdings SET {', '.join(f'{k}=?' for k in f)}, updated_at=datetime('now') WHERE id=?",
                     [*f.values(), hid])
        networth.snapshot(conn)
    return {"ok": True}


@app.delete("/api/holdings/{hid}")
def delete_holding(hid: int):
    with tx() as conn:
        conn.execute("DELETE FROM holdings WHERE id=? AND source='manual'", (hid,))
    return {"ok": True}


class ContributionIn(BaseModel):
    date: str
    amount: float
    note: str | None = None


@app.post("/api/holdings/{hid}/contributions")
def add_contribution(hid: int, body: ContributionIn):
    """PPF / NPS / EPF deposits: counted toward value and the 80C / 80CCD(1B) tracker."""
    import hashlib
    with tx() as conn:
        conn.execute("""INSERT INTO inv_transactions(holding_id, date, type, amount, description, hash)
                        VALUES (?,?, 'contribution', ?, ?, ?)""",
                     (hid, body.date, body.amount, body.note,
                      hashlib.sha1(f"{hid}|{body.date}|{body.amount}|{body.note}".encode()).hexdigest()))
        conn.execute("UPDATE holdings SET value=COALESCE(value,0)+?, invested=COALESCE(invested,0)+? WHERE id=?",
                     (body.amount, body.amount, hid))
    return {"ok": True}


@app.get("/api/networth")
def get_networth():
    conn = connect()
    try:
        cur = networth.current(conn)
        return {"current": cur, "history": networth.history(conn),
                "liabilities": rows(conn, "SELECT * FROM liabilities")}
    finally:
        conn.close()


class LiabilityIn(BaseModel):
    name: str
    type: str = "loan"
    outstanding: float
    emi: float | None = None
    interest_rate: float | None = None


@app.post("/api/liabilities")
def add_liability(body: LiabilityIn):
    with tx() as conn:
        conn.execute("INSERT INTO liabilities(name, type, outstanding, emi, interest_rate) VALUES (?,?,?,?,?)",
                     (body.name, body.type, body.outstanding, body.emi, body.interest_rate))
        networth.snapshot(conn)
    return {"ok": True}


@app.delete("/api/liabilities/{lid}")
def delete_liability(lid: int):
    with tx() as conn:
        conn.execute("DELETE FROM liabilities WHERE id=?", (lid,))
        networth.snapshot(conn)
    return {"ok": True}


@app.get("/api/goals")
def goals():
    conn = connect()
    try:
        hs = {h["id"]: h for h in investments.summary(conn)["holdings"]}
        out = []
        for g in rows(conn, "SELECT * FROM goals ORDER BY target_date"):
            linked = json.loads(g["linked_holdings"])
            g["linked_holdings"] = linked
            saved = g["saved_manual"] + sum(hs[i]["value"] or 0 for i in linked if i in hs)
            g["saved"] = round(saved, 2)
            g["progress"] = round(saved / g["target_amount"], 3) if g["target_amount"] else None
            if g["target_date"]:
                months_left = max(1, (date.fromisoformat(g["target_date"]) - date.today()).days / 30.44)
                g["needed_per_month"] = round(max(0, g["target_amount"] - saved) / months_left, 2)
            out.append(g)
        return out
    finally:
        conn.close()


class GoalIn(BaseModel):
    name: str
    target_amount: float
    target_date: str | None = None
    linked_holdings: list[int] = []
    saved_manual: float = 0


@app.post("/api/goals")
def add_goal(body: GoalIn):
    with tx() as conn:
        conn.execute("INSERT INTO goals(name, target_amount, target_date, linked_holdings, saved_manual) VALUES (?,?,?,?,?)",
                     (body.name, body.target_amount, body.target_date, json.dumps(body.linked_holdings), body.saved_manual))
    return {"ok": True}


@app.put("/api/goals/{gid}")
def put_goal(gid: int, body: GoalIn):
    with tx() as conn:
        conn.execute("UPDATE goals SET name=?, target_amount=?, target_date=?, linked_holdings=?, saved_manual=? WHERE id=?",
                     (body.name, body.target_amount, body.target_date, json.dumps(body.linked_holdings),
                      body.saved_manual, gid))
    return {"ok": True}


@app.delete("/api/goals/{gid}")
def delete_goal(gid: int):
    with tx() as conn:
        conn.execute("DELETE FROM goals WHERE id=?", (gid,))
    return {"ok": True}


# --- Tax --------------------------------------------------------------------

@app.get("/api/tax")
def get_tax(fy: str | None = None):
    conn = connect()
    try:
        fys = tax.available_fys(conn)
        fy = fy or tax.fy_of(date.today())
        return {"fy": fy, "fys": fys, "deductions": tax.deductions(conn, fy),
                "gains": tax.capital_gains(conn, fy), "summaries": tax.fy_summaries(conn)}
    finally:
        conn.close()


class TaxEntryIn(BaseModel):
    fy: str
    section: str
    amount: float
    note: str | None = None


@app.post("/api/tax/entries")
def add_tax_entry(body: TaxEntryIn):
    with tx() as conn:
        conn.execute("INSERT INTO tax_entries(fy, section, amount, note) VALUES (?,?,?,?)",
                     (body.fy, body.section, body.amount, body.note))
    return {"ok": True}


@app.delete("/api/tax/entries/{eid}")
def delete_tax_entry(eid: int):
    with tx() as conn:
        conn.execute("DELETE FROM tax_entries WHERE id=?", (eid,))
    return {"ok": True}


# --- Alerts & settings ------------------------------------------------------

@app.get("/api/alerts")
def get_alerts():
    return q(lambda c: rows(c, "SELECT * FROM alerts WHERE dismissed=0 ORDER BY created_at DESC, id DESC"))


@app.post("/api/alerts/{aid}/dismiss")
def dismiss_alert(aid: int):
    with tx() as conn:
        conn.execute("UPDATE alerts SET dismissed=1 WHERE id=?", (aid,))
    return {"ok": True}


@app.get("/api/settings")
def get_settings():
    return {"settings": q(all_settings), "secrets": secrets.status(), "pdf_slots": secrets.PDF_SLOTS}


@app.put("/api/settings")
def put_settings(body: dict):
    with tx() as conn:
        for k, v in body.items():
            set_setting(conn, k, v)
        if {"self_names", "employers"} & body.keys():
            categorize.reclassify(conn)
    return {"ok": True}


class SecretIn(BaseModel):
    slot: str          # "anthropic_api_key" or "pdf:<slot>"
    value: str | None  # empty clears it


@app.put("/api/secrets")
def put_secret(body: SecretIn):
    if body.slot != secrets.API_KEY_SLOT and not (body.slot.startswith("pdf:") and body.slot[4:] in secrets.PDF_SLOTS):
        raise HTTPException(400, "Unknown slot")
    secrets.set_secret(body.slot, body.value)
    return {"ok": True}


# --- Backups ----------------------------------------------------------------

@app.get("/api/backups")
def get_backups():
    return {"items": backup.list_backups(), "path": str(BACKUP_DIR)}


@app.post("/api/backups")
def create_backup():
    b = backup.create("manual")
    if not b:
        raise HTTPException(400, "There is no data to back up yet.")
    return b


class RestoreIn(BaseModel):
    name: str


@app.post("/api/backups/restore")
def restore_backup(body: RestoreIn):
    with watcher._lock:  # not in the middle of an import
        try:
            return backup.restore(body.name)
        except backup.BackupError as e:
            raise HTTPException(400, str(e))


# --- Frontend ---------------------------------------------------------------

if WEB_DIST.exists():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        # Resolve first: "../" or an absolute path must never reach files outside the dashboard folder.
        root = WEB_DIST.resolve()
        f = (root / path).resolve()
        if path and f.is_relative_to(root) and f.is_file():
            return FileResponse(f)
        # index.html names the current hashed bundle; never let the window keep a stale copy
        return FileResponse(WEB_DIST / "index.html", headers={"Cache-Control": "no-cache"})
