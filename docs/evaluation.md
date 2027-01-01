# Evaluation

Every number on this page was measured by uploading files to the running system through its API and comparing what came back with the labels. The scripts are `backend/evaluation/evaluate.py` and `report.py`, the raw outcome of every field of every document is in `backend/evaluation/results`.

The language model step was **off**. These figures are for the built-in extractor alone.

## In short

- On 184 real receipts from shops the system had never seen, the total was right on 75.0%, the date on 96.8% and the supplier on 77.3%. Wrong totals were published on 10 of them, the other misses were left blank.
- On 240 generated invoices with unfamiliar layouts, 98.8% of all fields were right, and 95.3% after printing and scanning 120 of the same kind.
- A digital PDF of 1,000 pages with 781 invoices took 85 seconds, and 781 of the invoices were cut at exactly the right pages.
- 594 of 594 readable documents were processed to the end (100.0%), a failure rate of 0.0%. 20 of 20 damaged files were handled as intended.
- Cross-checking PDF against Excel found 61 of 61 planted differences, with 1 false alarm in 181 matching invoices.

![Outcome per field](evaluation.png)

## How a field is scored

**Correct** means equal after normalising: amounts to the cent, dates exactly, numbers without punctuation, names with at least 90% of characters in agreement. **Left blank** means the document has the value and the system declined to give one. **Wrong** means it published something else, or published a value that is not on the document.

*Accuracy* is correct out of all. *Precision* is correct out of those published, which is what decides whether the output can be trusted.

## Real receipts

The SROIE set (ICDAR 2019) has 626 scanned receipts from Malaysia labelled with company, date and total. They were divided by company, 441 for training and 185 for testing, so no test shop was ever seen in training. Many are crumpled, faint or tilted.

| Field | Documents | Correct | Left blank | Wrong | Accuracy | Precision |
|---|---|---|---|---|---|---|
| Invoice date | 185 | 179 | 6 | 0 | 96.8% | 100.0% |
| Supplier | 185 | 143 | 30 | 12 | 77.3% | 92.3% |
| Total | 184 | 138 | 36 | 10 | 75.0% | 93.2% |
| All fields | 554 | 460 | 72 | 22 | 83.0% | 95.4% |

Of the 94 misses, 72 are blanks. Typical causes are OCR losing the decimal point of a total, and shop names that exist only as a logo or are printed over two lines.

Released without review: 14 of 185 (7.6%), of which 2 had a wrong value.

## Generated invoices, unfamiliar layouts

Public sets do not label tax, customer and line items together, so these are drawn by `evaluation/synth.py`. Training uses twelve templates. The test uses four others, with different label wording, totals printed above the table or stacked at the edge, and number and date run into one line. One in four has a planted fault.

| Field | Documents | Correct | Left blank | Wrong | Accuracy | Precision |
|---|---|---|---|---|---|---|
| Invoice number | 240 | 240 | 0 | 0 | 100.0% | 100.0% |
| Invoice date | 240 | 236 | 4 | 0 | 98.3% | 100.0% |
| Supplier | 240 | 239 | 1 | 0 | 99.6% | 100.0% |
| Customer | 240 | 237 | 2 | 1 | 98.8% | 99.6% |
| Subtotal | 240 | 240 | 0 | 0 | 100.0% | 100.0% |
| Tax | 240 | 235 | 5 | 0 | 97.9% | 100.0% |
| Total | 240 | 230 | 10 | 0 | 95.8% | 100.0% |
| Currency | 240 | 239 | 0 | 1 | 99.6% | 99.6% |
| All fields | 1920 | 1896 | 22 | 2 | 98.8% | 99.9% |

Line items: 1240 of 1240 lines matched in full, which means description, quantity, price and amount. Released without review: 109 of 240 (45.4%), of which 0 had a wrong value.

These are drawn by the same hand that wrote the extractor. They are good for measuring fields and faults that no public set covers, and they are easier than real life. The receipts are the better guide to accuracy in the field.

### The same kind, scanned

120 invoices rendered, tilted, blurred, unevenly lit, given grain and saved as PDF, JPG, PNG or TIFF without a text layer. Half at 200 dpi with light damage, half at 150 dpi with heavy damage.

| Field | Documents | Correct | Left blank | Wrong | Accuracy | Precision |
|---|---|---|---|---|---|---|
| Invoice number | 120 | 109 | 9 | 2 | 90.8% | 98.2% |
| Invoice date | 120 | 115 | 4 | 1 | 95.8% | 99.1% |
| Supplier | 120 | 118 | 2 | 0 | 98.3% | 100.0% |
| Customer | 120 | 114 | 4 | 2 | 95.0% | 98.3% |
| Subtotal | 120 | 119 | 1 | 0 | 99.2% | 100.0% |
| Tax | 120 | 114 | 6 | 0 | 95.0% | 100.0% |
| Total | 120 | 106 | 13 | 1 | 88.3% | 99.1% |
| Currency | 120 | 120 | 0 | 0 | 100.0% | 100.0% |
| All fields | 960 | 915 | 39 | 6 | 95.3% | 99.4% |

Light damage 95.2%, heavy damage 95.4% over all fields. Line items matched in full: 700 of 710. Released without review: 41 of 120 (34.2%), of which 1 had a wrong value.

## Real supplier invoices

Eleven PDFs from the test files of the invoice2data project, labelled by hand. They come from Amazon, Flipkart, Coolblue, Free, QualityHosting and others, in English, Dutch, German and French. This set is small, and it was looked at during development, so read it as an illustration.

| Field | Documents | Correct | Left blank | Wrong | Accuracy | Precision |
|---|---|---|---|---|---|---|
| Invoice number | 11 | 9 | 2 | 0 | 81.8% | 100.0% |
| Invoice date | 11 | 9 | 1 | 1 | 81.8% | 90.0% |
| Supplier | 11 | 5 | 4 | 2 | 45.5% | 71.4% |
| Customer | 11 | 3 | 4 | 4 | 27.3% | 42.9% |
| Subtotal | 11 | 6 | 0 | 5 | 54.5% | 54.5% |
| Tax | 11 | 10 | 0 | 1 | 90.9% | 90.9% |
| Total | 11 | 10 | 1 | 0 | 90.9% | 100.0% |
| Currency | 11 | 7 | 4 | 0 | 63.6% | 100.0% |
| All fields | 88 | 59 | 16 | 13 | 67.0% | 81.9% |

This is the hardest set and it shows the limits. Supplier names that are only in a logo, a customer given without any label, and a bare dollar sign account for most blanks. None of the eleven was released without review.

## Spreadsheets

36 files: registers as XLSX, XLS and CSV with four separators and encodings, workbooks used as invoice forms, and one list of 5,000 rows. 6,937 of 6,937 rows were found, and 100.0% of 48,571 cells were right. All of it took 38 seconds.

## Long files

| File | Pages | Invoices | Time | Pages per second | Split exactly | Fields right |
|---|---|---|---|---|---|---|
| Digital | 1,000 | 781 | 85 s | 11.77 | 100.0% | 99.9% |
| Scanned | 100 | 76 | 311 s | 0.32 | 98.7% | 98.9% |

Both were made from the training templates. They test splitting and speed rather than extraction. At the measured rate, 1,000 scanned pages would take about 52 minutes on this machine with two cores.

## Validation

| Planted fault | Documents | Reported by the matching rule |
|---|---|---|
| Total changed | 15 | 10 |
| Tax changed | 15 | 11 |
| One line amount changed | 15 | 15 |
| Invoice number removed | 15 | 15 |
| Date removed | 15 | 14 |
| Customer removed | 15 | 14 |

Of these 90 documents, 89 were sent to review. Where the matching rule did not fire, one of the figures had been left blank, which is itself a finding. On 270 documents without a fault there were 0 false arithmetic alarms.

## Cross-checking

12 pairs of a PDF with about 25 invoices and an Excel register in which a quarter of the rows had been tampered with.

| Difference | Planted | Found |
|---|---|---|
| Total changed | 16 | 16 |
| Date changed | 17 | 17 |
| Number mistyped | 19 | 19 |
| Missing from the register | 9 | 9 |

## Search

60 invoices, one for each item of the catalogue. Twenty questions use words that appear in none of them, such as "attorney looked over our rental agreement" for a legal review of a lease.

| Query | Asked | First | In the first five |
|---|---|---|---|
| Paraphrased, words only | 20 | 0 | 0 |
| Paraphrased, by meaning | 20 | 16 | 16 |
| Paraphrased, both | 20 | 16 | 16 |
| Invoice number | 60 | 60 | 60 |
| Supplier name | 60 | 60 | 60 |

Average response 16 ms. Not found by meaning: "bean counting help every three months", "janitorial work", "wall paint for outdoors", "trucking goods between cities".

## Confidence

On the real receipts, how often was a published value right, given what the system claimed?

| Claimed | Values | Average claim | Actually right |
|---|---|---|---|
| 0.5 to 0.6 | 18 | 55.5% | 83.3% |
| 0.6 to 0.7 | 19 | 64.9% | 73.7% |
| 0.7 to 0.8 | 29 | 76.0% | 79.3% |
| 0.8 to 0.9 | 31 | 85.5% | 96.8% |
| 0.9 to 1.0 | 385 | 97.9% | 98.2% |

## Time

2 worker processes on a virtual machine with 2 cores and no GPU, all files of a set uploaded at once.

| Set | Documents | Pages | Total | Per document | Reading a page, median | 95th percentile |
|---|---|---|---|---|---|---|
| Real receipts | 185 | 185 | 381.5 s | 2.06 s | 3.68 s | 5.304 s |
| Digital invoices | 240 | 240 | 29.2 s | 0.12 s | 0.004 s | 0.008 s |
| Scanned invoices | 120 | 120 | 316.2 s | 2.64 s | 4.932 s | 6.319 s |
| Spreadsheets | 36 | 74 | 37.6 s | 1.04 s | 0.057 s | 0.882 s |

OCR is almost the whole cost of a scan. It runs on the processor and scales with cores.

## Damaged files

20 files: empty, cut short, random bytes, wrong extension, password protected, blank workbook, and three that are damaged but still readable. 20 ended as intended, each with a message that names the problem. The list is in `results.json` under `broken_files`.

## Choice of OCR engine

60 receipts from the training shops, 453 printed amounts.

| Engine | Amounts recovered | Seconds per page |
|---|---|---|
| PP-OCR | 97.4% | 1.66 |
| Tesseract 5 | 62.0% | 1.19 |

## What to keep in mind

- The language model step has never been measured, for want of an API key. It should help most on the real supplier invoices.
- The evaluation was run three times. The first two runs exposed faults in date handling, in the treatment of truncated images and in the scoring script. Those were fixed, and the generated sets were drawn again with new seeds for the final run shown here. The receipts were only ever used in the final run.
- SROIE does not label invoice numbers, tax or lines, so those are unproven on real receipts. Line items on till receipts are the weakest part, from looking at them.
- All real documents are in Latin script.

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
