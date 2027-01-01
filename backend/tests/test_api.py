import random
import time
import uuid

import pytest

from crossfoot.config import settings
from crossfoot.ingest import pdf
from evaluation import samples, synth


@pytest.fixture
def done(client, send, drain):
    """Upload files, process them, return the documents in order."""

    def run(*files):
        up = send(*files)
        drain()
        return [client.get(f"/api/documents/{f['document_id']}").json() for f in up]

    return run


def records(client, doc):
    return [
        client.get(f"/api/records/{r['id']}").json() for r in client.get("/api/records", params={"document": doc["id"]}).json()["items"]
    ]


# ---------------------------------------------------------------- upload and status


def test_upload_answers_at_once_and_work_happens_later(client, send, drain, invoice):
    inv, data = invoice()
    (f,) = send(("a.pdf", data))
    d = client.get(f"/api/documents/{f['document_id']}").json()
    assert (d["status"], d["pages_read"]) == ("queued", 0)
    drain()
    d = client.get(f"/api/documents/{f['document_id']}").json()
    assert (d["status"], d["pages_read"], d["records"]) == ("done", 1, 1)
    assert [h["stage"] for h in d["history"]] == ["inspect", "read", "extract", "index"]
    (r,) = records(client, d)
    assert (r["invoice_number"], r["total"]) == (inv.invoice_number, f"{inv.total:.2f}")


def test_one_bad_file_does_not_reject_the_batch(client, done, invoice):
    docs = done(("good.pdf", invoice()[1]), ("bad.pdf", b"garbage" * 50), ("empty.csv", b""))
    assert [d["status"] for d in docs] == ["done", "failed", "failed"]
    assert [d["error_code"] for d in docs] == [None, "corrupt_file", "empty_file"]


def test_unsupported_and_oversized_files_are_refused_on_arrival(client, monkeypatch):
    monkeypatch.setattr(settings(), "max_upload_mb", 1)
    r = client.post("/api/documents", files=[("files", ("a.docx", b"x")), ("files", ("big.pdf", b"%PDF-" + b"0" * 1_100_000))]).json()
    assert [f["accepted"] for f in r["files"]] == [False, False]
    assert "1 MB" in r["files"][1]["error"]
    assert client.get("/api/documents").json()["total"] == 0


def test_same_bytes_are_processed_once(client, send, drain, invoice):
    _, data = invoice()
    (a,) = send(("a.pdf", data))
    drain()
    (b,) = send(("copy of a.pdf", data))
    assert b["already_uploaded"] and b["document_id"] == a["document_id"]


def test_path_in_a_filename_is_ignored(client, send, invoice, tmp_path):
    (f,) = send(("../../etc/passwd.pdf", invoice()[1]))
    assert f["filename"] == "passwd.pdf"
    assert all(tmp_path in p.parents for p in tmp_path.rglob("*") if p.is_file())


@pytest.mark.parametrize("name", ["cross.pdf", "form.xlsx", "scan.tiff"])
def test_formats_end_to_end(client, done, invoice, tmp_path, name):
    inv, data = invoice("plain", lines=2, seed=6)
    if name.endswith("xlsx"):
        samples.invoice_xlsx(tmp_path / "f.xlsx", inv)
        data = (tmp_path / "f.xlsx").read_bytes()
    elif name.endswith("tiff"):
        from evaluation.evaluate import _encode

        data = _encode(synth.scan(data, random.Random(1)), "tiff")
    (d,) = done((name, data))
    (r,) = records(client, d)
    assert (r["invoice_number"], r["total"], len(r["line_items"])) == (inv.invoice_number, f"{inv.total:.2f}", 2)
    if name.endswith("xlsx"):
        cell = r["evidence"]["invoice_number"]["cell"]
        rows = client.get(f"/api/documents/{d['id']}/pages/1").json()["rows"]
        assert rows[cell[0]][cell[1]] == inv.invoice_number


def test_page_picture(client, done, invoice):
    (d,) = done(("a.pdf", invoice()[1]))
    r = client.get(f"/api/documents/{d['id']}/pages/1/image")
    assert r.status_code == 200 and r.content[:3] == b"\xff\xd8\xff"
    assert client.get(f"/api/documents/{d['id']}/pages/9/image").status_code == 404


# ---------------------------------------------------------------- correction and approval


def test_correction_clears_the_finding_and_is_kept_in_the_history(client, done, invoice):
    inv, data = invoice("plain", "total_off", seed=9)
    (d,) = done(("a.pdf", data))
    (r,) = records(client, d)
    assert r["status"] == "needs_review" and r["issues"][0]["rule"] == "total_mismatch"
    right = r["issues"][0]["expected"]

    out = client.patch(
        f"/api/records/{r['id']}",
        json={"version": r["version"], "fields": {"total": right}, "note": "typo"},
        headers={"X-Reviewer": "Nadia"},
    ).json()
    assert (out["total"], out["status"], out["issues"]) == (right, "ready", [])
    assert out["evidence"]["total"]["source"] == "person"
    c = out["corrections"][0]
    assert (c["field"], c["old_value"], c["new_value"], c["reviewer"], c["note"]) == (
        "total",
        f"{inv.total.normalize():f}",
        right.rstrip("0").rstrip("."),
        "Nadia",
        "typo",
    )


def test_two_reviewers_cannot_overwrite_each_other(client, done, invoice):
    (d,) = done(("a.pdf", invoice()[1]))
    (r,) = records(client, d)
    url = f"/api/records/{r['id']}"
    assert client.patch(url, json={"version": r["version"], "fields": {"customer_name": "First"}}).status_code == 200
    clash = client.patch(url, json={"version": r["version"], "fields": {"customer_name": "Second"}})
    assert clash.status_code == 409
    assert client.get(url).json()["customer_name"] == "First"


@pytest.mark.parametrize("body", [{"total": "lots"}, {"currency": "XYZ"}, {"invoice_date": "31/12"}, {"colour": "red"}])
def test_invalid_corrections_are_refused(client, done, invoice, body):
    (d,) = done(("a.pdf", invoice()[1]))
    (r,) = records(client, d)
    assert client.patch(f"/api/records/{r['id']}", json={"version": r["version"], "fields": body}).status_code == 422


def test_line_corrections_are_checked_again(client, done, invoice):
    (d,) = done(("a.pdf", invoice()[1]))
    (r,) = records(client, d)
    items = [{k: i[k] for k in ("description", "quantity", "unit_price", "amount")} for i in r["line_items"]]
    items[0]["amount"] = "1.00"
    out = client.patch(f"/api/records/{r['id']}", json={"version": r["version"], "line_items": items}).json()
    assert {"line_arithmetic", "lines_mismatch"} <= {i["rule"] for i in out["issues"]}


def test_approval_needs_errors_to_be_acknowledged(client, done, invoice):
    (d,) = done(("a.pdf", invoice("plain", "total_off", seed=9)[1]))
    (r,) = records(client, d)
    url = f"/api/records/{r['id']}/approve"
    assert client.post(url, json={"version": r["version"]}).status_code == 409
    out = client.post(url, json={"version": r["version"], "acknowledge_errors": True}, headers={"X-Reviewer": "Nadia"}).json()
    assert (out["status"], out["approved_by"]) == ("approved", "Nadia")


# ---------------------------------------------------------------- duplicates


def test_duplicate_is_flagged_and_released_when_the_number_is_corrected(client, done, invoice):
    inv, data = invoice()
    a, b = done(("first.pdf", data), ("second.pdf", data + b"\n% exported again"))
    (ra,), (rb,) = records(client, a), records(client, b)
    first, second = (ra, rb) if not ra["issues"] else (rb, ra)
    (issue,) = second["issues"]
    assert (issue["rule"], issue["related_record"]) == ("duplicate_invoice", first["id"])
    client.patch(f"/api/records/{first['id']}", json={"version": 1, "fields": {"invoice_number": "OTHER-1", "total": "1.00"}})
    assert client.get(f"/api/records/{second['id']}").json()["issues"] == []


def test_a_register_naming_an_invoice_is_not_a_duplicate_of_it(client, done, invoice, tmp_path):
    inv, data = invoice()
    samples.register_xlsx(tmp_path / "r.xlsx", [inv.gold(), {**inv.gold(), "invoice_number": "Z9"}, inv.gold()])
    _, reg = done(("a.pdf", data), ("r.xlsx", (tmp_path / "r.xlsx").read_bytes()))
    rs = records(client, reg)
    assert [bool([i for i in r["issues"] if i["rule"] == "duplicate_invoice"]) for r in rs] == [False, False, True]


# ---------------------------------------------------------------- running again


def test_reprocess_refuses_to_discard_human_work(client, done, drain, invoice):
    (d,) = done(("a.pdf", invoice()[1]))
    (r,) = records(client, d)
    client.patch(f"/api/records/{r['id']}", json={"version": 1, "fields": {"customer_name": "By hand"}})
    url = f"/api/documents/{d['id']}/reprocess"
    assert client.post(url).status_code == 409
    assert client.post(url, json={"discard_corrections": True}).status_code == 202
    assert client.post(url).status_code == 409  # already running
    drain()
    after = client.get(f"/api/documents/{d['id']}").json()
    assert (after["status"], after["run"], after["records"]) == ("done", 2, 1)


def test_only_failed_pages_are_read_again(client, send, drain, monkeypatch):
    data, gold = synth.bundle(random.Random(3), synth.TRAIN[:1], 5)
    (f,) = send(("b.pdf", data))
    real = pdf._read_page
    monkeypatch.setattr(pdf, "_read_page", lambda doc, n: 1 / 0 if n == 3 else real(doc, n))
    drain()
    url = f"/api/documents/{f['document_id']}"
    d = client.get(url).json()
    assert d["status"] == "partial" and d["error_message"].startswith("1 of")
    read = []
    monkeypatch.setattr(pdf, "_read_page", lambda doc, n: read.append(n) or real(doc, n))
    assert client.post(url + "/reprocess", json={"scope": "failed_pages"}).status_code == 202
    drain()
    assert read == [3]
    d = client.get(url).json()
    assert (d["status"], d["records"]) == ("done", len(gold))


def test_dead_job_can_be_retried_from_the_api(client, send, drain, invoice, monkeypatch):
    from crossfoot import search

    (f,) = send(("a.pdf", invoice()[1]))
    real = search.index_document
    monkeypatch.setattr(search, "index_document", lambda _: 1 / 0)
    drain()
    assert client.get(f"/api/documents/{f['document_id']}").json()["status"] == "failed"
    (job,) = client.get("/api/jobs").json()
    assert (job["kind"], job["attempts"]) == ("index", 3)
    monkeypatch.setattr(search, "index_document", real)
    assert client.post(f"/api/jobs/{job['id']}/retry").status_code == 202
    drain()
    assert client.get(f"/api/documents/{f['document_id']}").json()["status"] == "done"
    assert client.post(f"/api/jobs/{job['id']}/retry").status_code == 409


def test_delete_removes_file_and_records(client, done, invoice, tmp_path):
    (d,) = done(("a.pdf", invoice()[1]))
    assert client.delete(f"/api/documents/{d['id']}").status_code == 204
    assert client.get("/api/records").json()["total"] == 0
    assert not list(tmp_path.rglob("*.pdf"))


# ---------------------------------------------------------------- search, filters, export


@pytest.fixture
def shelf(client, done):
    """Four invoices for clearly different things."""
    rng = random.Random(8)
    files, made = [], []
    for k, item in enumerate(
        ("Chicken breast, chilled, kg", "Legal review of lease", "24 inch monitor, IPS", "Cleaning contract, monthly")
    ):
        inv = synth.make(rng, synth.TRAIN[k % 3], lines=1)
        inv.items[0]["description"] = item
        made.append(inv)
        files.append((f"{k}.pdf", synth.draw(inv, synth.TRAIN[k % 3], rng)))
    done(*files)
    return made


def test_keyword_search_finds_part_of_a_number(client, shelf):
    n = shelf[1].invoice_number
    hits = client.get("/api/search", params={"q": n, "mode": "keyword"}).json()["hits"]
    assert hits[0]["record"]["invoice_number"] == n and "number" in hits[0]["matched"]


@pytest.mark.parametrize(
    "q, k", [("poultry", 0), ("solicitor's advice on a rental agreement", 1), ("computer screen", 2), ("janitorial work", 3)]
)
def test_semantic_search_finds_what_the_words_do_not_say(client, shelf, q, k):
    assert client.get("/api/search", params={"q": q, "mode": "semantic"}).json()["hits"][0]["filename"] == f"{k}.pdf"
    assert client.get("/api/search", params={"q": q, "mode": "keyword"}).json()["hits"] == []


def test_search_respects_filters(client, shelf):
    low = min(shelf, key=lambda i: i.total)
    hits = client.get("/api/search", params={"q": "invoice", "max_total": str(low.total)}).json()["hits"]
    assert [h["record"]["invoice_number"] for h in hits] == [low.invoice_number]


def test_record_filters(client, shelf):
    day = shelf[0].invoice_date.isoformat()
    got = client.get("/api/records", params={"date_from": day, "date_to": day}).json()
    assert shelf[0].invoice_number in [r["invoice_number"] for r in got["items"]]
    assert client.get("/api/records", params={"q": "100%"}).json()["total"] == 0  # % is a character here, not a wildcard


def test_export_disarms_formulas(client, done):
    done(("a.csv", b"Invoice No,Supplier,Total\nA1,=HYPERLINK(1),5\nA2,Oakfield,6\n"))
    text = client.get("/api/records/export.csv").content.decode("utf-8-sig")
    assert "'=HYPERLINK(1)" in text and ",5," in text


# ---------------------------------------------------------------- cross-check


def test_pdf_against_spreadsheet(client, done, drain, tmp_path):
    data, gold = synth.bundle(random.Random(5), [t for t in synth.TRAIN if t.numbers == "en"], 6)
    gold = [{**g, "currency": g["currency"] or ""} for g in gold]
    booked = [dict(g) for g in gold]
    booked[0]["total"] = "1.00"
    gone = booked.pop(1)
    samples.register_xlsx(tmp_path / "r.xlsx", booked)
    a, b = done(("m.pdf", data), ("r.xlsx", (tmp_path / "r.xlsx").read_bytes()))
    c = client.post("/api/reconciliations", json={"left_documents": [a["id"]], "right_documents": [b["id"]]}).json()
    drain()
    out = client.get(f"/api/reconciliations/{c['id']}").json()
    assert out["summary"]["counts"] == {"match": len(gold) - 2, "mismatch": 1, "only_left": 1}
    by = {r["status"]: r for r in out["rows"]}
    assert by["only_left"]["left"]["invoice_number"] == gone["invoice_number"]
    assert by["mismatch"]["differences"][0]["right"] == "1.00"


def test_cross_check_input_is_checked(client, done, invoice):
    (a,) = done(("a.pdf", invoice()[1]))
    post = lambda l, r: client.post("/api/reconciliations", json={"left_documents": l, "right_documents": r}).status_code  # noqa: E731, E741
    assert post([a["id"]], [a["id"]]) == 422
    assert post([a["id"]], [str(uuid.uuid4())]) == 404
    assert post([], [a["id"]]) == 422


# ---------------------------------------------------------------- the rest


def test_api_key(client, monkeypatch):
    monkeypatch.setattr(settings(), "api_key", "s3cret")
    assert client.get("/api/stats").status_code == 401
    assert client.get("/api/stats", headers={"X-Api-Key": "s3cret"}).status_code == 200
    assert client.get("/api/health").status_code == 200


def test_unknown_ids_are_404(client):
    x = uuid.uuid4()
    for path in (f"documents/{x}", f"records/{x}", f"reconciliations/{x}", f"documents/{x}/pages/1"):
        assert client.get(f"/api/{path}").status_code == 404


def test_large_register_is_processed_quickly(client, done):
    lines = ["Invoice No,Invoice Date,Supplier,Total"] + [f"N{n},2024-01-{n % 28 + 1:02d},Company {n % 50},{n}.50" for n in range(1, 3001)]
    t = time.time()
    (d,) = done(("big.csv", "\n".join(lines).encode()))
    assert (d["status"], d["records"]) == ("done", 3000)
    assert time.time() - t < 60
