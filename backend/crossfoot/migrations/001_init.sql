-- Crossfoot schema. Money is numeric, never float. Enumerations are CHECK constraints
-- because adding a value to one is an ordinary migration, and dropping one from an ENUM is not.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE documents (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id      uuid NOT NULL,                       -- files dropped together
    filename      text NOT NULL,
    sha256        char(64) NOT NULL UNIQUE,            -- same bytes are stored and read once
    size_bytes    bigint NOT NULL,
    storage_path  text NOT NULL,                       -- relative to XF_STORAGE_DIR
    media         text,                                -- pdf png jpeg tiff xlsx xls csv, from content
    status        text NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued','reading','extracting','indexing','done','partial','failed')),
    run           int  NOT NULL DEFAULT 1,             -- goes up on every reprocess, stale jobs compare it
    page_count    int,
    error_code    text,
    error_message text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    started_at    timestamptz,
    finished_at   timestamptz
);
CREATE INDEX documents_recent ON documents (created_at DESC);
CREATE INDEX documents_batch ON documents (batch_id);

CREATE TABLE pages (
    document_id   uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
    number        int  NOT NULL,
    status        text NOT NULL CHECK (status IN ('ok','failed')),
    source        text CHECK (source IN ('text','ocr','sheet')),
    label         text,                                -- sheet name
    width         real,
    height        real,
    angle         real NOT NULL DEFAULT 0,             -- turn applied before the boxes were stored
    confidence    real,
    text          text NOT NULL DEFAULT '',
    layout        jsonb,                               -- words with boxes, or the cell grid of a sheet
    notes         text[] NOT NULL DEFAULT '{}',
    error         text,
    read_ms       int,
    PRIMARY KEY (document_id, number)
);

CREATE TABLE records (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id    uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
    position       int  NOT NULL,
    kind           text NOT NULL CHECK (kind IN ('invoice','receipt','credit_note','register_row')),
    page_from      int  NOT NULL,
    page_to        int  NOT NULL,
    invoice_number text,
    invoice_date   date,
    supplier_name  text,
    customer_name  text,
    subtotal       numeric(18,4),
    tax            numeric(18,4),
    total          numeric(18,4),
    currency       char(3),
    number_key     text,                               -- normalised for matching
    supplier_key   text,
    evidence       jsonb NOT NULL DEFAULT '{}',        -- per field: confidence, raw text, page, box, source
    extras         jsonb NOT NULL DEFAULT '{}',        -- discount, shipping, rounding
    notes          text[] NOT NULL DEFAULT '{}',
    columns        text[],                             -- registers: which fields the list has
    status         text NOT NULL CHECK (status IN ('needs_review','ready','approved')),
    approved_by    text,
    approved_at    timestamptz,
    version        int  NOT NULL DEFAULT 1,            -- optimistic lock for the review screen
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, position)
);
CREATE INDEX records_number ON records (number_key);
CREATE INDEX records_supplier ON records (supplier_key, total, invoice_date);
CREATE INDEX records_date ON records (invoice_date);
CREATE INDEX records_total ON records (total);
CREATE INDEX records_status ON records (status, created_at DESC);
CREATE INDEX records_number_trgm ON records USING gin (invoice_number gin_trgm_ops);
CREATE INDEX records_supplier_trgm ON records USING gin (supplier_name gin_trgm_ops);
CREATE INDEX records_customer_trgm ON records USING gin (customer_name gin_trgm_ops);

CREATE TABLE line_items (
    record_id    uuid NOT NULL REFERENCES records ON DELETE CASCADE,
    position     int  NOT NULL,
    description  text NOT NULL DEFAULT '',
    quantity     numeric(18,4),
    unit_price   numeric(18,4),
    amount       numeric(18,4),
    page         int,
    box          real[],
    PRIMARY KEY (record_id, position)
);

CREATE TABLE issues (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id      uuid NOT NULL REFERENCES records ON DELETE CASCADE,
    rule           text NOT NULL,
    severity       text NOT NULL CHECK (severity IN ('error','warning','info')),
    field          text,
    message        text NOT NULL,
    expected       text,
    found          text,
    line           int,
    related_record uuid REFERENCES records ON DELETE SET NULL
);
CREATE INDEX issues_record ON issues (record_id);
CREATE INDEX issues_rule ON issues (rule);
CREATE INDEX issues_related ON issues (related_record) WHERE related_record IS NOT NULL;

CREATE TABLE corrections (                             -- append only
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id  uuid NOT NULL REFERENCES records ON DELETE CASCADE,
    field      text NOT NULL,
    old_value  text,
    new_value  text,
    reviewer   text NOT NULL,
    note       text,
    at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX corrections_record ON corrections (record_id, at);

CREATE TABLE events (                                  -- processing history, append only
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
    run         int  NOT NULL,
    stage       text NOT NULL,
    outcome     text NOT NULL CHECK (outcome IN ('ok','retry','failed')),
    detail      text,
    ms          int,
    at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX events_document ON events (document_id, id);

CREATE TABLE jobs (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind         text NOT NULL CHECK (kind IN ('inspect','read','extract','index','reconcile')),
    document_id  uuid REFERENCES documents ON DELETE CASCADE,
    payload      jsonb NOT NULL DEFAULT '{}',
    status       text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','dead')),
    priority     int  NOT NULL DEFAULT 0,              -- lower first
    attempts     int  NOT NULL DEFAULT 0,
    run_after    timestamptz NOT NULL DEFAULT now(),
    leased_until timestamptz,
    worker       text,
    last_error   text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz
);
CREATE INDEX jobs_ready ON jobs (priority, id) WHERE status = 'queued';
CREATE INDEX jobs_leased ON jobs (leased_until) WHERE status = 'running';
CREATE INDEX jobs_document ON jobs (document_id);
-- two readers can finish the last two batches at once, only one of them may start extraction
CREATE UNIQUE INDEX jobs_once ON jobs (document_id, kind)
    WHERE status IN ('queued','running') AND kind IN ('inspect','extract','index');

CREATE TABLE chunks (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
    record_id   uuid REFERENCES records ON DELETE CASCADE,
    page        int NOT NULL,
    text        text NOT NULL,
    tsv         tsvector GENERATED ALWAYS AS (to_tsvector('simple', text)) STORED,
    embedding   vector(384)
);
CREATE INDEX chunks_document ON chunks (document_id);
CREATE INDEX chunks_tsv ON chunks USING gin (tsv);
CREATE INDEX chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE reconciliations (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name           text NOT NULL,
    left_documents  uuid[] NOT NULL,
    right_documents uuid[] NOT NULL,
    tolerance      numeric(18,4) NOT NULL DEFAULT 0.02,
    status         text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','done','failed')),
    summary        jsonb,
    created_at     timestamptz NOT NULL DEFAULT now(),
    finished_at    timestamptz
);

CREATE TABLE reconciliation_rows (
    reconciliation_id uuid NOT NULL REFERENCES reconciliations ON DELETE CASCADE,
    position      int NOT NULL,
    status        text NOT NULL CHECK (status IN ('match','mismatch','possible','only_left','only_right','duplicate')),
    left_record   uuid REFERENCES records ON DELETE SET NULL,
    right_record  uuid REFERENCES records ON DELETE SET NULL,
    score         real,
    differences   jsonb NOT NULL DEFAULT '[]',
    note          text,
    PRIMARY KEY (reconciliation_id, position)
);
CREATE INDEX reconciliation_rows_status ON reconciliation_rows (reconciliation_id, status);
