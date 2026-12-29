"""Investment statements: CAMS/KFintech mutual fund CAS, NSDL/CDSL depository CAS
(via casparser) and broker tradebooks (Zerodha / Groww style CSV/XLSX)."""

import hashlib
import io
import json
import re

from .base import NeedsPassword, parse_amount, parse_date

CAS_MARKERS = ["CONSOLIDATED ACCOUNT STATEMENT", "CAMS", "KFINTECH", "KARVY", "NSDL", "CDSL",
               "CONSOLIDATED ACCOUNT SUMMARY", "NATIONAL SECURITIES DEPOSITORY", "CENTRAL DEPOSITORY SERVICES",
               "NSDL ID", "DEMAT ACCOUNT"]


def _unlock(data: bytes, password: str | None):
    from .pdf import unlock
    return unlock(data, "cas", password)


def is_cas(data: bytes, password: str | None) -> bool:
    import pdfplumber
    try:
        plain, _ = _unlock(data, password)
    except NeedsPassword:
        return False
    # NSDL's bilingual cover page extracts as interleaved garble, so look past page 1.
    with pdfplumber.open(io.BytesIO(plain)) as pdf:
        head = " ".join((p.extract_text() or "") for p in pdf.pages[:3]).upper()
    hits = sum(1 for m in CAS_MARKERS if m in head)
    return "CONSOLIDATED ACCOUNT" in head or hits >= 2


def _h(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()


TXN_TYPE = {
    "PURCHASE": "buy", "PURCHASE_SIP": "buy", "SWITCH_IN": "buy", "SWITCH_IN_MERGER": "buy",
    "DIVIDEND_REINVEST": "buy", "REDEMPTION": "sell", "SWITCH_OUT": "sell", "SWITCH_OUT_MERGER": "sell",
    "DIVIDEND_PAYOUT": "dividend", "STT_TAX": "tax", "STAMP_DUTY_TAX": "tax", "TDS_TAX": "tax",
}


def _is_elss(name: str) -> bool:
    n = name.upper()
    return "ELSS" in n or "TAX SAVER" in n or "TAX SAVING" in n or "LONG TERM EQUITY" in n


def _upsert_holding(conn, **h) -> int:
    h.setdefault("folio", "")
    h.setdefault("meta", "{}")
    cols = ["source", "asset_type", "name", "isin", "amfi", "symbol", "folio", "units", "invested", "price",
            "value", "price_date", "tax_tag", "meta"]
    vals = {c: h.get(c) for c in cols}
    conn.execute(f"""INSERT INTO holdings({','.join(cols)}) VALUES ({','.join('?' * len(cols))})
                     ON CONFLICT(source, asset_type, name, folio) DO UPDATE SET
                       isin=excluded.isin, amfi=excluded.amfi, symbol=excluded.symbol, units=excluded.units,
                       invested=COALESCE(excluded.invested, holdings.invested), price=excluded.price,
                       value=excluded.value, price_date=excluded.price_date, tax_tag=excluded.tax_tag,
                       meta=excluded.meta, updated_at=datetime('now')""", [vals[c] for c in cols])
    return conn.execute("SELECT id FROM holdings WHERE source=? AND asset_type=? AND name=? AND folio=?",
                        (vals["source"], vals["asset_type"], vals["name"], vals["folio"])).fetchone()["id"]


def import_cas(conn, data: bytes, password: str | None) -> dict:
    import casparser

    plain, pw = _unlock(data, password)
    try:
        parsed = casparser.read_cas_pdf(io.BytesIO(plain), pw or "", output="json")
        d = json.loads(parsed)
    except Exception:
        d = {"file_type": None}
    ftype = d.get("file_type")
    if ftype in ("NSDL", "CDSL") or ftype is None:
        holdings = sum(len(a.get("equities", [])) + len(a.get("mutual_funds", [])) for a in d.get("accounts", []))
        if not holdings:
            # casparser doesn't know this depository layout: use our text parser
            from . import nsdl_text
            from .pdf import extract_text_and_tables
            text, _ = extract_text_and_tables(plain)
            d = nsdl_text.parse(text)
            if not d["accounts"]:
                raise ValueError("Recognised a CAS but found no holdings in it.")
        return _import_demat(conn, d)
    added = 0
    period_to = d["statement_period"]["to"]
    for folio in d["folios"]:
        for s in folio["schemes"]:
            val = s.get("valuation") or {}
            hid = _upsert_holding(
                conn, source="cas_mf", asset_type="mf", name=s["scheme"], isin=s.get("isin"), amfi=s.get("amfi"),
                folio=folio["folio"], units=float(s["close"] or 0), invested=_f(val.get("cost")),
                price=_f(val.get("nav")), value=_f(val.get("value")), price_date=str(val.get("date") or period_to),
                tax_tag="80C" if _is_elss(s["scheme"]) else None,
                meta=json.dumps({"amc": folio.get("amc"), "type": s.get("type"), "rta": s.get("rta")}),
            )
            for t in s.get("transactions", []):
                typ = TXN_TYPE.get(t["type"])
                if not typ or t.get("amount") is None:
                    continue
                cur = conn.execute("""INSERT OR IGNORE INTO inv_transactions(holding_id, date, type, amount, units, price,
                                      description, hash) VALUES (?,?,?,?,?,?,?,?)""",
                                   (hid, str(t["date"]), typ, abs(float(t["amount"])), _f(t.get("units")),
                                    _f(t.get("nav")), t.get("description"),
                                    _h(folio["folio"], s["scheme"], t["date"], t["amount"], t.get("units"), t["type"])))
                added += cur.rowcount
    # Keep the full parse for capital-gains computation (detailed statements only).
    # The caller writes the file once the import is saved, so a preview or a failed import leaves it alone.
    out = {"added": added, "kind": "mf_cas", "period_end": period_to}
    if d.get("cas_type") == "DETAILED":
        out["mf_cas_json"] = parsed
    return out


def _import_demat(conn, d: dict) -> dict:
    conn.execute("DELETE FROM holdings WHERE source='cas_demat'")
    as_of = parse_date(d["statement_period"]["to"]) or d["statement_period"]["to"]
    n = 0
    for acct in d["accounts"]:
        folio = f"{acct.get('dp_id') or ''}{acct.get('client_id') or ''}" or acct["name"]
        for e in acct.get("equities", []):
            _upsert_holding(conn, source="cas_demat", asset_type="stock", name=e.get("name") or e["isin"],
                            isin=e["isin"], symbol=e.get("symbol"), folio=folio, units=_f(e["num_shares"]),
                            price=_f(e["price"]), value=_f(e["value"]), price_date=as_of,
                            meta=json.dumps({"exchange": e.get("exchange"), "dp": acct["name"]}))
            n += 1
        for m in acct.get("mutual_funds", []):
            _upsert_holding(conn, source="cas_demat", asset_type="mf", name=m.get("name") or m["isin"],
                            isin=m["isin"], amfi=m.get("amfi"), folio=folio, units=_f(m["balance"]),
                            invested=_f(m.get("total_cost")), price=_f(m["nav"]), value=_f(m["value"]),
                            price_date=as_of, tax_tag="80C" if _is_elss(m.get("name") or "") else None)
            n += 1
        for b in acct.get("bonds", []):
            _upsert_holding(conn, source="cas_demat", asset_type="bond", name=b.get("name") or b["isin"],
                            isin=b["isin"], folio=folio, units=_f(b["num_bonds"]), price=_f(b.get("market_price")),
                            value=_f(b["value"]), price_date=as_of)
            n += 1
    nps = d.get("nps")
    if nps:
        for s in nps.get("schemes", []):
            _upsert_holding(conn, source="cas_demat", asset_type="nps", name=s["scheme"], folio=nps.get("pran") or "NPS",
                            units=_f(s["units"]), price=_f(s["nav"]), value=_f(s["value"]), price_date=as_of)
            n += 1
    out = {"added": n, "kind": "demat_cas", "period_end": as_of}
    if d.get("parse_warnings"):
        out["warning"] = "; ".join(d["parse_warnings"])
    return out


def _f(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return parse_amount(v)


# ---------------------------------------------------------------------------
# Broker tradebooks

TB_KEYS = {
    "symbol": ["symbol", "tradingsymbol", "stock name", "scrip name", "scrip"],
    "isin": ["isin"],
    "date": ["trade_date", "trade date", "execution date and time", "order execution time", "date"],
    "side": ["trade_type", "trade type", "buy/sell", "type", "side", "transaction type"],
    "qty": ["quantity", "qty"],
    "price": ["price", "trade price", "rate", "avg. price"],
    "value": ["value", "trade value", "amount"],
    "segment": ["segment"],
}


def _tb_header(row):
    cells = [re.sub(r"\s+", " ", str(c or "")).strip().lower() for c in row]
    cols = {}
    for k, names in TB_KEYS.items():
        for n in names:
            if n in cells and cells.index(n) not in cols.values():
                cols[k] = cells.index(n)
                break
    return cols if {"symbol", "date", "side", "qty"} <= cols.keys() and ("price" in cols or "value" in cols) else None


def is_tradebook(rows) -> bool:
    return any(_tb_header(r) for r in rows[:30])


def import_tradebook(conn, rows) -> dict:
    hi, cols = next((i, _tb_header(r)) for i, r in enumerate(rows[:30]) if _tb_header(r))
    added = 0
    for r in rows[hi + 1:]:
        g = lambda k: r[cols[k]] if k in cols and cols[k] < len(r) else None  # noqa: E731
        if "segment" in cols and str(g("segment")).upper() not in ("EQ", "EQUITY", ""):
            continue
        d = parse_date(g("date"))
        qty = _f(g("qty"))
        side = str(g("side") or "").strip().lower()
        if not d or not qty or side[:1] not in ("b", "s"):
            continue
        price = _f(g("price")) if "price" in cols else None
        if not price and "value" in cols:
            price = (_f(g("value")) or 0) / qty
        sym = str(g("symbol")).strip().upper()
        cur = conn.execute("""INSERT OR IGNORE INTO stock_trades(symbol, isin, date, side, qty, price, hash)
                              VALUES (?,?,?,?,?,?,?)""",
                           (sym, g("isin"), d, "buy" if side[0] == "b" else "sell", abs(qty), price,
                            _h(sym, d, side, qty, price, r)))
        added += cur.rowcount
    from .. import investments
    investments.rebuild_broker_holdings(conn)
    return {"added": added, "kind": "tradebook"}


# ---------------------------------------------------------------------------
# Broker holdings snapshot (Kotak Neo / Zerodha Console / Groww "Holdings" export):
# current units with average buy price. Gives cost basis the depository CAS lacks.

HOLD_KEYS = {
    "symbol": ["name", "instrument", "symbol", "stock name", "scrip", "trading symbol"],
    "isin": ["isin"],
    "qty": ["quantity", "qty.", "qty", "quantity available", "net qty"],
    "avg": ["avg. price", "avg. cost", "average price", "average buy price", "avg price", "buy avg"],
    "ltp": ["ltp", "closing price", "current price", "last price", "market price"],
    "invested": ["invested value", "buy value", "invested", "investment value"],
    "value": ["current value", "cur. val", "closing value", "present value", "market value"],
}


def _hold_header(row):
    cells = [re.sub(r"\s+", " ", str(c or "")).strip().lower() for c in row]
    cols = {}
    for k, names in HOLD_KEYS.items():
        for n in names:
            if n in cells and cells.index(n) not in cols.values():
                cols[k] = cells.index(n)
                break
    return cols if {"symbol", "qty", "avg"} <= cols.keys() and ("ltp" in cols or "value" in cols) else None


def is_holdings_snapshot(rows) -> bool:
    return any(_hold_header(r) for r in rows[:15])


def clean_symbol(s: str) -> str:
    """'LWSKNIT-EQ ' -> 'LWSKNIT'; strips NSE series suffixes and exchange tags."""
    s = str(s).strip().upper()
    s = re.sub(r"\.(NS|NSE|BO|BSE)$", "", s)
    return re.sub(r"-(EQ|BE|BZ|SM|ST|E1|N\d)$", "", s).strip()


def import_holdings_snapshot(conn, rows) -> dict:
    """Replaces the previous broker snapshot. Stocks named here supersede the same stocks
    from the depository CAS in the portfolio view (see investments._dedupe)."""
    from datetime import date
    hi, cols = next((i, _hold_header(r)) for i, r in enumerate(rows[:15]) if _hold_header(r))
    # names/ISINs from the CAS so the snapshot rows keep full company names
    cas = {h["symbol"]: h for h in conn.execute(
        "SELECT symbol, name, isin FROM holdings WHERE source='cas_demat' AND symbol IS NOT NULL").fetchall()}
    conn.execute("DELETE FROM holdings WHERE source='broker_snapshot'")
    today = date.today().isoformat()
    n, invested_total, value_total = 0, 0.0, 0.0
    for r in rows[hi + 1:]:
        g = lambda k: r[cols[k]] if k in cols and cols[k] < len(r) else None  # noqa: E731
        qty, avg = _f(g("qty")), _f(g("avg"))
        raw = str(g("symbol") or "").strip()
        if not raw or raw.lower() == "total" or not qty or qty <= 0 or avg is None:
            continue
        sym = clean_symbol(raw)
        ltp = _f(g("ltp")) if "ltp" in cols else None
        value = _f(g("value")) if "value" in cols else None
        if value is None and ltp is not None:
            value = qty * ltp
        if ltp is None and value is not None:
            ltp = value / qty
        invested = _f(g("invested")) if "invested" in cols else None
        if invested is None:
            invested = qty * avg
        ref = cas.get(sym)
        _upsert_holding(conn, source="broker_snapshot", asset_type="stock",
                        name=ref["name"] if ref else sym, isin=(g("isin") or (ref["isin"] if ref else None)),
                        symbol=sym, units=qty, invested=round(invested, 2), price=ltp,
                        value=round(value, 2) if value is not None else None, price_date=today,
                        meta=json.dumps({"avg_price": avg}))
        n += 1
        invested_total += invested
        value_total += value or 0
    if not n:
        raise ValueError("Holdings file had no rows with quantity and average price.")
    return {"added": n, "kind": "holdings_snapshot", "invested": round(invested_total, 2),
            "value": round(value_total, 2)}
