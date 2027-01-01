"""Keyword, semantic and combined search."""

from __future__ import annotations

import re

from .db import connect
from .embed import embed, literal
from .keys import number_key

CHUNK_CHARS = 900
MIN_SIMILARITY = 0.18
MAX_SUMMARIES = 3000  # beyond this a register is searched by its fields, not by meaning


def index_document(document_id) -> int:
    with connect() as conn:
        pages = conn.execute(
            "SELECT number, text FROM pages WHERE document_id = %s AND status = 'ok' ORDER BY number", (document_id,)
        ).fetchall()
        records = conn.execute(
            """SELECT r.*, (SELECT string_agg(description, '; ' ORDER BY position) FROM line_items i WHERE i.record_id = r.id) AS items
                 FROM records r WHERE document_id = %s ORDER BY position""",
            (document_id,),
        ).fetchall()
    rows: list[tuple] = []
    if len(records) <= MAX_SUMMARIES:
        for r in records:
            rows.append((r["id"], r["page_from"], describe(r)))
            if r["items"]:  # on their own, so "cleaning" is not drowned out by names and totals
                rows += [(r["id"], r["page_from"], t) for t in split_items(r["items"])]
    for p in pages:
        owner = next((r["id"] for r in records if r["page_from"] <= p["number"] <= r["page_to"]), None) if len(records) < 2000 else None
        if records and records[0]["kind"] == "register_row":
            owner = None  # one page, many records
        rows += [(owner, p["number"], c) for c in split_text(p["text"])]
    if not rows:
        return 0
    vectors = embed([r[2] for r in rows])
    with connect() as conn:
        conn.execute("DELETE FROM chunks WHERE document_id = %s", (document_id,))
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO chunks (document_id, record_id, page, text, embedding) VALUES (%s, %s, %s, %s, %s)",
                [(document_id, rid, page, text, literal(v)) for (rid, page, text), v in zip(rows, vectors)],
            )
    return len(rows)


def refresh_record(conn, record_id) -> None:
    """Re-embed one record's summary after a correction."""
    r = conn.execute(
        """SELECT r.*, (SELECT string_agg(description, '; ' ORDER BY position) FROM line_items i WHERE i.record_id = r.id) AS items
             FROM records r WHERE id = %s""",
        (record_id,),
    ).fetchone()
    text = describe(r)
    first = conn.execute("SELECT min(id) AS id FROM chunks WHERE record_id = %s", (record_id,)).fetchone()["id"]
    if first is not None:
        conn.execute("UPDATE chunks SET text = %s, embedding = %s WHERE id = %s", (text, literal(embed([text])[0]), first))


def describe(r: dict) -> str:
    """A sentence per record. Embeddings handle "invoice from X for office chairs" far better than
    the same facts scattered over a page of boxes."""
    kind = {"credit_note": "Credit note", "receipt": "Receipt"}.get(r["kind"], "Invoice")
    parts = [f"{kind} {r['invoice_number'] or 'without a number'}"]
    if r["supplier_name"]:
        parts.append(f"from {r['supplier_name']}")
    if r["customer_name"]:
        parts.append(f"to {r['customer_name']}")
    if r["invoice_date"]:
        parts.append(f"dated {r['invoice_date']:%d %B %Y}")
    if r["total"] is not None:
        parts.append(f"total {r['total']:.2f} {(r['currency'] or '').strip()}".strip())
    text = " ".join(parts) + "."
    if r["items"]:
        text += f" For {r['items'][:700]}."
    return text


def split_items(items: str) -> list[str]:
    out, buf = [], []
    for name in dict.fromkeys(items.split("; ")):
        buf.append(name)
        if len(buf) == 4:
            out.append("; ".join(buf))
            buf = []
    return out + (["; ".join(buf)] if buf else [])


def split_text(text: str) -> list[str]:
    out, buf = [], ""
    for line in text.split("\n"):
        if buf and len(buf) + len(line) > CHUNK_CHARS:
            out.append(buf)
            buf = ""
        while len(line) > CHUNK_CHARS:
            out.append(line[:CHUNK_CHARS])
            line = line[CHUNK_CHARS:]
        buf = f"{buf}\n{line}" if buf else line
    if buf.strip():
        out.append(buf)
    return out


def search(q: str, mode: str = "hybrid", limit: int = 20) -> list[dict]:
    """Ranked hits, one per record (or per page where a page belongs to no single record)."""
    lists = []
    with connect() as conn:
        if mode in ("keyword", "hybrid"):
            lists.append(_keyword(conn, q))
        if mode in ("semantic", "hybrid"):
            lists.append(_semantic(conn, q))
        # Reciprocal rank fusion. The two scores are not on one scale, ranks are.
        best: dict = {}
        for hits in lists:
            for rank, h in enumerate(hits):
                key = h["record_id"] or (h["document_id"], h["page"])
                e = best.setdefault(key, {**h, "score": 0.0, "matched": []})
                e["score"] += 1 / (60 + rank) * (1.5 if h["how"] == "number" else 1)
                if h["how"] not in e["matched"]:
                    e["matched"].append(h["how"])
        top = sorted(best.values(), key=lambda h: -h["score"])[:limit]
        return _decorate(conn, top)


def _keyword(conn, q: str) -> list[dict]:
    key = number_key(q)
    part = re.sub(r"[^a-z0-9]", "", q.lower())
    exact = conn.execute(
        """SELECT id AS record_id, document_id, page_from AS page, NULL AS snippet, 'number' AS how FROM records
            WHERE number_key = %(key)s OR (length(%(part)s) >= 4 AND number_key LIKE '%%' || %(part)s || '%%')
            ORDER BY number_key = %(key)s DESC, created_at DESC LIMIT 30""",
        {"key": key or "", "part": part},
    ).fetchall()
    text = conn.execute(
        """WITH q AS (SELECT websearch_to_tsquery('simple', %(q)s) AS q)
           SELECT DISTINCT ON (coalesce(c.record_id::text, c.document_id::text || c.page))
                  c.record_id, c.document_id, c.page, 'words' AS how, ts_rank_cd(c.tsv, q.q) AS r,
                  ts_headline('simple', c.text, q.q, 'MaxWords=22, MinWords=10, StartSel=[[, StopSel=]]') AS snippet
             FROM chunks c, q WHERE c.tsv @@ q.q
            ORDER BY coalesce(c.record_id::text, c.document_id::text || c.page), r DESC""",
        {"q": q},
    ).fetchall()
    names = conn.execute(
        """SELECT id AS record_id, document_id, page_from AS page, NULL AS snippet, 'name' AS how,
                  greatest(word_similarity(%(q)s, supplier_name), word_similarity(%(q)s, customer_name)) AS r
             FROM records WHERE %(q)s <%% supplier_name OR %(q)s <%% customer_name ORDER BY r DESC LIMIT 50""",
        {"q": q},
    ).fetchall()
    return [*exact, *sorted(text, key=lambda h: -h["r"])[:100], *names]


def _semantic(conn, q: str) -> list[dict]:
    v = literal(embed([q])[0])
    conn.execute("SET LOCAL hnsw.ef_search = 120")
    rows = conn.execute(
        """SELECT record_id, document_id, page, left(text, 220) AS snippet, 'meaning' AS how, 1 - (embedding <=> %(v)s::vector) AS r
             FROM chunks ORDER BY embedding <=> %(v)s::vector LIMIT 100""",
        {"v": v},
    ).fetchall()
    out, seen = [], set()
    for h in rows:
        key = h["record_id"] or (h["document_id"], h["page"])
        if h["r"] >= MIN_SIMILARITY and key not in seen:
            seen.add(key)
            out.append(h)
    return out


def _decorate(conn, hits: list[dict]) -> list[dict]:
    records = {
        r["id"]: r
        for r in conn.execute(
            """SELECT id, kind, invoice_number, invoice_date, supplier_name, customer_name, total, trim(currency) AS currency, status
                 FROM records WHERE id = ANY(%s)""",
            ([h["record_id"] for h in hits if h["record_id"]],),
        )
    }
    files = {
        d["id"]: d["filename"]
        for d in conn.execute("SELECT id, filename FROM documents WHERE id = ANY(%s)", ([h["document_id"] for h in hits],))
    }
    return [
        {
            "document_id": h["document_id"],
            "filename": files.get(h["document_id"]),
            "page": h["page"],
            "score": round(h["score"], 5),
            "matched": h["matched"],
            "snippet": h["snippet"],
            "record": records.get(h["record_id"]),
        }
        for h in hits
    ]
