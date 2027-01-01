# API

Interactive documentation is at `/api/docs` once the server runs. Errors always look like this:

```json
{"error": {"status": 409, "message": "This document is still being processed."}}
```

Headers: `X-Api-Key` when the server has a key, `X-Reviewer` with the name to sign corrections.

| Method and path | Purpose |
|---|---|
| `POST /api/documents` | Upload files (`files`, repeatable). Answers `202` with one result per file |
| `GET /api/documents` | List with progress. Filters: `status`, `batch`, `q` |
| `GET /api/documents/{id}` | Status, every page, processing history |
| `GET /api/documents/{id}/pages/{n}` | Text of a page, or its cells |
| `GET /api/documents/{id}/pages/{n}/image` | The page as a picture, straightened |
| `GET /api/documents/{id}/file` | The original |
| `POST /api/documents/{id}/reprocess` | `{"scope": "all"}` or `{"scope": "failed_pages"}`. Refuses to discard corrections unless `discard_corrections` is true |
| `DELETE /api/documents/{id}` | Remove a document and everything from it |
| `GET /api/records` | Extracted records. Filters: `q`, `status`, `kind`, `rule`, `currency`, `document`, `date_from`, `date_to`, `min_total`, `max_total` |
| `GET /api/records/{id}` | One record with evidence, lines, findings, edits |
| `PATCH /api/records/{id}` | Correct fields or lines. Needs the `version` that was read |
| `POST /api/records/{id}/approve` | Approve. Open errors must be acknowledged |
| `GET /api/records/export.csv` | Same filters, as CSV |
| `GET /api/search` | `q`, `mode` (`hybrid`, `keyword`, `semantic`), plus the record filters |
| `POST /api/reconciliations` | Compare two groups of documents |
| `GET /api/reconciliations/{id}` | Result, row by row |
| `GET /api/jobs` | Jobs by status, `dead` by default |
| `POST /api/jobs/{id}/retry` | Put a dead job back in the queue |
| `GET /api/stats`, `GET /api/health` | Counts, and a check for monitoring |

## A full round

```bash
# upload
curl -F "files=@samples/march-invoices.pdf" -F "files=@samples/march-register.xlsx" localhost:8080/api/documents

# progress
curl localhost:8080/api/documents/DOCUMENT_ID

# what needs a person
curl "localhost:8080/api/records?status=needs_review"

# correct a total
curl -X PATCH localhost:8080/api/records/RECORD_ID -H "Content-Type: application/json" -H "X-Reviewer: Nadia" \
  -d '{"version": 1, "fields": {"total": "11964.99"}, "note": "misprint, confirmed by supplier"}'

# PDF against Excel
curl -X POST localhost:8080/api/reconciliations -H "Content-Type: application/json" \
  -d '{"left_documents": ["PDF_ID"], "right_documents": ["XLSX_ID"]}'
```

## A record

Amounts are strings so that no client rounds them. Every field has its evidence. This one had its total corrected by a person; the example is shortened to two evidence entries and one line.

```json
{
  "id": "9e3f1028-f440-4439-abb7-a5d633febda4",
  "document_id": "3ce742a8-b4c6-4688-8868-36d396871a93",
  "filename": "granite-wrong-total.pdf",
  "position": 1,
  "kind": "invoice",
  "page_from": 1,
  "page_to": 1,
  "invoice_number": "2458218",
  "invoice_date": "2026-02-27",
  "supplier_name": "Granite Builders Group",
  "customer_name": "Monsoon Design LLC",
  "subtotal": "11395.23",
  "tax": "569.76",
  "total": "11964.99",
  "currency": "MYR",
  "status": "ready",
  "version": 2,
  "errors": 0,
  "warnings": 0,
  "top_issue": null,
  "evidence": {
    "invoice_number": {
      "confidence": 1.0,
      "raw": "2458218",
      "page": 1,
      "box": [151.0, 107.6, 182.5, 117.7],
      "cell": null,
      "source": "ranker",
      "note": null,
      "guess": null
    },
    "total": {
      "confidence": 1.0,
      "raw": "11,966.34",
      "page": 1,
      "box": [513.3, 322.5, 549.3, 332.7],
      "cell": null,
      "source": "person",
      "note": null,
      "guess": null
    }
  },
  "extras": {},
  "notes": [],
  "line_items": [
    {
      "position": 1,
      "description": "Annual backup licence, 10 seats",
      "quantity": "1.00",
      "unit_price": "1625.11",
      "amount": "1625.11",
      "page": 1,
      "box": [46.0, 224.6, 549.3, 234.7]
    }
  ],
  "issues": [],
  "corrections": [
    {
      "field": "total",
      "old_value": "11966.34",
      "new_value": "11964.99",
      "reviewer": "Akib",
      "note": null,
      "at": "2027-01-01T13:53:56.400838+06:00"
    }
  ],
  "approved_by": null,
  "approved_at": null
}
```
