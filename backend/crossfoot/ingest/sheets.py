"""Spreadsheets and CSV.

pandas is deliberately absent. read_excel and read_csv guess column types, which turns invoice
"00417" into 417 and "3/4/24" into whichever date the locale prefers. Cells are kept exactly
as stored and interpreted later, where an ambiguity can still be reported.
"""

from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from ..config import settings
from ..errors import DocumentError
from ..layout import Page, Word

ROWS_PER_PAGE = 200


@dataclass
class Sheet:
    name: str
    rows: list[list]  # str | Decimal | date | None
    notes: list[str]


def read_workbook(path: Path, kind: str) -> list[Sheet]:
    if kind == "csv":
        sheets = [_read_csv(path)]
    elif kind == "xls":
        sheets = _read_xls(path)
    else:
        sheets = _read_xlsx(path)
    sheets = [s for s in sheets if any(c is not None for r in s.rows for c in r)]
    if not sheets:
        raise DocumentError("no_content", "The file opened but every sheet is empty.")
    return sheets


def _read_xlsx(path: Path) -> list[Sheet]:
    import openpyxl

    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if "xl/workbook.xml" not in names:
                raise DocumentError("unsupported_type", "This is a ZIP based file but not an Excel workbook.")
            if sum(i.file_size for i in z.infolist()) > settings().max_unzipped_mb * 1_048_576:
                raise DocumentError("too_large", "The workbook expands to more data than the configured limit.")
        # values as last calculated by Excel; the formula text itself is never useful here
        book = openpyxl.load_workbook(path, data_only=True)
        formulas = openpyxl.load_workbook(path, data_only=False, read_only=True)
    except DocumentError:
        raise
    except Exception as e:
        raise DocumentError("corrupt_file", "The workbook is damaged and cannot be opened.") from e

    sheets, budget = [], settings().max_sheet_cells
    for ws in book.worksheets:
        notes = []
        if ws.sheet_state != "visible":
            notes.append("sheet is hidden in the workbook")
        budget -= (ws.max_row or 0) * (ws.max_column or 0)
        if budget < 0:
            raise DocumentError("too_large", "The workbook has more cells than the configured limit.")
        rows = [[_clean(c) for c in r] for r in ws.iter_rows(values_only=True)]

        # openpyxl does not calculate. A formula nobody has opened in Excel yet has no stored
        # value, and a blank where a total should be has to be explained, not silently missing.
        uncalculated = 0
        for r, row in enumerate(formulas[ws.title].iter_rows(values_only=True)):
            for c, v in enumerate(row):
                if isinstance(v, str) and v.startswith("=") and r < len(rows) and c < len(rows[r]) and rows[r][c] is None:
                    uncalculated += 1
        if uncalculated:
            notes.append(f"{uncalculated} formula cells have no stored value, open and save the file in Excel")
        sheets.append(Sheet(ws.title, _trim(rows), notes))
    formulas.close()
    return sheets


def _read_xls(path: Path) -> list[Sheet]:
    import xlrd

    try:
        book = xlrd.open_workbook(path)
    except xlrd.XLRDError as e:
        if "encrypt" in str(e).lower():
            raise DocumentError("encrypted", "The workbook is password protected.") from e
        raise DocumentError("corrupt_file", "The .xls workbook is damaged and cannot be opened.") from e
    except Exception as e:
        raise DocumentError("corrupt_file", "The .xls workbook is damaged and cannot be opened.") from e

    sheets = []
    for ws in book.sheets():
        rows = []
        for r in range(ws.nrows):
            row = []
            for c in range(ws.ncols):
                cell = ws.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        row.append(_clean(xlrd.xldate_as_datetime(cell.value, book.datemode)))
                    except (xlrd.XLDateError, ValueError):
                        row.append(_clean(cell.value))
                elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
                    row.append(None)
                else:
                    row.append(_clean(cell.value))
            rows.append(row)
        sheets.append(Sheet(ws.name, _trim(rows), ["sheet is hidden in the workbook"] if ws.visibility else []))
    return sheets


def _read_csv(path: Path) -> Sheet:
    data = path.read_bytes()
    notes = []
    text = None
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", errors="replace")
    else:
        for enc in ("utf-8-sig", "cp1252"):
            try:
                text = data.decode(enc)
                break
            except UnicodeDecodeError:
                notes.append("not UTF-8, read as Windows-1252")
    if text is None:
        text = data.decode("latin-1")
        notes = ["not UTF-8, read as Latin-1"]

    delimiter = _delimiter(text)
    csv.field_size_limit(10_000_000)
    try:
        rows = [[_clean(c) for c in r] for r in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)]
    except csv.Error as e:
        raise DocumentError("corrupt_file", f"The CSV cannot be parsed: {e}.") from e
    if sum(len(r) for r in rows) > settings().max_sheet_cells:
        raise DocumentError("too_large", "The CSV has more cells than the configured limit.")
    widths = [len(r) for r in rows if r]
    if widths:
        usual = max(set(widths), key=widths.count)
        ragged = sum(w > usual for w in widths)
        if ragged and usual > 1:
            notes.append(f"{ragged} rows have more columns than the rest")
    return Sheet("csv", _trim(rows), notes)


def _delimiter(text: str) -> str:
    """Pick the separator that gives the most consistent column count.

    csv.Sniffer picks the comma in "1.234,50;1.300,00", which is every European export.
    """
    sample = [ln for ln in text.splitlines()[:60] if ln.strip()]
    best, best_score = ",", 0.0
    for d in (",", ";", "\t", "|"):
        counts = [len(r) for r in csv.reader(sample, delimiter=d)]
        if not counts:
            continue
        usual = max(set(counts), key=counts.count)
        if usual > 1:
            score = counts.count(usual) / len(counts) * min(usual, 8) ** 0.5
            if score > best_score:
                best, best_score = d, score
    return best


def _clean(v):
    if v is None or isinstance(v, bool):
        return None if v is None else str(v)
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)):
        if v != v or v in (float("inf"), float("-inf")):
            return None
        # 15 significant digits is all Excel stores; this drops 0.1 + 0.2 style tails
        return Decimal(f"{v:.15g}") if isinstance(v, float) else Decimal(v)
    s = " ".join(str(v).split())
    return s or None


def _trim(rows):
    while rows and all(c is None for c in rows[-1]):
        rows.pop()
    width = max((i + 1 for r in rows for i, c in enumerate(r) if c is not None), default=0)
    return [(r + [None] * width)[:width] for r in rows]


def show(v) -> str:
    if v is None:
        return ""
    if isinstance(v, Decimal):
        return format(v, "f")
    return v.isoformat() if isinstance(v, date) else str(v)


@dataclass
class SheetPage:
    page: Page
    grid: list[list[str]]
    first_row: int
    lefts: list[float]

    def cell_at(self, box) -> list[int]:
        """Row and column (0-based, within this page) of a box produced by the layout below."""
        row = int((box[1] - TOP) // ROW_HEIGHT)
        col = max(i for i, x in enumerate(self.lefts) if x <= box[0] + 0.5)
        return [row, min(col, len(self.lefts) - 2)]


TOP, ROW_HEIGHT, CHAR = 20, 16, 6


def to_pages(sheets: list[Sheet]) -> list[SheetPage]:
    """Lay cells out as words on a page, so a one-invoice workbook goes through the same
    extractor as a PDF."""
    out: list[SheetPage] = []
    for s in sheets:
        for start in range(0, len(s.rows), ROWS_PER_PAGE):
            part = s.rows[start : start + ROWS_PER_PAGE]
            grid = [[show(c) for c in r] for r in part]
            lefts = [20.0]
            for c in range(len(grid[0])):
                lefts.append(lefts[-1] + max(4, *(min(len(r[c]), 44) for r in grid)) * CHAR + 24)
            words = []
            for r, row in enumerate(grid):
                y = TOP + r * ROW_HEIGHT
                for c, text in enumerate(row):
                    x = lefts[c]
                    for token in text.split():
                        words.append(Word(token, x, y, x + len(token) * CHAR, y + 12))
                        x += (len(token) + 1) * CHAR
            label = s.name if len(s.rows) <= ROWS_PER_PAGE else f"{s.name}, rows {start + 1} to {start + len(part)}"
            page = Page(len(out) + 1, lefts[-1], 2 * TOP + len(part) * ROW_HEIGHT, words, "sheet", label=label)
            if start == 0:
                page.notes = list(s.notes)
            out.append(SheetPage(page, grid, start, lefts))
    return out
