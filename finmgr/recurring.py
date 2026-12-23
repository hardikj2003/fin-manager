"""Detect subscriptions and other recurring payments from transaction history."""

import statistics
from datetime import date, timedelta

from .db import rows

CADENCES = [
    # name, min_days, max_days, nominal_days, min_occurrences
    ("weekly", 5, 9, 7, 4),
    ("monthly", 25, 36, 30, 3),
    ("quarterly", 80, 100, 91, 2),
    ("yearly", 350, 380, 365, 2),
]
SUBSCRIPTION_CATS = {"Subscriptions & Software", "Bills & Utilities", "Health Insurance", "Life Insurance",
                     "Loan EMI", "Rent & Housing", "Investments", "Education"}


def detect(conn, today: date | None = None) -> list[dict]:
    today = today or date.today()
    since = (today - timedelta(days=430)).isoformat()
    txns = rows(conn, """SELECT id, date, amount, counterparty, category, kind FROM transactions
                         WHERE amount < 0 AND excluded=0 AND kind IN ('expense','investment','p2p')
                           AND counterparty IS NOT NULL AND date >= ? ORDER BY date""", (since,))
    groups: dict[str, list] = {}
    for t in txns:
        groups.setdefault(t["counterparty"], []).append(t)

    found = []
    for cp, ts in groups.items():
        # collapse same-day duplicates (e.g. charge + GST line)
        by_day: dict[str, float] = {}
        for t in ts:
            by_day[t["date"]] = by_day.get(t["date"], 0) + -t["amount"]
        days = sorted(by_day)
        if len(days) < 2:
            continue
        gaps = [(date.fromisoformat(b) - date.fromisoformat(a)).days for a, b in zip(days, days[1:])]
        med = statistics.median(gaps)
        amounts = [by_day[d] for d in days]
        category = ts[-1]["category"]
        for name, lo, hi, nominal, min_occ in CADENCES:
            if not lo <= med <= hi:
                continue
            occ = len(days)
            # Software subscriptions are trusted after 2 charges; everything else needs more evidence
            needed = 2 if category in SUBSCRIPTION_CATS else min_occ
            if occ < needed:
                break
            recent = amounts[-6:]
            mean = statistics.mean(recent)
            spread = (statistics.pstdev(recent) / mean) if mean else 1
            if spread > 0.35 and category not in SUBSCRIPTION_CATS:
                break
            regular = sum(1 for g in gaps if lo <= g <= hi) / len(gaps)
            if regular < 0.6:
                break
            last = date.fromisoformat(days[-1])
            nxt = last + timedelta(days=round(med))
            lapsed = today > nxt + timedelta(days=max(7, nominal // 3))
            found.append({
                "key": cp, "name": cp.title(), "category": category, "cadence": name,
                "avg_amount": round(mean, 2), "last_amount": round(amounts[-1], 2),
                "prev_amount": round(amounts[-2], 2), "last_date": days[-1], "next_date": nxt.isoformat(),
                "occurrences": occ, "lapsed": lapsed,
            })
            break
    _store(conn, found)
    return found


def _store(conn, found):
    seen = set()
    for f in found:
        seen.add(f["key"])
        existing = conn.execute("SELECT status FROM recurring WHERE key=?", (f["key"],)).fetchone()
        status = existing["status"] if existing else "active"
        if status in ("active", "lapsed"):
            status = "lapsed" if f["lapsed"] else "active"
        conn.execute("""
            INSERT INTO recurring(key, name, category, cadence, avg_amount, last_amount, prev_amount,
                                  last_date, next_date, occurrences, status, updated_at)
            VALUES (:key, :name, :category, :cadence, :avg_amount, :last_amount, :prev_amount,
                    :last_date, :next_date, :occurrences, :status, datetime('now'))
            ON CONFLICT(key) DO UPDATE SET category=excluded.category, cadence=excluded.cadence,
              avg_amount=excluded.avg_amount, last_amount=excluded.last_amount, prev_amount=excluded.prev_amount,
              last_date=excluded.last_date, next_date=excluded.next_date, occurrences=excluded.occurrences,
              status=:status, updated_at=excluded.updated_at""", {**f, "status": status})


def monthly_equivalent(cadence: str, amount: float) -> float:
    return {"weekly": amount * 52 / 12, "monthly": amount, "quarterly": amount / 3, "yearly": amount / 12}.get(cadence, amount)
