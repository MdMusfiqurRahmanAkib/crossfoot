from crossfoot.keys import lookalike_key, number_key, supplier_key
from crossfoot.layout import Page, Word


def test_words_are_ordered_by_position_not_by_arrival():
    page = Page(
        1,
        200,
        100,
        [Word("Total", 10, 30, 40, 40), Word("World", 50, 11, 80, 21), Word("Hello", 10, 10, 40, 20), Word("9.00", 120, 31, 150, 41)],
        "text",
    )
    assert page.text == "Hello World\nTotal   9.00"


def test_a_wide_gap_starts_a_new_cell():
    (line,) = Page(1, 200, 100, [Word("Invoice", 0, 0, 40, 10), Word("No", 44, 0, 55, 10), Word("7", 90, 0, 95, 10)], "text").lines
    assert [c.text for c in line.cells] == ["Invoice No", "7"]


def test_dump_and_load_round_trip():
    page = Page(3, 200, 100, [Word("x", 1, 2, 3, 4, 0.5)], "ocr", 0.5, 1.5)
    again = Page.load(3, 200, 100, page.dump(), "ocr", 0.5, 1.5)
    assert again.words == page.words


def test_keys():
    assert number_key("INV-0042/a") == "inv0042a" and number_key("000") is None and number_key("00417") == "417"
    assert lookalike_key("INV-2O44") == lookalike_key("1NV-2044")
    assert supplier_key("The Oakfield Co. Pvt. Ltd.") == supplier_key("OAKFIELD LIMITED")
    assert supplier_key("Limited") == "limited"
