"""Image-only PDF statements (e.g. HSBC e-statements): OCR with macOS Vision via build/fm-ocr,
then rebuild the transaction table from word positions. Fully offline."""

import json
import os
import re
import subprocess
import tempfile

from ..config import ROOT
from .base import ParsedStatement, RawTxn, detect_account_type, detect_institution, parse_amount, parse_date

OCR_BIN = ROOT / "build" / "fm-ocr"

AMOUNT = re.compile(r"^-?[\d,]+\.\d{2}\s*(?:Cr|CR|Dr|DR)?$")
# date with OCR's favourite confusion: '0ct' for 'Oct', 'N0v' for 'Nov'
DATE_LEAD = re.compile(r"^(\d{1,2}\s?[A-Za-z0]{3}\s?\d{4}|\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{1,2}[\-\s][A-Za-z0]{3}[\-\s]\d{2,4})\b\s*(.*)$")
OPENING = re.compile(r"BALANCE BROUGHT FORWARD|OPENING BALANCE|B/F", re.I)
CLOSING = re.compile(r"BALANCE CARRIED FORWARD|CLOSING BALANCE|C/F", re.I)

COL_NAMES = {
    "date": ["date", "txn date", "transaction date", "tran date", "value date"],
    "details": ["transaction details", "description", "narration", "particulars", "details", "remarks"],
    "credit": ["deposits", "deposit", "credit", "credits", "cr"],
    "debit": ["withdrawals", "withdrawal", "debit", "debits", "dr"],
    "balance": ["balance", "closing balance"],
}


class OCRUnavailable(Exception):
    pass


def run_ocr(pdf_bytes: bytes, password: str | None = None) -> list[dict]:
    if not OCR_BIN.exists():
        raise OCRUnavailable("OCR helper not built. Run macapp/build.sh once.")
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(pdf_bytes)
        path = f.name
    try:
        env = dict(os.environ, FM_PDF_PASSWORD=password or "")
        out = subprocess.run([str(OCR_BIN), path], capture_output=True, timeout=300, env=env)
        if out.returncode != 0:
            raise OCRUnavailable(f"OCR failed: {out.stderr.decode(errors='replace').strip()}")
        return json.loads(out.stdout)
    finally:
        os.unlink(path)


def _fix_date(s: str) -> str | None:
    s = s.strip()
    m = re.match(r"^(\d{1,2})\s?([A-Za-z0]{3})\s?(\d{4})$", s)
    if m:
        mon = m.group(2).replace("0", "O")
        return parse_date(f"{m.group(1)}{mon.title()}{m.group(3)}")
    return parse_date(s)


def _fix_ocr_text(t: str) -> str:
    # 'UP120261026...' / 'UPl2026...' -> 'UPI2026...'; 'IN0522' style codes are left alone
    return re.sub(r"^UP[1lI|](?=\d{6,})", "UPI", t)


def _lines(items: list[dict]) -> list[list[dict]]:
    """Group OCR boxes into visual rows by vertical centre."""
    rows: list[list[dict]] = []
    for it in sorted(items, key=lambda i: (i["top"] + i["bottom"]) / 2):
        c = (it["top"] + it["bottom"]) / 2
        if rows:
            rc = sum((r["top"] + r["bottom"]) / 2 for r in rows[-1]) / len(rows[-1])
            if abs(c - rc) <= 4.5:
                rows[-1].append(it)
                continue
        rows.append([it])
    return [sorted(r, key=lambda i: i["x0"]) for r in rows]


def _header(lines):
    """Find the column header row on a page; returns (row index, {col: (x0, x1)})."""
    for idx, row in enumerate(lines):
        texts = {it["text"].strip().lower(): it for it in row}
        cols = {}
        for col, names in COL_NAMES.items():
            for n in names:
                if n in texts:
                    cols[col] = (texts[n]["x0"], texts[n]["x1"])
                    break
        if "date" in cols and "balance" in cols and ("credit" in cols or "debit" in cols):
            return idx, cols
    return None, None


def parse_pages(pages: list[dict], filename: str) -> ParsedStatement | None:
    all_text = "\n".join(" ".join(it["text"] for it in row)
                         for p in pages for row in _lines(p["items"]))
    header_text = filename + "\n" + "\n".join(
        " ".join(it["text"] for it in row) for p in pages[:2] for row in _lines(p["items"])[:15])

    txns: list[RawTxn] = []
    opening = closing = None
    current_date = None
    buf: list[str] = []
    found_header = False

    for p in pages:
        lines = _lines(p["items"])
        hidx, cols = _header(lines)
        if hidx is None:
            continue
        found_header = True
        num_cols = {k: v for k, v in cols.items() if k in ("credit", "debit", "balance")}
        details_end = min(x0 for x0, _ in num_cols.values()) - 5
        date_end = cols.get("details", (cols["date"][1] + 20, 0))[0] - 3

        for row in lines[hidx + 1:]:
            line_text = " ".join(it["text"] for it in row)
            if re.fullmatch(r"\(?\s*(DR|OR)\s*[=-]\s*Debit\)?|INR", line_text.strip(), re.I):
                continue  # second line of the header
            amounts, words, date = {}, [], None
            for it in row:
                t = it["text"].strip()
                if it["x0"] >= details_end and AMOUNT.match(t):
                    # right-aligned numbers: the column whose header's right edge is closest
                    col = min(num_cols, key=lambda k: abs(num_cols[k][1] - it["x1"]))
                    amounts[col] = parse_amount(t)
                    continue
                if it["x0"] < date_end:
                    m = DATE_LEAD.match(t)
                    if m and _fix_date(m.group(1)):
                        date = _fix_date(m.group(1))
                        t = m.group(2)
                if t:
                    words.append(t)
            text = _fix_ocr_text(" ".join(words).strip())
            if date:
                current_date = date
            if OPENING.search(text):
                # every page repeats "brought forward"; only the first is the statement's opening.
                # Keep buf: a narration can start at the foot of the previous page.
                if opening is None:
                    opening = amounts.get("balance")
                continue
            if CLOSING.search(text):
                closing = amounts.get("balance", closing)
                break  # everything below is the page footer
            if text:
                buf.append(text)
            amt = None
            if amounts.get("debit"):
                amt = -abs(amounts["debit"])
            elif amounts.get("credit"):
                amt = abs(amounts["credit"])
            if amt is not None and current_date:
                txns.append(RawTxn(date=current_date, description="\n".join(buf), amount=round(amt, 2),
                                   balance=amounts.get("balance")))
                buf = []

    if not found_header or not txns:
        return None
    st = ParsedStatement(
        institution=detect_institution(all_text, header_text),
        account_type=detect_account_type(all_text, header_text) or "savings",
        parser="ocr_table", txns=txns,
        period_start=min(t.date for t in txns), period_end=max(t.date for t in txns),
        closing_balance=closing if closing is not None else txns[-1].balance,
    )
    m = re.search(r"(\d{3}-\d{6}-\d{3}|\b\d{10,16}\b)", header_text)
    if m:
        st.number_hint = re.sub(r"\D", "", m.group(1))[-4:]
    st.ocr_check = _check_balances(opening, txns)
    return st


def _check_balances(opening, txns) -> dict:
    """OCR can misread a digit; the running balance column proves every row or flags it."""
    bad = []
    prev = opening
    for i, t in enumerate(txns):
        if prev is not None and t.balance is not None and abs(prev + t.amount - t.balance) > 0.01:
            bad.append(i)
        prev = t.balance if t.balance is not None else (prev + t.amount if prev is not None else None)
    return {"rows": len(txns), "mismatches": bad, "opening": opening}
