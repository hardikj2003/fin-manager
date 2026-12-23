"""Fallback holdings parser for NSDL e-CAS layouts that casparser can't read (e.g. the bilingual
2026 layout). Works on pdfplumber text and returns the same shape as casparser's NSDL JSON, so
cas._import_demat stores it unchanged.

Layout handled (per demat account):
    <BROKER> <NAME> (PAN: ...)
    DP ID : IN300214 Client ID: 41524123
    Equities (E)
    INE270A01029
    ALOK INDUSTRIES LIMITED 1.00 170 8.08 1,373.60        <- name, face value, qty, price, value
    ALOKINDS.NSE
    Mutual Funds (M)
    INF194KB1AL4 BANDHAN MUTUAL FUND 365.447 0.000 0.000 53.23 19,451.65   <- units ... nav, value
"""

import re

ISIN_ONLY = re.compile(r"^(IN[E9F][0-9A-Z]{8}\d)$")
ISIN_LEAD = re.compile(r"^(IN[E9F][0-9A-Z]{8}\d)\s+(.+)$")
NUM = r"-?[\d,]+(?:\.\d+)?"
EQ_ROW = re.compile(rf"^(?P<name>.+?)\s+(?P<fv>{NUM})\s+(?P<qty>{NUM})\s+(?P<price>{NUM})\s+(?P<value>{NUM})$")
SYMBOL = re.compile(r"^([A-Z0-9&\-]+)\.(NSE|BSE)$")
DP_CLIENT = re.compile(r"DP\s*ID\s*:\s*(\S+)\s+Client\s*ID\s*:\s*(\d+)", re.I)
BROKER = re.compile(r"^(.*?\b(?:PRIVATE LIMITED|LIMITED|LTD\.?|LLP))\b")
SECTION = re.compile(r"^(Equities|Mutual Funds|Mutual Fund Folios|Corporate Bonds|Government Securities|"
                     r"Preference Shares|Sovereign Gold Bonds?)\s*\(([A-Z])\)\s*$")
PORTFOLIO = re.compile(r"([\d,]+\.\d{2})\s*\|\s*Holdings")
PERIOD = re.compile(r"(\d{2}-[A-Za-z]{3}-\d{4})\s+to\s+(\d{2}-[A-Za-z]{3}-\d{4})")


def _n(s: str) -> float:
    return float(s.replace(",", ""))


def _period(text: str) -> dict:
    m = PERIOD.search(text)
    if m:
        return {"from": m.group(1), "to": m.group(2)}
    # The 2026 layout garbles the period line; fall back to the "as on <date>" under the holdings total.
    m = re.search(r"as on (\d{2}-[A-Za-z]{3}-\d{4})", text)
    d = m.group(1) if m else ""
    return {"from": d, "to": d}


def parse(text: str) -> dict:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    accounts: dict[str, dict] = {}
    current = None
    section = None
    pending_isin = None
    prev = ""

    def account(dp, client, broker):
        key = f"{dp}{client}"
        if key not in accounts:
            accounts[key] = {"name": broker or key, "type": "CDSL" if dp.isdigit() else "NSDL", "dp_id": dp,
                             "client_id": client, "folios": 0, "balance": 0, "owners": [],
                             "equities": [], "mutual_funds": [], "bonds": []}
        return accounts[key]

    for line in lines:
        if line == "Transactions":
            break  # holdings come first; the transaction ledger has no prices
        m = DP_CLIENT.search(line)
        if m:
            b = BROKER.match(prev)
            current = account(m.group(1), m.group(2), b.group(1).strip() if b else None)
            section = None
            prev = line
            continue
        m = SECTION.match(line)
        if m:
            section = m.group(2)
            pending_isin = None
            prev = line
            continue
        if current is None or section is None:
            prev = line
            continue

        if section == "E":
            m = ISIN_ONLY.match(line)
            if m:
                pending_isin = m.group(1)
            elif pending_isin and (r := EQ_ROW.match(line)):
                current["equities"].append({
                    "isin": pending_isin, "name": r.group("name"), "num_shares": _n(r.group("qty")),
                    "price": _n(r.group("price")), "value": _n(r.group("value")),
                })
                pending_isin = None
            elif (s := SYMBOL.match(line)) and current["equities"] and not current["equities"][-1].get("symbol"):
                current["equities"][-1].update(symbol=s.group(1), exchange=s.group(2))
            elif (lead := ISIN_LEAD.match(line)) and (r := EQ_ROW.match(lead.group(2))):
                current["equities"].append({
                    "isin": lead.group(1), "name": r.group("name"), "num_shares": _n(r.group("qty")),
                    "price": _n(r.group("price")), "value": _n(r.group("value")),
                })
        elif section in ("M", "F"):
            lead = ISIN_LEAD.match(line)
            if lead and lead.group(1).startswith("INF"):
                nums = re.findall(rf"(?<!\S){NUM}(?!\S)", lead.group(2))
                name = re.split(rf"\s+{NUM}(?:\s|$)", lead.group(2), maxsplit=1)[0]
                if len(nums) >= 3:
                    current["mutual_funds"].append({
                        "isin": lead.group(1), "name": name, "balance": _n(nums[0]),
                        "nav": _n(nums[-2]), "value": _n(nums[-1]),
                    })
        elif section in ("C", "G", "S"):
            lead = ISIN_LEAD.match(line)
            if lead:
                nums = re.findall(rf"(?<!\S){NUM}(?!\S)", lead.group(2))
                if len(nums) >= 2:
                    current["bonds"].append({
                        "isin": lead.group(1), "name": re.split(rf"\s+{NUM}", lead.group(2), maxsplit=1)[0],
                        "num_bonds": _n(nums[0]), "value": _n(nums[-1]),
                    })
        prev = line

    out_accounts = []
    for a in accounts.values():
        a["equities"] = [e for e in a["equities"] if e["num_shares"] > 0]
        a["mutual_funds"] = [m for m in a["mutual_funds"] if m["balance"] > 0]
        a["balance"] = round(sum(e["value"] for e in a["equities"]) + sum(m["value"] for m in a["mutual_funds"])
                             + sum(b["value"] for b in a["bonds"]), 2)
        a["folios"] = len(a["equities"]) + len(a["mutual_funds"]) + len(a["bonds"])
        if a["folios"]:
            out_accounts.append(a)

    _enrich_mf_names(out_accounts)
    total = round(sum(a["balance"] for a in out_accounts), 2)
    stated = PORTFOLIO.search(text.replace("₹", ""))
    warnings = []
    if stated and abs(_n(stated.group(1)) - total) > 1:
        warnings.append(f"Parsed holdings total ₹{total:,.2f} but the statement says ₹{stated.group(1)}")
    return {"file_type": "NSDL", "statement_period": _period(text), "accounts": out_accounts,
            "parse_warnings": warnings, "total": total}


def _enrich_mf_names(accounts):
    """Demat MF rows print only the fund house; look up the scheme name/AMFI code offline."""
    try:
        from casparser_isin import MFISINDb
    except ImportError:
        return
    with MFISINDb() as db:
        for a in accounts:
            for m in a["mutual_funds"]:
                try:
                    rows = db.direct_isin_lookup(m["isin"])
                except (ValueError, KeyError, TypeError):
                    rows = None
                if rows:
                    m["name"] = rows[0]["name"].title()
                    m["amfi"] = rows[0].get("amfi_code")
                    m["type"] = rows[0].get("type")
