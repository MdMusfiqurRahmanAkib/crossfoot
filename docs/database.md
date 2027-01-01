# Database

![Schema](diagrams/schema.svg)

The full definition is in [`001_init.sql`](../backend/crossfoot/migrations/001_init.sql). Migrations are numbered SQL files, applied at start-up under an advisory lock so several processes can start together.

| Table | Holds | Worth knowing |
|---|---|---|
| documents | one row per uploaded file | `sha256` is unique. `run` goes up on each reprocess, and jobs from an older run are ignored |
| pages | text and layout of every page | words with boxes, or the cell grid of a sheet. `angle` is the turn needed to make the picture fit the boxes |
| records | one invoice, receipt, credit note or register row | `evidence` stores confidence, printed text, page and box for every field. `number_key` and `supplier_key` are normalised for matching |
| line_items | lines of a record | |
| issues | open findings | rewritten whenever a record changes. `related_record` points at the other half of a duplicate |
| corrections | what people changed | append only: old value, new value, who, when, why |
| events | processing history of a document | append only |
| jobs | the queue | a partial unique index allows one open `extract` per document, whichever reader finishes last |
| chunks | passages for search | full text and vector index on the same rows |
| reconciliations, reconciliation_rows | cross-checks and their result | |

**Evidence is JSON, values are columns.** Values are filtered, sorted and compared, so they are typed columns with indexes. Evidence is only ever shown next to its value, and its shape changes with the extractor.

**Deleting a document** removes everything that came from it through foreign keys, and the stored file with it.

**Concurrent edits** are caught with `version`. Saving a record that someone else changed in the meantime gives `409` and changes nothing.
