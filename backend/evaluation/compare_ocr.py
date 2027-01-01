"""Tesseract against PP-OCR on real receipts. Settles which engine reads scans here.

    python -m evaluation.compare_ocr DATA/ICDAR-2019-SROIE [count]

Uses receipts from the training shops only. Tesseract has to be installed separately, with
pytesseract; neither is needed to run the system.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import cv2

from crossfoot.ingest.ocr import read_image

from .data import sroie_split


def figures(text: str) -> set[str]:
    return set(re.findall(r"\d+\.\d\d\b", text))


def tesseract(img) -> str:
    import pytesseract

    scale = max(1.0, 1400 / img.shape[1])  # it does badly on small print, so give it a fair chance
    big = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    return pytesseract.image_to_string(big, config="--psm 4")


def main(root: Path, count: int) -> None:
    ids = sroie_split(root / "data/key")["train"]
    ids = ids[:: max(1, len(ids) // count)][:count]
    engines = {"PP-OCR": lambda img: " ".join(w.text for w in read_image(img).words), "Tesseract": tesseract}
    read_image(cv2.imread(str(root / "data/img" / f"{ids[0]}.jpg")))  # load the model outside the clock
    out = {}
    for name, engine in engines.items():
        found = printed = 0
        t = time.time()
        for i in ids:
            box = (root / "data/box" / f"{i}.csv").read_text(encoding="utf-8", errors="ignore").splitlines()
            want = figures(" ".join(ln.split(",", 8)[8] for ln in box if ln.count(",") >= 8))
            got = figures(engine(cv2.imread(str(root / "data/img" / f"{i}.jpg"))))
            found += len(want & got)
            printed += len(want)
        out[name] = {
            "receipts": len(ids),
            "printed_amounts": printed,
            "found": found,
            "recall": round(found / printed, 4),
            "seconds_per_page": round((time.time() - t) / len(ids), 2),
        }
    print(json.dumps(out, indent=1))
    (Path(__file__).parent / "results" / "ocr_engines.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 60)
