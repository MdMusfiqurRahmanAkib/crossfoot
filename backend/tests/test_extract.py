import random
from datetime import date
from decimal import Decimal as D

import pytest

from crossfoot.extract.candidates import Context
from crossfoot.extract.ranker import ranker
from crossfoot.extract.records import extract_pages, extract_sheet
from crossfoot.extract.segment import split
from crossfoot.extract.tables import heading_roles, line_items, register_header
from crossfoot.extract.values import AMOUNT, find_dates, match_amount
from crossfoot.ingest import pdf
from crossfoot.layout import Page, Word
from evaluation import samples, synth
from evaluation.matching import same, squash

FIELDS = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")


@pytest.fixture
def pages(tmp_path):
    def read(data):
        p = tmp_path / "x.pdf"
        p.write_bytes(data)
        return [page for _, page in pdf.read_pages(p, 1, pdf.count_pages(p))]

    return read


def typed(text: str) -> Page:
    """A page from plain text. Three spaces or more separate columns."""
    words = []
    for r, line in enumerate(text.strip("\n").split("\n")):
        x = 20.0
        for part in line.split(" "):
            if part:
                words.append(Word(part, x, 20 + r * 16, x + 6 * len(part), 32 + r * 16))
            x += 6 * (len(part) + 1)
    return Page(1, 600, 800, words, "text")


@pytest.mark.parametrize("template", [t.name for t in synth.TRAIN])
def test_all_fields_of_every_known_template(pages, invoice, template):
    inv, data = invoice(template, lines=4, seed=21)
    (rec,) = extract_pages(pages(data))
    gold = inv.gold()
    got = {f: rec.value(f).isoformat() if isinstance(rec.value(f), date) else rec.value(f) for f in FIELDS}
    assert {f: got[f] for f in FIELDS if not same(f, got[f], gold[f])} == {}
    assert [(i.quantity, i.unit_price, i.amount) for i in rec.items] == [(i["quantity"], i["unit_price"], i["amount"]) for i in inv.items]


def test_published_values_are_always_printed_on_the_page(pages):
    """The promise behind the whole design: no value without a source. 60 invoices, a third of them
    with something missing or wrong, on familiar and unfamiliar layouts."""
    rng = random.Random(404)
    for k in range(60):
        t = rng.choice(synth.TRAIN + synth.HELD_OUT)
        inv = synth.make(rng, t, rng.choice(synth.FAULTS) if k % 3 == 0 else None)
        ps = pages(synth.draw(inv, t, rng))
        text = "\n".join(p.text for p in ps)
        mark = Context(ps).mark
        figures = {match_amount(m, mark) for m in AMOUNT.finditer(text)}
        dates = {x for ln in text.split("\n") for d in find_dates(ln) for x in (d.value, d.other)}
        for rec in extract_pages(ps):
            for f in ("subtotal", "tax", "total"):
                assert rec.value(f) is None or rec.value(f) in figures
            for f in ("invoice_number", "supplier_name", "customer_name"):
                assert rec.value(f) is None or squash(rec.value(f)) in squash(text)
            assert rec.value("invoice_date") is None or rec.value("invoice_date") in dates


@pytest.mark.parametrize(
    "fault, field", [("missing_number", "invoice_number"), ("missing_date", "invoice_date"), ("missing_customer", "customer_name")]
)
def test_a_missing_field_stays_empty(pages, invoice, fault, field):
    for seed in range(5):
        (rec,) = extract_pages(pages(invoice("plain", fault, seed=seed)[1]))
        assert rec.value(field) is None


def test_wrong_arithmetic_is_passed_on_untouched(pages, invoice):
    inv, data = invoice("plain", "total_off", seed=9)
    (rec,) = extract_pages(pages(data))
    assert (rec.value("subtotal"), rec.value("tax"), rec.value("total")) == (inv.subtotal, inv.tax, inv.total)
    assert inv.subtotal + inv.tax != inv.total


def test_ambiguous_date_is_marked_down_and_keeps_both_readings():
    page = typed(
        """
Oakfield Supplies
Invoice No 1002      Invoice Date 03/04/2024
Bill To
Taylor Limited
Subtotal      100.00
Tax      20.00
Total      120.00"""
    )
    (rec,) = extract_pages([page])
    f = rec.fields["invoice_date"]
    assert {str(f.value), f.guess} == {"2024-04-03", "2024-03-04"}
    assert f.confidence < 0.8
    assert rec.fields["currency"].value is None


def test_every_field_says_where_it_came_from(pages, invoice):
    _, data = invoice("ruled")
    ps = pages(data)
    (rec,) = extract_pages(ps)
    for name in ("invoice_number", "total", "supplier_name"):
        f = rec.fields[name]
        x0, y0, x1, y1 = f.box
        inside = [w.text for w in ps[f.page - 1].words if w.x0 < x1 and w.x1 > x0 and y0 < w.cy < y1]
        assert squash(f.raw) in squash("".join(inside))


# ---------------------------------------------------------------- many invoices, many pages


def test_a_bundle_is_cut_at_the_right_pages(pages):
    data, gold = synth.bundle(random.Random(12), synth.TRAIN, 24)
    groups = split(pages(data))
    assert [(g[0].number, g[-1].number) for g in groups] == [(g["page_from"], g["page_to"]) for g in gold]


def test_lines_continue_over_pages(pages, invoice):
    inv, data = invoice("ruled", lines=60)
    ps = pages(data)
    assert len(ps) >= 2
    items = line_items(Context(ps))
    assert len(items) == 60 and sum(i.amount for i in items) == inv.subtotal


def test_a_statement_gives_one_record_per_row(pages):
    rows = [
        {"invoice_number": f"KP-{n}", "invoice_date": f"2026-02-{n - 99:02d}", "subtotal": "10.00", "tax": "2.00", "total": "12.00"}
        for n in range(100, 112)
    ]
    recs = extract_pages(pages(samples.statement_pdf(rows, "Kingsway Print Limited")))
    assert [r.value("invoice_number") for r in recs] == [r["invoice_number"] for r in rows]
    assert {r.kind for r in recs} == {"register_row"}
    assert recs[3].value("invoice_date") == date(2026, 2, 4)


def test_a_letter_gives_no_record():
    page = typed("Dear Sir or Madam\nthank you for your visit last week\nWe look forward to seeing you again\nKind regards\nAnna Smith")
    assert extract_pages([page]) == []


# ---------------------------------------------------------------- tables


def test_heading_roles():
    assert heading_roles(["Description", "Qty", "Unit Price", "Amount (EUR)", "Banana"]) == [
        "description",
        "quantity",
        "unit_price",
        "amount",
        None,
    ]


def test_register_headings():
    assert register_header(["Invoice No", "Invoice Date", "Supplier", "Net Amount", "VAT", "Invoice Total", "Currency"]) == {
        0: "invoice_number", 1: "invoice_date", 2: "supplier_name", 3: "subtotal", 4: "tax", 5: "total", 6: "currency",
    }  # fmt: skip
    assert register_header(["Name", "Phone", "City"]) is None


def at(row):
    return 1, row


def test_sheet_register_skips_title_blank_and_total_rows():
    rows = [
        ["Purchases March", None, None],
        [None, None, None],
        ["Invoice No", "Supplier", "Total"],
        ["00417", "Oakfield", D("120")],
        ["A-2", "Granite", "1,250.50"],
        [None, None, None],
        ["Total", None, D("1370.50")],
    ]
    recs = extract_sheet(rows, at)
    assert [(r.value("invoice_number"), r.value("total")) for r in recs] == [("00417", D("120")), ("A-2", D("1250.50"))]
    assert recs[0].fields["total"].cell == [3, 2]


def test_sheet_with_one_row_per_line_groups_by_invoice():
    rows = [
        ["Invoice No", "Description", "Qty", "Unit Price", "Amount", "Invoice Total"],
        ["A1", "Paper", D(2), D(5), D(10), D(16)],
        ["A1", "Ink", D(1), D(6), D(6), D(16)],
        ["A2", "Desk", D(1), D(90), D(90), D(90)],
    ]
    recs = extract_sheet(rows, at)
    assert [(r.value("invoice_number"), len(r.items), r.value("total")) for r in recs] == [("A1", 2, D(16)), ("A2", 1, D(90))]


def test_text_where_a_number_belongs_is_not_guessed():
    recs = extract_sheet([["Invoice No", "Supplier", "Total"], ["A1", "Oakfield", "see attached"], ["A2", "Granite", D(5)]], at)
    f = recs[0].fields["total"]
    assert f.value is None and f.raw == "see attached" and f.note == "not a number"


# ---------------------------------------------------------------- the model file


def test_json_trees_match_scikit_learn():
    np = pytest.importorskip("numpy")
    ensemble = pytest.importorskip("sklearn.ensemble")
    from crossfoot.extract.ranker import Trees
    from evaluation.train import export

    rng = np.random.default_rng(0)
    X = rng.normal(size=(600, 5))
    y = X[:, 0] * X[:, 1] + X[:, 2] > 0
    model = ensemble.HistGradientBoostingClassifier(max_iter=20, random_state=0).fit(X, y)
    assert np.allclose(Trees(export(model)).predict(X), model.predict_proba(X)[:, 1], atol=1e-4)


def test_model_covers_every_field():
    fields = {*FIELDS} - {"currency"}
    assert set(ranker().models["invoice"]) == fields == set(ranker().calibration["invoice"])
    assert set(ranker().models["receipt"]) == {"supplier_name", "invoice_date", "total"} == set(ranker().calibration["receipt"])


def test_two_lengths_of_one_name_are_not_rivals():
    from crossfoot.extract.candidates import Candidate
    from crossfoot.extract.ranker import rival

    def c(value, line):
        return Candidate(value, value, 1, line, (0, 0, 1, 1), 1.0)

    ranked = [(c("Oakfield Trading Ltd", 0), 0.6), (c("Oakfield", 0), 0.5), (c("Granite Group", 7), 0.2)]
    assert rival(ranked)[0].value == "Granite Group"
