"""Loads the labelled sets and decides who is in train and test."""

from __future__ import annotations

import hashlib
import json
import random
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from crossfoot.extract.values import find_dates
from crossfoot.layout import Page, Word

from .matching import squash

FIELDS = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total")


def sroie_gold(path: Path) -> dict:
    k = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    day = None
    for f in ("%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d-%m-%y", "%d.%m.%Y", "%d %b %Y", "%Y-%m-%d"):
        try:
            day = datetime.strptime(k.get("date", "").strip(), f).date()
            break
        except ValueError:
            continue
    if day is None:
        found = find_dates(k.get("date", ""))
        day = found[0].value if found else None
    try:
        total = str(Decimal(k.get("total", "").replace("RM", "").replace("$", "").replace(",", "").strip()))
    except InvalidOperation:
        total = None
    return {"supplier_name": k.get("company") or None, "invoice_date": day.isoformat() if day else None, "total": total}


def sroie_split(key_dir: Path) -> dict[str, list[str]]:
    """80/20 by company, so no shop in the test set was ever seen in training."""
    out: dict[str, list[str]] = {"train": [], "test": []}
    for f in sorted(key_dir.glob("*.json")):
        company = squash(sroie_gold(f)["supplier_name"] or f.stem)[:14]
        h = int(hashlib.sha256(company.encode()).hexdigest(), 16) % 100
        out["train" if h < 80 else "test"].append(f.stem)
    return out


def load_cached_page(path: Path) -> Page:
    d = json.loads(path.read_text())
    return Page.load(1, d["w"], d["h"], d["words"], "ocr", d["conf"], d["angle"])


CONFUSE = {
    "0": "O",
    "O": "0",
    "1": "l",
    "l": "1",
    "5": "S",
    "S": "5",
    "8": "B",
    "B": "8",
    "I": "l",
    "e": "c",
    "rn": "m",
    ":": ".",
    ".": ",",
}


def roughen(pages: list[Page], rng: random.Random) -> list[Page]:
    """Cheap stand-in for OCR noise, so the ranker does not learn to rely on perfect text."""
    rate = rng.choice([0.002, 0.01, 0.02])
    out = []
    for p in pages:
        words = []
        for w in p.words:
            chars = []
            for ch in w.text:
                r = rng.random()
                if r < rate * 0.3 and len(w.text) > 3:
                    continue
                chars.append(CONFUSE.get(ch, ch) if r < rate else ch)
            j = 0.06 * w.height
            words.append(
                Word("".join(chars) or w.text, w.x0 + rng.uniform(-j, j), w.y0 + rng.uniform(-j, j),
                     w.x1 + rng.uniform(-j, j), w.y1 + rng.uniform(-j, j), rng.uniform(0.85, 1))
            )  # fmt: skip
        out.append(Page(p.number, p.width, p.height, words, "ocr", 0.93))
    return out
