"""Train the field ranker.

    python -m evaluation.train --sroie DATA/ICDAR-2019-SROIE --cache DATA/sroie_ocr

Training sees the TRAIN templates and the training shops of SROIE. Confidence is calibrated on
out-of-fold predictions: the training documents are split four ways (receipts by shop, invoices
by template), and each part is scored by a model that did not see it. The held-out templates and
the test shops are never opened here.
"""

from __future__ import annotations

import argparse
import gzip
import json
import random
import tempfile
import time
import zlib
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression

from crossfoot.extract import labels
from crossfoot.extract.candidates import FIELD_TYPE, Context
from crossfoot.extract.ranker import MODEL_PATH, Ranker, _by_value, _logit, rival
from crossfoot.ingest import sheets
from crossfoot.ingest.pdf import count_pages, read_pages

from . import samples, synth
from .data import FIELDS, load_cached_page, roughen, sroie_gold, sroie_split
from .matching import same, squash

POOL = {"amount": "amounts", "date": "dates", "id": "ids", "name": "names"}


FOLDS = 4


def synthetic(n: int, seed: int):
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(n):
            k = rng.randrange(len(synth.TRAIN))
            t = synth.TRAIN[k] if rng.random() < 0.4 else synth.remix(rng, synth.TRAIN[k])
            fault = rng.choice(synth.FAULTS) if rng.random() < 0.15 else None
            inv = synth.make(rng, t, fault)
            if i % 12 == 0:  # some suppliers send a filled-in workbook
                f = Path(tmp) / f"{i}.xlsx"
                samples.invoice_xlsx(f, inv)
                pages = [p.page for p in sheets.to_pages(sheets.read_workbook(f, "xlsx"))]
            else:
                f = Path(tmp) / f"{i}.pdf"
                f.write_bytes(synth.draw(inv, t, rng))
                pages = [p for _, p in read_pages(f, 1, count_pages(f))]
            if rng.random() < 0.5:
                pages = roughen(pages, rng)
            yield pages, {k_: inv.gold()[k_] for k_ in FIELDS}, k % FOLDS


def receipts(ids, sroie: Path, cache: Path):
    for i in ids:
        if (cache / f"{i}.json").exists():
            gold = sroie_gold(sroie / "data/key" / f"{i}.json")
            shop = squash(gold["supplier_name"] or i)[:14]
            yield [load_cached_page(cache / f"{i}.json")], gold, zlib.crc32(shop.encode()) % FOLDS


def collect(docs):
    """Contexts with gold. A field absent from gold is unlabelled, a None is labelled as missing."""
    return [(Context(pages), gold, fold) for pages, gold, fold in docs if pages[0].words]


def is_receipt(gold: dict) -> bool:
    """SROIE labels three fields, the generated invoices seven."""
    return len(gold) < len(FIELDS)


def value_of(c):
    return c.value.isoformat() if hasattr(c.value, "isoformat") else c.value


# What a label next to a figure may do to its score. Saying this outright keeps the trees sane on
# layouts they have not met: a figure labelled "total" can never be less likely to be the total.
OWN_LABEL = {
    "invoice_number": ("number",), "invoice_date": ("date",), "supplier_name": ("supplier",), "customer_name": ("bill_to",),
    "subtotal": ("subtotal",), "tax": ("tax",), "total": ("total",),
}  # fmt: skip
WRONG_LABEL = {
    "invoice_number": ("order", "party_id", "tax_id", "contact"),
    "invoice_date": ("due_date", "other_date"),
    "subtotal": ("tax", "total", "paid", "change"),
    "tax": ("subtotal", "total", "paid", "change"),
    "total": ("subtotal", "tax", "paid", "change", "discount", "shipping"),
}


def constraints(field: str, width: int) -> list[int]:
    out = [0] * width
    n = len(labels.NAMES)
    for name in OWN_LABEL[field]:
        out[labels.NAMES.index(name)] = out[n + labels.NAMES.index(name)] = 1
    for name in WRONG_LABEL.get(field, ()):
        out[labels.NAMES.index(name)] = -1  # left label only, what stands above is less decisive
    return out


def fit(docs, field, receipt_weight=1.0):
    X, y, w = [], [], []
    for ctx, gold, _ in docs:
        if field not in gold:
            continue
        weight = receipt_weight if is_receipt(gold) else 1.0
        for c in getattr(ctx, POOL[FIELD_TYPE[field]]):
            X.append(c.features)
            y.append(gold[field] is not None and same(field, value_of(c), gold[field]))
            w.append(weight)
    model = HistGradientBoostingClassifier(
        max_iter=140, learning_rate=0.1, max_leaf_nodes=12, min_samples_leaf=12, l2_regularization=1.0, random_state=0,
        monotonic_cst=constraints(field, len(X[0])),
    )  # fmt: skip
    return export(model.fit(np.asarray(X, dtype=float), np.asarray(y), sample_weight=w)), len(y), sum(y)


def outcomes(docs, field, model: dict):
    """For each document: the margin of the winning value, and whether it was right."""
    probe = Ranker({"version": "", "fields": {"invoice": {field: model}}, "calibration": {}})
    for ctx, gold, _ in docs:
        if field not in gold:
            continue
        cands = getattr(ctx, POOL[FIELD_TYPE[field]])
        ranked = _by_value(cands, probe.score(field, cands))
        if ranked:
            other = rival(ranked)
            first, second = ranked[0][1], other[1] if other else 0.001
            right = gold[field] is not None and same(field, value_of(ranked[0][0]), gold[field])
            yield [_logit(first), _logit(first) - _logit(second)], right, is_receipt(gold)


def export(model) -> dict:
    trees = []
    for (p,) in model._predictors:
        n = p.nodes
        leaf = n["is_leaf"].astype(bool)
        trees.append(
            [
                np.where(leaf, 0, n["feature_idx"]).astype(int).tolist(),
                [float(v) for v in np.where(leaf, 0, n["num_threshold"])],
                np.where(leaf, -1, n["left"].astype(int)).tolist(),
                np.where(leaf, -1, n["right"].astype(int)).tolist(),
                [round(float(v), 7) for v in np.where(leaf, n["value"], 0)],
            ]
        )
    return {"base": float(model._baseline_prediction.ravel()[0]), "trees": trees}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sroie", type=Path, required=True)
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--docs", type=int, default=2200)
    ap.add_argument("--out", type=Path, default=MODEL_PATH)
    a = ap.parse_args()

    started = time.time()
    shops = sroie_split(a.sroie / "data/key")["train"]
    docs = collect(synthetic(a.docs, 11)) + collect(receipts(shops, a.sroie, a.cache))
    print(f"{len(docs)} training documents, {len(shops)} of them real receipts, read in {time.time() - started:.0f} s")

    spec = {"version": time.strftime("%Y-%m-%d"), "fields": {}, "calibration": {}}
    # real receipts are outnumbered seven to one, so the receipt model counts them four times
    for kind, weight in (("invoice", 1.0), ("receipt", 4.0)):
        spec["fields"][kind], spec["calibration"][kind] = {}, {}
        for field in FIELDS:
            if kind == "receipt" and not any(is_receipt(g) and field in g for _, g, _ in docs):
                continue  # no real labels for it, the invoice model does this one
            seen = []
            for k in range(FOLDS):
                model, _, _ = fit([d for d in docs if d[2] != k], field, weight)
                for margin, right, receipt in outcomes([d for d in docs if d[2] == k], field, model):
                    if receipt == (kind == "receipt"):
                        seen.append((margin, right))
            share = np.mean([r for _, r in seen])
            seen += [([0.0, 0.0], True), ([0.0, 0.0], False)]  # keeps a perfect fold finite
            lr = LogisticRegression(C=1.0).fit([m for m, _ in seen], [r for _, r in seen])
            spec["calibration"][kind][field] = [round(float(v), 5) for v in (*lr.coef_[0], lr.intercept_[0])]
            spec["fields"][kind][field], n, positive = fit(docs, field, weight)
            print(f"{kind:8s} {field:15s} {n:7d} candidates, {positive:5d} positive, out-of-fold top-1 {share:.3f}", flush=True)

    a.out.parent.mkdir(exist_ok=True)
    with gzip.GzipFile(a.out, "wb", mtime=0) as f:
        f.write(json.dumps(spec, separators=(",", ":")).encode())
    print(f"wrote {a.out} ({a.out.stat().st_size / 1e6:.2f} MB) after {time.time() - started:.0f} s")


if __name__ == "__main__":
    main()
