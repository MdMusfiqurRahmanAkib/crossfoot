"""Checks a bookkeeper would make before posting an invoice.

Each rule reports what it expected and what it found and never changes a value. Duplicate
detection needs the other records, so it lives in store.find_duplicates.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from itertools import combinations

from .config import settings
from .extract.records import Record

ERROR, WARNING, INFO = "error", "warning", "info"

NAMES = {
    "invoice_number": "invoice number",
    "invoice_date": "invoice date",
    "supplier_name": "supplier",
    "customer_name": "customer",
    "subtotal": "subtotal",
    "tax": "tax",
    "total": "total",
    "currency": "currency",
}


@dataclass
class Issue:
    rule: str
    severity: str
    message: str
    field: str | None = None
    expected: str | None = None
    found: str | None = None
    line: int | None = None
    related_record: str | None = None


def validate(rec: Record, today: date | None = None) -> list[Issue]:
    today = today or date.today()
    return [*_missing(rec), *_uncertain(rec), *_dates(rec, today), *_numbers(rec), *_arithmetic(rec)]


def needs_review(issues: list[Issue]) -> bool:
    return any(i.severity != INFO for i in issues)


# ------------------------------------------------------------------ presence and certainty


def _required(rec: Record) -> dict[str, str]:
    if rec.kind == "register_row":
        # a list can only be blamed for the columns it has
        need = {
            "invoice_number": ERROR,
            "total": ERROR,
            "invoice_date": ERROR,
            "supplier_name": WARNING,
            "tax": WARNING,
            "subtotal": WARNING,
        }
        return {f: s for f, s in need.items() if f in (rec.columns or ()) or f == "invoice_number"}
    need = {"supplier_name": ERROR, "invoice_date": ERROR, "total": ERROR, "currency": WARNING, "subtotal": INFO, "tax": INFO}
    if rec.kind == "receipt":
        return {**need, "invoice_number": INFO}
    return {**need, "invoice_number": ERROR, "customer_name": WARNING}


def _missing(rec: Record) -> list[Issue]:
    out = []
    for name, severity in _required(rec).items():
        f = rec.fields[name]
        if f.value is not None:
            continue
        text = f"No {NAMES[name]} found"
        if f.guess:
            text = f"The {NAMES[name]} is unclear. Possible reading: {f.guess}"
            severity = WARNING if severity == INFO else severity
        out.append(Issue("missing_field", severity, text + ".", name, found=f.guess))
    return out


def _uncertain(rec: Record) -> list[Issue]:
    out = []
    for name, f in rec.fields.items():
        if f.value is None or f.source == "person" or f.confidence >= settings().review_threshold:
            continue
        rule = "ambiguous_date" if name == "invoice_date" and f.guess else "low_confidence"
        why = f.note or f"read with {f.confidence:.0%} confidence"
        out.append(Issue(rule, WARNING, f"Check the {NAMES[name]}: {why}.", name, expected=f.guess, found=str(f.value)))
    return out


# ------------------------------------------------------------------ plausibility


def _dates(rec: Record, today: date) -> list[Issue]:
    d = rec.value("invoice_date")
    if d is None:
        return []
    if d > today + timedelta(days=1):
        return [Issue("future_date", ERROR, f"The invoice date {d.isoformat()} is in the future.", "invoice_date", found=d.isoformat())]
    if d < today - timedelta(days=3653):
        return [
            Issue("old_date", INFO, f"The invoice date {d.isoformat()} is more than ten years ago.", "invoice_date", found=d.isoformat())
        ]
    return []


def _numbers(rec: Record) -> list[Issue]:
    out = []
    sub, tax, total = (rec.value(f) for f in ("subtotal", "tax", "total"))
    if total is not None and total < 0 and rec.kind not in ("credit_note", "register_row"):
        out.append(
            Issue("negative_amount", WARNING, "The total is negative but this is not marked as a credit note.", "total", found=str(total))
        )
    if total == 0:
        out.append(Issue("zero_total", WARNING, "The total is zero.", "total", found=str(total)))
    if sub and tax and sub > 0 and not 0 <= tax / sub <= Decimal("0.40"):
        out.append(Issue("tax_rate", WARNING, f"Tax is {tax / sub:.0%} of the subtotal, which is unusual.", "tax", found=str(tax)))
    return out


# ------------------------------------------------------------------ arithmetic


def _tolerance(rec: Record) -> Decimal:
    # each rounded line can be off by half a cent
    return Decimal(str(settings().amount_tolerance)) + Decimal("0.005") * len(rec.items)


def _arithmetic(rec: Record) -> list[Issue]:
    out = []
    sub, tax, total = (rec.value(f) for f in ("subtotal", "tax", "total"))
    tol = Decimal(str(settings().amount_tolerance))

    for n, it in enumerate(rec.items, 1):
        if None in (it.quantity, it.unit_price, it.amount):
            continue
        want = it.quantity * it.unit_price
        if abs(want - it.amount) > max(tol, abs(it.quantity) * Decimal("0.005")):
            out.append(
                Issue("line_arithmetic", WARNING, f"Line {n}: {it.quantity:f} x {it.unit_price:f} is {want:,.2f}, the document says {it.amount:,.2f}.",
                      "items", f"{want:.2f}", f"{it.amount:f}", n)
            )  # fmt: skip

    priced = [it.amount for it in rec.items if it.amount is not None]
    if priced and (sub is not None or total is not None):
        lines = sum(priced)
        discount, shipping = abs(rec.extras.get("discount", Decimal(0))), rec.extras.get("shipping", Decimal(0))
        targets = [v for v in (sub, total) if v is not None]
        # a subtotal may be struck before or after the discount and freight lines
        allowed = {t + d - s for t in targets for d in (Decimal(0), discount) for s in (Decimal(0), shipping)}
        if all(abs(lines - a) > _tolerance(rec) for a in allowed):
            name = "subtotal" if sub is not None else "total"
            want = sub if sub is not None else total
            severity = WARNING if rec.kind == "receipt" else ERROR
            out.append(
                Issue("lines_mismatch", severity, f"The {len(priced)} lines add up to {lines:,.2f}, the {name} says {want:,.2f}.",
                      name, f"{lines:.2f}", f"{want:.2f}")
            )  # fmt: skip

    if None not in (sub, tax, total):
        adjust = [-abs(v) if k == "discount" else v for k, v in rec.extras.items()]
        sums = [sub + tax + sum(c) for n in range(len(adjust) + 1) for c in combinations(adjust, n)]
        if any(abs(s - total) <= tol for s in sums):
            pass
        elif tax and any(abs(sub + sum(c) - total) <= tol for n in range(len(adjust) + 1) for c in combinations(adjust, n)):
            out.append(Issue("tax_inclusive", INFO, "Prices already include tax.", "tax"))
        else:
            want = sub + tax + sum(adjust)
            parts = "Subtotal, tax and " + " and ".join(rec.extras) if rec.extras else "Subtotal and tax"
            # a register may simply have no column for freight or discount
            severity = WARNING if rec.kind == "register_row" else ERROR
            out.append(
                Issue("total_mismatch", severity, f"{parts} come to {want:,.2f}, the total says {total:,.2f}.",
                      "total", f"{want:.2f}", f"{total:.2f}")
            )  # fmt: skip
    return out
