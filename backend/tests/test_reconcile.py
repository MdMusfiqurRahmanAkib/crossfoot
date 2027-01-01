from datetime import date
from decimal import Decimal as D

from crossfoot.reconcile import reconcile, same_party, summarise


def row(number, total="100.00", day=date(2026, 3, 1), supplier="Oakfield Ltd", **kw):
    return {"id": number, "invoice_number": number, "invoice_date": day, "supplier_name": supplier, "customer_name": None,
            "subtotal": None, "tax": None, "total": D(total) if total else None, "currency": "GBP", **kw}  # fmt: skip


def statuses(rows):
    return [(r.status, r.left and r.left["id"], r.right and r.right["id"]) for r in rows]


def test_format_differences_in_the_number_do_not_matter():
    (r,) = reconcile([row("INV-0042")], [row("inv 0042")])
    assert r.status == "match"


def test_differences_are_listed_per_field():
    (r,) = reconcile([row("A1", "100.00")], [row("A1", "190.00", date(2026, 3, 2))])
    assert r.status == "mismatch"
    assert {d["field"] for d in r.differences} == {"invoice_date", "total"}
    assert next(d for d in r.differences if d["field"] == "total")["difference"] == "90.00"


def test_silence_on_one_side_is_not_a_difference():
    (r,) = reconcile([row("A1", tax=D("20"))], [row("A1", supplier=None)])
    assert r.status == "match"


def test_the_other_reading_of_an_ambiguous_date_counts_as_agreement():
    pdf = row("A1", day=date(2024, 4, 3), other_date="2024-03-04")
    assert reconcile([pdf], [row("A1", day=date(2024, 3, 4))])[0].status == "match"
    assert reconcile([pdf], [row("A1", day=date(2024, 3, 5))])[0].status == "mismatch"


def test_near_miss_is_proposed_not_assumed():
    (r,) = reconcile([row("INV-2O44")], [row("INV-2044")])
    assert r.status == "possible" and "look alike" in r.note


def test_unrelated_invoices_are_not_paired_just_because_the_total_is_equal():
    got = reconcile([row("A1001", day=date(2026, 1, 1), supplier="Granite")], [row("ZX-77")])
    assert sorted(s for s, *_ in statuses(got)) == ["only_left", "only_right"]


def test_missing_number_can_still_be_matched_by_everything_else():
    (r,) = reconcile([row(None)], [row("A1")])
    assert r.status == "possible" and "no number" in r.note


def test_double_entry_shows_up_once():
    got = reconcile([row("A1")], [row("A1"), {**row("A1"), "id": "again"}])
    assert sorted(r.status for r in got) == ["duplicate", "match"]


def test_same_short_number_from_two_suppliers_pairs_correctly():
    left = [row("1001", "50", supplier="Granite"), {**row("1001", "70", supplier="Oakfield"), "id": "L2"}]
    right = [{**row("1001", "70", supplier="Oakfield"), "id": "R1"}, {**row("1001", "50", supplier="Granite"), "id": "R2"}]
    assert sorted(statuses(reconcile(left, right))) == [("match", "1001", "R2"), ("match", "L2", "R1")]


def test_company_names():
    assert same_party("Oakfield Office Supplies Ltd.", "OAKFIELD OFFICE SUPPLIES LIMITED")
    assert same_party("Russell and White Inc", "Russel and White Inc.")
    assert not same_party("Delta Foods LLC", "Delta Steel LLC")


def test_totals_add_up_per_currency():
    s = summarise(reconcile([row("A1"), row("A2", "50")], [row("A1")]))
    assert s["totals"] == [{"currency": "GBP", "left": "150.00", "right": "100.00", "difference": "-50.00"}]


def test_five_thousand_rows_stay_quick():
    import time

    left = [row(f"INV-{n}", str(n % 97 + 1)) for n in range(5000)]
    right = [row(f"INV-{n}", str(n % 97 + 1)) for n in range(40, 5040)]
    t = time.time()
    got = reconcile(left, right)
    assert sum(r.status == "match" for r in got) == 4960
    assert time.time() - t < 20
