"""Claude API usage: statement extraction for unfamiliar layouts, categorizing unknown
counterparties, and the monthly insight summary."""

import base64
import json

import anthropic

from . import secrets
from .importers.base import ParsedStatement, RawTxn, parse_date

FALLBACK_KW = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}


class LLMUnavailable(Exception):
    pass


def _client() -> anthropic.Anthropic:
    key = secrets.anthropic_api_key()
    try:
        return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()
    except anthropic.AnthropicError as e:
        raise LLMUnavailable("Anthropic API key missing. Add it in Settings.") from e


def _model() -> str:
    from .db import connect, get_setting
    conn = connect()
    try:
        return get_setting(conn, "llm_model") or "claude-opus-5-5"
    finally:
        conn.close()


def _json_call(system: str, content, schema: dict, effort: str, max_tokens: int) -> dict:
    """Structured-output request, streamed so long statements don't hit HTTP timeouts.
    Uses server-side refusal fallbacks where the account supports them."""
    client = _client()
    kw = dict(
        model=_model(),
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": content}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    )
    try:
        try:
            with client.beta.messages.stream(**kw, **FALLBACK_KW) as stream:
                msg = stream.get_final_message()
        except anthropic.BadRequestError as e:
            if "fallback" not in str(e).lower():
                raise
            with client.beta.messages.stream(**kw) as stream:
                msg = stream.get_final_message()
    except anthropic.AuthenticationError as e:
        raise LLMUnavailable("Anthropic API key missing or invalid. Add it in Settings.") from e
    except anthropic.APIConnectionError as e:
        raise LLMUnavailable("Could not reach the Anthropic API.") from e
    except TypeError as e:  # no credentials configured at all
        raise LLMUnavailable("Anthropic API key missing. Add it in Settings.") from e
    if msg.stop_reason == "refusal":
        raise LLMUnavailable("Claude declined this request.")
    if msg.stop_reason == "max_tokens":
        raise LLMUnavailable("Response was cut off (statement too long). Try splitting the file.")
    text = next(b.text for b in msg.content if b.type == "text")
    return json.loads(text)


NULLABLE_NUM = {"type": ["number", "null"]}
NULLABLE_STR = {"type": ["string", "null"]}

STATEMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "institution": {"type": "string", "description": "Lowercase bank short name, e.g. hsbc, kotak, yes, hdfc"},
        "account_type": {"type": "string", "enum": ["savings", "credit_card", "other"]},
        "number_hint": NULLABLE_STR,
        "period_start": NULLABLE_STR,
        "period_end": NULLABLE_STR,
        "closing_balance": NULLABLE_NUM,
        "total_due": NULLABLE_NUM,
        "transactions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "date": {"type": "string"},
                    "description": {"type": "string"},
                    "amount": {"type": "number"},
                    "direction": {"type": "string", "enum": ["debit", "credit"]},
                    "balance": NULLABLE_NUM,
                    "fx_amount": NULLABLE_NUM,
                    "fx_currency": NULLABLE_STR,
                },
                "required": ["date", "description", "amount", "direction", "balance", "fx_amount", "fx_currency"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["institution", "account_type", "number_hint", "period_start", "period_end",
                 "closing_balance", "total_due", "transactions"],
    "additionalProperties": False,
}

STATEMENT_SYSTEM = """You extract transactions from Indian bank and credit card statements.
Return every transaction row exactly once, in statement order. Rules:
- date as YYYY-MM-DD (statements use day-first dates).
- description: the full narration text as printed, joined onto one line.
- amount: positive number in INR. direction: "debit" for money out of the account (card purchases,
  fees, withdrawals), "credit" for money in (deposits, card payments received, refunds, cashback).
- For card purchases in foreign currency also fill fx_amount and fx_currency when printed.
- Skip opening/closing balance rows, reward point summaries and totals.
- number_hint: last 4 digits of the account or card number if printed, else null.
- closing_balance for bank accounts; total_due (Total Amount Due) for credit cards."""


def extract_statement(pdf_bytes: bytes, filename: str) -> ParsedStatement:
    content = [
        {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                         "data": base64.b64encode(pdf_bytes).decode()}},
        {"type": "text", "text": f"File name: {filename}. Extract the statement."},
    ]
    data = _json_call(STATEMENT_SYSTEM, content, STATEMENT_SCHEMA, effort="medium", max_tokens=64000)
    txns = []
    for t in data["transactions"]:
        d = parse_date(t["date"])
        if not d or not t["amount"]:
            continue
        sign = -1 if t["direction"] == "debit" else 1
        txns.append(RawTxn(date=d, description=t["description"], amount=round(sign * abs(t["amount"]), 2),
                           balance=t["balance"], fx_amount=t["fx_amount"], fx_currency=t["fx_currency"]))
    return ParsedStatement(
        institution=(data["institution"] or "").lower() or None,
        account_type=data["account_type"] if data["account_type"] != "other" else "savings",
        parser="claude",
        txns=txns,
        number_hint=data["number_hint"],
        period_start=parse_date(data["period_start"]) or (min(t.date for t in txns) if txns else None),
        period_end=parse_date(data["period_end"]) or (max(t.date for t in txns) if txns else None),
        closing_balance=data["closing_balance"],
        total_due=data["total_due"],
    )


CATEGORIZE_SYSTEM = """You categorize counterparties from an Indian user's bank and card statements.
For each counterparty pick the single best category from the allowed list. Hints:
- UPI payments to an individual's name (e.g. "RAHUL SHARMA") are usually person-to-person: set
  is_person=true and category "People & P2P", unless the samples show it is a shop.
- Payment gateways (Razorpay, PayU, Cashfree, BillDesk) hide the real merchant; use the
  description samples, else "Uncategorized" with low confidence.
- Credits from a merchant are usually refunds: use the merchant's spending category.
- confidence is 0-1; use below 0.6 when you are guessing."""


def categorize(items: list[dict], categories: list[str]) -> list[dict]:
    schema = {
        "type": "object",
        "properties": {
            "results": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "counterparty": {"type": "string"},
                        "category": {"type": "string", "enum": categories},
                        "is_person": {"type": "boolean"},
                        "confidence": {"type": "number"},
                    },
                    "required": ["counterparty", "category", "is_person", "confidence"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["results"],
        "additionalProperties": False,
    }
    out = []
    for i in range(0, len(items), 60):
        batch = items[i:i + 60]
        text = "Categorize these counterparties:\n" + json.dumps(batch, ensure_ascii=False, indent=1)
        data = _json_call(CATEGORIZE_SYSTEM, text, schema, effort="low", max_tokens=16000)
        out.extend(data["results"])
    return out


INSIGHT_SYSTEM = """You are a concise personal finance analyst for an Indian user (amounts in INR).
Given one month's aggregates, write 4-6 short bullet points: what changed versus previous months,
where the money went, subscriptions or fees worth reviewing, and one practical suggestion.
Use plain language and ₹ amounts. No preamble, no headings, no disclaimers."""


def monthly_insights(aggregates: dict) -> str:
    client = _client()
    kw = dict(
        model=_model(), max_tokens=4000, system=INSIGHT_SYSTEM,
        messages=[{"role": "user", "content": json.dumps(aggregates, ensure_ascii=False, default=str)}],
        output_config={"effort": "low"},
    )
    try:
        try:
            msg = client.beta.messages.create(**kw, **FALLBACK_KW)
        except anthropic.BadRequestError as e:
            if "fallback" not in str(e).lower():
                raise
            msg = client.beta.messages.create(**kw)
    except (anthropic.AuthenticationError, TypeError) as e:
        raise LLMUnavailable("Anthropic API key missing or invalid. Add it in Settings.") from e
    except anthropic.APIConnectionError as e:
        raise LLMUnavailable("Could not reach the Anthropic API.") from e
    if msg.stop_reason == "refusal":
        raise LLMUnavailable("Claude declined this request.")
    return "".join(b.text for b in msg.content if b.type == "text").strip()
