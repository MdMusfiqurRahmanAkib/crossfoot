# Decisions

The short version of why things are the way they are, and what was turned down.

## Python for the backend, not NestJS

OCR, PDF, spreadsheet and model libraries are all Python. A Node API in front would add a second language, a second data model and a network hop, and do nothing but pass calls through. FastAPI gives the same REST layer and its OpenAPI page for free.

## Jobs in PostgreSQL, not Redis and BullMQ

Redis is the usual answer and a fine one. Here it would create a gap: the document row is committed in one system and its job in another, and a crash between the two loses a document without a trace. With the queue in the same database both happen or neither does. `FOR UPDATE SKIP LOCKED` gives each job to one worker. At thousands of documents a day the table is nearly idle. It also means one service less to run, back up and explain.

It would be worth changing at a few hundred jobs per second.

## pgvector, not a separate vector database

Search almost always combines meaning with a filter such as a date range or a currency. In one database that is a `WHERE` clause. In two it is a synchronisation problem. HNSW in pgvector is comfortable up to millions of passages.

## PP-OCR, not Tesseract

Measured rather than assumed, on 60 real receipts from the training shops (`evaluation/compare_ocr.py`):

| Engine | Printed amounts recovered | Seconds per page |
|---|---|---|
| PP-OCR (rapidocr) | 97.4% | 1.66 |
| Tesseract 5 | 62.0% | 1.19 |

PP-OCR is slower. Missing a quarter of the figures is not something later steps can repair. Its weights come inside the Python package, so there is also nothing to install on Windows.

## PDFium, not PyMuPDF

PyMuPDF is faster to write against, but it is AGPL. A company cannot link that into an internal product without buying a licence. PDFium is BSD and is what Chrome uses.

## No pandas for spreadsheets

`read_excel` and `read_csv` guess column types. Invoice `00417` becomes 417, and `3/4/24` becomes a date in whichever order the locale likes. For this job the exact cell content matters more than a data frame, so openpyxl, xlrd and the csv module are used directly.

## A trained ranker first, a language model second

Sending every page to a language model is the obvious design. It was turned down as the default for four reasons.

- **Made-up values.** A ranker that can only point at printed text cannot invent one. A generator can.
- **Confidence.** The ranker's probability can be calibrated against labelled data. A model's own statement of certainty cannot be trusted the same way.
- **Cost and privacy.** Most invoices are ordinary. Paying for and sending out each page of a 1,000 page file is hard to defend when a local model handles it in milliseconds.
- **Availability.** With no key and no network the system still does its job.

The language model is better at layouts nobody has seen, and that is exactly when it is called.

## Boosted trees, not a layout transformer

LayoutLM and similar models would likely do better on unusual pages. They need a GPU or several seconds per page on a CPU, and many more labelled documents than are freely available. The trees are 100 kB, run in milliseconds and are stored as JSON, so the service does not depend on scikit-learn.

## Money is decimal everywhere

`numeric` in the database, `Decimal` in Python, strings in JSON. No figure passes through a float on its way from the page to the screen.

## Missing is better than wrong

Every threshold leans this way. A blank field costs a reviewer a few seconds. A wrong value that looks right costs a payment.

## A bare dollar sign stays empty

`$` is used by more than a dozen currencies. Unless a code, `US$` or similar is printed, the currency is left empty and USD is offered as a suggestion. This lowers the currency score on American invoices and is still the right call.
