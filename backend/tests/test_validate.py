from datetime import date
from decimal import Decimal as D

import pytest

from crossfoot.extract.records import FIELDS, Field, LineItem, Record
from crossfoot.validate import needs_review, validate

TODAY = date(2026, 6, 1)


def record(kind="invoice", items=(), extras=None, **values) -> Record:
    base = {"invoice_number": "A1", "invoice_date": date(2026, 5, 1), "supplier_name": "Oakfield", "customer_name": "Taylor",
            "subtotal": D("100.00"), "tax": D("20.00"), "total": D("120.00"), "currency": "GBP"}  # fmt: skip
    base |= values
    return Record(kind, 1, 1, {f: Field(base[f], 0.99 if base[f] is not None else 0) for f in FIELDS}, list(items), extras or {})


def line(q, p, a):
    return LineItem("x", *(D(v) if v is not None else None for v in (q, p, a)))


def rules(rec):
    return {i.rule for i in validate(rec, TODAY)}


def test_a_consistent_invoice_is_clean():
    rec = record(items=[line("2", "30", "60"), line("1", "40", "40")])
    assert validate(rec, TODAY) == []


@pytest.mark.parametrize("name", ["invoice_number", "invoice_date", "supplier_name", "total"])
def test_missing_essentials_are_errors(name):
    (i,) = [i for i in validate(record(**{name: None}), TODAY) if i.rule == "missing_field"]
    assert (i.severity, i.field) == ("error", name)


def test_receipts_need_neither_customer_nor_number():
    rec = record("receipt", customer_name=None, invoice_number=None)
    assert not needs_review(validate(rec, TODAY))


def test_total_mismatch_says_what_was_expected():
    (i,) = validate(record(total=D("125.00")), TODAY)
    assert (i.rule, i.expected, i.found) == ("total_mismatch", "120.00", "125.00")


@pytest.mark.parametrize(
    "extras, total",
    [
        ({"discount": D("-5")}, "115.00"),
        ({"discount": D("5")}, "115.00"),
        ({"shipping": D("8")}, "128.00"),
        ({"rounding": D("-0.02")}, "119.98"),
    ],
)
def test_printed_adjustments_are_taken_into_account(extras, total):
    assert "total_mismatch" not in rules(record(total=D(total), extras=extras))


def test_an_adjustment_cannot_explain_an_unrelated_gap():
    assert "total_mismatch" in rules(record(total=D("133.00"), extras={"shipping": D("8")}))


def test_rounding_of_a_cent_is_tolerated():
    assert rules(record(total=D("120.01"))) == set()
    assert rules(record(total=D("120.05"))) == {"total_mismatch"}


def test_lines_against_subtotal_and_line_arithmetic():
    assert rules(record(items=[line("2", "30", "60"), line("1", "39", "39")])) == {"lines_mismatch"}
    assert rules(record(items=[line("2", "30", "50"), line("1", "50", "50")])) == {"line_arithmetic"}


def test_tax_inclusive_prices_are_information_not_an_error():
    found = validate(record(subtotal=D("120.00")), TODAY)
    assert [i.rule for i in found] == ["tax_inclusive"] and not needs_review(found)


@pytest.mark.parametrize(
    "values, rule",
    [
        ({"invoice_date": date(2026, 7, 1)}, "future_date"),
        ({"invoice_date": date(2001, 7, 1)}, "old_date"),
        ({"total": D("-120"), "subtotal": D("-100"), "tax": D("-20")}, "negative_amount"),
        ({"tax": D("60"), "total": D("160")}, "tax_rate"),
        ({"total": D("0"), "subtotal": None, "tax": None}, "zero_total"),
    ],
)
def test_implausible_values(values, rule):
    assert rule in rules(record(**values))


def test_credit_notes_may_be_negative():
    assert "negative_amount" not in rules(record("credit_note", total=D("-120"), subtotal=D("-100"), tax=D("-20")))


def test_uncertain_values_are_flagged_until_a_person_confirms():
    rec = record()
    rec.fields["supplier_name"].confidence = 0.6
    assert rules(rec) == {"low_confidence"}
    rec.fields["supplier_name"].source = "person"
    assert rules(rec) == set()


def test_a_withheld_guess_is_shown_with_the_finding():
    rec = record(total=None)
    rec.fields["total"].guess = "RM 98.00"
    (i,) = [i for i in validate(rec, TODAY) if i.field == "total"]
    assert i.found == "RM 98.00" and "RM 98.00" in i.message


def test_a_register_is_only_judged_by_its_own_columns():
    rec = record("register_row", invoice_date=None, supplier_name=None, customer_name=None, currency=None, subtotal=None, tax=None)
    rec.columns = {"invoice_number", "total"}
    assert validate(rec, TODAY) == []
    rec.columns.add("invoice_date")
    assert rules(rec) == {"missing_field"}
