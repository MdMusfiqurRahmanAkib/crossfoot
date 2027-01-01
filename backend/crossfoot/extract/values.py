"""Reading amounts, dates and currencies out of text.

Every function here returns what is printed or nothing. Where a string can honestly be read two
ways ("03/04/2024", "1.234") the result says so, and the choice is made from evidence elsewhere
in the document or left to a person.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

SYMBOLS = {
    "€": "EUR", "£": "GBP", "৳": "BDT", "₹": "INR", "₨": "PKR", "₺": "TRY", "₩": "KRW",
    "₫": "VND", "฿": "THB", "₱": "PHP", "zł": "PLN",
}  # fmt: skip
# "$" and "¥" are missing on purpose, several currencies share them

CODES = {
    "USD", "EUR", "GBP", "BDT", "INR", "MYR", "SGD", "AUD", "CAD", "NZD", "JPY", "CNY", "CHF",
    "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "AED", "SAR", "QAR", "THB", "IDR", "PHP", "HKD",
    "ZAR", "BRL", "MXN", "TRY", "KRW", "PKR", "LKR", "NPR", "VND", "KES", "NGN",
}  # fmt: skip

ABBREVIATIONS = {
    "RM": "MYR", "TK": "BDT", "TAKA": "BDT", "RS": "INR", "US$": "USD", "S$": "SGD", "A$": "AUD",
    "C$": "CAD", "CA$": "CAD", "AU$": "AUD", "HK$": "HKD", "NZ$": "NZD", "R$": "BRL", "RINGGIT": "MYR",
    "EURO": "EUR", "EUROS": "EUR",
}  # fmt: skip

_CUR = r"(?:US\$|S\$|A\$|C\$|CA\$|AU\$|HK\$|NZ\$|R\$|[$€£¥৳₹₨₺₩₫฿₱]|\b(?:" + "|".join(sorted(CODES)) + r"|RM|Tk|TK|Rs|RS)(?![A-Za-z])\.?)"
_NUM = (
    r"(?:\d{1,3}(?:[.,]\d{2})*[.,]\d{3}[.,]\d{2}(?!\d)"  # 66.911.80, a comma that OCR took for a point
    r"|\d{1,3}(?:,\d{2,3})+(?:\.\d{1,4})?"  # 1,234.50 and 1,23,456.00
    r"|\d{1,3}(?:\.\d{3})+(?:,\d{1,4})?"  # 1.234,50
    r"|\d{1,3}(?:[ \u00a0\u202f]\d{3})+,\d{2}"  # 1 234,50, only with a decimal comma
    r"|\d{1,3}(?:['\u2019]\d{3})+(?:[.,]\d{1,2})?"  # 1'234.50
    r"|\d+(?:[.,]\d{1,4})?|[.,]\d{2})"
)
AMOUNT = re.compile(
    rf"(?<![\w.,/:#-])(?P<open>\(\s?)?(?P<sign>[-\u2212]\s?)?(?P<cur>{_CUR}\s?)?(?P<sign2>[-\u2212]\s?)?"
    rf"(?P<num>{_NUM})(?P<close>\s?\))?(?P<tail>-(?!\w))?(?P<cur2>\s?{_CUR})?(?![\w/:%]|[.,]\d|\s?%)"
)

MONTHS = {
    m: i
    for i, names in enumerate(
        [
            "jan january januar janvier januari enero gennaio janv",
            "feb february februar fevrier februari febrero febbraio fevr fev",
            "mar march marz mars maart marzo maerz mrt mac",
            "apr april avril abril aprile avr",
            "may mai mei mayo maggio",
            "jun june juni juin junio giugno",
            "jul july juli juillet julio luglio juil julai",
            "aug august aout augustus agosto ogos",
            "sep sept september septembre septiembre settembre",
            "oct october oktober octobre octubre ottobre okt",
            "nov november novembre noviembre",
            "dec december dezember decembre diciembre dicembre dez dis disember",
        ],
        1,
    )
    for m in names.split()
}
# Till receipts often print "10-03-2018 23:03" and OCR drops the space, hence the look-ahead for a time.
_MONTH = r"(?P<mon>[A-Za-z\u00c0-\u017f]{3,10})\.?"
DATE_PATTERNS = [
    re.compile(r"(?<!\d)(?P<y>(?:19|20)\d\d)(?P<sep>[-/.])(?P<m>\d{1,2})(?P=sep)(?P<d>\d\d(?=\d\d:\d\d)|\d{1,2}(?!\d))"),
    re.compile(r"(?<![\d.,/-])(?P<a>\d{1,2})(?P<sep>[-/.])(?P<b>\d{1,2})(?P=sep)(?P<y>(?:19|20)\d\d(?=\d{1,2}:\d\d)|(?:(?:19|20)\d\d|\d\d)(?!\d|[-/.,]\d))"),
    re.compile(rf"(?<!\d)(?P<d>\d{{1,2}})(?:st|nd|rd|th|\.)?[\s\-/,]*(?:de\s)?{_MONTH}[\s\-/,']*(?:de\s)?(?P<y>(?:19|20)\d\d|\d\d)(?!\d)"),
    re.compile(rf"(?<![A-Za-z]){_MONTH}\s*(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s*(?P<y>(?:19|20)\d\d)(?!\d)"),
]  # fmt: skip


def fold(s: str) -> str:
    """Lower case without accents, so one label list covers Rechnung, FACTURA and Numéro."""
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).lower()


# ---------------------------------------------------------------- amounts


def decimal_mark(texts) -> str:
    """Decide once per document whether the decimal mark is '.' or ','."""
    votes = Counter()
    for t in texts:
        for m in AMOUNT.finditer(t):
            n = m["num"]
            if re.search(r",\d{3}.*\.\d+$|\.\d{2}$", n):
                votes["."] += 1
            elif re.search(r"\.\d{3}.*,\d+$|,\d{2}$", n):
                votes[","] += 1
    return "," if votes[","] > votes["."] else "."


def to_decimal(num: str, mark: str = ".") -> Decimal | None:
    s = num.replace("'", "").replace("\u2019", "").replace(" ", "")
    last = max(s.rfind("."), s.rfind(","))
    if last >= 0:
        tail = len(s) - last - 1
        both = "." in s and "," in s
        repeated = s.count(s[last]) > 1
        # A lone separator with three digits behind it is thousands unless the rest of the
        # document uses that character for decimals. Two digits are never thousands.
        is_decimal = both or tail == 2 or (not repeated and (tail != 3 or s[last] == mark))
        whole, frac = (s[:last], s[last + 1 :]) if is_decimal else (s, "")
        s = re.sub(r"[.,]", "", whole) + ("." + frac if frac else "")
    try:
        return Decimal(s or "0")
    except InvalidOperation:
        return None


def match_amount(m: re.Match, mark: str) -> Decimal | None:
    v = to_decimal(m["num"], mark)
    if v is None:
        return None
    negative = m["sign"] or m["sign2"] or m["tail"] or (m["open"] and m["close"])
    return -v if negative and v else v


def parse_amount(text: str, mark: str | None = None) -> Decimal | None:
    """Parse a string that should be one amount and nothing else."""
    mark = mark or decimal_mark([text])
    hits = list(AMOUNT.finditer(text.strip()))
    return match_amount(hits[0], mark) if len(hits) == 1 else None


# ---------------------------------------------------------------- dates


@dataclass(frozen=True)
class DateReading:
    value: date
    other: date | None  # the second legal reading of an all-numeric date
    start: int
    end: int
    raw: str


def _make(y: int, m: int, d: int) -> date | None:
    if y < 100:
        y += 2000 if y < 70 else 1900
    try:
        return date(y, m, d)
    except ValueError:
        return None


def find_dates(text: str, day_first: bool = True) -> list[DateReading]:
    out: list[DateReading] = []
    for p in DATE_PATTERNS:
        for m in p.finditer(text):
            if any(m.start() < r.end and r.start < m.end() for r in out):
                continue
            g = m.groupdict()
            value = other = None
            if g.get("a"):
                a, b, y = int(g["a"]), int(g["b"]), int(g["y"])
                dmy, mdy = _make(y, b, a), _make(y, a, b)
                if g["sep"] == ".":  # nobody writes month.day.year
                    value = dmy
                elif dmy and mdy and dmy != mdy:
                    value, other = (dmy, mdy) if day_first else (mdy, dmy)
                else:
                    value = dmy or mdy
            else:
                month = int(g["m"]) if g.get("m") else MONTHS.get(fold(g["mon"]))
                if month:
                    value = _make(int(g["y"]), month, int(g["d"]))
            if value and 1990 <= value.year <= 2100:
                out.append(DateReading(value, other, m.start(), m.end(), m.group().strip()))
    return sorted(out, key=lambda r: r.start)


def day_first_evidence(texts, currency: str | None, us_paper: bool = False) -> tuple[bool, str]:
    """Is 03/04 the third of April? Returns the answer and how we know: seen | currency | none.

    "seen" means another date in the document settles it, "none" that a person should look."""
    found = [m for t in texts for m in DATE_PATTERNS[1].finditer(t)]
    # a bank sort code such as 20-10-33 looks like a date with a short year, so full years win
    found = [m for m in found if len(m["y"]) == 4] or found
    dmy = sum(int(m["a"]) > 12 >= int(m["b"]) for m in found)
    mdy = sum(int(m["b"]) > 12 >= int(m["a"]) for m in found)
    if dmy != mdy:
        return dmy > mdy, "seen"
    if us_paper:  # US Letter: month first is likely, whatever the currency, but not certain
        return False, "none"
    if currency and currency not in ("USD", "CAD", "PHP"):
        return True, "currency"
    if currency == "USD":
        return False, "none"  # usual for US suppliers, but too many others bill in dollars
    return True, "none"


# ---------------------------------------------------------------- currency


def find_currency(texts) -> tuple[str | None, str | None, float]:
    """(code, text it was read from, confidence). A bare $ gives (None, "$", 0)."""
    votes, seen, bare = Counter(), {}, None
    code_re = re.compile(r"(?<![A-Za-z])(" + "|".join(sorted(CODES)) + r")(?![A-Za-z])")
    abbr_re = re.compile(
        r"(?<![A-Za-z])(US\$|S\$|A\$|C\$|CA\$|AU\$|HK\$|NZ\$|R\$|RM|Ringgit|Taka|(?:TK|Tk|RS|Rs)(?=\.?\s?\d)|(?i:euros?))(?![A-Za-z])"
    )
    for t in texts:
        for m in code_re.finditer(t):
            near_number = bool(re.match(r"\s?[\d(-]", t[m.end() :])) or bool(re.search(r"\d\s?$", t[: m.start()]))
            votes[m[1]] += 3 if near_number else 2
            seen.setdefault(m[1], m[0])
        for m in abbr_re.finditer(t):
            code = ABBREVIATIONS[m[1].upper()]
            votes[code] += 2
            seen.setdefault(code, m[0])
        for ch, code in SYMBOLS.items():
            n = len(re.findall(re.escape(ch) + r"\s?[\d-]|\d\s?" + re.escape(ch), t))
            if n:
                votes[code] += 2 * n
                seen.setdefault(code, ch)
        if bare is None and re.search(r"(?<![A-Z])\$\s?\d|\d\s?\$", t):
            bare = "$"
    if not votes:
        return None, bare, 0.0
    ranked = votes.most_common(2)
    code, n = ranked[0]
    share = n / sum(votes.values())
    return code, seen[code], round(min(0.99, 0.55 + 0.44 * share), 3)
