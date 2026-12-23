"""Indian FY (Apr-Mar) views: 80C/80D/80CCD(1B) tracker, capital gains, FY summaries."""

import json
import re
from datetime import date

from .config import CAS_DIR
from .db import one, rows
from .investments import fifo

LIMITS = {"80C": 150000, "80D": 25000, "80CCD1B": 50000}


def fy_of(d: str | date) -> str:
    d = date.fromisoformat(str(d)[:10])
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def fy_range(fy: str) -> tuple[str, str]:
    start = int(fy[:4])
    return f"{start}-04-01", f"{start + 1}-03-31"


def available_fys(conn) -> list[str]:
    ds = [r["d"] for r in rows(conn, "SELECT MIN(date) d FROM transactions UNION SELECT MIN(date) FROM inv_transactions") if r["d"]]
    first = min(ds) if ds else date.today().isoformat()
    out, fy = [], fy_of(first)
    last = fy_of(date.today())
    while fy <= last:
        out.append(fy)
        y = int(fy[:4]) + 1
        fy = f"{y}-{str(y + 1)[-2:]}"
    return list(reversed(out))


def deductions(conn, fy: str) -> dict:
    lo, hi = fy_range(fy)
    items = {"80C": [], "80D": [], "80CCD1B": []}
    for r in rows(conn, """SELECT h.name, SUM(it.amount) amt FROM inv_transactions it JOIN holdings h ON h.id=it.holding_id
                           WHERE h.tax_tag='80C' AND it.type='buy' AND it.date BETWEEN ? AND ? GROUP BY h.name""", (lo, hi)):
        items["80C"].append({"source": "ELSS", "label": r["name"], "amount": round(r["amt"], 2)})
    for r in rows(conn, """SELECT h.name, h.asset_type, SUM(it.amount) amt FROM inv_transactions it
                           JOIN holdings h ON h.id=it.holding_id
                           WHERE h.asset_type IN ('ppf','nps') AND it.type='contribution' AND it.date BETWEEN ? AND ?
                           GROUP BY h.id""", (lo, hi)):
        sec = "80C" if r["asset_type"] == "ppf" else "80CCD1B"
        items[sec].append({"source": r["asset_type"].upper(), "label": r["name"], "amount": round(r["amt"], 2)})
    for r in rows(conn, """SELECT tax_tag, COALESCE(counterparty, description) label, -SUM(amount) amt FROM transactions
                           WHERE tax_tag IN ('80C','80D') AND excluded=0 AND date BETWEEN ? AND ?
                           GROUP BY tax_tag, label HAVING amt > 0""", (lo, hi)):
        items[r["tax_tag"]].append({"source": "Bank/Card", "label": r["label"], "amount": round(r["amt"], 2)})
    for r in rows(conn, "SELECT * FROM tax_entries WHERE fy=?", (fy,)):
        items.setdefault(r["section"], []).append({"source": "Manual", "label": r["note"] or r["section"],
                                                    "amount": r["amount"], "id": r["id"]})
    sections = []
    for sec, its in items.items():
        total = round(sum(i["amount"] for i in its), 2)
        limit = LIMITS.get(sec)
        sections.append({"section": sec, "items": its, "total": total, "limit": limit,
                         "remaining": max(0, limit - total) if limit else None})
    return {"fy": fy, "sections": sections,
            "note": "80C, 80D and 80CCD(1B) deductions apply only under the old tax regime."}


def _mf_gains(fy: str) -> tuple[list, str | None]:
    path = CAS_DIR / "latest_mf_cas.json"
    if not path.exists():
        return [], "Import a detailed CAMS/KFintech CAS (full history) to compute mutual fund gains."
    from casparser.analysis.gains import CapitalGainsReport
    from casparser.types import CASData
    try:
        data = CASData.model_validate(json.loads(path.read_text()))
        report = CapitalGainsReport(data)
    except Exception as e:
        return [], f"Mutual fund gains unavailable: {e}"
    out = []
    for fy_label, fund, isin, ftype, ltcg, ltcg_taxable, stcg in report.get_summary():
        m = re.search(r"(\d{4})-(\d{2})", fy_label)
        if not m or f"{m.group(1)}-{m.group(2)}" != fy:
            continue
        out.append({"asset": "Mutual fund", "name": fund, "type": ftype, "stcg": round(float(stcg), 2),
                    "ltcg": round(float(ltcg), 2), "ltcg_taxable": round(float(ltcg_taxable), 2)})
    return out, None


def _stock_gains(conn, fy: str) -> list:
    lo, hi = fy_range(fy)
    trades = rows(conn, "SELECT * FROM stock_trades ORDER BY date")
    by_sym: dict[str, list] = {}
    for t in trades:
        by_sym.setdefault(t["symbol"], []).append(t)
    out = []
    for sym, ts in by_sym.items():
        _, realized = fifo(ts)
        st = lt = 0.0
        for r in realized:
            if not lo <= r["sell_date"] <= hi:
                continue
            g = r["qty"] * (r["sell_price"] - r["buy_price"])
            held = (date.fromisoformat(r["sell_date"]) - date.fromisoformat(r["buy_date"])).days
            if held > 365:
                lt += g
            else:
                st += g
        if st or lt:
            out.append({"asset": "Stock", "name": sym, "type": "EQUITY", "stcg": round(st, 2),
                        "ltcg": round(lt, 2), "ltcg_taxable": round(lt, 2)})
    return out


def capital_gains(conn, fy: str) -> dict:
    mf, note = _mf_gains(fy)
    rows_ = mf + _stock_gains(conn, fy)
    eq_ltcg = sum(r["ltcg"] for r in rows_ if r["type"] == "EQUITY")
    return {
        "fy": fy, "rows": rows_, "note": note,
        "total_stcg": round(sum(r["stcg"] for r in rows_), 2),
        "total_ltcg": round(sum(r["ltcg"] for r in rows_), 2),
        "equity_ltcg_exemption": 125000,
        "equity_ltcg_over_exemption": round(max(0, eq_ltcg - 125000), 2),
    }


def fy_summaries(conn) -> list[dict]:
    out = []
    for fy in available_fys(conn):
        lo, hi = fy_range(fy)
        r = one(conn, """SELECT
              COALESCE(SUM(CASE WHEN kind='income' THEN amount END),0) income,
              COALESCE(-SUM(CASE WHEN kind IN ('expense','refund') OR (kind='p2p' AND iou=0) THEN amount END),0) spending,
              COALESCE(-SUM(CASE WHEN kind='investment' THEN amount END),0) invested
            FROM transactions WHERE excluded=0 AND date BETWEEN ? AND ?""", (lo, hi))
        r = {k: round(v, 2) for k, v in r.items()}
        r["fy"] = fy
        r["savings"] = round(r["income"] - r["spending"], 2)
        r["savings_rate"] = round(r["savings"] / r["income"], 3) if r["income"] else None
        out.append(r)
    return out
