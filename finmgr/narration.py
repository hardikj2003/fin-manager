"""Turn raw statement narrations into (channel, counterparty, ref).

Handles HSBC multi-line narrations, Kotak/Yes slash- and dash-delimited UPI/IMPS/NEFT
strings, and card purchase lines."""

import re

BUSINESS_WORDS = {
    "PVT", "PRIVATE", "LTD", "LIMITED", "LIM", "LLP", "INC", "CORP", "CORPORATION", "COMPANY", "CO",
    "STORE", "STORES", "MART", "ENTERPRISES", "ENTERPRISE", "TRADERS", "SERVICES", "SERVICE", "SOLUTIONS",
    "TECHNOLOGIES", "TECH", "INDIA", "BANK", "PAYMENTS", "PAYMENT", "RETAIL", "MARKETPLACE", "FOODS",
    "FOOD", "HOTEL", "RESTAURANT", "CAFE", "MEDICAL", "MEDICOS", "PHARMA", "AGENCY", "AGENCIES",
    "INDUSTRIES", "INTERNATIONAL", "GLOBAL", "GROUP", "SHOP", "CENTRE", "CENTER", "PETROLEUM", "FUELS",
    "MOTORS", "AUTO", "BAZAAR", "SUPERMARKET", "KIRANA", "GENERAL", "SONS", "BROTHERS", "ASSOCIATES",
    "JALANDHAR", "DELHI", "MUMBAI", "BANGALORE", "BENGALURU", "GURGAON", "NOIDA", "PUNE", "CHANDIGARH",
    "UPI", "IMPS", "NEFT", "TRANSFER", "PAYTM", "RAZORPAY", "COLLECT", "ADVA", "ADVANCED", "FUTURE",
    "MODELTOWN", "MODEL", "TOWN", "ROAD", "MARKET", "NAGAR", "CHOWK",
}

_SUFFIXES = [
    r"\bPRIVATE LIMITED\b.*$", r"\bPVT\.? ?LTD\.?.*$", r"\bPRIVATE LI\w*$", r"\bPRIVATE$", r"\bLIMITED$",
    r"\bLTD\.?$", r"\bLIM\w?$", r"\bLLP$",
]
_VPA = re.compile(r"[\w.\-]+@[a-z]+", re.I)
_REFLIKE = re.compile(r"^[A-Z]{0,6}\d[\dA-Z]{5,}$")
_IFSC = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}")
_NOISE_TOKENS = {
    "UPI", "DR", "CR", "P2A", "P2M", "PAY", "PAYMENT", "PAYMENT FROM PH", "PAYMENT FR", "SENT USING PAYTM U",
    "TRANSFER", "IMPS", "NEFT", "RTGS", "MB", "IB", "INB", "BIL", "BILLPAY", "TO", "FROM", "NA", "UPI INTENT",
    "COLLECT", "REQUEST", "YESB", "KKBK", "HDFC", "ICIC", "SBIN", "UTIB", "PUNB", "HSBC", "OK", "NO REMARKS",
}


def clean_counterparty(name: str | None) -> str | None:
    if not name:
        return None
    s = re.sub(r"\s+", " ", name.upper()).strip(" -/*.,")
    for pat in _SUFFIXES:
        s = re.sub(pat, "", s).strip(" -/*.,")
    # drop trailing city/country codes on card lines: "AMAZON PAY INDIA BANGALORE IN"
    s = re.sub(r"\s+(IN|IND|US|USA|GB|SG|IE|NL)$", "", s)
    return s or None


def looks_like_person(name: str | None) -> bool:
    if not name:
        return False
    words = name.split()
    if not 2 <= len(words) <= 4:
        return False
    if any(not re.fullmatch(r"[A-Z]+", w) for w in words):
        return False
    if any(w in BUSINESS_WORDS for w in words):
        return False
    return all(len(w) >= 2 for w in words) and sum(len(w) for w in words) >= 6


def _pick_name(tokens: list[str]) -> str | None:
    for t in tokens:
        t = t.strip()
        u = t.upper()
        if not t or u in _NOISE_TOKENS or _REFLIKE.match(u) or _IFSC.match(u) or _VPA.fullmatch(t):
            continue
        if re.fullmatch(r"[\d\s:\-/.]+", t):
            continue
        if sum(c.isalpha() for c in t) >= 3:
            return t
    return None


def parse(description: str) -> dict:
    raw = description or ""
    up = raw.upper()
    lines = [l.strip() for l in raw.replace("\r", "").split("\n") if l.strip()]
    channel, cp, ref = "OTHER", None, None
    vpa = _VPA.search(raw)

    # --- HSBC style: multi-line "TRANSFER\nUPI2026...\nREF\nNAME"
    if len(lines) >= 3 and lines[0].upper() in ("TRANSFER", "CASH W/D", "POS", "ECOM", "CHARGES"):
        head = lines[0].upper()
        second = lines[1].upper()
        if second.startswith("UPI"):
            channel = "UPI"
            ref = lines[2] if len(lines) > 2 and re.fullmatch(r"\d+", lines[2]) else lines[1]
            cp = _pick_name(lines[3:] if len(lines) > 3 else lines[2:])
        elif second.startswith(("IMPS", "NEFT", "RTGS")):
            channel = second[:4]
            ref = lines[2] if len(lines) > 2 else None
            cp = _pick_name(lines[3:])
        elif head == "CASH W/D":
            # HSBC labels debit-card POS/e-com as CASH W/D; merchant is on the last line
            is_atm = "ATM" in up or "CASH WDL" in up or "NFS" in up
            channel = "ATM" if is_atm else "CARD"
            cp = _pick_name(reversed(lines[1:])) if not is_atm else "ATM"
        else:
            cp = _pick_name(lines[1:])
        return _result(channel, cp, ref, vpa)

    # --- HSBC PDF style: "UPI20261021000420773\n666017197959\nCRED Club" (no TRANSFER line)
    if len(lines) >= 2 and re.match(r"^(UPI|IMPS|NEFT|RTGS)(\d{6,})?$", lines[0].upper()):
        channel = re.match(r"^[A-Z]+", lines[0].upper()).group(0)
        ref = lines[1] if re.fullmatch(r"\d{6,}", lines[1]) else lines[0]
        return _result(channel, _pick_name(lines[1:]), ref, vpa)

    # --- HSBC PDF debit-card line: "07NOV26 ELECTRO 04:03:22\nIN052268INR 10837.00\nIBIBO GROUP PRIVATE LI"
    if len(lines) >= 2 and re.match(r"^\d{2}[A-Z]{3}\d{2}\s+(ELECTRO|POS|ECOM|ATM)\b", lines[0].upper()):
        is_atm = "ATM" in up or "CASH WDL" in up
        return _result("ATM" if is_atm else "CARD", "ATM" if is_atm else _pick_name(reversed(lines[1:])), ref, vpa)

    one = " ".join(lines)
    upo = one.upper()
    # --- Slash or dash delimited UPI: "UPI/RAHUL SHARMA/123456789012/Payment from Ph"
    m = re.match(r"^(UPI|IMPS|NEFT|RTGS)[\s/\-:]+(.*)$", upo)
    if m:
        channel = m.group(1)
        rest = one[len(one) - len(m.group(2)):]
        tokens = re.split(r"[/]|(?<=\S)-(?=\S)|\s{2,}", rest)
        tokens = [t for t in tokens if t.strip()]
        refs = [t for t in tokens if re.fullmatch(r"\d{9,}", t.strip())]
        ref = refs[0] if refs else None
        # P2M/P2A/DR/CR markers sit before the name in many layouts
        cp = _pick_name(tokens)
        return _result(channel, cp, ref, vpa)
    if upo.startswith(("NACH", "ACH", "ECS")):
        channel = "NACH"
        cp = _pick_name(re.split(r"[/\-]|\s{2,}", one)[1:])
        return _result(channel, cp, ref, vpa)
    if re.match(r"^(ATM|ATW|ATL|NFS|CASH WDL|CASH WITHDRAWAL)", upo):
        return _result("ATM", "ATM", ref, vpa)
    if re.match(r"^(POS|PCD|VPS|IPS|ECOM|VIN|MPS)\b", upo):
        channel = "CARD"
        body = re.sub(r"^(POS|PCD|VPS|IPS|ECOM|VIN|MPS)\W*(\d{4}X+\d{4}|X+\d{4}|\d{6,})?\W*", "", upo)
        cp = _pick_name([re.sub(r"\s+\d{2}[/\-]\d{2}.*$", "", body)])
        return _result(channel, cp, ref, vpa)
    if upo.startswith(("CHQ", "CLG", "CHEQUE")):
        return _result("CHQ", _pick_name(re.split(r"[/\-]", one)[1:]), ref, vpa)
    # --- Card statement line: "ANTHROPIC SAN FRANCISCO US" / "UPI-ZEPTO ..." handled above
    cp = re.sub(r"\b(USD|EUR|GBP|SGD|AED)\s*[\d,]+\.\d{2}\b", "", one)
    cp = re.sub(r"\s+\d[\d,]*\.\d{2}.*$", "", cp)
    cp = re.sub(r"\b(REF|TXN|ID)\W*\w*\d\w*", "", cp, flags=re.I)
    return _result("OTHER", cp, ref, vpa)


def _result(channel, cp, ref, vpa):
    return {
        "channel": channel,
        "counterparty": clean_counterparty(cp),
        "ref": ref,
        "vpa": vpa.group(0).lower() if vpa else None,
    }
