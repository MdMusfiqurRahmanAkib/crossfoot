"""The optional language model step, and the check that keeps it honest.

A model is good at the layouts the ranker has never met and bad at admitting that a field is not
there. So it has to quote its source for every value, and ground() throws away whatever cannot be
found in the document text. What survives was read, not imagined.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

import httpx
from rapidfuzz import fuzz

from ..config import settings
from ..layout import Page
from .candidates import FIELD_TYPE
from .values import AMOUNT, CODES, decimal_mark, find_currency, find_dates, fold, match_amount

log = logging.getLogger(__name__)
PROMPT_VERSION = "extract_v1"
PROMPT = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.txt").read_text(encoding="utf-8")

_FIELD = {
    "type": "object",
    "properties": {
        "value": {"type": ["string", "null"]},
        "quote": {"type": ["string", "null"]},
        "line": {"type": ["string", "null"]},
        "note": {"type": ["string", "null"]},
    },
    "required": ["value", "quote"],
}
SCHEMA = {
    "type": "object",
    "properties": {
        **{f: _FIELD for f in (*FIELD_TYPE, "currency")},
        "line_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "description": {"type": "string"},
                    "quantity": {"type": ["string", "null"]},
                    "unit_price": {"type": ["string", "null"]},
                    "amount": {"type": ["string", "null"]},
                    "line": {"type": "string"},
                },
                "required": ["description", "amount", "line"],
            },
        },
    },
    "required": [*FIELD_TYPE, "currency", "line_items"],
}


class LlmError(Exception):
    pass


@dataclass
class Grounded:
    value: object
    raw: str
    page: int
    box: tuple[float, float, float, float]


def enabled() -> bool:
    s = settings()
    return s.llm_mode != "off" and bool(s.llm_api_key or (s.llm_provider == "openai" and s.llm_base_url))


def render(pages: list[Page]) -> str:
    """Number the lines so the model can cite them. Long documents keep their start and end,
    which is where every header field and every total lives."""
    rows = [f"p{p.number}.{ln.index + 1}| " + "   ".join(c.text for c in ln.cells) for p in pages for ln in p.lines]
    limit = settings().llm_max_chars
    if sum(len(r) + 1 for r in rows) <= limit:
        return "\n".join(rows)
    head, tail, used, i, j = [], [], 0, 0, len(rows) - 1
    while i <= j:
        r = rows[i] if len(head) <= len(tail) else rows[j]
        if used + len(r) > limit:
            break
        used += len(r) + 1
        if len(head) <= len(tail):
            head.append(r)
            i += 1
        else:
            tail.append(r)
            j -= 1
    return "\n".join([*head, f"[{j - i + 1} lines left out]", *reversed(tail)])


def ask(pages: list[Page], client: httpx.Client | None = None) -> dict:
    """One call, one JSON object. Raises LlmError, which callers treat as 'no help available'."""
    s = settings()
    user = f"<document>\n{render(pages)}\n</document>"
    own = client is None
    client = client or httpx.Client(timeout=s.llm_timeout_seconds)
    try:
        if s.llm_provider == "anthropic":
            r = client.post(
                (s.llm_base_url or "https://api.anthropic.com") + "/v1/messages",
                headers={"x-api-key": s.llm_api_key, "anthropic-version": "2023-06-01"},
                json={
                    "model": s.llm_model or "claude-haiku-5-5",
                    "max_tokens": 4096,
                    "system": PROMPT,
                    "messages": [{"role": "user", "content": user}],
                    "tools": [
                        {"name": "record_invoice", "description": "Store the fields read from the document.", "input_schema": SCHEMA}
                    ],
                    "tool_choice": {"type": "tool", "name": "record_invoice"},
                },
            )
            r.raise_for_status()
            block = next((b for b in r.json()["content"] if b.get("type") == "tool_use"), None)
            if block is None:
                raise LlmError("the model answered without the structured result")
            return block["input"]

        # Anything that speaks the OpenAI chat format: OpenAI, Azure, vLLM, Ollama, LM Studio
        r = client.post(
            (s.llm_base_url or "https://api.openai.com/v1").rstrip("/") + "/chat/completions",
            headers={"Authorization": f"Bearer {s.llm_api_key or 'none'}"},
            json={
                "model": s.llm_model,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": PROMPT + "\nReply with one JSON object matching this schema:\n" + json.dumps(SCHEMA)},
                    {"role": "user", "content": user},
                ],
            },
        )
        r.raise_for_status()
        return json.loads(r.json()["choices"][0]["message"]["content"])
    except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as e:
        raise LlmError(f"{type(e).__name__}: {e}") from e
    finally:
        if own:
            client.close()


def ground(answer: dict, pages: list[Page]) -> tuple[dict[str, Grounded], list[dict], list[str]]:
    """Keep only what the document backs up. Returns (fields, line items, reasons for rejection)."""
    fields: dict[str, Grounded] = {}
    rejected: list[str] = []
    mark = decimal_mark([ln.text for p in pages for ln in p.lines])
    for name in (*FIELD_TYPE, "currency"):
        entry = answer.get(name)
        if not isinstance(entry, dict) or entry.get("value") in (None, ""):
            continue
        value, quote = str(entry["value"]).strip(), str(entry.get("quote") or "")
        place = _locate(quote, pages)
        if place is None:
            rejected.append(f"{name}: the quoted text is not in the document")
            continue
        checked = _check(name, value, quote, mark)
        if checked is None:
            rejected.append(f"{name}: the value does not match the quoted text")
            continue
        fields[name] = Grounded(checked, quote, *place)

    printed = {abs(v) for p in pages for ln in p.lines for m in AMOUNT.finditer(ln.text) if (v := match_amount(m, mark)) is not None}
    items = []
    for it in answer.get("line_items") or []:
        figures = {}
        for k in ("quantity", "unit_price", "amount"):
            v = _number(it.get(k))
            figures[k] = v if v is not None and abs(v) in printed else None
        place = _locate(str(it.get("description") or ""), pages)
        if figures["amount"] is None or place is None:
            rejected.append(f"line item {str(it.get('description'))[:30]!r}: not in the document")
            continue
        items.append({"description": it["description"].strip(), **figures, "page": place[0], "box": place[1]})
    return fields, items, rejected


def _check(name: str, value: str, quote: str, mark: str):
    kind = FIELD_TYPE.get(name, "currency")
    if kind == "amount":
        want = _number(value)
        seen = [match_amount(m, mark) for m in AMOUNT.finditer(quote)]
        return want if want is not None and want in seen else None
    if kind == "date":
        try:
            want = date.fromisoformat(value)
        except ValueError:
            return None
        return want if any(want in (r.value, r.other) for r in find_dates(quote)) else None
    if kind == "currency":
        code = value.upper()
        return code if code in CODES and find_currency([quote])[0] == code else None
    if kind == "id":
        return value if _inside(_tokens(value), _tokens(quote)) >= 0 else None
    return value if fuzz.partial_ratio(_squash(value), _squash(quote)) >= 90 and len(value) >= 3 else None


def _number(v) -> Decimal | None:
    try:
        return Decimal(str(v).replace(",", "")) if v not in (None, "") else None
    except InvalidOperation:
        return None


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", fold(s))


def _tokens(s: str) -> list[str]:
    """Words and whole figures. 1,234.50 stays in one piece, so "Total 1.00" cannot be found
    inside "Subtotal 100.00" the way it could if spaces and points were simply dropped."""
    return re.findall(r"[a-z0-9]+(?:[.,'][0-9]+)*", fold(s))


def _inside(part: list[str], whole: list[str]) -> int:
    """Index where part occurs as a run in whole, or -1."""
    if part:
        for i in range(len(whole) - len(part) + 1):
            if whole[i : i + len(part)] == part:
                return i
    return -1


def _locate(quote: str, pages: list[Page]) -> tuple[int, tuple] | None:
    """Find a quote on the page, ignoring case, spacing and punctuation between words.
    Returns page and box of the words that carry it."""
    want = _tokens(quote)
    if len("".join(want)) < 2:
        return None
    for p in pages:
        tokens, owner = [], []
        for ln in p.lines:
            for w in ln.words:
                for t in _tokens(w.text):
                    tokens.append(t)
                    owner.append((ln.index, w))
        at = _inside(want, tokens)
        if at >= 0:
            found = owner[at : at + len(want)]
            part = [w for line, w in found if line == found[0][0]]  # box the first line of a longer quote
            return p.number, (part[0].x0, min(w.y0 for w in part), part[-1].x1, max(w.y1 for w in part))
    return None
