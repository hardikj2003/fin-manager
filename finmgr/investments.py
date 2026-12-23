"""Holdings, live prices, FIFO lots for stock trades, and XIRR."""

import json
import logging
from datetime import date, datetime

import httpx

from .db import rows

log = logging.getLogger(__name__)

AMFI_NAV_URL = "https://www.amfiindia.com/spages/NAVAll.txt"
YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=1d&interval=1d"


# ---------------------------------------------------------------------------
# XIRR

def xirr(cashflows: list[tuple[date, float]]) -> float | None:
    """cashflows: (date, amount) with investments negative and value/redemptions positive."""
    flows = [(d, a) for d, a in cashflows if a]
    if len(flows) < 2 or not any(a > 0 for _, a in flows) or not any(a < 0 for _, a in flows):
        return None
    t0 = min(d for d, _ in flows)
    yrs = [((d - t0).days / 365.0, a) for d, a in flows]

    def npv(r):
        return sum(a / (1 + r) ** t for t, a in yrs)

    lo, hi = -0.99, 10.0
    f_lo, f_hi = npv(lo), npv(hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        f_mid = npv(mid)
        if abs(f_mid) < 1e-6:
            break
        if f_lo * f_mid < 0:
            hi, f_hi = mid, f_mid
        else:
            lo, f_lo = mid, f_mid
    return round(mid, 4)


def _d(s) -> date:
    return date.fromisoformat(str(s)[:10])


# ---------------------------------------------------------------------------
# Broker trades -> FIFO lots

def fifo(trades: list[dict]):
    """Returns (open_lots, realized) where realized is a list of matched sell lots."""
    lots, realized = [], []
    for t in sorted(trades, key=lambda x: (x["date"], 0 if x["side"] == "buy" else 1)):
        if t["side"] == "buy":
            lots.append({"date": t["date"], "qty": t["qty"], "price": t["price"]})
            continue
        qty = t["qty"]
        while qty > 1e-9 and lots:
            lot = lots[0]
            take = min(qty, lot["qty"])
            realized.append({"buy_date": lot["date"], "sell_date": t["date"], "qty": take,
                             "buy_price": lot["price"], "sell_price": t["price"]})
            lot["qty"] -= take
            qty -= take
            if lot["qty"] <= 1e-9:
                lots.pop(0)
    return lots, realized


def rebuild_broker_holdings(conn):
    trades = rows(conn, "SELECT * FROM stock_trades ORDER BY date")
    by_sym: dict[str, list] = {}
    for t in trades:
        by_sym.setdefault(t["symbol"], []).append(t)
    for sym, ts in by_sym.items():
        lots, _ = fifo(ts)
        units = sum(l["qty"] for l in lots)
        cost = sum(l["qty"] * l["price"] for l in lots)
        isin = next((t["isin"] for t in ts if t["isin"]), None)
        existing = conn.execute("SELECT id, price FROM holdings WHERE source='broker' AND name=?", (sym,)).fetchone()
        price = existing["price"] if existing and existing["price"] else (ts[-1]["price"])
        conn.execute("""INSERT INTO holdings(source, asset_type, name, isin, symbol, folio, units, invested, price, value,
                                             price_date)
                        VALUES ('broker','stock',?,?,?,'',?,?,?,?,?)
                        ON CONFLICT(source, asset_type, name, folio) DO UPDATE SET units=excluded.units,
                          invested=excluded.invested, isin=COALESCE(excluded.isin, holdings.isin),
                          value=excluded.units * holdings.price, updated_at=datetime('now')""",
                     (sym, isin, sym, units, round(cost, 2), price, round(units * price, 2), date.today().isoformat()))


# ---------------------------------------------------------------------------
# Manual fixed-income assets

def accrued_value(h: dict, today: date | None = None) -> float | None:
    """FD / RD-like assets: principal compounded quarterly at interest_rate until today (or maturity)."""
    if h["asset_type"] != "fd" or not h.get("invested") or not h.get("interest_rate") or not h.get("start_date"):
        return h.get("value")
    today = today or date.today()
    end = min(today, _d(h["maturity_date"])) if h.get("maturity_date") else today
    years = max(0, (end - _d(h["start_date"])).days) / 365.0
    return round(h["invested"] * (1 + h["interest_rate"] / 400) ** (4 * years), 2)


# ---------------------------------------------------------------------------
# Prices

def _amfi_navs() -> dict:
    """ISIN -> (nav, date) and scheme code -> (nav, date) from AMFI's daily NAV file."""
    r = httpx.get(AMFI_NAV_URL, timeout=30, follow_redirects=True)
    r.raise_for_status()
    out = {}
    for line in r.text.splitlines():
        parts = line.split(";")
        if len(parts) < 6 or not parts[0].strip().isdigit():
            continue
        code, isin1, isin2, _, nav, dt = [p.strip() for p in parts[:6]]
        try:
            v = float(nav)
            d = datetime.strptime(dt, "%d-%b-%Y").date().isoformat()
        except ValueError:
            continue
        for k in (code, isin1, isin2):
            if k and k != "-":
                out[k] = (v, d)
    return out


def _yahoo_price(symbol: str) -> tuple[float, str] | None:
    for suffix in (".NS", ".BO"):
        try:
            r = httpx.get(YAHOO_URL.format(symbol=symbol + suffix), timeout=15,
                          headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code != 200:
                continue
            meta = r.json()["chart"]["result"][0]["meta"]
            p = meta.get("regularMarketPrice")
            if p:
                return float(p), datetime.fromtimestamp(meta.get("regularMarketTime", 0)).date().isoformat()
        except Exception:
            continue
    return None


def refresh_prices(conn) -> dict:
    hs = rows(conn, "SELECT * FROM holdings WHERE units > 0")
    updated, failed = 0, []
    mf = [h for h in hs if h["asset_type"] == "mf"]
    if mf:
        try:
            navs = _amfi_navs()
            for h in mf:
                hit = navs.get(h["isin"] or "") or navs.get(h["amfi"] or "")
                if hit:
                    conn.execute("UPDATE holdings SET price=?, value=units*?, price_date=?, updated_at=datetime('now') WHERE id=?",
                                 (hit[0], hit[0], hit[1], h["id"]))
                    updated += 1
                else:
                    failed.append(h["name"])
        except Exception as e:
            log.warning("AMFI NAV fetch failed: %s", e)
            failed += [h["name"] for h in mf]
    for h in hs:
        if h["asset_type"] in ("stock", "etf") and h["symbol"]:
            p = _yahoo_price(h["symbol"])
            if p:
                conn.execute("UPDATE holdings SET price=?, value=units*?, price_date=?, updated_at=datetime('now') WHERE id=?",
                             (p[0], p[0], p[1], h["id"]))
                updated += 1
            else:
                failed.append(h["name"])
        elif h["asset_type"] == "fd":
            v = accrued_value(h)
            conn.execute("UPDATE holdings SET value=?, price_date=? WHERE id=?", (v, date.today().isoformat(), h["id"]))
    return {"updated": updated, "failed": failed}


# ---------------------------------------------------------------------------
# Summary

def _dedupe(hs: list[dict]) -> list[dict]:
    """A fund held in demat and also reported by CAMS/KFin should only count once."""
    rta_isins = {h["isin"] for h in hs if h["source"] == "cas_mf" and h["isin"] and (h["units"] or 0) > 0}
    # A broker holdings export carries avg cost and fresher units, so it wins over the CAS for the
    # same stock; the CAS still wins over tradebook-derived positions.
    snap_syms = {h["symbol"] for h in hs if h["source"] == "broker_snapshot" and h["symbol"]}
    snap_isins = {h["isin"] for h in hs if h["source"] == "broker_snapshot" and h["isin"]}
    demat_isins = {h["isin"] for h in hs if h["source"] == "cas_demat" and h["asset_type"] == "stock" and h["isin"]}
    out = []
    for h in hs:
        if h["source"] == "cas_demat" and h["asset_type"] == "mf" and h["isin"] in rta_isins:
            continue
        if h["source"] in ("cas_demat", "broker") and h["asset_type"] == "stock" and (
                h["symbol"] in snap_syms or (h["isin"] and h["isin"] in snap_isins)):
            continue
        if h["source"] == "broker" and h["isin"] and h["isin"] in demat_isins:
            continue  # demat statement is the source of truth for units
        out.append(h)
    return out


def summary(conn) -> dict:
    hs = rows(conn, "SELECT * FROM holdings WHERE COALESCE(units, 1) > 0 OR asset_type IN ('fd','ppf','epf','nps','gold','other')")
    hs = [h for h in _dedupe(hs) if (h["value"] or 0) > 0 or (h["units"] or 0) > 0]
    # Cost basis for demat stocks from broker FIFO lots, matched by ISIN or symbol
    broker = {(h["isin"] or h["symbol"]): h for h in rows(conn, "SELECT * FROM holdings WHERE source='broker'")}
    today = date.today()
    all_flows, flow_value = [], 0.0
    for h in hs:
        if h["asset_type"] == "fd":
            h["value"] = accrued_value(h)
        if h["source"] == "cas_demat" and h["invested"] is None:
            b = broker.get(h["isin"]) or broker.get(h["symbol"])
            if b and b["units"]:
                h["invested"] = round(b["invested"] / b["units"] * (h["units"] or 0), 2)
        txs = rows(conn, "SELECT date, type, amount FROM inv_transactions WHERE holding_id=?", (h["id"],))
        flows = [(_d(t["date"]), -t["amount"] if t["type"] in ("buy", "contribution") else t["amount"])
                 for t in txs if t["type"] in ("buy", "sell", "dividend", "contribution")]
        if h["source"] in ("broker", "broker_snapshot") or (h["source"] == "cas_demat" and h["asset_type"] == "stock"):
            sym = h["symbol"] or h["name"]
            for t in rows(conn, "SELECT * FROM stock_trades WHERE symbol=? OR (isin IS NOT NULL AND isin=?)", (sym, h["isin"])):
                flows.append((_d(t["date"]), (-1 if t["side"] == "buy" else 1) * t["qty"] * t["price"]))
        if not flows and h["invested"] and h.get("start_date"):
            flows = [(_d(h["start_date"]), -h["invested"])]
        if flows and h["value"]:
            h["xirr"] = xirr(flows + [(today, h["value"])])
            all_flows += flows
            flow_value += h["value"]
        else:
            h["xirr"] = None
        h["gain"] = round((h["value"] or 0) - (h["invested"] or 0), 2) if h["invested"] else None
        h["meta"] = json.loads(h["meta"] or "{}")
    total_value = round(sum(h["value"] or 0 for h in hs), 2)
    with_cost = [h for h in hs if h["invested"]]
    total_invested = round(sum(h["invested"] for h in with_cost), 2)
    # Gain only over holdings whose cost is known; otherwise e.g. a demat MF with no cost
    # would count its whole value as profit.
    cost_value = round(sum(h["value"] or 0 for h in with_cost), 2)
    by_type: dict[str, float] = {}
    for h in hs:
        by_type[h["asset_type"]] = by_type.get(h["asset_type"], 0) + (h["value"] or 0)
    return {
        "holdings": sorted(hs, key=lambda h: -(h["value"] or 0)),
        "total_value": total_value,
        "total_invested": total_invested,
        "total_gain": round(cost_value - total_invested, 2) if total_invested else None,
        "value_without_cost": round(total_value - cost_value, 2),
        "xirr": xirr(all_flows + [(today, flow_value)]) if all_flows else None,
        "xirr_basis": round(flow_value, 2),  # value of holdings with dated cash flows behind the XIRR
        "allocation": [{"asset_type": k, "value": round(v, 2)} for k, v in sorted(by_type.items(), key=lambda x: -x[1])],
    }
