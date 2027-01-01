"""What the words next to a value tell us about it.

Phrases are stored folded (lower case, no accents). A longer phrase hides a shorter one inside
it, which is what keeps "sub total" from counting as "total" and "due date" as "date".
"""

from __future__ import annotations

import re
from functools import lru_cache

from rapidfuzz import fuzz

from .values import fold

LABELS: dict[str, str] = {
    "number": "invoice no|invoice number|invoice num|invoice #|invoice id|inv no|inv #|inv number|invoice ref|"
    "tax invoice no|tax invoice|invoice|inv|document no|document number|doc no|doc number|bill no|bill number|bill #|"
    "receipt no|receipt number|receipt #|rcpt no|receipt|slip no|trans no|transaction no|cash bill|cb no|our ref|"
    "rechnung nr|rechnungsnr|rechnungsnummer|rechnung|facture no|facture n|numero de facture|facture|factuur|"
    "factuurnummer|factuurnr|factura no|factura n|numero de factura|factura|fattura n|numero fattura|fattura|invoice reference|voucher no",
    "date": "invoice date|date of issue|issue date|issued on|issued|date issued|bill date|receipt date|billing date|inv date|"
    "document date|doc date|dated|date|rechnungsdatum|datum|date de facture|date de la facture|date facture|factuurdatum|"
    "factuur datum|fecha de factura|fecha|data fattura|data|tax date|invoiced on|tarikh",
    "due_date": "due date|payment due|due on|due by|pay by|pay before|payable by|falligkeitsdatum|fallig am|echeance|"
    "date d echeance|vervaldatum|fecha de vencimiento|vencimiento|scadenza|zahlungsziel|valid until|expiry",
    "other_date": "delivery date|order date|ship date|shipped on|service period|period|from date|to date|print date|"
    "po date|date of supply|lieferdatum|bestelldatum|date of birth|check in|check out|statement date",
    "order": "po number|po no|p o no|purchase order|order no|order number|order id|order #|order|your ref|reference no|"
    "reference|ref no|ref|bestellnummer|commande|customer ref|contract no|job no|delivery note|do no|quote no|quotation",
    "party_id": "customer no|customer number|customer id|customer code|client id|client no|account no|account number|account|"
    "acct no|kundennr|kundennummer|klant|klantnummer|member no|cashier|salesperson|table|terminal|counter|user",
    "tax_id": "vat no|vat number|vat reg no|vat id|gst no|gst id|gst reg no|gst reg|gstin|tax id|tax reg|tin|bin|ein|abn|"
    "company no|company reg|co reg no|reg no|registration no|roc no|btw nummer|ust id|ust idnr|steuernummer|siret|siren|kvk|"
    "pan|cin|iban|bic|swift|bank account|sort code|routing",
    "contact": "tel|telephone|phone|fax|mobile|email|e mail|web|website|www|hotline|contact|call",
    "page": "page|seite|pagina|sheet",
    "subtotal": "subtotal|sub total|net total|net amount|total net|net|amount before tax|total before tax|total excl|"
    "total excluding|total excl gst|total excluding gst|total excl tax|taxable amount|taxable value|total amount excl gst|untaxed amount|goods total|"
    "merchandise total|items total|zwischensumme|nettobetrag|netto|summe netto|total ht|montant ht|sous total|subtotaal|"
    "base imponible|imponibile|grondslag|amount excl|exclusive of tax|gross value of goods|value of supply",
    "tax": "vat|gst|sales tax|tax amount|total tax|tax total|tax|gst amount|vat amount|total gst|total vat|service tax|sst|"
    "igst|cgst|sgst|hst|pst|mwst|ust|umsatzsteuer|mehrwertsteuer|tva|montant tva|btw|btw bedrag|iva|gst payable|tax amt",
    "total": "total|grand total|total amount|total due|amount due|balance due|total payable|amount payable|net payable|"
    "invoice total|total incl|total including|total inclusive|total incl gst|total inclusive of gst|total including gst|"
    "total incl tax|total sales|total sales inclusive|total sales incl gst|total sales inclusive gst|total inclusive gst|total amount incl gst|total amount inclusive of gst|total amount inclusive gst|total rm|total amt|amount to pay|to pay|please pay|"
    "gesamtbetrag|gesamt|gesamtsumme|rechnungsbetrag|bruttobetrag|total ttc|montant ttc|net a payer|totaal|factuur totaal|"
    "importe total|total factura|totale|totale fattura|total a pagar|nett total|net total payable|bill total|total charge|rounded total|total rounded|total after adj|total after rounding|after rounding|after adj|total after adj incl gst|total incl of gst|"
    "total amount payable|balance|amount owing|payable",
    "paid": "cash|cash tendered|tendered|amount paid|paid|payment|payment received|visa|mastercard|master|credit card|"
    "debit|deposit|received|bargeld|gegeben|paid amount|cash received|advance",
    "change": "change|change due|ruckgeld|cash back|baki",
    "discount": "discount|less|disc|rabatt|remise|korting|descuento|sconto|trade discount|savings|you saved",
    "shipping": "shipping|freight|delivery charge|delivery|postage|handling|shipping and handling|versand|versandkosten|"
    "frais de port|verzendkosten|carriage|transport|service charge|serv charge|svc charge|surcharge|packing",
    "rounding": "rounding|rounding adj|rounding adjustment|round off|rundung|round adj|rounding adjust",
    "quantity": "qty|quantity|menge|quantite|aantal|hoeveelheid|cantidad|hours|hrs|units|pcs|nos|total qty|total quantity|"
    "item count|items|no of items|total items|stuck|quantita",
    "unit_price": "unit price|price|rate|unit cost|u price|price each|each|einzelpreis|preis|vk preis|prix unitaire|prix|p u|"
    "prijs|precio|precio unitario|prezzo|unit rate|cost|unit|s price|u p",
    "amount": "amount|line total|ext price|extended|extended price|extension|betrag|zeilenbetrag|montant|bedrag|importe|importo|amt|value|"
    "line amount|total price|amount rm|amount usd|amount eur|net value|gesamtpreis",
    "description": "description|item|items|item description|particulars|product|product name|details|service|services|"
    "description of goods|description of service|goods description|beschreibung|artikel|bezeichnung|designation|libelle|omschrijving|"
    "descripcion|concepto|descrizione|work performed|activity|article",
    "code": "code|item code|sku|item no|product code|part no|art no|hsn|hsn code|sac|no|sl|sl no|s no|#|pos|line|ln|serial|hsn sac|item #|ref code",
    "bill_to": "bill to|billed to|invoice to|invoiced to|sold to|customer|customer name|client|client name|buyer|attention|attn|"
    "to|m s|messrs|rechnung an|kunde|facture a|client nom|factuuradres|facturar a|cliente|guest name|billing address|"
    "recipient|account name|charge to|prepared for|factureren aan|destinataire|rechnungsempfanger|purchaser|payer",
    "ship_to": "ship to|shipped to|deliver to|delivery address|shipping address|consignee|lieferadresse|afleveradres|"
    "adresse de livraison|enviar a|site|delivered to",
    "supplier": "from|supplier|supplier name|vendor|vendor name|seller|sold by|issued by|remit to|pay to|payee|bill from|biller|"
    "make cheques payable to|make checks payable to|cheque payable to|lieferant|fournisseur|leverancier|proveedor|fornitore|"
    "company|merchant|service provider|issuer",
}  # fmt: skip

PHRASES: list[tuple[tuple[str, ...], str]] = sorted(
    ((tuple(p.split()), name) for name, ps in LABELS.items() for p in set(ps.split("|"))),
    key=lambda t: (-len(t[0]), -sum(map(len, t[0]))),
)
_BY_FIRST: dict[str, list[tuple[tuple[str, ...], str]]] = {}
for _toks, _name in PHRASES:
    _BY_FIRST.setdefault(_toks[0], []).append((_toks, _name))
_LONG_SINGLE = {t[0]: n for t, n in PHRASES if len(t) == 1 and len(t[0]) >= 5}

NAMES = list(LABELS)


@lru_cache(maxsize=200_000)
def tokens(text: str) -> tuple[str, ...]:
    text = re.sub(r"(?<=[a-z])(?=(?:No|Date|Number|Total|Amount)\b)", " ", text)  # InvoiceNo
    s = re.sub(r"\b(invoice|document|receipt|bill|order|doc|inv|slip)(no|date)\b", r"\1 \2", fold(text))
    s = s.replace("sub-total", "subtotal").replace("&", " and ").replace("lnv", "inv")
    s = re.sub(r"\bn[o0]\b\.?|n[°º]|\bnr\b\.?", " no ", s)
    s = re.sub(r"#", " # ", s)
    s = re.sub(r"\b([a-z])\.([a-z])\.", r"\1 \2 ", s)
    return tuple(re.findall(r"[a-z]+|#|\d+", s))


@lru_cache(maxsize=200_000)
def find(text: str) -> tuple[tuple[str, int, int, float], ...]:
    """All labels in a piece of text as (name, first token, last token + 1, strength)."""
    toks = tokens(text)
    used = [False] * len(toks)
    hits = []
    spans = []
    for i, tok in enumerate(toks):
        for phrase, name in _BY_FIRST.get(tok, ()):
            if toks[i : i + len(phrase)] == phrase:
                spans.append((len(phrase), i, name, 1.0))
        if tok not in _BY_FIRST and len(tok) >= 5:
            # one misread letter in a longish word: "lnvoice", "T0tal" is handled by tokens()
            for known, name in _LONG_SINGLE.items():
                if abs(len(known) - len(tok)) <= 1 and fuzz.ratio(known, tok) >= 84:
                    spans.append((1, i, name, 0.8))
                    break
    for n, i, name, strength in sorted(spans, key=lambda s: -s[0]):
        taken = [used[j] for j in range(i, i + n)]
        same_span = any(h[1] == i and h[2] == i + n for h in hits)
        if not any(taken) or same_span:
            hits.append((name, i, i + n, strength))
            for j in range(i, i + n):
                used[j] = True
    return tuple(hits)


@lru_cache(maxsize=200_000)
def scores(text: str) -> dict[str, float]:
    """Label strengths for the text that leads up to a value. Closer to the end counts more."""
    toks = tokens(text)
    out: dict[str, float] = {}
    for name, _, end, strength in find(text):
        s = strength / (1 + 0.25 * (len(toks) - end))
        if s > out.get(name, 0):
            out[name] = s
    return out


def is_heading_word(text: str) -> bool:
    """True for a cell that is only label text, such as INVOICE or Bill To."""
    toks = tokens(text)
    if not toks:
        return True
    covered = sum(e - s for _, s, e, _ in find(text))
    return covered >= len(toks) - 0.5
