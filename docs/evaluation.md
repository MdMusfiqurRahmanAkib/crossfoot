# Evaluation

Every number on this page was measured by uploading files to the running system through its API and comparing what came back with the labels. The scripts are `backend/evaluation/evaluate.py` and `report.py`, the raw outcome of every field of every document is in `backend/evaluation/results`.

The language model step was **off**. These figures are for the built-in extractor alone.

## In short

- On 184 real receipts from shops the system had never seen, the total was right on 76.6%, the date on 96.8% and the supplier on 82.7%. Wrong totals were published on 19 of them, the other misses were left blank.
- On 240 generated invoices with unfamiliar layouts, 97.6% of all fields were right, and 96.5% after printing and scanning 120 of the same kind.
- A digital PDF of 1,000 pages with 789 invoices took 86 seconds, and 789 of the invoices were cut at exactly the right pages.
- 594 of 594 readable documents were processed to the end (100.0%), a failure rate of 0.0%. 20 of 20 damaged files were handled as intended.
- Cross-checking PDF against Excel found 59 of 59 planted differences, with 1 false alarm in 189 matching invoices.

![Outcome per field](evaluation.png)

## How a field is scored

**Correct** means equal after normalising: amounts to the cent, dates exactly, numbers without punctuation, names with at least 90% of characters in agreement. **Left blank** means the document has the value and the system declined to give one. **Wrong** means it published something else, or published a value that is not on the document.

*Accuracy* is correct out of all. *Precision* is correct out of those published, which is what decides whether the output can be trusted.

## Real receipts

The SROIE set (ICDAR 2019) has 626 scanned receipts from Malaysia labelled with company, date and total. They were divided by company, 441 for training and 185 for testing, so no test shop was ever seen in training. Many are crumpled, faint or tilted.

| Field | Documents | Correct | Left blank | Wrong | Accuracy | Precision |
|---|---|---|---|---|---|---|
| Invoice date | 185 | 179 | 6 | 0 | 96.8% | 100.0% |
| Supplier | 185 | 153 | 9 | 23 | 82.7% | 86.9% |
| Total | 184 | 141 | 24 | 19 | 76.6% | 88.1% |
| All fields | 554 | 473 | 39 | 42 | 85.4% | 91.8% |

The totals are uneven. 25 of the 43 missed totals come from one supplier, Gardenia Bakeries (Kl) Sdn Bhd, whose delivery slips have a layout nothing in the training set resembles and who makes up 24.5% of the test. Without it the figure would be 87.1%. That is what meeting an unfamiliar format looks like in practice.

Of all 81 misses, 39 are blanks. Looking at the same kind of misses among the training receipts, the usual causes are OCR losing the decimal point of a total, a figure before tax or before rounding chosen in place of the final one, and a label that uses the registered company where the receipt leads with the brand.

Released without review: 17 of 185 (9.2%), of which 4 had a wrong value. That is too many to let receipts from unknown shops through unseen. For them the system saves typing, not checking.

## Generated invoices, unfamiliar layouts

Public sets do not label tax, customer and line items together, so these are drawn by `evaluation/synth.py`. Training uses twelve templates. The test uses four others, with different label wording, totals printed above the table or stacked at the edge, and number and date run into one line. One in four has a planted fault.

| Field | Documents | Correct | Left blank | Wrong | Accuracy | Precision |
|---|---|---|---|---|---|---|
| Invoice number | 240 | 240 | 0 | 0 | 100.0% | 100.0% |
| Invoice date | 240 | 233 | 3 | 4 | 97.1% | 98.3% |
| Supplier | 240 | 240 | 0 | 0 | 100.0% | 100.0% |
| Customer | 240 | 234 | 6 | 0 | 97.5% | 100.0% |
| Subtotal | 240 | 240 | 0 | 0 | 100.0% | 100.0% |
| Tax | 240 | 239 | 1 | 0 | 99.6% | 100.0% |
| Total | 240 | 208 | 31 | 1 | 86.7% | 99.5% |
| Currency | 240 | 240 | 0 | 0 | 100.0% | 100.0% |
| All fields | 1920 | 1874 | 41 | 5 | 97.6% | 99.7% |

Line items: 1192 of 1192 lines matched in full, which means description, quantity, price and amount. Released without review: 106 of 240 (44.2%), of which 0 had a wrong value.

These are drawn by the same hand that wrote the extractor. They are good for measuring fields and faults that no public set covers, and they are easier than real life. The receipts are the better guide to accuracy in the field.

### The same kind, scanned

120 invoices rendered, tilted, blurred, unevenly lit, given grain and saved as PDF, JPG, PNG or TIFF without a text layer. Half at 200 dpi with light damage, half at 150 dpi with heavy damage.

| Field | Documents | Correct | Left blank | Wrong | Accuracy | Precision |
|---|---|---|---|---|---|---|
| Invoice number | 120 | 116 | 2 | 2 | 96.7% | 98.3% |
| Invoice date | 120 | 119 | 0 | 1 | 99.2% | 99.2% |
| Supplier | 120 | 120 | 0 | 0 | 100.0% | 100.0% |
| Customer | 120 | 118 | 1 | 1 | 98.3% | 99.2% |
| Subtotal | 120 | 119 | 0 | 1 | 99.2% | 99.2% |
| Tax | 120 | 115 | 5 | 0 | 95.8% | 100.0% |
| Total | 120 | 99 | 19 | 2 | 82.5% | 98.0% |
| Currency | 120 | 120 | 0 | 0 | 100.0% | 100.0% |
| All fields | 960 | 926 | 27 | 7 | 96.5% | 99.2% |

Light damage 95.4%, heavy damage 97.5% over all fields. Line items matched in full: 541 of 545. Released without review: 57 of 120 (47.5%), of which 0 had a wrong value.

## Real supplier invoices

Eleven PDFs from the test files of the invoice2data project, labelled by hand. They come from Amazon, Flipkart, Coolblue, Free, QualityHosting and others, in English, Dutch, German and French. This set is small, and it was looked at during development, so read it as an illustration.

| Field | Documents | Correct | Left blank | Wrong | Accuracy | Precision |
|---|---|---|---|---|---|---|
| Invoice number | 11 | 9 | 2 | 0 | 81.8% | 100.0% |
| Invoice date | 11 | 10 | 0 | 1 | 90.9% | 90.9% |
| Supplier | 11 | 5 | 1 | 5 | 45.5% | 50.0% |
| Customer | 11 | 4 | 3 | 4 | 36.4% | 50.0% |
| Subtotal | 11 | 6 | 0 | 5 | 54.5% | 54.5% |
| Tax | 11 | 10 | 0 | 1 | 90.9% | 90.9% |
| Total | 11 | 10 | 1 | 0 | 90.9% | 100.0% |
| Currency | 11 | 7 | 4 | 0 | 63.6% | 100.0% |
| All fields | 88 | 61 | 11 | 16 | 69.3% | 79.2% |

This is the hardest set and it shows the limits. Supplier names that are only in a logo, a customer given without any label, and a bare dollar sign account for most misses. None of the eleven was released without review.

## Spreadsheets

36 files: registers as XLSX, XLS and CSV with three separators and encodings, workbooks used as invoice forms, and one list of 5,000 rows. 7,007 of 7,007 rows were found, and 49,061 of 49,061 cells were right. All of it took 43 seconds.

## Long files

| File | Pages | Invoices | Time | Pages per second | Split exactly | Fields right |
|---|---|---|---|---|---|---|
| Digital | 1,000 | 789 | 86 s | 11.63 | 100.0% | 99.9% |
| Scanned | 100 | 81 | 303 s | 0.33 | 100.0% | 99.1% |

Both were made from the training templates. They test splitting and speed rather than extraction. At the measured rate, 1,000 scanned pages would take about 51 minutes on this machine with two cores.

## Validation

| Planted fault | Documents | Reported by the matching rule |
|---|---|---|
| Total changed | 15 | 9 |
| Tax changed | 15 | 13 |
| One line amount changed | 15 | 15 |
| Invoice number removed | 15 | 15 |
| Date removed | 15 | 12 |
| Customer removed | 15 | 14 |

Of these 90 documents, 89 were sent to review. Where the matching rule did not fire, the record was held for another reason in all cases but 1: a figure had been left blank, or, with the date removed, a different date on the page had been taken with low confidence. On 270 documents without a fault there were 2 false arithmetic alarms.

## Cross-checking

12 pairs of a PDF with about 25 invoices and an Excel register in which a quarter of the rows had been tampered with.

| Difference | Planted | Found |
|---|---|---|
| Total changed | 17 | 17 |
| Date changed | 14 | 14 |
| Number mistyped | 13 | 13 |
| Missing from the register | 15 | 15 |

## Search

60 invoices, one for each item of the catalogue. Twenty questions use words that appear in none of them, such as "attorney looked over our rental agreement" for a legal review of a lease.

| Query | Asked | First | In the first five |
|---|---|---|---|
| Paraphrased, words only | 20 | 0 | 0 |
| Paraphrased, by meaning | 20 | 16 | 16 |
| Paraphrased, both | 20 | 16 | 16 |
| Invoice number | 60 | 60 | 60 |
| Supplier name | 60 | 58 | 60 |

Average response 17 ms. Not found by meaning: "bean counting help every three months", "janitorial work", "wall paint for outdoors", "trucking goods between cities".

## Confidence

On the real receipts, how often was a published value right, given what the system claimed?

| Claimed | Values | Average claim | Actually right |
|---|---|---|---|
| 0.5 to 0.6 | 14 | 54.3% | 78.6% |
| 0.6 to 0.7 | 20 | 65.3% | 50.0% |
| 0.7 to 0.8 | 29 | 75.5% | 62.1% |
| 0.8 to 0.9 | 65 | 84.4% | 81.5% |
| 0.9 to 1.0 | 387 | 97.9% | 98.4% |

Above 0.90 the claim holds. Between 0.60 and 0.80 it is too optimistic for shops it has never seen. Everything below 0.80 goes to a person for that reason.

## Time

2 worker processes on a virtual machine with 2 cores and no GPU, all files of a set uploaded at once.

| Set | Documents | Pages | Total | Per document | Reading a page, median | 95th percentile |
|---|---|---|---|---|---|---|
| Real receipts | 185 | 185 | 395.2 s | 2.14 s | 3.735 s | 5.558 s |
| Digital invoices | 240 | 240 | 28.6 s | 0.12 s | 0.004 s | 0.008 s |
| Scanned invoices | 120 | 120 | 305.8 s | 2.55 s | 4.822 s | 5.874 s |
| Spreadsheets | 36 | 73 | 43.1 s | 1.2 s | 0.082 s | 0.909 s |

OCR is almost the whole cost of a scan. It runs on the processor and scales with cores.

## Damaged files

20 files: empty, cut short, random bytes, wrong extension, password protected, blank workbook, and three that are damaged but still readable. 20 ended as intended, each with a message that names the problem. The list is in `results.json` under `broken_files`.

## Choice of OCR engine

60 receipts from the training shops, 453 printed amounts.

| Engine | Amounts recovered | Seconds per page |
|---|---|---|
| PP-OCR | 97.4% | 1.68 |
| Tesseract 5 | 62.0% | 1.22 |

## What to keep in mind

- The language model step has never been measured, for want of an API key. It should help most on the real supplier invoices.
- SROIE does not label invoice numbers, tax or lines, so those are unproven on real receipts. Line items on till receipts are the weakest part, from looking at them.
- All real documents are in Latin script.

## Earlier runs

Two partial runs came first. They exposed faults in date handling, in the treatment of truncated images and in the scoring script, and were stopped before the receipts. Three complete runs followed:

| Run | Receipts: total | Receipts: supplier | Receipts: date | Generated invoices | System |
|---|---|---|---|---|---|
| First | 75.0% | 77.3% | 96.8% | 98.8% | one model for all documents |
| Second | 76.6% | 83.2% | 96.8% | 96.4% | receipts weighted up, wrapped names joined, confidence curves per document type |
| Third, this page | 76.6% | 82.7% | 96.8% | 97.6% | separate models for receipts and invoices |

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
