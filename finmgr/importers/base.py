import re
from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass
class RawTxn:
    date: str                     # ISO yyyy-mm-dd
    description: str
    amount: float                 # signed: negative = money out of the account
    balance: float | None = None
    ref: str | None = None
    fx_amount: float | None = None
    fx_currency: str | None = None


@dataclass
class ParsedStatement:
    institution: str | None       # hsbc | kotak | yes | ...
    account_type: str | None      # savings | credit_card
    parser: str
    txns: list[RawTxn] = field(default_factory=list)
    number_hint: str | None = None
    period_start: str | None = None
    period_end: str | None = None
    closing_balance: float | None = None
    total_due: float | None = None


def check_balances(st: "ParsedStatement") -> dict | None:
    """Use the running balance column to prove each row's amount. A mismatch means a misread amount or a
    missing row just before it. Returns None when the statement has no balances to check."""
    ocr = getattr(st, "ocr_check", None)
    if ocr:
        return {"checked": ocr["rows"], "mismatches": ocr["mismatches"]}
    pairs = [(i, a, b) for i, (a, b) in enumerate(zip(st.txns, st.txns[1:])) if a.balance is not None and b.balance is not None]
    if not pairs:
        return None
    oldest_first = [i + 1 for i, a, b in pairs if abs(a.balance + b.amount - b.balance) > 0.02]
    newest_first = [i for i, a, b in pairs if abs(b.balance + a.amount - a.balance) > 0.02]
    return {"checked": len(pairs), "mismatches": min(oldest_first, newest_first, key=len)}


class NeedsPassword(Exception):
    pass


class UnsupportedFile(Exception):
    pass


_DATE_FORMATS = [
    "%d%b%Y", "%d %b %Y", "%d-%b-%Y", "%d-%b-%y", "%d %b %y", "%d%b%y", "%d/%b/%Y",
    "%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%d-%m-%y", "%d.%m.%Y", "%d.%m.%y",
    "%Y-%m-%d", "%Y/%m/%d", "%d %B %Y", "%d-%B-%Y", "%B %d, %Y", "%b %d, %Y",
    "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%d-%m-%Y %H:%M:%S", "%d/%m/%Y %H:%M",
]


def parse_date(value) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    s = str(value).strip()
    s = re.sub(r"\s+", " ", s)
    # Excel serial dates that arrive as numbers
    if re.fullmatch(r"\d{5}(\.\d+)?", s):
        n = float(s)
        if 30000 < n < 60000:
            return date.fromordinal(date(1899, 12, 30).toordinal() + int(n)).isoformat()
        return None
    for fmt in _DATE_FORMATS:
        try:
            d = datetime.strptime(s, fmt).date()
            if 1990 < d.year < 2100:
                return d.isoformat()
        except ValueError:
            continue
    m = re.match(r"(\d{1,2}[/\-. ][A-Za-z]{3}[/\-. ]\d{2,4}|\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{4}-\d{2}-\d{2})", s)
    if m and m.group(1) != s:
        return parse_date(m.group(1))
    return None


_AMOUNT_RE = re.compile(r"-?\(?\d[\d,]*(?:\.\d+)?\)?")


def parse_amount(value) -> float | None:
    """Parse '1,234.50', '1,234.50 Cr', '(120.00)', '₹ 500', returning a float.

    The Cr/Dr suffix is NOT applied here; callers that care use `drcr_sign`.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace("₹", "").replace("INR", "").replace("Rs.", "").replace("Rs", "")
    s = s.replace(" ", " ").strip()
    if not s or s in {"-", "--"}:
        return None
    m = _AMOUNT_RE.search(s.replace(" ", ""))
    if not m:
        return None
    tok = m.group(0)
    neg = tok.startswith("-") or (tok.startswith("(") and tok.endswith(")"))
    tok = tok.strip("-()").replace(",", "")
    try:
        v = float(tok)
    except ValueError:
        return None
    return -v if neg else v


def drcr_sign(text) -> int | None:
    if text is None:
        return None
    t = str(text).strip().upper()
    if re.search(r"\b(CR|CREDIT|C)\b\.?$", t) or t.endswith("CR"):
        return 1
    if re.search(r"\b(DR|DEBIT|D)\b\.?$", t) or t.endswith("DR"):
        return -1
    return None


IFSC_BANK = {"KKBK": "kotak", "HSBC": "hsbc", "YESB": "yes", "HDFC": "hdfc", "ICIC": "icici",
             "UTIB": "axis", "SBIN": "sbi"}
IFSC_LABEL = re.compile(r"IFSC(?:\s*CODE)?[^A-Z0-9]{0,15}([A-Z]{4})0[A-Z0-9]{6}")
BANK_NAMES = [
    ("hsbc", ["HSBC"]),
    ("kotak", ["KOTAK MAHINDRA", "KOTAK"]),
    ("yes", ["YES BANK", "YES PROSPERITY", "YES FIRST", "YES PRIVATE"]),
    ("hdfc", ["HDFC BANK"]),
    ("icici", ["ICICI BANK"]),
    ("axis", ["AXIS BANK"]),
    ("sbi", ["STATE BANK OF INDIA", "SBI CARD"]),
]


def _name_counts(text: str) -> str | None:
    """Whole-word bank names only: 'HSBC_Statement' counts, IFSC codes like 'YESB0000001' don't."""
    best, best_n = None, 0
    for inst, names in BANK_NAMES:
        n = sum(len(re.findall(r"(?<![A-Z0-9])" + re.escape(k) + r"(?![A-Z0-9])", text)) for k in names)
        if n > best_n:
            best, best_n = inst, n
    return best


def detect_institution(text: str, header: str | None = None) -> str | None:
    """The statement's own header (IFSC, bank name) decides; transaction narrations mention
    counterparties' banks (UPI handles on YESB etc.) and are only a last resort."""
    h, t = (header or "").upper(), text.upper()
    for src in (h, t):
        m = IFSC_LABEL.search(src)
        if m and m.group(1) in IFSC_BANK:
            return IFSC_BANK[m.group(1)]
    found = _name_counts(h) or _name_counts(t)
    if found:
        return found
    # Last resort: bank codes anywhere (e.g. HSBC exports only show it as HSBC0400002 in narrations)
    codes = re.findall(r"(?<![A-Z])(" + "|".join(IFSC_BANK) + r")0[A-Z0-9]{6}", t)
    return IFSC_BANK[max(set(codes), key=codes.count)] if codes else None


CARD_MARKERS = ["CREDIT CARD", "MINIMUM AMOUNT DUE", "TOTAL AMOUNT DUE", "MIN AMOUNT DUE",
                "PAYMENT DUE DATE", "CREDIT LIMIT", "AVAILABLE CREDIT LIMIT", "CARD NUMBER"]
SAVINGS_MARKERS = ["SAVINGS ACCOUNT", "SAVINGS A/C", "CURRENT ACCOUNT", "OPENING BALANCE",
                   "CLOSING BALANCE", "IFSC", "ACCOUNT STATEMENT", "SAVINGS"]


def detect_account_type(text: str, header: str | None = None) -> str | None:
    """Header first: an IFSC/MICR means a bank account. Narrations like 'CREDIT CARD PAYMENT'
    on a savings statement must not turn it into a card."""
    h = (header or "").upper()
    if h:
        if re.search(r"\bIFSC\b|\bMICR\b", h):
            return "savings"
        card = sum(h.count(k) for k in CARD_MARKERS)
        sav = sum(h.count(k) for k in SAVINGS_MARKERS)
        if card or sav:
            return "credit_card" if card > sav else "savings"
    t = text.upper()
    card = sum(t.count(k) for k in CARD_MARKERS)
    sav = sum(t.count(k) for k in SAVINGS_MARKERS)
    if card == 0 and sav == 0:
        return None
    return "credit_card" if card >= max(2, sav) or (card and not sav) else "savings"
