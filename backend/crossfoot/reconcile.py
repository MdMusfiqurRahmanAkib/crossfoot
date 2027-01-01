"""Compare two sets of records: PDF against PDF, or PDF against a spreadsheet.

Pure functions over plain rows. Nothing here touches the database, which keeps the matching
rules easy to test on their own.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from rapidfuzz import fuzz

from .keys import lookalike_key, number_key, plain, supplier_key

COMPARED = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")
AMOUNTS = ("subtotal", "tax", "total")


@dataclass
class Row:
    status: str  # match | mismatch | possible | only_left | only_right | duplicate
    left: dict | None
    right: dict | None
    score: float = 1.0
    differences: list[dict] = field(default_factory=list)
    note: str | None = None


def reconcile(left: list[dict], right: list[dict], tolerance: Decimal = Decimal("0.02")) -> list[Row]:
    rows: list[Row] = []
    lefts, rights = _by_key(left), _by_key(right)
    spare_l = [r for r in left if not number_key(r["invoice_number"])]
    spare_r = [r for r in right if not number_key(r["invoice_number"])]

    for key in {**lefts, **rights}:
        ls, rs = list(lefts.get(key, [])), list(rights.get(key, []))
        if not ls or not rs:
            spare_l += ls
            spare_r += rs
            continue
        for a, b in _pair_same_number(ls, rs):
            diffs = compare(a, b, tolerance)
            rows.append(Row("mismatch" if diffs else "match", a, b, 1.0, diffs))
            ls.remove(a)
            rs.remove(b)
        # the same number a second time on one side only: billed, listed or scanned twice
        rows += [Row("duplicate", x, None, note="this number appears more often on the left") for x in ls]
        rows += [Row("duplicate", None, x, note="this number appears more often on the right") for x in rs]

    rows += _second_pass(spare_l, spare_r, tolerance)
    order = {"mismatch": 0, "possible": 1, "duplicate": 2, "only_left": 3, "only_right": 4, "match": 5}
    return sorted(rows, key=lambda r: (order[r.status], str((r.left or r.right)["invoice_number"] or "")))


def compare(a: dict, b: dict, tolerance: Decimal) -> list[dict]:
    """Fields printed on both sides that disagree. A field one side never states is not a
    disagreement, a register without a tax column says nothing about tax."""
    out = []
    for f in COMPARED:
        x, y = a.get(f), b.get(f)
        if x is None or y is None:
            continue
        if f in AMOUNTS:
            if abs(x - y) > tolerance:
                out.append({"field": f, "left": plain(x), "right": plain(y), "difference": plain(y - x)})
        elif f in ("supplier_name", "customer_name"):
            if not same_party(x, y):
                out.append({"field": f, "left": x, "right": y})
        elif f == "invoice_number":
            if number_key(x) != number_key(y):
                out.append({"field": f, "left": x, "right": y})
        elif x != y:
            # 03/04/2024 read as 3 April here and booked as 4 March there is one date, read twice
            if f == "invoice_date" and (a.get("other_date") == y.isoformat() or b.get("other_date") == x.isoformat()):
                continue
            out.append({"field": f, "left": str(x), "right": str(y)})
    return out


def same_party(a: str, b: str) -> bool:
    x, y = supplier_key(a) or "", supplier_key(b) or ""
    return x == y or fuzz.ratio(x, y) >= 88 or (min(len(x), len(y)) >= 6 and (x in y or y in x))


def _by_key(records: list[dict]) -> dict[str, list[dict]]:
    out = defaultdict(list)
    for r in records:
        k = number_key(r["invoice_number"])
        if k:
            out[k].append(r)
    return out


def _pair_same_number(ls: list[dict], rs: list[dict]):
    """Short numbers such as 1001 repeat across suppliers, so pair the closest ones first."""
    scored = sorted(((_closeness(a, b), i, j) for i, a in enumerate(ls) for j, b in enumerate(rs)), key=lambda t: (-t[0], t[1], t[2]))
    used_l, used_r, out = set(), set(), []
    for _, i, j in scored:
        if i not in used_l and j not in used_r:
            used_l.add(i)
            used_r.add(j)
            out.append((ls[i], rs[j]))
    return out


def _closeness(a: dict, b: dict) -> float:
    s = 0.0
    if a["total"] is not None and b["total"] is not None:
        s += 2 * (a["total"] == b["total"])
    if a["supplier_name"] and b["supplier_name"]:
        s += 2 * same_party(a["supplier_name"], b["supplier_name"])
    return s + (a["invoice_date"] is not None and a["invoice_date"] == b["invoice_date"])


def _second_pass(ls: list[dict], rs: list[dict], tolerance: Decimal) -> list[Row]:
    """Records whose numbers differ or are missing. A likely partner is proposed, never assumed:
    these come out as 'possible' for a person to confirm."""
    blocks = defaultdict(set)
    for j, r in enumerate(rs):
        for k in _block_keys(r):
            blocks[k].add(j)
    scored = []
    for i, a in enumerate(ls):
        for j in set().union(*(blocks.get(k, set()) for k in _block_keys(a))):
            s, why = _similar(a, rs[j], tolerance)
            if s >= 0.6:
                scored.append((s, i, j, why))
    scored.sort(key=lambda t: (-t[0], t[1], t[2]))
    used_l, used_r, out = set(), set(), []
    for s, i, j, why in scored:
        if i in used_l or j in used_r:
            continue
        used_l.add(i)
        used_r.add(j)
        out.append(Row("possible", ls[i], rs[j], round(s, 3), compare(ls[i], rs[j], tolerance), why))
    out += [Row("only_left", a, None) for i, a in enumerate(ls) if i not in used_l]
    out += [Row("only_right", None, b) for j, b in enumerate(rs) if j not in used_r]
    return out


def _block_keys(r: dict):
    k = lookalike_key(r["invoice_number"])
    if k:
        yield ("n", k)
        if len(k) >= 5:
            yield ("t", k[-4:])
            yield ("h", k[:-1])
            yield ("h", k)
    if r["total"] is not None:
        yield ("a", r["total"].quantize(Decimal("0.01")))


def _similar(a: dict, b: dict, tolerance: Decimal) -> tuple[float, str]:
    x, y = lookalike_key(a["invoice_number"]), lookalike_key(b["invoice_number"])
    number = fuzz.ratio(x, y) / 100 if x and y else 0.0
    amount = a["total"] is not None and b["total"] is not None and abs(a["total"] - b["total"]) <= tolerance
    day = isinstance(a["invoice_date"], date) and a["invoice_date"] == b["invoice_date"]
    party = bool(a["supplier_name"] and b["supplier_name"] and same_party(a["supplier_name"], b["supplier_name"]))
    missing = not x or not y
    if not (number >= 0.8 and (amount or day or party)) and not (amount and day and (party or missing)):
        return 0.0, ""
    why = [w for ok, w in ((number == 1, "numbers differ only in characters that look alike"), (0.8 <= number < 1, "numbers are close"),
                           (missing, "one side has no number"), (amount, "same total"), (day, "same date"), (party, "same supplier")) if ok]  # fmt: skip
    return 0.45 * number + 0.3 * amount + 0.15 * day + 0.1 * party + (0.25 if missing else 0), ", ".join(why)


def summarise(rows: list[Row]) -> dict:
    counts = defaultdict(int)
    left_total = defaultdict(Decimal)
    right_total = defaultdict(Decimal)
    for r in rows:
        counts[r.status] += 1
        for side, acc in ((r.left, left_total), (r.right, right_total)):
            if side and side["total"] is not None:
                acc[side["currency"] or "unknown"] += side["total"]
    return {
        "counts": dict(counts),
        "totals": [
            {
                "currency": c,
                "left": plain(left_total[c]),
                "right": plain(right_total[c]),
                "difference": plain(right_total[c] - left_total[c]),
            }
            for c in sorted({*left_total, *right_total})
        ],
    }
