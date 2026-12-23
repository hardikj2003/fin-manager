"""Aggregates for the dashboard."""

import json
from datetime import date

from . import networth, recurring
from .db import one, rows

# Your real cost of a transaction: amount minus the parts others owe you back.
NET = "(t.amount + COALESCE((SELECT SUM(share) FROM splits s WHERE s.txn_id=t.id), 0))"
SPEND = "t.excluded=0 AND (t.kind IN ('expense','refund') OR (t.kind='p2p' AND t.iou=0))"


def months_available(conn) -> list[str]:
    return [r["m"] for r in rows(conn, "SELECT DISTINCT substr(date,1,7) m FROM transactions ORDER BY m DESC")]


def _shift(month: str, n: int) -> str:
    y, m = int(month[:4]), int(month[5:7]) + n
    while m <= 0:
        y, m = y - 1, m + 12
    while m > 12:
        y, m = y + 1, m - 12
    return f"{y:04d}-{m:02d}"


def month_totals(conn, month: str) -> dict:
    r = one(conn, f"""SELECT
        COALESCE(SUM(CASE WHEN t.kind='income' AND t.excluded=0 THEN t.amount END), 0) income,
        COALESCE(-SUM(CASE WHEN {SPEND} THEN {NET} END), 0) spending,
        COALESCE(-SUM(CASE WHEN t.kind='investment' AND t.excluded=0 THEN t.amount END), 0) invested,
        COUNT(*) n
      FROM transactions t WHERE substr(t.date,1,7)=?""", (month,))
    r = {k: round(v, 2) for k, v in r.items()}
    r["month"] = month
    r["savings"] = round(r["income"] - r["spending"], 2)
    r["savings_rate"] = round(r["savings"] / r["income"], 3) if r["income"] else None
    return r


def cashflow(conn, months: int = 12, end: str | None = None) -> list[dict]:
    end = end or (months_available(conn) or [date.today().strftime("%Y-%m")])[0]
    return [month_totals(conn, _shift(end, -i)) for i in reversed(range(months))]


def by_category(conn, month: str) -> list[dict]:
    return rows(conn, f"""SELECT t.category, c.grp, ROUND(-SUM({NET}), 2) spent, COUNT(*) n
                          FROM transactions t LEFT JOIN categories c ON c.name=t.category
                          WHERE {SPEND} AND substr(t.date,1,7)=? GROUP BY t.category
                          HAVING spent > 0 ORDER BY spent DESC""", (month,))


def top_merchants(conn, month: str, limit=10) -> list[dict]:
    return rows(conn, f"""SELECT COALESCE(t.counterparty, 'Unknown') counterparty, t.category,
                                 ROUND(-SUM({NET}), 2) spent, COUNT(*) n
                          FROM transactions t WHERE {SPEND} AND substr(t.date,1,7)=?
                          GROUP BY t.counterparty HAVING spent > 0 ORDER BY spent DESC LIMIT ?""", (month, limit))


def category_trend(conn, end: str, months: int = 6) -> dict:
    start = _shift(end, -(months - 1))
    data = rows(conn, f"""SELECT t.category, substr(t.date,1,7) m, ROUND(-SUM({NET}), 2) spent
                          FROM transactions t WHERE {SPEND} AND substr(t.date,1,7) BETWEEN ? AND ?
                          GROUP BY t.category, m""", (start, end))
    ms = [_shift(end, -i) for i in reversed(range(months))]
    cats: dict[str, dict] = {}
    for d in data:
        cats.setdefault(d["category"], {})[d["m"]] = d["spent"]
    out = [{"category": c, "values": [v.get(m, 0) for m in ms], "total": round(sum(v.values()), 2)}
           for c, v in cats.items()]
    return {"months": ms, "series": sorted(out, key=lambda x: -x["total"])}


def budgets_status(conn, month: str) -> list[dict]:
    spent = {r["category"]: r["spent"] for r in by_category(conn, month)}
    out = []
    for b in rows(conn, "SELECT * FROM budgets ORDER BY category"):
        s = spent.get(b["category"], 0)
        out.append({**b, "spent": s, "pct": round(s / b["monthly_limit"], 3) if b["monthly_limit"] else None})
    return out


def subscriptions(conn) -> dict:
    items = rows(conn, "SELECT * FROM recurring ORDER BY status, avg_amount DESC")
    for i in items:
        i["monthly"] = round(recurring.monthly_equivalent(i["cadence"], i["avg_amount"]), 2)
    active = [i for i in items if i["status"] == "active"]
    return {"items": items, "monthly_total": round(sum(i["monthly"] for i in active), 2),
            "yearly_total": round(sum(i["monthly"] for i in active) * 12, 2),
            "upcoming": sorted([i for i in active if i["next_date"]], key=lambda i: i["next_date"])[:8]}


def people(conn) -> list[dict]:
    out = rows(conn, """
        SELECT p.*, COUNT(t.id) n,
               ROUND(COALESCE(-SUM(CASE WHEN t.amount<0 THEN t.amount END),0),2) sent,
               ROUND(COALESCE(SUM(CASE WHEN t.amount>0 THEN t.amount END),0),2) received,
               ROUND(COALESCE(-SUM(CASE WHEN t.iou=1 THEN t.amount END),0),2) iou_balance,
               MAX(t.date) last_date
        FROM people p LEFT JOIN transactions t ON t.person_id=p.id AND t.excluded=0
        GROUP BY p.id ORDER BY (sent + received) DESC""")
    splits = {r["person_id"]: r["s"] for r in rows(conn, "SELECT person_id, SUM(share) s FROM splits GROUP BY person_id")}
    for p in out:
        p["aliases"] = json.loads(p["aliases"])
        p["split_owed"] = round(splits.get(p["id"], 0), 2)
        p["balance"] = round(p["iou_balance"] + p["split_owed"], 2)  # positive = they owe you
    return out


def review_queue(conn) -> dict:
    unknown = rows(conn, """SELECT COALESCE(counterparty, '') counterparty, COUNT(*) n, ROUND(SUM(amount),2) total,
                                   MAX(date) last_date, GROUP_CONCAT(id) ids,
                                   MIN(REPLACE(description, char(10), ' ')) sample
                            FROM transactions WHERE excluded=0 AND (category='Uncategorized' OR cat_source='none')
                              AND kind NOT IN ('transfer','cc_payment')
                            GROUP BY counterparty ORDER BY ABS(SUM(amount)) DESC""")
    auto_people = rows(conn, """SELECT p.id, p.name, COUNT(t.id) n, ROUND(SUM(t.amount),2) total, MAX(t.date) last_date
                                FROM people p JOIN transactions t ON t.person_id=p.id
                                WHERE p.relation IS NULL GROUP BY p.id ORDER BY ABS(SUM(t.amount)) DESC""")
    return {"unknown": unknown, "people": auto_people}


def overview(conn, month: str | None = None) -> dict:
    avail = months_available(conn)
    month = month or (avail[0] if avail else date.today().strftime("%Y-%m"))
    cur = month_totals(conn, month)
    prev = month_totals(conn, _shift(month, -1))
    nw = networth.current(conn)
    unc = one(conn, f"""SELECT COUNT(*) n, ROUND(-COALESCE(SUM(amount),0),2) amount FROM transactions t
                        WHERE category='Uncategorized' AND {SPEND} AND substr(date,1,7)=?""", (month,))
    fees = one(conn, f"""SELECT ROUND(-COALESCE(SUM(amount),0),2) s FROM transactions t
                         WHERE category='Fees & Charges' AND {SPEND} AND substr(date,1,7)=?""", (month,))["s"]
    return {
        "month": month,
        "months": avail,
        "totals": cur,
        "previous": prev,
        "categories": by_category(conn, month),
        "merchants": top_merchants(conn, month),
        "cashflow": cashflow(conn, 12, month),
        "budgets": budgets_status(conn, month),
        "subscriptions": subscriptions(conn),
        "networth": {k: v for k, v in nw.items() if k != "accounts"},
        "accounts": nw["accounts"],
        "uncategorized": unc,
        "fees": fees,
        "alerts": rows(conn, "SELECT * FROM alerts WHERE dismissed=0 ORDER BY created_at DESC, id DESC LIMIT 12"),
    }
