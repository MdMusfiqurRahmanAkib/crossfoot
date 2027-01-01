"""PDF reading on PDFium.

PyMuPDF would have been less code, but it is AGPL, which a company cannot link into an internal
product without a commercial licence. PDFium is BSD and renders the same pages Chrome does.
"""

from __future__ import annotations

import ctypes
import threading
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as raw

from ..config import settings
from ..errors import DocumentError
from ..layout import Page, Word
from .ocr import read_image

# PDFium keeps global state and is not thread safe. Workers are separate processes, so this
# only ever contends inside the API, which renders page previews from a thread pool.
LOCK = threading.Lock()


@contextmanager
def _open(path: Path):
    with LOCK:
        try:
            doc = pdfium.PdfDocument(path)
        except pdfium.PdfiumError as e:
            if "password" in str(e).lower():
                raise DocumentError("encrypted", "The PDF is password protected. Upload an unlocked copy.") from e
            raise DocumentError("corrupt_file", "The PDF is damaged and cannot be opened.") from e
        try:
            yield doc
        finally:
            doc.close()


def count_pages(path: Path) -> int:
    with _open(path) as doc:
        n = len(doc)
    if n == 0:
        raise DocumentError("corrupt_file", "The PDF has no pages.")
    return n


def read_pages(path: Path, first: int, last: int):
    """Yield (page_number, Page or Exception) for a 1-based inclusive range.

    One bad page must not cost us the other 999, so failures are handed back, not raised.
    """
    with _open(path) as doc:
        for number in range(first, last + 1):
            try:
                yield number, _read_page(doc, number)
            except Exception as e:
                yield number, e


def _read_page(doc, number: int) -> Page:
    page = doc[number - 1]
    try:
        width, height = page.get_size()
        words, garbage = _text_layer(page, width, height)
        letters = sum(len(w.text) for w in words)
        if letters >= 20 and garbage < 0.1:
            return Page(number, width, height, words, "text")

        img = _render(page, settings().render_dpi)
        res = read_image(img)
        k = 72 / settings().render_dpi
        scaled = [Word(w.text, w.x0 * k, w.y0 * k, w.x1 * k, w.y1 * k, w.conf) for w in res.words]
        notes = list(res.notes)
        if letters >= 20:
            notes.insert(0, "embedded text was unreadable, page was read from its image")
        if 45 < res.angle < 135 or 225 < res.angle < 315:
            width, height = height, width
        if letters and len(scaled) < len(words):
            return Page(number, *page.get_size(), words, "text", notes=notes)
        return Page(number, width, height, scaled, "ocr", res.confidence, res.angle, notes=notes)
    finally:
        page.close()


def _text_layer(page, width: float, height: float) -> tuple[list[Word], float]:
    """Words with boxes, built from individual glyphs. Also the share of undecodable glyphs.

    PDFium can hand back text in bulk, but without word boxes, and the review screen needs to
    point at the exact figure on the page. About 3 ms for a typical invoice page.
    """
    tp = page.get_textpage()
    words: list[Word] = []
    bad = total = 0
    try:
        box = raw.FS_RECTF()
        ref = ctypes.byref(box)
        ox, oy, xx, xy, yx, yy = _view_matrix(page, width, height)
        run: list[str] = []
        x0 = y0 = x1 = y1 = 0.0

        def flush():
            if run and x1 > x0 and y1 > y0:
                words.append(Word("".join(run), x0, y0, x1, y1))
            run.clear()

        for i in range(tp.count_chars()):
            code = raw.FPDFText_GetUnicode(tp, i)
            if code in (32, 9, 10, 13, 0xA0, 0x202F, 0x2009):
                flush()
                continue
            total += 1
            if code == 0 or code == 0xFFFD or 0xE000 <= code <= 0xF8FF or code < 32:
                bad += 1
                continue
            if not raw.FPDFText_GetLooseCharBox(tp, i, ref):
                continue
            # straight to what the reader sees, because "next to" means nothing on a rotated page
            ax, ay = ox + box.left * xx + box.top * yx, oy + box.left * xy + box.top * yy
            bx, by = ox + box.right * xx + box.bottom * yx, oy + box.right * xy + box.bottom * yy
            left, right, top, bottom = min(ax, bx), max(ax, bx), min(ay, by), max(ay, by)
            size = (bottom - top) or 1.0
            if run and (abs(bottom - y1) > 0.5 * size or left - x1 > 0.25 * size or left < x0 - size):
                flush()
            if not run:
                x0, y0, x1, y1 = left, top, right, bottom
            run.append(chr(code))
            x0, y0, x1, y1 = min(x0, left), min(y0, top), max(x1, right), max(y1, bottom)
        flush()
    finally:
        tp.close()
    return words, (bad / total if total else 0.0)


def _view_matrix(page, width, height) -> tuple[float, ...]:
    """Affine map from PDF user space to top-left page points. Honours /Rotate and the crop box,
    and is measured once per page instead of asking PDFium for every glyph."""

    def view(x, y):
        dx, dy = ctypes.c_int(), ctypes.c_int()
        raw.FPDF_PageToDevice(page, 0, 0, int(width * 100), int(height * 100), 0, x, y, dx, dy)
        return dx.value / 100, dy.value / 100

    (ox, oy), (ax, ay), (bx, by) = view(0, 0), view(1000, 0), view(0, 1000)
    return ox, oy, (ax - ox) / 1000, (ay - oy) / 1000, (bx - ox) / 1000, (by - oy) / 1000


def _render(page, dpi: int) -> np.ndarray:
    w, h = page.get_size()
    limit = settings().max_image_megapixels * 1_000_000
    scale = min(dpi / 72, (limit / max(w * h, 1)) ** 0.5)
    return page.render(scale=scale).to_numpy()[:, :, :3].copy()


def render_page(path: Path, number: int, dpi: int = 110) -> np.ndarray:
    with _open(path) as doc:
        page = doc[number - 1]
        try:
            return _render(page, dpi)
        finally:
            page.close()
