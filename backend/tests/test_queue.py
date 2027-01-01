import threading

import pytest

from crossfoot import pipeline, queue, worker
from crossfoot.config import settings


def add(db, n=1, **kw):
    with db() as c:
        for _ in range(n):
            queue.enqueue(c, "reconcile", None, {}, **kw)


def rows(db, cols="status"):
    with db() as c:
        return c.execute(f"SELECT {cols} FROM jobs ORDER BY id").fetchall()


def test_no_job_is_given_out_twice(db):
    add(db, 60)
    got, lock = [], threading.Lock()

    def take(name):
        while True:
            with db() as c:
                job = queue.claim(c, name)
            if not job:
                return
            with lock:
                got.append(job.id)

    threads = [threading.Thread(target=take, args=(f"w{i}",)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(got) == 60 == len(set(got))


def test_first_slice_of_a_new_file_overtakes_a_long_one(db):
    with db() as c:
        for k in range(50):
            queue.enqueue(c, "reconcile", None, {"big": k}, priority=k)
        queue.enqueue(c, "reconcile", None, {"small": 0}, priority=0)
        order = [queue.claim(c, "w").payload for _ in range(3)]
    assert {"small": 0} in order[:2]


def test_documents_are_finished_before_new_ones_are_started(db, send, invoice, client):
    send(*[(f"{k}.pdf", invoice(seed=k)[1]) for k in range(1, 5)])
    while client.get("/api/stats").json()["in_progress"] == 4:
        assert worker.work_once("w")
    waiting = [d["status"] for d in client.get("/api/documents").json()["items"]]
    assert waiting.count("done") == 1 and "extracting" not in waiting


def test_an_expired_lease_is_claimed_again_and_marked_lost(db):
    add(db)
    with db() as c:
        first = queue.claim(c, "a")
        assert queue.claim(c, "b") is None
        c.execute("UPDATE jobs SET leased_until = now() - interval '1 second'")
        second = queue.claim(c, "b")
        assert (second.id, second.lost, second.attempts) == (first.id, True, 2)
        assert not queue.renew(c, first.id, "a")  # the old holder has lost it


def test_failures_are_retried_then_buried(db, drain, monkeypatch):
    calls = []

    def broken(job):
        calls.append(job.attempts)
        raise RuntimeError("disk full")

    monkeypatch.setattr(pipeline, "run", broken)
    with db() as c:
        doc = c.execute(
            "INSERT INTO documents (batch_id, filename, sha256, size_bytes, storage_path) VALUES (gen_random_uuid(), 'a', 'x', 1, 'x') RETURNING id"
        ).fetchone()["id"]
        pipeline.start(c, doc, 1)
    drain()
    assert calls == [1, 2, 3]
    with db() as c:
        assert c.execute("SELECT status, last_error FROM jobs").fetchone() == {"status": "dead", "last_error": "RuntimeError: disk full"}
        assert c.execute("SELECT status FROM documents").fetchone()["status"] == "failed"
        assert [e["outcome"] for e in c.execute("SELECT outcome FROM events ORDER BY id")] == ["retry", "retry", "failed"]


def test_a_page_that_kills_the_worker_only_costs_that_page(db, send, drain, client, monkeypatch):
    """Simulates a native crash: the worker disappears without an exception, always on page 2."""
    import random

    from crossfoot.ingest import pdf
    from evaluation import synth

    class Killed(BaseException):
        pass

    data, _ = synth.bundle(random.Random(3), synth.TRAIN[:1], 4)
    (f,) = send(("bundle.pdf", data))
    real = pdf.read_pages

    def deadly(path, first, last):
        for n, page in real(path, first, last):
            if n == 2:
                raise Killed
            yield n, page

    monkeypatch.setattr(pdf, "read_pages", deadly)
    for _ in range(60):
        try:
            if not worker.work_once("w"):
                break
        except Killed:
            with db() as c:  # the lease runs out some time later
                c.execute("UPDATE jobs SET leased_until = now() - interval '1 second' WHERE status = 'running'")
    d = client.get(f"/api/documents/{f['document_id']}").json()
    assert d["status"] == "partial"
    assert [p["status"] for p in d["pages"]] == ["ok", "failed", "ok", "ok"]
    assert d["records"] >= 2


def test_interrupted_reading_keeps_finished_pages(db, send, drain, client, monkeypatch):
    import random

    from crossfoot.ingest import pdf
    from evaluation import synth

    monkeypatch.setattr(settings(), "pages_per_job", 10)
    data, _ = synth.bundle(random.Random(3), synth.TRAIN[:1], 6)
    (f,) = send(("bundle.pdf", data))
    real, reads = pdf._read_page, []

    def flaky(path, first, last):
        for n in range(first, last + 1):
            reads.append(n)
            if n == 4 and reads.count(4) == 1:
                raise OSError("network share went away")
            yield from ((n, p) for _, p in original(path, n, n))

    original = pdf.read_pages
    monkeypatch.setattr(pdf, "read_pages", flaky)
    drain()
    assert client.get(f"/api/documents/{f['document_id']}").json()["status"] == "done"
    assert all(reads.count(n) == 1 for n in (1, 2, 3))
    assert real is pdf._read_page


@pytest.mark.parametrize("times", [2])
def test_migrations_can_run_again(db, times):
    from crossfoot.db import migrate

    assert [migrate() for _ in range(times)] == [[], []]
