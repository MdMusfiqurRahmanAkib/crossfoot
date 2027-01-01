import io
import random
from datetime import date
from decimal import Decimal as D

import cv2
import numpy as np
import openpyxl
import pytest
import xlwt
from PIL import Image
from reportlab.pdfgen import canvas

from crossfoot.errors import DocumentError
from crossfoot.ingest import images, pdf, sheets
from crossfoot.ingest.sniff import sniff
from evaluation import samples, synth


@pytest.fixture
def file(tmp_path):
    def write(name, data):
        p = tmp_path / name
        p.write_bytes(data)
        return p

    return write


def text_of(page):
    return page.text.replace(" ", "")


# ---------------------------------------------------------------- what is this file


def test_type_comes_from_the_bytes_not_the_name(file, invoice):
    _, data = invoice()
    assert sniff(file("x.jpg", data), "x.jpg") == "pdf"


@pytest.mark.parametrize(
    "name, data, code",
    [
        ("a.pdf", b"", "empty_file"),
        ("a.pdf", b"not a pdf at all" * 10, "corrupt_file"),
        ("a.csv", b"\x00\x01\x02" * 100, "corrupt_file"),
        ("a.exe", b"MZ" + b"\x00" * 50, "unsupported_type"),
    ],
)
def test_bad_files_are_named_for_what_is_wrong(file, name, data, code):
    with pytest.raises(DocumentError) as e:
        sniff(file(name, data), name)
    assert e.value.code == code


# ---------------------------------------------------------------- pdf


def test_digital_pdf_keeps_words_and_positions(file, invoice):
    inv, data = invoice()
    p = file("a.pdf", data)
    ((n, page),) = pdf.read_pages(p, 1, pdf.count_pages(p))
    assert (n, page.source, page.confidence) == (1, "text", 1.0)
    assert inv.invoice_number in text_of(page)
    assert all(0 <= w.x0 < w.x1 <= page.width and 0 <= w.y0 < w.y1 <= page.height for w in page.words)


def test_rotated_page_reads_upright(file):
    """Landscape pages are often stored as portrait content plus a /Rotate entry."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(300, 400))
    c.setPageRotation(90)
    c.translate(300, 0)
    c.rotate(90)
    c.drawString(50, 250, "Invoice No 4711")
    c.drawString(50, 220, "Second line of text here")
    c.save()
    ((_, page),) = pdf.read_pages(file("r.pdf", buf.getvalue()), 1, 1)
    assert [ln.text for ln in page.lines] == ["Invoice No 4711", "Second line of text here"]
    assert all(w.x1 <= page.width and w.y1 <= page.height for w in page.words)


def test_password_and_damage_are_told_apart(file, invoice):
    with pytest.raises(DocumentError) as e:
        pdf.count_pages(file("l.pdf", samples.locked_pdf()))
    assert e.value.code == "encrypted"
    with pytest.raises(DocumentError) as e:
        pdf.count_pages(file("c.pdf", invoice()[1][:300]))
    assert e.value.code == "corrupt_file"


def test_one_bad_page_does_not_stop_the_others(file, invoice, monkeypatch):
    data, _ = synth.bundle(random.Random(3), synth.TRAIN[:1], 4)
    real = pdf._read_page
    monkeypatch.setattr(pdf, "_read_page", lambda doc, n: 1 / 0 if n == 2 else real(doc, n))
    p = file("b.pdf", data)
    out = dict(pdf.read_pages(p, 1, 4))
    assert isinstance(out[2], ZeroDivisionError)
    assert [out[k].source for k in (1, 3, 4)] == ["text"] * 3


# ---------------------------------------------------------------- ocr


def test_scanned_pdf_goes_through_ocr(file, invoice):
    inv, data = invoice()
    scan = samples.image_pdf(synth.scan(data, random.Random(1)))
    ((_, page),) = pdf.read_pages(file("s.pdf", scan), 1, 1)
    assert page.source == "ocr" and page.confidence > 0.9
    assert inv.invoice_number in text_of(page)
    assert page.width < 700  # boxes are in points like those of digital pages, not in pixels


def test_tilted_and_noisy_photo_is_straightened(file, invoice):
    inv, data = invoice("ruled")
    img = synth.scan(data, random.Random(2), "poor")[0]
    h, w = img.shape[:2]
    img = cv2.warpAffine(img, cv2.getRotationMatrix2D((w / 2, h / 2), -4, 1), (w, h), borderValue=(250, 250, 250))
    page = images.read_frame(file("t.png", cv2.imencode(".png", img)[1].tobytes()), 0)
    assert abs(page.angle) > 1.5
    line = next(ln for ln in page.lines if inv.invoice_number in ln.text)
    assert len(line.words) > 1  # label and value ended up on one line again


def test_sideways_scan_is_turned(file, invoice):
    inv, data = invoice()
    img = cv2.rotate(synth.scan(data, random.Random(1))[0], cv2.ROTATE_90_CLOCKWISE)
    page = images.read_frame(file("side.png", cv2.imencode(".png", img)[1].tobytes()), 0)
    assert 225 < page.angle < 315
    assert page.height > page.width
    assert inv.invoice_number in text_of(page)


def test_every_tiff_page_is_read(file, invoice):
    frames = [Image.fromarray(synth.scan(invoice(seed=s)[1], random.Random(s))[0]) for s in (1, 2)]
    buf = io.BytesIO()
    frames[0].save(buf, "TIFF", save_all=True, append_images=frames[1:])
    p = file("m.tiff", buf.getvalue())
    assert images.count_frames(p) == 2
    assert all(len(images.read_frame(p, k).words) > 20 for k in (0, 1))


def test_photo_cut_short_is_read_and_reported(file, invoice):
    jpg = cv2.imencode(".jpg", synth.scan(invoice()[1], random.Random(1))[0])[1].tobytes()
    page = images.read_frame(file("half.jpg", jpg[: int(len(jpg) * 0.7)]), 0)
    assert page.words
    assert any("cut short" in n for n in page.notes)


def test_photo_with_nothing_left_is_an_error(file, invoice):
    png = cv2.imencode(".png", synth.scan(invoice()[1], random.Random(1))[0])[1].tobytes()
    with pytest.raises(DocumentError):
        images.read_frame(file("cut.png", png[:60]), 0)


def test_blank_scan_is_not_an_error(file):
    page = images.read_frame(file("blank.png", cv2.imencode(".png", np.full((900, 700, 3), 255, np.uint8))[1].tobytes()), 0)
    assert page.words == [] and "no text found on the page" in page.notes


# ---------------------------------------------------------------- spreadsheets


def book(fill) -> bytes:
    wb = openpyxl.Workbook()
    fill(wb)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_cells_keep_their_exact_content(file):
    def fill(wb):
        wb.active.append(["00417", 0.1 + 0.2, date(2024, 4, 3), None, "  two   words "])

    (s,) = sheets.read_workbook(file("a.xlsx", book(fill)), "xlsx")
    assert s.rows == [["00417", D("0.3"), date(2024, 4, 3), None, "two words"]]


def test_all_sheets_are_read_and_hidden_ones_are_marked(file):
    def fill(wb):
        wb.active.append(["a"])
        other = wb.create_sheet("Old")
        other.append(["b"])
        other.sheet_state = "hidden"
        wb.create_sheet("Empty")

    got = sheets.read_workbook(file("a.xlsx", book(fill)), "xlsx")
    assert [s.name for s in got] == ["Sheet", "Old"]
    assert got[1].notes == ["sheet is hidden in the workbook"]


def test_formula_without_a_stored_value_is_reported(file):
    (s,) = sheets.read_workbook(file("f.xlsx", book(lambda wb: wb.active.append([2, 3, "=A1*B1"]))), "xlsx")
    assert s.rows[0] == [D(2), D(3)]
    assert "1 formula cells have no stored value" in s.notes[0]


def test_old_xls_dates(file):
    wb = xlwt.Workbook()
    ws = wb.add_sheet("x")
    ws.write(0, 0, date(2024, 4, 3), xlwt.easyxf(num_format_str="DD/MM/YYYY"))
    ws.write(0, 1, 12.5)
    buf = io.BytesIO()
    wb.save(buf)
    (s,) = sheets.read_workbook(file("a.xls", buf.getvalue()), "xls")
    assert s.rows == [[date(2024, 4, 3), D("12.5")]]


@pytest.mark.parametrize(
    "data, row",
    [
        (b"Number;Total\nA1;1.234,50\nA2;99,00\n", ["A1", "1.234,50"]),
        (b"Number,Total\nA1,\"1,234.50\"\nA2,99.00\n", ["A1", "1,234.50"]),
        ("Number\tTotal\nA1\t5\n".encode("utf-16"), ["A1", "5"]),
        ("Name;Total\nMüller;5\n".encode("cp1252"), ["Müller", "5"]),
        ("\ufeffName|Total\nX|5\n".encode(), ["X", "5"]),
    ],
)  # fmt: skip
def test_csv_dialects(file, data, row):
    (s,) = sheets.read_workbook(file("a.csv", data), "csv")
    assert s.rows[1] == row


@pytest.mark.parametrize("data, code", [(b"PK\x03\x04 broken", "corrupt_file"), (book(lambda wb: None), "no_content")])
def test_unusable_workbooks(file, data, code):
    with pytest.raises(DocumentError) as e:
        sheets.read_workbook(file("x.xlsx", data), "xlsx")
    assert e.value.code == code
