"""Read spreadsheet-like statements (xlsx, xls, csv, html-disguised-as-xls) into rows,
then map columns generically by header names."""

import csv
import io
import re
from html.parser import HTMLParser

from .base import ParsedStatement, RawTxn, detect_account_type, detect_institution, drcr_sign, parse_amount, parse_date


def sniff(data: bytes) -> str:
    head = data[:512].lstrip()
    if data.startswith(b"%PDF"):
        return "pdf"
    if data.startswith(b"PK"):
        return "xlsx"
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        return "xls"
    low = head.lower()
    if low.startswith(b"<") and (b"<html" in low or b"<table" in low or b"<!doctype" in low or b"<?xml" in low):
        return "html"
    return "csv"


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer() and abs(v) > 1e11:  # long reference numbers
        return str(int(v))
    return v if isinstance(v, (int, float)) else str(v).strip()


def read_rows(data: bytes, kind: str) -> list[list]:
    if kind == "xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        out = []
        for ws in wb.worksheets:
            for r in ws.iter_rows(values_only=True):
                out.append([_cell(c) for c in r])
        return out
    if kind == "xls":
        import xlrd
        book = xlrd.open_workbook(file_contents=data)
        out = []
        for sh in book.sheets():
            for i in range(sh.nrows):
                row = []
                for j, c in enumerate(sh.row(i)):
                    if c.ctype == xlrd.XL_CELL_DATE:
                        row.append(xlrd.xldate.xldate_as_datetime(c.value, book.datemode))
                    else:
                        row.append(_cell(c.value))
                out.append(row)
        return out
    if kind == "html":
        return _html_rows(data.decode("utf-8", errors="replace"))
    text = None
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            if "\x00" not in text:
                break
        except UnicodeDecodeError:
            continue
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), dialect)]


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self._row, self._cell, self._in = [], None, [], False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th"):
            self._in, self._cell = True, []
        elif tag == "br" and self._in:
            self._cell.append("\n")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._row is not None:
            self._row.append("".join(self._cell).strip())
            self._in = False
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, d):
        if self._in:
            self._cell.append(d)


def _html_rows(html: str) -> list[list]:
    p = _TableParser()
    p.feed(html)
    return p.rows


# ---------------------------------------------------------------------------
# Generic header-based mapping

HEADER_KEYS = {
    "date": ["transaction date", "txn date", "tran date", "date", "trans date", "posting date", "value date"],
    "desc": ["transaction details", "description", "narration", "particulars", "details", "remarks",
             "transaction remarks", "merchant"],
    "debit": ["withdrawal amount", "withdrawals", "withdrawal", "debit amount", "debit", "dr amount",
              "amount (dr)", "dr"],
    "credit": ["deposit amount", "deposits", "deposit", "credit amount", "credit", "cr amount",
               "amount (cr)", "cr"],
    "amount": ["transaction amount", "amount (inr)", "amount(inr)", "amount in inr", "amount"],
    "drcr": ["dr/cr", "cr/dr", "dr / cr", "debit/credit", "type", "transaction type"],
    "balance": ["closing balance", "available balance", "balance"],
    "ref": ["chq / ref no.", "chq/ref no", "ref no", "reference no", "cheque no", "chq no", "reference", "ref"],
}


def _norm(h) -> str:
    return re.sub(r"\s+", " ", str(h or "").replace("\n", " ")).strip().lower().rstrip(".:")


def _match_header(row) -> dict | None:
    cols = {}
    cells = [_norm(c) for c in row]
    for key, names in HEADER_KEYS.items():
        for name in names:  # names are ordered by preference
            for i, c in enumerate(cells):
                if i in cols.values():
                    continue
                if c == name or (len(name) > 4 and c.startswith(name)):
                    cols[key] = i
                    break
            if key in cols:
                break
    if "date" in cols and "desc" in cols and ("debit" in cols or "credit" in cols or "amount" in cols):
        return cols
    return None


def parse_table(rows: list[list], context_text: str, parser_name="generic_table") -> ParsedStatement | None:
    header_idx, cols = None, None
    for i, r in enumerate(rows[:80]):
        m = _match_header(r)
        if m:
            header_idx, cols = i, m
            break
    if cols is None:
        return None
    # filename + everything above the column headers: the statement's own identity
    header_text = context_text.split("\n", 1)[0] + "\n" + rows_text(rows[:header_idx])
    is_card = detect_account_type(context_text, header_text) == "credit_card"
    txns: list[RawTxn] = []
    for r in rows[header_idx + 1:]:
        get = lambda k: r[cols[k]] if k in cols and cols[k] < len(r) else None  # noqa: E731
        d = parse_date(get("date"))
        if not d:
            # a continuation line of a multi-line narration
            extra = get("desc")
            if txns and extra and not any(get(k) for k in ("debit", "credit", "amount")):
                txns[-1].description += "\n" + str(extra)
            continue
        desc = str(get("desc") or "").strip()
        amt = None
        if "debit" in cols or "credit" in cols:
            dr, cr = parse_amount(get("debit")), parse_amount(get("credit"))
            if dr:
                amt = -abs(dr)
            elif cr:
                amt = abs(cr)
        if amt is None and "amount" in cols:
            raw = get("amount")
            a = parse_amount(raw)
            if a is not None:
                sign = drcr_sign(get("drcr")) if "drcr" in cols else None
                sign = sign or drcr_sign(raw)
                if sign is None:
                    # Card exports usually list purchases as positive numbers
                    sign = -1 if (is_card and a > 0) else (1 if a > 0 else -1)
                    a = abs(a)
                amt = sign * abs(a)
        if amt is None or amt == 0:
            continue
        bal = parse_amount(get("balance")) if "balance" in cols else None
        ref = str(get("ref")).strip() if "ref" in cols and get("ref") else None
        txns.append(RawTxn(date=d, description=desc, amount=round(amt, 2), balance=bal, ref=ref))
    if not txns:
        return None
    _fix_order_by_balance(txns)
    st = ParsedStatement(
        institution=detect_institution(context_text, header_text),
        account_type="credit_card" if is_card else (detect_account_type(context_text, header_text) or "savings"),
        parser=parser_name,
        txns=txns,
    )
    st.period_start = min(t.date for t in txns)
    st.period_end = max(t.date for t in txns)
    with_bal = [t for t in txns if t.balance is not None]
    if with_bal:
        st.closing_balance = _latest_balance(txns)
    m = re.search(r"(?:A/C|ACCOUNT|ACCT|CARD)[^\dX]{0,20}([\dX*][\dX*\- ]{5,}\d)", context_text.upper())
    if m:
        digits = re.sub(r"[^\d]", "", m.group(1))
        st.number_hint = digits[-4:] if digits else None
    if is_card:
        m = re.search(r"TOTAL (?:AMOUNT )?DUE[^\d]{0,30}([\d,]+\.\d{2})", context_text.upper())
        if m:
            st.total_due = parse_amount(m.group(1))
    return st


def _fix_order_by_balance(txns: list[RawTxn]):
    """Statements are listed newest-first or oldest-first; nothing to reorder, but
    flip signs when the balance column proves a row's sign is wrong."""
    if len(txns) < 3 or any(t.balance is None for t in txns):
        return
    # Determine listing order: balance[i] = balance[i-1] + amount[i] (oldest first)
    fwd = sum(1 for a, b in zip(txns, txns[1:]) if abs(a.balance + b.amount - b.balance) < 0.02)
    rev = sum(1 for a, b in zip(txns, txns[1:]) if abs(b.balance + a.amount - a.balance) < 0.02)
    order = "fwd" if fwd >= rev else "rev"
    pairs = list(zip(txns, txns[1:]))
    for a, b in pairs:
        prev, cur = (a, b) if order == "fwd" else (b, a)
        if abs(prev.balance - cur.amount - cur.balance) < 0.02 and abs(prev.balance + cur.amount - cur.balance) >= 0.02:
            cur.amount = -cur.amount


def _latest_balance(txns: list[RawTxn]) -> float | None:
    with_bal = [t for t in txns if t.balance is not None]
    if not with_bal:
        return None
    last_date = max(t.date for t in with_bal)
    same_day = [t for t in with_bal if t.date == last_date]
    # within the same day, the row whose balance isn't the "previous" of another row is the latest
    if len(same_day) == 1:
        return same_day[0].balance
    for t in same_day:
        if not any(abs(o.balance + t.amount - t.balance) < 0.02 and o is not t for o in same_day):
            continue
        if not any(abs(t.balance + o.amount - o.balance) < 0.02 and o is not t for o in same_day):
            return t.balance
    return same_day[0].balance


def rows_text(rows: list[list], limit=80) -> str:
    return "\n".join(" ".join(str(c) for c in r if c not in ("", None)) for r in rows[:limit])
