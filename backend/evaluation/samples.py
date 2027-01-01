"""Builds samples/: a small, mixed pile of documents for trying the system by hand.

    python -m evaluation.samples ../samples

Every company and figure is invented. The pile contains planted problems, listed in
samples/CONTENTS.md, so there is something for validation and cross-checking to find.
"""

from __future__ import annotations

import io
import random
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import cv2
import openpyxl
from openpyxl.styles import Font
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from . import synth
from .synth import TRAIN, make, money

T = {t.name: t for t in synth.TRAIN + synth.HELD_OUT}


def image_pdf(images) -> bytes:
    """A PDF that is only pictures, like the ones office scanners produce."""
    pages = [Image.fromarray(cv2.cvtColor(i, cv2.COLOR_BGR2RGB)) for i in images]
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", resolution=200, save_all=True, append_images=pages[1:], quality=70)
    return buf.getvalue()


def register_xlsx(path: Path, rows: list[dict], title: str | None = None, sheets: int = 1) -> None:
    """An accounts register with the untidiness real ones have: a title above the headings,
    a totals row below, and an unrelated second sheet."""
    wb = openpyxl.Workbook()
    share = max(1, -(-len(rows) // sheets))
    for n in range(sheets):
        ws = wb.active if n == 0 else wb.create_sheet()
        ws.title = "Purchases" if sheets == 1 else f"Purchases {n + 1}"
        if title:
            ws.append([title])
            ws["A1"].font = Font(bold=True)
            ws.append([])
        ws.append(["Invoice No", "Invoice Date", "Supplier", "Net Amount", "VAT", "Invoice Total", "Currency"])
        part = rows[n * share : (n + 1) * share]
        for r in part:
            day = date.fromisoformat(r["invoice_date"]) if r["invoice_date"] else None
            ws.append(
                [r["invoice_number"], day, r["supplier_name"], float(r["subtotal"]), float(r["tax"]), float(r["total"]), r["currency"]]
            )
        ws.append([])
        ws.append(["Total", None, None, None, None, float(sum(Decimal(r["total"]) for r in part))])
        ws.column_dimensions["C"].width = 32
    notes = wb.create_sheet("Notes")
    notes.append(["Prepared by accounts. Figures as booked."])
    wb.save(path)


def invoice_xlsx(path: Path, inv: synth.Invoice) -> None:
    """A workbook used as an invoice form, one sheet, one invoice."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Invoice"
    ws["A1"] = inv.supplier_name
    for i, ln in enumerate(inv.shown["supplier_address"], 2):
        ws[f"A{i}"] = ln
    ws["D1"] = "INVOICE"
    ws["D3"], ws["E3"] = "Invoice No", inv.invoice_number
    ws["D4"], ws["E4"] = "Invoice Date", inv.invoice_date
    ws["D5"], ws["E5"] = "Currency", inv.shown["code"]
    ws["A7"], ws["A8"] = "Bill To", inv.customer_name
    r = 11
    for c, h in zip("ABCD", ("Description", "Qty", "Unit Price", "Amount")):
        ws[f"{c}{r}"] = h
    for it in inv.items:
        r += 1
        ws[f"A{r}"], ws[f"B{r}"], ws[f"C{r}"], ws[f"D{r}"] = (
            it["description"],
            float(it["quantity"]),
            float(it["unit_price"]),
            float(it["amount"]),
        )
    for k, v in (("Subtotal", inv.subtotal), ("VAT", inv.tax), ("Total", inv.total)):
        r += 1 + (k == "Subtotal")
        ws[f"C{r}"], ws[f"D{r}"] = k, float(v)
    wb.save(path)


def statement_pdf(rows: list[dict], supplier: str) -> bytes:
    """A supplier statement: one PDF table, one invoice per line."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    cols = [
        ("Invoice No", 46, "l"),
        ("Invoice Date", 170, "l"),
        ("Net Amount", 330, "r"),
        ("VAT", 420, "r"),
        ("Invoice Total", W - 46, "r"),
    ]

    def head():
        c.setFont("Times-Bold", 15)
        c.drawString(46, H - 50, supplier)
        c.setFont("Times-Roman", 10)
        c.drawString(46, H - 66, "Statement of account. All amounts in GBP.")
        c.setFont("Times-Bold", 10)
        for name, x, a in cols:
            (c.drawString if a == "l" else c.drawRightString)(x, H - 100, name)
        c.line(46, H - 105, W - 46, H - 105)
        c.setFont("Times-Roman", 10)
        return H - 122

    y = head()
    for r in rows:
        if y < 60:
            c.showPage()
            y = head()
        day = date.fromisoformat(r["invoice_date"]).strftime("%d %b %Y")
        cells = (
            r["invoice_number"],
            day,
            money(Decimal(r["subtotal"]), "en"),
            money(Decimal(r["tax"]), "en"),
            money(Decimal(r["total"]), "en"),
        )
        for (_, x, a), v in zip(cols, cells):
            (c.drawString if a == "l" else c.drawRightString)(x, y, v)
        y -= 15
    c.save()
    return buf.getvalue()


def _fixed(rng, template, supplier=None, fault=None, lines=None, currency=None):
    """An invoice without the coin flips that would make a demo file confusing."""
    t = T[template]
    while True:
        inv = make(rng, t, fault, lines)
        if inv.currency and (currency is None or inv.currency == currency) and not inv.shown["discount"]:
            break
    if supplier:
        inv.supplier_name = supplier
    return inv, t


def build(out: Path) -> None:
    rng = random.Random(2027)
    out.mkdir(parents=True, exist_ok=True)

    def pdf(name, inv, t):
        (out / name).write_bytes(synth.draw(inv, t, rng))

    a, t = _fixed(rng, "plain", "Oakfield Office Supplies Ltd", lines=5)
    pdf("oakfield-invoice.pdf", a, t)
    a.supplier_name = "Oakfield Office Supplies Ltd"
    (out / "oakfield-resent.pdf").write_bytes(synth.draw(a, t, random.Random(5)))

    b, t = _fixed(rng, "ruled", "Granite Builders Group", fault="total_off", lines=4)
    pdf("granite-wrong-total.pdf", b, t)
    c_, t = _fixed(rng, "german", "Lindner Textiles GmbH", lines=6)
    pdf("lindner-rechnung.pdf", c_, t)
    d, t = _fixed(rng, "us_letter", "Beacon Logistics LLC", fault="missing_number", lines=3)
    pdf("beacon-no-number.pdf", d, t)

    long, t = _fixed(rng, "compact", "Karnaphuli Hardware Limited", lines=70)
    (out / "karnaphuli-scanned.pdf").write_bytes(image_pdf(synth.scan(synth.draw(long, t, rng), rng)))
    p, t = _fixed(rng, "south_asia", "Padma Paper Traders", lines=4)
    cv2.imwrite(str(out / "padma-photo.jpg"), synth.scan(synth.draw(p, t, rng), rng, "poor")[0], [cv2.IMWRITE_JPEG_QUALITY, 70])
    q, t = _fixed(rng, "banded", "Silverline Design Group", lines=3)
    grey = cv2.cvtColor(synth.scan(synth.draw(q, t, rng), rng)[0], cv2.COLOR_BGR2GRAY)
    cv2.imwrite(str(out / "silverline.png"), cv2.medianBlur(grey, 3) // 16 * 16 + 8)

    frames = []
    for name in ("centred", "typewriter", "plain"):
        inv, t = _fixed(rng, name, lines=3)
        img = synth.scan(synth.draw(inv, t, rng), rng)[0]
        frames.append(Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)))
    frames[0].save(out / "three-invoices.tiff", save_all=True, append_images=frames[1:], compression="jpeg", quality=70, resolution=200)

    e, _ = _fixed(rng, "plain", "Meridian Systems Ltd", lines=5)
    invoice_xlsx(out / "meridian-invoice-form.xlsx", e)

    # A month of invoices in one PDF, and the register that should agree with it
    buf, gold = io.BytesIO(), []
    c = canvas.Canvas(buf, pagesize=A4)
    for _ in range(12):
        inv, t = _fixed(rng, rng.choice([t.name for t in TRAIN if t.numbers == "en"]))
        c.setPageSize(t.page)
        synth._draw_on(c, inv, t, rng)
        gold.append(inv.gold())
    c.save()
    (out / "march-invoices.pdf").write_bytes(buf.getvalue())
    booked = [dict(g) for g in gold]
    booked[2]["total"] = str(Decimal(booked[2]["total"]) + 90)
    booked[5]["invoice_date"] = (date.fromisoformat(booked[5]["invoice_date"]) + timedelta(days=3)).isoformat()
    booked[7]["invoice_number"] = booked[7]["invoice_number"][:-1] + ("7" if booked[7]["invoice_number"][-1] != "7" else "1")
    missing = booked.pop(9)
    extra = {
        **booked[0],
        "invoice_number": "INV-90210",
        "total": "412.00",
        "subtotal": "412.00",
        "tax": "0.00",
        "supplier_name": "Foxglove Catering",
    }
    register_xlsx(out / "march-register.xlsx", [*booked, extra], "Purchase register, March")

    # Supplier statement against a CSV from the ledger
    rows = []
    for i in range(18):
        net = Decimal(rng.randrange(4000, 250000)) / 100
        vat = (net / 5).quantize(Decimal("0.01"))
        day = date(2026, 2, 1) + timedelta(days=i * 3)
        rows.append(
            {
                "invoice_number": f"KP-{4100 + i * 7}",
                "invoice_date": day.isoformat(),
                "subtotal": str(net),
                "tax": str(vat),
                "total": str(net + vat),
            }
        )
    (out / "kingsway-statement.pdf").write_bytes(statement_pdf(rows, "Kingsway Print Limited"))
    ledger = ["Invoice No;Invoice Date;Supplier;Net Amount;VAT;Total;Currency"]
    for i, r in enumerate(rows):
        if i == 11:
            continue
        total = Decimal(r["total"]) - (Decimal("10.00") if i == 4 else 0)
        y, m, d_ = r["invoice_date"].split("-")
        ledger.append(
            f"{r['invoice_number']};{d_}.{m}.{y};Kingsway Print Ltd;{money(Decimal(r['subtotal']), 'de')};{money(Decimal(r['tax']), 'de')};{money(total, 'de')};GBP"
        )
    (out / "ledger-export.csv").write_text("\n".join(ledger) + "\n", encoding="cp1252")

    bad = out / "problem-files"
    bad.mkdir(exist_ok=True)
    whole = (out / "oakfield-invoice.pdf").read_bytes()
    (bad / "cut-short.pdf").write_bytes(whole[:400])
    (bad / "empty.pdf").write_bytes(b"")
    (bad / "not-really-a-photo.jpg").write_bytes(b"This is a text file with the wrong name.\n" * 20)
    (bad / "damaged.xlsx").write_bytes((out / "march-register.xlsx").read_bytes()[:3000])
    (bad / "locked.pdf").write_bytes(locked_pdf())

    (out / "CONTENTS.md").write_text(
        f"""# Sample documents

Invented companies, invented figures. Rebuild with `python -m evaluation.samples ../samples` from `backend/`.

| File | What it is | What should happen |
|---|---|---|
| oakfield-invoice.pdf | Digital PDF, 5 lines | Clean |
| oakfield-resent.pdf | The same invoice exported again | Flagged as a duplicate |
| granite-wrong-total.pdf | Total does not equal subtotal plus tax | Error on the total |
| lindner-rechnung.pdf | German labels, 1.234,56 number format | Clean |
| beacon-no-number.pdf | No invoice number printed | Number left empty and flagged |
| karnaphuli-scanned.pdf | Scanned pages without a text layer, 70 lines | OCR, lines joined across pages |
| padma-photo.jpg | Tilted, blurred, unevenly lit | OCR with straightening |
| silverline.png | Ordinary scan | OCR |
| three-invoices.tiff | One TIFF, three invoices | Three records |
| meridian-invoice-form.xlsx | Workbook used as an invoice form | One record with line items |
| march-invoices.pdf | 12 invoices in one PDF | 12 records |
| march-register.xlsx | The register for that PDF | Cross-check finds: {gold[2]["invoice_number"]} total off by 90.00, {gold[5]["invoice_number"]} date off by three days, {gold[7]["invoice_number"]} number mistyped, {missing["invoice_number"]} missing from the register, INV-90210 only in the register |
| kingsway-statement.pdf | Supplier statement, 18 invoices in a table | 18 records |
| ledger-export.csv | Semicolons, decimal commas, Windows-1252 | Cross-check finds: KP-4128 off by 10.00, KP-4177 missing |
| problem-files/ | Cut short, empty, misnamed, damaged, password protected | Each fails with its own explanation |
""",
        encoding="utf-8",
    )


def locked_pdf() -> bytes:
    from reportlab.lib.pdfencrypt import StandardEncryption

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, encrypt=StandardEncryption("open-sesame", strength=128))
    c.drawString(72, 720, "INVOICE 1001")
    c.save()
    return buf.getvalue()


if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "../samples"))
