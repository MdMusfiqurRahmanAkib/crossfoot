from __future__ import annotations

import hashlib
import hmac
import logging
import os
import tempfile
import uuid
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

import cv2
from fastapi import APIRouter, Depends, FastAPI, File, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg import sql

from .. import __version__, pipeline, queue, search, store
from ..config import settings
from ..db import connect, migrate, pool
from ..errors import DocumentError
from ..ingest import images, pdf
from ..ingest.ocr import straighten
from ..ingest.sniff import ALLOWED_EXTENSIONS, KINDS
from . import schemas as s

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    migrate()
    settings().storage_dir.mkdir(parents=True, exist_ok=True)
    yield
    pool().close()
    pool.cache_clear()


def require_key(x_api_key: Annotated[str, Header()] = "") -> None:
    expected = settings().api_key
    if expected and not hmac.compare_digest(x_api_key.encode(), expected.encode()):
        raise HTTPException(401, "Missing or wrong API key.")


def reviewer(x_reviewer: Annotated[str, Header()] = "") -> str:
    return x_reviewer.strip()[:100] or "unnamed reviewer"


app = FastAPI(title="Crossfoot", version=__version__, lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
app.add_middleware(CORSMiddleware, allow_origins=settings().cors_origins.split(","), allow_methods=["*"], allow_headers=["*"])
api = APIRouter(prefix="/api", dependencies=[Depends(require_key)])


@app.exception_handler(HTTPException)
async def _http_error(_: Request, e: HTTPException):
    return JSONResponse({"error": {"status": e.status_code, "message": e.detail}}, e.status_code, headers=e.headers)


@app.exception_handler(RequestValidationError)
async def _bad_request(_: Request, e: RequestValidationError):
    parts = [f"{'.'.join(str(p) for p in err['loc'][1:])}: {err['msg']}" for err in e.errors()]
    return JSONResponse({"error": {"status": 422, "message": "; ".join(parts)}}, 422)


# ------------------------------------------------------------------ documents

_DOC = """
SELECT d.*, extract(epoch FROM d.finished_at - d.started_at) AS seconds,
       (SELECT count(*) FROM pages p WHERE p.document_id = d.id) AS pages_read,
       (SELECT count(*) FROM records r WHERE r.document_id = d.id) AS records,
       (SELECT count(*) FROM records r WHERE r.document_id = d.id AND r.status = 'needs_review') AS to_review
  FROM documents d
"""


@api.post("/documents", status_code=202, response_model=s.UploadResult, tags=["documents"])
def upload(files: Annotated[list[UploadFile], File()]):
    """Accept any number of files. Each is judged on its own: one bad file does not reject the batch."""
    batch = uuid.uuid4()
    return s.UploadResult(batch_id=batch, files=[_accept(f, batch) for f in files])


def _accept(f: UploadFile, batch: uuid.UUID) -> s.Uploaded:
    name = Path((f.filename or "unnamed").replace("\\", "/")).name[:255]
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return s.Uploaded(filename=name, accepted=False, error=f"{ext or 'Files without an extension'} cannot be processed.")

    limit = settings().max_upload_mb * 1_048_576
    digest, size = hashlib.sha256(), 0
    root = settings().storage_dir
    fd, tmp = tempfile.mkstemp(dir=root, suffix=".part")
    try:
        with os.fdopen(fd, "wb") as out:
            while block := f.file.read(1 << 20):
                size += len(block)
                if size > limit:
                    return s.Uploaded(filename=name, accepted=False, error=f"Larger than the {settings().max_upload_mb} MB limit.")
                digest.update(block)
                out.write(block)
        sha = digest.hexdigest()
        rel = Path(sha[:2]) / f"{sha}{ext}"
        (root / rel).parent.mkdir(exist_ok=True)
        with connect() as conn:
            row = conn.execute(
                """INSERT INTO documents (batch_id, filename, sha256, size_bytes, storage_path) VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (sha256) DO NOTHING RETURNING id, run""",
                (batch, name, sha, size, rel.as_posix()),
            ).fetchone()
            if row is None:
                known = conn.execute("SELECT id FROM documents WHERE sha256 = %s", (sha,)).fetchone()
                return s.Uploaded(filename=name, document_id=known["id"], accepted=True, already_uploaded=True)
            os.replace(tmp, root / rel)
            pipeline.start(conn, row["id"], row["run"])
        return s.Uploaded(filename=name, document_id=row["id"], accepted=True)
    finally:
        Path(tmp).unlink(missing_ok=True)


@api.get("/documents", response_model=s.DocumentList, tags=["documents"])
def list_documents(
    status: Literal["active", "done", "partial", "failed"] | None = None,
    batch: uuid.UUID | None = None,
    q: str = "",
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    where, args = ["true"], {"limit": limit, "offset": offset}
    if status == "active":
        where.append("status IN ('queued','reading','extracting','indexing')")
    elif status:
        where.append("status = %(status)s")
        args["status"] = status
    if batch:
        where.append("batch_id = %(batch)s")
        args["batch"] = batch
    if q:
        where.append("filename ILIKE %(q)s")
        args["q"] = f"%{_like(q)}%"
    cond = " AND ".join(where)
    with connect() as conn:
        total = conn.execute(f"SELECT count(*) AS n FROM documents WHERE {cond}", args).fetchone()["n"]
        rows = conn.execute(f"{_DOC} WHERE {cond} ORDER BY created_at DESC, id LIMIT %(limit)s OFFSET %(offset)s", args).fetchall()
    return {"total": total, "items": rows}


def _document(conn, document_id) -> dict:
    row = conn.execute(f"{_DOC} WHERE d.id = %s", (document_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "No such document.")
    return row


@api.get("/documents/{document_id}", response_model=s.DocumentDetail, tags=["documents"])
def get_document(document_id: uuid.UUID):
    """Status, per page results and the processing history of one file."""
    with connect() as conn:
        doc = _document(conn, document_id)
        doc["pages"] = conn.execute(
            "SELECT number, status, source, label, confidence, notes, error, read_ms FROM pages WHERE document_id = %s ORDER BY number",
            (document_id,),
        ).fetchall()
        doc["history"] = conn.execute(
            "SELECT run, stage, outcome, detail, ms, at FROM events WHERE document_id = %s ORDER BY id", (document_id,)
        ).fetchall()
    return doc


@api.get("/documents/{document_id}/pages/{number}", response_model=s.PageOut, tags=["documents"])
def get_page(document_id: uuid.UUID, number: int):
    with connect() as conn:
        row = conn.execute("SELECT * FROM pages WHERE document_id = %s AND number = %s", (document_id, number)).fetchone()
    if row is None:
        raise HTTPException(404, "No such page.")
    layout = row.pop("layout") or {}
    return {**row, "rows": layout.get("rows"), "first_row": layout.get("first_row")}


@api.get("/documents/{document_id}/pages/{number}/image", tags=["documents"])
def get_page_image(document_id: uuid.UUID, number: int):
    """The page as the extractor saw it, straightened, so stored boxes line up with the picture."""
    with connect() as conn:
        doc = _document(conn, document_id)
        page = conn.execute("SELECT angle FROM pages WHERE document_id = %s AND number = %s", (document_id, number)).fetchone()
    kind = KINDS.get(doc["media"] or "")
    if kind not in ("pdf", "image") or not 1 <= number <= (doc["page_count"] or 0):
        raise HTTPException(404, "This page has no picture.")
    try:
        path = pipeline.path_of(doc)
        img = pdf.render_page(path, number) if kind == "pdf" else images.load_frame(path, number - 1)[0]
    except DocumentError as e:
        raise HTTPException(422, e.message) from e
    if page and page["angle"]:
        img = straighten(img, page["angle"])
    if img.shape[1] > 1400:
        img = cv2.resize(img, None, fx=1400 / img.shape[1], fy=1400 / img.shape[1], interpolation=cv2.INTER_AREA)
    data = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@api.get("/documents/{document_id}/file", tags=["documents"])
def get_file(document_id: uuid.UUID):
    with connect() as conn:
        doc = _document(conn, document_id)
    return FileResponse(pipeline.path_of(doc), filename=doc["filename"], media_type="application/octet-stream")


@api.post("/documents/{document_id}/reprocess", status_code=202, response_model=s.DocumentOut, tags=["documents"])
def reprocess(document_id: uuid.UUID, body: s.ReprocessIn | None = None):
    """Run a file again from scratch, or only the pages that failed.

    Extraction rewrites the records, so this refuses to throw away human corrections unless asked to.
    """
    body = body or s.ReprocessIn()
    with connect() as conn:
        doc = conn.execute("SELECT * FROM documents WHERE id = %s FOR UPDATE", (document_id,)).fetchone()
        if doc is None:
            raise HTTPException(404, "No such document.")
        if doc["status"] in ("queued", "reading", "extracting", "indexing"):
            raise HTTPException(409, "This document is still being processed.")
        touched = conn.execute(
            """SELECT count(*) AS n FROM records r WHERE document_id = %s
                 AND (status = 'approved' OR EXISTS (SELECT 1 FROM corrections c WHERE c.record_id = r.id))""",
            (document_id,),
        ).fetchone()["n"]
        if touched and not body.discard_corrections:
            raise HTTPException(
                409, f"{touched} record(s) were corrected or approved by a person. Set discard_corrections to replace them."
            )
        conn.execute("UPDATE documents SET run = run + 1, finished_at = NULL WHERE id = %s", (document_id,))
        run = doc["run"] + 1
        if body.scope == "failed_pages":
            bad = [
                r["number"] for r in conn.execute("SELECT number FROM pages WHERE document_id = %s AND status = 'failed'", (document_id,))
            ]
            if not bad:
                raise HTTPException(409, "No page of this document failed.")
            conn.execute("DELETE FROM pages WHERE document_id = %s AND status = 'failed'", (document_id,))
            store.set_status(conn, document_id, "reading")
            for n in bad:
                queue.enqueue(conn, "read", document_id, {"run": run, "first": n, "last": n})
            store.event(conn, document_id, run, "reprocess", detail=f"{len(bad)} failed pages")
        else:
            conn.execute("DELETE FROM pages WHERE document_id = %s", (document_id,))
            conn.execute("DELETE FROM chunks WHERE document_id = %s", (document_id,))
            conn.execute("DELETE FROM records WHERE document_id = %s", (document_id,))
            store.set_status(conn, document_id, "queued")
            store.event(conn, document_id, run, "reprocess", detail="whole document")
            pipeline.start(conn, document_id, run)
        return _document(conn, document_id)


@api.delete("/documents/{document_id}", status_code=204, tags=["documents"])
def delete_document(document_id: uuid.UUID):
    with connect() as conn:
        row = conn.execute("DELETE FROM documents WHERE id = %s RETURNING storage_path", (document_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "No such document.")
    (settings().storage_dir / row["storage_path"]).unlink(missing_ok=True)


# ------------------------------------------------------------------ records

_RECORD = """
SELECT r.*, trim(r.currency) AS currency, d.filename,
       (SELECT count(*) FROM issues i WHERE i.record_id = r.id AND i.severity = 'error') AS errors,
       (SELECT count(*) FROM issues i WHERE i.record_id = r.id AND i.severity = 'warning') AS warnings,
       (SELECT i.message FROM issues i WHERE i.record_id = r.id AND i.severity <> 'info'
         ORDER BY i.severity = 'error' DESC, i.id LIMIT 1) AS top_issue
  FROM records r JOIN documents d ON d.id = r.document_id
"""
SORTS = {
    "newest": "d.created_at DESC, r.document_id, r.position",
    "date": "r.invoice_date DESC NULLS LAST, r.id",
    "total": "r.total DESC NULLS LAST, r.id",
    "supplier": "lower(r.supplier_name) NULLS LAST, r.invoice_date DESC",
}


class Filters:
    def __init__(
        self,
        q: str = "",
        status: Literal["needs_review", "ready", "approved"] | None = None,
        kind: Literal["invoice", "receipt", "credit_note", "register_row"] | None = None,
        rule: str | None = None,
        currency: str | None = None,
        document: uuid.UUID | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        min_total: Decimal | None = None,
        max_total: Decimal | None = None,
    ):
        parts, self.args = ["true"], {}

        def add(clause, **kw):
            parts.append(clause)
            self.args.update(kw)

        if q.strip():
            add("(r.invoice_number ILIKE %(q)s OR r.supplier_name ILIKE %(q)s OR r.customer_name ILIKE %(q)s OR d.filename ILIKE %(q)s)",
                q=f"%{_like(q.strip())}%")  # fmt: skip
        if status:
            add("r.status = %(status)s", status=status)
        if kind:
            add("r.kind = %(kind)s", kind=kind)
        if rule:
            add("EXISTS (SELECT 1 FROM issues i WHERE i.record_id = r.id AND i.rule = %(rule)s)", rule=rule)
        if currency:
            add("r.currency = %(currency)s", currency=currency.upper())
        if document:
            add("r.document_id = %(document)s", document=document)
        if date_from:
            add("r.invoice_date >= %(date_from)s", date_from=date_from)
        if date_to:
            add("r.invoice_date <= %(date_to)s", date_to=date_to)
        if min_total is not None:
            add("r.total >= %(min_total)s", min_total=min_total)
        if max_total is not None:
            add("r.total <= %(max_total)s", max_total=max_total)
        self.where = " AND ".join(parts)


def _like(q: str) -> str:
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@api.get("/records", response_model=s.RecordList, tags=["records"])
def list_records(
    f: Annotated[Filters, Depends()],
    sort: Literal["newest", "date", "total", "supplier"] = "newest",
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """Extracted records, filtered by any combination of fields."""
    with connect() as conn:
        total = conn.execute(
            f"SELECT count(*) AS n FROM records r JOIN documents d ON d.id = r.document_id WHERE {f.where}", f.args
        ).fetchone()["n"]
        rows = conn.execute(
            f"{_RECORD} WHERE {f.where} ORDER BY {SORTS[sort]} LIMIT %(limit)s OFFSET %(offset)s",
            {**f.args, "limit": limit, "offset": offset},
        ).fetchall()
    return {"total": total, "items": rows}


@api.get("/records/export.csv", tags=["records"])
def export_records(f: Annotated[Filters, Depends()]):
    with connect() as conn:
        rows = conn.execute(f"{_RECORD} WHERE {f.where} ORDER BY {SORTS['newest']} LIMIT 100000", f.args).fetchall()
    return Response(
        "\ufeff" + store.export_csv(rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="records.csv"'},
    )


def _record(conn, record_id) -> dict:
    row = conn.execute(f"{_RECORD} WHERE r.id = %s", (record_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "No such record.")
    for key, query in {
        "line_items": "SELECT * FROM line_items WHERE record_id = %s ORDER BY position",
        "issues": "SELECT * FROM issues WHERE record_id = %s ORDER BY array_position(ARRAY['error','warning','info'], severity), id",
        "corrections": "SELECT * FROM corrections WHERE record_id = %s ORDER BY id DESC",
    }.items():
        row[key] = conn.execute(query, (record_id,)).fetchall()
    return row


@api.get("/records/{record_id}", response_model=s.RecordOut, tags=["records"])
def get_record(record_id: uuid.UUID):
    """One record with the evidence behind every field, its line items, open issues and edit history."""
    with connect() as conn:
        return _record(conn, record_id)


@api.patch("/records/{record_id}", response_model=s.RecordOut, tags=["records"])
def correct(record_id: uuid.UUID, body: s.CorrectionIn, who: Annotated[str, Depends(reviewer)]):
    """Save a person's corrections and run the checks again. Every change is kept in the history."""
    changes = {k: getattr(body.fields, k) for k in body.fields.model_fields_set}
    items = [i.model_dump() for i in body.line_items] if body.line_items is not None else None
    if not changes and items is None:
        raise HTTPException(422, "Nothing to change.")
    with connect() as conn:
        try:
            store.correct_record(conn, record_id, body.version, changes, items, who, body.note)
        except LookupError:
            raise HTTPException(404, "No such record.") from None
        except store.Conflict:
            raise HTTPException(409, "Someone else changed this record while you had it open. Reload to see their version.") from None
        search.refresh_record(conn, record_id)
        return _record(conn, record_id)


@api.post("/records/{record_id}/approve", response_model=s.RecordOut, tags=["records"])
def approve(record_id: uuid.UUID, body: s.ApproveIn, who: Annotated[str, Depends(reviewer)]):
    with connect() as conn:
        row = conn.execute("SELECT version FROM records WHERE id = %s FOR UPDATE", (record_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "No such record.")
        if row["version"] != body.version:
            raise HTTPException(409, "Someone else changed this record while you had it open. Reload to see their version.")
        errors = conn.execute("SELECT count(*) AS n FROM issues WHERE record_id = %s AND severity = 'error'", (record_id,)).fetchone()["n"]
        if errors and not body.acknowledge_errors:
            raise HTTPException(409, f"{errors} error(s) are still open. Correct them or approve with acknowledge_errors.")
        conn.execute(
            "UPDATE records SET status = 'approved', approved_by = %s, approved_at = now(), version = version + 1, updated_at = now() WHERE id = %s",
            (who, record_id),
        )
        return _record(conn, record_id)


# ------------------------------------------------------------------ search


@api.get("/search", response_model=s.SearchResult, tags=["search"])
def run_search(
    q: Annotated[str, Query(min_length=1, max_length=500)],
    mode: Literal["hybrid", "keyword", "semantic"] = "hybrid",
    status: Literal["needs_review", "ready", "approved"] | None = None,
    currency: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    min_total: Decimal | None = None,
    max_total: Decimal | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """keyword matches words and invoice numbers, semantic matches meaning, hybrid merges both
    rankings. The filters are the ones of /records and apply to all three."""
    f = Filters("", status, None, None, currency, None, date_from, date_to, min_total, max_total)
    narrowed = bool(f.args)
    hits = search.search(q, mode, 500 if narrowed else limit)
    if narrowed:
        with connect() as conn:
            ids = [h["record"]["id"] for h in hits if h["record"]]
            keep = {
                r["id"]
                for r in conn.execute(
                    f"SELECT r.id FROM records r JOIN documents d ON d.id = r.document_id WHERE r.id = ANY(%(ids)s) AND {f.where}",
                    {**f.args, "ids": ids},
                )
            }
        hits = [h for h in hits if h["record"] and h["record"]["id"] in keep][:limit]
    return {"query": q, "mode": mode, "hits": hits}


# ------------------------------------------------------------------ jobs


@api.get("/jobs", response_model=list[s.JobOut], tags=["jobs"])
def list_jobs(status: Literal["queued", "running", "done", "dead"] = "dead", limit: Annotated[int, Query(ge=1, le=500)] = 100):
    with connect() as conn:
        return conn.execute(
            "SELECT j.*, d.filename FROM jobs j LEFT JOIN documents d ON d.id = j.document_id WHERE j.status = %s ORDER BY j.id DESC LIMIT %s",
            (status, limit),
        ).fetchall()


@api.post("/jobs/{job_id}/retry", status_code=202, response_model=s.JobOut, tags=["jobs"])
def retry_job(job_id: int):
    """Put a dead job back in the queue with a fresh set of attempts. Finished pages are kept."""
    with connect() as conn:
        job = conn.execute("SELECT * FROM jobs WHERE id = %s FOR UPDATE", (job_id,)).fetchone()
        if job is None:
            raise HTTPException(404, "No such job.")
        if job["status"] != "dead":
            raise HTTPException(409, f"Only dead jobs can be retried, this one is {job['status']}.")
        if job["document_id"]:
            doc = conn.execute("SELECT * FROM documents WHERE id = %s FOR UPDATE", (job["document_id"],)).fetchone()
            if doc["run"] != job["payload"].get("run"):
                raise HTTPException(409, "The document has been reprocessed since. This job is obsolete.")
            store.set_status(
                conn, doc["id"], {"inspect": "queued", "read": "reading", "extract": "extracting", "index": "indexing"}[job["kind"]]
            )
            store.event(conn, doc["id"], doc["run"], job["kind"], "retry", "started again by hand")
            if job["kind"] == "read":
                conn.execute(
                    "DELETE FROM pages WHERE document_id = %s AND status = 'failed' AND number BETWEEN %s AND %s",
                    (doc["id"], job["payload"]["first"], job["payload"]["last"]),
                )
        conn.execute("UPDATE jobs SET status = 'queued', attempts = 0, run_after = now(), finished_at = NULL WHERE id = %s", (job_id,))
        return conn.execute(
            "SELECT j.*, d.filename FROM jobs j LEFT JOIN documents d ON d.id = j.document_id WHERE j.id = %s", (job_id,)
        ).fetchone()


# ------------------------------------------------------------------ cross-check

_REC = """
SELECT c.*, ARRAY(SELECT filename FROM documents WHERE id = ANY(c.left_documents) ORDER BY filename) AS left_files,
       ARRAY(SELECT filename FROM documents WHERE id = ANY(c.right_documents) ORDER BY filename) AS right_files
  FROM reconciliations c
"""


@api.post("/reconciliations", status_code=202, response_model=s.ReconciliationOut, tags=["cross-check"])
def create_reconciliation(body: s.ReconcileIn):
    """Compare the records of two groups of documents, PDF with PDF or PDF with spreadsheet."""
    both = set(body.left_documents) & set(body.right_documents)
    if both:
        raise HTTPException(422, "The same document is on both sides.")
    with connect() as conn:
        wanted = [*body.left_documents, *body.right_documents]
        known = conn.execute("SELECT id, status, filename FROM documents WHERE id = ANY(%s)", (wanted,)).fetchall()
        if len(known) < len(set(wanted)):
            raise HTTPException(404, "One of the documents does not exist.")
        waiting = [d["filename"] for d in known if d["status"] not in ("done", "partial")]
        if waiting:
            raise HTTPException(409, f"Not ready yet: {', '.join(waiting[:5])}.")
        row = conn.execute(
            "INSERT INTO reconciliations (name, left_documents, right_documents, tolerance) VALUES (%s, %s, %s, %s) RETURNING id",
            (body.name or "Cross-check", body.left_documents, body.right_documents, body.tolerance),
        ).fetchone()
        queue.enqueue(conn, "reconcile", None, {"id": str(row["id"])}, priority=-1)
        return conn.execute(f"{_REC} WHERE c.id = %s", (row["id"],)).fetchone()


@api.get("/reconciliations", response_model=list[s.ReconciliationOut], tags=["cross-check"])
def list_reconciliations():
    with connect() as conn:
        return conn.execute(f"{_REC} ORDER BY c.created_at DESC LIMIT 100").fetchall()


@api.get("/reconciliations/{rid}", response_model=s.ReconciliationDetail, tags=["cross-check"])
def get_reconciliation(
    rid: uuid.UUID,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    side = """(SELECT jsonb_build_object('id', r.id, 'document_id', r.document_id, 'invoice_number', r.invoice_number, 'invoice_date', r.invoice_date,
                 'supplier_name', r.supplier_name, 'subtotal', to_char(r.subtotal, 'FM999999999999990.00'), 'tax', to_char(r.tax, 'FM999999999999990.00'), 'total', to_char(r.total, 'FM999999999999990.00'), 'currency', trim(r.currency))
                 FROM records r WHERE r.id = x.{})"""
    with connect() as conn:
        head = conn.execute(f"{_REC} WHERE c.id = %s", (rid,)).fetchone()
        if head is None:
            raise HTTPException(404, "No such cross-check.")
        cond = sql.SQL("reconciliation_id = {}").format(sql.Literal(rid))
        if status:
            cond += sql.SQL(" AND status = {}").format(sql.Literal(status))
        n = conn.execute(sql.SQL("SELECT count(*) AS n FROM reconciliation_rows WHERE ") + cond).fetchone()["n"]
        rows = conn.execute(
            sql.SQL(
                f"SELECT x.*, {side.format('left_record')} AS left, {side.format('right_record')} AS right FROM reconciliation_rows x WHERE "
            )
            + cond
            + sql.SQL(" ORDER BY position LIMIT {} OFFSET {}").format(sql.Literal(limit), sql.Literal(offset))
        ).fetchall()
    return {**head, "total_rows": n, "rows": rows}


# ------------------------------------------------------------------ housekeeping


@api.get("/stats", response_model=s.Stats, tags=["system"])
def stats():
    with connect() as conn:
        return conn.execute(
            """SELECT (SELECT count(*) FROM documents) AS documents,
                 (SELECT count(*) FROM documents WHERE status IN ('queued','reading','extracting','indexing')) AS in_progress,
                 (SELECT count(*) FROM documents WHERE status IN ('failed','partial')) AS failed,
                 (SELECT count(*) FROM records) AS records,
                 (SELECT count(*) FROM records WHERE status = 'needs_review') AS to_review,
                 (SELECT count(*) FROM records WHERE status = 'approved') AS approved"""
        ).fetchone()


@app.get("/api/health", tags=["system"])
def health():
    try:
        with connect() as conn:
            conn.execute("SELECT 1")
            oldest = conn.execute(
                "SELECT extract(epoch FROM now() - min(run_after))::int AS s FROM jobs WHERE status = 'queued' AND run_after <= now()"
            ).fetchone()["s"]
    except Exception:
        log.exception("health check failed")
        return JSONResponse({"status": "database unreachable"}, 503)
    return {"status": "ok", "version": __version__, "oldest_waiting_job_seconds": oldest or 0}


app.include_router(api)

# The built frontend, when there is one. In Docker nginx serves it instead.
_web = Path(os.environ.get("XF_WEB_DIR", Path(__file__).parents[3] / "frontend" / "dist"))
if _web.is_dir():
    app.mount("/", StaticFiles(directory=_web, html=True), name="web")
