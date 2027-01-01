# Architecture

![Architecture](diagrams/architecture.svg)

There are four running parts: a web page, an API, a set of workers, and one PostgreSQL database. The API takes files in and answers questions. Workers do everything slow. They never talk to each other directly, only through rows in the database, so any number of workers can be started or killed at any moment.

## Life of a document

1. **Upload.** The API streams the file to disk while hashing it. In one transaction it inserts the document row and the first job, then answers with `202`. The same bytes uploaded twice are recognised by their hash and not processed again.
2. **Inspect.** A worker looks at the first bytes to decide what the file is. The extension is only used for CSV, which has no signature. Then it counts pages and cuts the document into ranges of 20 pages, one job per range.
3. **Read.** Each page becomes a list of words with boxes. Digital PDF pages take about 5 ms. Pages without usable text are rendered at 200 dpi and go through OCR. Every page is committed on its own.
4. **Extract.** When the last page is in, one job groups the pages into invoices, picks the fields, reads the line items and runs the checks.
5. **Index.** Passages and a one-sentence summary of each record are embedded for search.

The state of a document is always one of `queued`, `reading`, `extracting`, `indexing`, `done`, `partial` or `failed`, and the `events` table keeps what happened, how long it took and why it went wrong.

## Long files

A 1,000 page PDF is the case that shaped the design.

- **It is read in parallel.** Ranges of pages are independent jobs.
- **It does not block others.** The nth range of any file gets priority n, so the first range of a one page invoice goes ahead of range 2 of the big one.
- **It survives interruption.** A retried job skips the pages that are already stored.
- **One bad page costs one page.** An exception on a page marks that page as failed and the rest carry on. If a page kills the whole worker process, the lease on the job runs out, the range is split into single-page jobs, and after three attempts only the guilty page is given up. The document ends as `partial` and the failed pages can be read again on their own.
- **It is not one invoice.** Pages are grouped by invoice number, by printed page marks ("2 of 3") and by whether a total has already closed the previous invoice.

## From words to fields

![Extraction](diagrams/extraction.svg)

All readers produce the same thing, so there is a single extractor for PDFs, photos and form-like workbooks.

**Candidates.** Code lists every amount, date, identifier and name that is printed. Each candidate carries about 70 features: which known labels stand to its left and above it, where it sits on the page, whether it equals the sum of two other figures, and so on. Labels are kept in six languages.

**Ranker.** For every field a small gradient boosted model scores the candidates. Till receipts have models of their own for supplier, date and total. Subtotal, tax and total are chosen together, with a mild preference for a combination that adds up. The preference is small on purpose: an invoice with a wrong total must come out with its wrong total, or validation would have nothing to report.

**Confidence.** Raw scores are converted into a probability on documents the scoring model had not seen. Below 0.50 the field stays empty and the best candidate is kept as a suggestion. Between 0.50 and 0.80 the value is published and flagged.

**What cannot happen.** A value that is not on the page cannot come out of this, because the only possible outputs are candidates, and candidates are spans of the page. A test checks this on 60 generated invoices.

**Language model.** It is optional and is asked only when the built-in result is incomplete, uncertain or inconsistent. It must quote its source for each value. The quote has to exist in the document and the value has to be in the quote, otherwise the answer is discarded. When the two methods agree, confidence goes up. When they disagree, the record goes to a person with both readings. A value only the model found also goes to a person.

**Spreadsheets.** A sheet whose headings name an invoice number and a total is a register, and each row becomes a record. Anything else is laid out as a page and goes through the normal extractor, which handles workbooks used as invoice forms.

## Checks

| Rule | Severity | Fires when |
|---|---|---|
| missing_field | error, warning or info by field | a field the document type needs is not there |
| low_confidence, ambiguous_date | warning | the value was published below 0.80, or day and month could be swapped |
| total_mismatch | error | subtotal, tax and printed adjustments do not give the total |
| lines_mismatch | error, warning on receipts | the lines do not add up to the subtotal or total |
| line_arithmetic | warning | quantity times price is not the line amount |
| duplicate_invoice | error | same supplier and number already stored |
| possible_duplicate | warning | same supplier, date and total under another number |
| future_date, old_date | error, info | the date is ahead of today, or over ten years old |
| negative_amount, zero_total, tax_rate | warning | implausible figures |
| tax_inclusive | info | prices already contain the tax |

A supplier's list that mentions an invoice is not a duplicate of that invoice. Duplicates are looked for among invoices, and among the rows of one list, but not across the two.

## Cross-checking

Either side can be any mix of PDFs, scans and spreadsheets, because by then they are all records.

Records with the same normalised number are paired and compared field by field. A field that one side does not state is not a difference. What is left over goes through a second pass that looks at similar numbers (with look-alike characters such as O and 0 treated as equal), totals, dates and suppliers. Pairs found that way are reported as probable, never as matched.

## Security

- Files are judged by content. Limits exist for upload size, image pixels, unpacked workbook size and cell count.
- File names are reduced to their last part and never used as a path. Originals are stored by hash.
- Document text is treated as data. The model prompt says so, and the quote check means injected instructions cannot place a value that is not printed.
- The CSV export neutralises cells that start like a formula.
- All SQL uses parameters. Search snippets are rendered as text, not HTML.
- With `XF_API_KEY` set every request needs the key. There are no user accounts. Before this faces more than one team it needs real sign-in, roles, and TLS in front.

## Scaling

Add worker processes, then worker machines pointed at the same database and file share. OCR is by far the slowest step, and it scales with cores. The queue itself is a single indexed table. The next step, if it is ever needed, is object storage in place of the shared folder.
