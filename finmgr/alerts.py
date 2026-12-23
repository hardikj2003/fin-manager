"""Alerts: budget overruns, new or pricier subscriptions, large and unusual spending."""

import subprocess
from datetime import date, timedelta

from .db import get_setting, rows
from .recurring import monthly_equivalent

SPEND_WHERE = "excluded=0 AND (kind IN ('expense','refund') OR (kind='p2p' AND iou=0))"


def _add(conn, typ, severity, message, ref):
    conn.execute("INSERT OR IGNORE INTO alerts(type, severity, message, ref) VALUES (?,?,?,?)",
                 (typ, severity, message, ref))


def inr(v: float) -> str:
    return f"₹{v:,.0f}"


def generate(conn, today: date | None = None):
    today = today or date.today()
    month = today.strftime("%Y-%m")
    # Budgets for the latest month that has data (statements arrive after month end)
    latest = conn.execute("SELECT MAX(substr(date,1,7)) m FROM transactions").fetchone()["m"] or month
    spent = {r["category"]: r["s"] for r in rows(conn, f"""
        SELECT category, -SUM(amount) s FROM transactions
        WHERE {SPEND_WHERE} AND substr(date,1,7)=? GROUP BY category""", (latest,))}
    for b in rows(conn, "SELECT * FROM budgets"):
        s = spent.get(b["category"], 0)
        if b["monthly_limit"] and s >= b["monthly_limit"]:
            _add(conn, "budget", "critical",
                 f"{b['category']}: spent {inr(s)} of {inr(b['monthly_limit'])} budget in {latest}",
                 f"{latest}:{b['category']}:over")
        elif b["monthly_limit"] and s >= 0.8 * b["monthly_limit"]:
            _add(conn, "budget", "warning",
                 f"{b['category']}: {s / b['monthly_limit']:.0%} of {inr(b['monthly_limit'])} budget used in {latest}",
                 f"{latest}:{b['category']}:80")

    for r in rows(conn, "SELECT * FROM recurring WHERE status='active'"):
        if not r["user_confirmed"]:
            _add(conn, "subscription_new", "info",
                 f"Recurring payment detected: {r['name']} ~{inr(monthly_equivalent(r['cadence'], r['avg_amount']))}/month",
                 r["key"])
        if r["prev_amount"] and r["last_amount"] > r["prev_amount"] * 1.05 and r["last_amount"] - r["prev_amount"] >= 20:
            _add(conn, "price_hike", "warning",
                 f"{r['name']} went up from {inr(r['prev_amount'])} to {inr(r['last_amount'])}",
                 f"{r['key']}:{r['last_date']}")

    threshold = get_setting(conn, "large_txn_threshold") or 10000
    since = (today - timedelta(days=60)).isoformat()
    for t in rows(conn, f"""SELECT id, date, amount, COALESCE(counterparty, description) cp FROM transactions
                            WHERE {SPEND_WHERE} AND amount <= ? AND date >= ?""", (-threshold, since)):
        _add(conn, "large_txn", "info", f"Large payment: {inr(-t['amount'])} to {t['cp']} on {t['date']}", str(t["id"]))

    # Category spending well above its 3-month average
    hist = rows(conn, f"""SELECT category, substr(date,1,7) m, -SUM(amount) s FROM transactions
                          WHERE {SPEND_WHERE} AND date >= date(?, '-4 months') GROUP BY category, m""", (latest + "-01",))
    by_cat: dict[str, dict] = {}
    for h in hist:
        by_cat.setdefault(h["category"], {})[h["m"]] = h["s"]
    for cat, ms in by_cat.items():
        cur = ms.get(latest, 0)
        prev = [v for k, v in ms.items() if k < latest]
        if len(prev) >= 2:
            avg = sum(prev) / len(prev)
            if cur > 1.5 * avg and cur - avg > 2000:
                _add(conn, "unusual", "warning",
                     f"{cat} spending in {latest} is {inr(cur)}, {cur / avg:.1f}× your recent average of {inr(avg)}",
                     f"{latest}:{cat}")


def notify(title: str, message: str):
    """macOS notification; silently ignored elsewhere."""
    msg = message.replace('"', "'")
    try:
        subprocess.run(["osascript", "-e", f'display notification "{msg}" with title "{title}"'],
                       check=False, timeout=5, capture_output=True)
    except (OSError, subprocess.TimeoutExpired):
        pass
