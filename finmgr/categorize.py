"""Rule-based categorization with learned rules, plus Claude for unknown counterparties."""

import json
import logging
import re

from .db import get_setting, rows
from .narration import looks_like_person
from .seed import AGGREGATORS

log = logging.getLogger(__name__)


class Context:
    def __init__(self, conn):
        self.conn = conn
        self.rules = rows(conn, "SELECT * FROM rules ORDER BY priority DESC, length(pattern) DESC")
        for r in self.rules:
            if r["match_type"] == "regex":
                r["_re"] = re.compile(r["pattern"], re.I)
            elif r["match_type"] == "contains":
                r["_re"] = re.compile(r"(?<![A-Z0-9])" + re.escape(r["pattern"].upper()) + r"(?![A-Z0-9])")
        self.cat_kind = {r["name"]: r["kind"] for r in rows(conn, "SELECT name, kind FROM categories")}
        self.self_names = [set(n.upper().split()) for n in get_setting(conn, "self_names") or []]
        self.employers = [e.upper() for e in get_setting(conn, "employers") or []]
        self.people = {}
        for p in rows(conn, "SELECT * FROM people"):
            for alias in json.loads(p["aliases"]) + [p["name"]]:
                self.people[alias.upper()] = p


def _is_self(ctx, cp: str | None) -> bool:
    if not cp:
        return False
    toks = set(cp.upper().split())
    return any(n and n <= toks for n in ctx.self_names)


def _is_aggregator(cp: str | None) -> bool:
    return bool(cp) and any(a in cp.upper() for a in AGGREGATORS)


def _match_rule(ctx, cp: str, desc: str):
    for r in ctx.rules:
        fields = []
        if r["field"] in ("counterparty", "any"):
            fields.append(cp)
        if r["field"] in ("description", "any"):
            fields.append(desc)
        for text in fields:
            if not text:
                continue
            if r["match_type"] == "exact":
                if text.upper() == r["pattern"].upper():
                    return r
            elif r["_re"].search(text.upper()):
                return r
    return None


def ensure_person(conn, name: str) -> dict:
    p = conn.execute("SELECT * FROM people WHERE name=?", (name,)).fetchone()
    if p:
        return dict(p)
    conn.execute("INSERT INTO people(name, aliases, track_balance) VALUES (?, ?, 0)", (name, json.dumps([name])))
    return dict(conn.execute("SELECT * FROM people WHERE name=?", (name,)).fetchone())


def classify(ctx: Context, t: dict) -> dict:
    """t needs: amount, description, counterparty, channel, account_type."""
    cp = t.get("counterparty") or ""
    desc = (t.get("description") or "").replace("\n", " ")
    amt = t["amount"]
    res = {"category": "Uncategorized", "kind": "expense" if amt < 0 else "income",
           "cat_source": "none", "person_id": None, "iou": 0}

    # 1. User / LLM rules that target this exact counterparty win over everything
    rule = _match_rule(ctx, cp, desc)
    if rule and rule["priority"] >= 20:
        return _from_rule(ctx, rule, amt, res)

    # 2. Money moving between your own accounts
    if _is_self(ctx, cp):
        res.update(category="Self Transfer", kind="transfer", cat_source="heuristic")
        return res

    # 3. Salary from your employer
    if amt > 0 and any(e in cp.upper() or e in desc.upper() for e in ctx.employers):
        res.update(category="Salary", kind="income", cat_source="heuristic")
        return res

    # 4. People you've confirmed in Review (auto-detected names wait until after merchant rules)
    person = ctx.people.get(cp.upper()) if cp else None
    if person and person["relation"]:
        res.update(category="People & P2P", kind="p2p", cat_source="heuristic",
                   person_id=person["id"], iou=1 if person["track_balance"] else 0)
        return res

    # 5. Seed merchant rules (payment gateways never categorize on their own)
    if rule:
        return _from_rule(ctx, rule, amt, res)

    if t.get("channel") == "ATM":
        # moves money to the Cash account; spending is what you log from there
        res.update(category="Cash Withdrawal", kind="transfer", cat_source="heuristic")
        return res

    if _is_aggregator(cp):
        if amt > 0:
            res.update(category="Refunds & Cashback", kind="refund", cat_source="heuristic")
        return res

    # 6. Looks like an individual paid over UPI/IMPS/NEFT
    if person or (looks_like_person(cp) and t.get("channel") in ("UPI", "IMPS", "NEFT", "RTGS", "OTHER")):
        p = ensure_person(ctx.conn, cp)
        ctx.people[cp.upper()] = p
        res.update(category="People & P2P", kind="p2p", cat_source="heuristic", person_id=p["id"])
        return res

    if amt > 0:
        res.update(category="Other Income", kind="income")
    return res


def _from_rule(ctx, rule, amt, res):
    cat = rule["category"] or "Uncategorized"
    kind = rule["kind"] or ctx.cat_kind.get(cat, "expense")
    if kind == "expense" and amt > 0:
        kind = "refund"
    # 'user' means you chose this one row by hand and locks it. Rows that follow a rule you taught get
    # 'user_rule', so changing or deleting the rule updates them too.
    src = {"user": "user_rule", "llm": "llm"}.get(rule["source"], "rule")
    res.update(category=cat, kind=kind, cat_source=src)
    if rule["person_id"]:
        p = ctx.conn.execute("SELECT * FROM people WHERE id=?", (rule["person_id"],)).fetchone()
        res.update(person_id=rule["person_id"], kind="p2p", category="People & P2P",
                   iou=1 if p and p["track_balance"] else 0)
    if kind == "p2p" and not res["person_id"]:
        cp_name = rule["pattern"] if rule["match_type"] == "exact" else None
        if cp_name:
            p = ensure_person(ctx.conn, cp_name)
            res.update(person_id=p["id"], iou=1 if p["track_balance"] else 0)
    return res


def reclassify(conn, where: str = "1=1", params=()):
    """Re-run classification for non-user-edited transactions matching `where`."""
    ctx = Context(conn)
    tax_tags = {r["name"]: r["tax_tag"] for r in rows(conn, "SELECT name, tax_tag FROM categories")}
    txns = rows(conn, f"""SELECT t.*, a.type AS account_type FROM transactions t
                          JOIN accounts a ON a.id=t.account_id
                          WHERE t.cat_source != 'user' AND t.transfer_id IS NULL AND ({where})""", params)
    for t in txns:
        r = classify(ctx, t)
        # The tax tag follows the category, otherwise 80C/80D totals miss payees fixed in Review.
        tag = tax_tags.get(r["category"])
        if r["category"] == t["category"]:
            tag = t["tax_tag"] or tag
        conn.execute("UPDATE transactions SET category=?, kind=?, cat_source=?, person_id=?, iou=?, tax_tag=? WHERE id=?",
                     (r["category"], r["kind"], r["cat_source"], r["person_id"], r["iou"], tag, t["id"]))
    return len(txns)


def set_counterparty_rule(conn, counterparty: str, category: str, kind: str | None = None,
                          person_id: int | None = None):
    conn.execute(
        """INSERT INTO rules(pattern, match_type, field, category, kind, person_id, priority, source)
           VALUES (?, 'exact', 'counterparty', ?, ?, ?, 100, 'user')
           ON CONFLICT(pattern, match_type, field) DO UPDATE SET
             category=excluded.category, kind=excluded.kind, person_id=excluded.person_id,
             priority=100, source='user'""",
        (counterparty, category, kind, person_id),
    )
    return reclassify(conn, "t.counterparty = ?", (counterparty,))


def llm_categorize_unknown(conn, limit: int = 300) -> dict:
    """Ask Claude about counterparties that no rule could place, and remember the answers."""
    from . import llm

    if not get_setting(conn, "llm_enabled"):
        return {"asked": 0, "skipped": "disabled"}
    unknown = rows(conn, """
        SELECT counterparty, COUNT(*) AS n, ROUND(SUM(amount), 2) AS total,
               GROUP_CONCAT(REPLACE(description, char(10), ' '), ' || ') AS samples
        FROM transactions
        WHERE cat_source = 'none' AND counterparty IS NOT NULL AND counterparty != ''
          AND counterparty NOT IN (SELECT pattern FROM rules WHERE source IN ('llm', 'user'))
        GROUP BY counterparty ORDER BY ABS(SUM(amount)) DESC LIMIT ?""", (limit,))
    unknown = [u for u in unknown if not _is_aggregator(u["counterparty"])]
    if not unknown:
        return {"asked": 0}
    cats = [r["name"] for r in rows(conn, "SELECT name FROM categories ORDER BY name")]
    items = [{"counterparty": u["counterparty"], "count": u["n"], "net_amount_inr": u["total"],
              "samples": (u["samples"] or "")[:300]} for u in unknown]
    results = llm.categorize(items, cats)
    learned = 0
    for r in results:
        if r["confidence"] < 0.6 or r["category"] == "Uncategorized":
            continue
        kind = "p2p" if r["is_person"] else None
        cat = "People & P2P" if r["is_person"] else r["category"]
        conn.execute(
            """INSERT OR IGNORE INTO rules(pattern, match_type, field, category, kind, priority, source)
               VALUES (?, 'exact', 'counterparty', ?, ?, 20, 'llm')""",
            (r["counterparty"], cat, kind),
        )
        learned += 1
    reclassify(conn, "t.cat_source = 'none'")
    return {"asked": len(items), "learned": learned}
