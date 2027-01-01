"""Every value a field could possibly take, each with the evidence around it.

Extraction here is a choice between things printed on the page, never generation. A field that
has no acceptable candidate stays empty, so there is no path by which a made-up value can
reach the output.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from functools import cached_property
from statistics import median

from ..layout import Cell, Page
from . import labels
from .values import AMOUNT, DATE_PATTERNS, day_first_evidence, decimal_mark, find_currency, find_dates, fold, match_amount

AMOUNT_FIELDS = ("subtotal", "tax", "total")
NAME_FIELDS = ("supplier_name", "customer_name")
FIELD_TYPE = {
    "invoice_number": "id",
    "invoice_date": "date",
    "supplier_name": "name",
    "customer_name": "name",
    "subtotal": "amount",
    "tax": "amount",
    "total": "amount",
}

ID = re.compile(
    r"(?<![A-Za-z0-9])(?:(?!NO\b|NR\b|NUM\b|DATE\b|BILL\b|INV\b|PAGE\b|TEL\b|FAX\b)[A-Z]{1,5}\s(?=\d{3}))?[A-Za-z0-9]+(?:[-/._][A-Za-z0-9]+)*(?![A-Za-z0-9])"
)
SUFFIX = re.compile(
    r"\b(ltd|limited|llc|inc|corp|corporation|gmbh|ag|kg|sdn|bhd|plc|llp|pvt|pte|bv|b\.v|n\.?v|s\.?a\.?r?\.?l?|srl|spa|oy|ab|"
    r"co|company|enterprise|enterprises|trading|restaurant|store|stores|mart|services|group|holdings|industries|solutions|"
    r"supplies|traders|hardware|cafe|hotel|resort|pharmacy|supermarket|hypermarket|bakery|stationers|systems|partners|associates|sons|bros)\b\.?",
    re.I,
)
ADDRESS = re.compile(
    r"\b(street|st|road|rd|avenue|ave|lane|jalan|jln|lorong|taman|blvd|drive|suite|floor|lot|block|p\.?o\.? box|strasse|str|rue|"
    r"weg|straat|plaza|building|house|sector|zip|city|postcode|no\.?\s?\d+)\b|\b\d{4,6}\b",
    re.I,
)

_NEXT_LABEL = re.compile(r"\s+(?=[A-Za-z.]+(?:\s[A-Za-z.]+)?\s?:)")  # "Sanjay Date: 31/12" is a name, then a label
_TITLE = re.compile(r"\b(?:invoices?|receipts?|rechnung|facture|factuur|statement)\b", re.I)
LEGAL = re.compile(r"\b(?:ltd|limited|llc|inc|corp|gmbh|ag|kg|bhd|s/b|plc|llp|b\.?v|n\.?v|sarl|sas|srl|spa)\b\.?\)?$", re.I)
_CHATTER = re.compile(r"\b(?:thank|thanks|tq|welcome|please|visit|again|shopping|your|you|have a|goods sold|refund|exchange)\b", re.I)
# "AEON CO. (M) BHD (126926-H)": the company number is not part of the name
_REGISTRATION = re.compile(r"\s*(?:\(\s*(?=[^)]*\d{3})[\w\s./:-]{4,24}\)?\s*$|\b\d{5,8}\s?-\s?[A-Z]\b.*$)")
_TITLE_TAIL = re.compile(r"\s+(?:tax |sales |cash |simplified )?(?:invoice|receipt|bill)$", re.I)


@dataclass(slots=True)
class Candidate:
    value: object
    raw: str
    page: int
    line: int
    box: tuple[float, float, float, float]
    conf: float
    features: list[float] = field(default_factory=list)
    alternative: date | None = None


class Context:
    """One record's pages plus the document-wide facts the features need."""

    def __init__(self, pages: list[Page]):
        self.pages = pages
        texts = [ln.text for p in pages for ln in p.lines]
        self.mark = decimal_mark(texts)
        self.currency, self.currency_raw, self.currency_conf = find_currency(texts)
        self.day_first, self.day_first_basis = day_first_evidence(texts, self.currency, _us_letter(pages[0]))
        heights = [ln.height for p in pages for ln in p.lines]
        self.text_height = median(heights) if heights else 1.0
        self.line_count = max(1, sum(len(p.lines) for p in pages))
        self.offset = {}
        n = 0
        for p in pages:
            self.offset[p.number] = n
            n += len(p.lines)
        self.folded = fold(" ".join(texts))
        self.squashed = re.sub(r"[^a-z0-9]", "", self.folded)
        hosts = re.findall(r"(?:@|www\.|https?://)([a-z0-9-]+)", self.folded)
        self.hosts = [h.replace("-", "") for h in hosts if len(h) > 3]

    @cached_property
    def kind(self) -> str:
        top = " ".join(ln.text for ln in self.pages[0].lines[:12]).lower()
        if re.search(r"credit (note|memo)|gutschrift|note de cr[eé]dit|creditnota", top):
            return "credit_note"
        first = self.pages[0]
        cues = len(re.findall(r"\b(cash|change|tendered|cashier|receipt|thank you|approval code|member)\b", self.folded))
        narrow = first.height > 1.6 * first.width and len(self.pages) == 1
        return "receipt" if cues >= 3 or (cues >= 1 and narrow) else "invoice"

    # ------------------------------------------------------------ label evidence

    def left_labels(self, page: Page, cell: Cell, before: str) -> dict[str, float]:
        out = dict(labels.scores(before)) if before.strip() else {}
        cells = page.lines[cell.line].cells
        at = next(i for i, c in enumerate(cells) if c is cell)
        weight = 0.9 if not out else 0.45
        for c in reversed(cells[max(0, at - 3) : at]):
            for name, s in labels.scores(c.text).items():
                out[name] = max(out.get(name, 0), s * weight)
            weight *= 0.6
        return out

    def above_labels(self, page: Page, cell: Cell, x0: float, x1: float, reach: int = 14):
        """Labels in the nearest cell above that has any and overlaps horizontally."""
        slack = 0.6 * self.text_height
        for up in range(1, reach + 1):
            k = cell.line - up
            if k < 0:
                break
            best: dict[str, float] = {}
            aligned = False
            for c in page.lines[k].cells:
                if c.x0 - slack <= x1 and c.x1 + slack >= x0:
                    aligned |= abs(c.x0 - x0) < slack or abs(c.x1 - x1) < slack
                    for name, _, _, strength in labels.find(c.text):
                        best[name] = max(best.get(name, 0), strength)
            if best:
                return best, up, aligned
        return {}, reach + 1, False

    def label_features(self, page, cell, before, x0, x1) -> list[float]:
        left = self.left_labels(page, cell, before)
        above, up, aligned = self.above_labels(page, cell, x0, x1)
        return (
            [left.get(n, 0.0) for n in labels.NAMES]
            + [above.get(n, 0.0) for n in labels.NAMES]
            + [float(up), float(aligned), self.left_neighbour(page, cell, before)]
        )

    def left_neighbour(self, page: Page, cell: Cell, before: str) -> float:
        """0 nothing to the left, 1 a label, 2 another value. After a value, labels further left
        belong to that value, which is what makes totals printed side by side readable."""
        if before.strip():
            return 1.0
        cells = page.lines[cell.line].cells
        at = next(i for i, c in enumerate(cells) if c is cell)
        if at == 0:
            return 0.0
        return 2.0 if re.search(r"\d", cells[at - 1].text[-3:]) and not labels.find(cells[at - 1].text) else 1.0

    def place_features(self, page: Page, cell: Cell, box) -> list[float]:
        pos = self.offset[page.number] + cell.line
        return [
            pos / self.line_count,
            cell.line / max(1, len(page.lines)),
            box[0] / page.width,
            box[2] / page.width,
            (box[3] - box[1]) / self.text_height,
            float(page is self.pages[0]),
            float(page is self.pages[-1]),
            cell.conf,
        ]

    def cells(self):
        for p in self.pages:
            for line in p.lines:
                for c in line.cells:
                    yield p, c

    # ------------------------------------------------------------ candidates

    @cached_property
    def amounts(self) -> list[Candidate]:
        out: list[Candidate] = []
        for page, cell in self.cells():
            text = cell.text
            dates = [(m.start(), m.end()) for p in DATE_PATTERNS for m in p.finditer(text)]
            for m in AMOUNT.finditer(text):
                if any(a < m.end() and m.start() < b for a, b in dates):
                    continue
                v = match_amount(m, self.mark)
                if v is None or abs(v) >= Decimal("1e12"):
                    continue
                num = m["num"]
                plain = num.isdigit()
                if plain and (len(num) > 7 or (len(num) > 1 and num[0] == "0")):
                    continue  # phone numbers, item codes
                box = _box(cell, m.start(), m.end())
                c = Candidate(v, m.group().strip(), page.number, cell.line, box, cell.conf)
                c.features = self.label_features(page, cell, text[: m.start()], box[0], box[2])
                c.features += self.place_features(page, cell, box)
                c.features += [
                    float(bool(m["cur"] or m["cur2"])),
                    float(bool(re.search(r"[.,]\d{2}$", num))),
                    float(plain),
                    float(len(text[m.end() :].strip()) > 0),
                ]
                out.append(c)
        self._add_amount_relations(out)
        return out

    def _add_amount_relations(self, cands: list[Candidate]) -> None:
        money = [abs(c.value) for c in cands if c.features[-3]]
        counts = Counter(money)
        ranked = sorted(counts, reverse=True)
        top = ranked[0] if ranked else Decimal(1)
        present = set(ranked)
        few = ranked[:25]
        for c in cands:
            v = abs(c.value)
            rank = ranked.index(v) if v in counts else len(ranked)
            # does this figure equal the sum of two others, or form part of such a sum?
            is_sum = any((v - a) in present and 0 < a < v and v - a > 0 for a in few) if v else False
            is_part = any((a - v) in present and a > v for a in few) if v else False
            c.features += [
                math.log10(float(v) + 1),
                float(v / top) if top else 0.0,
                float(min(rank, 20)),
                float(min(counts.get(v, 0), 6)),
                float(is_sum),
                float(is_part),
                float(c.value < 0),
                float(v == 0),
            ]

    @cached_property
    def dates(self) -> list[Candidate]:
        out: list[Candidate] = []
        for page, cell in self.cells():
            for d in find_dates(cell.text, self.day_first):
                box = _box(cell, d.start, d.end)
                c = Candidate(d.value, d.raw, page.number, cell.line, box, cell.conf)
                if d.other and self.day_first_basis == "none":
                    c.alternative = d.other
                c.features = self.label_features(page, cell, cell.text[: d.start], box[0], box[2])
                c.features += self.place_features(page, cell, box)
                out.append(c)
        seen = Counter(c.value for c in out)
        for i, c in enumerate(out):
            c.features += [float(i), float(seen[c.value]), float(len(out)), float(c.value == min(seen)), float(c.value == max(seen))]
        return out

    @cached_property
    def ids(self) -> list[Candidate]:
        out: list[Candidate] = []
        for page, cell in self.cells():
            text = cell.text
            taken = [(r.start, r.end) for r in find_dates(text)]
            taken += [(m.start(), m.end()) for m in AMOUNT.finditer(text) if m["cur"] or m["cur2"]]
            for m in ID.finditer(text):
                raw = m.group()
                digits = sum(ch.isdigit() for ch in raw)
                if digits == 0 or len(raw) < 2 or len(raw) > 32:
                    continue
                if any(a < m.end() and m.start() < b for a, b in taken):
                    continue
                if re.fullmatch(r"\d{1,3}([.,]\d{3})*[.,]\d{1,2}", raw) or text[m.end() : m.end() + 2].strip().startswith("%"):
                    continue
                box = _box(cell, m.start(), m.end())
                c = Candidate(raw, raw, page.number, cell.line, box, cell.conf)
                c.features = self.label_features(page, cell, text[: m.start()], box[0], box[2])
                c.features += self.place_features(page, cell, box)
                squashed = re.sub(r"[^a-z0-9]", "", raw.lower())
                c.features += [
                    float(len(raw)),
                    digits / len(raw),
                    float(any(ch.isalpha() for ch in raw)),
                    float(bool(re.search(r"[-/]", raw))),
                    float(raw.lower().startswith(("inv", "in", "re", "fa", "vf", "bill", "cs", "si"))),
                    float(min(5, self.squashed.count(squashed))),
                    float(len(raw) == digits and digits >= 9),
                    float(text.strip() == raw),
                ]
                out.append(c)
        return out

    @cached_property
    def names(self) -> list[Candidate]:
        out: list[Candidate] = []
        for page in (self.pages[0], *([self.pages[-1]] if len(self.pages) > 1 else [])):
            n = len(page.lines)
            for line in page.lines:
                if 50 < line.index < n - 8:
                    continue
                for cell in line.cells:
                    self._name_candidates(out, page, cell)
        return out

    def _name_candidates(self, out, page: Page, cell: Cell) -> None:
        text = cell.text
        starts = [0]
        if ":" in text[:-1]:
            at = text.index(":")
            if labels.is_heading_word(text[:at]):
                starts = [at + 1]
        for start in starts:
            value = _NEXT_LABEL.split(text[start:])[0].strip(" :-|*=_,.")
            value = _REGISTRATION.sub("", value)
            value = _TITLE_TAIL.sub("", value).strip(" :-|*=_,.")
            letters = sum(ch.isalpha() for ch in value)
            if letters < 3 or letters < 0.5 * len(value.replace(" ", "")) or len(value) > 90:
                continue
            if labels.is_heading_word(value) or _TITLE.search(value) or _CHATTER.search(value) or find_dates(value):
                continue
            begin = text.index(value, start)
            box = _box(cell, begin, begin + len(value))
            c = Candidate(value, value, page.number, cell.line, box, cell.conf)
            before = text[:begin]
            c.features = self._name_features(page, cell, value, before, box)
            out.append(c)

            if cell.line < 8 and not LEGAL.search(value):
                self._wrapped_names(out, page, cell, value, before, box)

    def _wrapped_names(self, out, page: Page, cell: Cell, value: str, before: str, box) -> None:
        """A letterhead name that runs over two or three lines. Each longer version is offered as a
        candidate of its own, and the ranker decides where the name ends."""
        conf = cell.conf
        for down in (1, 2):
            if cell.line + down >= len(page.lines):
                return
            below = min(page.lines[cell.line + down].cells, key=lambda c: abs(_mid(c) - _mid(cell)))
            text = _REGISTRATION.sub("", below.text).strip(" :,")
            if abs(_mid(below) - _mid(cell)) > 0.15 * page.width or len(text) > 40 or re.search(r"\d{2}", text) or _CHATTER.search(text):
                return
            if labels.find(text) and not SUFFIX.search(text):
                return
            value = f"{value} {text}"
            box = (min(box[0], below.x0), box[1], max(box[2], below.x1), below.y1)
            conf = min(conf, below.conf)
            if SUFFIX.search(text):
                c = Candidate(value, value, page.number, cell.line, box, conf)
                c.features = self._name_features(page, cell, value, before, box)
                out.append(c)
            if LEGAL.search(text):
                return

    def _name_features(self, page, cell, value, before, box) -> list[float]:
        words = value.split()
        letters = [ch for ch in value if ch.isalpha()]
        squashed = re.sub(r"[^a-z0-9]", "", fold(value))
        core = re.sub(r"[^a-z0-9]", "", fold(SUFFIX.sub("", value)))
        below = page.lines[cell.line + 1].text if cell.line + 1 < len(page.lines) else ""
        above = page.lines[cell.line - 1].text if cell.line else ""
        host = max((_overlap(core, h) for h in self.hosts), default=0.0)
        party, dist = self._party_above(page, cell, box)
        return (
            self.label_features(page, cell, before, box[0], box[2])
            + self.place_features(page, cell, box)
            + [
                float(cell.line),
                float(len(words)),
                float(len(value)),
                float(bool(SUFFIX.search(value))),
                sum(ch.isdigit() for ch in value) / len(value),
                float("@" in value or "www" in value.lower() or "http" in value.lower()),
                float(bool(ADDRESS.search(value))),
                float(bool(ADDRESS.search(below))),
                float(bool(ADDRESS.search(above))),
                sum(ch.isupper() for ch in letters) / len(letters),
                float(value[0].isdigit()),
                host,
                float(min(4, self.squashed.count(squashed))),
                float(len(labels.find(value))),
                abs((box[0] + box[2]) / 2 / page.width - 0.5),
                *party,
                float(dist),
            ]
        )

    def _party_above(self, page, cell, box) -> tuple[list[float], int]:
        """Which block is this in? Looks up the same column for Bill To, Ship To or From."""
        kinds = ("bill_to", "ship_to", "supplier")
        slack = 2 * self.text_height
        for up in range(1, 8):
            k = cell.line - up
            if k < 0:
                break
            for c in page.lines[k].cells:
                if abs(c.x0 - box[0]) < slack or (c.x0 <= box[0] <= c.x1):
                    if len(c.text) > 40:
                        continue
                    hit = {n for n, s, _, _ in labels.find(c.text) if s == 0}
                    if hit & set(kinds):
                        return [float(k_ in hit) for k_ in kinds], up
        return [0.0, 0.0, 0.0], 9


def _us_letter(page: Page) -> bool:
    """Digital pages carry their true size in points. Scans do not, their margins get trimmed."""
    return page.source == "text" and {round(page.width), round(page.height)} == {612, 792}


def _overlap(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a.startswith(b) or b.startswith(a) or b in a:
        return min(len(a), len(b)) / max(len(a), len(b))
    return 0.0


def _mid(cell: Cell) -> float:
    return (cell.x0 + cell.x1) / 2


def _box(cell: Cell, start: int, end: int) -> tuple[float, float, float, float]:
    """Union of the words a character range touches, trimmed inside a word by proportion."""
    pos, hit = 0, []
    for w in cell.words:
        a, b = pos, pos + len(w.text)
        if a < end and start < b:
            step = (w.x1 - w.x0) / max(1, len(w.text))
            hit.append((w.x0 + max(0, start - a) * step, w.y0, w.x1 - max(0, b - end) * step, w.y1))
        pos = b + 1
    if not hit:
        return cell.x0, cell.y0, cell.x1, cell.y1
    return min(h[0] for h in hit), min(h[1] for h in hit), max(h[2] for h in hit), max(h[3] for h in hit)
