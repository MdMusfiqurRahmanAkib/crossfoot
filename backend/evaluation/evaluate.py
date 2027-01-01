"""Measures the running system. Files go in through the upload endpoint and results come back
through the API, so the figures include everything a user would wait for and every way it can fail.

    python -m evaluation.evaluate --api http://localhost:8000 --sroie DATA/ICDAR-2019-SROIE --invoices DATA/invoice2data

Writes evaluation/results/results.json and one CSV per data set. Use an empty database.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import platform
import random
import statistics
import time
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import cv2
import httpx
from PIL import Image

from . import samples, synth
from .data import sroie_gold, sroie_split
from .matching import same, squash

HERE = Path(__file__).parent
OUT = HERE / "results"
FIELDS = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")


class Api:
    def __init__(self, base: str):
        self.c = httpx.Client(base_url=base.rstrip("/") + "/api", timeout=300, trust_env=False)

    def get(self, path, **params):
        r = self.c.get(path, params=params)
        r.raise_for_status()
        return r.json()

    def post(self, path, body):
        r = self.c.post(path, json=body)
        r.raise_for_status()
        return r.json()

    def upload(self, files: list[tuple[str, bytes]]) -> dict[str, str | None]:
        ids = {}
        for k in range(0, len(files), 20):
            r = self.c.post("/documents", files=[("files", f) for f in files[k : k + 20]])
            r.raise_for_status()
            ids |= {f["filename"]: f["document_id"] for f in r.json()["files"]}
        return ids

    def settle(self) -> None:
        while self.get("/stats")["in_progress"]:
            time.sleep(0.5)

    def document(self, i):
        return self.get(f"/documents/{i}")

    def records(self, document) -> list[dict]:
        out, at = [], 0
        while True:
            page = self.get("/records", document=document, limit=500, offset=at)
            out += page["items"]
            at += 500
            if at >= page["total"]:
                return out

    def full(self, rid):
        return self.get(f"/records/{rid}")


def run_batch(api: Api, files: list[tuple[str, bytes]]):
    """Upload, wait, and return {filename: document}, plus the wall clock seconds."""
    t = time.time()
    ids = api.upload(files)
    api.settle()
    wall = time.time() - t
    return {n: api.document(i) for n, i in ids.items() if i}, wall


# ------------------------------------------------------------------ scoring


class Score:
    """Per field: right, left blank although printed, wrong value published, and false alarms."""

    def __init__(self):
        self.n = defaultdict(Counter)
        self.rows = []
        self.bins = defaultdict(lambda: [0, 0, 0.0])

    def add(self, name: str, rec: dict | None, gold: dict):
        ok_all = rec is not None
        for f in FIELDS:
            if f not in gold:
                continue
            got = rec[f] if rec else None
            right = same(f, got, gold[f])
            kind = "correct" if right else "blank" if got is None else "wrong"
            self.n[f][kind] += 1
            ok_all &= right or got is None
            if got is not None and rec.get("evidence"):
                conf = rec["evidence"][f]["confidence"]
                b = self.bins[min(9, int(conf * 10))]
                b[0] += 1
                b[1] += right
                b[2] += conf
            self.rows.append([name, f, gold[f], got, kind, rec["evidence"][f]["confidence"] if rec and rec.get("evidence") else None])
        return ok_all

    def table(self):
        out = {}
        for f, c in self.n.items():
            n = sum(c.values())
            out[f] = {"n": n, **{k: c[k] for k in ("correct", "blank", "wrong")}, "accuracy": round(c["correct"] / n, 4),
                      "precision": round(c["correct"] / max(1, c["correct"] + c["wrong"]), 4)}  # fmt: skip
        n = sum(sum(c.values()) for c in self.n.values())
        k = Counter()
        for c in self.n.values():
            k.update(c)
        out["all fields"] = {"n": n, **{x: k[x] for x in ("correct", "blank", "wrong")}, "accuracy": round(k["correct"] / n, 4),
                             "precision": round(k["correct"] / max(1, k["correct"] + k["wrong"]), 4)}  # fmt: skip
        return out

    def calibration(self):
        return [{"bin": f"{b / 10:.1f} to {(b + 1) / 10:.1f}", "n": n, "stated": round(s / n, 3), "observed": round(r / n, 3)}
                for b, (n, r, s) in sorted(self.bins.items())]  # fmt: skip

    def save(self, name):
        with open(OUT / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["document", "field", "expected", "extracted", "outcome", "confidence"])
            w.writerows(self.rows)


def timing(docs: dict, wall: float) -> dict:
    read = [p["read_ms"] / 1000 for d in docs.values() for p in d["pages"] if p["read_ms"]]
    status = Counter(d["status"] for d in docs.values())
    return {
        "documents": len(docs), "pages": sum(d["page_count"] or 0 for d in docs.values()), "wall_seconds": round(wall, 1),
        "seconds_per_document": round(wall / max(1, len(docs)), 2),
        "page_read_seconds_median": round(statistics.median(read), 3) if read else None,
        "page_read_seconds_p95": round(sorted(read)[int(0.95 * (len(read) - 1))], 3) if read else None,
        "status": dict(status),
        "success_rate": round((status["done"] + status["partial"]) / max(1, len(docs)), 4),
    }  # fmt: skip


def straight_through(pairs) -> dict:
    """Of the records that need no review, how many are entirely right? This is the number that
    decides whether anyone can trust the green light."""
    ready = [(ok) for rec, ok in pairs if rec and rec["status"] == "ready"]
    return {"records": len(pairs), "ready_without_review": len(ready), "ready_share": round(len(ready) / max(1, len(pairs)), 4),
            "ready_with_a_wrong_value": sum(not ok for ok in ready)}  # fmt: skip


def item_score(got: list[dict], want: list[dict]) -> tuple[int, int, int]:
    """Matched, expected, extracted. A line counts when description, quantity, price and amount all agree."""
    left = list(want)
    hit = 0
    for g in got:
        for w in left:
            if same("amount", g["amount"], w["amount"]) and same("quantity", g["quantity"], w["quantity"]) \
                    and same("unit_price", g["unit_price"], w["unit_price"]) and same("description", g["description"], w["description"]):  # fmt: skip
                left.remove(w)
                hit += 1
                break
    return hit, len(want), len(got)


def one_per_file(api, docs, gold, title):
    score, pairs, hit, want, got = Score(), [], 0, 0, 0
    wrong_count = 0
    flags = []
    for name, g in gold.items():
        recs = api.records(docs[name]["id"])
        wrong_count += len(recs) != 1
        rec = api.full(recs[0]["id"]) if recs else None
        pairs.append((rec, score.add(name, rec, g)))
        if "items" in g:
            h, w, e = item_score(rec["line_items"] if rec else [], g["items"])
            hit, want, got = hit + h, want + w, got + e
        flags.append((name, g.get("fault"), {i["rule"] for i in rec["issues"]} if rec else {"no_record"}, rec))
    score.save(title)
    out = {"fields": score.table(), "calibration": score.calibration(), "straight_through": straight_through(pairs),
           "files_not_giving_exactly_one_record": wrong_count}  # fmt: skip
    if want:
        out["line_items"] = {
            "expected": want,
            "extracted": got,
            "matched": hit,
            "recall": round(hit / want, 4),
            "precision": round(hit / max(1, got), 4),
        }
    return out, flags


# ------------------------------------------------------------------ data sets


def receipts(api, root: Path, limit=None):
    ids = sroie_split(root / "data/key")["test"][:limit]
    files = [(f"{i}.jpg", (root / "data/img" / f"{i}.jpg").read_bytes()) for i in ids]
    gold = {f"{i}.jpg": sroie_gold(root / "data/key" / f"{i}.json") for i in ids}
    gold = {n: {k: v for k, v in g.items() if v is not None} for n, g in gold.items()}
    docs, wall = run_batch(api, files)
    # identical scans share one document, score each file against it anyway
    out, _ = one_per_file(api, docs, gold, "receipts")
    return {**out, "timing": timing(docs, wall)}


def real_invoices(api, root: Path):
    gold = json.loads((HERE / "gold" / "supplier_invoices.json").read_text(encoding="utf-8"))
    docs, wall = run_batch(api, [(n, (root / "tests/compare" / n).read_bytes()) for n in gold])
    out, _ = one_per_file(api, docs, gold, "supplier_invoices")
    return {**out, "timing": timing(docs, wall)}


FAULT_RULE = {
    "total_off": {"total_mismatch"},
    "tax_off": {"total_mismatch", "tax_rate"},
    "line_off": {"line_arithmetic", "lines_mismatch"},
    "missing_number": {"missing_field"},
    "missing_date": {"missing_field"},
    "missing_customer": {"missing_field"},
}


def generated(api, n: int, scanned: bool, seed: int):
    rng = random.Random(seed)
    files, gold = [], {}
    for k in range(n):
        t = synth.HELD_OUT[k % len(synth.HELD_OUT)]
        fault = synth.FAULTS[k // 4 % len(synth.FAULTS)] if k % 4 == (k // 4) % 4 else None
        inv = synth.make(rng, t, fault)
        pdf = synth.draw(inv, t, rng)
        stem = f"{'scan' if scanned else 'digital'}-{k:03d}"
        if not scanned:
            name, data = f"{stem}.pdf", pdf
        else:
            level = "poor" if k % 2 else "normal"
            pages = synth.scan(pdf, rng, level)
            form = ("pdf", "jpg", "png", "tiff")[k // 2 % 4] if len(pages) == 1 else ("pdf", "tiff")[k % 2]
            name, data = f"{stem}-{level}.{form}", _encode(pages, form)
        files.append((name, data))
        gold[name] = {**inv.gold(), "template": t.name}
    docs, wall = run_batch(api, files)
    title = "generated_scans" if scanned else "generated_digital"
    out, flags = one_per_file(api, docs, gold, title)

    caught, planted = Counter(), Counter()
    clean_flagged = clean = held_back = 0
    for _, fault, rules, rec in flags:
        if fault:
            held_back += rec is None or rec["status"] == "needs_review"
            planted[fault] += 1
            caught[fault] += bool(rules & FAULT_RULE[fault])
        else:
            clean += 1
            # arithmetic alarms on an invoice whose figures are in fact consistent
            clean_flagged += bool(rules & {"total_mismatch", "lines_mismatch", "line_arithmetic"})
    out["validation"] = {
        "planted": dict(planted), "caught": dict(caught), "recall": round(sum(caught.values()) / max(1, sum(planted.values())), 4),
        "sent_to_review": held_back,
        "clean_documents": clean, "false_arithmetic_alarms": clean_flagged,
    }  # fmt: skip
    if scanned:
        for level in ("normal", "poor"):
            s = Score()
            for name, _, _, rec in flags:
                if level in name:
                    s.add(name, rec, gold[name])
            out[f"fields_{level}"] = s.table()["all fields"]
    return {**out, "timing": timing(docs, wall)}


def _encode(pages, form) -> bytes:
    if form == "pdf":
        return samples.image_pdf(pages)
    if form == "tiff":
        ims = [Image.fromarray(cv2.cvtColor(p, cv2.COLOR_BGR2RGB)) for p in pages]
        buf = io.BytesIO()
        ims[0].save(buf, "TIFF", save_all=True, append_images=ims[1:], compression="jpeg", quality=75)
        return buf.getvalue()
    return cv2.imencode(f".{form}", pages[0])[1].tobytes()


def _listing(rng, n):
    rows = []
    numbers = [f"{rng.choice(['INV-', 'A', '00', 'SI/24/'])}{k}" for k in rng.sample(range(10000, 999999), n)]
    for number in numbers:
        net = Decimal(rng.randrange(500, 900000)) / 100
        tax = (net * rng.choice([0, 5, 10, 20]) / 100).quantize(Decimal("0.01"))
        day = date(2024, 1, 1) + timedelta(days=rng.randrange(800))
        rows.append({"invoice_number": number, "invoice_date": day.isoformat(),
                     "supplier_name": synth.company(rng, "en"), "subtotal": str(net), "tax": str(tax), "total": str(net + tax), "currency": "GBP"})  # fmt: skip
    return rows


def spreadsheets(api, seed: int):
    """Registers in four dialects, form-like workbooks, and one list of 5,000 rows."""
    import xlwt

    rng = random.Random(seed)
    tmp = OUT / "_tmp"
    tmp.mkdir(exist_ok=True)
    files, gold = [], {}

    def add(name, rows):
        files.append((name, (tmp / name).read_bytes()))
        gold[name] = rows

    for k in range(8):
        rows = _listing(rng, rng.choice([5, 40, 250]))
        samples.register_xlsx(tmp / f"list-{k}.xlsx", rows, "Purchases" if k % 2 else None, sheets=1 + (k % 3 == 2))
        add(f"list-{k}.xlsx", rows)
    for k in range(6):
        rows = _listing(rng, 60)
        wb = xlwt.Workbook()
        ws = wb.add_sheet("Ledger")
        style = xlwt.easyxf(num_format_str="DD/MM/YYYY")
        for c, h in enumerate(("Bill No", "Bill Date", "Vendor", "Taxable Value", "GST", "Grand Total", "Currency")):
            ws.write(2, c, h)
        for r, x in enumerate(rows, 3):
            ws.write(r, 0, x["invoice_number"])
            ws.write(r, 1, date.fromisoformat(x["invoice_date"]), style)
            ws.write(r, 2, x["supplier_name"])
            for c, f in ((3, "subtotal"), (4, "tax"), (5, "total")):
                ws.write(r, c, float(x[f]))
            ws.write(r, 6, x["currency"])
        wb.save(str(tmp / f"old-{k}.xls"))
        add(f"old-{k}.xls", rows)
    for k in range(9):
        rows = _listing(rng, 80)
        sep, style, enc, dates = (
            (";", "de", "cp1252", "%d.%m.%Y"),
            (",", "plain", "utf-8", "%Y-%m-%d"),
            ("\t", "plain", "utf-16", "%d/%m/%Y"),
        )[k % 3]
        lines = [["Invoice Number", "Date", "Supplier Name", "Subtotal", "Tax", "Total", "Currency"]]
        for x in rows:
            m = [synth.money(Decimal(x[f]), "de") if style == "de" else x[f] for f in ("subtotal", "tax", "total")]
            lines.append(
                [x["invoice_number"], date.fromisoformat(x["invoice_date"]).strftime(dates), x["supplier_name"], *m, x["currency"]]
            )
        buf = io.StringIO()
        csv.writer(buf, delimiter=sep).writerows(lines)
        (tmp / f"export-{k}.csv").write_bytes(buf.getvalue().encode(enc))
        add(f"export-{k}.csv", rows)
    for k in range(12):
        t = synth.TRAIN[0]
        inv = synth.make(rng, t)
        samples.invoice_xlsx(tmp / f"form-{k}.xlsx", inv)
        g = inv.gold()
        g["currency"] = inv.shown["code"]
        add(f"form-{k}.xlsx", [g])
    big = _listing(rng, 5000)
    samples.register_xlsx(tmp / "list-5000.xlsx", big)
    add("list-5000.xlsx", big)

    docs, wall = run_batch(api, files)
    score, found, expected = Score(), 0, 0
    for name, rows in gold.items():
        got = api.records(docs[name]["id"])
        by = {squash(r["invoice_number"]): r for r in got}
        expected += len(rows)
        for g in rows:
            r = by.get(squash(g["invoice_number"])) or (got[0] if len(got) == len(rows) == 1 else None)
            found += r is not None
            score.add(name, r, {f: g[f] for f in FIELDS if f in g})  # list view, so without evidence
    for f in tmp.iterdir():
        f.unlink()
    tmp.rmdir()
    score.rows = [r for r in score.rows if r[4] != "correct"] or [["every value matched", "", "", "", "", ""]]
    score.save("spreadsheets_misses")
    return {"fields": score.table(), "rows_expected": expected, "rows_found": found, "timing": timing(docs, wall)}


def broken(api, seed: int):
    """Files that must fail, and must say why."""
    rng = random.Random(seed)
    inv = synth.make(rng, synth.TRAIN[0])
    pdf = synth.draw(inv, synth.TRAIN[0], rng)
    page = synth.scan(pdf, rng)[0]
    jpg, png = cv2.imencode(".jpg", page)[1].tobytes(), cv2.imencode(".png", page)[1].tobytes()
    import openpyxl

    buf = io.BytesIO()
    openpyxl.Workbook().save(buf)
    blank_book = buf.getvalue()
    noise = bytes(rng.randrange(256) for _ in range(5000))
    cases = [
        ("empty.pdf", b"", "empty_file"), ("empty.csv", b"", "empty_file"), ("empty.png", b"", "empty_file"),
        ("noise.pdf", b"\x01" + noise, "corrupt_file"), ("noise.xlsx", b"\x01" + noise, "corrupt_file"), ("noise.tiff", b"\x01" + noise, "corrupt_file"),
        ("header-only.pdf", b"%PDF-1.7\n" + noise, "corrupt_file"), ("cut.pdf", pdf[:300], "corrupt_file"),
        ("text.jpg", b"hello " * 200, "corrupt_file"), ("cut.png", png[:60], "unreadable"), ("header-only.jpg", jpg[:20], "corrupt_file"),
        ("cut.xlsx", blank_book[:900], "corrupt_file"), ("not-a-workbook.xlsx", _zip(), "unsupported_type"),
        ("blank.xlsx", blank_book, "no_content"), ("blank.csv", b"\n\n\n", "no_content"), ("locked.pdf", samples.locked_pdf(), "encrypted"),
        ("noise.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + noise, "corrupt_file"),
    ]  # fmt: skip
    survivable = [
        ("pdf-named-jpg.jpg", pdf + b"\n%1"),
        ("junk-before-header.pdf", b"\r\n\r\n" + pdf + b"\n%2"),
        ("half-a-photo.jpg", jpg[: int(len(jpg) * 0.7)]),
    ]
    docs, wall = run_batch(api, [(n, d) for n, d, _ in cases] + survivable)
    rows = [
        {"file": n, "expected": e, "got": docs[n]["error_code"] or docs[n]["status"], "message": docs[n]["error_message"]}
        for n, _, e in cases
    ]
    rows += [{"file": n, "expected": "done", "got": docs[n]["status"], "message": docs[n]["error_message"]} for n, _ in survivable]
    return {
        "cases": rows,
        "handled_as_intended": sum(r["expected"] == r["got"] for r in rows),
        "total": len(rows),
        "wall_seconds": round(wall, 1),
    }


def _zip() -> bytes:
    import zipfile

    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", "<w:document/>")
    return b.getvalue()


def long_pdf(api, pages: int, seed: int, scanned: int = 0):
    """Many invoices in one file. Checks the splitting as well as the speed."""
    rng = random.Random(seed)
    data, gold = synth.bundle(rng, synth.TRAIN, scanned or pages)
    name = f"bundle-{scanned or pages}{'-scanned' if scanned else ''}.pdf"
    if scanned:
        data = samples.image_pdf(synth.scan(data, rng))
    docs, wall = run_batch(api, [(name, data)])
    doc = docs[name]
    recs = api.records(doc["id"])
    spans = {(r["page_from"], r["page_to"]): r for r in recs}
    score = Score()
    exact = 0
    for g in gold:
        r = spans.get((g["page_from"], g["page_to"]))
        exact += r is not None
        r = r or next((x for x in recs if x["page_from"] == g["page_from"]), None)
        score.add(name, api.full(r["id"]) if r else None, g)
    score.save(f"bundle{'_scanned' if scanned else ''}")
    stage = {}
    for e in doc["history"]:
        stage[e["stage"]] = stage.get(e["stage"], 0) + (e["ms"] or 0) / 1000
    return {
        "pages": doc["page_count"], "megabytes": round(len(data) / 1e6, 1), "status": doc["status"], "wall_seconds": round(wall, 1),
        "pages_per_second": round(doc["page_count"] / wall, 2), "stage_seconds": {k: round(v, 1) for k, v in stage.items()},
        "invoices": len(gold), "records": len(recs), "split_exactly": exact, "split_rate": round(exact / len(gold), 4), "fields": score.table(),
    }  # fmt: skip


def cross_check(api, sets: int, seed: int):
    """PDF bundle against an Excel register with known differences."""
    rng = random.Random(seed)
    tp = Counter()
    planted = Counter()
    false_alarms = clean = 0
    en = [t for t in synth.TRAIN if t.numbers == "en"]
    for k in range(sets):
        data, gold = synth.bundle(rng, en, 30)
        gold = [g for g in gold if g["currency"]]
        booked, truth = [], {}
        for g in gold:
            b = dict(g)
            kind = rng.choice(["total", "date", "number", "missing"]) if rng.random() < 0.25 else None
            if kind == "total":
                b["total"] = str(Decimal(b["total"]) + rng.choice([1, 9, 90, -10]))
            elif kind == "date":
                b["invoice_date"] = (date.fromisoformat(b["invoice_date"]) + timedelta(days=rng.choice([1, 30]))).isoformat()
            elif kind == "number":
                last = b["invoice_number"][-1]
                b["invoice_number"] = b["invoice_number"][:-1] + str((int(last) + 1) % 10)
            truth[squash(g["invoice_number"])] = kind
            if kind != "missing":
                booked.append(b)
        path = OUT / "_register.xlsx"
        samples.register_xlsx(path, booked)
        docs, _ = run_batch(api, [(f"cross-{k}.pdf", data), (f"cross-{k}.xlsx", path.read_bytes())])
        path.unlink()
        r = api.post(
            "/reconciliations", {"left_documents": [docs[f"cross-{k}.pdf"]["id"]], "right_documents": [docs[f"cross-{k}.xlsx"]["id"]]}
        )
        while (res := api.get(f"/reconciliations/{r['id']}", limit=1000))["status"] == "queued":
            time.sleep(0.2)
        seen = {squash(x["left"]["invoice_number"]): x for x in res["rows"] if x["left"]}
        for key, kind in truth.items():
            x = seen.get(key)
            status = x["status"] if x else "absent"
            fields = {d["field"] for d in x["differences"]} if x else set()
            if kind is None:
                clean += 1
                false_alarms += status != "match"
                continue
            planted[kind] += 1
            tp[kind] += {
                "total": status == "mismatch" and "total" in fields,
                "date": status == "mismatch" and "invoice_date" in fields,
                "number": status == "possible",
                "missing": status == "only_left",
            }[kind]
    return {"pairs_of_files": sets, "planted": dict(planted), "found": dict(tp), "recall": round(sum(tp.values()) / sum(planted.values()), 4),
            "matching_invoices": clean, "false_alarms": false_alarms}  # fmt: skip


QUERIES = [  # wording that never appears in the documents, and an item it should find
    ("something to sit on at work", "Ergonomic desk chair"), ("computer screens", "24 inch monitor, IPS"), ("bean counting help every three months", "Quarterly bookkeeping"),
    ("attorney looked over our rental agreement", "Legal review of lease"), ("janitorial work", "Cleaning contract, monthly"), ("bottled drinking water", "Mineral water 24 x 500 ml"),
    ("poultry", "Chicken breast, chilled, kg"), ("network security appliance", "Managed firewall, monthly"), ("elevator servicing", "Lift maintenance visit"),
    ("rebar", "Deformed steel bar 12 mm"), ("wall paint for outdoors", "Exterior emulsion 20 L"), ("employee course", "Training workshop, two days"),
    ("destroying confidential papers", "Document shredder P-4"), ("web address registration", "Domain renewal, one year"), ("printer ink", "Black toner cartridge CF259A"),
    ("pictures taken at an event", "Photography, half day"), ("caulk", "Silicone sealant, clear"), ("trucking goods between cities", "Transport Dhaka to Chattogram"),
    ("coffee", "Espresso beans 1 kg"), ("guards after dark", "Security guard, night shift"),
]  # fmt: skip


def searching(api, seed: int):
    """One invoice per catalogue item, so every query has exactly one right answer."""
    rng = random.Random(seed)
    en = [t for t in synth.TRAIN if t.numbers == "en"]
    everything = [i for group in synth.ITEMS.values() for i in group.split("|")]
    files, owner, numbers = [], {}, []
    for k, item in enumerate(everything):
        t = rng.choice(en)
        inv = synth.make(rng, t, lines=1)
        inv.items[0]["description"] = item
        files.append((f"item-{k}.pdf", synth.draw(inv, t, rng)))
        owner[item] = f"item-{k}.pdf"
        numbers.append((inv.invoice_number, inv.supplier_name, f"item-{k}.pdf"))
    run_batch(api, files)

    def rank(q, mode, want):
        hits = [h["filename"] for h in api.get("/search", q=q, mode=mode, limit=100)["hits"] if h["filename"].startswith("item-")]
        return hits.index(want) + 1 if want in hits else None

    def summary(ranks):
        return {"queries": len(ranks), "top_1": sum(r == 1 for r in ranks if r), "top_5": sum(r <= 5 for r in ranks if r),
                "mean_reciprocal_rank": round(sum(1 / r for r in ranks if r) / len(ranks), 3)}  # fmt: skip

    t = time.time()
    out = {m: summary([rank(q, m, owner[i]) for q, i in QUERIES]) for m in ("keyword", "semantic", "hybrid")}
    out["by_invoice_number"] = summary([rank(n, "hybrid", f) for n, _, f in numbers])
    out["by_supplier"] = summary([rank(s, "hybrid", f) for _, s, f in numbers])
    calls = 3 * len(QUERIES) + 2 * len(numbers)
    out["milliseconds_per_query"] = round((time.time() - t) / calls * 1000, 1)
    out["misses_semantic"] = [q for q, i in QUERIES if (rank(q, "semantic", owner[i]) or 99) > 5]
    return out


# ------------------------------------------------------------------


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--sroie", type=Path)
    ap.add_argument("--invoices", type=Path)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--workers", type=int, default=2, help="only recorded in the report")
    a = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    api = Api(a.api)
    path = OUT / "results.json"
    results = json.loads(path.read_text()) if path.exists() and a.only else {}

    runs = {
        "supplier_invoices": lambda: real_invoices(api, a.invoices),
        "generated_digital": lambda: generated(api, 240, False, 9301),
        "spreadsheets": lambda: spreadsheets(api, 9302),
        "broken_files": lambda: broken(api, 9303),
        "cross_check": lambda: cross_check(api, 12, 9304),
        "search": lambda: searching(api, 9305),
        "long_pdf": lambda: long_pdf(api, 1000, 9306),
        "generated_scans": lambda: generated(api, 120, True, 9307),
        "long_scanned_pdf": lambda: long_pdf(api, 0, 9308, scanned=100),
        "receipts": lambda: receipts(api, a.sroie),
    }
    for name, run in runs.items():
        if a.only and name not in a.only:
            continue
        t = time.time()
        results[name] = run()
        results[name]["evaluation_seconds"] = round(time.time() - t, 1)
        print(f"== {name} ({time.time() - t:.0f} s)")
        print(json.dumps({k: v for k, v in results[name].items() if k not in ("calibration", "cases")}, indent=1)[:2500], flush=True)
        results["machine"] = {
            "cpu_count": __import__("os").cpu_count(),
            "python": platform.python_version(),
            "system": platform.system(),
            "workers": a.workers,
        }
        path.write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
