"""Account balances, card dues and monthly net-worth snapshots."""

import calendar
import json
from datetime import date

from . import investments
from .db import one, rows


def _cash_moves(conn, acct_id: int, after: str, as_of: str) -> tuple[float, int]:
    """Cash in hand changes with entries logged in the Cash account and with ATM withdrawals elsewhere."""
    r = one(conn, """SELECT COALESCE(SUM(CASE WHEN account_id=:a THEN amount ELSE -amount END), 0) s, COUNT(*) n
                     FROM transactions WHERE date > :after AND date <= :as_of
                       AND (account_id=:a OR (category='Cash Withdrawal' AND kind='transfer' AND excluded=0))""",
            {"a": acct_id, "after": after, "as_of": as_of})
    return r["s"], r["n"]


def account_balance(conn, acct: dict, as_of: str) -> float | None:
    """Savings: last statement closing balance rolled forward. Cards: outstanding (positive = you owe)."""
    imp = one(conn, """SELECT period_end, closing_balance, statement_due FROM imports
                       WHERE account_id=? AND status='ok' AND period_end <= ?
                         AND (closing_balance IS NOT NULL OR statement_due IS NOT NULL)
                       ORDER BY period_end DESC, id DESC LIMIT 1""", (acct["id"], as_of))
    if acct["type"] == "cash":
        anchored = imp and imp["closing_balance"] is not None
        moved, n = _cash_moves(conn, acct["id"], imp["period_end"] if anchored else "", as_of)
        if not anchored and not n:
            return None
        return round((imp["closing_balance"] if anchored else 0) + moved, 2)
    if acct["type"] == "credit_card":
        if imp and imp["statement_due"] is not None:
            after = one(conn, "SELECT COALESCE(SUM(amount),0) s FROM transactions WHERE account_id=? AND date>? AND date<=?",
                        (acct["id"], imp["period_end"], as_of))["s"]
            return round(imp["statement_due"] - after, 2)
        s = one(conn, "SELECT COALESCE(SUM(amount),0) s, COUNT(*) n FROM transactions WHERE account_id=? AND date<=?",
                (acct["id"], as_of))
        return round(max(0.0, -s["s"]), 2) if s["n"] else None
    if imp and imp["closing_balance"] is not None:
        after = one(conn, "SELECT COALESCE(SUM(amount),0) s FROM transactions WHERE account_id=? AND date>? AND date<=?",
                    (acct["id"], imp["period_end"], as_of))["s"]
        return round(imp["closing_balance"] + after, 2)
    # fall back to the running balance printed on the last transaction
    last = one(conn, """SELECT balance FROM transactions WHERE account_id=? AND date<=? AND balance IS NOT NULL
                        ORDER BY date DESC, id ASC LIMIT 1""", (acct["id"], as_of))
    return last["balance"] if last else None


def balances(conn, as_of: str | None = None) -> list[dict]:
    as_of = as_of or date.today().isoformat()
    out = []
    for a in rows(conn, "SELECT * FROM accounts WHERE active=1"):
        a["balance"] = account_balance(conn, a, as_of)
        a["last_txn"] = (one(conn, "SELECT MAX(date) d FROM transactions WHERE account_id=?", (a["id"],)) or {})["d"]
        out.append(a)
    return out


def current(conn) -> dict:
    accts = balances(conn)
    cash = sum(a["balance"] or 0 for a in accts if a["type"] != "credit_card")
    cards = sum(max(0, a["balance"] or 0) for a in accts if a["type"] == "credit_card")
    inv = investments.summary(conn)["total_value"]
    loans = (one(conn, "SELECT COALESCE(SUM(outstanding),0) s FROM liabilities") or {})["s"]
    return {"cash": round(cash, 2), "investments": inv, "card_dues": round(cards, 2), "loans": round(loans, 2),
            "net_worth": round(cash + inv - cards - loans, 2), "accounts": accts}


def _month_end(y, m) -> str:
    return date(y, m, calendar.monthrange(y, m)[1]).isoformat()


def snapshot(conn):
    """Store the current month's net worth and back-fill earlier months' cash/card positions."""
    first = one(conn, "SELECT MIN(date) d FROM transactions")["d"]
    if not first:
        return
    today = date.today()
    cur = current(conn)
    y, m = int(first[:4]), int(first[5:7])
    while (y, m) <= (today.year, today.month):
        end = min(_month_end(y, m), today.isoformat())
        is_current = (y, m) == (today.year, today.month)
        if is_current:
            cash, cards, inv, loans = cur["cash"], cur["card_dues"], cur["investments"], cur["loans"]
        else:
            accts = balances(conn, end)
            cash = sum(a["balance"] or 0 for a in accts if a["type"] != "credit_card")
            cards = sum(max(0, a["balance"] or 0) for a in accts if a["type"] == "credit_card")
            prev = one(conn, "SELECT investments FROM networth_snapshots WHERE date=?", (end,))
            inv = prev["investments"] if prev and prev["investments"] is not None else None
            loans = cur["loans"]
        liab = cards + loans
        conn.execute("""INSERT INTO networth_snapshots(date, cash, investments, liabilities, net_worth, breakdown)
                        VALUES (?,?,?,?,?,?)
                        ON CONFLICT(date) DO UPDATE SET cash=excluded.cash,
                          investments=COALESCE(excluded.investments, networth_snapshots.investments),
                          liabilities=excluded.liabilities, net_worth=excluded.net_worth, breakdown=excluded.breakdown""",
                     (end, round(cash, 2), inv, round(liab, 2), round(cash + (inv or 0) - liab, 2),
                      json.dumps({"card_dues": round(cards, 2), "loans": loans})))
        m += 1
        if m > 12:
            y, m = y + 1, 1


def history(conn) -> list[dict]:
    return rows(conn, "SELECT * FROM networth_snapshots ORDER BY date")
