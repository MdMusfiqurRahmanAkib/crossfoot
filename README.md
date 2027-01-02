<a href="https://mdmusfiqurrahmanakib.github.io/crossfoot/demo.html"><img src="docs/screens/banner.png" alt="Crossfoot. Reads invoices and receipts, checks that the figures add up, and compares one set with another."></a>

<p align="center">
<a href="https://mdmusfiqurrahmanakib.github.io/crossfoot/demo.html"><b>Live demo</b></a> &nbsp;|&nbsp;
<a href="https://mdmusfiqurrahmanakib.github.io/crossfoot/walkthrough.mp4"><b>Video, 3 minutes</b></a> &nbsp;|&nbsp;
<a href="#start"><b>Run it</b></a> &nbsp;|&nbsp;
<a href="#results"><b>Results</b></a> &nbsp;|&nbsp;
<a href="docs/README.md"><b>Documents</b></a>
</p>

<p align="center"><a href="https://github.com/MdMusfiqurRahmanAkib/crossfoot/actions/workflows/tests.yml"><img src="https://github.com/MdMusfiqurRahmanAkib/crossfoot/actions/workflows/tests.yml/badge.svg" alt="Test status"></a></p>

Invoices arrive as PDFs, scans, phone photos and spreadsheets. Crossfoot pulls out the figures, checks them, compares one set of documents with another, and makes all of it searchable. To *crossfoot* is an accounting term: add a table down and across, and see whether both ways give the same total. In the table above, April does not.

![Reviewing a wrong total, searching by meaning, and comparing a PDF with a spreadsheet](docs/screens/tour.gif)

- **It does not make up values.** Fields are chosen from what is printed on the page. What is missing or unclear stays empty and is shown to a person, with a suggestion if there is one.
- **Every figure can be traced.** Click a field and the page shows where it was read.
- **One file can hold many invoices.** A PDF of 1,000 pages with 789 invoices is split and read in 86 seconds on two cores.
- **PDF against PDF, PDF against Excel.** Two sets of documents are compared row by row: different amounts, mistyped numbers, missing entries.
- **Runs on your own machine.** OCR, extraction and search need no external service. A language model can be connected for difficult pages.

## A look around

<table>
<tr>
<td width="50%" valign="top"><a href="docs/screens/documents.png"><img src="docs/screens/documents.png" alt="Documents"></a><br><b>Documents</b><br>Drop files anywhere on the page. Workers read them in the background.</td>
<td width="50%" valign="top"><a href="docs/screens/document.png"><img src="docs/screens/document.png" alt="One PDF, twelve invoices"></a><br><b>One PDF, twelve invoices</b><br>Each invoice becomes its own record, and the history shows what was done and how long it took.</td>
</tr>
<tr>
<td width="50%" valign="top"><a href="docs/screens/review-list.png"><img src="docs/screens/review-list.png" alt="Review"></a><br><b>Review</b><br>Only records with a finding need a person, and the list says why.</td>
<td width="50%" valign="top"><a href="docs/screens/review.png"><img src="docs/screens/review.png" alt="A wrong total"></a><br><b>A wrong total</b><br>Subtotal and tax do not give the printed total. The figure is shown as it is, not quietly repaired.</td>
</tr>
<tr>
<td width="50%" valign="top"><a href="docs/screens/photo.png"><img src="docs/screens/photo.png" alt="A poor photo"></a><br><b>A poor photo</b><br>Noisy and unevenly lit, read with OCR. Lines, subtotal, tax and total agree.</td>
<td width="50%" valign="top"><a href="docs/screens/duplicate.png"><img src="docs/screens/duplicate.png" alt="The same invoice, sent twice"></a><br><b>The same invoice, sent twice</b><br>Recognised by supplier and number, although the files are not identical.</td>
</tr>
<tr>
<td width="50%" valign="top"><a href="docs/screens/search.png"><img src="docs/screens/search.png" alt="Search by meaning"></a><br><b>Search by meaning</b><br>No invoice says "computer screens". These list a 24 inch monitor.</td>
<td width="50%" valign="top"><a href="docs/screens/cross-check.png"><img src="docs/screens/cross-check.png" alt="Cross-check"></a><br><b>Cross-check</b><br>A PDF with twelve invoices against the Excel register that should match it.</td>
</tr>
</table>

The [live demo](https://mdmusfiqurrahmanakib.github.io/crossfoot/demo.html) is a recording of these documents. Everything can be opened, searched and compared there, but uploading needs the real system.

## Start

You need [Docker](https://docs.docker.com/get-docker/) with Compose. Then:

```bash
git clone https://github.com/MdMusfiqurRahmanAkib/crossfoot.git
cd crossfoot
docker compose up --build
```

Open <http://localhost:8080> and drop the files from [`samples/`](samples/README.md) on the page. API documentation is at <http://localhost:8000/api/docs> when running without Docker, or through the web port at <http://localhost:8080/api/docs>.

It also runs on GitHub without installing anything: open the repository in a Codespace (**Code**, **Codespaces**), run `docker compose up --build` in the terminal there, and open port 8080.

Settings are optional. Copy `.env.example` to `.env` to change the number of workers, set an API key, or connect a language model.

<details>
<summary><b>Without Docker</b></summary>

Python 3.12 or newer, Node 22, and PostgreSQL 16 with the [pgvector](https://github.com/pgvector/pgvector#installation) extension. The easiest way to get the database alone is `docker compose up db`.

```bash
cd backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

cd ../frontend && npm ci && npm run build && cd ../backend

uvicorn crossfoot.api.app:app                  # first terminal, serves the web page too
python -m crossfoot.worker --processes 2       # second terminal
```

Open <http://localhost:8000>. The default database address is `postgresql://crossfoot:crossfoot@localhost:5432/crossfoot`, and `XF_DATABASE_URL` changes it.

</details>

## Try this

1. Upload everything in `samples/`, including `problem-files/`. The five broken files fail with five different explanations, the rest go through.
2. Open **Review**. One invoice has a wrong total, one is a duplicate, one has no number.
3. Open **Cross-check**. Put `march-invoices.pdf` on the left and `march-register.xlsx` on the right. Five differences were planted.
4. **Search** for "computer screens". No document contains that phrase.

## Results

Measured with the language model off, on documents that took no part in training. The eleven supplier invoices were looked at during development, the rest were not. The [evaluation report](docs/evaluation.md) has the method, every table, and what does not work well.

| Documents | Count | Fields right | Right when a value was given |
|---|---|---|---|
| Real receipts, shops never seen | 185 | 85.4% | 91.8% |
| Generated invoices, layouts never seen | 240 | 97.6% | 99.7% |
| The same kind, scanned and damaged | 120 | 96.5% | 99.2% |
| Real supplier invoices, four languages | 11 | 69.3% | 79.2% |
| Rows in spreadsheets | 7,007 | 100.0% | 100.0% |

On the real receipts the date was right on 96.8%, the supplier on 82.7% and the total on 76.6%. Every readable document was processed to the end, 20 of 20 damaged files ended with the right explanation, and the cross-check found all 59 planted differences. Scans take about 3 seconds a page on two cores.

![Outcome per field](docs/evaluation.png)

## How it works

![Architecture](docs/diagrams/architecture.svg)

Files are stored by the API and read by background workers, page by page. Every reader, whether for PDF, scan or spreadsheet, produces words with positions. From there a single extractor lists all printed candidates for each field, a small trained model ranks them, and rules check the outcome. Jobs, results and the search index live in one PostgreSQL database.

**Built with** Python and FastAPI, PostgreSQL with pgvector, React and TypeScript, PDFium, PP-OCR, and Docker Compose. The reasons, and what was turned down, are in [Decisions](docs/decisions.md).

| Document | About |
|---|---|
| [Architecture](docs/architecture.md) | parts, life of a document, extraction, checks, security, scaling |
| [Decisions](docs/decisions.md) | why not Redis, Tesseract, PyMuPDF, pandas, or a language model for everything |
| [Database](docs/database.md) | schema and the reasons behind it |
| [API](docs/api.md) | endpoints and examples |
| [Evaluation](docs/evaluation.md) | measured accuracy, speed, failures |
| [Models and prompt](docs/models.md) | what runs inside the product, and the prompt of the optional step |

## What it covers

| Task | Where | Notes |
|---|---|---|
| Read PDF, JPG, PNG, TIFF, XLSX, XLS, CSV | [`ingest/`](backend/crossfoot/ingest) | OCR for scans and photos, many pages, many sheets, damaged files explained |
| Extract the invoice fields and line items | [`extract/`](backend/crossfoot/extract) | structured JSON, each value with its source and a confidence |
| Validate | [`validate.py`](backend/crossfoot/validate.py) | missing fields, sums, duplicates, odd dates, review flags |
| Compare PDF with PDF and PDF with Excel | [`reconcile.py`](backend/crossfoot/reconcile.py) | row by row, with the difference stated |
| API and background processing | [`api/`](backend/crossfoot/api), [`worker.py`](backend/crossfoot/worker.py) | queue in PostgreSQL, retries, recovery after a crash |
| Database and search | [`migrations/`](backend/crossfoot/migrations), [`search.py`](backend/crossfoot/search.py) | filters, keywords and meaning in one query |
| Web interface | [`frontend/`](frontend/src) | upload, progress, review, search, cross-check |
| Tests and evaluation | [`tests/`](backend/tests), [`evaluation/`](backend/evaluation) | measured on real and generated documents |

## Tests

```bash
cd backend && pytest            # needs PostgreSQL with pgvector, see XF_TEST_DATABASE_URL in tests/conftest.py
cd frontend && npm test
```

207 backend tests cover file detection, PDF, OCR, spreadsheets, extraction, the language model step, validation, cross-checking, the queue and the API, including workers that die halfway. 19 frontend tests cover the review screen and the formatting. The last results are in [`docs/test-results.txt`](docs/test-results.txt).

<details>
<summary><b>Where things are</b></summary>

```
backend/crossfoot/
  ingest/       what is this file, PDF, images, OCR, sheets
  extract/      candidates, ranker, tables, splitting, language model
  validate.py   the checks
  reconcile.py  comparing two sets
  pipeline.py   the stages, worker.py runs them, queue.py hands them out
  api/          REST endpoints
backend/evaluation/   generated documents, training, measuring, report
frontend/src/         the web page
frontend/demo/        makes docs/demo.html from a running system
samples/              documents to try
```

</details>

## Known limits

- No user accounts. An API key protects the whole installation, and corrections are signed with whatever name was entered.
- Latin script only for labels. The OCR model reads more than the extractor understands.
- Supplier names that exist only as a logo are left blank.
- Line items on till receipts are often incomplete.
- The language model step is tested against a simulated server only. It has not been run against a live model.
