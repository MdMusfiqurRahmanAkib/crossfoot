"""Find where one invoice stops and the next begins inside a long file.

A scanner feeder or an ERP export produces a single PDF with hundreds of invoices. Treating that
as one document would be wrong in every field, so pages are grouped before anything is extracted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..layout import Page
from . import labels
from .candidates import Context
from .ranker import ranker

MARKER = re.compile(r"(?:page|seite|pagina|pg\.?)\s*:?\s*(\d{1,4})\s*(?:of|/|von|sur|van|de)\s*(\d{1,4})", re.I)
TITLE = re.compile(r"\b(invoice|rechnung|facture|factuur|factura|fattura|receipt|credit note|cash bill|bill)\b", re.I)


@dataclass
class PageFacts:
    number: str | None
    has_date: bool
    has_total: bool
    titled: bool
    marker: tuple[int, int] | None


def facts(page: Page) -> PageFacts:
    ctx = Context([page])
    number = ranker().pick("invoice_number", ctx.ids)
    day = ranker().pick("invoice_date", ctx.dates)
    total = ranker().pick("total", ctx.amounts)
    top = [ln.text for ln in page.lines[: max(12, len(page.lines) // 3)]]
    marks = [m for ln in page.lines for m in MARKER.finditer(ln.text)]
    return PageFacts(
        number=re.sub(r"\W", "", str(number.candidate.value)).lower() if number and number.score >= 0.5 else None,
        has_date=bool(day and day.score >= 0.5),
        has_total=bool(total and total.score >= 0.5),
        titled=any(TITLE.search(t) and len(labels.tokens(t)) <= 6 for t in top),
        marker=(int(marks[0][1]), int(marks[0][2])) if marks else None,
    )


def split(pages: list[Page]) -> list[list[Page]]:
    groups: list[list[Page]] = []
    number, closed = None, False  # of the invoice being built; closed once its total was seen
    for page in pages:
        f = facts(page)
        if not groups:
            new = True
        elif f.marker and f.marker[1] > 1:
            new = f.marker[0] == 1
        elif f.number and number:
            new = f.number != number
        elif f.number:
            new = closed
        else:
            new = closed and f.has_total and (f.has_date or f.titled)
        if new:
            groups.append([])
            number, closed = None, False
        groups[-1].append(page)
        number = number or f.number
        closed = closed or f.has_total
    return groups
