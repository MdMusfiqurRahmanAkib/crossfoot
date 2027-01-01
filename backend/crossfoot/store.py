"""SQL for documents, pages, records and their history."""

from __future__ import annotations

import csv
import io
import json
from datetime import date
from decimal import Decimal

from psycopg.types.json import Jsonb

from . import validate as rules
from .extract.records import FIELDS, Field, LineItem, Record
from .keys import number_key, supplier_key
from .layout import Page

# ------------------------------------------------------------------ documents and pages


def event(conn, document_id, run: int, stage: str, outcome: str = "ok", detail: str | None = None, ms: int | None = None):
    conn.execute(
        "INSERT INTO events (document_id, run, stage, outcome, detail, ms) VALUES (%s, %s, %s, %s, %s, %s)",
        (document_id, run, stage, outcome, detail, ms),
    )


def set_status(conn, document_id, status: str, error: tuple[str, str] | None = None) -> None:
    code, message = error or (None, None)
    conn.execute(
        """UPDATE documents SET status = %(s)s::text, error_code = %(c)s, error_message = %(m)s,
             started_at = CASE WHEN %(s)s = 'reading' THEN now() ELSE started_at END,
             finished_at = CASE WHEN %(s)s IN ('done','partial','failed') THEN now() END
           WHERE id = %(id)s""",
        {"s": status, "c": code, "m": message, "id": document_id},
    )


def save_page(conn, document_id, page: Page, layout: dict, ms: int) -> None:
    conn.execute(
        """INSERT INTO pages (document_id, number, status, source, label, width, height, angle, confidence, text, layout, notes, read_ms)
           VALUES (%s, %s, 'ok', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (document_id, number) DO UPDATE SET status = 'ok', error = NULL, source = EXCLUDED.source,
             label = EXCLUDED.label, width = EXCLUDED.width, height = EXCLUDED.height, angle = EXCLUDED.angle,
             confidence = EXCLUDED.confidence, text = EXCLUDED.text, layout = EXCLUDED.layout, notes = EXCLUDED.notes,
             read_ms = EXCLUDED.read_ms""",
        (document_id, page.number, page.source, page.label, page.width, page.height, page.angle, page.confidence,
         page.text.replace("\x00", ""), Jsonb(_no_nul(layout)), page.notes, ms),
    )  # fmt: skip


def save_failed_page(conn, document_id, number: int, error: str) -> None:
    conn.execute(
        """INSERT INTO pages (document_id, number, status, error) VALUES (%s, %s, 'failed', %s)
           ON CONFLICT (document_id, number) DO UPDATE SET status = 'failed', error = EXCLUDED.error""",
        (document_id, number, error[:500]),
    )


def _no_nul(layout: dict) -> dict:
    """Postgres refuses U+0000 in jsonb, and broken PDF fonts do produce it."""
    s = json.dumps(layout)
    return json.loads(s.replace("\\u0000", "")) if "\\u0000" in s else layout


def load_pages(conn, document_id) -> list[Page]:
    rows = conn.execute(
        "SELECT number, width, height, layout, source, confidence, angle, label, notes FROM pages "
        "WHERE document_id = %s AND status = 'ok' ORDER BY number",
        (document_id,),
    )
    out = []
    for r in rows:
        p = Page.load(
            r["number"], r["width"], r["height"], r["layout"].get("words", []), r["source"], r["confidence"], r["angle"], r["label"]
        )
        p.notes = list(r["notes"])
        out.append(p)
    return out


# ------------------------------------------------------------------ records


def replace_records(conn, document_id, records: list[Record], today: date | None = None) -> list[str]:
    """Write all records of a document, validate them and look for duplicates."""
    conn.execute("DELETE FROM records WHERE document_id = %s", (document_id,))
    ids, items, issues = [], [], []
    for n, rec in enumerate(records, 1):
        found = rules.validate(rec, today)
        v = {f: rec.value(f) for f in FIELDS}
        row = conn.execute(
            """INSERT INTO records (document_id, position, kind, page_from, page_to, invoice_number, invoice_date, supplier_name,
                 customer_name, subtotal, tax, total, currency, number_key, supplier_key, evidence, extras, notes, columns, status)
               VALUES (%(doc)s, %(n)s, %(kind)s, %(a)s, %(b)s, %(invoice_number)s, %(invoice_date)s, %(supplier_name)s,
                 %(customer_name)s, %(subtotal)s, %(tax)s, %(total)s, %(currency)s, %(nk)s, %(sk)s, %(ev)s, %(ex)s, %(notes)s, %(cols)s, %(st)s)
               RETURNING id""",
            {**v, "doc": document_id, "n": n, "kind": rec.kind, "a": rec.page_from, "b": rec.page_to,
             "nk": number_key(v["invoice_number"]), "sk": supplier_key(v["supplier_name"]),
             "ev": Jsonb({f: rec.fields[f].dump() for f in FIELDS}), "ex": Jsonb({k: str(x) for k, x in rec.extras.items()}),
             "notes": rec.notes, "cols": sorted(rec.columns) if rec.columns is not None else None,
             "st": "needs_review" if rules.needs_review(found) else "ready"},
        ).fetchone()  # fmt: skip
        rid = row["id"]
        ids.append(rid)
        items += [(rid, k, i.description, i.quantity, i.unit_price, i.amount, i.page, [float(v) for v in i.box] if i.box else None)
                  for k, i in enumerate(rec.items, 1)]  # fmt: skip
        issues += [_issue_row(rid, i) for i in found]
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO line_items VALUES (%s, %s, %s, %s, %s, %s, %s, %s)", items)
        cur.executemany(_INSERT_ISSUE, issues)
    find_duplicates(conn, ids)
    return ids


_INSERT_ISSUE = "INSERT INTO issues (record_id, rule, severity, field, message, expected, found, line, related_record) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"


def _issue_row(rid, i: rules.Issue):
    return (rid, i.rule, i.severity, i.field, i.message, i.expected, i.found, i.line, i.related_record)


def find_duplicates(conn, ids: list) -> None:
    """Flag records that repeat an earlier one.

    A register row is compared with rows of the same file only. A supplier's list naming an
    invoice we also hold as a PDF is not a duplicate, it is the other half of a cross-check.
    """
    conn.execute("DELETE FROM issues WHERE record_id = ANY(%s) AND rule IN ('duplicate_invoice', 'possible_duplicate')", (ids,))
    conn.execute(
        """
        INSERT INTO issues (record_id, rule, severity, field, message, found, related_record)
        SELECT r.id,
               CASE WHEN hit.same_number THEN 'duplicate_invoice' ELSE 'possible_duplicate' END,
               CASE WHEN hit.same_number THEN 'error' ELSE 'warning' END,
               'invoice_number',
               CASE WHEN hit.same_number AND hit.total IS NOT DISTINCT FROM r.total
                      THEN format('Invoice %%s from this supplier is already in %%s.', r.invoice_number, hit.filename)
                    WHEN hit.same_number
                      THEN format('Invoice %%s is already in %%s with a different total (%%s).', r.invoice_number, hit.filename, to_char(hit.total, 'FM999,999,999,990.00'))
                    ELSE format('Same supplier, date and total as invoice %%s in %%s.', coalesce(hit.invoice_number, 'without a number'), hit.filename)
               END,
               r.invoice_number, hit.id
          FROM records r
          CROSS JOIN LATERAL (
            SELECT o.id, o.invoice_number, o.total, d.filename, o.number_key IS NOT DISTINCT FROM r.number_key AND r.number_key IS NOT NULL AS same_number
              FROM records o JOIN documents d ON d.id = o.document_id
             WHERE o.id <> r.id
               AND (o.created_at, o.document_id, o.position) < (r.created_at, r.document_id, r.position)
               AND ((r.kind = 'register_row' AND o.document_id = r.document_id) OR (r.kind <> 'register_row' AND o.kind <> 'register_row'))
               AND (
                 (o.number_key = r.number_key
                   AND (o.supplier_key = r.supplier_key OR similarity(o.supplier_key, r.supplier_key) > 0.6
                        OR ((o.supplier_key IS NULL OR r.supplier_key IS NULL) AND o.total = r.total)))
                 OR (o.supplier_key = r.supplier_key AND o.total = r.total AND o.total <> 0 AND o.invoice_date = r.invoice_date
                     AND r.kind <> 'register_row')
               )
             ORDER BY same_number DESC, o.created_at
             LIMIT 1
          ) hit
         WHERE r.id = ANY(%s)
        """,
        (ids,),
    )
    conn.execute(
        """UPDATE records r SET status = 'needs_review' WHERE r.id = ANY(%s) AND r.status = 'ready'
             AND EXISTS (SELECT 1 FROM issues i WHERE i.record_id = r.id AND i.severity <> 'info')""",
        (ids,),
    )


def to_record(conn, row: dict) -> Record:
    """Rebuild the extraction object from the database so the same rules run after a correction."""
    ev = row["evidence"]
    fields = {}
    for f in FIELDS:
        e = ev.get(f, {})
        value = row[f].strip() if f == "currency" and row[f] else row[f]
        fields[f] = Field(value, e.get("confidence", 0), e.get("raw"), e.get("page"), e.get("box"), e.get("cell"),
                          e.get("source", "none"), e.get("note"), e.get("guess"))  # fmt: skip
    items = [
        LineItem(i["description"], i["quantity"], i["unit_price"], i["amount"], i["page"], i["box"])
        for i in conn.execute("SELECT * FROM line_items WHERE record_id = %s ORDER BY position", (row["id"],))
    ]
    extras = {k: Decimal(v) for k, v in row["extras"].items()}
    return Record(row["kind"], row["page_from"], row["page_to"], fields, items, extras, row["notes"],
                  set(row["columns"]) if row["columns"] is not None else None)  # fmt: skip


class Conflict(Exception):
    """Someone else saved this record first."""


def correct_record(conn, record_id, version: int, changes: dict, items: list[dict] | None, reviewer: str, note: str | None) -> None:
    row = conn.execute("SELECT * FROM records WHERE id = %s FOR UPDATE", (record_id,)).fetchone()
    if row is None:
        raise LookupError(record_id)
    if row["version"] != version:
        raise Conflict
    log = []
    for f, new in changes.items():
        old = row[f].strip() if f == "currency" and row[f] else row[f]
        # confirming a flagged value without changing it is a decision too, and is recorded as one
        if old == new and row["evidence"].get(f, {}).get("source") == "person":
            continue
        log.append((record_id, f, _text(old), _text(new), reviewer, note))
        row[f] = new
        before = row["evidence"].get(f, {})
        row["evidence"][f] = {**before, "confidence": 1.0, "source": "person", "note": None, "guess": None}
    if items is not None:
        old_items = conn.execute(
            "SELECT description, quantity, unit_price, amount, page, box FROM line_items WHERE record_id = %s ORDER BY position",
            (record_id,),
        ).fetchall()
        conn.execute("DELETE FROM line_items WHERE record_id = %s", (record_id,))
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO line_items VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (record_id, k, i.get("description") or "", i.get("quantity"), i.get("unit_price"), i.get("amount"),
                     old_items[k - 1]["page"] if k <= len(old_items) else None, old_items[k - 1]["box"] if k <= len(old_items) else None)
                    for k, i in enumerate(items, 1)
                ],
            )  # fmt: skip
        keep = ("description", "quantity", "unit_price", "amount")
        log.append((record_id, "items", json.dumps([{k: _text(i[k]) for k in keep} for i in old_items]),
                    json.dumps([{k: _text(i.get(k)) for k in keep} for i in items]), reviewer, note))  # fmt: skip
    if log:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO corrections (record_id, field, old_value, new_value, reviewer, note) VALUES (%s, %s, %s, %s, %s, %s)", log
            )
    conn.execute(
        """UPDATE records SET invoice_number = %(invoice_number)s, invoice_date = %(invoice_date)s, supplier_name = %(supplier_name)s,
             customer_name = %(customer_name)s, subtotal = %(subtotal)s, tax = %(tax)s, total = %(total)s, currency = %(currency)s,
             number_key = %(nk)s, supplier_key = %(sk)s, evidence = %(ev)s, version = version + 1, updated_at = now(),
             approved_by = NULL, approved_at = NULL
           WHERE id = %(id)s""",
        {**{f: row[f] for f in FIELDS}, "nk": number_key(row["invoice_number"]), "sk": supplier_key(row["supplier_name"]),
         "ev": Jsonb(row["evidence"]), "id": record_id},
    )  # fmt: skip
    revalidate(conn, record_id)
    # records that were flagged as copies of this one may no longer be
    others = [r["record_id"] for r in conn.execute("SELECT DISTINCT record_id FROM issues WHERE related_record = %s", (record_id,))]
    for other in others:
        revalidate(conn, other)


def revalidate(conn, record_id) -> None:
    row = conn.execute("SELECT * FROM records WHERE id = %s", (record_id,)).fetchone()
    found = rules.validate(to_record(conn, row))
    conn.execute("DELETE FROM issues WHERE record_id = %s", (record_id,))
    with conn.cursor() as cur:
        cur.executemany(_INSERT_ISSUE, [_issue_row(record_id, i) for i in found])
    if row["status"] != "approved" or row["approved_by"] is None:
        conn.execute("UPDATE records SET status = %s WHERE id = %s", ("needs_review" if rules.needs_review(found) else "ready", record_id))
    find_duplicates(conn, [record_id])


def _text(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, Decimal):
        return format(v.normalize(), "f")
    return v.isoformat() if isinstance(v, date) else str(v)


# ------------------------------------------------------------------ export


def export_csv(rows) -> str:
    """Spreadsheet export. Text that starts like a formula is quoted, because these strings come
    from strangers' documents and end up in someone's Excel."""
    cols = [
        "invoice_number",
        "invoice_date",
        "supplier_name",
        "customer_name",
        "subtotal",
        "tax",
        "total",
        "currency",
        "status",
        "filename",
        "page_from",
    ]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for r in rows:
        out = []
        for c in cols:
            t = _text(r[c]) or ""
            out.append("'" + t if isinstance(r[c], str) and t[:1] in ("=", "+", "-", "@", "\t", "\r") else t)
        w.writerow(out)
    return buf.getvalue()
