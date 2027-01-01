"""The processing stages. Each is one job, safe to run twice, and commits its own progress.

inspect  ->  read (one job per page range)  ->  extract  ->  index
"""

from __future__ import annotations

import logging
import time
from decimal import Decimal
from pathlib import Path

from psycopg.types.json import Jsonb

from . import queue, search, store
from .config import settings
from .db import connect
from .errors import DocumentError
from .extract.records import extract_pages, extract_sheet
from .ingest import images, pdf, sheets
from .ingest.sniff import KINDS, sniff
from .queue import Job
from .reconcile import reconcile, summarise

log = logging.getLogger(__name__)

FINISH = -1  # documents that only need their last steps go before unread ones, so results appear early


def run(job: Job) -> None:
    if job.kind == "reconcile":
        _reconcile(job.payload["id"])
        return
    with connect() as conn:
        doc = conn.execute("SELECT * FROM documents WHERE id = %s", (job.document_id,)).fetchone()
    if doc is None or doc["run"] != job.payload.get("run"):
        return  # deleted or superseded by a reprocess while this job waited
    {"inspect": _inspect, "read": _read, "extract": _extract, "index": _index}[job.kind](doc, job)


def path_of(doc: dict) -> Path:
    return settings().storage_dir / doc["storage_path"]


def start(conn, document_id, run: int) -> None:
    queue.enqueue(conn, "inspect", document_id, {"run": run})


# ------------------------------------------------------------------ stages


def _inspect(doc: dict, job: Job) -> None:
    t = time.perf_counter()
    path = path_of(doc)
    media = sniff(path, doc["filename"])
    kind = KINDS[media]
    if kind == "sheet":
        count = 1  # refined once the workbook has been opened
    elif kind == "pdf":
        count = pdf.count_pages(path)
    else:
        count = images.count_frames(path)

    with connect() as conn:
        conn.execute("UPDATE documents SET media = %s, page_count = %s WHERE id = %s", (media, count, doc["id"]))
        store.set_status(conn, doc["id"], "reading")
        step = settings().pages_per_job
        for k, first in enumerate(range(1, count + 1, step)):
            # the nth slice of a file has priority n, so a 1000 page upload cannot hold up
            # the single page invoices that arrive behind it
            queue.enqueue(conn, "read", doc["id"], {"run": doc["run"], "first": first, "last": min(first + step - 1, count)}, priority=k)
        detail = f"{media}, {count} page{'s' if count != 1 else ''}" if kind != "sheet" else media
        store.event(conn, doc["id"], doc["run"], "inspect", detail=detail, ms=_ms(t))


def _read(doc: dict, job: Job) -> None:
    t = time.perf_counter()
    first, last = job.payload["first"], job.payload["last"]
    if KINDS[doc["media"]] == "sheet":
        _read_sheet(doc, t)
        return

    with connect() as conn:
        done = {
            r["number"]
            for r in conn.execute("SELECT number FROM pages WHERE document_id = %s AND number BETWEEN %s AND %s", (doc["id"], first, last))
        }
    todo = [n for n in range(first, last + 1) if n not in done]  # a retried job keeps finished pages

    if job.lost and len(todo) > 1:
        # Whatever held this job died, most likely on one particular page. Give every page its own
        # job so the bad one can only take itself down.
        with connect() as conn:
            for n in todo:
                queue.enqueue(conn, "read", doc["id"], {"run": doc["run"], "first": n, "last": n}, priority=5)
            store.event(conn, doc["id"], doc["run"], "read", "retry", f"worker lost on pages {first} to {last}, retrying them one by one")
        return

    failed = 0
    for number, page, ms in _pages(doc, todo):
        with connect() as conn:
            if isinstance(page, Exception):
                failed += 1
                log.warning("document %s page %s failed: %r", doc["id"], number, page)
                store.save_failed_page(
                    conn, doc["id"], number, page.message if isinstance(page, DocumentError) else f"{type(page).__name__}: {page}"
                )
            else:
                store.save_page(conn, doc["id"], page, {"words": page.dump()}, ms)
    with connect() as conn:
        detail = f"pages {first} to {last}" if last > first else f"page {first}"
        store.event(
            conn, doc["id"], doc["run"], "read", "failed" if failed else "ok", detail + (f", {failed} unreadable" if failed else ""), _ms(t)
        )
    _extract_if_complete(doc)


def _pages(doc: dict, numbers: list[int]):
    if not numbers:
        return
    path = path_of(doc)
    clock = time.perf_counter()
    if KINDS[doc["media"]] == "pdf":
        wanted = set(numbers)
        for number, page in pdf.read_pages(path, min(numbers), max(numbers)):
            if number in wanted:
                yield number, page, _ms(clock)
            clock = time.perf_counter()
        return
    for n in numbers:
        clock = time.perf_counter()
        try:
            page = images.read_frame(path, n - 1)
        except Exception as e:
            page = e
        yield n, page, _ms(clock)


def _read_sheet(doc: dict, t: float) -> None:
    pages = sheets.to_pages(sheets.read_workbook(path_of(doc), doc["media"]))
    with connect() as conn:
        for p in pages:
            # the grid is what people want to see; words are only needed for form-like sheets
            words = p.page.dump() if len(pages) <= 10 else []
            store.save_page(conn, doc["id"], p.page, {"rows": p.grid, "first_row": p.first_row, "words": words}, _ms(t))
        conn.execute("UPDATE documents SET page_count = %s WHERE id = %s", (len(pages), doc["id"]))
        names = list(dict.fromkeys((p.page.label or "").split(", rows")[0] for p in pages))
        store.event(
            conn,
            doc["id"],
            doc["run"],
            "read",
            detail=f"{len(names)} sheet{'s' if len(names) != 1 else ''}: {', '.join(names)[:200]}",
            ms=_ms(t),
        )
        queue.enqueue(conn, "extract", doc["id"], {"run": doc["run"]}, priority=FINISH)


def _extract_if_complete(doc: dict) -> None:
    with connect() as conn:
        n = conn.execute("SELECT count(*) AS n FROM pages WHERE document_id = %s", (doc["id"],)).fetchone()["n"]
        if n >= doc["page_count"]:
            queue.enqueue(conn, "extract", doc["id"], {"run": doc["run"]}, priority=FINISH)


def _extract(doc: dict, job: Job) -> None:
    t = time.perf_counter()
    with connect() as conn:
        store.set_status(conn, doc["id"], "extracting")
        pages = store.load_pages(conn, doc["id"])
    if not pages:
        with connect() as conn:
            why = conn.execute("SELECT error FROM pages WHERE document_id = %s ORDER BY number LIMIT 1", (doc["id"],)).fetchone()
        raise DocumentError("unreadable", (why and why["error"]) or "None of the pages could be read.")

    if KINDS[doc["media"]] == "sheet":
        records = _sheet_records(doc)
    else:
        records = extract_pages(pages)
    ms = _ms(t)

    with connect() as conn:
        # a second worker must not interleave its own delete and insert
        conn.execute("SELECT 1 FROM documents WHERE id = %s FOR UPDATE", (doc["id"],))
        store.replace_records(conn, doc["id"], records)
        store.set_status(conn, doc["id"], "indexing")
        store.event(conn, doc["id"], doc["run"], "extract", detail=f"{len(records)} record{'s' if len(records) != 1 else ''}", ms=ms)
        queue.enqueue(conn, "index", doc["id"], {"run": doc["run"]}, priority=FINISH)


def _sheet_records(doc: dict):
    records = []
    book = sheets.read_workbook(path_of(doc), doc["media"])
    number = 0
    for s in book:
        laid_out = sheets.to_pages([s])
        for p in laid_out:
            number += 1
            p.page.number = number
        first = number - len(laid_out) + 1

        def page_of(row: int, first=first):
            return first + row // sheets.ROWS_PER_PAGE, row % sheets.ROWS_PER_PAGE

        listed = extract_sheet(s.rows, page_of)
        if listed is None:
            listed = extract_pages([p.page for p in laid_out])
            by_number = {p.page.number: p for p in laid_out}
            for rec in listed:
                for f in rec.fields.values():
                    if f.box and f.page in by_number:
                        f.cell, f.box = by_number[f.page].cell_at(f.box), None
        records += listed
    return records


def _index(doc: dict, job: Job) -> None:
    t = time.perf_counter()
    n = search.index_document(doc["id"])
    with connect() as conn:
        bad = conn.execute("SELECT count(*) AS n FROM pages WHERE document_id = %s AND status = 'failed'", (doc["id"],)).fetchone()["n"]
        if bad:
            store.set_status(conn, doc["id"], "partial", ("pages_failed", f"{bad} of {doc['page_count']} pages could not be read."))
        else:
            store.set_status(conn, doc["id"], "done")
        store.event(conn, doc["id"], doc["run"], "index", detail=f"{n} passages", ms=_ms(t))


# ------------------------------------------------------------------ cross-check


def _reconcile(rid: str) -> None:
    cols = "id, invoice_number, invoice_date, supplier_name, customer_name, subtotal, tax, total, trim(currency) AS currency, evidence->'invoice_date'->>'guess' AS other_date"
    with connect() as conn:
        job = conn.execute("SELECT * FROM reconciliations WHERE id = %s", (rid,)).fetchone()
        if job is None:
            return
        left, right = (
            conn.execute(f"SELECT {cols} FROM records WHERE document_id = ANY(%s) ORDER BY document_id, position", (job[k],)).fetchall()
            for k in ("left_documents", "right_documents")
        )
        rows = reconcile(left, right, Decimal(job["tolerance"]))
        conn.execute("DELETE FROM reconciliation_rows WHERE reconciliation_id = %s", (rid,))
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO reconciliation_rows VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (rid, n, r.status, r.left and r.left["id"], r.right and r.right["id"], r.score, Jsonb(r.differences), r.note)
                    for n, r in enumerate(rows, 1)
                ],
            )
        conn.execute(
            "UPDATE reconciliations SET status = 'done', summary = %s, finished_at = now() WHERE id = %s", (Jsonb(summarise(rows)), rid)
        )


def _ms(t: float) -> int:
    return round((time.perf_counter() - t) * 1000)
