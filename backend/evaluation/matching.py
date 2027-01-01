"""When does an extracted value count as correct? One definition, used for training and scoring."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from rapidfuzz import fuzz

from crossfoot.extract.values import fold


def squash(s) -> str:
    return re.sub(r"[^a-z0-9]", "", fold(str(s)))


def same(field: str, got, want) -> bool:
    if got is None or want is None:
        return got is None and want is None
    if field in ("subtotal", "tax", "total", "amount", "quantity", "unit_price"):
        try:
            return abs(Decimal(str(got)) - Decimal(str(want))) < Decimal("0.005")
        except InvalidOperation:
            return False
    if field in ("invoice_date", "currency"):
        return str(got) == str(want)
    if field == "invoice_number":
        return squash(got) == squash(want)
    # names: case, punctuation and a stray OCR character are forgiven, a different company is not
    a, b = squash(got), squash(want)
    return bool(a) and (a == b or fuzz.ratio(a, b) >= 90)
