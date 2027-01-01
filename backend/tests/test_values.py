from datetime import date
from decimal import Decimal as D

import pytest

from crossfoot.extract import labels
from crossfoot.extract.values import (
    AMOUNT,
    day_first_evidence,
    decimal_mark,
    find_currency,
    find_dates,
    match_amount,
    parse_amount,
)


@pytest.mark.parametrize(
    "text, value",
    [
        ("$ 1,234.50", "1234.50"),
        ("1.234,50 EUR", "1234.50"),
        ("1 234,50", "1234.50"),
        ("1,23,456.00", "123456.00"),  # lakh grouping
        ("1'234.50", "1234.50"),
        ("RM1,250.80", "1250.80"),
        ("(12.00)", "-12.00"),
        ("12.00-", "-12.00"),
        ("USD-20.00", "-20.00"),
        ("66.911.80", "66911.80"),  # OCR read the comma as a point
        ("0,00", "0.00"),
    ],
)
def test_amount_formats(text, value):
    assert parse_amount(text) == D(value)


@pytest.mark.parametrize("text", ["15%", "12/03/2024", "10:45", "INV-2044", "two", "3 x 4.00"])
def test_things_that_are_not_one_amount(text):
    assert parse_amount(text) is None


def test_lone_separator_follows_the_rest_of_the_document():
    european = decimal_mark(["12,50", "1.300,00"])
    english = decimal_mark(["12.50", "1,300.00"])
    read = lambda mark: match_amount(AMOUNT.search("1.234"), mark)  # noqa: E731
    assert read(european) == D("1234")
    assert read(english) == D("1.234")


@pytest.mark.parametrize(
    "text, iso",
    [
        ("25/12/2018 8:13", "2018-12-25"),
        ("7. Mai 2014", "2014-05-07"),
        ("Jan 1, 2016", "2016-01-01"),
        ("07DEC17", "2017-12-07"),
        ("2023-03-01", "2023-03-01"),
        ("31.05.14", "2014-05-31"),
        ("1 de marzo de 2024", "2024-03-01"),
        ("Date :10-03-201823:03:06", "2018-03-10"),  # no space before the time
    ],
)
def test_date_formats(text, iso):
    assert [d.value.isoformat() for d in find_dates(text)] == [iso]


def test_impossible_date_is_not_repaired():
    assert find_dates("31/02/2024") == []


def test_swappable_date_reports_both_readings():
    d = find_dates("03/04/2024")[0]
    assert (d.value, d.other) == (date(2024, 4, 3), date(2024, 3, 4))


@pytest.mark.parametrize(
    "texts, currency, expected",
    [
        (["03/04/2024", "25/04/2024"], None, (True, "seen")),
        (["03/04/2024", "04/25/2024"], None, (False, "seen")),
        (["03/04/2024"], "GBP", (True, "currency")),
        (["03/04/2024"], "USD", (False, "none")),
        (["03/04/2024"], None, (True, "none")),
    ],
)
def test_day_month_order_comes_from_evidence(texts, currency, expected):
    assert day_first_evidence(texts, currency) == expected


def test_a_sort_code_is_no_evidence_about_dates():
    assert day_first_evidence(["Invoice Date 10/06/2025", "Due 11/20/2025", "sort code 20-10-33"], "GBP") == (False, "seen")


def test_date_followed_by_a_comma():
    assert [d.raw for d in find_dates("Due 13/04/2025, PO 88")] == ["13/04/2025"]


def test_us_paper_overrules_the_currency_but_settles_nothing():
    assert day_first_evidence(["03/04/2024"], "GBP", us_paper=True) == (False, "none")
    assert day_first_evidence(["25/04/2024"], "GBP", us_paper=True) == (True, "seen")


def test_bare_dollar_is_not_a_currency():
    code, seen, conf = find_currency(["Total $ 120.00"])
    assert (code, seen, conf) == (None, "$", 0.0)
    assert find_currency(["Total US$ 120.00"])[0] == "USD"
    assert find_currency(["Total RM 120.00"])[0] == "MYR"


@pytest.mark.parametrize(
    "text, name",
    [
        ("Sub Total", "subtotal"),
        ("Total Amount (excl. GST)", "subtotal"),
        ("Grand Total", "total"),
        ("Due Date", "due_date"),
        ("Invoice Date", "date"),
        ("GST Reg No", "tax_id"),
        ("Rechnungsnr.", "number"),
        ("InvoiceNo", "number"),
        ("Numéro de facture", "number"),
    ],
)
def test_longer_label_hides_the_shorter_one_inside_it(text, name):
    found = labels.scores(text)
    assert max(found, key=found.get) == name
