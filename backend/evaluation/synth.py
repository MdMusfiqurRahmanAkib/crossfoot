"""Labelled invoices made to order.

Public invoice sets do not label line items, customer and tax together, so those fields are
measured on documents drawn here. To keep that from being a test of memory, four of the sixteen
templates (HELD_OUT) use layouts, label wording and number formats that training never sees.
Real receipts and real supplier invoices are scored separately, see evaluate.py.
"""

from __future__ import annotations

import io
import random
from dataclasses import asdict, dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from reportlab.lib.pagesizes import A4, LETTER
from reportlab.pdfgen import canvas

D = Decimal
CENT = D("0.01")

ITEMS = {
    "office": "A4 copy paper 80 gsm, box of 5|Black toner cartridge CF259A|Lever arch file, blue|Whiteboard marker set|Desk organiser, mesh|Stapler, heavy duty|Ballpoint pens, box of 50|Laminating pouches A4|Document shredder P-4|Ergonomic desk chair|Envelopes DL, 500 pack|Sticky notes 76 x 76 mm",
    "it": "Managed firewall, monthly|USB-C docking station|24 inch monitor, IPS|Cat6 patch cable 3 m|Annual backup licence, 10 seats|On site support, per hour|SSD 1 TB NVMe|Wireless access point|Laptop bag 15 inch|Domain renewal, one year|Server rack shelf 1U|Email hosting, 25 mailboxes",
    "food": "Basmati rice 25 kg|Sunflower oil 5 L|Chicken breast, chilled, kg|Full cream milk 1 L|Tomatoes, grade A, kg|Mineral water 24 x 500 ml|Paper napkins, 1000|Espresso beans 1 kg|Cheddar block 2.5 kg|Brown sugar 10 kg|Green tea, 100 bags|Frozen peas 2 kg",
    "build": "Portland cement 50 kg|Deformed steel bar 12 mm|Plywood sheet 18 mm|PVC pipe 110 mm x 3 m|Exterior emulsion 20 L|Sand, washed, per tonne|Hex bolt M10 x 50, pack|Site labour, per day|Scaffold hire, weekly|Ceramic tile 600 x 600|Silicone sealant, clear|Copper cable 2.5 mm, 100 m",
    "service": "Consulting services, March|Translation, 4,200 words|Logo and stationery design|Quarterly bookkeeping|Legal review of lease|Cleaning contract, monthly|Transport Dhaka to Chattogram|Photography, half day|Machine calibration|Training workshop, two days|Security guard, night shift|Lift maintenance visit",
}  # fmt: skip

LABELS_EN = {
    "title": ["INVOICE", "Invoice", "TAX INVOICE", "Tax Invoice", "SALES INVOICE"],
    "number": ["Invoice No", "Invoice Number", "Invoice #", "Inv. No.", "Invoice No.", "Document No"],
    "date": ["Invoice Date", "Date", "Date of Issue", "Issued", "Dated"],
    "due": ["Due Date", "Payment Due", "Pay by"],
    "order": ["PO Number", "Order No", "Your Ref", "P.O. No."],
    "customer_id": ["Customer No", "Account No", "Client ID"],
    "bill_to": ["Bill To", "Billed To", "Invoice To", "Sold To", "Customer"],
    "ship_to": ["Ship To", "Deliver To"],
    "desc": ["Description", "Item", "Particulars", "Item Description", "Product"],
    "qty": ["Qty", "Quantity", "Qty."],
    "price": ["Unit Price", "Price", "Rate", "Unit Cost"],
    "amount": ["Amount", "Line Total", "Total", "Ext. Price"],
    "subtotal": ["Subtotal", "Sub Total", "Net Total", "Net Amount", "Sub-total"],
    "tax": ["VAT", "GST", "Sales Tax", "Tax"],
    "total": ["Total", "Grand Total", "Total Due", "Amount Due", "Invoice Total", "Balance Due"],
    "discount": ["Discount", "Less Discount"],
    "shipping": ["Shipping", "Freight", "Delivery"],
}
LABELS_HELD_OUT = {
    **LABELS_EN,
    "title": ["Statement of Charges", "INVOICE", "Commercial Invoice"],
    "number": ["Our invoice reference", "Tax invoice number", "Document number", "Inv #"],
    "date": ["Tax point date", "Invoiced on", "Bill date"],
    "bill_to": ["Prepared for", "Client", "Charge to"],
    "desc": ["Details of supply", "Work performed", "Goods"],
    "price": ["Each", "Unit rate"],
    "amount": ["Value", "Net value"],
    "subtotal": ["Goods total", "Total before tax", "Total excl. VAT"],
    "tax": ["VAT amount", "Tax total", "Total GST"],
    "total": ["Total payable", "Amount payable", "Total incl. VAT", "Please pay"],
}
LABELS_DE = {
    **LABELS_EN, "title": ["Rechnung"], "number": ["Rechnungsnr.", "Rechnungsnummer", "Rechnung Nr."],
    "date": ["Rechnungsdatum", "Datum"], "due": ["Fälligkeitsdatum"], "order": ["Bestellnummer"],
    "customer_id": ["Kundennr."], "bill_to": ["Rechnung an", "Kunde"], "ship_to": ["Lieferadresse"],
    "desc": ["Beschreibung", "Bezeichnung"], "qty": ["Menge"], "price": ["Einzelpreis"], "amount": ["Betrag", "Gesamtpreis"],
    "subtotal": ["Zwischensumme", "Nettobetrag"], "tax": ["MwSt.", "USt."], "total": ["Gesamtbetrag", "Rechnungsbetrag"],
    "discount": ["Rabatt"], "shipping": ["Versand"],
}  # fmt: skip
LABELS_FR = {
    **LABELS_EN, "title": ["FACTURE"], "number": ["Facture N°", "Numéro de facture"], "date": ["Date de facture", "Date"],
    "due": ["Échéance"], "order": ["Commande"], "customer_id": ["Client N°"], "bill_to": ["Facturé à", "Client"],
    "ship_to": ["Adresse de livraison"], "desc": ["Désignation"], "qty": ["Quantité"], "price": ["Prix unitaire"],
    "amount": ["Montant"], "subtotal": ["Total HT", "Sous-total"], "tax": ["TVA"], "total": ["Total TTC", "Net à payer"],
    "discount": ["Remise"], "shipping": ["Frais de port"],
}  # fmt: skip


@dataclass(frozen=True)
class Template:
    name: str
    labels: dict
    header: str  # left | right | centre | band
    meta: str  # inline | pairs | stacked | grid | sentence
    parties: str  # side | customer_right | stacked | letter
    totals: str  # right | table | left | boxed | top | stacked
    font: str
    grid: bool
    numbers: str  # en | de | fr | in
    dates: str
    page: tuple = A4


TRAIN = [
    Template("plain", LABELS_EN, "left", "inline", "side", "right", "Helvetica", False, "en", "%d/%m/%Y"),
    Template("ruled", LABELS_EN, "right", "pairs", "stacked", "right", "Times-Roman", True, "en", "%d %b %Y"),
    Template("us_letter", LABELS_EN, "left", "stacked", "side", "table", "Helvetica", True, "en", "%m/%d/%Y", LETTER),
    Template("centred", LABELS_EN, "centre", "inline", "stacked", "right", "Times-Roman", False, "en", "%d-%m-%Y"),
    Template("typewriter", LABELS_EN, "left", "pairs", "customer_right", "right", "Courier", False, "en", "%Y-%m-%d"),
    Template("german", LABELS_DE, "right", "pairs", "stacked", "right", "Helvetica", False, "de", "%d.%m.%Y"),
    Template("french", LABELS_FR, "left", "inline", "customer_right", "right", "Times-Roman", True, "fr", "%d/%m/%Y"),
    Template("south_asia", LABELS_EN, "centre", "pairs", "side", "table", "Helvetica", True, "in", "%d-%b-%Y"),
    Template("banded", LABELS_EN, "band", "stacked", "side", "right", "Helvetica", True, "en", "%B %d, %Y", LETTER),
    Template("compact", LABELS_EN, "left", "inline", "customer_right", "table", "Courier", True, "en", "%d.%m.%Y"),
    Template("boxed", LABELS_EN, "centre", "pairs", "side", "boxed", "Helvetica", True, "en", "%d/%m/%Y"),
    Template("boxed_band", LABELS_EN, "band", "inline", "letter", "boxed", "Courier", False, "en", "%b %d, %Y", LETTER),
]
HELD_OUT = [
    Template("held_letter", LABELS_HELD_OUT, "right", "grid", "letter", "left", "Times-Roman", False, "en", "%d %B %Y"),
    Template("held_euro", LABELS_HELD_OUT, "left", "grid", "stacked", "left", "Helvetica", True, "de", "%d.%m.%Y"),
    Template("held_summary", LABELS_HELD_OUT, "left", "sentence", "customer_right", "top", "Helvetica", False, "en", "%d %b %Y"),
    Template("held_split", LABELS_HELD_OUT, "centre", "sentence", "letter", "stacked", "Times-Roman", True, "en", "%d/%m/%Y"),
]  # fmt: skip


def remix(rng: random.Random, t: Template) -> Template:
    """A training template with its parts shuffled, drawn only from parts the training set already
    uses. Keeps the ranker from tying a field to one corner of the page."""
    pick = lambda part: getattr(rng.choice(TRAIN), part)  # noqa: E731
    return replace(t, header=pick("header"), meta=pick("meta"), parties=pick("parties"), totals=pick("totals"), font=pick("font"))


@dataclass
class Invoice:
    template: str
    invoice_number: str | None
    invoice_date: date | None
    supplier_name: str
    customer_name: str | None
    subtotal: D
    tax: D
    total: D
    currency: str | None
    items: list[dict]
    shown: dict = field(default_factory=dict)  # details that are printed but not labelled fields
    fault: str | None = None

    def gold(self) -> dict:
        d = asdict(self)
        d.pop("shown")
        d["invoice_date"] = self.invoice_date.isoformat() if self.invoice_date else None
        for k in ("subtotal", "tax", "total"):
            d[k] = str(d[k])
        d["items"] = [{k: str(v) for k, v in i.items()} for i in self.items]
        return d


_FAKERS: dict = {}


def _fake(locale: str, rng: random.Random):
    from faker import Faker

    f = _FAKERS.setdefault(locale, Faker(locale))
    f.seed_instance(rng.randrange(1 << 30))
    return f


SUFFIXES = {
    "en": ["Ltd", "Limited", "Inc.", "LLC", "& Sons", "Trading Co.", "Services", "Supplies Ltd", "Group", ""],
    "de": ["GmbH", "AG", "KG", "GmbH & Co. KG", ""],
    "fr": ["SARL", "SAS", "S.A.", "et Fils", ""],
    "in": ["Pvt. Ltd.", "Enterprise", "Traders", "Limited", "& Co.", "Corporation"],
}
WORDS = (
    "North Harbour|Meridian|Oakfield|Riverside|Summit|Bluegate|Pioneer|Evergreen|Karnaphuli|Delta|Silverline|Crescent|"
    "Orchid|Lakeview|Redbrick|Anchor|Highland|Maple|Falcon|Granite|Jamuna|Coral|Westbrook|Eastern|Union|Padma|Sterling|"
    "Kingsway|Harvest|Beacon|Ironwood|Castle|Monsoon|Bridgewater|Atlas|Tideway|Foxglove|Larkspur|Quarry|Halcyon"
).split("|")
TRADES = "Office|Foods|Builders|Systems|Logistics|Print|Electric|Textiles|Packaging|Engineering|Design|Steel|Paper|Marine|Catering|Hardware".split(
    "|"
)


def company(rng: random.Random, region: str) -> str:
    roll = rng.random()
    if roll < 0.35:
        f = _fake({"de": "de_DE", "fr": "fr_FR", "in": "en_IN"}.get(region, rng.choice(["en_US", "en_GB"])), rng)
        base = f.last_name()
        if rng.random() < 0.4:
            base += f" {rng.choice(['and', '&'])} {f.last_name()}" if region in ("en", "in") else f" {f.last_name()}"
    elif roll < 0.85:
        base = f"{rng.choice(WORDS)} {rng.choice(TRADES)}"
    else:
        base = rng.choice(WORDS)
    name = f"{base} {rng.choice(SUFFIXES[region])}".strip()
    return name if len(name) > 5 else f"{name} {rng.choice(TRADES)}"


def address(rng, region) -> list[str]:
    f = _fake({"de": "de_DE", "fr": "fr_FR", "in": "en_IN"}.get(region, rng.choice(["en_US", "en_GB"])), rng)
    return [ln for ln in f.address().split("\n") if ln.strip()][:3]


def money(v: D, style: str) -> str:
    s = f"{abs(v):,.2f}"
    if style == "de":
        s = s.replace(",", "_").replace(".", ",").replace("_", ".")
    elif style == "fr":
        s = s.replace(",", " ").replace(".", ",")
    elif style == "in":
        whole, frac = f"{abs(v):.2f}".split(".")
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while head:
            parts.insert(0, head[-2:])
            head = head[:-2]
        s = ",".join([*parts, tail]) + "." + frac
    return ("-" if v < 0 else "") + s


FAULTS = ("total_off", "tax_off", "line_off", "missing_number", "missing_date", "missing_customer")


def make(rng: random.Random, t: Template, fault: str | None = None, lines: int | None = None) -> Invoice:
    region = {"de": "de", "fr": "fr", "in": "in"}.get(t.numbers, "en")
    if t.name.startswith("held"):
        region = "en"
    n = lines or rng.choice([1, 1, 2, 3, 3, 4, 5, 6, 8, 11, 14])
    sector = rng.choice(list(ITEMS))
    pool = ITEMS[sector].split("|")
    items = []
    for i in range(n):
        name = pool[i] if n <= len(pool) and rng.random() < 0.5 else rng.choice(pool)
        q = D(rng.choice([1, 1, 1, 2, 3, 4, 5, 6, 10, 12, 20, 25, 40]))
        if rng.random() < 0.08:
            q += D("0.5")
        p = (D(rng.choice([rng.uniform(1, 30), rng.uniform(20, 400), rng.uniform(300, 4000)]))).quantize(CENT)
        if region == "in":
            p = (p * 20).quantize(CENT)
        items.append({"description": name, "quantity": q, "unit_price": p, "amount": (q * p).quantize(CENT, ROUND_HALF_UP)})

    shown: dict = {"sector": sector}
    gross = sum(i["amount"] for i in items)
    shown["discount"] = (gross * D("0.05")).quantize(CENT) if rng.random() < 0.12 else D(0)
    shown["shipping"] = D(rng.choice(["12.00", "25.50", "60.00", "8.75"])) if rng.random() < 0.15 else D(0)
    rate = D(str(rng.choice({"de": [19, 7], "fr": [20, 10], "in": [5, 15, 18]}.get(region, [0, 5, 6, 7.5, 8.25, 10, 15, 20]))))
    subtotal = gross
    tax = ((gross - shown["discount"]) * rate / 100).quantize(CENT, ROUND_HALF_UP)
    total = gross - shown["discount"] + shown["shipping"] + tax
    shown["rate"] = rate

    code = {"de": "EUR", "fr": "EUR", "in": rng.choice(["INR", "BDT"])}.get(
        "de" if t.numbers == "de" else region, rng.choice(["USD", "GBP", "EUR", "MYR", "SGD", "AUD"])
    )
    mark = rng.choice(["code", "symbol", "heading"])
    sym = {"EUR": "€", "GBP": "£", "MYR": "RM", "BDT": "Tk", "INR": "Rs"}.get(code, "$")
    shown["currency_style"], shown["symbol"] = mark, sym
    gold_currency = None if (mark == "symbol" and sym == "$") else code  # "$" alone does not say which dollar
    shown["code"] = code

    issued = date(2023, 1, 1) + timedelta(days=rng.randrange(1300))
    shown["due"] = issued + timedelta(days=rng.choice([7, 14, 30, 45, 60]))
    number = rng.choice(
        [
            f"INV-{rng.randrange(1000, 99999)}", f"{issued.year}-{rng.randrange(1, 9999):04d}", f"{rng.randrange(10000, 9999999)}", f"{rng.randrange(100, 9999)}",
            f"INV/{issued.year}/{issued.month:02d}/{rng.randrange(1, 999):04d}", f"{rng.choice('ABKRST')}{rng.randrange(100000, 999999)}",
            f"SI{rng.randrange(10000, 99999)}", f"{rng.choice(['CF', 'TX', 'NB', 'HQ'])}-{issued:%y%m}-{rng.randrange(1, 999):03d}",
        ]
    )  # fmt: skip
    inv = Invoice(
        t.name, number, issued, company(rng, region), company(rng, region), subtotal, tax, total, gold_currency, items, shown, fault
    )
    while inv.customer_name == inv.supplier_name:
        inv.customer_name = company(rng, region)

    shown["supplier_address"], shown["customer_address"] = address(rng, region), address(rng, region)
    shown["phone"] = f"+{rng.randrange(1, 99)} {rng.randrange(10, 999)} {rng.randrange(100000, 9999999)}"
    shown["tax_id"] = f"{rng.choice(['GB', 'DE', 'FR', '', ''])}{rng.randrange(10**8, 10**9)}"
    shown["order"] = f"{rng.choice(['PO', 'SO', '', '45'])}{rng.randrange(1000, 999999)}"
    shown["customer_id"] = str(rng.randrange(1000, 99999))
    shown["bank"] = f"{rng.randrange(10**7, 10**8)}"

    step = D(rng.choice(["10.00", "100.00", "9.00", "27.40", "1.35"]))
    if fault == "total_off":
        inv.total += step
    elif fault == "tax_off":
        inv.tax += step
    elif fault == "line_off":
        items[rng.randrange(n)]["amount"] += step
    elif fault == "missing_number":
        inv.invoice_number = None
    elif fault == "missing_date":
        inv.invoice_date = None
    elif fault == "missing_customer":
        inv.customer_name = None
    return inv


# ------------------------------------------------------------------ drawing


def _font(name: str) -> tuple[str, str]:
    """Regular and bold. Base 14 fonts cover Latin-1, which is all these templates print."""
    return {
        "Helvetica": ("Helvetica", "Helvetica-Bold"),
        "Times-Roman": ("Times-Roman", "Times-Bold"),
        "Courier": ("Courier", "Courier-Bold"),
    }[name]


def draw(inv: Invoice, t: Template, rng: random.Random) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=t.page)
    _draw_on(c, inv, t, rng)
    c.save()
    return buf.getvalue()


def _draw_on(c, inv: Invoice, t: Template, rng: random.Random) -> int:
    """Draw one invoice, starting on the current page. Returns how many pages it took."""
    W, H = t.page
    L, R = 46, W - 46
    reg, bold = _font(t.font)
    size = 9 if t.font != "Courier" else 8.2
    lab = {k: rng.choice(v) for k, v in t.labels.items()}
    s = inv.shown
    cur = s["symbol"] if s["currency_style"] == "symbol" else s["code"] if s["currency_style"] == "code" else ""
    fmt = lambda v: money(v, t.numbers)  # noqa: E731

    def priced(v):
        if not cur:
            return fmt(v)
        return f"{fmt(v)} {cur}" if t.numbers in ("de", "fr") else f"{cur}{'' if cur in '$£€' else ' '}{fmt(v)}"

    def text(x, y, v, f=reg, z=size, align="l"):
        c.setFont(f, z)
        v = str(v)
        (c.drawString if align == "l" else c.drawRightString if align == "r" else c.drawCentredString)(x, y, v)

    y = H - 52
    # letterhead
    if t.header == "band":
        c.setFillGray(0.15)
        c.rect(0, H - 78, W, 78, stroke=0, fill=1)
        c.setFillGray(1)
        text(L, H - 44, inv.supplier_name, bold, 16)
        text(R, H - 44, lab["title"], bold, 14, "r")
        c.setFillGray(0)
        y = H - 94
        for ln in [*s["supplier_address"], f"Tel {s['phone']}"]:
            text(L, y, ln)
            y -= 12
    else:
        ax, al = {"left": (L, "l"), "right": (R, "r"), "centre": (W / 2, "c")}[t.header]
        text(ax, y, inv.supplier_name, bold, rng.choice([12, 14, 17]), al)
        y -= 15
        for ln in [*s["supplier_address"], f"Tel {s['phone']}"]:
            text(ax, y, ln, align=al)
            y -= 11.5
        if rng.random() < 0.5:
            text(ax, y, f"{rng.choice(['VAT Reg No', 'GST Reg No', 'Tax ID', 'Company No'])}: {s['tax_id']}", align=al)
            y -= 11.5
        tx, tal = {"left": (R, "r"), "right": (L, "l"), "centre": (W / 2, "c")}[t.header]
        if t.header == "centre":
            y -= 8
            text(tx, y, lab["title"], bold, 13, tal)
            y -= 8
        else:
            text(tx, H - 52, lab["title"], bold, 16, tal)
    y -= 14

    meta = [(lab["number"], inv.invoice_number), (lab["date"], inv.invoice_date.strftime(t.dates) if inv.invoice_date else None)]
    if rng.random() < 0.6:
        meta.append((lab["due"], s["due"].strftime(t.dates)))
    if rng.random() < 0.5:
        meta.append((lab["order"], s["order"]))
    if rng.random() < 0.35:
        meta.append((lab["customer_id"], s["customer_id"]))
    if s["currency_style"] == "heading" and rng.random() < 0.5:
        meta.append(("Currency", s["code"]))
        s["heading_done"] = True
    meta = [m for m in meta if m[1] is not None]
    if rng.random() < 0.3:
        rng.shuffle(meta)

    def totals_rows():
        rows = [(lab["subtotal"], inv.subtotal)]
        if s["discount"]:
            rows.append((lab["discount"], -s["discount"]))
        if s["shipping"]:
            rows.append((lab["shipping"], s["shipping"]))
        rate = f"{s['rate'].normalize():f}"
        rows.append((rng.choice([lab["tax"], f"{lab['tax']} {rate}%", f"{lab['tax']} ({rate}%)", f"{lab['tax']} @ {rate}%"]), inv.tax))
        rows.append((lab["total"], inv.total))
        return rows

    def draw_meta(x, top):
        yy = top
        if t.meta == "inline":
            for k, v in meta:
                text(x, yy, f"{k}: {v}")
                yy -= 13
        elif t.meta == "pairs":
            for k, v in meta:
                text(x, yy, k, bold)
                text(x + 105, yy, v)
                yy -= 13
        elif t.meta == "stacked":
            step = (R - L) / max(len(meta), 1)
            for i, (k, v) in enumerate(meta):
                text(L + i * step, yy, k, bold)
                text(L + i * step, yy - 13, v)
            yy -= 30
        elif t.meta == "sentence":  # number and date run together on one line
            text(x, yy, "   ".join(f"{k} {v}" for k, v in meta[:2]), bold)
            yy -= 13
            if meta[2:]:
                text(x, yy, ", ".join(f"{k} {v}" for k, v in meta[2:]), z=size - 1)
                yy -= 12
        else:  # two by two boxes, label small on top, value underneath
            step = (R - L) / 2
            for i, (k, v) in enumerate(meta):
                bx, by = L + (i % 2) * step, yy - (i // 2) * 30
                c.rect(bx, by - 18, step, 30)
                text(bx + 5, by + 3, k, reg, 6.5)
                text(bx + 5, by - 11, v, bold)
            yy -= ((len(meta) + 1) // 2) * 30 + 4
        return yy

    def block(x, top, label, name, lines, align="l"):
        yy = top
        if label:
            text(x, yy, label + rng.choice(["", ":"]), bold, align=align)
            yy -= 12.5
        if name:
            text(x, yy, name, align=align)
            yy -= 12
        for ln in lines:
            text(x, yy, ln, align=align)
            yy -= 11.5
        return yy

    cname, caddr = inv.customer_name, s["customer_address"] if inv.customer_name else []
    wide_meta = t.meta in ("stacked", "grid")
    if wide_meta:
        y = draw_meta(L, y) - 10
    if t.parties == "side":
        a = block(L, y, lab["bill_to"], cname, caddr) if cname else y
        if cname and rng.random() < 0.6:
            block(L + 180, y, lab["ship_to"], rng.choice([cname, "Main warehouse", "Goods inwards"]), address(rng, "en"))
        b = y if wide_meta else draw_meta(R - 180, y)
        y = min(a, b)
    elif t.parties == "customer_right":
        b = y if wide_meta else draw_meta(L, y)
        a = block(R - 190, y, lab["bill_to"], cname, caddr) if cname else y
        y = min(a, b)
    elif t.parties == "letter":  # envelope window, no label at all half of the time
        if cname:
            y = block(L, y, lab["bill_to"] if rng.random() < 0.5 else None, cname, caddr) - 8
        if not wide_meta:
            y = draw_meta(L, y)
    else:
        if not wide_meta:
            y = draw_meta(L, y) - 8
        if cname:
            if rng.random() < 0.4:
                text(L, y, f"{lab['bill_to']}: {cname}")
                y = block(L, y - 12, None, None, caddr)
            else:
                y = block(L, y, lab["bill_to"], cname, caddr)
    y -= 18

    if t.totals == "top":  # account summary before the detail, as utilities and telecoms do
        for k, v in totals_rows():
            text(L, y, k)
            text(L + 190, y, priced(v), bold, align="r")
            y -= 13
        y -= 14

    # line item table
    numbered = rng.random() < 0.3 and t.name not in ("typewriter", "held_band")
    heading = f" ({s['code']})" if s["currency_style"] == "heading" and not s.get("heading_done") else ""
    cols = [("qty", R - 205), ("price", R - 105), ("amount", R)]
    if t.name in ("typewriter", "held_band"):
        cols = [("qty", L + 30), ("price", R - 105), ("amount", R)]
    dx = L + (22 if numbered else 0) + (45 if cols[0][1] < W / 2 else 0)

    def table_head(y):
        if t.grid:
            c.setFillGray(0.9)
            c.rect(L - 4, y - 5, R - L + 8, 16, stroke=1, fill=1)
            c.setFillGray(0)
        if numbered:
            text(L, y, rng.choice(["#", "No"]), bold)
        text(dx, y, lab["desc"], bold)
        for k, x in cols:
            text(x, y, lab[k] + (heading if k == "amount" else ""), bold, align="r")
        return y - 17

    pages = 1
    y = table_head(y)
    for i, it in enumerate(inv.items):
        if y < 95:
            c.showPage()
            pages += 1
            y = table_head(H - 60)
        if numbered:
            text(L, y, i + 1)
        text(dx, y, it["description"][: 52 if size > 8.5 else 40])
        q = it["quantity"]
        text(cols[0][1], y, f"{q.normalize():f}" if t.numbers in ("en", "in") else f"{q.normalize():f}".replace(".", ","), align="r")
        text(cols[1][1], y, fmt(it["unit_price"]), align="r")
        text(cols[2][1], y, fmt(it["amount"]), align="r")
        if t.grid:
            c.setLineWidth(0.3)
            c.line(L - 4, y - 4, R + 4, y - 4)
        y -= 15
        if rng.random() < 0.08:
            text(dx, y, rng.choice(["Batch 0412, as agreed by phone", "Delivered to site", "Replaces earlier model"]), z=size - 1.2)
            y -= 13

    rows = totals_rows()
    if t.totals == "top":
        rows = []  # already printed above the lines
    if y < 70 + (27 if t.totals == "stacked" else 16) * len(rows):
        c.showPage()
        pages += 1
        y = H - 70
    y -= 8
    if t.totals == "stacked":  # label on one line, figure on the next, right aligned
        for i, (k, v) in enumerate(rows):
            text(R, y, k, reg, 7, "r")
            text(R, y - 11, priced(v), bold if i == len(rows) - 1 else reg, align="r")
            y -= 27
    elif t.totals == "boxed":
        step = (R - L) / len(rows)
        for i, (k, v) in enumerate(rows):
            c.rect(L + i * step, y - 24, step, 34)
            text(L + i * step + 5, y, k, reg, 7)
            text(L + i * step + 5, y - 16, priced(v), bold if i == len(rows) - 1 else reg)
        y -= 44
    else:
        lx, vx = {"right": (R - 190, R), "table": (R - 190, R), "left": (L, L + 220)}.get(t.totals, (L, R))
        for i, (k, v) in enumerate(rows):
            last = i == len(rows) - 1
            if t.totals == "table":
                c.line(L - 4, y - 4, R + 4, y - 4)
                text(R - 105, y, k, bold if last else reg, align="r")
            else:
                text(lx, y, k + (":" if t.meta == "inline" else ""), bold if last else reg)
            text(vx, y, priced(v), bold if last else reg, align="r")
            y -= 15

    y -= 16
    notes = [
        f"Payment within {rng.choice([7, 14, 30, 60])} days. Bank account {s['bank']}, sort code {rng.randrange(10, 99)}-{rng.randrange(10, 99)}-{rng.randrange(10, 99)}.",
        f"Please make cheques payable to {inv.supplier_name}.",
        "Goods remain our property until paid in full.",
        f"Late payments are charged at {rng.choice([1.5, 2, 8])}% per month.",
        "Thank you for your business.",
    ]
    for ln in rng.sample(notes, rng.randrange(1, 4)):
        if y > 30:
            text(L, y, ln, z=size - 1)
            y -= 12
    c.showPage()
    return pages


def bundle(rng: random.Random, templates: list[Template], pages: int) -> tuple[bytes, list[dict]]:
    """One long PDF holding many invoices back to back, the way a scanner or ERP export makes them."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    gold, at = [], 1
    while at <= pages:
        t = rng.choice(templates)
        inv = make(rng, t, lines=rng.choice([None, None, None, 45]) if pages - at > 3 else 2)
        c.setPageSize(t.page)
        n = _draw_on(c, inv, t, rng)
        gold.append({**inv.gold(), "page_from": at, "page_to": at + n - 1})
        at += n
    c.save()
    return buf.getvalue(), gold


# ------------------------------------------------------------------ damage


def scan(pdf: bytes, rng: random.Random, level: str = "normal") -> list:
    """Print and scan: render, tilt, soften, add grain and uneven light. Returns BGR images."""
    import cv2
    import numpy as np
    import pypdfium2 as pdfium

    dpi, tilt, blur, grain, shade = {
        "normal": (200, 0.8, 0.5, 5, 0.06),
        "poor": (150, 2.5, 0.9, 12, 0.22),
    }[level]
    nr = np.random.default_rng(rng.randrange(1 << 30))
    out = []
    doc = pdfium.PdfDocument(pdf)
    for page in doc:
        img = page.render(scale=dpi / 72).to_numpy()[:, :, :3].astype(np.float32)
        h, w = img.shape[:2]
        m = cv2.getRotationMatrix2D((w / 2, h / 2), rng.uniform(-tilt, tilt), rng.uniform(0.97, 1.0))
        img = cv2.warpAffine(img, m, (w, h), borderValue=(250, 250, 250), flags=cv2.INTER_LINEAR)
        img = cv2.GaussianBlur(img, (0, 0), blur)
        ramp = np.linspace(1 - shade * rng.random(), 1, w)[None, :, None] * np.linspace(1, 1 - shade * rng.random(), h)[:, None, None]
        img = img * ramp + nr.normal(0, grain, (h, w, 1))
        img = np.clip(img, 0, 255).astype(np.uint8)
        q = 55 if level == "poor" else 80
        out.append(cv2.imdecode(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])[1], cv2.IMREAD_COLOR))
    return out
