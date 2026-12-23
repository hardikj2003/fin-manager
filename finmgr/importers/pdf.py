"""PDF statements: unlock with Keychain passwords, try table and line parsers, and fall
back to Claude for layouts the local parsers can't read."""

import io
import re

from .. import secrets
from .base import NeedsPassword, ParsedStatement, RawTxn, detect_account_type, detect_institution, parse_amount, parse_date
from .tabular import parse_table


def unlock(data: bytes, institution_hint: str | None, password: str | None = None) -> tuple[bytes, str | None]:
    """Return decrypted PDF bytes (unchanged if not encrypted) and the password used."""
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(io.BytesIO(data))
    if not reader.is_encrypted:
        return data, None
    candidates = [password] if password else []
    candidates += secrets.pdf_password_candidates(institution_hint)
    for pw in candidates:
        if not pw:
            continue
        try:
            r = PdfReader(io.BytesIO(data))
            if r.decrypt(pw):
                w = PdfWriter()
                for p in r.pages:
                    w.add_page(p)
                buf = io.BytesIO()
                w.write(buf)
                return buf.getvalue(), pw
        except Exception:
            continue
    raise NeedsPassword("PDF is password protected and no stored password worked")


def extract_text_and_tables(data: bytes) -> tuple[str, list[list]]:
    import pdfplumber

    text_parts, table_rows = [], []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            text_parts.append(page.extract_text() or "")
            for t in page.extract_tables() or []:
                table_rows.extend([[c if c is not None else "" for c in row] for row in t])
    return "\n".join(text_parts), table_rows


# A line that starts with a date and ends with an amount (optionally Cr/Dr), e.g.
#   12/10/2026 ANTHROPIC SAN FRANCISCO US 1,850.25
#   12 Oct 2026 UPI-ZEPTO MARKETPLACE 245.00 Dr
LINE_RE = re.compile(
    r"^(?P<date>\d{1,2}[/\-. ](?:\d{1,2}|[A-Za-z]{3})[/\-. ]\d{2,4})\s+"
    r"(?:(?:\d{1,2}[/\-. ](?:\d{1,2}|[A-Za-z]{3})[/\-. ]\d{2,4})\s+)?"   # optional value date
    r"(?P<desc>.+?)\s+"
    r"(?P<amt>[\d,]+\.\d{2})\s*(?P<drcr>Cr|CR|Dr|DR|C|D)?"
    r"(?:\s+(?P<bal>[\d,]+\.\d{2})\s*(?:Cr|CR|Dr|DR)?)?\s*$"
)
FX_RE = re.compile(r"\b(USD|EUR|GBP|SGD|AED|AUD|CAD|JPY)\s*([\d,]+\.\d{2})\b")


def parse_lines(text: str, is_card: bool) -> list[RawTxn]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        m = LINE_RE.match(line)
        if not m:
            continue
        d = parse_date(m.group("date"))
        amt = parse_amount(m.group("amt"))
        if not d or not amt:
            continue
        drcr = (m.group("drcr") or "").upper()
        if drcr.startswith("C"):
            sign = 1
        elif drcr.startswith("D"):
            sign = -1
        else:
            sign = -1 if is_card else 0
        if sign == 0:
            continue  # bank statement lines without Dr/Cr are ambiguous; let the table/LLM path handle them
        desc = m.group("desc").strip()
        fx = FX_RE.search(desc)
        out.append(RawTxn(
            date=d, description=desc, amount=sign * amt,
            balance=parse_amount(m.group("bal")) if m.group("bal") else None,
            fx_amount=parse_amount(fx.group(2)) if fx else None,
            fx_currency=fx.group(1) if fx else None,
        ))
    return out


def _card_summary(text: str) -> dict:
    t = text.upper()
    out = {}
    for key, pats in {
        "total_due": [r"TOTAL (?:AMOUNT )?DUE[^\d]{0,30}([\d,]+\.\d{2})", r"TOTAL OUTSTANDING[^\d]{0,30}([\d,]+\.\d{2})"],
    }.items():
        for p in pats:
            m = re.search(p, t)
            if m:
                out[key] = parse_amount(m.group(1))
                break
    m = re.search(r"(?:CARD (?:NO|NUMBER)[^\dX]{0,10})([\dX* ]{12,25})", t)
    if m:
        digits = re.sub(r"[^\d]", "", m.group(1))
        out["number_hint"] = digits[-4:] if len(digits) >= 4 else None
    return out


def parse_pdf(data: bytes, filename: str, password: str | None, llm_enabled: bool) -> ParsedStatement:
    inst_hint = detect_institution(filename)
    plain, _ = unlock(data, inst_hint, password)
    text, table_rows = extract_text_and_tables(plain)
    if len(text.strip()) < 50:
        # image-only PDF (scanned, or HSBC's tiled e-statements): OCR it offline first
        from . import ocr
        try:
            st = ocr.parse_pages(ocr.run_ocr(plain), filename)
        except ocr.OCRUnavailable:
            st = None
        if st:
            return st
        if llm_enabled:
            from .. import llm
            return llm.extract_statement(plain, filename)
        raise ValueError("This PDF is an image and the text recognised from it didn't contain a transaction "
                         "table. Download the CSV/Excel version of the statement instead.")
    header = filename + "\n" + text[:2500]
    inst = detect_institution(text, header) or inst_hint
    acct_type = detect_account_type(text, header)
    is_card = acct_type == "credit_card"

    st = parse_table(table_rows, text, "pdf_table") if table_rows else None
    if st is None or len(st.txns) < 2:
        lines = parse_lines(text, is_card)
        if lines:
            st = ParsedStatement(institution=inst, account_type=acct_type or "savings", parser="pdf_lines", txns=lines)
    if (st is None or not st.txns or not _plausible(st, text)) and llm_enabled:
        from .. import llm
        return llm.extract_statement(plain, filename)
    if st is None or not st.txns:
        raise ValueError("Could not read transactions from this PDF layout. Download the CSV/Excel version "
                         "of the statement instead, or share a sample so a dedicated parser can be added.")
    st.institution = st.institution or inst
    st.account_type = acct_type or st.account_type
    if is_card:
        summ = _card_summary(text)
        st.total_due = summ.get("total_due")
        st.number_hint = summ.get("number_hint") or st.number_hint
    st.period_start = min(t.date for t in st.txns)
    st.period_end = max(t.date for t in st.txns)
    return st


def _plausible(st: ParsedStatement, text: str) -> bool:
    """Reject local parses that clearly missed rows: compare against amount-looking
    lines in the text."""
    candidate_lines = sum(1 for l in text.splitlines()
                          if re.match(r"^\s*\d{1,2}[/\-. ](?:\d{1,2}|[A-Za-z]{3})[/\-. ]\d{2,4}\b", l)
                          and re.search(r"\d\.\d{2}\b", l))
    return len(st.txns) >= max(1, int(candidate_lines * 0.8))
