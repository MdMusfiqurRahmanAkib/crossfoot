"""Pages in, structured records out."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from ..config import settings
from ..layout import Page
from . import labels, llm
from .candidates import FIELD_TYPE, Context
from .ranker import Choice, ranker
from .segment import split
from .tables import line_items, page_register, register_header
from .values import CODES, day_first_evidence, decimal_mark, find_currency, find_dates, parse_amount

log = logging.getLogger(__name__)

FIELDS = (*FIELD_TYPE, "currency")


@dataclass
class Field:
    value: object = None
    confidence: float = 0.0
    raw: str | None = None
    page: int | None = None
    box: tuple | None = None
    cell: list[int] | None = None  # row and column, spreadsheets only
    source: str = "none"  # ranker | model | both | cell | person
    note: str | None = None
    guess: str | None = None  # something we saw but were not sure enough to publish

    def dump(self) -> dict:
        d = {k: getattr(self, k) for k in ("confidence", "raw", "page", "cell", "source", "note", "guess")}
        d["confidence"] = round(self.confidence, 3)
        d["box"] = [round(v, 1) for v in self.box] if self.box else None
        return d


@dataclass
class LineItem:
    description: str
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None
    page: int | None = None
    box: tuple | None = None


@dataclass
class Record:
    kind: str  # invoice | receipt | credit_note | register_row
    page_from: int
    page_to: int
    fields: dict[str, Field]
    items: list[LineItem] = field(default_factory=list)
    extras: dict[str, Decimal] = field(default_factory=dict)  # discount, shipping, rounding
    notes: list[str] = field(default_factory=list)
    columns: set[str] | None = None  # registers only: the fields this list has a column for

    def value(self, name: str):
        return self.fields[name].value


def extract_pages(pages: list[Page]) -> list[Record]:
    """Everything a PDF, scan, or non-tabular sheet holds."""
    usable = [p for p in pages if p.words]
    if not usable:
        return []
    statement = _statement_rows(usable)
    if statement:
        return statement
    out = []
    for group in split(usable):
        rec = extract_record(group)
        if rec:
            out.append(rec)
    return out


def extract_record(pages: list[Page]) -> Record | None:
    ctx = Context(pages)
    kind = _kind(ctx)
    rec = Record(kind, pages[0].number, pages[-1].number, {f: Field() for f in FIELDS})

    r = ranker()
    picks: dict[str, Choice | None] = {
        "invoice_number": r.pick("invoice_number", ctx.ids),
        "invoice_date": r.pick("invoice_date", ctx.dates),
        "supplier_name": r.pick("supplier_name", ctx.names),
        "customer_name": r.pick("customer_name", ctx.names),
        **r.pick_amounts(ctx),
    }
    a, b = picks["supplier_name"], picks["customer_name"]
    if a and b and a.candidate.value == b.candidate.value:
        weaker = "customer_name" if a.score >= b.score else "supplier_name"
        picks[weaker] = None
    for name, choice in picks.items():
        if choice:
            rec.fields[name] = _publish(choice)
    _settle_date(ctx, rec)
    rec.fields["currency"] = _currency(ctx)
    rec.items = [LineItem(i.description, i.quantity, i.unit_price, i.amount, i.page, i.box) for i in line_items(ctx)]
    rec.extras = _extras(ctx)

    nothing = all(rec.value(f) is None for f in ("total", "invoice_number", "subtotal"))
    if nothing and not rec.items:
        return None
    if llm.enabled() and (settings().llm_mode == "always" or _wants_help(rec)):
        _second_opinion(rec, pages)
    return rec


def _publish(choice: Choice) -> Field:
    c = choice.candidate
    if choice.confidence < 0.05:
        return Field()  # the best of a bad lot is not worth showing anyone
    if choice.confidence < settings().accept_threshold:
        return Field(confidence=choice.confidence, page=c.page, box=c.box, source="ranker", guess=c.raw,
                     note="not sure enough to fill in")  # fmt: skip
    return Field(c.value, choice.confidence, c.raw, c.page, c.box, source="ranker")


def _settle_date(ctx: Context, rec: Record) -> None:
    f = rec.fields["invoice_date"]
    if f.value is None:
        return
    c = next(c for c in ctx.dates if c.value == f.value and c.raw == f.raw)
    if c.alternative:
        f.confidence = min(f.confidence, 0.55)
        f.note = f"day and month could be swapped, {c.alternative.isoformat()} is also possible"
        f.guess = c.alternative.isoformat()


def _currency(ctx: Context) -> Field:
    if ctx.currency:
        return Field(ctx.currency, ctx.currency_conf, ctx.currency_raw, ctx.pages[0].number, source="ranker")
    if ctx.currency_raw:
        return Field(raw=ctx.currency_raw, guess="USD", source="ranker", note="a bare $ does not say which dollar")
    return Field()


def _kind(ctx: Context) -> str:
    top = " ".join(ln.text for ln in ctx.pages[0].lines[:12]).lower()
    if re.search(r"credit (note|memo)|gutschrift|note de cr[eé]dit|creditnota", top):
        return "credit_note"
    first = ctx.pages[0]
    cues = len(re.findall(r"\b(cash|change|tendered|cashier|receipt|thank you|approval code|member)\b", ctx.folded))
    narrow = first.height > 1.6 * first.width and len(ctx.pages) == 1
    return "receipt" if cues >= 3 or (cues >= 1 and narrow) else "invoice"


def _extras(ctx: Context) -> dict[str, Decimal]:
    """Printed adjustments between subtotal and total. Needed only so the arithmetic check is fair."""
    out: dict[str, Decimal] = {}
    names = labels.NAMES
    for c in ctx.amounts:
        n = len(names)
        left, above = dict(zip(names, c.features[:n])), dict(zip(names, c.features[n : 2 * n]))
        up, left_cell = c.features[2 * n], c.features[2 * n + 2]
        if up == 1 and left_cell != 1:
            left = above  # label printed over the figure, with nothing or another figure beside it
        if left["quantity"] > 0.5 or c.features[-10]:  # a plain integer such as "5 items"
            continue
        for k in ("discount", "shipping", "rounding"):
            if left[k] >= 0.45 and left[k] >= max(left["total"], left["subtotal"], left["tax"]):
                out[k] = c.value
    return {k: v for k, v in out.items() if v}


def _wants_help(rec: Record) -> bool:
    need = ["supplier_name", "invoice_date", "total", "currency"]
    if rec.kind != "receipt":
        need += ["invoice_number", "customer_name"]
    if any(rec.fields[f].value is None or rec.fields[f].confidence < settings().review_threshold for f in need):
        return True
    s, t, tot = (rec.value(f) for f in ("subtotal", "tax", "total"))
    return None not in (s, t, tot) and abs(s + t + sum(rec.extras.values()) - tot) > settings().amount_tolerance


MODEL_ONLY_CONFIDENCE = 0.70  # below the review threshold on purpose, a person confirms it


def _second_opinion(rec: Record, pages: list[Page]) -> None:
    try:
        answer = llm.ask(pages)
        found, items, rejected = llm.ground(answer, pages)
    except llm.LlmError as e:
        log.warning("model step skipped: %s", e)
        rec.notes.append("the language model was unavailable, result is from the built-in extractor only")
        return
    if rejected:
        rec.notes.append("model answers discarded: " + "; ".join(rejected))
    merge(rec, found)
    if not rec.items and items:
        rec.items = [LineItem(**i) for i in items]


def merge(rec: Record, found: dict[str, llm.Grounded]) -> None:
    for name, g in found.items():
        f = rec.fields[name]
        if f.value is None:
            # "both" needs two independent readings; a withheld guess that the model repeats is one and a half
            agrees = f.guess is not None and _same_text(f.guess, g.raw) and name != "currency"
            conf = max(MODEL_ONLY_CONFIDENCE, f.confidence) if not agrees else settings().review_threshold
            rec.fields[name] = Field(g.value, conf, g.raw, g.page, g.box, source="model")
        elif _equal(f.value, g.value):
            f.confidence, f.source = max(f.confidence, 0.97), "both"
            if name == "invoice_date":
                f.note = f.guess = None
        else:
            f.confidence = min(f.confidence, 0.6)
            f.guess = str(g.value)
            f.note = f"two readings disagree, the other one is {g.value}"


def _equal(a, b) -> bool:
    if isinstance(a, str):
        return re.sub(r"\W", "", a).lower() == re.sub(r"\W", "", str(b)).lower()
    return a == b


def _same_text(a: str, b: str) -> bool:
    x, y = (re.sub(r"\W", "", s).lower() for s in (a, b))
    return bool(x) and (x in y or y in x)


# ------------------------------------------------------------------ lists of invoices


def _statement_rows(pages: list[Page]) -> list[Record]:
    ctx = Context(pages)
    rows = page_register(ctx)
    if len(rows) < 2 or len({r.values["invoice_number"] for r in rows}) < 2:
        return []
    cols = set().union(*(r.values for r in rows))
    out = []
    for r in rows:
        rec = _row_record({k: v for k, v in r.values.items()}, cols, ctx.mark, ctx.day_first, ctx.day_first_basis, 0.93)
        if rec is None:
            continue
        rec.page_from = rec.page_to = r.page
        for k, b in r.boxes.items():
            if k in rec.fields:
                rec.fields[k].page, rec.fields[k].box = r.page, b
        if rec.value("currency") is None and ctx.currency:
            rec.fields["currency"] = _currency(ctx)
        out.append(rec)
    return out


def extract_sheet(rows: list[list], page_of) -> list[Record] | None:
    """Records from a sheet that lists invoices, or None when it does not look like one.

    page_of maps an absolute row index to (page number, row within that page).
    """
    head = None
    for i, row in enumerate(rows[:40]):
        cells = ["" if c is None else str(c) for c in row]
        if any(isinstance(c, Decimal | date) for c in row):
            continue
        mapped = register_header(cells)
        if mapped:
            head = (i, mapped, cells)
            break
    if head is None:
        return None
    at, cols, titles = head
    body = rows[at + 1 :]

    def column(name):
        return [r[i] for i, n in cols.items() if n == name for r in body if r[i] is not None]

    words = [str(v) for n in ("total", "subtotal", "tax", "line_amount", "unit_price") for v in column(n) if isinstance(v, str)]
    mark = decimal_mark(words)
    code, raw, conf = find_currency(titles + [str(c) for r in rows[:at] for c in r if c is not None] + words[:50])
    day_first, basis = day_first_evidence([str(v) for v in column("invoice_date") if isinstance(v, str)], code)

    out: list[Record] = []
    by_number: dict[str, Record] = {}
    last: Record | None = None
    for k, row in enumerate(body):
        vals = {n: row[i] for i, n in cols.items()}
        page, line = page_of(at + 1 + k)
        number = vals.get("invoice_number")
        item = _sheet_item(vals, mark)
        if number is None:
            # merged cells leave the number only on the first line of each invoice
            if item and last is not None and vals.get("total") is None:
                last.items.append(item)
            continue
        if re.fullmatch(r"(grand |sub ?)?total.*", str(number).strip().lower()):
            continue
        key = str(number).strip().lower()
        if item and key in by_number:
            by_number[key].items.append(item)
            continue
        rec = _row_record(vals, set(cols.values()), mark, day_first, basis, 0.99)
        if rec is None:
            continue
        if rec.value("currency") is None:
            if code:
                rec.fields["currency"] = Field(code, conf, raw, page, source="cell")
            elif raw:
                rec.fields["currency"] = Field(raw=raw, guess="USD", note="a bare $ does not say which dollar")
        for i, n in cols.items():
            if n in rec.fields:
                rec.fields[n].page, rec.fields[n].cell = page, [line, i]
        rec.page_from = rec.page_to = page
        if item:
            rec.items.append(item)
        by_number[key] = last = rec
        out.append(rec)
    return out or None


def _sheet_item(vals: dict, mark: str) -> LineItem | None:
    if not {"line_amount", "unit_price", "quantity"} & vals.keys():
        return None
    q, p, a = (_amount(vals.get(k), mark) for k in ("quantity", "unit_price", "line_amount"))
    if q is None and p is None and a is None:
        return None
    return LineItem(str(vals.get("description") or ""), q, p, a)


def _amount(v, mark) -> Decimal | None:
    return v if isinstance(v, Decimal) else parse_amount(v, mark) if isinstance(v, str) else None


def _row_record(vals: dict, cols: set[str], mark, day_first, basis, conf) -> Record | None:
    number = vals.get("invoice_number")
    if number is None or not str(number).strip():
        return None
    rec = Record("register_row", 1, 1, {f: Field() for f in FIELDS}, columns=cols & set(FIELDS))
    text = format(number, "f") if isinstance(number, Decimal) else str(number).strip()
    rec.fields["invoice_number"] = Field(text, conf, text, source="cell")
    for name in ("supplier_name", "customer_name"):
        if vals.get(name) is not None:
            rec.fields[name] = Field(str(vals[name]).strip(), conf, str(vals[name]), source="cell")
    for name in ("subtotal", "tax", "total"):
        v = vals.get(name)
        if v is None:
            continue
        a = _amount(v, mark)
        rec.fields[name] = (
            Field(a, conf, str(v), source="cell") if a is not None else Field(raw=str(v), guess=str(v), source="cell", note="not a number")
        )
    d = vals.get("invoice_date")
    if isinstance(d, date):
        rec.fields["invoice_date"] = Field(d, conf, d.isoformat(), source="cell")
    elif d is not None:
        found = find_dates(str(d), day_first)
        if found:
            f = Field(found[0].value, conf, str(d), source="cell")
            if found[0].other and basis == "none":
                f.confidence = 0.55
                f.guess = found[0].other.isoformat()
                f.note = f"day and month could be swapped, {f.guess} is also possible"
            rec.fields["invoice_date"] = f
        else:
            rec.fields["invoice_date"] = Field(raw=str(d), guess=str(d), source="cell", note="not a date")
    c = vals.get("currency")
    if c is not None:
        code = str(c).strip().upper()
        code = code if code in CODES else find_currency([str(c)])[0]
        rec.fields["currency"] = Field(code, conf if code else 0, str(c), source="cell")
    return rec
