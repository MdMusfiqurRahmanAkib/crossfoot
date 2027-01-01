"""Line items, and lists of invoices.

Both start the same way: find a row of column headings, work out what each column holds, then
read downwards. What the columns turn out to be decides which of the two it is. A table with
quantities and prices holds the lines of one invoice. A table with invoice numbers and totals is
a register or supplier statement, and every row is a record of its own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from ..layout import Cell, Line, Page
from . import labels
from .candidates import Context, _box
from .values import AMOUNT, find_dates, match_amount

ITEM_ROLES = ("description", "quantity", "unit_price", "amount", "code", "tax", "discount")
STOP = {"subtotal", "total", "tax", "rounding", "paid", "change", "shipping", "discount"}


@dataclass
class Column:
    role: str
    x0: float
    x1: float


@dataclass
class Item:
    description: str
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None
    page: int
    box: tuple[float, float, float, float]


@dataclass
class Row:
    """A row of a register: label name to cell text, plus where it sits."""

    values: dict[str, str]
    page: int
    line: int
    boxes: dict[str, tuple] = field(default_factory=dict)


# ------------------------------------------------------------------ headings


def heading_roles(cells: list[str]) -> list[str | None]:
    """The column role each heading cell names, or None. A cell with two roles gets the later one
    ("Invoice Date" is a date, "Unit Price" a price)."""
    out: list[str | None] = []
    for text in cells:
        hits = [h for h in labels.find(text) if h[3] >= 0.8]
        n = len(labels.tokens(text))
        covered = sum(e - s for s, e in {(s, e) for _, s, e, _ in hits})
        if not hits or n > 7 or covered < 0.5 * n:
            out.append(None)
            continue
        names = {h[0] for h in hits if h[1] == hits[0][1]}
        out.append(_prefer(names))
    return out


def _prefer(names: set[str]) -> str:
    for n in ("description", "amount", "quantity", "unit_price", "total", "subtotal", "tax", "number", "date"):
        if n in names:
            return n
    return sorted(names)[0]


def _item_header(line: Line) -> list[Column] | None:
    cells = _heading_cells(line)
    roles = heading_roles([c.text for c in cells])
    # "Item ... Total" heads plenty of line item tables
    if "amount" not in roles and "total" in roles:
        roles[roles.index("total")] = "amount"
    found = {r for r in roles if r in ITEM_ROLES}
    strong = found & {"description", "quantity", "unit_price", "amount"}
    if len(strong) < 2 or not (found & {"amount", "unit_price"}) or any(ch.isdigit() for c in cells for ch in c.text[:1]):
        return None
    return [Column(r or "other", c.x0, c.x1) for r, c in zip(roles, cells)]


def _heading_cells(line: Line) -> list[Cell]:
    """Column headings sit closer together than values do ("Price VAT"), so split on a narrower gap
    when the two sides are labels in their own right."""
    out = []
    for cell in line.cells:
        run = [cell.words[0]]
        for w in cell.words[1:]:
            left = " ".join(x.text for x in run)
            gap = w.x0 - run[-1].x1
            whole = labels.find(f"{left} {w.text}")
            joined = any(s == 0 and e >= len(labels.tokens(left)) + 1 for _, s, e, _ in whole)
            if gap > 0.45 * line.height and labels.is_heading_word(left) and labels.is_heading_word(w.text) and not joined:
                out.append(Cell(run, cell.line, cell.page))
                run = [w]
            else:
                run.append(w)
        out.append(Cell(run, cell.line, cell.page))
    return out


# ------------------------------------------------------------------ line items


def line_items(ctx: Context) -> list[Item]:
    items: list[Item] = []
    columns: list[Column] | None = None
    closed = False
    for page in ctx.pages:
        header_here = any(_item_header(ln) for ln in page.lines)
        reading = columns is not None and not closed and not header_here
        pending: list[str] = []
        for line in page.lines:
            head = _item_header(line)
            if head:
                columns, reading, closed, pending = head, True, False, []
                continue
            if not reading:
                continue
            if _is_summary(line) and not _full_row(ctx, line, columns):
                # a subtotal printed between two groups of lines does not end the table
                more = any(_looks_like_item(ln, columns, ctx) for ln in page.lines[line.index + 1 : line.index + 5])
                if items and not more:
                    reading, closed = False, True
                continue
            _read_line(ctx, page, line, columns, items, pending)
    return items if items else _receipt_items(ctx)


def _full_row(ctx, line: Line, columns) -> bool:
    """Quantity, price and amount together make a line item whatever it is called, which is how
    "Transport Dhaka to Chattogram" stays out of the freight total."""
    got = _values(ctx, _assign(line, columns), columns)
    return None not in (got["quantity"], got["unit_price"], got["amount"])


def _is_summary(line: Line) -> bool:
    return any(_names_a_total(c.text) for c in line.cells[:-1] or line.cells)


def _names_a_total(lead: str) -> bool:
    hits = labels.find(lead)
    if not hits or hits[0][1] > 1:
        return False
    names = {h[0] for h in hits}
    if "quantity" in names and labels.tokens(lead)[0] in ("total", "no", "item"):
        return True  # "Total Qty: 3"
    words = re.sub(r"[\d.,%()@:$€£-]", " ", lead).split()
    return bool(names & STOP) and len(words) <= 6 and not (names & {"description"} and len(words) > 3)


def _assign(line: Line, columns: list[Column]) -> dict[int, list[Cell]]:
    """Put each cell under a heading. Numbers are usually right aligned with theirs and text left
    aligned, so the nearest of left edge, right edge and centre decides."""
    out: dict[int, list[Cell]] = {}
    for cell in _split_numbers(line):
        best = min(
            range(len(columns)),
            key=lambda i: _distance(cell, columns[i]),
        )
        out.setdefault(best, []).append(cell)
    return out


def _distance(cell: Cell, col: Column) -> float:
    overlap = min(cell.x1, col.x1) - max(cell.x0, col.x0)
    edge = min(abs(cell.x0 - col.x0), abs(cell.x1 - col.x1), abs((cell.x0 + cell.x1 - col.x0 - col.x1) / 2))
    return edge - (0.5 * overlap if overlap > 0 else 0)


def _split_numbers(line: Line) -> list[Cell]:
    """Separate figures printed tight against each other, such as '0.00 15.00%' or '3 4.50'."""
    out = []
    for cell in line.cells:
        words = cell.words
        k = len(words)
        while k > 0 and re.fullmatch(r"[(-]?[$€£]?\d[\d.,']*[)%-]?", words[k - 1].text):
            k -= 1
        if 0 < k < len(words) and not re.search(r"[A-Za-z]{2}", " ".join(w.text for w in words[:k])):
            k = 0
        if k:
            out.append(Cell(words[:k], cell.line, cell.page))
        out.extend(Cell([w], cell.line, cell.page) for w in words[k:])
    return out


def _numbers(text: str, mark: str) -> list[Decimal]:
    return [v for v in (match_amount(m, mark) for m in AMOUNT.finditer(text)) if v is not None]


def _looks_like_item(line: Line, columns, ctx) -> bool:
    if _is_summary(line) and not _full_row(ctx, line, columns):
        return False
    got = _values(ctx, _assign(line, columns), columns)
    return got["amount"] is not None and bool(got["description"]) and (got["quantity"] is not None or got["unit_price"] is not None)


def _values(ctx, cells: dict[int, list[Cell]], columns) -> dict:
    got: dict = {"description": "", "quantity": None, "unit_price": None, "amount": None}
    texts = []
    for i, group in sorted(cells.items()):
        role = columns[i].role
        text = " ".join(c.text for c in group)
        nums = _numbers(text, ctx.mark)
        if role == "quantity" and sum(ch.isalpha() for ch in text) > 6:
            role = "description"  # a long name that starts under a narrow Qty heading
        if role in ("quantity", "unit_price", "amount") and nums and got[role] is None:
            got[role] = nums[-1] if role == "amount" else nums[0]
            if role == "quantity":  # "Onderhoudsset  1 PCS": words beside a quantity are its unit
                continue
        elif role == "description" or (role in ("other", "code") and re.search(r"[A-Za-z]{3}", text)):
            texts.append(text)
    got["description"] = " ".join(texts).strip()
    roles = [c.role for c in columns]
    if got["quantity"] is None and "quantity" in roles:
        # quantity printed right up against the description to its right
        at = roles.index("quantity")
        if "description" in roles[at + 1 : at + 2]:
            m = re.match(r"(\d{1,5}(?:[.,]\d{1,3})?)\s+(?=\D)", got["description"])
            if m:
                got["quantity"] = _numbers(m[1], ctx.mark)[0]
                got["description"] = got["description"][m.end() :]
    return got


def _read_line(ctx, page: Page, line: Line, columns, items: list[Item], pending: list[str]) -> None:
    got = _values(ctx, _assign(line, columns), columns)
    box = (line.words[0].x0, line.y0, line.words[-1].x1, line.y1)
    has_amount_column = any(c.role == "amount" for c in columns)
    complete = got["amount"] is not None if has_amount_column else got["unit_price"] is not None
    if complete and (got["description"] or got["quantity"] is not None or pending):
        name = got["description"] or " ".join(pending)
        pending.clear()
        items.append(Item(name, got["quantity"], got["unit_price"], got["amount"], page.number, box))
    elif got["description"] and got["amount"] is None:
        last = items[-1] if items and items[-1].page == page.number else None
        near = last is not None and line.y0 - last.box[3] < 1.0 * line.height
        if last is not None and not last.description:
            last.description = got["description"]
        elif near and ctx.pages[0].source != "ocr":
            last.box = (last.box[0], last.box[1], max(last.box[2], box[2]), box[3])
        else:
            pending[:] = [*pending[-1:], got["description"]]


_RECEIPT_QTY = re.compile(r"(?<![\d.])(\d{1,4}(?:\.\d{1,3})?)\s*(?:[A-Za-z]{2,4}\s*)?[xX@*]\s*(?:RM|\$)?\s*(\d+[.,]\d{2})")


def _receipt_items(ctx: Context) -> list[Item]:
    """Till receipts have no headings. Lines above the first total that end in a price are items,
    and '2 x 4.50' beside or above the price gives quantity and unit price."""
    items: list[Item] = []
    page = ctx.pages[0]
    pending = ""
    stop = next((ln.index for ln in page.lines if ln.index > 3 and _is_summary(ln) and _numbers(ln.text, ctx.mark)), None)
    if stop is None:
        return []
    for line in page.lines[:stop]:
        text = line.text
        if find_dates(text) or labels.scores(line.cells[0].text).keys() & {"number", "contact", "tax_id", "party_id"}:
            pending = ""
            continue
        prices = [m for m in AMOUNT.finditer(text) if re.search(r"[.,]\d{2}$", m["num"])]
        words = re.sub(r"[^A-Za-z ]", " ", text[: prices[0].start()] if prices else text).strip()
        if not prices:
            pending = text if len(words) >= 3 else pending
            continue
        q = _RECEIPT_QTY.search(text)
        name = words if len(words) >= 3 and not q else (text[: q.start()].strip() if q and q.start() > 3 else "")
        if not name and not pending:
            continue
        amount = match_amount(prices[-1], ctx.mark)
        full = text[: prices[0].start()].strip(" -:") if name and not q else name
        unit = _numbers(q[2], ctx.mark)[0] if q else None
        items.append(
            Item(full or pending, Decimal(q[1]) if q else None, unit, amount, page.number,
                 (line.words[0].x0, line.y0, line.words[-1].x1, line.y1))
        )  # fmt: skip
        pending = ""
    return items


# ------------------------------------------------------------------ registers


REGISTER_FIELDS = {
    "number": "invoice_number",
    "date": "invoice_date",
    "supplier": "supplier_name",
    "bill_to": "customer_name",
    "subtotal": "subtotal",
    "tax": "tax",
    "total": "total",
    "amount": "total",
    "quantity": "quantity",
    "unit_price": "unit_price",
    "description": "description",
}


def register_header(cells: list[str]) -> dict[int, str] | None:
    """Column index to field name when a row of headings describes a list of invoices."""
    roles = heading_roles(cells)
    if sum(r is not None for r in roles) < max(2, 0.5 * sum(bool(c.strip()) for c in cells)):
        return None
    out: dict[int, str] = {}
    for i, (r, text) in enumerate(zip(roles, cells)):
        toks = set(labels.tokens(text))
        if "currency" in toks or "ccy" in toks or "curr" in toks:
            r_field = "currency"
        else:
            r_field = REGISTER_FIELDS.get(r or "")
        if r_field and r_field not in out.values():
            out[i] = r_field
    if "invoice_number" not in out.values():
        return None
    if "total" not in out.values() and not {"subtotal", "unit_price"} & set(out.values()):
        return None
    # Net amount per line with an invoice total beside it: "amount" is the line, "total" the invoice.
    if {"quantity", "unit_price"} & set(out.values()):
        for i, r in enumerate(roles):
            if r == "amount" and out.get(i) != "total":
                out[i] = "line_amount"
            elif r == "amount":
                out[i] = "line_amount"
                later = [j for j, rr in enumerate(roles) if rr == "total"]
                if later:
                    out[later[0]] = "total"
    return out


def page_register(ctx: Context) -> list[Row]:
    """Rows of an invoice list printed in a PDF, such as a supplier statement."""
    rows: list[Row] = []
    columns: list[Column] | None = None
    fields: dict[int, str] = {}
    for page in ctx.pages:
        for line in page.lines:
            cells = _heading_cells(line)
            head = register_header([c.text for c in cells]) if len(cells) >= 3 else None
            if head and len(head) >= 3 and "quantity" not in head.values():
                columns = [Column(str(i), c.x0, c.x1) for i, c in enumerate(cells)]
                fields = head
                continue
            if columns is None:
                continue
            placed = _assign(line, columns)
            row = Row({}, page.number, line.index)
            for i, group in placed.items():
                if i in fields:
                    row.values[fields[i]] = " ".join(c.text for c in group)
                    row.boxes[fields[i]] = _box(Cell([w for c in group for w in c.words], line.index, page.number), 0, 10_000)
            number = row.values.get("invoice_number", "")
            if re.search(r"\d", number) and len(number) >= 3 and _numbers(row.values.get("total", ""), ctx.mark):
                rows.append(row)
    return rows
