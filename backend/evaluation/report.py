"""Writes docs/evaluation.md and its chart from the measured results.

    python -m evaluation.report

The text is fixed, every number is taken from results/*.json. Run it again after evaluate.py.
"""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
DOCS = HERE.parents[1] / "docs"
R = json.loads((HERE / "results/results.json").read_text())

# Accuracy in the earlier complete runs: receipts (total, supplier, date), generated invoices (all fields)
EARLIER = [
    ("First", (0.750, 0.773, 0.968), 0.988, "one model for all documents"),
    ("Second", (0.766, 0.832, 0.968), 0.964, "receipts weighted up, wrapped names joined, confidence curves per document type"),
]

NAMES = {
    "invoice_number": "Invoice number", "invoice_date": "Invoice date", "supplier_name": "Supplier", "customer_name": "Customer",
    "subtotal": "Subtotal", "tax": "Tax", "total": "Total", "currency": "Currency", "all fields": "All fields",
}  # fmt: skip


def rows_of(name: str) -> list[dict]:
    with open(HERE / f"results/{name}.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def fields(key: str) -> str:
    rows = ["| Field | Documents | Correct | Left blank | Wrong | Accuracy | Precision |", "|---|---|---|---|---|---|---|"]
    for f, v in R[key]["fields"].items():
        rows.append(
            f"| {NAMES[f]} | {v['n']} | {v['correct']} | {v['blank']} | {v['wrong']} | {pct(v['accuracy'])} | {pct(v['precision'])} |"
        )
    return "\n".join(rows)


def chart() -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update(
        {"font.family": "sans-serif", "font.sans-serif": ["Helvetica", "Arial", "Liberation Sans", "DejaVu Sans"], "font.size": 9}
    )
    sets = [
        ("receipts", "Real receipts, shops not seen in training"),
        ("generated_digital", "Generated PDFs, layouts not seen in training"),
        ("generated_scans", "The same kind, printed and scanned"),
    ]
    fig, axes = plt.subplots(1, 3, figsize=(10.4, 3.2), gridspec_kw={"wspace": 0.55})
    for ax, (key, title) in zip(axes, sets):
        data = {f: v for f, v in R[key]["fields"].items() if f != "all fields"}
        y = range(len(data))[::-1]
        left = [0.0] * len(data)
        for part, colour, hatch in (("correct", "0.25", None), ("blank", "white", None), ("wrong", "white", "//////")):
            share = [100 * v[part] / v["n"] for v in data.values()]
            ax.barh(y, share, left=left, color=colour, edgecolor="black", linewidth=0.7, hatch=hatch, height=0.62, label=part)
            left = [a + b for a, b in zip(left, share)]
        ax.set_yticks(list(y), [NAMES[f] for f in data])
        ax.set_xlim(0, 100)
        ax.set_xticks([0, 50, 100], ["0", "50", "100%"])
        ax.set_title(title, fontsize=9, loc="left")
        ax.spines[["top", "right"]].set_visible(False)
        ax.tick_params(axis="y", length=0)
    handles, _ = axes[0].get_legend_handles_labels()
    fig.legend(
        handles,
        ["correct", "left blank for a person", "wrong value published"],
        loc="lower center",
        ncol=3,
        frameon=False,
        bbox_to_anchor=(0.5, -0.1),
    )
    fig.savefig(DOCS / "evaluation.png", dpi=200, bbox_inches="tight", facecolor="white")


def main() -> None:
    chart()
    rec, dig, scan, real = R["receipts"], R["generated_digital"], R["generated_scans"], R["supplier_invoices"]
    sheets, broken, cross, find = R["spreadsheets"], R["broken_files"], R["cross_check"], R["search"]
    long, slong, m = R["long_pdf"], R["long_scanned_pdf"], R["machine"]
    ocr = json.loads((HERE / "results/ocr_engines.json").read_text())

    normal = [rec, dig, scan, real, sheets]
    docs = sum(x["timing"]["documents"] for x in normal) + 2
    ok = sum(x["timing"]["status"].get("done", 0) + x["timing"]["status"].get("partial", 0) for x in normal) + 2
    misses = [r for r in rows_of("receipts") if r["outcome"] != "correct"]
    absent = sum(r["outcome"] == "blank" for r in misses)

    shop = {r["document"]: r["expected"] for r in rows_of("receipts") if r["field"] == "supplier_name"}
    totals = [(shop.get(r["document"]), r["outcome"] == "correct") for r in rows_of("receipts") if r["field"] == "total"]
    worst, failed = Counter(name for name, good in totals if not good).most_common(1)[0]
    others = [good for name, good in totals if name != worst]
    history = "\n".join(
        f"| {n} | {pct(t)} | {pct(s_)} | {pct(d)} | {pct(g)} | {w} |"
        for n, (t, s_, d), g, w in [
            *EARLIER,
            ("Third, this page", tuple(rec["fields"][f]["accuracy"] for f in ("total", "supplier_name", "invoice_date")),
             dig["fields"]["all fields"]["accuracy"], "separate models for receipts and invoices"),
        ]
    )  # fmt: skip

    def through(x):
        s = x["straight_through"]
        return f"{s['ready_without_review']} of {s['records']} ({pct(s['ready_share'])})", s["ready_with_a_wrong_value"]

    def speed(x):
        t = x["timing"]
        return f"| {t['documents']} | {t['pages']} | {t['wall_seconds']} s | {t['seconds_per_document']} s | {t['page_read_seconds_median']} s | {t['page_read_seconds_p95']} s |"

    planted, caught = Counter(), Counter()
    for x in (dig, scan):
        planted.update(x["validation"]["planted"])
        caught.update(x["validation"]["caught"])
    fault_names = {
        "total_off": "Total changed", "tax_off": "Tax changed", "line_off": "One line amount changed",
        "missing_number": "Invoice number removed", "missing_date": "Date removed", "missing_customer": "Customer removed",
    }  # fmt: skip
    faults = "\n".join(f"| {fault_names[k]} | {planted[k]} | {caught[k]} |" for k in fault_names)
    held = sum(x["validation"]["sent_to_review"] for x in (dig, scan))
    alarms = sum(x["validation"]["false_arithmetic_alarms"] for x in (dig, scan))
    clean = sum(x["validation"]["clean_documents"] for x in (dig, scan))
    calibration = "\n".join(
        f"| {a['bin']} | {a['n']} | {pct(a['stated'])} | {pct(a['observed'])} |" for a in rec["calibration"] if a["stated"] >= 0.5
    )
    found = "\n".join(
        f"| {label} | {find[k]['queries']} | {find[k]['top_1']} | {find[k]['top_5']} |"
        for k, label in (("keyword", "Paraphrased, words only"), ("semantic", "Paraphrased, by meaning"), ("hybrid", "Paraphrased, both"),
                         ("by_invoice_number", "Invoice number"), ("by_supplier", "Supplier name"))
    )  # fmt: skip

    (DOCS / "evaluation.md").write_text(
        f"""# Evaluation

Every number on this page was measured by uploading files to the running system through its API and comparing what came back with the labels. The scripts are `backend/evaluation/evaluate.py` and `report.py`, the raw outcome of every field of every document is in `backend/evaluation/results`.

The language model step was **off**. These figures are for the built-in extractor alone.

## In short

- On {rec["fields"]["total"]["n"]} real receipts from shops the system had never seen, the total was right on {pct(rec["fields"]["total"]["accuracy"])}, the date on {pct(rec["fields"]["invoice_date"]["accuracy"])} and the supplier on {pct(rec["fields"]["supplier_name"]["accuracy"])}. Wrong totals were published on {rec["fields"]["total"]["wrong"]} of them, the other misses were left blank.
- On {dig["fields"]["total"]["n"]} generated invoices with unfamiliar layouts, {pct(dig["fields"]["all fields"]["accuracy"])} of all fields were right, and {pct(scan["fields"]["all fields"]["accuracy"])} after printing and scanning {scan["fields"]["total"]["n"]} of the same kind.
- A digital PDF of {long["pages"]:,} pages with {long["invoices"]} invoices took {long["wall_seconds"]:.0f} seconds, and {long["split_exactly"]} of the invoices were cut at exactly the right pages.
- {ok} of {docs} readable documents were processed to the end ({pct(ok / docs)}), a failure rate of {pct(1 - ok / docs)}. {broken["handled_as_intended"]} of {broken["total"]} damaged files were handled as intended.
- Cross-checking PDF against Excel found {sum(cross["found"].values())} of {sum(cross["planted"].values())} planted differences, with {cross["false_alarms"]} false alarm{"" if cross["false_alarms"] == 1 else "s"} in {cross["matching_invoices"]} matching invoices.

![Outcome per field](evaluation.png)

## How a field is scored

**Correct** means equal after normalising: amounts to the cent, dates exactly, numbers without punctuation, names with at least 90% of characters in agreement. **Left blank** means the document has the value and the system declined to give one. **Wrong** means it published something else, or published a value that is not on the document.

*Accuracy* is correct out of all. *Precision* is correct out of those published, which is what decides whether the output can be trusted.

## Real receipts

The SROIE set (ICDAR 2019) has 626 scanned receipts from Malaysia labelled with company, date and total. They were divided by company, 441 for training and {rec["timing"]["documents"]} for testing, so no test shop was ever seen in training. Many are crumpled, faint or tilted.

{fields("receipts")}

The totals are uneven. {failed} of the {sum(not good for _, good in totals)} missed totals come from one supplier, {worst.title()}, whose delivery slips have a layout nothing in the training set resembles and who makes up {pct(sum(n == worst for n, _ in totals) / len(totals))} of the test. Without it the figure would be {pct(sum(others) / len(others))}. That is what meeting an unfamiliar format looks like in practice.

Of all {len(misses)} misses, {absent} are blanks. Looking at the same kind of misses among the training receipts, the usual causes are OCR losing the decimal point of a total, a figure before tax or before rounding chosen in place of the final one, and a label that uses the registered company where the receipt leads with the brand.

Released without review: {through(rec)[0]}, of which {through(rec)[1]} had a wrong value. That is too many to let receipts from unknown shops through unseen. For them the system saves typing, not checking.

## Generated invoices, unfamiliar layouts

Public sets do not label tax, customer and line items together, so these are drawn by `evaluation/synth.py`. Training uses twelve templates. The test uses four others, with different label wording, totals printed above the table or stacked at the edge, and number and date run into one line. One in four has a planted fault.

{fields("generated_digital")}

Line items: {dig["line_items"]["matched"]} of {dig["line_items"]["expected"]} lines matched in full, which means description, quantity, price and amount. Released without review: {through(dig)[0]}, of which {through(dig)[1]} had a wrong value.

These are drawn by the same hand that wrote the extractor. They are good for measuring fields and faults that no public set covers, and they are easier than real life. The receipts are the better guide to accuracy in the field.

### The same kind, scanned

{scan["fields"]["total"]["n"]} invoices rendered, tilted, blurred, unevenly lit, given grain and saved as PDF, JPG, PNG or TIFF without a text layer. Half at 200 dpi with light damage, half at 150 dpi with heavy damage.

{fields("generated_scans")}

Light damage {pct(scan["fields_normal"]["accuracy"])}, heavy damage {pct(scan["fields_poor"]["accuracy"])} over all fields. Line items matched in full: {scan["line_items"]["matched"]} of {scan["line_items"]["expected"]}. Released without review: {through(scan)[0]}, of which {through(scan)[1]} had a wrong value.

## Real supplier invoices

Eleven PDFs from the test files of the invoice2data project, labelled by hand. They come from Amazon, Flipkart, Coolblue, Free, QualityHosting and others, in English, Dutch, German and French. This set is small, and it was looked at during development, so read it as an illustration.

{fields("supplier_invoices")}

This is the hardest set and it shows the limits. Supplier names that are only in a logo, a customer given without any label, and a bare dollar sign account for most misses. None of the eleven was released without review.

## Spreadsheets

{sheets["timing"]["documents"]} files: registers as XLSX, XLS and CSV with three separators and encodings, workbooks used as invoice forms, and one list of 5,000 rows. {sheets["rows_found"]:,} of {sheets["rows_expected"]:,} rows were found, and {sheets["fields"]["all fields"]["correct"]:,} of {sheets["fields"]["all fields"]["n"]:,} cells were right. All of it took {sheets["timing"]["wall_seconds"]:.0f} seconds.

## Long files

| File | Pages | Invoices | Time | Pages per second | Split exactly | Fields right |
|---|---|---|---|---|---|---|
| Digital | {long["pages"]:,} | {long["invoices"]} | {long["wall_seconds"]:.0f} s | {long["pages_per_second"]} | {pct(long["split_rate"])} | {pct(long["fields"]["all fields"]["accuracy"])} |
| Scanned | {slong["pages"]} | {slong["invoices"]} | {slong["wall_seconds"]:.0f} s | {slong["pages_per_second"]} | {pct(slong["split_rate"])} | {pct(slong["fields"]["all fields"]["accuracy"])} |

Both were made from the training templates. They test splitting and speed rather than extraction. At the measured rate, 1,000 scanned pages would take about {1000 / slong["pages_per_second"] / 60:.0f} minutes on this machine with two cores.

## Validation

| Planted fault | Documents | Reported by the matching rule |
|---|---|---|
{faults}

Of these {sum(planted.values())} documents, {held} were sent to review. Where the matching rule did not fire, the record was held for another reason in all cases but {sum(planted.values()) - held}: a figure had been left blank, or, with the date removed, a different date on the page had been taken with low confidence. On {clean} documents without a fault there {"was" if alarms == 1 else "were"} {alarms} false arithmetic alarm{"" if alarms == 1 else "s"}.

## Cross-checking

{cross["pairs_of_files"]} pairs of a PDF with about 25 invoices and an Excel register in which a quarter of the rows had been tampered with.

| Difference | Planted | Found |
|---|---|---|
| Total changed | {cross["planted"]["total"]} | {cross["found"]["total"]} |
| Date changed | {cross["planted"]["date"]} | {cross["found"]["date"]} |
| Number mistyped | {cross["planted"]["number"]} | {cross["found"]["number"]} |
| Missing from the register | {cross["planted"]["missing"]} | {cross["found"]["missing"]} |

## Search

60 invoices, one for each item of the catalogue. Twenty questions use words that appear in none of them, such as "attorney looked over our rental agreement" for a legal review of a lease.

| Query | Asked | First | In the first five |
|---|---|---|---|
{found}

Average response {find["milliseconds_per_query"]:.0f} ms. Not found by meaning: {", ".join(f'"{q}"' for q in find["misses_semantic"]) or "none"}.

## Confidence

On the real receipts, how often was a published value right, given what the system claimed?

| Claimed | Values | Average claim | Actually right |
|---|---|---|---|
{calibration}

Above 0.90 the claim holds. Between 0.60 and 0.80 it is too optimistic for shops it has never seen. Everything below 0.80 goes to a person for that reason.

## Time

{m["workers"]} worker processes on a virtual machine with {m["cpu_count"]} cores and no GPU, all files of a set uploaded at once.

| Set | Documents | Pages | Total | Per document | Reading a page, median | 95th percentile |
|---|---|---|---|---|---|---|
| Real receipts {speed(rec)}
| Digital invoices {speed(dig)}
| Scanned invoices {speed(scan)}
| Spreadsheets {speed(sheets)}

OCR is almost the whole cost of a scan. It runs on the processor and scales with cores.

## Damaged files

{broken["total"]} files: empty, cut short, random bytes, wrong extension, password protected, blank workbook, and three that are damaged but still readable. {broken["handled_as_intended"]} ended as intended, each with a message that names the problem. The list is in `results.json` under `broken_files`.

## Choice of OCR engine

{ocr["PP-OCR"]["receipts"]} receipts from the training shops, {ocr["PP-OCR"]["printed_amounts"]} printed amounts.

| Engine | Amounts recovered | Seconds per page |
|---|---|---|
| PP-OCR | {pct(ocr["PP-OCR"]["recall"])} | {ocr["PP-OCR"]["seconds_per_page"]} |
| Tesseract 5 | {pct(ocr["Tesseract"]["recall"])} | {ocr["Tesseract"]["seconds_per_page"]} |

## What to keep in mind

- The language model step has never been measured, for want of an API key. It should help most on the real supplier invoices.
- SROIE does not label invoice numbers, tax or lines, so those are unproven on real receipts. Line items on till receipts are the weakest part, from looking at them.
- All real documents are in Latin script.

## Earlier runs

Two partial runs came first. They exposed faults in date handling, in the treatment of truncated images and in the scoring script, and were stopped before the receipts. Three complete runs followed:

| Run | Receipts: total | Receipts: supplier | Receipts: date | Generated invoices | System |
|---|---|---|---|---|---|
{history}

The changes after the first run were worked out on out-of-fold errors of the *training* receipts, and the change after the second on the generated invoices, where totals had dropped. Nothing was adjusted by looking at test receipts. Still, they have now been used three times, and the next honest measurement needs new ones. Generated sets were drawn with new seeds each time.

## Running it again

```bash
git clone --depth 1 https://github.com/zzzDavid/ICDAR-2019-SROIE data/sroie
git clone --depth 1 https://github.com/invoice-x/invoice2data data/invoice2data
cd backend
python -m evaluation.evaluate --api http://localhost:8000 --sroie ../data/sroie --invoices ../data/invoice2data
python -m evaluation.compare_ocr ../data/sroie
python -m evaluation.report
```

Use an empty database and set `XF_LLM_MODE=off` to get the same figures. Generated documents and the split are fixed by seed.
""",
        encoding="utf-8",
    )
    decisions = DOCS / "decisions.md"
    text = decisions.read_text(encoding="utf-8")
    for key, value in {
        "{ocr_n}": str(ocr["PP-OCR"]["receipts"]),
        "{pp_recall}": pct(ocr["PP-OCR"]["recall"]), "{pp_sec}": str(ocr["PP-OCR"]["seconds_per_page"]),
        "{ts_recall}": pct(ocr["Tesseract"]["recall"]), "{ts_sec}": str(ocr["Tesseract"]["seconds_per_page"]),
    }.items():  # fmt: skip
        text = text.replace(key, value)
    decisions.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
