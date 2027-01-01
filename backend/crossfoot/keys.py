"""Normalised forms of printed values, for matching and for output."""

from __future__ import annotations

import re
from decimal import Decimal

from .extract.values import fold

_LEGAL = re.compile(
    r"\b(private|pvt|pte|ltd|limited|llc|inc|incorporated|corp|corporation|co|company|gmbh|ag|kg|sdn|bhd|plc|llp|bv|nv|sarl|sas|sa|srl|spa|the)\b"
)
_LOOKALIKE = str.maketrans({"o": "0", "q": "0", "i": "1", "l": "1", "s": "5", "b": "8", "z": "2"})


def number_key(s: str | None) -> str | None:
    k = re.sub(r"[^a-z0-9]", "", fold(s or "")).lstrip("0")
    return k or None


def lookalike_key(s: str | None) -> str:
    """number_key with characters that OCR mixes up folded together."""
    return (number_key(s) or "").translate(_LOOKALIKE)


def supplier_key(s: str | None) -> str | None:
    t = re.sub(r"[^a-z0-9 ]", " ", fold(s or "").replace(".", ""))
    k = re.sub(r"\s+", "", _LEGAL.sub(" ", t))
    return k or re.sub(r"\s+", "", t) or None


def plain(v: Decimal) -> str:
    """Two decimals at least, more only when the document had more."""
    v = v.normalize()
    return f"{v:.2f}" if -v.as_tuple().exponent < 2 else format(v, "f")
