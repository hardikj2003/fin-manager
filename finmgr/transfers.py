"""Pair up money moving between your own accounts so it never counts as spending:
self transfers, credit card bill payments, and merchant refunds."""

from .db import rows


def _link(conn, a, b, kind_a, kind_b, category_a, category_b):
    conn.execute("UPDATE transactions SET transfer_id=?, kind=?, category=?, cat_source='heuristic' WHERE id=?",
                 (b["id"], kind_a, category_a, a["id"]))
    conn.execute("UPDATE transactions SET transfer_id=?, kind=?, category=?, cat_source='heuristic' WHERE id=?",
                 (a["id"], kind_b, category_b, b["id"]))


def match_transfers(conn) -> int:
    """Match an outflow in one own account to an equal inflow in another within a few days."""
    txns = rows(conn, """
        SELECT t.id, t.account_id, t.date, t.amount, t.kind, t.cat_source, a.type AS account_type
        FROM transactions t JOIN accounts a ON a.id = t.account_id
        WHERE t.transfer_id IS NULL AND t.excluded = 0 AND t.cat_source NOT IN ('user','user_rule')
          AND COALESCE(t.category, '') != 'Cash Withdrawal'  -- its other side is the Cash account
        ORDER BY t.date""")
    outs = [t for t in txns if t["amount"] < 0]
    ins = [t for t in txns if t["amount"] > 0]
    used, linked = set(), 0
    for o in outs:
        best = None
        for i in ins:
            if i["id"] in used or i["account_id"] == o["account_id"]:
                continue
            if abs(i["amount"] + o["amount"]) > 0.5:
                continue
            gap = abs(_days(i["date"], o["date"]))
            to_card = i["account_type"] == "credit_card" and o["account_type"] != "credit_card"
            # A card payment can post a few days after the bank debit; plain transfers are near-instant.
            window = 6 if to_card else 3
            if gap > window:
                continue
            # Only pair when at least one side already looks like a transfer, or it's a card payment
            likely = to_card or o["kind"] in ("transfer", "cc_payment") or i["kind"] in ("transfer", "cc_payment")
            if not likely:
                continue
            if best is None or gap < best[1]:
                best = (i, gap)
        if best:
            i = best[0]
            used.add(i["id"])
            if i["account_type"] == "credit_card":
                _link(conn, o, i, "cc_payment", "cc_payment", "Credit Card Payment", "Credit Card Payment")
            else:
                _link(conn, o, i, "transfer", "transfer", "Self Transfer", "Self Transfer")
            linked += 1
    return linked


def link_refunds(conn) -> int:
    """A refund from a payment gateway takes the category of the matching earlier purchase."""
    refunds = rows(conn, """SELECT id, account_id, date, amount FROM transactions
                            WHERE kind='refund' AND category='Refunds & Cashback' AND cat_source NOT IN ('user','user_rule')""")
    n = 0
    for r in refunds:
        m = conn.execute("""
            SELECT category FROM transactions
            WHERE account_id=? AND amount=? AND kind='expense' AND category NOT IN ('Uncategorized')
              AND date BETWEEN date(?, '-30 day') AND ?
            ORDER BY date DESC LIMIT 1""", (r["account_id"], -r["amount"], r["date"], r["date"])).fetchone()
        if m:
            conn.execute("UPDATE transactions SET category=? WHERE id=?", (m["category"], r["id"]))
            n += 1
    return n


def _days(a: str, b: str) -> int:
    from datetime import date
    return (date.fromisoformat(a) - date.fromisoformat(b)).days
