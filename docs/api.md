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
  -d '{"version": 1, "fields": {"total": "4644.38"}, "note": "misprint, confirmed by supplier"}'

# PDF against Excel
curl -X POST localhost:8080/api/reconciliations -H "Content-Type: application/json" \
  -d '{"left_documents": ["PDF_ID"], "right_documents": ["XLSX_ID"]}'
```

## A record

Amounts are strings so that no client rounds them. Every field has its evidence.

```json
RECORD_EXAMPLE
```
